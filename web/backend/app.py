"""FastAPI app: 拾光 · Douyin Collect Web

路由分组（按职责拆分到 routers/）：
- /api/auth/*           登录、设置、当前用户 → routers/auth.py
- /api/bookmarks/*      书签 CRUD + 抓 metadata → routers/bookmarks.py
- /api/lists            列表 → routers/lists.py
- /api/tags             标签 → routers/tags.py
- /api/files/{id}       本地文件下载 → routers/files.py
- /api/config           配置信息 → routers/config.py
- /api/jobs             任务状态 → routers/jobs.py
- /api/tokens           API tokens → routers/tokens.py
- /api/agents           Agents 管理 → routers/agents.py
- /api/tasks            Download Tasks → routers/agents.py
- /mcp                  MCP JSON-RPC → routers/mcp.py
- /                     前端 SPA（构建产物在 web/frontend/dist）
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import database
from .deps import ALLOWED_ORIGINS, DB_PATH, STATIC_DIR
from . import oss
from .routers import (
    agents,
    asr,
    auth,
    backups,
    bookmarks,
    config,
    files,
    import_export,
    jobs,
    lists,
    mcp,
    oss_settings,
    tags,
    tokens,
)

# ─── 启动 / 关闭 ─────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动：初始化 DB + OSS 配置行（DB 优先，若存在则覆盖 .env 快照）
    database.init_db(DB_PATH)
    database.init_oss_settings(DB_PATH)
    oss.reload_from_db(DB_PATH)
    yield
    # 关闭：暂无


# ─── FastAPI app ────────────────────────────────────

app = FastAPI(title="Douyin Collect Web", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── 挂载 routers ──────────────────────────────────
# 注意顺序：固定路径（/api/tokens）要在动态路径（/api/bookmarks/{id}）之前注册
# 否则静态路径会被动态捕获。FastAPI 按注册顺序匹配。
app.include_router(auth.router)
app.include_router(config.router)
app.include_router(lists.router)
app.include_router(tags.router)
app.include_router(jobs.router)
app.include_router(files.router)
app.include_router(tokens.router)
app.include_router(agents.router)
app.include_router(bookmarks.router)
app.include_router(asr.router)
app.include_router(import_export.router)
app.include_router(backups.router)
app.include_router(oss_settings.router)
app.include_router(mcp.router)


# ─── 静态前端（SPA 回退） ────────────────────────────

if STATIC_DIR.exists() and (STATIC_DIR / "index.html").exists():
    # 把 dist/ 挂在 /assets，根目录留给 SPA 接管
    app.mount(
        "/assets",
        StaticFiles(directory=str(STATIC_DIR / "assets")),
        name="assets",
    )

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        """SPA fallback：非 /api/* 的路径都返回 index.html。"""
        from fastapi.responses import FileResponse
        # API 路径不应走到这里（前面 router 已处理）；保险起见再挡一下
        if full_path.startswith("api/") or full_path.startswith("mcp"):
            from fastapi import HTTPException
            raise HTTPException(404, "Not Found")
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/", include_in_schema=False)
    async def root_index():
        from fastapi.responses import FileResponse
        return FileResponse(str(STATIC_DIR / "index.html"))
