"""Jobs router: 任务状态查询 + 日志 + 重试/删除。"""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .. import auth, database
from ..deps import DB_PATH
from ..schemas import JobLogView, job_view

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


# ─── Agent 上报接口 ─────────────────────────────────────
# 供外部 agent（远程的 agents/agent.py、 jiji262 子进程、 命令行等）上传详细错误。
# body 里各项都是可选的，填写哪些就写哪些。
class AgentReport(BaseModel):
    source: str | None = Field(None, description="上报源，如 'jiji262' / 'cli' / 'agent'")
    error: str | None = Field(None, description="错误描述（一行总结）")
    stdout: str | None = Field(None, description="子进程 stdout（可很大）")
    stderr: str | None = Field(None, description="子进程 stderr")
    traceback: str | None = Field(None, description="完整 Python traceback")
    extra: str | None = Field(None, description="其他需要补充的上下文（环境变量 / 依赖版本等）")


@router.post("/{job_id}/agent-report")
def agent_report(
    job_id: str,
    body: AgentReport,
    _user: dict = Depends(auth.get_current_user_or_token),
) -> dict:
    """Agent 上报下载失败的完整上下文。

    场景：外部 agent (CLI / 远程 agent) 下载失败，把 traceback + stdout + stderr + 环境信息
    推送到服务器。服务器会把这些拼到 jobs.full_error 里供 UI 展示，同时也可以报一行
    error 指向错误原因。

    body 字段都是可选的。传什么就拼什么。
    """
    job = database.get_job(DB_PATH, job_id)
    if not job:
        raise HTTPException(404, "job not found")

    # 1) 把详细上下文拼成 full_error
    sections: list[str] = []
    if body.source:
        sections.append(f"=== source: {body.source} ===")
    if body.traceback:
        sections.append(f"--- Traceback ---\n{body.traceback}")
    if body.stdout:
        # 截后 8000 字符（4 KB × 2）防爆库
        so = body.stdout if len(body.stdout) <= 8000 else ("...[截断]...\n" + body.stdout[-8000:])
        sections.append(f"--- stdout (last 8KB) ---\n{so}")
    if body.stderr:
        se = body.stderr if len(body.stderr) <= 4000 else ("...[截断]...\n" + body.stderr[-4000:])
        sections.append(f"--- stderr (last 4KB) ---\n{se}")
    if body.extra:
        sections.append(f"--- extra ---\n{body.extra}")
    full_error = "\n\n".join(sections) if sections else None

    # 2) 记一行 job_log（快速可读）
    if body.error:
        database.append_job_log(
            DB_PATH, job_id,
            f"[{body.source or 'agent'}] {body.error}",
            level="error",
        )

    # 3) 更新 jobs.full_error（保留原内容，拼接到后面）
    update = {}
    if full_error:
        prev = job.get("full_error") or ""
        if prev:
            update["full_error"] = prev + "\n\n" + full_error
        else:
            update["full_error"] = full_error
    if body.error and not job.get("error"):
        update["error"] = body.error
    if update:
        database.update_job(DB_PATH, job_id, **update)

    return {"ok": True, "appended_chars": len(full_error) if full_error else 0}


@router.get("", response_model=dict)
def list_jobs_endpoint(
    status: str | None = Query(None, description="pending/running/done/failed"),
    kind: str | None = Query(None, description="download/fetch_meta/transcribe"),
    limit: int = Query(500, ge=1, le=2000),
    _user: dict = Depends(auth.get_current_user),
):
    """列出 jobs。

    返回结构：{"jobs": [...], "counts": {"running": N, "pending": N, "done": N, "failed": N, "all": N}}
    其中 ``counts`` 是全数据库（不限 limit）的状态计数，UI 可以用它显示
    完整的状态分布；``jobs`` 是当前分页供表格展示。

    过滤 status 时，无视 limit（返回该 status 的全部 jobs），避免“完成
    有 684 个但列表里没有”的迷惑。
    """
    # 如果指定了 status filter，限制该 status 的输出
    if status:
        effective_limit = min(limit, 5000)
    else:
        effective_limit = limit
    rows = database.list_jobs(DB_PATH, limit=effective_limit, status=status, kind=kind)
    counts_raw = database.count_jobs_by_status(DB_PATH, kind=kind)
    counts = {
        "running": counts_raw.get("running", 0),
        "pending": counts_raw.get("pending", 0),
        "done":    counts_raw.get("done", 0),
        "failed":  counts_raw.get("failed", 0),
    }
    counts["all"] = sum(counts.values())
    return {"jobs": [job_view(r) for r in rows], "counts": counts}


@router.post("/clear-failed")
def clear_failed_jobs(
    kind: str | None = Query(None, description="download/fetch_meta/transcribe；不传则全部"),
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """一键清理所有 ``status='failed'`` 的 job 记录。

    用途：服务器重启 / cookies 过期后会堆积大量「明确已经坏了」的 download job，
    手动一条条清理太累，本接口一键清掉（连带 ``job_logs``）。

    限制：只能清 ``failed``，不能清 ``pending`` / ``running`` / ``done``。
    完成（done）状态的 job 保留可作为「下载历史」备查。

    Returns
    -------
    {
        'deleted': N,           # 实际删除的 job 数
        'kind': str | None,     # 过滤的 job kind（None 表示全部）
    }
    """
    deleted = database.delete_jobs_by_status(DB_PATH, "failed", kind=kind)
    print(
        f"[jobs] clear-failed by user={_user['id']} kind={kind or '*'}: deleted {deleted}",
        flush=True,
    )
    return {"deleted": deleted, "kind": kind}


@router.get("/{job_id}")
def get_job_endpoint(
    job_id: str,
    _user: dict = Depends(auth.get_current_user),
):
    job = database.get_job(DB_PATH, job_id)
    if not job:
        raise HTTPException(404, "job not found")
    return job_view(job)


@router.get("/{job_id}/logs", response_model=list[JobLogView])
def get_job_logs(
    job_id: str,
    _user: dict = Depends(auth.get_current_user),
):
    job = database.get_job(DB_PATH, job_id)
    if not job:
        raise HTTPException(404, "job not found")
    return [JobLogView(**r) for r in database.list_job_logs(DB_PATH, job_id)]


@router.post("/retry-failed")
def retry_all_failed_downloads(
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """一键重试所有 ``status='failed'`` 且 ``kind='download'`` 的 job。

    行为：
      - 按 bookmark_id 去重，每个书签只重试一次
      - 跳过已有 running / pending download job 的书签（避免并发造重）
      - 全部使用 ``method='jiji262'``（同 ``/{job_id}/retry`` 的语义）
      - 各 job 独立异步运行，线程独立（全局并发限流由 ``jobs.process_video_download``
        内的 ``_download_semaphore`` 接管，不会在本函数里同时启动过多下载）

    Returns
    -------
    {
      'created': N,         # 新创建的 retry job 数
      'skipped_active': M,  # 因为已有 running/pending job 被跳过的书签数
      'skipped_missing': K, # 书签本身已删除的书签数
      'bookmark_ids': [id, ...]   # 实际创建了重试 job 的书签 ID
    }
    """
    import threading

    from ..deps import DOWNLOAD_DIR
    from ..jobs import process_video_download

    failed_rows = database.bookmarks_with_failed_download_jobs(DB_PATH)
    active_ids = database.bookmarks_with_active_download_job(DB_PATH)

    bookmark_ids: list[int] = []
    skipped_active = 0
    skipped_missing = 0

    for row in failed_rows:
        bid = row["bookmark_id"]
        if bid in active_ids:
            skipped_active += 1
            continue
        bm = database.get_bookmark(DB_PATH, bid)
        if not bm:
            skipped_missing += 1
            continue
        share = bm.get("share") or bm.get("url") or ""
        if not share:
            skipped_missing += 1
            continue

        new_id = uuid.uuid4().hex[:12]
        database.create_job(
            DB_PATH,
            {
                "id": new_id,
                "kind": "download",
                "bookmark_id": bid,
                "payload": json.dumps({"method": "jiji262", "bulk_retry": True}),
                "status": "pending",
                "progress": 0,
            },
        )
        bookmark_ids.append(bid)

        # 各 job 独立线程、并发限流交给 process_video_download 里的信号量
        def _run(_bid=bid, _job=new_id, _share=share):
            try:
                process_video_download(DB_PATH, DOWNLOAD_DIR, _job,
                                       _bid, _share, "jiji262", None)
            except Exception as e:
                # process_video_download 内部已经 catch；但万一 threading 层出问题
                try:
                    database.update_job(
                        DB_PATH, _job,
                        status="failed",
                        error=f"bulk_retry worker crashed: {type(e).__name__}: {e}",
                    )
                except Exception:
                    pass

        threading.Thread(target=_run, daemon=True).start()

    return {
        "created": len(bookmark_ids),
        "skipped_active": skipped_active,
        "skipped_missing": skipped_missing,
        "bookmark_ids": bookmark_ids,
    }


@router.post("/enqueue-undownloaded")
def enqueue_undownloaded_endpoint(
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """手动为所有「待下载」的视频 bookmark 创建 download job。

    「待下载」= oss_url 为空 的 video bookmark。
    与 lifespan 里自动跑的 _enqueue_undownloaded_bookmarks 不同：
      - 手动按钮调这里的路径，*不跳过*已失败过的 bookmark（用户主动点说明
        同意重试，即使以前失败过）。
      - 仍然跳过“已有 active (pending/running) download job”的，避免并发造重。
      - 强制 method=jiji262（同 retry 语义）。
      - 跳过无 share / url 的书签。

    Returns
    -------
    {
      'created': N,            # 新创建的 download job 数
      'skipped_active': M,     # 因已有 active job 被跳过的书签数
      'skipped_no_share': K,   # 因 share 为空被跳过的书签数
      'bookmark_ids': [id, ...]
    }
    """
    import threading

    from ..deps import DOWNLOAD_DIR
    from ..jobs import process_video_download

    candidates = database.list_bookmarks_undownloaded(DB_PATH, limit=0)
    active_ids = database.bookmarks_with_active_download_job(DB_PATH)

    bookmark_ids: list[int] = []
    skipped_active = 0
    skipped_no_share = 0

    # 用全局 download_method（不硬编码 jiji262；用户改了立即生效）
    method = database.get_app_setting(DB_PATH, "download_method", default="jiji262")
    if method not in ("tikhub", "jiji262"):
        method = "jiji262"

    for bm in candidates:
        bid = bm["id"]
        if bid in active_ids:
            skipped_active += 1
            continue
        share = bm.get("share") or bm.get("url") or ""
        if not share:
            skipped_no_share += 1
            continue

        new_id = uuid.uuid4().hex[:12]
        database.create_job(
            DB_PATH,
            {
                "id": new_id,
                "kind": "download",
                "bookmark_id": bid,
                "payload": json.dumps({"method": method, "manual_enqueue": True}),
                "status": "pending",
                "progress": 0,
            },
        )
        bookmark_ids.append(bid)

        def _run(_bid=bid, _job=new_id, _share=share, _method=method):
            try:
                process_video_download(DB_PATH, DOWNLOAD_DIR, _job,
                                       _bid, _share, _method, None)
            except Exception as e:
                try:
                    database.update_job(
                        DB_PATH, _job,
                        status="failed",
                        finished_at=database.now(),
                        error=f"enqueue-undownloaded worker crashed: {type(e).__name__}: {e}",
                    )
                except Exception:
                    pass

        threading.Thread(
            target=_run, daemon=True, name=f"enqueue-undl-{new_id}"
        ).start()

    return {
        "created": len(bookmark_ids),
        "skipped_active": skipped_active,
        "skipped_no_share": skipped_no_share,
        "bookmark_ids": bookmark_ids,
    }


@router.post("/cancel-pending")
def cancel_all_pending(
    kind: str | None = Query(None, description="download/fetch_meta/transcribe；不传则全部"),
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """一键取消所有 ``status='pending'`` 的 job。

    行为：
      - 将所有 pending job 标记为 ``status='failed'``，``error='用户取消'``，
        ``finished_at=now()``
      - running job 不动（不能安全中断 jiji262 下载子进程）
      - daemon 线程上正在等待 semaphore 的，会进入 process_video_download
        后看到 status 已经是 failed（被另一路径 update），自然退出

    Returns
    -------
    {'cancelled': N, 'kind': str|None}
    """
    now = database.now()
    with database.conn_ctx(DB_PATH) as conn:
        if kind:
            cur = conn.execute(
                "UPDATE jobs SET status='failed', error=?, finished_at=?, "
                "        updated_at=? "
                "WHERE status='pending' AND kind=?",
                ("用户取消", now, now, kind),
            )
        else:
            cur = conn.execute(
                "UPDATE jobs SET status='failed', error=?, finished_at=?, "
                "        updated_at=? "
                "WHERE status='pending'",
                ("用户取消", now, now),
            )
        cancelled = cur.rowcount
    return {"cancelled": cancelled, "kind": kind}


@router.post("/{job_id}/retry")
def retry_job(
    job_id: str,
    _user: dict = Depends(auth.get_current_user),
):
    """重新入队失败的 job（创建一条新 job，老的保留作历史）。

    注意：重试时 download 类型 job 强制走 **jiji262**，不沿用 bookmark 里存的
    ``method``。原因：jiji262 是当前唯一可靠的下载路径（TikHub 限流后经常
    报 400），用户从「Jobs Monitor Page」点重试时的诉求是“跑通”，不是“再用
    上次那个跑不通的方法”。
    """
    old = database.get_job(DB_PATH, job_id)
    if not old:
        raise HTTPException(404, "job not found")
    if old["status"] not in ("failed", "done"):
        raise HTTPException(400, f"job 状态是 {old['status']}，无需重试")
    if not old.get("bookmark_id"):
        raise HTTPException(400, "job 没有关联 bookmark，无法重试")
    # 创建一条新的同类型 job，触发 worker；payload 沿用
    new_id = uuid.uuid4().hex[:12]
    database.create_job(DB_PATH, {
        "id": new_id,
        "kind": old["kind"],
        "bookmark_id": old["bookmark_id"],
        "payload": old.get("payload"),
        "status": "pending",
        "progress": 0,
    })
    # 异步触发 worker（与创建 job 的 router 同款逻辑）
    import threading

    from ..deps import DOWNLOAD_DIR
    from ..jobs import process_metadata_fetch, process_transcribe, process_video_download

    def _run():
        try:
            if old["kind"] == "download":
                # 重新拉 bookmark 取 share（避免从 job 里读旧字段）
                bm = database.get_bookmark(DB_PATH, old["bookmark_id"])
                if not bm:
                    database.update_job(DB_PATH, new_id, status="failed",
                                        error="bookmark 已被删除")
                    return
                # 重试用全局 download_method（用户改设置后立即生效）。
                # 不再硬编码 jiji262——让全局设置说了算。
                retry_method = database.get_app_setting(DB_PATH, "download_method", default="jiji262")
                if retry_method not in ("tikhub", "jiji262"):
                    retry_method = "jiji262"
                # api_key=None（让 douyin_download 自己读 ~/.config/tikhub/key，jiji262 不需）。
                process_video_download(DB_PATH, DOWNLOAD_DIR, new_id,
                                       bm["id"], bm.get("share") or bm.get("url") or "",
                                       retry_method, None)
            elif old["kind"] == "fetch_meta":
                bm = database.get_bookmark(DB_PATH, old["bookmark_id"])
                if not bm or not bm.get("url"):
                    database.update_job(DB_PATH, new_id, status="failed",
                                        error="bookmark 或 url 不存在")
                    return
                process_metadata_fetch(DB_PATH, new_id, bm["id"], bm["url"])
            elif old["kind"] == "transcribe":
                process_transcribe(DB_PATH, new_id, old["bookmark_id"])
            else:
                database.update_job(DB_PATH, new_id, status="failed",
                                    error=f"未知 kind={old['kind']}")
        except Exception as e:
            database.update_job(DB_PATH, new_id, status="failed",
                                error=f"retry worker crashed: {type(e).__name__}: {e}")

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "new_job_id": new_id}


@router.delete("/{job_id}")
def delete_job(
    job_id: str,
    _user: dict = Depends(auth.get_current_user),
):
    job = database.get_job(DB_PATH, job_id)
    if not job:
        raise HTTPException(404, "job not found")
    if job["status"] in ("running", "pending"):
        raise HTTPException(400, "进行中的 job 不能删除（先取消或等待）")
    database.delete_job(DB_PATH, job_id)
    return {"ok": True}
