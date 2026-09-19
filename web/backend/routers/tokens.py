"""M1 API Tokens router."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends

from .. import auth, database
from ..deps import DB_PATH
from ..schemas import TokenCreated, TokenIn, TokenView

router = APIRouter(prefix="/api/tokens", tags=["tokens"])


@router.post("", response_model=TokenCreated)
def create_token(
    req: TokenIn,
    user: dict = Depends(auth.get_current_user),
) -> TokenCreated:
    raw = auth.issue_api_token()
    expires_at = None
    if req.expires_in_days:
        expires_at = (datetime.now(timezone.utc) + timedelta(days=req.expires_in_days)).isoformat(timespec="seconds")
    tid = database.create_api_token(
        DB_PATH, user["id"], req.name, auth.hash_token(raw),
        scopes=req.scopes, expires_at=expires_at,
    )
    return TokenCreated(
        id=tid, name=req.name, token=raw,
        scopes=req.scopes, created_at=database.now(),
    )


@router.get("", response_model=list[TokenView])
def list_tokens(user: dict = Depends(auth.get_current_user)) -> list[TokenView]:
    return [TokenView(**t) for t in database.list_api_tokens(DB_PATH, user["id"])]


@router.delete("/{token_id}")
def del_token(
    token_id: int,
    user: dict = Depends(auth.get_current_user),
) -> dict:
    database.delete_api_token(DB_PATH, token_id, user["id"])
    return {"ok": True}
