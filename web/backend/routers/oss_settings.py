"""OSS 设置页 API：CRUD + 测试连接。

- GET  /api/settings/oss          当前生效配置（密钥脱敏）
- PUT  /api/settings/oss          更新 OSS 配置（立即生效，无需重启）
- POST /api/settings/oss/test     用当前配置 list_objects 一次验证连通性
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import auth, database
from .. import oss as _oss
from ..deps import DB_PATH
from ..schemas import OssSettingsView, OssTestResult

router = APIRouter(prefix="/api/settings", tags=["oss-settings"])


def _mask(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 4:
        return "****"
    return f"****{value[-4:]}"


@router.get("/oss", response_model=OssSettingsView)
def get_oss_settings(_user: dict = Depends(auth.get_current_user)) -> OssSettingsView:
    cfg = _oss.get_cfg()
    provider = cfg.get("provider")
    note = None
    if cfg.get("_has_qiniu") and cfg.get("region") not in _oss._VALID_QINIU_REGIONS:
        note = f"QINIU_REGION={cfg.get('region')!r} 不在七牛合法列表中，可能是把 AWS region 填过来了"

    return OssSettingsView(
        enabled=bool(cfg["enabled"]),
        provider=provider,
        bucket=cfg.get("bucket"),
        region=cfg.get("region"),
        endpoint_url=cfg.get("endpoint_url"),
        domain=cfg.get("domain"),
        access_key_masked=_mask(cfg.get("access_key")),
        secret_key_masked=_mask(cfg.get("secret_key")),
        qiniu_configured=bool(cfg.get("_has_qiniu")),
        aws_configured=bool(cfg.get("_has_aws")),
        note=note,
    )


class OssUpdatePayload(BaseModel):
    """OSS 配置写入体（全部字段可选，null 表示保留原值 / 不修改该字段）。"""
    enabled: bool | None = None
    provider: str | None = None            # 's3' | 'qiniu'
    bucket: str | None = None
    region: str | None = None
    endpoint_url: str | None = None
    domain: str | None = None
    access_key: str | None = None
    secret_key: str | None = None


@router.put("/oss", response_model=OssSettingsView)
def update_oss_settings(
    payload: OssUpdatePayload,
    _user: dict = Depends(auth.get_current_user),
) -> OssSettingsView:
    """更新 OSS 配置。立即写入 DB 并刷新模块级 _cfg，新配置立刻生效（无需重启服务）。

    字段语义：
      - enabled=false：清空所有字段（禁用 OSS）
      - 其他字段不传（None）：保持原值不变
      - access_key / secret_key 传入空串 ''：明确清除密钥
    """
    # 过滤掉未指定的字段
    data: dict[str, Any] = {}
    for field in ("enabled", "provider", "bucket", "region", "endpoint_url", "domain", "access_key", "secret_key"):
        val = getattr(payload, field)
        if val is not None:
            data[field] = val

    # 如果只传 enabled=false，强制清空所有字段
    if data.get("enabled") is False:
        data = {"enabled": 0}

    try:
        database.update_oss_settings(DB_PATH, data, updated_by=_user["username"])
        _oss.reload_from_db(DB_PATH)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"保存 OSS 配置失败: {e}") from e

    return get_oss_settings(_user=_user)


def _placeholder() -> OssSettingsView:
    """占位，避免 IDE 警告。"""
    return get_oss_settings(_user={"username": "system"})
    """辅助：重新调 get 拿最新状态（避免重复代码）。"""
    return get_oss_settings(_user={"username": "system"})


@router.post("/oss/test", response_model=OssTestResult)
def test_oss_connection(_user: dict = Depends(auth.get_current_user)) -> OssTestResult:
    if not _oss.oss_enabled():
        return OssTestResult(
            ok=False, provider=None, bucket=None,
            object_count=0, sample_key=None,
            error="OSS 未启用：请先在下方填写配置并点击【保存】。",
            latency_ms=0,
        )

    t0 = time.perf_counter()
    try:
        objs = _oss.list_objects(prefix="")
        latency = int((time.perf_counter() - t0) * 1000)
        return OssTestResult(
            ok=True,
            provider=_oss.oss_provider(),
            bucket=_oss.oss_bucket(),
            object_count=len(objs),
            sample_key=objs[0]["key"] if objs else None,
            error=None,
            latency_ms=latency,
        )
    except Exception as e:
        latency = int((time.perf_counter() - t0) * 1000)
        return OssTestResult(
            ok=False,
            provider=_oss.oss_provider(),
            bucket=_oss.oss_bucket(),
            object_count=0,
            sample_key=None,
            error=f"{type(e).__name__}: {e}",
            latency_ms=latency,
        )
