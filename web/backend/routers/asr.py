"""M3 ASR router: 语音转写。"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from .. import auth, database, jobs
from ..deps import DB_PATH
from ..schemas import TranscriptView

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
    if not row or not row.get("content_path"):
        raise HTTPException(400, "书签没有可转写的本地文件")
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
