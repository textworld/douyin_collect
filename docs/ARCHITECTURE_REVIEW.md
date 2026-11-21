# douyin-collect 架构 Review

## 项目规模

- **后端 Python**: 5,490 行（13 个文件，最大 app.py 1001 行）
- **前端**: 2,701 行（19 个文件，最大 App.css 1030 行）
- **CLI**: 766 行（douyin_download.py）
- **Agent**: 347 行（agents/）
- **测试**: 80 个测试用例

## 架构问题（按严重程度排序）

### P0 — 严重

1. **app.py 单文件 1001 行 46 个路由**
   - 业务/认证/数据库逻辑混在一起
   - 修复方案：拆分为 `routers/` 包（auth / bookmarks / lists / tags / files / config / tokens / agents / tasks / jobs / mcp / imports / backups / asr）

2. **database.py 自写 SQL 助手函数 50+ 个**
   - 类型不安全、重复代码
   - 修复方案：封装 `BaseRepository` 基类 + ORM 风格的 query builder
   - 或者用 SQLAlchemy ORM（更激进的方案）

3. **没有数据库迁移版本号机制**
   - `_migrate` 是临时补字段，没有 schema 版本
   - 修复方案：加 `schema_version` table，每次迁移注册一个版本号

4. **跨表更新无事务**
   - `update_job` + `update_bookmark` 之间崩溃会不一致
   - 修复方案：增加 `transaction()` context manager

5. **QINIU_REGION 默认 z0 与用户配置可能不一致**
   - 修复方案：启动时验证 OSS 配置，配置错误给出明确错误信息

### P1 — 重要

6. **前端 fetch 分散在各组件**
   - 修复方案：增强 `api.js`，统一 error handling + retry

7. **Jobs 在内存中无持久化**
   - 服务重启后下载任务丢失（仅标记 failed）
   - 修复方案：job queue 持久化到 DB（已经有 jobs 表），实现简单 worker loop

8. **MCP server 紧耦合 FastAPI**
   - 修复方案：抽象 transport 层，支持 HTTP / stdio / SSE

9. **CORS 仅 localhost:5173**
   - 修复方案：env `ALLOWED_ORIGINS` 配置，wildcard 支持

10. **无 rate limiting**
    - 修复方案：slowapi 中间件 + per-endpoint 限速

11. **Token HTTP 明文**
    - 修复方案：README 警告 HTTPS，强制 secure cookie in prod

12. **SQLite 写锁串行**
    - 修复方案：默认 SQLite WAL 已开启；如果还要更高并发，迁移到 PostgreSQL（env `DATABASE_URL`）

13. **依赖图混乱** `app.dependency_overrides`
    - 修复方案：直接 import `DB_PATH` 即可，不需要 dependency_overrides

### P2 — 中等

14. useEffect cleanup 不全
15. Settings 表格 mobile 错位
16. 无结构化日志（print 满天飞）
17. 无监控/指标
18. CLI CSV 无锁（并发损坏）
19. OSS 配置不可热切换
20. 无用户偏好（语言、暗色模式仅 localStorage）

## 优化路线图

### 第一批 (P0)
- [x] 拆分 app.py 为 routers/
- [x] database.py 加 schema_version + transaction
- [x] 修复 QINIU_REGION 启动校验
- [x] 加 BaseRepository 模式

### 第二批 (P1)
- [ ] 增强 api.js（retry + 错误统一）
- [ ] 持久化 job queue
- [ ] 抽象 MCP transport
- [ ] 配置化 CORS
- [ ] slowapi rate limit
- [ ] 修复 dependency_overrides 用法

### 第三批 (P2)
- [ ] 结构化日志（loguru）
- [ ] OpenTelemetry / Prometheus metrics
- [ ] CLI CSV 加锁
- [ ] User preferences API

## 落地策略

每次改一个模块：
1. 先备份原文件
2. 拆分 / 重构
3. 跑全量测试（80 个用例）确保不破坏
4. 启动服务跑端到端验证
5. ruff + 测试 + 构建都通过才提交