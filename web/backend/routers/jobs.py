"""Jobs router: 任务状态查询 + 日志 + 重试/删除。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import auth, database
from ..deps import DB_PATH
from ..schemas import JobLogView, job_view

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("", response_model=list)
def list_jobs_endpoint(
    status: str | None = Query(None, description="pending/running/done/failed"),
    kind: str | None = Query(None, description="download/fetch_meta/transcribe"),
    limit: int = Query(100, ge=1, le=500),
    _user: dict = Depends(auth.get_current_user),
):
    rows = database.list_jobs(DB_PATH, limit=limit, status=status, kind=kind)
    return [job_view(r) for r in rows]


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


@router.post("/{job_id}/retry")
def retry_job(
    job_id: str,
    _user: dict = Depends(auth.get_current_user),
):
    """重新入队失败的 job（创建一条新 job，老的保留作历史）。"""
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
    from ..jobs import process_video_download, process_metadata_fetch, process_transcribe
    from ..deps import DOWNLOAD_DIR
    import threading

    def _run():
        try:
            if old["kind"] == "download":
                # 重新拉 bookmark 取 share/method（避免从 job 里读旧字段）
                bm = database.get_bookmark(DB_PATH, old["bookmark_id"])
                if not bm:
                    database.update_job(DB_PATH, new_id, status="failed",
                                        error="bookmark 已被删除")
                    return
                # 与 routers/bookmarks.py 保持一致：api_key=None（让 douyin_download 自己读 ~/.config/tikhub/key）
                process_video_download(DB_PATH, DOWNLOAD_DIR, new_id,
                                       bm["id"], bm.get("share") or bm.get("url") or "",
                                       bm.get("method") or "tikhub", None)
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
