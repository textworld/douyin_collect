"""M2 Agent router: 远程下载代理管理。"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from .. import auth, database
from ..deps import DB_PATH, DOWNLOAD_DIR
from ..schemas import AgentCreated, AgentRegisterIn, AgentView, TaskIn, TaskView

router = APIRouter(prefix="/api", tags=["agents"])


@router.post("/agent/register", response_model=AgentCreated)
def register_agent(
    req: AgentRegisterIn,
    user: dict = Depends(auth.get_current_user),
) -> AgentCreated:
    raw = auth.issue_api_token()
    database.create_agent(
        DB_PATH,
        req.agent_id,
        user["id"],
        req.name,
        raw,
        meta=req.meta,
    )
    return AgentCreated(
        id=req.agent_id,
        name=req.name,
        api_token=raw,
        created_at=database.now(),
    )


@router.get("/agents", response_model=list[AgentView])
def list_agents_endpoint(
    user: dict = Depends(auth.get_current_user_or_token),
) -> list[AgentView]:
    """监控页用的增强版：返回 online / current_task_id / current_task_status。"""
    return [AgentView(**a) for a in database.list_agents_extended(DB_PATH, user["id"])]


@router.delete("/agents/{agent_id}")
def del_agent(
    agent_id: str,
    user: dict = Depends(auth.get_current_user),
) -> dict:
    database.delete_agent(DB_PATH, agent_id, user["id"])
    return {"ok": True}


@router.post("/agent/heartbeat")
def agent_heartbeat(
    user: dict = Depends(auth.get_current_user_or_token),
) -> dict:
    agent_id = user.get("_agent_id")
    if agent_id:
        database.touch_agent(DB_PATH, agent_id)
        return {"ok": True, "server_time": database.now(), "agent_id": agent_id}
    return {"ok": True, "server_time": database.now(), "agent_id": None}


@router.get("/agent/tasks")
def agent_get_task(
    limit: int = Query(1, ge=1, le=10),
    user: dict = Depends(auth.get_current_user_or_token),
) -> dict:
    """agent 拉取下一个任务，同时原子领取。"""
    agent_id = user.get("_agent_id") or f"user-{user['id']}"
    tasks = []
    for _ in range(limit):
        t = database.claim_next_task(DB_PATH, agent_id)
        if not t:
            break
        tasks.append(t)
    return {"task": tasks[0] if tasks else None, "tasks": tasks}


@router.post("/agent/tasks/{task_id}/progress")
def agent_task_progress(
    task_id: int,
    payload: dict,
    user: dict = Depends(auth.get_current_user_or_token),
) -> dict:
    progress = float(payload.get("progress", 0))
    status = payload.get("status", "downloading")
    database.update_task(DB_PATH, task_id, status=status)
    return {"ok": True, "progress": progress}


@router.post("/agent/tasks/{task_id}/result")
def agent_task_result(
    task_id: int,
    payload: dict,
    user: dict = Depends(auth.get_current_user_or_token),
) -> dict:
    # Agent 可以传 oss_key（推荐）或 oss_url（兼容）。存储到 bookmarks.oss_url
    # 字段，语义为 object key（不是 URL）。
    oss_value = payload.get("oss_key") or payload.get("oss_url")
    database.update_task(
        DB_PATH,
        task_id,
        status=payload.get("status", "uploaded"),
        aweme_id=payload.get("aweme_id"),
        title=payload.get("title"),
        result_path=payload.get("result_path"),
        result_size=payload.get("result_size"),
        oss_url=oss_value,
        proxy_used=payload.get("proxy_used"),
        finished_at=database.now(),
    )
    t = database.get_task(DB_PATH, task_id)
    if t and t.get("bookmark_id"):
        database.update_bookmark(
            DB_PATH,
            t["bookmark_id"],
            title=payload.get("title"),
            content_path=payload.get("result_path"),
            content_size=payload.get("result_size"),
            oss_url=oss_value,
            source_domain="douyin.com",
        )
    return {"ok": True}


@router.post("/agent/tasks/{task_id}/fail")
def agent_task_fail(
    task_id: int,
    payload: dict,
    user: dict = Depends(auth.get_current_user_or_token),
) -> dict:
    database.update_task(
        DB_PATH,
        task_id,
        status="failed",
        error=str(payload.get("error", ""))[:500],
        finished_at=database.now(),
    )
    return {"ok": True}


@router.post("/agent/upload")
def agent_upload(
    key: str,
    file: UploadFile = File(...),
    user: dict = Depends(auth.get_current_user_or_token),
) -> dict:
    """Agent 上传文件 → 服务端上传到 OSS。

    返回 oss_key（object key）和 oss_url（已签名的临时访问 URL）。
    Agent 上报任务结果时传 oss_key，服务端存在 bookmarks.oss_url。
    如果 agent 自己要直接看这个文件，用 oss_url。
    """
    from .. import oss as _oss

    if not _oss.oss_enabled():
        raise HTTPException(503, "OSS 未配置")
    tmp = Path(DOWNLOAD_DIR) / f".upload_{uuid.uuid4().hex}.bin"
    try:
        with open(tmp, "wb") as f:
            while True:
                chunk = file.file.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
        oss_key = _oss.upload_to_oss(tmp, remote_key=key)
        if not oss_key:
            raise HTTPException(502, "OSS 上传失败")
        oss_url = _oss.generate_presigned_url(oss_key)
        return {"oss_key": oss_key, "oss_url": oss_url}
    finally:
        if tmp.exists():
            tmp.unlink()


@router.get("/tasks", response_model=list[TaskView])
def list_tasks_endpoint(
    status: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    user: dict = Depends(auth.get_current_user),
) -> list[TaskView]:
    return [TaskView(**t) for t in database.list_tasks(DB_PATH, status=status, limit=limit)]


@router.post("/tasks")
def create_task(
    req: TaskIn,
    user: dict = Depends(auth.get_current_user),
) -> dict:
    if not req.share and not req.url:
        raise HTTPException(400, "share 或 url 至少要有一个")
    payload = f'{{"method":"{req.method}","priority":{req.priority}}}'
    tid = database.create_download_task(
        DB_PATH,
        share=req.share or "",
        url=req.url,
        method=req.method,
        priority=req.priority,
        bookmark_id=req.bookmark_id,
        payload=payload,
    )
    return {"id": tid}
