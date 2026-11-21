"""Files router: 本地文件下载（如视频）。

- 本地文件存在 → 直接 FileResponse（本地不需 OSS）
- 本地缺失 + oss_url 是 key  → 实时计算预签名 URL → 302 跳云端（永不过期）
- 本地缺失 + oss_url 是老格式 URL → 302 直跳（过渡期兼容）
- 都没有 → 404

gallery (type='gallery') 的额外图片用 ``/api/files/{id}/media/{index}`` 访问，
index=0 是封面（``content_path``/``oss_url``），index>=1 走 ``media_items``。
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from .. import auth, database
from .. import oss as _oss
from ..deps import DB_PATH

router = APIRouter(prefix="/api/files", tags=["files"])

_MEDIA_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def _media_item_for_index(row: dict, idx: int) -> dict | None:
    """index=0 返回封面（顶层字段伪造为 MediaItem 格式）；index>=1 从 media_items JSON 拿。"""
    if idx == 0:
        if not row.get("content_path") and not row.get("oss_url"):
            return None
        ext = Path(row.get("content_path") or "").suffix.lower() or ".jpg"
        return {
            "path": row.get("content_path"),
            "size": row.get("content_size"),
            "oss_url": row.get("oss_url"),
            "mime": _MEDIA_MIME_BY_EXT.get(ext, "image/jpeg"),
        }
    # idx>=1
    raw = row.get("media_items")
    if not raw:
        return None
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None
    if not isinstance(items, list) or idx - 1 >= len(items):
        return None
    item = items[idx - 1]
    if not isinstance(item, dict):
        return None
    return item


def _serve_media(row: dict, idx: int):
    """共用的「本地 → 302 → 404」逻辑，服务封面 / 额外图片。"""
    item = _media_item_for_index(row, idx)
    if item is None:
        raise HTTPException(404, "图片不存在")
    # 1. 本地优先
    path_str = item.get("path")
    if path_str:
        path = Path(path_str)
        if path.is_file():
            return FileResponse(path, filename=path.name, media_type=item.get("mime") or "image/jpeg")
    # 2. OSS 兜底
    oss_value = item.get("oss_url")
    if oss_value:
        if oss_value.startswith(("http://", "https://")):
            return RedirectResponse(url=oss_value, status_code=302)
        signed = _oss.generate_presigned_url(oss_value)
        if signed:
            return RedirectResponse(url=signed, status_code=302)
        raise HTTPException(503, "OSS 配置不可用，无法生成访问链接")
    raise HTTPException(404, "图片不存在（本地已释放且无云端备份）")


@router.get("/{bookmark_id}/media/{idx}")
def download_media(
    bookmark_id: int,
    idx: int,
    _user: dict = Depends(auth.get_current_user),
):
    """gallery 的第 N 张图（0=封面）。"""
    if idx < 0:
        raise HTTPException(400, "idx 必须 >= 0")
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "书签不存在")
    return _serve_media(row, idx)


@router.get("/{bookmark_id}")
def download_file(
    bookmark_id: int,
    _user: dict = Depends(auth.get_current_user),
):
    row = database.get_bookmark(DB_PATH, bookmark_id)
    if not row:
        raise HTTPException(404, "书签不存在")
    # gallery 封面图走 media(0) 同样能访问，但这里依然走原路径以保证 video 兼容
    if row.get("type") == "gallery":
        return _serve_media(row, 0)
    # video / 其他单文件
    path_str = row.get("content_path")
    if path_str:
        path = Path(path_str)
        if path.is_file():
            return FileResponse(path, filename=path.name, media_type="video/mp4")
    oss_value = row.get("oss_url")
    if oss_value:
        if oss_value.startswith(("http://", "https://")):
            # 老格式（过渡期）：原样 302
            return RedirectResponse(url=oss_value, status_code=302)
        # 新格式：oss_url 是 object key，实时计算预签名 URL 再 302
        signed = _oss.generate_presigned_url(oss_value)
        if signed:
            return RedirectResponse(url=signed, status_code=302)
        # OSS 配置丢失/错误 — 503 让客户端重试
        raise HTTPException(503, "OSS 配置不可用，无法生成访问链接")
    raise HTTPException(404, "文件不存在（本地已释放且无云端备份）")
