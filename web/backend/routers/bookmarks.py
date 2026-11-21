"""Bookmarks router: 书签 CRUD + fetch_metadata + redownload。"""

from __future__ import annotations

import json
import uuid
from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from .. import auth, cdp, database, jobs
from .. import oss as _oss
from ..deps import DB_PATH, DOWNLOAD_DIR
from ..schemas import BookmarkIn, BookmarkPatch, BookmarkView, bookmark_view

router = APIRouter(prefix="/api/bookmarks", tags=["bookmarks"])

#: 排序方式（白名单，非法值直接 422）
SORT_VALUES = list(database.BOOKMARK_SORTS.keys())
STATUS_VALUES = ["cloud", "local", "downloading", "failed", "pending"]
STORAGE_VALUES = ["cloud", "local", "none"]


def _filter_params(
    list_id: int | None,
    type: str | None,
    tag_id: int | None,
    search: str | None,
    status: str | None,
    method: str | None,
    source_domain: str | None,
    storage: str | None,
    date_from: str | None,
    date_to: str | None,
    size_min: int | None,
    size_max: int | None,
) -> dict:
    """把 query 参数整理成 database.list_bookmarks 的 kwargs（去掉 None）。"""
    raw = {
        "list_id": list_id,
        "type": type,
        "tag_id": tag_id,
        "search": search,
        "status": status,
        "method": method,
        "source_domain": source_domain,
        "storage": storage,
        "date_from": date_from,
        "date_to": date_to,
        "size_min": size_min,
        "size_max": size_max,
    }
    return {k: v for k, v in raw.items() if v is not None and v != ""}


@router.get("", response_model=list[BookmarkView])
def list_bookmarks_endpoint(
    list_id: Annotated[int | None, Query()] = None,
    type: Annotated[str | None, Query(description="类型；支持逗号分隔多选，如 video,gallery")] = None,
    tag_id: Annotated[int | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    status: Annotated[
        str | None,
        Query(
            pattern="^(cloud|local|downloading|failed|pending)$",
            description="按下载状态过滤：cloud / local / downloading / failed / pending；仅对 video/gallery 生效",
        ),
    ] = None,
    sort: Annotated[
        str,
        Query(
            pattern="^(created_desc|created_asc|updated_desc|updated_asc|title_asc|title_desc|size_desc|size_asc)$",
            description="排序方式：created_desc/created_asc/updated_desc/updated_asc/title_asc/title_desc/size_desc/size_asc",
        ),
    ] = database.DEFAULT_BOOKMARK_SORT,
    method: Annotated[str | None, Query(description="解析方法，如 jiji262 / tikhub")] = None,
    source_domain: Annotated[str | None, Query(description="来源域名，如 douyin.com")] = None,
    storage: Annotated[
        str | None,
        Query(
            pattern="^(cloud|local|none)$",
            description="存储位置：cloud=已上云 / local=仅本地有文件 / none=都还没有",
        ),
    ] = None,
    date_from: Annotated[str | None, Query(description="创建时间起（YYYY-MM-DD）")] = None,
    date_to: Annotated[str | None, Query(description="创建时间止（YYYY-MM-DD）")] = None,
    size_min: Annotated[int | None, Query(ge=0, description="文件体积下限（字节）")] = None,
    size_max: Annotated[int | None, Query(ge=0, description="文件体积上限（字节）")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user: dict = Depends(auth.get_current_user),
) -> list[BookmarkView]:
    rows = database.list_bookmarks(
        DB_PATH,
        sort=sort,
        limit=limit,
        offset=offset,
        **_filter_params(
            list_id, type, tag_id, search, status, method,
            source_domain, storage, date_from, date_to, size_min, size_max,
        ),
    )
    return [bookmark_view(r) for r in rows]


@router.get("/count")
def count_bookmarks_endpoint(
    list_id: Annotated[int | None, Query()] = None,
    type: Annotated[str | None, Query()] = None,
    tag_id: Annotated[int | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query(pattern="^(cloud|local|downloading|failed|pending)$")] = None,
    method: Annotated[str | None, Query()] = None,
    source_domain: Annotated[str | None, Query()] = None,
    storage: Annotated[str | None, Query(pattern="^(cloud|local|none)$")] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
    size_min: Annotated[int | None, Query(ge=0)] = None,
    size_max: Annotated[int | None, Query(ge=0)] = None,
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """当前筛选条件下的书签总数（列表接口有 limit，用它显示「共 N 条」）。"""
    total = database.count_bookmarks_filtered(
        DB_PATH,
        **_filter_params(
            list_id, type, tag_id, search, status, method,
            source_domain, storage, date_from, date_to, size_min, size_max,
        ),
    )
    return {"total": total}


@router.get("/statistics")
def bookmark_statistics_endpoint(
    list_id: Annotated[int | None, Query()] = None,
    type: Annotated[str | None, Query()] = None,
    tag_id: Annotated[int | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    method: Annotated[str | None, Query()] = None,
    source_domain: Annotated[str | None, Query()] = None,
    storage: Annotated[str | None, Query(pattern="^(cloud|local|none)$")] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
    size_min: Annotated[int | None, Query(ge=0)] = None,
    size_max: Annotated[int | None, Query(ge=0)] = None,
    top_n: Annotated[int, Query(ge=1, le=50)] = 10,
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """书签统计：数量 / 总时长 / 平均时长 / 时长分布 / 分组 / 最长 Top N。

    支持与列表相同的筛选条件（不含 status——统计本身就要按状态分组看）。
    """
    return database.bookmark_statistics(
        DB_PATH,
        list_id=list_id,
        type=type,
        tag_id=tag_id,
        search=search,
        method=method,
        source_domain=source_domain,
        storage=storage,
        date_from=date_from,
        date_to=date_to,
        size_min=size_min,
        size_max=size_max,
        top_n=top_n,
    )


@router.get("/facets")
def bookmark_facets_endpoint(_user: dict = Depends(auth.get_current_user)) -> dict:
    """筛选器可选项：来源域名 / 解析方法 / 类型 / 日期与体积范围。"""
    return database.bookmark_facets(DB_PATH)


def _classify_status(bookmark: dict, last_job_status: str | None) -> str:
    """与前端 computeStatus 逻辑一致。

    状态语义：
      - cloud  : oss_url 已设置（canonical 副本在云上）
      - local  : 仅本地有文件（content_path 有，oss_url 没有，从未上云）
      - downloading / failed / pending 由最新 job 决定
    优先级：downloading > cloud > local > failed > pending

    关键变化：只要 oss_url 有值就归 cloud，不再看 local_released——因为
    ``local_released`` 是 cleanup 状态，不是文件当前位置的标志。
    """
    if last_job_status in ("running", "pending"):
        return "downloading"
    if bookmark.get("oss_url"):
        return "cloud"
    if bookmark.get("content_path"):
        return "local"
    if last_job_status == "failed":
        return "failed"
    return "pending"


@router.get("/stats")
def bookmark_stats(_user: dict = Depends(auth.get_current_user)) -> dict:
    return database.count_bookmarks(DB_PATH)


@router.get("/status-counts")
def status_counts(
    type: Annotated[str | None, Query()] = None,
    list_id: Annotated[int | None, Query()] = None,
    tag_id: Annotated[int | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    method: Annotated[str | None, Query()] = None,
    source_domain: Annotated[str | None, Query()] = None,
    storage: Annotated[str | None, Query(pattern="^(cloud|local|none)$")] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
    size_min: Annotated[int | None, Query(ge=0)] = None,
    size_max: Annotated[int | None, Query(ge=0)] = None,
    _user: dict = Depends(auth.get_current_user),
) -> dict:
    """按「下载状态」统计（与 list_bookmarks 的 filter 对齐）。

    返回字段：
      - cloud       : 已上云（local_released=1）
      - local       : 已下载未上云
      - downloading : 有进行中 download job（running/pending）
      - failed      : 最近 download job 是 failed
      - pending     : 待下载（视频/图集但无内容也无 active job）
      - media_total : 视频+图集总数（filter 内）
      - total       : filter 内全部书签数
    """
    return database.count_status_breakdown(
        DB_PATH,
        type=type,
        list_id=list_id,
        tag_id=tag_id,
        search=search,
        method=method,
        source_domain=source_domain,
        storage=storage,
        date_from=date_from,
        date_to=date_to,
        size_min=size_min,
        size_max=size_max,
    )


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
        "method": "jiji262" if req.type == "video" else None,
        "source_domain": source_domain,
    }
    bookmark_id = database.create_bookmark(DB_PATH, **fields)
    if req.tags:
        database.set_bookmark_tags(DB_PATH, bookmark_id, req.tags)

    # 后台任务
    if req.type == "video" and req.share:
        job_id = uuid.uuid4().hex[:12]
        database.create_job(
            DB_PATH,
            {
                "id": job_id,
                "kind": "download",
                "bookmark_id": bookmark_id,
                "payload": f'{{"method":"{req.method or "jiji262"}"}}',
                "status": "pending",
            },
        )
        bg.add_task(
            jobs.process_video_download,
            DB_PATH,
            DOWNLOAD_DIR,
            job_id,
            bookmark_id,
            req.share,
            req.method or "jiji262",
            None,
        )
    elif req.fetch_metadata and url and not (title and image_url):
        job_id = uuid.uuid4().hex[:12]
        database.create_job(
            DB_PATH,
            {
                "id": job_id,
                "kind": "fetch_meta",
                "bookmark_id": bookmark_id,
                "payload": f'{{"url":"{url}"}}',
                "status": "pending",
            },
        )
        bg.add_task(
            jobs.process_metadata_fetch,
            DB_PATH,
            job_id,
            bookmark_id,
            url,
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
    """重新触发 douyin 下载。

    强制走 **jiji262**，不沿用 bookmark 里存的 ``method``。原因与
    ``routers/jobs.py::retry_job`` 一样：jiji262 是当前唯一可靠的路径。
    bookmark.method 字段不变（仍记录原设置），只是这次重试用 jiji262。
    """
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "bookmark not found")
    if not row.get("share"):
        raise HTTPException(400, "该书签没有 share 字段，无法重新下载")
    job_id = uuid.uuid4().hex[:12]
    database.create_job(
        DB_PATH,
        {
            "id": job_id,
            "kind": "download",
            "bookmark_id": bookmark_id,
            "payload": json.dumps({"method": "jiji262"}),
            "status": "pending",
        },
    )
    bg.add_task(
        jobs.process_video_download,
        DB_PATH,
        DOWNLOAD_DIR,
        job_id,
        bookmark_id,
        row["share"],
        "jiji262",  # ★ 重试强制 jiji262（不沿用 row["method"]）
        None,
    )
    return {"job_id": job_id}


@router.get("/{bookmark_id}/oss-url")
def get_oss_url(
    bookmark_id: int,
    expires_in: int = Query(
        7 * 24 * 3600, ge=60, le=7 * 24 * 3600, description="预签名有效期（秒）。默认 7 天。"
    ),
    _user: dict = Depends(auth.get_current_user),
):
    """返回书签云端文件的一个临时访问 URL。

    返回 JSON: {"key": "videos/abc.mp4", "url": "https://...?X-Amz-Signature=...", "expires_in": 604800}

    前端可以用这个 URL：
      - 在新标签页打开（浏览器直接播放/下载）
      - 拷贝到剪贴板分享出去
      - “下载文件” 按钮的备选来源

    与 /api/files/{id} 的区别：本接口只返回 JSON，不走 302，调用方拿到的是干净的 URL 字符串。
    """
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "书签不存在")
    oss_value = row.get("oss_url")
    if not oss_value:
        raise HTTPException(404, "书签未上云")
    # 过渡期：老格式 URL 直接返回（避免重新生成）
    if oss_value.startswith(("http://", "https://")):
        return {
            "key": _oss.extract_remote_key(oss_value),
            "url": oss_value,
            "expires_in": None,
            "note": "legacy_url",
        }
    url = _oss.generate_presigned_url(oss_value, expires_in=expires_in)
    if not url:
        raise HTTPException(503, "OSS 配置不可用")
    return {"key": oss_value, "url": url, "expires_in": expires_in}
