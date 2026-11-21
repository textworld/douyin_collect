# 优化方案

> 状态更新（2026-11-21）：本轮复查后，测试 475 全过、ruff 全清、前端构建通过。
> 高优先级 0–10 已落地。未做的中低优先级见文末「后续可做」。

## 高优先级（真实问题）

### 0. 本地磁盘自动释放（OSS 上传成功后）
- 实现：见 `web/backend/jobs.py:_finalize_download` + `deps.release_local_after_oss_enabled()`
- 默认 ON（OSS 启用时）；`DOUYIN_RELEASE_LOCAL_AFTER_OSS=0` 关
- DB 列 `bookmarks.local_released` + `released_at`（schema v11）
- 本地缺失时播放/下载走 302 → oss_url；ASR 自动从 OSS 拉 temp
- **v2（本次）**：`oss_url` 不再存预签名 URL，改存稳定的 object key。
  播放/下载时由后端调 `oss.generate_presigned_url(key)` 实时算新签名 → 302，**永不失效**。
  历史 URL 数据启动时自动迁移为 key。
- 测试：`tests/test_release_local.py`（26 用例）

### 1. `app.py` 拆分路由
当前 984 行单文件，按功能拆为：
- `routers/auth.py` — auth/* 路由
- `routers/bookmarks.py` — bookmarks/*
- `routers/lists.py`
- `routers/tags.py`
- `routers/jobs.py`
- `routers/agents.py` — agents + agent/*
- `routers/tokens.py`
- `routers/tasks.py` — tasks
- `routers/transcripts.py` — bookmarks/{id}/transcribe|transcript
- `routers/importer.py` — import/export
- `routers/backup.py` — backups/*
- `routers/files.py` — files/{id}
- `routers/mcp.py` — mcp

主 `app.py` 只保留 FastAPI 实例 + 路由注册。

### 2. Pydantic v2 `from_attributes` 替换手写映射
- 所有 `*View` 模型加 `model_config = ConfigDict(from_attributes=True)`
- `_bookmark_view` → `BookmarkView.model_validate(row)`
- `UserView.from_row` → 直接 model_validate

### 3. 安全：`agent_heartbeat` 
当前用 `get_current_user_or_token` 但不要求必须是 agent——任何 token/cookie 都能更新 `agents.last_seen`。
改为：只在有 `_agent_id` 时才 update。

### 4. Bug：`mcp.search_by_tag` 
```python
rows = database.list_bookmarks(db_path, search=f"#{args['tag']}", limit=50)
```
应该先 `database.get_or_create_tag()` 拿 tag_id，再用 `tag_id=` 过滤。

### 5. OSS list_objects 分页
当前只读 1000 个 key。改为用 boto3 `get_paginator('list_objects_v2')`。

### 6. 启动恢复：stuck jobs
服务重启时把所有 `status='running'` 的 job 标为 `failed("server restart")`。

### 7. `import_bookmarks` 错误处理
当前一行出错整个失败。改为逐行导入，返回 `{imported, failed, errors}`。

### 8. last_used 节流
每请求 update `api_tokens.last_used` 太频繁。加 1 分钟缓存（in-memory）。

### 9. `database._now` 不复用
`app.py` 直接 `database._now()` 调用私有函数。导出为公开 `database.now()`。

### 10. 前端 hash 路由
`#/settings` 当前不能切 tab。改为 URL hash 跟 tab 同步（`#/settings/tokens`）。

## 中优先级（代码质量）

### 11. ruff + mypy 配置
根目录 `pyproject.toml` 加 ruff 配置。

### 12. 测试覆盖
`tests/` 加：
- `test_asr.py` — 三个 provider
- `test_importer.py` — 6 种格式导入导出
- `test_backup.py` — 创建/列出/恢复
- `test_mcp.py` — JSON-RPC 调用

### 13. Dockerfile
多阶段构建：python 依赖 → 前端 npm build → 轻量运行时。

### 14. 结构化日志
用 `logging` + JSON formatter，输出到 stdout。

## 低优先级（可选）

### 15. 文档：API 参考、部署指南
- `docs/API.md` — 完整 endpoint 文档
- `docs/DEPLOY.md` — Docker / 手动 / systemd

### 16. 清理 `reference/`
旧原型，删掉。（已完成：工作区已删除，待提交）

### 17. 删除 `web/frontend/src/components/SubmitForm.jsx`, `HistoryList.jsx`, `JobStatus.jsx`
旧 CLI 残留（如已删则跳过）。

## 后续可做（本轮复查发现的遗留）

- **api.js 统一错误处理 + retry**（ARCHITECTURE_REVIEW P1 #6，未做）
- **slowapi 限速**（P1 #10，未做）
- **结构化日志**：`print(..., file=sys.stderr)` 仍是主力，换 logging + JSON formatter（P2 #16）
- **test_default_method.py 里大量「源码正则断言」式测试**：对引号/格式脆弱，长期看应改成行为测试
- `tests/test_oss_validation.py` 只覆盖了 env 回退路径，`reload_from_db` 的 DB 路径校验（本次已加警告）还没有测试