# TikHub SDK 速查

来源：https://docs.tikhub.io + https://github.com/TikHub/TikHub-API-Python-SDK

## 安装

```bash
pip install "tikhub>=2.1.0"
```

当前最新：2.1.1，Python 3.9+，MIT，**1010/1010 endpoint 全覆盖**。

## API key 配置（三种方式，优先级从高到低）

### 1. 程序化参数（最高）

```python
from douyin_download import parse_via_tikhub
video_url, aweme_id, title = parse_via_tikhub(share_text, api_key="tk-xxx")
```

或 CLI：
```bash
python3 douyin_download.py "https://v.douyin.com/xxx" --api-key 'tk-xxx'
```

### 2. 文件（推荐）

```bash
mkdir -p ~/.config/tikhub
chmod 700 ~/.config/tikhub
umask 077
printf '%s' 'tk-xxxxxxxxxxxx' > ~/.config/tikhub/key
chmod 600 ~/.config/tikhub/key
```

**默认位置**：`~/.config/tikhub/key`

可自定义：`--key-file /path/to/key`

**安全要点**：
- 目录 700，文件 600，**仅 owner 可读写**
- 文件无尾随换行（避免误读）
- 权限超过 600 时脚本会报警告但不阻塞
- 不进 shell history、不出现在 `/proc/<pid>/environ`

### 3. 环境变量（兜底，最不安全）

```bash
export TIKHUB_API_KEY="tk-xxxxxxxxxxxx"
```

会出现在：shell history、process environ、`ps eww` 输出。**不推荐**。

## 计费规则（2026 年）

| 项 | 值 |
|---|---|
| 注册赠送 | $0.05（≈ 50 次，**仅一次**，删号不补） |
| 单价 | $0.001 ~ $0.01 / 次（端点不同） |
| 仅 200 响应计费 | ✅ |
| 日量阶梯折扣 | 1k 起 9 折，30k+ 5 折 |
| 默认速率 | 10 RPS / 端点 |
| 付费方式 | 支付宝 / PayPal / USDT |
| 每日签到 | ✅ 控制台右上角"签到"，**具体数额未公开** |
| 推荐奖励 | $2 / 双方（双方都付费时各得） |
| 充值门槛 | $5 起 |
| 企业门槛 | $3,000 一次性 或 $4,500 累计 |

## 我们用到的端点

**douyin_web.fetch_one_video(aweme_id="...")**

- 计费：$0.001 / 次
- 用途：根据 19 位数字 aweme_id 拿完整视频元数据
- 响应结构（关键字段）：
  ```json
  {
    "aweme_detail": {
      "aweme_id": "7251234567890123456",
      "desc": "视频标题/文案",
      "video": {
        "play_addr": {
          "url_list": [
            "https://...playwm/?..."  // 带水印
          ]
        }
      }
    }
  }
  ```

我们用 `playwm → play` 替换拿到无水印 URL。

**douyin_web.fetch_user_collection_videos(cookie, max_cursor, counts)**

- 计费：$0.001 / 次
- 用途：拉取某个用户的收藏作品列表（需要用户自己的网页版抖音 Cookie）
- 鉴权：调用 API 需要 TikHub key；接口本身**要求用户 cookie**
- 响应结构：
  ```json
  {
    "status_code": 200,
    "aweme_list": [
      {
        "aweme_id": "7251234567890123456",
        "desc": "收藏的视频标题",
        "share_url": "https://v.douyin.com/xxx/",
        "video": {"play_addr": {"url_list": ["..."]}},
        "author": {"nickname": "...", "sec_uid": "..."}
      },
      ...
    ],
    "cursor": 20,           // 下次翻页传 max_cursor=20
    "has_more": 1           // 0/1
  }
  ```
- 使用场景：增量同步个人收藏
  1. 用户在 web 设置页粘 cookie（Fernet 加密存 DB）
  2. 后台 worker 解密 cookie，调本端点翻页
  3. 按 `aweme_id` 与已有 bookmarks 去重，对新条目调 `fetch_one_video` 下载

## 为什么不用 fetch_video_by_share_url

- 那个端点要先解析短链（再调一次 redirect）
- 我们本地解析短链已经能搞定，没必要多一跳
- 直接拿 aweme_id 调 `fetch_one_video` 最便宜

## CLI 速用

```bash
pip install "tikhub[cli]"
export TIKHUB_API_KEY="..."

tikhub health                  # 测连通
tikhub fetch <url>             # 通用 URL 解析（自动选端点）
tikhub user info               # 套餐 + 余额
tikhub user usage              # 当日用量
```

## 不要用错的端点

| 端点 | 价格 | 备注 |
|---|---|---|
| douyin_web.fetch_one_video | $0.001 | ✅ 我们用这个 |
| douyin_search.* | $0.01 | 单独计费，无折扣 |
| douyin_app_v3.* | $0.001 | 移动端签名版，备用 |

## 已知陷阱

1. **OpenAPI spec 升级会改响应字段名** —— 我们的 `_find_play_url()` 用递归查找兼容 pydantic 对象 / dict / dataclass。
2. **抖音接口可能短期返回 403** —— SDK 默认 `max_retries=3` + 指数退避，可以直接利用。
3. **TIKHUB_API_KEY 没设 且 文件也没有** —— 报错并给出三步修复说明，不会静默扣费或用错 key。
4. **国内 IP 反而有时更慢** —— TikHub 服务器在哪没明确，但实测国内/海外都能用。
5. **fetch_user_collection_videos 必须带用户 cookie** —— 不是带 TikHub cookie，是带**抖音网页版 cookie**（含 odin_token / sid / uid_tt 等）。
   Cookie 失效（401/403/302）要立刻终止同步，避免浪费后续 API 调用。
6. **抖音 cookie 包含登录态，等同于账号密码** —— web 后端用 Fernet 对称加密后存 BLOB。
   详见 `web/backend/secret.py` 和 `docs/collection-sync.md`。

## key 轮换流程（推荐）

```bash
# 1. 去 https://user.tikhub.io 删旧 key，创建新 key（只显示一次）
# 2. 覆盖文件：
umask 077 && printf '%s' 'tk-NEW-KEY' > ~/.config/tikhub/key.tmp
mv ~/.config/tikhub/key.tmp ~/.config/tikhub/key
chmod 600 ~/.config/tikhub/key
# 3. 验证
python3 -c "
import sys; sys.path.insert(0, '~/.pi/agent/skills/douyin-download/scripts')
from douyin_download import _resolve_tikhub_api_key
print(_resolve_tikhub_api_key()[:10] + '...')
"
```

整个过程**不接触 shell history**，不出现明文在屏幕。
