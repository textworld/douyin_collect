# 收藏同步（M7）

把抖音个人收藏自动同步到本项目的 bookmarks 表里。

> v10 新增。基于 TikHub `douyin_web.fetch_user_collection_videos` 端点。

## 背景

- **目标用户**：想批量备份自己收藏的抖音视频的人
- **核心约束**：
  - 端点需要**用户自己的网页版抖音 cookie**（包含登录态）
  - 增量同步：重复跑同一账号不会重复下载
  - 单 cookie 单飞：同一 cookie 同时只跑一个任务（避免互相把对方限速打死）

## 架构

```
┌──────────┐     GET /api/collection/sync       ┌─────────────────┐
│  前端    │ ─────────────────────────────────▶ │  routers/       │
│ (设置页) │                                      │  collection.py  │
└──────────┘     返回 SyncRunView (status=pending) └────────┬────────┘
                                                            │ 启动后台线程
                                                            ▼
                                                   ┌─────────────────┐
                                                   │  collection.py  │
                                                   │  sync_collection│
                                                   └────────┬────────┘
                                                            │ 翻页调
                                                            ▼
                                                   ┌─────────────────┐
                                                   │  tikhub_client  │
                                                   │  fetch_user_    │
                                                   │ collections     │
                                                   │ (一级+二级)      │
                                                   └────────┬────────┘
                                                            │
                                                            ▼ 调 TikHub 服务
                                                   (用 TikHub API key + 用户 cookie)
                                                            │
                                                            ▼ 返回 aweme_list
                                                            │
                                                            ▼ 增量去重 → createBookmark
                                                            │
                                                            ▼ 复用 download job 链路
```

## 数据流

1. **前端**：用户在「设置 → 收藏同步」粘贴抖音网页版 Cookie 原文
2. **API**：服务端 `secret.encrypt_cookie()` Fernet 加密 → BLOB 存 `douyin_cookies` 表
3. **触发同步**：POST `/api/collection/sync` → 创建 `collection_sync_runs` 记录（status=pending）
4. **后台 worker**：
   - 从 DB 拿加密 cookie → `secret.decrypt_cookie()` → 原文
   - 翻页调 TikHub（cursor 翻页，每页 `count_per_page` 条）
   - 对每条：抽 `aweme_id` → 查 `list_known_aweme_ids()` 去重
     - 已存在 → `skipped_count++`
     - 新 → `create_bookmark()` + 创建 download job（走现有 video 下载链路）
5. **完成**：更新 `collection_sync_runs` 的 status=done/failed + 计数器 + logs
6. **前端轮询**：每 2 秒拉一次 `/api/collection/sync/runs`，看进度（直到 status 不是 pending/running）

## 关键表

### douyin_cookies
```sql
id           INT PK
user_id      INT       -- 多用户隔离
label        TEXT      -- "主号" / "工作号"（同 user 内唯一）
nickname     TEXT      -- 抖音昵称（首次同步后回填）
sec_uid      TEXT      -- 抖音 sec_uid（同步后回填）
encrypted    BLOB      -- fernet 加密的 cookie 原文
cookie_len   INT       -- 原文字符串长度（脱敏显示用）
created_at   TEXT
updated_at   TEXT
last_used    TEXT      -- 上次用来同步的时间
last_sync    TEXT      -- 上次成功同步时间
```

### collection_sync_runs
```sql
id             INT PK
user_id        INT
cookie_id      INT FK -> douyin_cookies
status         TEXT   -- pending/running/done/failed
cursor         INT    -- 当前翻页游标
max_pages      INT    -- 配置：本任务最多翻多少页
count_per_page INT    -- 配置：每页多少条
total_seen     INT    -- 累计翻页拿到的总数
new_count      INT    -- 实际新建 bookmark 的数量
skipped_count  INT    -- 已存在跳过的数量
failed_count   INT    -- 解析/创建失败的数量
last_cursor    INT    -- 最后一次成功翻页的 cursor
logs           TEXT   -- JSON 数组（每页一行摘要）
error          TEXT   -- 顶层错误（Cookie 失效等）
created_at     TEXT
started_at     TEXT
finished_at    TEXT
```

## FERNET 密钥管理

- **优先级**：`FERNET_KEY` 环境变量 > `data/fernet.key` 文件（自动生成，权限 600）
- **首次启动**：自动生成到 `data/fernet.key`（umask 077 保证权限）
- **轮换**：
  1. 生成新 key：`python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
  2. 替换 FERNET_KEY（env 或文件）
  3. **警告**：旧 cookie 用旧 key 加密，换 key 后所有历史 cookie 不可恢复（用户需重新添加）

## 为什么增量去重按 share 字段而不是 aweme_id 列

`bookmarks` 表没有 `aweme_id` 列，但有 `share` 字段（抖音分享文本），里面通常含 19 位数字 ID。
`list_known_aweme_ids()` 用正则提取 share 里的数字 ID，作为已知 ID 集合。
这样不需要给 bookmarks 加新列、不需要迁移老数据。

## Cookie 失效处理

`fetch_user_collection_videos` 在 cookie 失效时返回 status_code=302/401/403（或抛异常）。
`collection.sync_collection` 检测到这些 code 时立即终止，不再继续翻页——避免浪费后续 API 调用。
终止后 run.status=failed，error 字段写入具体原因。

## 限流处理

TikHub 对 `douyin/web/*` 端点做了频率限流，连续调用会随机返 400（提示词说"不会被扣费"是误导）。

重试策略（`tikhub_client._call_with_retry`）：
- 默认重试 **8 次**，不重试 401/403/404/402（鉴权/参数错/余额不足）
- 退避 **10/20/40/80/120/120/120/120 秒**（上限 120 秒）
- 加 **±25% jitter** 避免多客户端同时重试压垮服务
- 翻页间隔默认 **5 秒**（带 ±30% jitter），防止连续成功调用叠加触发限流
- httpx 超时设置：connect=10s / **read=60s** / write=30s / pool=10s
- 捕获网络异常（httpx.TimeoutException / ConnectError）也作为重试条件

最坏情况：1 页重试 8 次 × 120 秒退避 ≈ 17 分钟（单页）。

## 并发控制

`_active_syncs: dict[int, threading.Event]` 模块级字典，按 `cookie_id` 串行化。
同一个 cookie 同时只能跑一个同步任务；后续触发会立即失败并写错误信息。

## 局限 / 未来工作

- **暂未实现**：定时同步（cron / APScheduler），目前只能手动触发
- **暂未实现**：UI 上拉取「收藏列表预览」（只看不下），只做增量下载
- **暂未实现**：收藏夹**选择性同步**（白名单/黑名单某个 collects_id），目前全量
- **暂未支持**：分页超过 50 条 / cursor 翻到 10000+ 的极端情况