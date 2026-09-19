"""Lists router: 列表 CRUD。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import auth, database
from ..deps import DB_PATH
from ..schemas import ListIn, ListView

router = APIRouter(prefix="/api/lists", tags=["lists"])


@router.get("", response_model=list[ListView])
def get_lists(_user: dict = Depends(auth.get_current_user)) -> list[ListView]:
    counts = database.count_bookmarks_by_list(DB_PATH)
    out = []
    for row in database.list_lists(DB_PATH):
        out.append(ListView(
            id=row["id"], name=row["name"], icon=row["icon"],
            color=row["color"], sort_order=row["sort_order"],
            bookmark_count=counts.get(row["id"], 0),
        ))
    return out


@router.post("", response_model=ListView)
def post_list(req: ListIn, _user: dict = Depends(auth.get_current_user)) -> ListView:
    list_id = database.create_list(DB_PATH, req.name, req.icon, req.color)
    row = database.get_list(DB_PATH, list_id)
    return ListView(**row, bookmark_count=0)


@router.delete("/{list_id}")
def del_list(list_id: int, _user: dict = Depends(auth.get_current_user)) -> dict:
    database.delete_list(DB_PATH, list_id)
    return {"ok": True}
