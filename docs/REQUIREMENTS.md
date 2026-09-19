# 拾光 · Douyin Collect —— 功能扩展需求分析

> 在已有的 `FastAPI + SQLite + Vite/React` 单用户收藏站点上，逐步加入下列能力。
> 单用户系统、单机部署场景为主，不引入分布式锁/消息队列等重型组件。

---

## 1. Agent 下载机制

### 1.1 场景
- 服务端只负责接收"待下载"任务（可能是 webhook、CLI 粘贴、API 调用）。
- 下载由独立的 **Agent 进程** 完成（可以跑在另一台机器/容器里）。
- Agent 拉取任务 → 拉取代理 IP → 解析 → 下载 → 上传 OSS → 报告结果。

### 1.2 数据模型
新表 `download_tasks`：
```
id              INTEGER PRIMARY KEY AUTOINCREMENT
share           TEXT NOT NULL          -- 抖音分享文本
url             TEXT                   -- 直接给 URL 的情况
method          TEXT DEFAULT 'tikhub'  -- tikhub / tiktok_parser / agent
status          TEXT DEFAULT 'pending' -- pending / claimed / downloading / uploaded / failed
agent_id        TEXT                   -- 哪个 agent 认领
proxy_used      TEXT                   -- 用了哪个代理
result_path     TEXT                   -- 本地路径（agent 上报）
result_size     INTEGER
oss_url         TEXT                   -- 上传后的 OSS URL
aweme_id        TEXT                   -- 解析后提取
title           TEXT
error           TEXT
priority        INTEGER DEFAULT 0      -- 抢占式优先级
claimed_at      TEXT
finished_at     TEXT
created_at      TEXT
updated_at      TEXT
```

新表 `agents`：
```
id              TEXT PRIMARY KEY      -- 客户端 UUID
name            TEXT                   -- 用户给 agent 起名
api_token       TEXT UNIQUE NOT NULL   -- 用来调服务端 API
last_seen       TEXT                   -- 心跳
created_at      TEXT
```

### 1.3 协议（Agent ↔ Server）
所有接口需要 `Authorization: Bearer <api_token>`：
| Method | Path | 说明 |
|---|---|---|
| `POST` | `/api/agent/register` | 注册 agent，返回 api_token |
| `POST` | `/api/agent/heartbeat` | 心跳 |
| `GET`  | `/api/agent/tasks?limit=5` | 拉取 pending 任务（claim 时同时设 status=claimed） |
| `POST` | `/api/agent/tasks/{id}/progress` | 进度回报 |
| `POST` | `/api/agent/tasks/{id}/result` | 完成回报（带 oss_url/title） |
| `POST` | `/api/agent/tasks/{id}/fail` | 失败回报 |

### 1.4 Agent 本地实现
新建 `agents/python/` 目录：
- `agent.py` —— 主循环（heartbeat + 拉任务 + 调度）
- `proxy_pool.py` —— 代理池抽象
- `downloader.py` —— 调用 `douyin_download.parse_via_*` + 下载
- `config.yaml` —— 配置

### 1.5 代理池抽象
`ProxyProvider` 协议：
```
async get_proxy() -> Optional[Proxy]
async report_failure(proxy)
async report_success(proxy)
```

内置实现：
- `StaticProxyProvider` —— 从 yaml 列表读取
- `EnvProxyProvider` —— 从环境变量读
- `FreeProxyProvider` —— 抓 free-proxy-list.net（可选）

### 1.6 优先级 / P0
**优先级**：P0
**理由**：用户提的第一项需求，且让单机 → 真正分布式可扩展。

---

## 2. MCP 服务（Model Context Protocol）

### 2.1 场景
让 Claude Desktop / Cursor 等 LLM 客户端直接读取/写入书签。

### 2.2 协议
实现 MCP 协议的 JSON-RPC 2.0 over HTTP + SSE：
- `GET  /mcp`              —— 握手
- `POST /mcp`              —— JSON-RPC 调用
- `GET  /mcp/sse`          —— server-sent events（推送）

### 2.3 暴露的 Tools
| Tool | 输入 | 输出 |
|---|---|---|
| `list_bookmarks` | `{list_id?, tag?, search?, limit?}` | `Bookmark[]` |
| `get_bookmark` | `{id}` | `Bookmark` |
| `create_link_bookmark` | `{url, title?, tags?}` | `Bookmark` |
| `create_video_bookmark` | `{share, tags?}` | `Bookmark` |
| `create_note_bookmark` | `{title, content, tags?}` | `Bookmark` |
| `delete_bookmark` | `{id}` | `{ok: bool}` |
| `search_by_tag` | `{tag}` | `Bookmark[]` |
| `list_tags` | `{}` | `Tag[]` |
| `list_lists` | `{}` | `List[]` |
| `transcribe_video` | `{bookmark_id}` | `{text, language}` |

### 2.4 优先级：P0

---

## 3. API Token 认证

### 3.1 场景
让 Agent、CLI、第三方脚本能用 token 调 API 而不是 cookie。

### 3.2 数据模型
新表 `api_tokens`：
```
id          INTEGER PRIMARY KEY
user_id     INTEGER NOT NULL
name        TEXT NOT NULL           -- "my-cli", "agent-laptop"
token_hash  TEXT UNIQUE NOT NULL    -- 存 hash，原值只在创建时显示
scopes      TEXT DEFAULT '*'        -- 逗号分隔: 'read', 'write', 'agent'
last_used   TEXT
expires_at  TEXT
created_at  TEXT NOT NULL
```

### 3.3 接口
- `POST   /api/tokens` —— 创建（返回原值一次）
- `GET    /api/tokens` —— 列表（不含 token）
- `DELETE /api/tokens/{id}` —— 删除
- `Authorization: Bearer <token>` —— 所有非 auth/* 接口都接受

### 3.4 优先级：P0

---

## 4. ASR（语音识别）抽象

### 4.1 场景
- 抖音视频下载后能自动转字幕，方便后续搜索/AI 处理。
- 用户可能用不同的 ASR 服务（DashScope / OpenAI Whisper / 字节 ASR / 腾讯云）。

### 4.2 数据模型
新表 `transcripts`：
```
id            INTEGER PRIMARY KEY
bookmark_id   INTEGER NOT NULL
provider      TEXT NOT NULL          -- 'dashscope' / 'openai_whisper' / ...
language      TEXT                   -- 'zh' / 'en'
text          TEXT NOT NULL
segments      TEXT                   -- JSON: [{start, end, text}]
duration      REAL                   -- 时长（秒）
created_at    TEXT NOT NULL
```

bookmarks 增加 `transcript_id` 外键（可选）+ `transcript_status`（pending/done/failed）。

### 4.3 抽象接口
```python
class ASRProvider(Protocol):
    name: str
    def transcribe(self, audio_path: Path, language: str = "auto") -> Transcript: ...
```

内置实现：
- `OpenAIWhisperProvider`（openai.audio.transcriptions.create）
- `DashScopeParaformerProvider`（阿里 dashscope）
- `StubProvider`（直接返回空，方便开发）

### 4.4 触发
- 视频下载完成 → 创建 `transcribe` job，调用 ASR provider。
- 用户手动调 `POST /api/bookmarks/{id}/transcribe`。

### 4.5 优先级：P0

---

## 5. 导入导出

### 5.1 格式
- **Pocket CSV**（title, url, time_added, tags）
- **Raindrop JSON**
- **Karakeep JSON**
- **Netscape HTML**（书签浏览器标准）
- **JSON**（自定义完整 dump）
- **Markdown**（笔记类书签）

### 5.2 接口
- `GET  /api/import/sample/{format}` —— 下载示例
- `POST /api/import?format=...` —— 上传导入
- `GET  /api/export/{format}` —— 导出所有书签

### 5.3 优先级：P1

---

## 6. 定时备份

### 6.1 场景
- 每天凌晨把整个 SQLite + dist 目录打包 tar.gz 上传到 OSS。
- 提供 web 界面查看历史备份 / 一键恢复。

### 6.2 实现
- 新建 `backend/backup.py`
- 用 `asyncio` 启动后台 task（APScheduler 或简单 `while sleep`）
- 默认每天 03:00 执行（cron 风格可配）
- 备份文件命名：`backup-YYYYMMDD-HHMM.tar.gz`，上传到 `textworld-sonic/backups/` 下
- 保留最近 30 个，超过的同步删除 OSS 端旧备份

### 6.3 接口
- `GET  /api/backups` —— 列出 OSS 上的备份
- `POST /api/backups/{key}/restore` —— 恢复（覆盖前先确认）
- `POST /api/backups/run` —— 立即触发一次

### 6.4 优先级：P1

---

## 实现路线图

| 阶段 | 任务 | 估计改动 |
|---|---|---|
| **M1** | 数据库加表 + API Token（基础）| 2 表 + 4 端点 |
| **M2** | Agent 拉取协议（tasks + heartbeat + progress） | 1 表 + 6 端点 |
| **M3** | ASR 抽象 + DashScope/Whisper provider | 1 表 + 1 模块 + 1 端点 |
| **M4** | MCP server（JSON-RPC） | 新模块 + 10 个 tool |
| **M5** | 导入导出（5 种格式）| 1 模块 + 4 端点 |
| **M6** | 定时备份 + 恢复 | 1 模块 + 3 端点 |
| **M7** | Python agent 客户端 + 代理池 | 新目录 `agents/python/` |
| **M8** | 前端适配（tokens、agents、backups 页面、ASR 按钮） | 4 个新页面 |

---

## 风险

- **MCP**: JSON-RPC + SSE 需要 FastAPI 流式响应，调试略复杂。
- **Agent**: 需要防止同一任务被多 agent 重复领取（用事务 + status 锁）。
- **ASR**: 视频长时（10min+）可能超时，需要分片 + 断点续传。
- **备份**: 恢复时要锁库 + 重启服务，否则写入冲突。

---

## 待用户决策（确认后开始实现）

1. ✅ **优先级确认**：同意 P0/P1 分批？
2. ✅ **API Token 默认作用域**：`read, write, agent, admin` 四档够吗？
3. ✅ **ASR 默认 provider**：用 OpenAI Whisper 还是阿里 DashScope？
4. ✅ **Agent 语言**：用 Python 还是 Go？
5. ✅ **MCP**：是否需要 SSE 推送（书签实时同步）还是只支持 request/response？
6. ✅ **备份频率**：默认每天 03:00，保留 30 份？需要随时调整吗？

> 默认推荐：API Token 四档；ASR 用 DashScope（中文准，便宜）+ Whisper（兜底）；Agent 用 Python；MCP 仅 request/response（够用）；备份 03:00 / 保留 30。