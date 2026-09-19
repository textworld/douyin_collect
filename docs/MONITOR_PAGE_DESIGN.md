# 监控页设计方案（Jobs + Agents）

## 一、目标

新增两个受保护路由（侧栏导航入口）：

1. **`/monitor/jobs`** —— 离线 Jobs 列表：按创建时间倒序，显示状态、进度、**耗时**、关联书签；点击行展开日志面板。
2. **`/monitor/agents`** —— 在线 Agents 列表：显示心跳、上次活动、所属任务；点击查看 agent 当前正在执行的任务。

两个页面**独立**，URL 不同、可分别刷新/收藏/分享；共享一套 header（带 tabs 互相切换）+ 共享同一份 `App.css` 样式 token。

## 二、后端改动

### 2.1 数据库（`backend/database.py`）

#### 2.1.1 jobs 表新增字段

```sql
ALTER TABLE jobs ADD COLUMN started_at   TEXT;   -- 第一次切到 running 的时间
ALTER TABLE jobs ADD COLUMN finished_at  TEXT;   -- 切到 done/failed 的时间
```

迁移脚本加到 `_migrate()`，`_now()` 写入。`CURRENT_SCHEMA_VERSION` → **8**，MIGRATION_HISTORY 加 `"8: jobs.started_at / finished_at + job_logs table"`。

#### 2.1.2 新表 `job_logs`

```sql
CREATE TABLE IF NOT EXISTS job_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT NOT NULL,
    level      TEXT NOT NULL DEFAULT 'info',   -- info / warn / error
    message    TEXT NOT NULL,
    ts         TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_job_logs_job ON job_logs(job_id, id);
```

#### 2.1.3 新函数

```python
# 数据库层
def append_job_log(db_path, job_id, message, level="info") -> None
def list_job_logs(db_path, job_id, limit=2000) -> list[dict]
def delete_job_logs(db_path, job_id) -> None   # 重试时清理
```

### 2.2 后台 worker（`backend/jobs.py`）

在 `process_video_download / process_metadata_fetch / process_transcribe` 三个函数的 `update_job(..., status="running", ...)` 处：

- 改用 `database.update_job(... started_at=_now())`（**只在 created_at → running 的第一次切换时**写入；后续更新 running 不覆盖）
- 在关键节点（解析成功、下载进度 50% / 100%、上传 OSS 成功/失败）调用 `database.append_job_log(job_id, message)`
- 在 `update_job(... status="done"/"failed")` 处统一加 `finished_at=_now()`

实现细节：用一个内部 helper

```python
def _transition(db_path, job_id, status=None, **fields):
    fields["updated_at"] = database.now()
    if status is not None:
        fields["status"] = status
        # 取当前 job，决定是否写 started_at / finished_at
        cur = database.get_job(db_path, job_id) or {}
        prev = cur.get("status")
        if status == "running" and not cur.get("started_at"):
            fields["started_at"] = database.now()
        if status in ("done", "failed"):
            fields["finished_at"] = database.now()
            if not cur.get("started_at"):
                fields["started_at"] = database.now()
    database.update_job(db_path, job_id, **fields)
```

让所有 `update_job` 调用都通过 `_transition`，**避免每个调用点都改一遍**。

### 2.3 API 改动（`backend/routers/jobs.py`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET  | `/api/jobs` | 现有，扩展 `JobView` 加 `started_at/finished_at/duration_ms` |
| GET  | `/api/jobs/{id}` | 同上 |
| **GET** | **`/api/jobs/{id}/logs`** | 返回该 job 的全部日志行，按 id ASC |
| **POST** | **`/api/jobs/{id}/retry`** | 失败的 job 重新入队（清日志、改 pending、清 finished_at） |
| **DELETE** | **`/api/jobs/{id}`** | 删除一条 job（含 job_logs） |

`/api/jobs` 支持 query 参数：
- `status=done|failed|running|pending` 过滤
- `kind=download|fetch_meta|transcribe` 过滤
- `limit`（默认 100，上限 500）

### 2.4 Schemas（`backend/schemas.py`）

```python
class JobView(BaseModel):
    id: str
    kind: str
    bookmark_id: int | None
    status: str
    progress: float
    error: str | None = None
    payload: str | None = None
    created_at: str
    updated_at: str
    started_at: str | None = None          # 新
    finished_at: str | None = None         # 新
    duration_ms: int | None = None         # 新（前端不用算，服务端给）

class JobLogView(BaseModel):
    id: int
    job_id: str
    level: str
    message: str
    ts: str
```

`duration_ms`：在 `JobView.from_row` 里根据 `started_at / finished_at` 计算（前端不用关心）。

### 2.5 Agents API 增强（`backend/routers/agents.py`）

`GET /api/agents` 扩展返回字段：

```json
{
  "id": "agent-abc",
  "name": "my-laptop",
  "meta": "{\"platform\":\"macOS\"}",
  "last_seen": "2026-09-19T...",
  "created_at": "2026-09-18T...",
  "online": true,                  // 新：服务端算，<= 60s 内 heartbeat → true
  "current_task_id": 12,           // 新：当前 claim 的 download_task.id（如果有）
  "current_task_status": "downloading"  // 新
}
```

服务端加一个 `list_agents_extended(db_path, user_id)` 函数：JOIN agents + download_tasks，取每个 agent 最新一条 `status IN ('claimed', 'downloading')` 的 task 作为 current。

## 三、前端改动

### 3.1 新增两个路由（受保护）

`App.jsx` 加：
```jsx
<Route path="/monitor"           element={<Navigate to="/monitor/jobs" replace />} />
<Route path="/monitor/jobs"      element={<RequireAuth><JobsMonitorPage /></RequireAuth>} />
<Route path="/monitor/agents"    element={<RequireAuth><AgentsMonitorPage /></RequireAuth>} />
```

`/monitor` 默认跳 `/monitor/jobs`（保持侧栏点击"监控中心"默认落在 jobs 上）。

### 3.2 共享 `MonitorLayout` 组件

两个页面共用同一个 header + tabs 容器（导航一致性）：

```jsx
// components/MonitorLayout.jsx
export default function MonitorLayout({ tab, children }) {
  return (
    <div className="settings-page">           // 复用 settings 的布局 token
      <header>
        <a href="/">← 返回</a>
        <h2>监控中心</h2>
      </header>
      <div className="settings-tabs">
        <NavLink to="/monitor/jobs"
          className={({ isActive }) => isActive ? 'active' : ''}>
          📋 Jobs
        </NavLink>
        <NavLink to="/monitor/agents"
          className={({ isActive }) => isActive ? 'active' : ''}>
          🤖 Agents
        </NavLink>
      </div>
      <div className="settings-content">
        {children}
      </div>
    </div>
  )
}
```

### 3.3 `pages/JobsMonitorPage.jsx`

布局（桌面 1440 宽）：

```
┌─────────────────────────────────────────────────────────────────┐
│  ← 返回    监控中心                                              │
├─────────────────────────────────────────────────────────────────┤
│  [📋 Jobs]  [🤖 Agents]    ← tabs，当前在 Jobs                  │
├─────────────────────────────────────────────────────────────────┤
│  Jobs (23)                                  ↻ 自动刷新 2s   [⏸] │
│  过滤：[全部]  [●进行中 1]  [✓完成 18]  [✗失败 4]                │   状态 chips
│                                                                  │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │ #abc123  ⬇ download   ✓ done      12.3s   bm:42            │ │   紧凑行
│  │ #def456  🎤 transcribe ✗ failed    8.1s    bm:55            │ │
│  │ #ghi789  🔗 fetch_meta ● running   3%   0.4s   bm:78        │ │   进度条
│  └─────────────────────────────────────────────────────────────┘ │
│  (点击行展开 → 下方插入日志面板：)                                │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │ Logs for #abc123          [复制] [↻ 重试] [✕ 关闭]          │ │
│  │ 14:32:01  info   解析成功，aweme_id=7300...                  │ │
│  │ 14:32:02  info   开始下载 ...                                │ │
│  └─────────────────────────────────────────────────────────────┘ │
│                                                                  │
│  [加载更多...]                                                   │   滚动到顶部分页，默认 50 条
└─────────────────────────────────────────────────────────────────┘
```

### 3.4 `pages/AgentsMonitorPage.jsx`

布局：

```
┌─────────────────────────────────────────────────────────────────┐
│  ← 返回    监控中心                                              │
├─────────────────────────────────────────────────────────────────┤
│  [📋 Jobs]  [🤖 Agents]    ← tabs，当前在 Agents                │
├─────────────────────────────────────────────────────────────────┤
│  Agents (2)                                  ↻ 自动刷新 3s   [⏸] │
│  过滤：[全部 2]  [●在线 1]  [○离线 1]                            │
│                                                                  │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │ ● my-laptop    12s 前心跳   当前任务 #12（downloading）    │ │
│  │   meta: {"platform":"macOS","py":"3.12"}    注册于 2026-09-18│ │
│  ├─────────────────────────────────────────────────────────────┤ │
│  │ ○ old-server    2h 前心跳   无进行中任务                     │ │
│  │   meta: {"platform":"linux"}              注册于 2026-09-10   │ │
│  └─────────────────────────────────────────────────────────────┘ │
│                                                                  │
│  (点击 agent 行展开 → 该 agent 历史任务列表，从 /api/tasks 拉)   │
└─────────────────────────────────────────────────────────────────┘
```

### 3.5 交互细节

- **状态过滤**：chip 样式，激活态用 `--accent` 红底，点击切换过滤条件
- **自动刷新**：
  - Jobs 页面：默认 2s 拉 `/api/jobs`（只拉这一页需要的），用户暂停或展开日志时降频到 5s（避免日志面板闪烁）
  - Agents 页面：默认 3s 拉 `/api/agents`（agent 状态变化频率低，3s 足够）
  - 两个页面的轮询**互不干扰**，独立计时、独立暂停按钮
- **行点击展开**：点击 job 行 → 下方插入 `<details>` 式日志面板；再点收起；同时只允许一个展开
- **展开日志**：单独 `GET /api/jobs/{id}/logs`，**不**轮询（log 是已发生的事实，不变）
- **失败重试**：`POST /api/jobs/{id}/retry` → 重新 create_job（同一个 bookmark_id），旧 job 标记 `superseded`（不删，保留历史）
- **耗时显示**：
  - done/failed：`12.3s`（秒级，>60s 显示 `1m 23s`，>1h 显示 `1h 5m`）
  - running：实时显示 `已运行 12.3s`（每秒本地计时，不重新请求）
  - pending：显示 `—`
- **进度条**：running 行带细长进度条，宽度 = progress%

### 3.6 侧栏入口（`components/Sidebar.jsx`）

在 sidebar.brand 下方、`scroll` 区块上方加一个**独立分隔区**，与书签筛选互不干扰：

```jsx
<aside className="sidebar">
  <div className="brand">...</div>

  <NavLink to="/monitor/jobs"
    className={({ isActive }) =>
      'sidebar-monitor-link' + (isActive ? ' active' : '')
    }>
    <span className="icon">📋</span>
    <span className="label">监控中心</span>
    <span className="badge">{counts.jobs_active || '·'}</span>   {/* jobs 进行中计数（可选） */}
  </NavLink>

  <div className="scroll">{/* 原书签筛选代码不变 */}</div>
</aside>
```

- 点击默认跳 `/monitor/jobs`（路由重定向）
- `active` 高亮同时匹配 `/monitor/jobs` 和 `/monitor/agents`（用 `useMatch` 判断路径前缀）
- 不复用 `kind: 'all' / 'type' / ...` 逻辑，避免污染书签筛选状态

### 3.7 TopBar 入口

不动（保持顶部紧凑）。

### 3.8 样式

复用 settings 页 + 主页面已有的 token：
- 表格 `.settings-content table`
- 字段标签 `.field-label`
- 状态色：`--ok` / `--err` / `--warn` / `--accent`
- 新增 `.log-line`：等宽字体、暗色背景、左侧 3px 色条按 level 区分（info/灰，warn/黄，error/红）
- 新增 `.sidebar-monitor-link`：与 `.sidebar .item` 同宽同高，独立 active 高亮（accent 红）

## 四、API 新增 / 改动汇总

| 方法 | 路径 | 改动 | 鉴权 |
|---|---|---|---|
| GET    | /api/jobs                  | 加 started_at/finished_at/duration_ms + status/kind 过滤 | 需登录 |
| GET    | /api/jobs/{id}             | 同上 | 需登录 |
| **GET**    | **/api/jobs/{id}/logs**        | 新增 | 需登录 |
| **POST**   | **/api/jobs/{id}/retry**      | 新增 | 需登录 |
| **DELETE** | **/api/jobs/{id}**            | 新增 | 需登录 |
| GET    | /api/agents                | 加 online / current_task_id / current_task_status | 需登录 |

## 五、数据迁移 / 兼容

- 现有 `jobs` 表 7.x → 8.x 迁移：`ALTER TABLE jobs ADD COLUMN started_at TEXT / finished_at TEXT`（可空，老 job 不补全，duration 显示 `—`）
- 新表 `job_logs` 不影响旧数据
- 前端向后兼容：新字段缺失时（migration 没跑）显示 `—`，不报错
- 启动时检测 schema_version，未达 8 自动跑迁移

## 六、不在本次范围内

- Download Tasks（`/api/tasks`）的监控 —— 单独的 download_tasks 表与 jobs 是两套，监控页**只**显示 jobs（已在跑的 douyin 下载、metadata 抓取、ASR 转写）；agent 端拉走执行的 download_tasks 在 Agents 行里以"当前任务"形式体现
- WebSocket 推送（替代轮询）—— 本期用 2s 轮询足够
- 日志导出（下载 .txt）—— 复制按钮已够用
- 历史任务保留策略（目前 jobs 表只 `LIMIT 50`，监控页可加个"显示 100 / 500"切换器）

## 七、风险与回滚

- 改动 `database.py` 的 `_migrate` 是**加法**，可空，老数据不会丢；schema_version 升 8 后不兼容 7，但本仓库用户都是单库场景，可接受
- 后台 worker 把 `update_job` 全部改走 `_transition`，**改动面较大**，需要逐个验证三种 worker（download / fetch_meta / transcribe）的 happy path 与异常 path
- 前端两个新页面（`/monitor/jobs` + `/monitor/agents`）不破坏现有路由，`RequireAuth` 守卫复用

## 八、实施顺序（建议）

1. 数据库迁移 + `_transition` + JobView 字段（验证 API 返回新字段）
2. 后台 worker 替换 update_job → _transition + 在关键点 append_job_log
3. 新增 /jobs/{id}/logs /retry DELETE 三个路由
4. /agents 扩展字段（在线判定 + current_task）
5. 前端 MonitorPage + sidebar 入口 + styles
6. 联调：手动触发 download / fetch_meta / transcribe 三种 job，验证监控页实时刷新 + 日志展开

预估改动量：
- backend: ~150 行新代码 / 改动（database + jobs + routers/jobs + routers/agents + schemas）
- frontend: ~350 行（MonitorPage + 表格 + 日志 + sidebar）
- styles: ~80 行
- 总计 ~600 行
