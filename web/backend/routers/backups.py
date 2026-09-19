"""M6 Backups router."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import auth
from ..deps import DB_PATH
from ..schemas import BackupView

router = APIRouter(prefix="/api/backups", tags=["backups"])


@router.get("", response_model=list[BackupView])
def list_backups(user: dict = Depends(auth.get_current_user)) -> list[BackupView]:
    from .. import backup
    rows = backup.list_backups()
    return [BackupView(**r) for r in rows]


@router.post("/run")
def run_backup_now(user: dict = Depends(auth.get_current_user)) -> dict:
    from .. import backup
    key = backup.run_backup(DB_PATH)
    return {"key": key, "ok": True}


@router.post("/restore")
def restore_backup(
    key: str,
    user: dict = Depends(auth.get_current_user),
) -> dict:
    from .. import backup
    backup.restore_backup(DB_PATH, key)
    return {"ok": True, "key": key, "warning": "请重启服务使恢复生效"}
