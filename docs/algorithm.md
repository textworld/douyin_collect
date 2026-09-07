# 算法说明

## 两条解析路径

### 1. TikHub SDK（默认）

走 [TikHub](https://tikhub.io) 的官方 Python SDK：

```python
from tikhub import TikHub
client = TikHub(api_key=KEY)
result = client.douyin_web.fetch_one_video(aweme_id="7679827397109140771")
url = result["aweme_detail"]["video"]["play_addr"]["url_list"][0]
```

- **费用**：每次调用 $0.001
- **速度**：通常 0.5-1.5 秒
- **稳定性**：官方维护，海内外 IP 都能用

为什么默认走它：
1. 官方维护，海内外 IP 都能用
2. 响应结构稳定，API 改动会在 SDK 升级里体现
3. 解析成功率 >99%（除非视频本身被删）

### 2. tiktok_parser 本地算法（--method tiktok_parser）

复刻自 [ModelScope Studio `Genius-Society/tiktok_parser`](https://www.modelscope.cn/studios/Genius-Society/tiktok_parser) 源码。

核心思路：
1. 拿到分享 URL → follow redirect → 解析出 `aweme_id`
2. 访问 `https://www.iesdouyin.com/share/video/{aweme_id}`
3. HTML 里找 `window._ROUTER_DATA = {...}` 嵌入的 JSON
4. 从 `loaderData["video_(id)/page"]["videoInfoRes"]["item_list"][0]["video"]["play_addr"]["url_list"][0]` 拿无水印 URL
5. `playwm` 替换为 `play`（去水印）

- **费用**：零
- **速度**：通常 1-2 秒
- **稳定性**：**已失效**（2026 年改版后 `iesdouyin` 页面结构变了，`videoInfoRes` 路径不存在了）

为什么留作 opt-in：
1. 不调 API = 零费用
2. 部分用户的 IP 可能拿到的是未改版的 SSR
3. 作为算法的"参考实现"——你能看到 20 行 Python 怎么解析抖音前端

## 预先抽 `aweme_id` 再 dedup

去重检查放在调 API 之前，避免对已经下载过的视频重复扣费。

```python
# 步骤 1：从 URL 跟一次重定向拿到 aweme_id（不调任何付费 API）
eager_aweme_id = _extract_aweme_id_eagerly(share_text)

# 步骤 2：查 history
if eager_aweme_id and not args.no_history and not args.force:
    existing = _find_in_history(eager_aweme_id, _load_history(args.history_file))
    if existing and Path(existing["output_path"]).is_file():
        print(f"[=] {eager_aweme_id} 已在 history 中，跳过下载")
        return 0

# 步骤 3：仅在 dedup 未命中时调用 TikHub
url, aid, title = parse_via_tikhub(share_text)
```

效果：重复运行同一个 share 文本 → 0.9 秒退出，零 API 调用、零扣费。

## 处理 4 类输入

`extract_candidate()` 一行正则识别 4 种输入形式：

| 输入 | 识别 |
|---|---|
| `https://v.douyin.com/abc123` | `url` |
| `https://www.douyin.com/video/725...` | `url` |
| `https://www.iesdouyin.com/share/video/725...` | `url` |
| 纯数字 15-22 位 | `aweme_id` |
| 完整分享文案（带 emoji + 中文 + URL） | 提取第一个 URL |
