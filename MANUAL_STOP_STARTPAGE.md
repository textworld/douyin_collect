# 收藏同步：手动停止 & 从第几页开始同步

## 功能概述

`http://127.0.0.1:9700/settings/collection` 页面现在支持：

1. **手动停止同步** — 在运行中的同步任务列表上点击「停止」按钮
2. **从第几页开始同步** — 触发同步时输入「起始页」，用于断点续传

---

## 后端 API

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/collection/sync` | POST | 触发同步，Body 新增 `start_page` (1-50) |
| `/api/collection/sync/stop/{run_id}` | POST | 手动停止指定运行中的同步任务 |
| `/api/collection/sync/runs/{run_id}` | GET | 查看任务详情，返回 `start_page` / `stopped_at` |

`SyncRunView` 新增字段：
- `start_page` (1, 默认): 从第几页开始同步（1-indexed）
- `status` 增加 `stopped` 状态（实际用 `failed` + `stopped_at` 标记）
- `stopped_at`: 手动停止的时间戳

## 使用方式（UI）

### 开始同步（带起始页）
1. 在「触发增量同步」区域选择 Cookie
2. 设置翻页数、每页数量
3. 在「起始页（1-50，默认 1）」输入框输入起始页码（例如 3）
4. 选择拉取方式（TikHub / jiji262）
5. 点击「开始同步」

### 手动停止
1. 在下方「同步历史 / 运行中任务」区域找到目标任务
2. 任务标题右侧会出现「停止」按钮（仅运行中/排队时显示）
3. 点击「停止」→ 确认后发送停止信号
4. 按钮变「停止中…」，状态变为「失败」，`stopped_at` 被设置

## 技术实现细节

- **DB schema**: 新增 `start_page` (INT, DEFAULT 1) 到 `collection_sync_runs` 表（迁移 v15）
- **Worker 检查**: `_check_stopped()` 每页执行后检查 DB 的 `stopped_at`
- **jiji262 停止**: 若 jiji262 子进程仍在跑，停止信号会在下一轮循环检查时生效
- **前端**: CollectionSettingsPage.jsx 新增 startPage state / start_page 输入框 / stopSync handler / 停止按钮
- **API**: api.js 新增 `stopCollectionSyncRun(id)`

## 测试覆盖

- 所有 349 个测试通过
- 新增 UI 测试：start_page 字段、停止按钮、LogPanel 默认展开

## 注意事项

- 同时只能对一个 Cookie 运行一个同步任务（互斥锁），并发任务会跳过
- 停止信号是「软停止」：会在当前页处理完后检查 `stopped_at` 并终止
- Cookie 失效等错误会立即终止并写 `error` 字段，不会进入等待
