"""Config router: 前端 /api/config 配置信息。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import auth, cdp, jobs
from ..deps import DOWNLOAD_DIR
from ..schemas import ConfigView

router = APIRouter(prefix="/api", tags=["config"])


@router.get("/config", response_model=ConfigView)
def get_config(_user: dict = Depends(auth.get_current_user)) -> ConfigView:
    import douyin_download

    from .. import oss as _oss

    key_file = douyin_download.DEFAULT_KEY_FILE

    cfg = _oss.get_cfg()
    oss_provider = cfg.get("provider")
    oss_bucket = cfg.get("bucket")

    return ConfigView(
        download_dir=str(DOWNLOAD_DIR),
        key_file=str(key_file),
        key_file_exists=key_file.is_file(),
        cdp_available=cdp.cdp_available(),
        cdp_proxy_url=cdp.CDP_PROXY_URL,
        oss_enabled=oss_provider is not None,
        oss_provider=oss_provider,
        oss_bucket=oss_bucket,
        download_concurrency=jobs.get_download_concurrency(),
    )
