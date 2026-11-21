"""定时备份到 OSS + 恢复。

策略：
- 备份 = tar.gz(DB + dist/)
- 上传到 OSS 的 `backups/` 前缀
- 保留最近 N 份（默认 30）
- 恢复：下载 → 解压到 BACKEND_DIR/data → 需要重启服务

环境变量：
- BACKUP_PREFIX   OSS 前缀（默认 backups/）
- BACKUP_KEEP     保留份数（默认 30）
- BACKUP_HOUR     UTC 几点跑（默认 19 = 北京时间 03:00）
- BACKUP_DISABLE  设 1 关闭定时
"""

from __future__ import annotations

import io
import os
import tarfile
from datetime import datetime, timezone
from pathlib import Path

_PREFIX = os.environ.get("BACKUP_PREFIX", "backups/")
_KEEP = int(os.environ.get("BACKUP_KEEP", "30"))
_HOUR = int(os.environ.get("BACKUP_HOUR", "19"))  # UTC 19 ≈ CST 03:00


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _snapshot_db(db_path: Path) -> Path | None:
    """用 SQLite backup API 生成**一致性快照**。

    为什么不能直接 tar 活库：
    服务在跑时 DB 可能正在写（WAL 模式下写进 -wal 文件），tar 边读边改会
    得到撕裂的快照 —— 恢复时才发现坏库就晚了。backup API 会等写事务结束，
    产出一个自洽的副本。

    返回临时文件路径（调用方负责清理），失败返回 None。
    """
    import sqlite3
    import tempfile

    try:
        tmp_dir = Path(tempfile.mkdtemp(prefix="dc_backup_"))
        snapshot = tmp_dir / db_path.name
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        dst = sqlite3.connect(str(snapshot))
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()
        return snapshot
    except Exception as e:
        print(f"[backup] 生成一致性快照失败（退回直接打包）：{e}", flush=True)
        return None


def _make_tar(db_path: Path, dist_dir: Path | None) -> bytes:
    """打包备份内容。

    内容：
      - data/<db>       —— 一致性快照（不是活库）
      - data/fernet.key —— Cookie 加密密钥（**必须带上**，否则恢复后
                           douyin_cookies 全部解不开）
      - dist/           —— 前端构建产物（可选，可重新构建）
    """
    buf = io.BytesIO()
    snapshot = _snapshot_db(db_path)
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        # 数据库（优先用一致性快照）
        if snapshot is not None:
            tar.add(snapshot, arcname=f"data/{db_path.name}")
        elif db_path.is_file():
            tar.add(db_path, arcname=f"data/{db_path.name}")
            for aux in (db_path.parent / f"{db_path.name}-wal", db_path.parent / f"{db_path.name}-shm"):
                if aux.is_file():
                    tar.add(aux, arcname=f"data/{aux.name}")
        # 加密密钥
        key_file = db_path.parent / "fernet.key"
        if key_file.is_file():
            tar.add(key_file, arcname="data/fernet.key")
        # 前端 dist（可重建，默认跳过）
        if dist_dir and dist_dir.is_dir():
            tar.add(dist_dir, arcname="dist")
    if snapshot is not None:
        import shutil

        shutil.rmtree(snapshot.parent, ignore_errors=True)
    return buf.getvalue()


def run_backup(db_path: Path, dist_dir: Path | None = None) -> str:
    from . import oss as _oss
    if not _oss.oss_enabled():
        raise RuntimeError("OSS 未配置，无法备份")
    blob = _make_tar(db_path, dist_dir)
    key = f"{_PREFIX}backup-{_now_stamp()}.tar.gz"
    # 用 oss.upload_to_oss（支持 S3）但要传 bytes
    # 直接用底层 boto3 / qiniu
    _oss_upload_bytes(blob, key)
    # 清理旧的
    _cleanup_old()
    return key


def _oss_upload_bytes(data: bytes, key: str) -> str:
    """上传 bytes 到 OSS。依赖 oss.py 的 provider 配置。"""
    import tempfile

    from . import oss as _oss
    tmp = Path(tempfile.mkstemp(suffix=".tar.gz")[1])
    try:
        tmp.write_bytes(data)
        url = _oss.upload_to_oss(tmp, remote_key=key)
        return url or ""
    finally:
        if tmp.exists():
            tmp.unlink()


def list_backups() -> list[dict]:
    from . import oss as _oss
    if not _oss.oss_enabled():
        return []
    return _oss.list_objects(prefix=_PREFIX)


def restore_backup(db_path: Path, key: str, dist_dir: Path | None = None) -> None:
    """下载并解压备份。覆盖现有数据。"""
    from . import oss as _oss
    blob = _oss.download_object(key)
    if not blob:
        raise RuntimeError(f"下载 {key} 失败")
    buf = io.BytesIO(blob)
    with tarfile.open(fileobj=buf, mode="r:gz") as tar:
        for m in tar.getmembers():
            # filter="data"：拒绝绝对路径/软链等越界写入（Python 3.14 起是默认行为，
            # 这里显式加上，避免旧版本 Python 上被恶意 tar 覆盖任意文件）
            if m.name.startswith("data/"):
                tar.extract(m, path=db_path.parent.parent, filter="data")
            elif m.name.startswith("dist/") and dist_dir:
                tar.extract(m, path=dist_dir.parent.parent, filter="data")


def _cleanup_old() -> None:
    objs = list_backups()
    if len(objs) <= _KEEP:
        return
    sorted_objs = sorted(objs, key=lambda o: o.get("key", ""))
    excess = sorted_objs[:len(objs) - _KEEP]
    from . import oss as _oss
    for o in excess:
        _oss.delete_object(o["key"])


# ─── 定时任务 ────────────────────────────────────────────

_scheduler_started = False


def start_scheduler(db_path: Path, dist_dir: Path | None = None) -> None:
    """启动后台调度（每天 BACKUP_HOUR 跑一次）。"""
    global _scheduler_started
    if _scheduler_started or os.environ.get("BACKUP_DISABLE") == "1":
        return
    _scheduler_started = True

    import threading
    import time as _time

    def _loop():
        last_run_date = ""
        while True:
            now = datetime.now(timezone.utc)
            # 每天首次到达 hour 时跑一次
            if now.hour == _HOUR and now.strftime("%Y-%m-%d") != last_run_date:
                last_run_date = now.strftime("%Y-%m-%d")
                try:
                    key = run_backup(db_path, dist_dir)
                    print(f"[backup] OK → {key}", flush=True)
                except Exception as e:
                    print(f"[backup] FAIL: {e}", flush=True)
            _time.sleep(60)

    threading.Thread(target=_loop, daemon=True, name="backup-scheduler").start()
