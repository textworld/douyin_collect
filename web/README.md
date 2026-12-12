# 拾光 · Douyin Collect Web

基于父项目 [`douyin_collect`](../) 的资料收藏站点，参考 [karakeep](https://github.com/karakeep-app/karakeep) 设计：

- **后端**：FastAPI（Python），复用 `douyin_download.py` 的解析/下载逻辑
- **前端**：React + Vite，构建后由 FastAPI 静态托管
- **存储**：SQLite3（WAL 模式）
- **认证**：单用户、bcrypt 密码 + JWT cookie；首次访问引导设置
- **CDP**：通过 `web-access` skill 的 CDP Proxy 连接本地 Chrome 抓 metadata，proxy 不可用时降级 HTTP

## 一键启动

```bash
cd web
./start.sh              # 前台运行，Ctrl-C 退出
./start.sh --bg         # 后台运行，日志写 web/server.log
PORT=8888 ./start.sh    # 改端口
./stop.sh               # 停后台
./dev.sh                # 开发模式（前后端热重载）
```

打开 <http://127.0.0.1:9700>。首次运行会：

1. 安装 Python 依赖（`fastapi / uvicorn / PyJWT / bcrypt / tikhub / requests`）
2. `npm install` + `npm run build` 构建前端
3. 启动 uvicorn

## 首次访问

- 没有用户时，登录页变成注册页（设置 username + 2 次密码）。
- 后续只有登录。

## 主功能

### 4 种书签类型

| 类型 | 用途 | 行为 |
|---|---|---|
| `link` | 网页链接 | 创建后后台抓 title / og:image / 描述 |
| `video` | 抖音视频 | 创建后后台调 TikHub 解析并下载到 `~/Downloads` |
| `note` | 纯文本笔记 | 仅保存，无后台任务 |
| `image` | 图片 URL | 跟 link 类似（可选） |

### 侧边栏筛选

- **全部** / 类型 / 自定义列表 / 标签
- 计数实时更新
- 点击列表/标签切换视图

### 详情面板

点击任意卡片打开右侧详情：
- 视频：内嵌 `<video>` 控件
- 链接：og:image 预览
- 标签、URL、来源、原始分享文本
- 内联编辑（标题/描述/标签/封面）
- 重新下载（视频类型）
- 删除（不删本地文件）

## CDP 集成

新增 link 类型书签时，后端会：

1. **优先**调用 `http://localhost:3456/new`（CDP Proxy）在用户日常 Chrome 中开一个后台 tab
2. eval 提取 `<title>` / `og:description` / `og:image` / favicon
3. 关闭 tab
4. **降级**：CDP Proxy 不可达时改用 `requests` 直接抓 HTML 解析 og 标签

CDP 状态在顶栏右上角显示徽标（绿色=已连接，红色=离线）。

启动 CDP Proxy：

```bash
node /Users/textworld/.workbuddy/skills/web-access/scripts/check-deps.mjs
# 然后 chrome://inspect#remote-debugging 打开远端调试
```

## API 概览

启动后访问 <http://127.0.0.1:9700/docs> 看自动生成的 OpenAPI 文档。

| 路径 | 说明 |
|---|---|
| `POST /api/auth/setup` | 首次设置账号（仅当数据库里无用户） |
| `POST /api/auth/login` | 登录，返回 cookie |
| `POST /api/auth/logout` | 登出 |
| `GET  /api/auth/me` | 当前用户 |
| `GET  /api/auth/status` | 是否需要 setup |
| `GET  /api/config` | 配置（key 文件、CDP 状态） |
| `GET  /api/bookmarks` | 列出（`?list_id=&type=&tag_id=&search=`） |
| `GET  /api/bookmarks/stats` | 计数 |
| `POST /api/bookmarks` | 新增 |
| `GET  /api/bookmarks/{id}` | 详情 |
| `PATCH /api/bookmarks/{id}` | 编辑 |
| `DELETE /api/bookmarks/{id}` | 删除 |
| `POST /api/bookmarks/fetch_metadata?url=` | 抓 metadata（CDP/HTTP） |
| `POST /api/bookmarks/{id}/redownload` | 重新下载视频 |
| `GET  /api/files/{bookmark_id}` | 下载本地文件 |
| `GET  /api/lists` `POST /api/lists` `DELETE /api/lists/{id}` | 列表 |
| `GET  /api/tags` `POST /api/tags` `DELETE /api/tags/{id}` | 标签 |
| `GET  /api/jobs` `GET /api/jobs/{id}` | 异步任务进度 |

## 配置

### TikHub API key

默认与 CLI 共用 `~/.config/tikhub/key`：

```bash
mkdir -p ~/.config/tikhub
echo 'tk-你的key' > ~/.config/tikhub/key
chmod 600 ~/.config/tikhub/key
```

### 云存储（OSS / S3）

#### 七牛云

```bash
export QINIU_BUCKET="你的bucket"
export QINIU_ACCESS_KEY="ak"
export QINIU_SECRET_KEY="sk"
export QINIU_DOMAIN="https://你的自定义域名"    # 可选
```

#### AWS S3 / MinIO / Cloudflare R2

```bash
export AWS_BUCKET="my-bucket"
export AWS_ACCESS_KEY_ID="AKIA..."
export AWS_SECRET_ACCESS_KEY="***"
export AWS_ENDPOINT_URL="https://s3.us-east-1.amazonaws.com"   # MinIO / R2 时必填
export AWS_REGION="us-east-1"                                 # 默认
```

> 上传后前端列表和详情页会显示 ☁️ OSS 徽标和云端链接。
> 未配置任何 OSS 时，仅保存到本地 `~/Downloads`。

### 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `PORT` | `9700` | uvicorn 监听端口 |
| `DOUYIN_WEB_JWT_SECRET` | 随机生成 | **生产建议设置**（重启后旧 cookie 仍可用） |
| `DOUYIN_WEB_DOWNLOAD_DIR` | `~/Downloads` | 视频下载目录 |
| `DOUYIN_WEB_DB` | `web/backend/data/douyin.db` | SQLite 文件 |
| `CDP_PROXY_URL` | `http://localhost:3456` | CDP proxy 地址 |

## 项目结构

```
web/
├── backend/
│   ├── app.py             FastAPI 入口 + 静态托管
│   ├── auth.py            bcrypt + JWT cookie
│   ├── database.py        SQLite3 (6 张表：users/lists/bookmarks/tags/bookmark_tags/jobs)
│   ├── cdp.py             CDP proxy 客户端（带 HTTP 降级）
│   ├── jobs.py            后台任务（视频下载 + metadata 抓取）
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.jsx        Auth gate + Toaster
│   │   ├── App.css        深色主题（karakeep 美学）
│   │   ├── api.js         fetch 封装
│   │   ├── contexts/AuthContext.jsx
│   │   ├── components/
│   │   │   ├── Sidebar.jsx
│   │   │   ├── TopBar.jsx
│   │   │   ├── BookmarkCard.jsx
│   │   │   ├── BookmarkDetail.jsx
│   │   │   ├── AddBookmarkModal.jsx
│   │   │   ├── TagPill.jsx
│   │   │   └── Toaster.jsx
│   │   └── pages/
│   │       ├── LoginPage.jsx
│   │       └── HomePage.jsx
│   ├── package.json
│   ├── vite.config.js     dev 模式 /api 代理到 9700
│   └── dist/              构建产物
├── start.sh / stop.sh / dev.sh / build.sh
└── README.md
```

## 设计要点

1. **复用 CLI 解析逻辑**：`jobs.py` 直接 `import douyin_download`，调用 `parse_via_tikhub` / `_download_with_callback`，零代码重复。
2. **CDP → HTTP 降级**：`cdp.fetch_metadata()` 先试 CDP proxy（`/new` + `/eval` + `/close`），失败时 `requests.get` + 正则抓 og 标签。CDP 状态通过 `/health` 探测。
3. **依赖注入**：用 `app.dependency_overrides[auth.get_db_path]` 把 DB_PATH 注入到 `Depends(auth.get_current_user)`，避免 lambda 包装陷阱。
4. **进度节流**：下载每 1% 才写一次库（避免每个 64KB chunk 都 UPDATE）。
5. **SPA 回退**：未知路径返回 `index.html`，让 React Router 处理；`/api/*` 走 404 避免被 SPA 吃掉。
6. **类型化时间字段**：解析后立即更新 `title/source_domain`，即使下载失败也保留 metadata。
7. **依赖库进度**：HTTP 抓 og 标签时使用 regex 解析多种 og: / twitter: / description / favicon / canonical。

## License

MIT

---

## 扩展功能（M1–M8）

> 完整需求分析见 [docs/REQUIREMENTS.md](../docs/REQUIREMENTS.md)。

### M1: API Token 认证

给 CLI / Agent / 第三方脚本用 Bearer Token 调用 API。

```bash
# 创建 token（web UI：#/settings → API Tokens）
curl -X POST http://127.0.0.1:9700/api/tokens \
  -H 'Content-Type: application/json' \
  -d '{"name":"my-cli","scopes":"read,write","expires_in_days":30}'

# 调 API
curl -H "Authorization: Bearer dct_..." http://127.0.0.1:9700/api/bookmarks
```

支持的 scopes：`read` / `write` / `agent`（agent 专用 endpoint）。

### M2: Agent 下载机制

远程 agent（可在另一台机器）从服务端拉取下载任务，下载后回传结果。

```bash
# 在另一台机器/容器：
pip install requests
python3 -m agents.agent \
  --server http://YOUR_HOST:9700 \
  --username textworld --password 123456 \
  --name my-laptop
```

agent 工作流程：
1. 用 username/password 注册自己 → 获得 API token
2. 心跳 `POST /api/agent/heartbeat`
3. 拉任务 `GET /api/agent/tasks`（原子领取）
4. 用 `parse_via_tikhub` + `requests` 下载
5. 上传 `POST /api/agent/upload?key=videos/aweme_id.mp4`（走服务端 OSS）
6. 回传结果 `POST /api/agent/tasks/{id}/result`

#### 代理池

```bash
# 静态代理列表（轮询失败最少的）
DOUYIN_AGENT_PROXY_MODE=static \
DOUYIN_AGENT_PROXIES="http://user:pass@1.2.3.4:8080,socks5://..." \
python3 -m agents.agent ...

# 轮询
DOUYIN_AGENT_PROXY_MODE=round_robin ...

# 不使用代理
DOUYIN_AGENT_PROXY_MODE=none
```

管理员手动创建任务：`POST /api/tasks {share, method, priority}`。

### M3: ASR 语音识别

视频下载完成后可触发转写为文本。

环境变量：
```bash
export ASR_PROVIDER=qwen            # qwen / stub / whisper / dashscope

# qwen（本地 Qwen3-ASR，独立 venv，GPU 推理）
export ASR_QWEN_PYTHON="C:\Users\textz\qwen3-asr\.venv\Scripts\python.exe"
export ASR_QWEN_DEVICE=cuda:0       # 或 cpu
# 可选：
export ASR_QWEN_SCRIPT="C:\Users\textz\qwen3-asr\transcribe.py"   # 默认 venv 根目录下
export ASR_QWEN_MODEL="模型目录"                                   # 默认 transcribe.py 内置
export ASR_QWEN_TIMEOUT=7200      # 单次子进程超时秒数

# 或
export ASR_PROVIDER=whisper
export OPENAI_API_KEY=sk-...        # whisper 时必填
# 或
export DASHSCOPE_API_KEY=sk-...     # dashscope 时必填
```

API：
- `POST /api/bookmarks/{id}/transcribe` —— 异步触发单个转写（本地文件缺失时自动从 OSS 拉临时副本）
- `GET /api/bookmarks/{id}/transcript` —— 取结果
- `POST /api/bookmarks/transcribe_oss_batch?limit=50` —— 批量转写 OSS 上的视频（跳过已完成的，返回 `{"enqueued": n}`）

转写会写回 `bookmarks.transcript_status` 和 `transcripts` 表。

### M4: MCP 服务

实现 MCP (Model Context Protocol) JSON-RPC 2.0 over HTTP。让 Claude Desktop / Cherry Studio 等客户端调用。

```json
POST /mcp
{
  "jsonrpc": "2.0",
  "id": "1",
  "method": "tools/call",
  "params": {
    "name": "list_bookmarks",
    "arguments": {"limit": 10}
  }
}
```

支持的 tools：
- `list_bookmarks` / `get_bookmark` / `search_by_tag`
- `create_link_bookmark` / `create_video_bookmark` / `create_note_bookmark`
- `delete_bookmark`
- `list_tags` / `list_lists`
- `transcribe_video`

### M5: 导入导出

```bash
# 导出
curl "http://127.0.0.1:9700/api/export?format=json"     # /csv /pocket /html /markdown /karakeep
curl "http://127.0.0.1:9700/api/export?format=karakeep"

# 导入
curl -F "file=@pocket.csv" "http://127.0.0.1:9700/api/import?format=pocket"

# 示例文件
curl "http://127.0.0.1:9700/api/import/sample/html"
```

### M6: 定时备份

每天 UTC 19:00（CST 03:00）自动备份数据库 + dist 目录到 OSS `backups/` 前缀，保留 30 份。

```bash
# 立即备份
curl -X POST http://127.0.0.1:9700/api/backups/run

# 列出备份
curl http://127.0.0.1:9700/api/backups

# 恢复
curl -X POST "http://127.0.0.1:9700/api/backups/restore?key=backups/backup-20260101-030000.tar.gz"
```

环境变量：`BACKUP_HOUR=19` / `BACKUP_KEEP=30` / `BACKUP_PREFIX=backups/` / `BACKUP_DISABLE=1` 关闭。

