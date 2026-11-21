# GitHub Actions CI/CD 设置

本仓库使用 GitHub Actions 自动跑测试 + 推送镜像到 `ghcr.io`。

## 1. Workflow 概览

| Workflow | 触发时机 | 作用 |
|---|---|---|
| `ci.yml` | 每次 push / PR 到 main | ruff lint + pytest (3 个 Python 版本) + 前端 build + Docker build 验证 |
| `release.yml` | push main / `v*` tag / 手动 | 多平台构建 + 推 `ghcr.io/<owner>/douyin-collect` + 自动 Release |
| `dependabot.yml` | 每周一 | 自动 PR 更新 pip / npm / github-actions 依赖 |

## 2. 首次推送到 ghcr.io

### 自动流程

1. **push 到 main 分支** → release workflow 跑，构建并推：
   - `ghcr.io/<owner>/douyin-collect:latest`
   - `ghcr.io/<owner>/douyin-collect:sha-<short>`
   - `ghcr.io/<owner>/douyin-collect:<YYYYMMDD>`

   默认权限是 `GITHUB_TOKEN`（Actions 自动提供），无需额外配置。

2. **手动触发**：
   - GitHub → Actions → "Release" → Run workflow → 可填 `v1.2.3` 作为 version

3. **发布版本**：
   ```bash
   git tag v1.2.3
   git push origin v1.2.3
   ```
   自动构建并打：
   - `ghcr.io/<owner>/douyin-collect:v1.2.3`
   - `ghcr.io/<owner>/douyin-collect:v1.2`
   - `ghcr.io/<owner>/douyin-collect:v1`

   并创建 GitHub Release（含 changelog）。

### 设为公开包（推荐）

首次 push 后：

1. 进入 https://github.com/users/<owner>/packages/container/douyin-collect/settings
2. 最下方 "Danger Zone" → "Change package visibility" → Public

## 4. 拉取镜像

```bash
docker pull ghcr.io/textworld/douyin-collect:latest
docker run -d -p 9700:9700 \
  -v douyin-db:/data/db \
  -v douyin-downloads:/data/downloads \
  --env-file .env \
  ghcr.io/textworld/douyin-collect:latest
```

## 5. 自托管 Runner（可选）

当前用 GitHub 托管的 `ubuntu-latest`。如果需要 ARM64 测试或避免限流，可改成 self-hosted：

```yaml
runs-on: [self-hosted, linux, arm64]
```

## 6. 镜像大小优化

当前 Dockerfile 已用多阶段构建 + slim 基础镜像（Python 3.12-slim）。可在 Actions 跑完看 build log 的 image size 字段。

如果想再小：

```bash
# 用 distroless（去掉 shell + apt）
FROM gcr.io/distroless/python3-debian12 AS runtime
```

或者改用 `python:3.12-alpine`（需重写 `boto3` 等含 C 扩展的依赖）。

## 7. 缓存策略

- **Docker layer cache**：`type=gha` 把每个 layer 缓存在 GitHub Actions cache 中
- **pip cache**：`actions/cache@v4` 缓存 `~/.cache/pip`
- **npm cache**：`actions/setup-node@v4` 内置 cache

## 8. 故障排查

| 症状 | 原因 | 解决 |
|---|---|---|
| `denied: permission_denied` 推送 ghcr 失败 | `packages: write` 权限缺失 | 检查 repo Settings → Actions → Workflow permissions 是否给了 read/write |
| 镜像 tag 不对 | 用错了 `IMAGE_NAME` | 默认是 `${{ github.repository }}`（含 `textworld/`），本项目应保持 `textworld/douyin-collect` |
| 多平台构建很慢 | QEMU 模拟 ARM64 | 改用 self-hosted ARM runner，或只 build amd64 |
| `docker-verify` 失败 | Dockerfile 有问题 | 本地跑 `docker build .` 看错误 |

## 9. 进阶：自动 bump version

可在 release workflow 加一步，用 `release-drafter` 或 `github-tag-action` 自动根据 commit message 生成 semver：

```bash
# commit message:
feat: 添加新功能          → minor bump (v1.2.3 → v1.3.0)
fix: 修复 bug             → patch bump (v1.2.3 → v1.2.4)
feat!: breaking change    → major bump (v1.2.3 → v2.0.0)
```