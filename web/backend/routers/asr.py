"""M3 ASR router: 语音转写。"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from .. import auth, database, jobs
from ..deps import DB_PATH
from ..schemas import (
    TranscriptDetailView,
    TranscriptListResponse,
    TranscriptSegmentView,
    TranscriptView,
)

router = APIRouter(prefix="/api/bookmarks", tags=["asr"])


@router.get("/{bookmark_id}/transcript", response_model=Optional[TranscriptView])
def get_transcript(
    bookmark_id: int,
    user: dict = Depends(auth.get_current_user),
):
    row = database.get_transcript(DB_PATH, bookmark_id)
    if not row:
        return None
    return TranscriptView(**row)


@router.post("/{bookmark_id}/transcribe", response_model=TranscriptView)
async def transcribe_bookmark(
    bookmark_id: int,
    bg: BackgroundTasks,
    user: dict = Depends(auth.get_current_user),
) -> TranscriptView:
    """异步转写。"""
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "书签不存在")
    if not (row.get("content_path") or row.get("oss_url")):
        raise HTTPException(400, "书签没有可转写的文件（本地缺失且无 OSS 副本）")
    database.update_bookmark(DB_PATH, bookmark_id, transcript_status="pending")
    job_id = uuid.uuid4().hex[:12]
    database.create_job(DB_PATH, {
        "id": job_id, "kind": "transcribe",
        "bookmark_id": bookmark_id,
        "payload": '{"language":"auto"}',
        "status": "pending",
    })
    bg.add_task(jobs.process_transcribe, DB_PATH, job_id, bookmark_id)
    return TranscriptView(
        id=0, bookmark_id=bookmark_id, provider="pending",
        language="auto", text="(转写中...)",
        duration=None, created_at=database.now(), updated_at=database.now(),
    )


@router.post("/transcribe_oss_batch")
def transcribe_oss_batch(
    bg: BackgroundTasks,
    limit: int = 50,
    include_failed: bool = True,
    user: dict = Depends(auth.get_current_user),
) -> dict:
    """批量转写 OSS 上的视频。

    找出所有有云端副本（oss_url 非空）的 video 书签，跳过已完成转写的，
    为每个创建一条 transcribe job（后台逐个执行，模型每次调用加载一次）。

    - include_failed=True（默认）：transcript_status=failed 的也会重新排队
    - include_failed=False：跳过 failed（批量循环时防死循环，最后单独重试一轮）
    """
    rows = database.list_bookmarks(
        DB_PATH, type="video", storage="cloud",
        # 候选池要覆盖全部云端视频（865+），否则窗口外的永远排不到
        limit=min(limit * 20, 5000), sort="created_desc"
    )
    enqueued = 0
    for row in rows:
        if enqueued >= limit:
            break
        if row.get("transcript_id") and row.get("transcript_status") == "done":
            continue
        if not include_failed and row.get("transcript_status") == "failed":
            continue
        bookmark_id = row["id"]
        job_id = uuid.uuid4().hex[:12]
        database.create_job(DB_PATH, {
            "id": job_id, "kind": "transcribe",
            "bookmark_id": bookmark_id,
            "payload": '{"language":"auto"}',
            "status": "pending",
        })
        database.update_bookmark(DB_PATH, bookmark_id, transcript_status="pending")
        bg.add_task(jobs.process_transcribe, DB_PATH, job_id, bookmark_id)
        enqueued += 1
    return {"ok": True, "enqueued": enqueued, "scanned": len(rows)}


# ─── /api/asr/*：文稿查看（前端文稿页用） ─────────────────

asr_router = APIRouter(prefix="/api/asr", tags=["asr"])


@asr_router.get("/transcripts", response_model=TranscriptListResponse)
def list_transcripts_endpoint(
    status: Annotated[
        str | None,
        Query(pattern="^(done|pending|failed|none)$", description="按转写状态过滤；none = 未转写"),
    ] = None,
    search: Annotated[str | None, Query(description="标题关键词")] = None,
    sort: Annotated[
        str,
        Query(
            pattern="^(created_desc|created_asc|updated_desc|updated_asc|duration_desc)$",
            description="排序：created_desc/created_asc/updated_desc/updated_asc/duration_desc",
        ),
    ] = "created_desc",
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    user: dict = Depends(auth.get_current_user),
) -> TranscriptListResponse:
    """云端视频的文稿列表（含转写状态统计与文稿预览）。"""
    data = database.list_transcripts(
        DB_PATH, status=status, search=search, sort=sort, limit=limit, offset=offset,
    )
    return TranscriptListResponse(**data)


@asr_router.get("/transcripts/{bookmark_id}", response_model=TranscriptDetailView)
def get_transcript_detail(
    bookmark_id: int,
    user: dict = Depends(auth.get_current_user),
) -> TranscriptDetailView:
    """文稿详情：全文 + 时间轴分段。"""
    row = database.get_transcript(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "该视频还没有文稿")

    # segments 列存的是 JSON 字符串：{"segments": [{start,end,text}], "duration": n}
    segs: list[dict] = []
    raw = row.get("segments")
    if raw:
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            raw_list = parsed.get("segments", []) if isinstance(parsed, dict) else []
            segs = [
                {
                    "start": float(s.get("start", 0) or 0),
                    "end": float(s.get("end", 0) or 0),
                    "text": str(s.get("text", "") or ""),
                }
                for s in raw_list
                if isinstance(s, dict)
            ]
        except (ValueError, TypeError):
            segs = []
    return TranscriptDetailView(**{**row, "segments": [TranscriptSegmentView(**s) for s in segs]})
