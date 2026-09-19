"""Bookmarks router: 书签 CRUD + fetch_metadata + redownload。"""

from __future__ import annotations

import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from .. import auth, cdp, database, jobs
from ..deps import DB_PATH, DOWNLOAD_DIR
from ..schemas import BookmarkIn, BookmarkPatch, BookmarkView, bookmark_view

router = APIRouter(prefix="/api/bookmarks", tags=["bookmarks"])


@router.get("", response_model=list[BookmarkView])
def list_bookmarks_endpoint(
    list_id: int | None = None,
    type: str | None = None,
    tag_id: int | None = None,
    search: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _user: dict = Depends(auth.get_current_user),
) -> list[BookmarkView]:
    rows = database.list_bookmarks(
        DB_PATH, list_id=list_id, type=type, tag_id=tag_id,
        search=search, limit=limit, offset=offset,
    )
    return [bookmark_view(r) for r in rows]


@router.get("/stats")
def bookmark_stats(_user: dict = Depends(auth.get_current_user)) -> dict:
    return database.count_bookmarks(DB_PATH)


@router.get("/fetch_metadata")
def fetch_metadata_endpoint(
    url: str,
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """提前抓 metadata（用于预览）。"""
    return cdp.fetch_metadata(url)


@router.get("/{bookmark_id}", response_model=BookmarkView)
def get_bookmark_endpoint(
    bookmark_id: int,
    _user: dict = Depends(auth.get_current_user),
) -> BookmarkView:
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "bookmark not found")
    return bookmark_view(row)


@router.post("", response_model=BookmarkView)
async def create_bookmark_endpoint(
    req: BookmarkIn,
    bg: BackgroundTasks,
    _user: dict = Depends(auth.get_current_user),
) -> BookmarkView:
    """创建书签。

    - type=video + share 文本：触发 douyin 后台下载，bookmark 立即可见（content_path 稍后填充）。
    - 其他 type：尝试抓 metadata 后立即落库。
    """
    if not req.url and not req.share and req.type != "note":
        raise HTTPException(400, "url、share、note 至少要有一个")

    url = req.url
    title = req.title
    description = req.description
    image_url = req.image_url

    # 抖音分享文本 → 用 CLI 的解析器拿到 url/title（这里只解 URL，下载由后台做）
    if req.share:
        try:
            from douyin_download import extract_candidate
            kind, val = extract_candidate(req.share)
            if kind not in ("url", "aweme_id"):
                raise HTTPException(400, "无法从分享文本里解析 URL")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"解析分享文本失败: {e}") from e

    source_domain = ""
    if url:
        source_domain = urlparse(url).netloc

    fields = {
        "url": url,
        "title": title,
        "description": description,
        "image_url": image_url,
        "type": req.type,
        "list_id": req.list_id,
        "share": req.share,
        "method": "tikhub" if req.type == "video" else None,
        "source_domain": source_domain,
    }
    bookmark_id = database.create_bookmark(DB_PATH, **fields)
    if req.tags:
        database.set_bookmark_tags(DB_PATH, bookmark_id, req.tags)

    # 后台任务
    if req.type == "video" and req.share:
        job_id = uuid.uuid4().hex[:12]
        database.create_job(DB_PATH, {
            "id": job_id, "kind": "download",
            "bookmark_id": bookmark_id,
            "payload": f'{{"method":"{req.method or "tikhub"}"}}',
            "status": "pending",
        })
        bg.add_task(
            jobs.process_video_download,
            DB_PATH, DOWNLOAD_DIR, job_id, bookmark_id, req.share,
            req.method or "tikhub", None,
        )
    elif req.fetch_metadata and url and not (title and image_url):
        job_id = uuid.uuid4().hex[:12]
        database.create_job(DB_PATH, {
            "id": job_id, "kind": "fetch_meta",
            "bookmark_id": bookmark_id,
            "payload": f'{{"url":"{url}"}}',
            "status": "pending",
        })
        bg.add_task(
            jobs.process_metadata_fetch,
            DB_PATH, job_id, bookmark_id, url,
        )

    row = database.get_bookmark(DB_PATH, bookmark_id)
    return bookmark_view(row)


@router.patch("/{bookmark_id}", response_model=BookmarkView)
def patch_bookmark(
    bookmark_id: int,
    req: BookmarkPatch,
    _user: dict = Depends(auth.get_current_user),
) -> BookmarkView:
    fields = {k: v for k, v in req.model_dump(exclude={"tags"}).items() if v is not None}
    if fields:
        database.update_bookmark(DB_PATH, bookmark_id, **fields)
    if req.tags is not None:
        database.set_bookmark_tags(DB_PATH, bookmark_id, req.tags)
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "bookmark not found")
    return bookmark_view(row)


@router.delete("/{bookmark_id}")
def del_bookmark(
    bookmark_id: int,
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    database.delete_bookmark(DB_PATH, bookmark_id)
    return {"ok": True}


@router.post("/{bookmark_id}/redownload")
def redownload(
    bookmark_id: int,
    bg: BackgroundTasks,
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """重新触发 douyin 下载。"""
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "bookmark not found")
    if not row.get("share"):
        raise HTTPException(400, "该书签没有 share 字段，无法重新下载")
    job_id = uuid.uuid4().hex[:12]
    database.create_job(DB_PATH, {
        "id": job_id, "kind": "download",
        "bookmark_id": bookmark_id,
        "status": "pending",
    })
    bg.add_task(
        jobs.process_video_download,
        DB_PATH, DOWNLOAD_DIR, job_id, bookmark_id, row["share"],
        row.get("method") or "tikhub", None,
    )
    return {"job_id": job_id}
