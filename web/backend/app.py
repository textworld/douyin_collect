"""FastAPI app: 拾光 · Douyin Collect Web

路由分组（按职责拆分到 routers/）：
- /api/auth/*           登录、设置、当前用户 → routers/auth.py
- /api/bookmarks/*      书签 CRUD + 抓 metadata → routers/bookmarks.py
- /api/lists            列表 → routers/lists.py
- /api/tags             标签 → routers/tags.py
- /api/files/{id}       本地文件下载 → routers/files.py
- /api/config           配置信息 → routers/config.py
- /api/jobs             任务状态 → routers/jobs.py
- /api/tokens           API tokens → routers/tokens.py
- /api/agents           Agents 管理 → routers/agents.py
- /api/tasks            Download Tasks → routers/agents.py
- /api/collection/*     收藏同步（TikHub fetch_user_collection_videos）→ routers/collection.py
- /mcp                  MCP JSON-RPC → routers/mcp.py
- /                     前端 SPA（构建产物在 web/frontend/dist）
"""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import database, oss
from .deps import ALLOWED_ORIGINS, DB_PATH, STATIC_DIR
from .routers import (
    agents,
    asr,
    auth,
    backups,
    bookmarks,
    collection,
    config,
    files,
    import_export,
    jobs,
    lists,
    mcp,
    oss_settings,
    settings,
    tags,
    tokens,
)

# ─── 启动 / 关闭 ─────────────────────────────────────


def _start_backup_scheduler() -> None:
    """启动每日定时备份线程（幂等，模块内有 _scheduler_started 保护）。

    备份内容 = DB 一致性快照 + fernet.key，上传到 OSS 的 backups/ 前缀。
    """
    from . import backup

    try:
        backup.start_scheduler(DB_PATH)
    except Exception as e:
        print(f"[lifespan] 定时备份启动失败（不影响主服务）：{e}", flush=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动：初始化 DB + OSS 配置行（DB 优先，若存在则覆盖 .env 快照）
    database.init_db(DB_PATH)
    database.init_oss_settings(DB_PATH)
    oss.reload_from_db(DB_PATH)
    # 数据迁移：历史 oss_url (完整 URL) 转成 key（需要 OSS 配置已加载）
    database._migrate_oss_urls_to_keys(DB_PATH)
    # 启动时恢复上次未完成的下载 job（pending + running）
    _resume_pending_jobs()
    # 启动时为所有「未下载」的视频书签自动创建 download job
    _enqueue_undownloaded_bookmarks()
    # 启动后台守护线程：定时扫描 pending jobs，对「未启动 worker」的重新触发
    _start_pending_jobs_watcher()
    # 启动每日定时备份（默认 UTC 19:00 = 北京时间次日 03:00，保留最近 30 份）
    # 之前漏接了，导致自动备份停摆了一个月（OSS 上最新备份还是 9/17 的）
    _start_backup_scheduler()
    yield
    # 关闭：停掉 pending-jobs-watcher，避免关闭后线程继续扫库
    # （生产：uvicorn reload / 优雅退出时不留后台线程；测试：TestClient
    #   退出后 watcher 不会泄漏到下一个测试的临时 DB）
    _WATCHER_STOP_EVENT.set()


def _resume_pending_jobs() -> None:
    """服务启动时恢复历史遗留的 pending download job。

    背景：用户新建视频书签时会立即入队一个 download job 并 add_task 启动线程。
    如果服务在 job 还没结束时被重启，那个 job 会一直卡在 'pending' 状态，
    因为没有代码在启动时重新触发它。本函数扫描所有 pending download job，
    按 payload 里的 method 重新启动 process_video_download。

    注意：
    - 跳过 fetch_meta / transcribe 类型的 job（它们通常在书签刚创建时入队，
      阻塞也无明显副作用，暂不自动恢复）
    - running 状态的 job 一律标记为 failed（其处理线程已经随旧服务死了）
    """
    import threading

    from .deps import DOWNLOAD_DIR
    from .jobs import process_video_download

    pending_rows = database.list_jobs(DB_PATH, status="pending", kind="download", limit=500)
    running_rows = database.list_jobs(DB_PATH, status="running", kind="download", limit=500)

    # 先把上次没跑完的 running 标成 failed
    for r in running_rows:
        try:
            database.update_job(
                DB_PATH, r["id"],
                status="failed",
                finished_at=database.now(),
                error="服务重启导致任务中断；请手动重试。",
            )
        except Exception as e:
            print(f"[lifespan] failed to mark orphan running job {r['id']}: {e}", flush=True)

    if not pending_rows:
        print(f"[lifespan] resume: 0 pending download jobs to restart (killed {len(running_rows)} orphan running)", flush=True)
        return

    resumed = 0
    skipped_no_bm = 0
    skipped_no_share = 0
    for row in pending_rows:
        bid = row.get("bookmark_id")
        if not bid:
            continue
        bm = database.get_bookmark(DB_PATH, bid)
        if not bm:
            skipped_no_bm += 1
            try:
                database.update_job(
                    DB_PATH, row["id"],
                    status="failed",
                    finished_at=database.now(),
                    error="bookmark 已被删除",
                )
            except Exception:
                pass
            continue
        share = bm.get("share") or bm.get("url") or ""
        if not share:
            skipped_no_share += 1
            try:
                database.update_job(
                    DB_PATH, row["id"],
                    status="failed",
                    finished_at=database.now(),
                    error="bookmark 缺少 share/url",
                )
            except Exception:
                pass
            continue

        # 解析 method（payload 里的优先，否则用 bookmark.method）
        method = "jiji262"
        try:
            payload = row.get("payload")
            if payload:
                import json as _json
                pl = _json.loads(payload)
                if pl.get("method"):
                    method = pl["method"]
        except Exception:
            pass
        if not method or method not in ("tikhub", "jiji262"):
            method = bm.get("method") or "jiji262"

        def _run(_bid=bid, _job=row["id"], _share=share, _method=method):
            try:
                process_video_download(
                    DB_PATH, DOWNLOAD_DIR, _job,
                    _bid, _share, _method, None,
                )
            except Exception as e:
                try:
                    database.update_job(
                        DB_PATH, _job,
                        status="failed",
                        finished_at=database.now(),
                        error=f"resume worker crashed: {type(e).__name__}: {e}",
                    )
                except Exception:
                    pass

        threading.Thread(target=_run, daemon=True, name=f"resume-{row['id']}").start()
        resumed += 1

    print(
        f"[lifespan] resume: restarted {resumed} pending download jobs "
        f"(no-bookmark={skipped_no_bm}, no-share={skipped_no_share}); "
        f"killed {len(running_rows)} orphan running",
        flush=True,
    )


def _enqueue_undownloaded_bookmarks(batch_size: int = 0) -> None:
    """服务启动时为「还没下载过」的视频书签自动创建 download job。

    「还没下载过」定义：bookmark.type='video' 且 oss_url 为空（未上传过 OSS）。
    为什么需要这个：
        以前服务重启后只会恢复 *已存在且 pending* 的 job。如果一个视频
        bookmark 在创建时未被处理（接口过快 / 中途进程重启 / 成功后又手动
        释放本地文件）则这个 bookmark 永远不会被下完。

    行为：
        1. 查询所有「未下载」的视频 bookmark
        2. 对「还没 pending / running download job」的书签创建新 job
        3. 立即启动 daemon 线程跑 process_video_download
        4. 全局并发限流依旧由 jobs._download_semaphore 负责（默认 2）
        5. method 选 jiji262（与一键重试一致；个别用户手动改过的 bookmark 后续重试时会调到 jiji262）

    线程问题：
        一次性创建几百个 job 并不耗费额外资源，因为：
        - 每个 daemon 线程创建后立刻 _wait_for_download_slot 并阻塞（不占 CPU）
        - jobs._download_semaphore 默认上限 2，637 个 job 会在队列里等候
        - agent / douyin_download 一次性也只接 1-2 个下载请求
        所以实际并发不会随「待下载」 bookmark 数量增长而增長。

    Args:
        batch_size: 一次扫描多少个候选 bookmark。默认 0（不限制）。
                    传负数也视为不限制。
    """
    import threading
    import uuid as _uuid

    from .deps import DOWNLOAD_DIR
    from .jobs import process_video_download

    # 查所有「未下载」视频 bookmark（oss_url 为空）。
    candidates = database.list_bookmarks_undownloaded(DB_PATH, limit=batch_size)
    if not candidates:
        print("[lifespan] auto-enqueue: 0 undownloaded video bookmarks", flush=True)
        return

    # 一次取出所有「有任何 download job」的 bookmark_id（包括失败/成功/进行中），
    # 避免对「已失败过」的书签重入队列。失败过的书签需要用户手动点重试，
    # 否则会导致 jiji262 刷屏失败、monitor/jobs 看不到运行中的 job。
    attempted = database.bookmarks_with_any_download_job(DB_PATH)

    # 过滤出「从未尝试过下载」的书签
    enqueued = 0
    skipped_attempted = 0
    skipped_no_share = 0
    for bm in candidates:
        bid = bm["id"]
        share = bm.get("share") or bm.get("url") or ""
        if not share:
            skipped_no_share += 1
            continue
        # 如果已有任何 download job（包括 done / failed），跳过
        if bid in attempted:
            skipped_attempted += 1
            continue
        # method 优先使用全局 download_method 设置（用户改设置后立即生效）。
        # bookmark.method 作为后备（手动创建时手动指定过）。
        method = database.get_app_setting(DB_PATH, "download_method", default="jiji262")
        if method not in ("tikhub", "jiji262"):
            method = bm.get("method") or "jiji262"
        if method not in ("tikhub", "jiji262"):
            method = "jiji262"

        new_id = _uuid.uuid4().hex[:12]
        database.create_job(
            DB_PATH,
            {
                "id": new_id,
                "kind": "download",
                "bookmark_id": bid,
                "payload": f'{{"method":"{method}","auto_resume":true}}',
                "status": "pending",
                "progress": 0,
            },
        )

        def _run(_bid=bid, _job=new_id, _share=share, _method=method):
            try:
                process_video_download(
                    DB_PATH, DOWNLOAD_DIR, _job,
                    _bid, _share, _method, None,
                )
            except Exception as e:
                try:
                    database.update_job(
                        DB_PATH, _job,
                        status="failed",
                        finished_at=database.now(),
                        error=f"auto-enqueue worker crashed: {type(e).__name__}: {e}",
                    )
                except Exception:
                    pass

        threading.Thread(target=_run, daemon=True, name=f"auto-enq-{new_id}").start()
        enqueued += 1

    print(
        f"[lifespan] auto-enqueue: created {enqueued} download jobs for undownloaded video bookmarks "
        f"(scanned={len(candidates)}, skipped-attempted={skipped_attempted}, no-share={skipped_no_share}, batch={'all' if not batch_size else batch_size})",
        flush=True,
    )


# ─── 定时唤醒器 ────────────────────────────────────


# 模块级 watcher 停止事件（让测试能优雅退出守护循环）
_WATCHER_STOP_EVENT = threading.Event()


def _start_pending_jobs_watcher() -> None:
    """启动后台守护线程：周期性扫描 pending download jobs，确保都有 daemon 线程跑。

    触发原因：
        1. 以前启动时只在 lifespan 里跑一次，但如果以后一个进程被系统 kill
           （OOM、背后重启），pending job 永远不会被激活
        2. _enqueue_undownloaded_bookmarks 只在 lifespan 里跑，之后手动
           / 批量入的 bookmark 创建的 daemon 线程可能中途退出
        3. 测试 / 调试场景下手动修改 DB 时也需要个“主动推进器”
    默认 60s 扫一次，间隔可调。
    """
    import os as _os

    # 重置 stop event（多次启动 watcher 的场景）
    _WATCHER_STOP_EVENT.clear()

    raw = _os.environ.get("DOUYIN_PENDING_RESCAN_INTERVAL", "30").strip()
    try:
        interval = float(raw)
    except ValueError:
        interval = 30.0
    interval = max(5.0, interval)  # 下限 5s，避免 刷屏/频繁全表扫
    threading.Thread(
        target=_periodic_resume_pending_jobs,
        args=(interval,),
        daemon=True,
        name="pending-jobs-watcher",
    ).start()
    print(f"[lifespan] pending-jobs-watcher started (interval={interval}s)", flush=True)


def _scan_pending_jobs_once(
        cooldown_state: dict[str, float] | None = None,
        cooldown_sec: float = 300.0,
) -> dict:
    """扫一轮 pending download jobs，为卡死的 pending 启动 daemon 线程。

    Args:
        cooldown_state: 可选的 {job_id: 上次重启时间} 外部字典。如果提供，
            同一个 job 在 cooldown_sec 内不会重复重启。
        cooldown_sec: 冷却秒数，默认 300s（5 分钟）。

    Returns:
        {"scanned": int, "restarted": int, "skipped-running": int,
         "skipped-no-bm": int, "skipped-cooldown": int}
    """
    import json as _json
    import threading
    import time

    from .deps import DOWNLOAD_DIR
    from .jobs import process_video_download

    if cooldown_state is None:
        cooldown_state = {}

    def _tracked_job_ids() -> set[str]:
        names = (t.name for t in threading.enumerate() if t.is_alive())
        out: set[str] = set()
        for n in names:
            if "-" in n and (
                n.startswith("resume-")
                or n.startswith("auto-enq-")
                or n.startswith("download-")
            ):
                out.add(n.rsplit("-", 1)[1])
        return out

    pending_rows = database.list_jobs(DB_PATH, status="pending", kind="download", limit=500)
    if not pending_rows:
        return {"scanned": 0, "restarted": 0, "skipped-running": 0,
                "skipped-no-bm": 0, "skipped-cooldown": 0}

    already = _tracked_job_ids()
    now_mono = time.monotonic()
    # 清理过期冷却
    cutoff = now_mono - cooldown_sec
    stale_ids = [j for j, t in cooldown_state.items() if t < cutoff]
    for j in stale_ids:
        cooldown_state.pop(j, None)

    restarted = 0
    skipped_running = 0
    skipped_no_bm = 0
    skipped_cooldown = 0
    for row in pending_rows:
        jid = row["id"]
        if jid in already:
            skipped_running += 1
            continue
        if jid in cooldown_state:
            age = now_mono - cooldown_state[jid]
            if age < cooldown_sec:
                skipped_cooldown += 1
                continue
        bid = row.get("bookmark_id")
        if not bid:
            continue
        bm = database.get_bookmark(DB_PATH, bid)
        if not bm:
            skipped_no_bm += 1
            try:
                database.update_job(
                    DB_PATH, jid,
                    status="failed",
                    finished_at=database.now(),
                    error="watcher 发现 bookmark 已被删除",
                )
            except Exception:
                pass
            continue
        share = bm.get("share") or bm.get("url") or ""
        if not share:
            skipped_no_bm += 1
            try:
                database.update_job(
                    DB_PATH, jid,
                    status="failed",
                    finished_at=database.now(),
                    error="bookmark 缺少 share/url",
                )
            except Exception:
                pass
            continue
        method = "jiji262"
        try:
            payload = row.get("payload")
            if payload:
                pl = _json.loads(payload)
                if pl.get("method") in ("tikhub", "jiji262"):
                    method = pl["method"]
        except Exception:
            pass

        def _run(_job=jid, _share=share, _method=method, _bid=bid):
            try:
                process_video_download(
                    DB_PATH, DOWNLOAD_DIR, _job,
                    _bid, _share, _method, None,
                )
            except Exception as e:
                try:
                    database.update_job(
                        DB_PATH, _job,
                        status="failed",
                        finished_at=database.now(),
                        error=f"watcher worker crashed: {type(e).__name__}: {e}",
                    )
                except Exception:
                    pass

        threading.Thread(
            target=_run,
            daemon=True,
            name=f"download-{jid}",
        ).start()
        cooldown_state[jid] = time.monotonic()
        restarted += 1

    return {"scanned": len(pending_rows), "restarted": restarted,
            "skipped-running": skipped_running, "skipped-no-bm": skipped_no_bm,
            "skipped-cooldown": skipped_cooldown}


def _periodic_resume_pending_jobs(interval_sec: float) -> None:
    """守护循环：每 interval_sec 秒调用一次 _scan_pending_jobs_once。

    支持优雅退出：通过模块级 _WATCHER_STOP_EVENT，daemon 线程会在 sleep
    期间被打断。
    """

    cooldown_state: dict[str, float] = {}

    while not _WATCHER_STOP_EVENT.is_set():
        try:
            stats = _scan_pending_jobs_once(
                cooldown_state=cooldown_state,
                cooldown_sec=300.0,
            )
            if stats["restarted"] or stats["skipped-running"] or stats["skipped-no-bm"] or stats["skipped-cooldown"]:
                print(
                    f"[watcher] pending={stats['scanned']} restarted={stats['restarted']} "
                    f"skipped-running={stats['skipped-running']} skipped-no-bm={stats['skipped-no-bm']} "
                    f"skipped-cooldown={stats['skipped-cooldown']}",
                    flush=True,
                )
        except Exception as e:
            print(f"[watcher] loop error: {type(e).__name__}: {e}", flush=True)
        # 等下一次扫描。wait() 会在 _WATCHER_STOP_EVENT.set() 时立即返回。
        if _WATCHER_STOP_EVENT.wait(interval_sec):
            break


# ─── FastAPI app ────────────────────────────────────

app = FastAPI(title="Douyin Collect Web", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── 挂载 routers ──────────────────────────────────
# 注意顺序：固定路径（/api/tokens）要在动态路径（/api/bookmarks/{id}）之前注册
# 否则静态路径会被动态捕获。FastAPI 按注册顺序匹配。
app.include_router(auth.router)
app.include_router(config.router)
app.include_router(lists.router)
app.include_router(tags.router)
app.include_router(jobs.router)
app.include_router(files.router)
app.include_router(tokens.router)
app.include_router(agents.router)
app.include_router(bookmarks.router)
app.include_router(asr.router)
app.include_router(asr.asr_router)
app.include_router(import_export.router)
app.include_router(backups.router)
app.include_router(oss_settings.router)
app.include_router(mcp.router)
app.include_router(collection.router)
app.include_router(settings.router)


# ─── 静态前端（SPA 回退） ────────────────────────────

if STATIC_DIR.exists() and (STATIC_DIR / "index.html").exists():
    # 把 dist/ 挂在 /assets，根目录留给 SPA 接管
    app.mount(
        "/assets",
        StaticFiles(directory=str(STATIC_DIR / "assets")),
        name="assets",
    )

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        """SPA fallback：非 /api/* 的路径都返回 index.html。"""
        from fastapi.responses import FileResponse

        # API 路径不应走到这里（前面 router 已处理）；保险起见再挡一下
        if full_path.startswith("api/") or full_path.startswith("mcp"):
            from fastapi import HTTPException

            raise HTTPException(404, "Not Found")
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/", include_in_schema=False)
    async def root_index():
        from fastapi.responses import FileResponse

        return FileResponse(str(STATIC_DIR / "index.html"))
