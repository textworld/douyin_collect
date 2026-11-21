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
DOWNLOAD_DIR = Path(os.environ.get("DOUYIN_WEB_DOWNLOAD_DIR", Path.home() / "Downloads"))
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


# ─── 本地磁盘释放策略 ──────────────────────────────
# OSS 上传成功后是否删除本地文件（节省磁盘）。
# 默认 ON（OSS 启用时）：上传成功 → 删除本地 → 后续访问走云端 / ASR 转写时临时拉回。
# - 显式设 0/false/no/off 可关掉。
# - 强制 ON 用 1/true/yes/on。
#
# 注意：不会上传失败时删本地（兜底保留原文件）；OSS 未启用时不删。
def release_local_after_oss_enabled() -> bool:
    raw = os.environ.get("DOUYIN_RELEASE_LOCAL_AFTER_OSS", "1").strip().lower()
    if raw in ("0", "false", "no", "off", ""):
        return False
    return True  # 1 / true / yes / on / 其他非空值都视为开启
