"""收藏同步业务逻辑。

核心入口：`sync_collection(db_path, download_dir, run_id, max_pages, count_per_page)`
被 `jobs.process_collection_sync` 在后台线程调用。

设计要点：
- 增量同步：拉一页 → 与已有 bookmarks.aweme_id 去重 → 只对新的 createBookmark
  （触发现有 download job 链路）
- 失败容忍：单条解析/创建失败不中断整批，只计入 failed_count
- 日志：每页 / 每条都打一行到 run.logs（JSON 数组）
- Cookie 失败（无效/过期）立即报错，不无限重试
"""

from __future__ import annotations

import json
import sys
import threading
import traceback
from pathlib import Path
from typing import Any

from . import database, secret, tikhub_client

# ────────────────────────────────────────────────────────────
# 模块级锁：同一 cookie 同时只跑一个同步任务
# ────────────────────────────────────────────────────────────
_active_syncs: dict[int, threading.Event] = {}
_locks_lock = threading.Lock()


def _acquire_sync_slot(cookie_id: int) -> threading.Event | None:
    """如果该 cookie 已有同步在进行，返回其 cancel 事件（让 caller 早退）。"""
    with _locks_lock:
        ev = _active_syncs.get(cookie_id)
        if ev is not None:
            return ev
        ev = threading.Event()
        _active_syncs[cookie_id] = ev
        return None


def _release_sync_slot(cookie_id: int) -> None:
    with _locks_lock:
        ev = _active_syncs.pop(cookie_id, None)
    if ev is not None:
        ev.set()


# ────────────────────────────────────────────────────────────
# 核心入口
# ────────────────────────────────────────────────────────────


def _check_stopped(db_path: Path, run_id: int) -> bool:
    """轮询时检查：用户是否已手动停止该任务。"""
    try:
        run = database.get_sync_run(db_path, run_id)
        return run is not None and run.get("stopped_at") is not None
    except Exception:
        return False

def _backfill_duration(db_path, aweme_id: str, duration: int, _log=None) -> bool:
    """给「已存在但没记时长」的书签补上时长。

    只在 duration 为空时写入（不覆盖已有值），避免反复同步时无谓写库。
    """
    try:
        row = database.find_bookmark_by_aweme_id(db_path, aweme_id)
        if not row or row.get("duration"):
            return False
        database.update_bookmark(db_path, row["id"], duration=duration)
        return True
    except Exception as e:
        if _log:
            _log("warn", f"  回填时长失败 aweme_id={aweme_id}: {e}")
        return False


def sync_collection(
    db_path: Path,
    download_dir: Path,
    run_id: int,
    *,
    max_pages: int = 5,
    count_per_page: int = 20,
    start_page: int = 1,
    api_key: str | None = None,
    method: str = "tikhub",
) -> None:
    """跑一次收藏同步任务（阻塞）。

    不直接抛异常给上层（job worker），所有错误都写进 run 行的 error/logs 字段。

    ``method``:
      - ``tikhub`` (默认)：走 HTTP API （tikhub_client.fetch_user_collections）
      - ``jiji262``：调 jiji262/douyin-downloader 的 collect 模式拿列表
        （收藏端点 aiohttp 路径下可能被抖音 ArgusSecurityPlugin 拒，
        只在现有 cookie 被标记为「限流鲁棒」时才用）
    """
    run = database.get_sync_run(db_path, run_id)
    if not run:
        print(f"[collection] run {run_id} 不存在", file=sys.stderr, flush=True)
        return
    cookie_id = run["cookie_id"]

    # 单 cookie 单飞：避免一次跑多个 run 把对方速率限制打死
    if _acquire_sync_slot(cookie_id) is not None:
        msg = f"cookie {cookie_id} 已有同步在跑，跳过"
        print(f"[collection] {msg}", file=sys.stderr, flush=True)
        database.append_sync_log(db_path, run_id, "warn", "collection", msg)
        database.update_sync_run(
            db_path, run_id,
            status="failed",
            error=msg,
            started_at=database.now(),
            finished_at=database.now(),
        )
        return

    try:
        _do_sync(db_path, download_dir, run_id, max_pages, count_per_page, start_page, api_key, method)
    finally:
        _release_sync_slot(cookie_id)


def _do_sync(
    db_path: Path,
    download_dir: Path,
    run_id: int,
    max_pages: int,
    count_per_page: int,
    start_page: int = 1,
    api_key: str | None = None,
    method: str = "tikhub",
) -> None:
    run = database.get_sync_run(db_path, run_id)
    cookie_id = run["cookie_id"]
    user_id = run["user_id"]

    # 重置日志 + 状态
    database.clear_sync_logs(db_path, run_id)
    database.update_sync_run(
        db_path, run_id,
        status="running",
        started_at=database.now(),
        logs="[]",
    )

    def _write_log(level: str, source: str, msg: str) -> None:
        """适配给下游 fetch_xxx 的 log_callback：同步写 DB。"""
        try:
            database.append_sync_log(db_path, run_id, level, source, msg)
        except Exception as e:
            print(
                f"[collection] append_sync_log 失败: {e}",
                file=sys.stderr, flush=True,
            )

    def _log(level: str, msg: str) -> None:
        """双写：stderr + DB（让 UI 能实时看到）。"""
        print(
            f"[collection] {msg}",
            file=sys.stderr, flush=True,
        )
        _write_log(level, "collection", msg)

    _log(
        "info",
        f"▶ run #{run_id} 启动：cookie_id={cookie_id} method={method} "
        f"max_pages={max_pages} count_per_page={count_per_page} start_page={start_page}",
    )

    database.touch_cookie_used(db_path, cookie_id)

    # 拿 cookie 记录并解密
    cookie_row = database.get_cookie(db_path, cookie_id, user_id=user_id)
    if not cookie_row:
        _fail_run(db_path, run_id, f"cookie {cookie_id} 不存在或无权访问")
        return

    try:
        cookie_str = secret.decrypt_cookie(bytes(cookie_row["encrypted"]))
    except secret.SecretError as e:
        _fail_run(db_path, run_id, f"Cookie 解密失败: {e}")
        return

    _log("info", f"  └ cookie #{cookie_id} 解密成功（{len(cookie_str)} 字符）")

    # 已下载的 aweme_id 集合（增量去重）
    known_ids = database.list_known_aweme_ids(db_path, user_id)
    _log("info", f"  └ 已知 aweme_id: {len(known_ids)} 个（增量去重基线）")

    total_seen = 0
    new_count = 0
    skipped_count = 0
    failed_count = 0
    logs: list[dict[str, Any]] = []
    last_cursor: int | None = None
    nickname: str | None = None
    sec_uid: str | None = None

    # 第一步：拉收藏列表。两种后端走不同的函数：
    #   - tikhub：tikhub_client.fetch_user_collections（HTTP API）
    #   - jiji262：jiji262_collect_browser.collect_my_favorites_via_jiji262_cli
    #             （jiji262 CLI 子进程 + collect 模式）
    page_log: dict[str, Any] = {
        "page": 1,
        "ts": database.now(),
        "stage": f"fetch_user_collections_via_{method}",
    }
    _log("info", f"  ▶ 拉取收藏列表（后端={method}）…")
    try:
        if method == "jiji262":
            items = _fetch_via_jiji262(
                cookie_str, max_pages=max_pages,
                log_callback=_write_log,
            )
        else:  # 默认 / "tikhub"
            items = tikhub_client.fetch_user_collections(
                cookie_str,
                max_pages=max_pages,
                counts=count_per_page,
                start_page=start_page,
                api_key=api_key,
                log_callback=_write_log,
            )
    except Exception as e:
        _log("error", f"  ✕ 拉取失败: {type(e).__name__}: {e}")
        # jiji262 限流会走这里；tikhub 也走这里（外部包了 TikHubAPIError）
        page_log["error"] = str(e)
        logs.append(page_log)
        # Cookie 失效立刻终止（不要继续浪费 API 调用）
        msg_lower = str(e).lower()
        is_cookie_error = (
            "cookie" in msg_lower or "302" in str(e) or "401" in str(e) or "403" in str(e)
            or "sessionid" in msg_lower
        )
        if is_cookie_error:
            _finish_run(
                db_path, run_id,
                total_seen=total_seen, new_count=new_count,
                skipped_count=skipped_count, failed_count=failed_count,
                last_cursor=last_cursor,
                logs=logs,
                error=str(e),  # _fetch_via_jiji262 本身已经在 Python 文末包装人话错误
                success=False,
            )
            return
        _finish_run(
            db_path, run_id,
            total_seen=total_seen, new_count=new_count,
            skipped_count=skipped_count, failed_count=failed_count,
            last_cursor=last_cursor,
            logs=logs,
            error=f"拉取收藏失败: {e}",
            success=False,
        )
        return

    _log("info", f"  ✓ 拉到 {len(items)} 条收藏（method={method}）")

    page_log["count"] = len(items)
    logs.append(page_log)

    # 提取昵称 / sec_uid（首条 item.author 即可，仅取一次）
    if items and (not nickname or not sec_uid):
        first = items[0]
        author = first.get("author") if isinstance(first, dict) else None
        if isinstance(author, dict):
            if not nickname:
                nickname = author.get("nickname")
            if not sec_uid:
                sec_uid = author.get("sec_uid")

    if nickname:
        _log("info", f"  └ 首条作者: {nickname} (sec_uid={sec_uid})")

    # 第二步：逐个去重 + 入库 + 触发下载
    page_new = page_skipped = page_failed = 0
    _log("info", "  ▶ 逐条入库（去重 + create_bookmark + enqueue_download）…")
    for idx, item in enumerate(items, start=1):
        aweme_id = tikhub_client.extract_aweme_id(item)
        if not aweme_id:
            page_failed += 1
            continue
        total_seen += 1
        duration = tikhub_client.extract_duration_seconds(item)
        if aweme_id in known_ids:
            skipped_count += 1
            page_skipped += 1
            # 已存在的书签：如果是「之前没记时长」，这次顺手补上
            # （收藏同步是唯一能批量免费拿到 duration 的入口——aweme 元数据里自带）
            if duration:
                _backfill_duration(db_path, aweme_id, duration, _log)
            continue

        # 走已有 bookmark + download 链路
        share = tikhub_client.build_share_text(item)
        title = (item.get("desc") or "")[:500]
        try:
            bookmark_id = database.create_bookmark(
                db_path,
                url=f"https://www.douyin.com/video/{aweme_id}",
                title=title,
                type="video",
                share=share,
                method="jiji262",
                source_domain="douyin.com",
                duration=duration,
            )
            # 标记为已知 id（防本页内重复，也防后续页出现重复）
            known_ids.add(aweme_id)

            # 创建 download job 并触发后台下载
            _enqueue_download(
                db_path, download_dir, bookmark_id, share,
            )
            new_count += 1
            page_new += 1
            # 每 10 条 / 首次 / 最后一条 打一行进度
            if new_count == 1 or idx % 10 == 0 or idx == len(items):
                _log(
                    "info",
                    f"  └ 进度: {idx}/{len(items)} 新增={new_count}, "
                    f"跳过={skipped_count}, 失败={page_failed}",
                )
        except Exception as e:
            _log(
                "warn",
                f"创建 bookmark 失败 aweme_id={aweme_id}: {e}",
            )
            page_failed += 1

    failed_count += page_failed
    page_log["new"] = page_new
    page_log["skipped"] = page_skipped
    page_log["failed"] = page_failed

    # 持久化进度（让前端能看到滚动更新）
    database.update_sync_run(
        db_path, run_id,
        cursor=0,
        total_seen=total_seen,
        new_count=new_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        last_cursor=0,
        logs=json.dumps(logs, ensure_ascii=False),
    )

    _log(
        "info",
        f"✓ run #{run_id} 完成："
        f"total_seen={total_seen} new={new_count} skipped={skipped_count} failed={failed_count}",
    )

    _finish_run(
        db_path, run_id,
        total_seen=total_seen, new_count=new_count,
        skipped_count=skipped_count, failed_count=failed_count,
        last_cursor=last_cursor,
        logs=logs,
        error=None,
        success=True,
        nickname=nickname,
        sec_uid=sec_uid,
    )


# ────────────────────────────────────────────────────────────
# 内部 helpers
# ────────────────────────────────────────────────────────────

def _fetch_via_jiji262(
    cookie_str: str,
    *,
    max_pages: int = 5,
    log_callback=None,
) -> list[dict[str, Any]]:
    """拉收藏列表（jiji262 路径）。

    走 **jiji262 CLI 子进程 + ``mode: [collect]`` + ``link: [/user/self]``**。

    见 jiji262 仓 ``docs/collect-all-favorites.md``：这个组合下抖音收藏夹端点
    （``/aweme/v1/web/aweme/listcollection/`` / ``/aweme/v1/web/collects/list/``
    / ``/aweme/v1/web/collects/video/list/``）会被 jiji262 自己的 aiohttp 路径
    跑通，不会触发 ArgusSecurityPlugin。手动手册 §9 实测 114 秒 0 个 403。

    只取元数据（不下载媒体），CLI 会在 ``<output>/self/collect/<leaf>/<file>_data.json``
    落盘 aweme JSON；我们跑完后扫这些 JSON 拿到结构化数据。

    ``max_pages`` 对本路径不生效，保留参数仅为跟 tikhub 路径语义对齐。

    ``log_callback(level, source, msg)`` 可选 — 本函数始终 stderr 输出，
    调用方传进来的回调也一起写，用于 UI 实时看进度。
    """
    from . import jiji262_collect_browser

    print(
        "[collection]   └ jiji262 CLI 拉取（超时 300s）…",
        file=sys.stderr, flush=True,
    )
    return jiji262_collect_browser.collect_my_favorites_via_jiji262_cli(
        cookie_str=cookie_str,
        timeout_seconds=300,
        log_callback=log_callback,
    )


def _enqueue_download(db_path: Path, download_dir: Path, bookmark_id: int, share: str) -> None:
    """为新建的 bookmark 触发下载（与 routers/bookmarks.py 保持一致）。

    用 BackgroundTasks 不行（这个函数是从 worker 线程直接调的，没有 request context），
    所以这里直接走数据库 + 启动 daemon thread。
    """
    import uuid
    job_id = uuid.uuid4().hex[:12]
    database.create_job(db_path, {
        "id": job_id, "kind": "download",
        "bookmark_id": bookmark_id,
        "payload": '{"method":"jiji262","source":"collection_sync"}',
        "status": "pending",
    })

    threading.Thread(
        target=_safe_run_download,
        args=(db_path, download_dir, job_id, bookmark_id, share),
        daemon=True,
    ).start()


def _safe_run_download(db_path: Path, download_dir: Path, job_id: str,
                       bookmark_id: int, share: str) -> None:
    """在线程里跑下载；异常自己打日志，不冒泡。"""
    from . import jobs as _jobs
    try:
        _jobs.process_video_download(
            db_path, download_dir, job_id, bookmark_id, share, "jiji262", None,
        )
    except Exception as e:
        print(
            f"[collection] 后台下载异常: {type(e).__name__}: {e}\n"
            f"{traceback.format_exc()}",
            file=sys.stderr, flush=True,
        )


def _finish_run(
    db_path: Path,
    run_id: int,
    *,
    total_seen: int,
    new_count: int,
    skipped_count: int,
    failed_count: int,
    last_cursor: int | None,
    logs: list[dict[str, Any]],
    error: str | None,
    success: bool,
    nickname: str | None = None,
    sec_uid: str | None = None,
) -> None:
    """收尾：写 done/failed 状态，更新 cookie 元数据。"""
    status = "done" if success else "failed"
    database.update_sync_run(
        db_path, run_id,
        status=status,
        total_seen=total_seen,
        new_count=new_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        last_cursor=last_cursor,
        logs=json.dumps(logs, ensure_ascii=False),
        error=error,
        finished_at=database.now(),
    )
    if success:
        # 拿 run 拿 cookie_id
        run = database.get_sync_run(db_path, run_id)
        if run:
            database.mark_cookie_synced(
                db_path, run["cookie_id"],
                nickname=nickname, sec_uid=sec_uid,
            )


def _fail_run(db_path: Path, run_id: int, msg: str, source: str = "collection") -> None:
    """直接 fail（用于启动阶段的错误）。

    同时把失败原因追加到 log_lines，让 UI 能看到。
    """
    now = database.now()
    database.append_sync_log(db_path, run_id, "error", source, msg)
    database.update_sync_run(
        db_path, run_id,
        status="failed",
        error=msg,
        started_at=now,
        finished_at=now,
    )
