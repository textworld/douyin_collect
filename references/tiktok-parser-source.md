# Genius-Society/tiktok_parser 源码笔记

来源：https://www.modelscope.cn/studios/Genius-Society/tiktok_parser

实际抓取时间：本次会话。

部署信息：

| 字段 | 值 |
|---|---|
| SdkType | gradio 6.17.3 |
| 部署镜像 | studio-service-cpu:ubuntu22.04-py312-torch2.10.0-1.37.1-1.4.9 |
| 镜像地域 | cn-zhangjiakou（阿里云张家口，国内） |
| 独立域名 | https://genius-society-tiktok-parser.ms.show |
| License | CC-BY-NC-ND（非商用、不可衍生） |
| 累计调用 | 205,961 |
| 仓库文件数 | 2 个（app.py 3.7 KB + requirements.txt 7 字节） |

## requirements.txt 全文

```
tzlocal
```

只有这一行。注意：requests 和 gradio 由 ModelScope 基础镜像预装。

## app.py 核心算法（解析部分，~30 行）

```python
import re, json, requests

UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) EdgiOS/121.0.2277.107 "
    "Version/17.0 Mobile/15E148 Safari/604.1"
)

def get_video_url(share_url):
    # 1. 跟短链跳转，拿到最终的 video_id
    response = requests.get(share_url, headers={"User-Agent": UA})
    video_id = response.url.split("?")[0].strip("/").split("/")[-1]

    # 2. 访问 iesdouyin 分享页
    share_url = f"https://www.iesdouyin.com/share/video/{video_id}"
    response = requests.get(share_url, headers={"User-Agent": UA})
    response.raise_for_status()

    # 3. 正则提取 window._ROUTER_DATA
    pattern = re.compile(
        r"window\._ROUTER_DATA\s*=\s*(.*?)</script>",
        re.DOTALL,
    )
    find_res = pattern.search(response.text)
    if not find_res or not find_res.group(1):
        raise ValueError("parse video json info from html fail")

    # 4. 拿 play_addr.url_list[0]
    json_data = json.loads(find_res.group(1).strip())
    data = json_data["loaderData"]["video_(id)/page"]["videoInfoRes"]["item_list"][0]
    video_url = data["video"]["play_addr"]["url_list"][0].replace("playwm", "play")
    return video_url, video_id
```

## 为什么这个算法 work

| 步骤 | 原理 |
|---|---|
| `playwm` → `play` | 抖音视频 CDN 同源，但加了 `playwm` 后缀的 URL 服务端会合成带水印的版本；用 `play`（去掉 wm）则是无水印原片。这是抖音自己提供的合法参数化形式，已稳定运行多年。 |
| `window._ROUTER_DATA` | 抖音 Web 端 SSR 框架 Umi.js 的路由数据，页面里内嵌了一段 JSON 用于客户端 hydration。抓这个就等于拿到完整视频元数据，无需跑 JS。 |
| 移动端 UA | iesdouyin 分享页对桌面 UA 返回简化版，可能不含完整 `play_addr`，移动端 UA 拿到的 JSON 更完整。 |
| 部署在国内 cn-zhangjiakou | 抖音对国外 IP 经常 403 或人机验证；国内 IP 直接放行。这正是为什么"原作者能跑，你不一定能跑"的核心原因。 |

## 已知脆弱点

1. `_ROUTER_DATA` 路径是 `loaderData.video_(id)/page.videoInfoRes.item_list[0]`，抖音前端改版即失效。
2. iesdouyin 接口可能要求额外 cookie / msToken，海外 IP 经常 403。
3. playwm→play 是字符串替换，没考虑大小写（实际抖音只用小写）。
4. 这个代码没有处理 `desc` 字段拿标题，也没有错误重试。

## 为什么我们不直接调它的 Gradio API

ModelScope Studio 的 tiktok_parser 没有公开 JSON API。它是一个 Gradio 6.17.3 应用，只暴露：
- `infer(share_info)` —— 返回 `(status_text, video_file_path)`
- 视频文件路径是个临时本地路径，不是 URL

强行调它的 Gradio 客户端协议需要：
- 解析 Gradio 的 `config` endpoint
- 用 WebSocket 或 SSE 提交任务
- 等待文件上传完成
- 下载临时文件

复杂度高、易碎，且收益为零（核心算法就 20 行）。

**结论：本地复刻算法是唯一稳的选择。**
