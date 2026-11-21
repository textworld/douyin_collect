# syntax=docker/dockerfile:1
# 多阶段构建：先编译前端，再装 Python 依赖，最后用最小运行时
#
# 支持架构（GitHub Actions release workflow）：
#   linux/amd64  → x86_64 PC、服务器
#   linux/arm64  → Apple Silicon、树莓派 4+、ARM 服务器
#   linux/386    → 手动触发 opt-in（需要 QEMU 模拟 + i386 Python image，目前不是默认）

ARG NODE_VERSION=20
ARG PYTHON_VERSION=3.12

# ─── Stage 1: 前端构建 ────────────────────────────
FROM node:${NODE_VERSION}-slim AS frontend-builder
WORKDIR /app/web/frontend
COPY web/frontend/package*.json ./
RUN npm ci --no-audit --no-fund --silent
COPY web/frontend/ ./
RUN npm run build

# ─── Stage 2: Python deps ────────────────────────
FROM python:${PYTHON_VERSION}-slim AS python-deps
WORKDIR /app
COPY web/backend/requirements.txt ./requirements-web.txt
COPY agents/requirements.txt ./requirements-agents.txt
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt -r requirements-agents.txt -r requirements.txt

# ─── Stage 3: 运行时 ─────────────────────────────
FROM python:${PYTHON_VERSION}-slim AS runtime
WORKDIR /app

# 复制已安装的 Python 包
COPY --from=python-deps /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=python-deps /usr/local/bin /usr/local/bin

# 复制项目代码
COPY douyin_download.py /app/
COPY web /app/web
COPY agents /app/agents
COPY --from=frontend-builder /app/web/frontend/dist /app/web/frontend/dist

# 健康检查
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://localhost:9700/api/auth/status')" || exit 1

# 默认端口
ENV PORT=9700

# 数据和下载目录（用卷持久化）
VOLUME ["/data/db", "/data/downloads"]
ENV DOUYIN_WEB_DB=/data/db/douyin.db
ENV DOUYIN_WEB_DOWNLOAD_DIR=/data/downloads

EXPOSE 9700

CMD ["python3", "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "9700", "--app-dir", "/app/web"]

# ─── 可选：alpine 变体（更小体积，边缘场景用）───────────────
# FROM python:${PYTHON_VERSION}-alpine AS runtime-alpine
# ...（需要重新编译 boto3 等含 C 扩展的库，未能考虑）