"""Tags router: 标签 CRUD。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import auth, database
from ..deps import DB_PATH
from ..schemas import TagIn, TagView

router = APIRouter(prefix="/api/tags", tags=["tags"])


@router.get("", response_model=list[TagView])
def get_tags(_user: dict = Depends(auth.get_current_user)) -> list[TagView]:
    counts = database.count_bookmarks_by_tag(DB_PATH)
    out = []
    for row in database.list_tags(DB_PATH):
        out.append(TagView(
            id=row["id"], name=row["name"], color=row["color"],
            bookmark_count=counts.get(row["id"], 0),
        ))
    return out


@router.post("", response_model=TagView)
def post_tag(req: TagIn, _user: dict = Depends(auth.get_current_user)) -> TagView:
    tag_id = database.get_or_create_tag(DB_PATH, req.name)
    row = database.get_tag(DB_PATH, tag_id)
    return TagView(**row, bookmark_count=0)


@router.delete("/{tag_id}")
def del_tag(tag_id: int, _user: dict = Depends(auth.get_current_user)) -> dict:
    database.delete_tag(DB_PATH, tag_id)
    return {"ok": True}
