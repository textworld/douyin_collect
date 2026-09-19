"""Files router: 本地文件下载（如视频）。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from .. import auth, database
from ..deps import DB_PATH

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("/{bookmark_id}")
def download_file(
    bookmark_id: int,
    _user: dict = Depends(auth.get_current_user),
) -> FileResponse:
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row or not row.get("content_path"):
        raise HTTPException(404, "文件不存在")
    path = Path(row["content_path"])
    if not path.is_file():
        raise HTTPException(404, f"文件不在磁盘: {path}")
    return FileResponse(path, filename=path.name, media_type="video/mp4")
