"""共享 FastAPI dependencies + path constants。

解决前一个版本里 `app.dependency_overrides[auth.get_db_path]` 那种用 lambda
黑魔法注入 DB_PATH 的问题 — 现在直接 import 模块常量，依赖关系清晰。
"""

from __future__ import annotations

import os
from pathlib import Path

# ─── 路径常量 ─────────────────────────────────────────
APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR.parent

DATA_DIR = APP_DIR / "data"
DB_PATH = Path(os.environ.get("DOUYIN_WEB_DB", DATA_DIR / "douyin.db"))
DOWNLOAD_DIR = Path(
    os.environ.get("DOUYIN_WEB_DOWNLOAD_DIR", Path.home() / "Downloads")
)
STATIC_DIR = WEB_DIR / "frontend" / "dist"

DATA_DIR.mkdir(parents=True, exist_ok=True)
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


# ─── Configurable CORS ─────────────────────────────
# 默认仅允许同源和 Vite dev server；生产环境用 env 配置
def _parse_origins() -> list[str]:
    raw = os.environ.get("ALLOWED_ORIGINS")
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    return [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        # 同源 (FastAPI 直接 serve frontend 时)
        "http://localhost:9700",
        "http://127.0.0.1:9700",
    ]


ALLOWED_ORIGINS: list[str] = _parse_origins()
