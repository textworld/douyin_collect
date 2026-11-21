"""Collection router: 抖音 Cookie 管理 + 收藏同步任务。

端点：
  GET    /api/collection/status                 FERNET key 状态
  GET    /api/collection/cookies                列出当前用户的 cookies
  POST   /api/collection/cookies                新增（label 唯一，重复则 409）
  PUT    /api/collection/cookies/{id}           更新 cookie 原文或 label
  DELETE /api/collection/cookies/{id}           删除 cookie（同步任务 CASCADE）
  POST   /api/collection/sync                   触发一次同步（cookie_id）
  GET    /api/collection/sync/runs              列出同步任务历史
  GET    /api/collection/sync/runs/{id}         任务详情（含 logs）

Cookie 加密：所有写入都走 secret.encrypt_cookie → BLOB 存 DB。
解密只在「真正要拉收藏」时做（worker 里），日志/响应都不返回密文。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from .. import auth, collection, database, secret
from ..deps import DB_PATH, DOWNLOAD_DIR
from ..schemas import (
    CookieIn,
    CookieView,
    SecretStatus,
    SyncRunIn,
    SyncRunView,
)

router = APIRouter(prefix="/api/collection", tags=["collection"])


# ─── 工具：内部 dict ↔ View 转换 ─────────────────────────

def _cookie_view(row: dict) -> CookieView:
    cookie_len = row.get("cookie_len", 0) or 0
    # 前端显示：把原文长度的末 4 位拼成 ****xxxx 风格
    # 注意：实际原文内容不返回；这里是基于 cookie_len + 一个稳定的 hash 后缀
    # 我们直接用 cookie_len 末 4 位数值（不暴露真实内容）
    suffix = f"{cookie_len % 10000:04d}" if cookie_len else "0000"
    return CookieView(
        id=row["id"],
        label=row["label"],
        nickname=row.get("nickname"),
        sec_uid=row.get("sec_uid"),
        cookie_len=cookie_len,
        cookie_masked=f"****{suffix}",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_used=row.get("last_used"),
        last_sync=row.get("last_sync"),
    )


def _run_view(row: dict) -> SyncRunView:
    logs_raw = row.get("logs") or "[]"
    try:
        logs = json.loads(logs_raw) if isinstance(logs_raw, str) else (logs_raw or [])
    except Exception:
        logs = []
    started = row.get("started_at")
    finished = row.get("finished_at")
    duration_ms: int | None = None
    try:
        if started and finished:
            s = datetime.fromisoformat(started)
            f = datetime.fromisoformat(finished)
            duration_ms = max(0, int((f - s).total_seconds() * 1000))
    except Exception:
        duration_ms = None
    # 从 payload JSON 里解出 method（默认 tikhub）
    method: str | None = None
    payload_raw = row.get("payload")
    if payload_raw:
        try:
            payload_obj = json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
            if isinstance(payload_obj, dict):
                method = payload_obj.get("method")
        except Exception:
            pass
    if method is None:
        method = "tikhub"
    return SyncRunView(
        id=row["id"],
        cookie_id=row["cookie_id"],
        status=row["status"],
        cursor=row.get("cursor", 0),
        max_pages=row.get("max_pages", 5),
        count_per_page=row.get("count_per_page", 20),
        start_page=row.get("start_page", 1),
        total_seen=row.get("total_seen", 0),
        new_count=row.get("new_count", 0),
        skipped_count=row.get("skipped_count", 0),
        failed_count=row.get("failed_count", 0),
        last_cursor=row.get("last_cursor"),
        logs=logs,
        error=row.get("error"),
        payload=row.get("payload"),
        method=method,
        created_at=row["created_at"],
        started_at=started,
        finished_at=finished,
        stopped_at=row.get("stopped_at"),
        duration_ms=duration_ms,
        log_lines=_decode_log_lines(row.get("log_lines")),
    )


def _decode_log_lines(raw: Any) -> list[dict[str, Any]]:
    """安全解码 ``log_lines`` JSON 列。"""
    if not raw:
        return []
    try:
        out = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    if not isinstance(out, list):
        return []
    # 过滤出 dict 项，避免坏行炸前端
    return [x for x in out if isinstance(x, dict)]


# ─── Secret / Cookie 管理 ──────────────────────────────

@router.get("/status", response_model=SecretStatus)
def secret_status(_user: dict = Depends(auth.get_current_user)) -> SecretStatus:
    """前端用来判断能不能加密存 Cookie。"""
    from ..deps import DATA_DIR
    key_file = DATA_DIR / "fernet.key"
    source = secret.key_source()
    return SecretStatus(
        fernet_ready=source is not None,
        fernet_source=source,
        fernet_key_file=str(key_file),
    )


@router.get("/cookies", response_model=list[CookieView])
def list_cookies_endpoint(
    _user: dict = Depends(auth.get_current_user),
) -> list[CookieView]:
    rows = database.list_cookies(DB_PATH, _user["id"])
    return [_cookie_view(r) for r in rows]


@router.post("/cookies", response_model=CookieView)
def create_cookie_endpoint(
    req: CookieIn,
    _user: dict = Depends(auth.get_current_user),
) -> CookieView:
    # 先确认 FERNET 可用
    try:
        secret.get_fernet()
    except secret.SecretError as e:
        raise HTTPException(503, f"加密模块不可用: {e}") from e

    try:
        encrypted = secret.encrypt_cookie(req.cookie)
    except Exception as e:
        raise HTTPException(400, f"Cookie 加密失败: {e}") from e

    try:
        cid = database.create_cookie(
            DB_PATH, _user["id"],
            label=req.label,
            encrypted=encrypted,
            cookie_len=len(req.cookie),
        )
    except Exception as e:
        # UNIQUE 冲突会被 sqlite3 抛 IntegrityError
        if "UNIQUE" in str(e) or "unique" in str(e):
            raise HTTPException(409, f"label={req.label!r} 已存在，请用 PUT 更新") from e
        raise HTTPException(500, f"创建 cookie 失败: {e}") from e

    row = database.get_cookie(DB_PATH, cid, user_id=_user["id"])
    return _cookie_view(row)


@router.put("/cookies/{cookie_id}", response_model=CookieView)
def update_cookie_endpoint(
    cookie_id: int,
    req: CookieIn,
    _user: dict = Depends(auth.get_current_user),
) -> CookieView:
    try:
        secret.get_fernet()
    except secret.SecretError as e:
        raise HTTPException(503, f"加密模块不可用: {e}") from e

    fields: dict = {"label": req.label}
    if req.cookie:
        try:
            fields["encrypted"] = secret.encrypt_cookie(req.cookie)
            fields["cookie_len"] = len(req.cookie)
        except Exception as e:
            raise HTTPException(400, f"Cookie 加密失败: {e}") from e
    try:
        database.update_cookie(DB_PATH, cookie_id, _user["id"], **fields)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e

    row = database.get_cookie(DB_PATH, cookie_id, user_id=_user["id"])
    return _cookie_view(row)


@router.delete("/cookies/{cookie_id}")
def delete_cookie_endpoint(
    cookie_id: int,
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    ok = database.delete_cookie(DB_PATH, cookie_id, _user["id"])
    if not ok:
        raise HTTPException(404, "cookie 不存在或无权访问")
    return {"ok": True}


# ─── 同步任务触发 / 查询 ────────────────────────────────

@router.post("/sync", response_model=SyncRunView)
def trigger_sync(
    req: SyncRunIn,
    _user: dict = Depends(auth.get_current_user),
) -> SyncRunView:
    """触发一次后台同步任务。

    同步流程（在线程里跑，不阻塞响应）：
      解密 cookie → 翻页调 TikHub → 增量去重 → 对新条目 createBookmark
      → 复用现有 download job 链路。

    任务状态写到 collection_sync_runs 表。
    """
    # 确认 cookie 存在且属于当前用户
    cookie_row = database.get_cookie(DB_PATH, req.cookie_id, user_id=_user["id"])
    if not cookie_row:
        raise HTTPException(404, "cookie 不存在或无权访问")

    # 确认 FERNET 可用（启动线程前先 fail-fast）
    try:
        secret.get_fernet()
    except secret.SecretError as e:
        raise HTTPException(503, f"加密模块不可用: {e}") from e

    run_id = database.create_sync_run(
        DB_PATH, _user["id"], req.cookie_id,
        max_pages=req.max_pages, count_per_page=req.count_per_page,
        start_page=req.start_page,
        payload=json.dumps({"method": req.method}, ensure_ascii=False),
    )

    # 后台线程跑同步（透传 start_page，让 _do_sync 知道从哪页开始）
    threading.Thread(
        target=_run_sync_worker,
        args=(DB_PATH, DOWNLOAD_DIR, run_id, req.max_pages, req.count_per_page, req.method, req.start_page),
        daemon=True,
    ).start()

    row = database.get_sync_run(DB_PATH, run_id, user_id=_user["id"])
    return _run_view(row)


def _run_sync_worker(db_path, download_dir, run_id, max_pages, count_per_page, method="tikhub", start_page=1):
    """后台跑同步；不抛异常（错误都写到 run.error）。"""
    try:
        collection.sync_collection(
            db_path, download_dir, run_id,
            max_pages=max_pages, count_per_page=count_per_page,
            method=method, start_page=start_page,
        )
    except Exception as e:
        database.update_sync_run(
            db_path, run_id,
            status="failed",
            error=f"worker crashed: {type(e).__name__}: {e}",
            finished_at=database.now(),
        )


@router.get("/sync/runs", response_model=list[SyncRunView])
def list_sync_runs_endpoint(
    limit: int = 50,
    _user: dict = Depends(auth.get_current_user),
) -> list[SyncRunView]:
    rows = database.list_sync_runs(DB_PATH, _user["id"], limit=limit)
    return [_run_view(r) for r in rows]


@router.get("/sync/runs/{run_id}", response_model=SyncRunView)
def get_sync_run_endpoint(
    run_id: int,
    _user: dict = Depends(auth.get_current_user),
) -> SyncRunView:
    row = database.get_sync_run(DB_PATH, run_id, user_id=_user["id"])
    if not row:
        raise HTTPException(404, "sync run 不存在或无权访问")
    return _run_view(row)


@router.post("/sync/stop/{run_id}", response_model=SyncRunView)
def stop_sync_run_endpoint(
    run_id: int,
    _user: dict = Depends(auth.get_current_user),
) -> SyncRunView:
    """手动停止一个正在进行的同步任务。"""
    success = database.stop_sync_run(DB_PATH, run_id, _user["id"])
    if not success:
        raise HTTPException(
            400, f"无法停止同步任务 #{run_id}：任务不存在、无权访问、已终止或不在运行中"
        )
    row = database.get_sync_run(DB_PATH, run_id, user_id=_user["id"])
    return _run_view(row)
