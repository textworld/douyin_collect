"""MCP router: JSON-RPC 2.0 endpoint for LLM clients."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import auth
from ..deps import DB_PATH

router = APIRouter(tags=["mcp"])


@router.post("/mcp")
def mcp_endpoint(
    payload: dict,
    _user: dict = Depends(auth.get_current_user_or_token),
):
    from .. import mcp_server
    return mcp_server.handle(DB_PATH, payload)
