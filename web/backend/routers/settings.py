"""Settings router —— 全局应用设置（不跟 user 绑定）。

包含：
  - GET /api/settings/download-method
  - PUT /api/settings/download-method

agent 每次拉任务前都会调 GET，避免缓存（用户改了立即生效）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import auth, database
from ..deps import DB_PATH

router = APIRouter(prefix="/api/settings", tags=["settings"])

VALID_METHODS = {"tikhub", "jiji262"}


class DownloadMethodView(BaseModel):
    method: str = Field(..., description="tikhub / jiji262")


@router.get("/download-method", response_model=DownloadMethodView)
def get_download_method(_user: dict = Depends(auth.get_current_user_or_token)) -> DownloadMethodView:
    """读取当前下载方式。

    同时接受 cookie auth (web) 和 Bearer token (agent)。
    """
    val = database.get_app_setting(DB_PATH, "download_method", default="jiji262")
    if val not in VALID_METHODS:
        val = "jiji262"
    return DownloadMethodView(method=val)


@router.put("/download-method", response_model=DownloadMethodView)
def set_download_method(
    body: DownloadMethodView,
    _user: dict = Depends(auth.get_current_user_or_token),
) -> DownloadMethodView:
    """更新下载方式（agent 会在下次拉任务前看到）。"""
    if body.method not in VALID_METHODS:
        raise HTTPException(400, f"method 必须是 {VALID_METHODS} 之一，got {body.method!r}")
    database.set_app_setting(DB_PATH, "download_method", body.method)
    return DownloadMethodView(method=body.method)
