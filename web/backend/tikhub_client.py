"""TikHub SDK 封装：focus 在「用户收藏」端点上。

唯一使用的端点：`douyin_web.fetch_user_collection_videos(cookie, max_cursor, counts)`
POST /api/v1/douyin/web/fetch_user_collection_videos

响应结构（重点）：
  {
    "code": 200,
    "data": {
      "aweme_list": [...],           # 视频列表，每个是完整 aweme item
      "cursor": 1790084024468451,    # 下次翻页游标
      "has_more": 1,                 # 0/1
      "status_code": 0,              # 0 表示成功
      "uid": "50899299828",
      "sec_uid": "...",
    }
  }

每个视频 item 关键字段：
  - aweme_id: 视频唯一 ID（15-22 位字符串）
  - desc: 视频描述
  - share_info.share_url: 分享 URL
  - author.nickname: 作者昵称
  - author.sec_uid: 作者唯一 ID

API key 解析复用 `douyin_download._resolve_tikhub_api_key`（与 CLI / 现有 download 任务同源）。
为什么单独抽出来：
- SDK 版本会升，pydantic 模型可能改字段名，我们用 dict 透传避免耦合
- 单元测试可以 monkeypatch `_client.fetch_user_collection_videos`
- 把 cookies/网络异常统一转成 `TikHubAPIError`，router 层处理一致
"""

from __future__ import annotations

from typing import Any

# 与 douyin_download 同款常量
DEFAULT_KEY_FILE_LITERAL = "~/.config/tikhub/key"


class TikHubAPIError(RuntimeError):
    """TikHub 调用失败的统一异常。

    透传 SDK 异常的 status_code / request_id / url，
    避免 router 层依赖具体 SDK 异常类型。
    """

    def __init__(
        self,
        message: str,
        *,
        request_id: str | None = None,
        status_code: int | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.request_id = request_id
        self.status_code = status_code
        self.url = url


def _resolve_key(explicit: str | None = None) -> str:
    """解析 TikHub API key，复用 CLI 逻辑。"""
    import sys
    from pathlib import Path

    # 延迟 import，避免模块加载时强制安装 tikhub
    _PARENT = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_PARENT))
    try:
        from douyin_download import _resolve_tikhub_api_key
    except ImportError as e:
        raise TikHubAPIError(
            "缺少 douyin_download 模块（路径注入失败）。请确认 web/backend "
            "同级目录有 douyin_download.py。"
        ) from e
    return _resolve_tikhub_api_key(explicit=explicit)


def _make_client(api_key: str | None = None):
    """构造 TikHub 客户端（包 try/except → 统一抛 TikHubAPIError）。

    User-Agent 处理：TikHub 服务端对 SDK 默认 UA (`TikHub-Python-SDK/2.1.2`) 会返 400
    （可能是防滥用限流）。我们手动注入 Mozilla UA 绕过拦截。

    timeout 设置：
      - connect: 10s（连接超时）
      - read: 60s（读取超时，限流期服务响应可能变慢）
      - write: 30s
      - pool: 10s
    """
    try:
        from tikhub import TikHub
    except ImportError as e:
        raise TikHubAPIError(
            "未安装 tikhub SDK。pip install 'tikhub>=2.1.0'"
        ) from e
    try:
        import httpx
        # 在 headers 里覆盖 UA，绕过 TikHub 对 SDK UA 的限流
        # SDK 传 http_client 时不设 base_url，必须手动设
        http_client = httpx.Client(
            base_url="https://api.tikhub.io",
            headers={"User-Agent": "Mozilla/5.0 (douyin_collect)"},
            timeout=httpx.Timeout(
                connect=10.0,
                read=60.0,
                write=30.0,
                pool=10.0,
            ),
        )
        return TikHub(
            api_key=api_key or _resolve_key(),
            http_client=http_client,
        )
    except Exception as e:
        raise TikHubAPIError(f"无法初始化 TikHub 客户端: {e}") from e


def fetch_user_collection_videos(
    cookie: str,
    *,
    max_cursor: int = 0,
    counts: int = 20,
    api_key: str | None = None,
) -> dict[str, Any]:
    """拉取用户收藏作品数据（POST /douyin/web/fetch_user_collection_videos）。

    Parameters
    ----------
    cookie : str
        用户网页版抖音 Cookie（必填）。
    max_cursor : int
        翻页游标。首次传 0；后续传上一次响应里的 cursor（可能是很大的 int）。
    counts : int
        每页数量，TikHub 默认 20，建议不超过 50。
    api_key : str | None
        可选：显式传 TikHub API key；None 时走标准优先级。

    Returns
    -------
    dict
        TikHub 原始响应。关键字段：
          - code: int (200 表示成功)
          - data.aweme_list: list[dict] (视频列表)
          - data.cursor: int (下次翻页游标)
          - data.has_more: int (0/1，是否还有更多)
          - data.uid, data.sec_uid: 用户信息

    Raises
    ------
    TikHubAPIError
        Cookie 失效、余额不足、参数错误、网络失败等都包成这个异常。
    """
    if not cookie or not isinstance(cookie, str):
        raise TikHubAPIError("cookie 不能为空（必须是字符串）")
    if not (1 <= counts <= 50):
        raise TikHubAPIError(f"counts 必须在 1..50 之间，得到 {counts}")
    if max_cursor < 0:
        raise TikHubAPIError(f"max_cursor 必须 >= 0，得到 {max_cursor}")

    client = _make_client(api_key=api_key)
    try:
        method = getattr(client.douyin_web, "fetch_user_collection_videos", None)
        if method is None:
            raise TikHubAPIError(
                "TikHub SDK 缺少 fetch_user_collection_videos 端点，"
                "请升级到 tikhub>=2.1.0"
            )

        try:
            result = method(cookie=cookie, max_cursor=max_cursor, counts=counts)
        except TypeError:
            # 旧版签名兜底
            result = method(cookie, max_cursor, counts)
    except TikHubAPIError:
        raise
    except Exception as e:
        extra = _extract_tikhub_error_detail(e)
        raise TikHubAPIError(
            f"fetch_user_collection_videos 调用失败: {type(e).__name__}: {e}{extra}",
            request_id=getattr(e, "request_id", None),
            status_code=getattr(e, "status_code", None),
            url=getattr(e, "url", None),
        ) from e
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    # 统一转 dict（兼容 pydantic / 对象）
    if hasattr(result, "model_dump"):
        try:
            result = result.model_dump()
        except Exception:
            pass
    if hasattr(result, "dict") and callable(result.dict) and not isinstance(result, dict):
        try:
            result = result.dict()
        except Exception:
            pass

    if not isinstance(result, dict):
        raise TikHubAPIError(
            f"TikHub 返回了非 dict 类型: {type(result).__name__}"
        )

    code = result.get("code")
    if code is not None and code != 200:
        msg = result.get("message_zh") or result.get("message") or "(no message)"
        raise TikHubAPIError(f"TikHub 返回 code={code}: {msg}")

    return result


def _extract_tikhub_error_detail(e: Exception) -> str:
    """从 TikHub 异常里抽中文 message + request_id。

    真正的余额不足：HTTP **402** Payment Required（不重试）。
    douyin_web 的 400 + "本次请求不会被扣费" 是 TikHub **限流/服务异常的误导性提示**，
    **必须重试**（不在这里加余额提示，避免误导用户在限流时去充值）。
    """
    extra = ""
    body = getattr(e, "response_body", None)
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, dict):
            msg = detail.get("message_zh") or detail.get("message") or ""
            rid = detail.get("request_id") or getattr(e, "request_id", "")
            if msg:
                extra = f" | TikHub: {msg}"
            if rid:
                extra += f" (request_id={rid})"

    status = getattr(e, "status_code", None)
    full_text = (extra + " " + str(e)).lower()

    is_balance_issue = (
        status == 402
        or "insufficient" in full_text
        or "余额不足" in full_text
        or "免费额度" in full_text
    )

    if is_balance_issue:
        extra += (
            " 💡 可能是 TikHub 余额不足 / 免费额度耗尽。"
            "请去 https://user.tikhub.io/users/add_credit 充值或拿免费额度。"
        )
    return extra


def extract_collection_items(response: dict[str, Any]) -> tuple[list[dict], int | None, bool]:
    """从 TikHub 响应里标准化提取 (items, next_cursor, has_more)。

    items 是 list，元素是 TikHub 的 aweme item 结构（含 aweme_id / desc / author 等）。
    next_cursor: 下一次翻页要传的 max_cursor；None 表示无法确定。
    has_more: bool，是否还有更多页。
    """
    items: list[dict] = []
    candidates = [
        response.get("aweme_list"),
        response.get("data", {}).get("aweme_list") if isinstance(response.get("data"), dict) else None,
        response.get("item_list"),
    ]
    for c in candidates:
        if isinstance(c, list):
            items = c
            break

    # cursor 是 int（0 / 大数都是合法值），不能用 `or`
    next_cursor = None
    if isinstance(response.get("data"), dict):
        next_cursor = response["data"].get("cursor")
        if next_cursor is None:
            next_cursor = response["data"].get("max_cursor")
    if next_cursor is None:
        next_cursor = response.get("cursor")
        if next_cursor is None:
            next_cursor = response.get("max_cursor")
    if next_cursor is not None:
        try:
            next_cursor = int(next_cursor)
        except (TypeError, ValueError):
            next_cursor = None

    has_more: bool | None = None
    if isinstance(response.get("data"), dict):
        has_more = response["data"].get("has_more")
    if has_more is None:
        has_more = response.get("has_more")
    if has_more is None:
        # 兜底：cursor 存在认为有更多
        has_more = bool(next_cursor)
    try:
        has_more = bool(int(has_more))
    except (TypeError, ValueError):
        has_more = bool(has_more)

    return items, next_cursor, has_more


def extract_aweme_id(item: dict[str, Any]) -> str | None:
    """从单条 aweme item 里拿 aweme_id（兼容多种结构）。"""
    if not isinstance(item, dict):
        return None
    aid = item.get("aweme_id") or item.get("awemeId")
    if aid is None and isinstance(item.get("aweme"), dict):
        aid = item["aweme"].get("aweme_id")
    if aid is not None:
        return str(aid)
    return None


#: 时长字段 → 单位换算（1000 = 毫秒要除，1 = 已是秒）
#:
#: 抖音 aweme 里 ``video.duration`` 是毫秒；但有相当一部分条目该字段是 0
#: （抖音没填），此时真实的视频长度落在 ``music.duration``（**秒**）——
#: 因为视频配的音轨长度就是视频长度。实测两条路径都必要。
_DURATION_FIELDS: tuple[tuple[tuple[str, ...], int], ...] = (
    (("video", "duration"), 1000),
    (("aweme_detail", "video", "duration"), 1000),
    (("aweme_detail", "duration"), 1000),
    (("aweme", "video", "duration"), 1000),
    (("aweme", "duration"), 1000),
    (("duration",), 1000),
    (("music", "duration"), 1),
    (("music", "video_duration"), 1000),
)


def extract_duration_seconds(item: dict[str, Any]) -> int | None:
    """从 aweme item（抖音/TikHub 各种结构）里取视频时长（秒）。

    兼容的结构：
      - 抖音 aweme：``{"video": {"duration": 149816}}``
      - TikHub 收藏列表：``{"aweme_id": ..., "video": {"duration": 149816}}``
      - TikHub 单视频：``{"data": {"aweme_detail": {"video": {...}}}}``
      - jiji262 collect：直接是 aweme 本体

    单位按字段名区分（毫秒 / 秒），不做「大于 1000 就当毫秒」的猜测——
    33 分钟以上的视频会被误判。
    """
    if not isinstance(item, dict):
        return None

    # TikHub 单视频响应包了一层 data.aweme_detail
    roots: list[dict[str, Any]] = [item]
    data = item.get("data")
    if isinstance(data, dict):
        roots.insert(0, data)
        ad = data.get("aweme_detail")
        if isinstance(ad, dict):
            roots.insert(0, ad)

    for root in roots:
        for path, divisor in _DURATION_FIELDS:
            cur: Any = root
            for key in path:
                if not isinstance(cur, dict):
                    cur = None
                    break
                cur = cur.get(key)
            if cur is None:
                continue
            try:
                val = int(cur)
            except (TypeError, ValueError):
                continue
            if val <= 0:
                continue
            return val // divisor if divisor > 1 and val >= divisor else val
    return None


def build_share_text(item: dict[str, Any]) -> str:
    """从单条 item 构造分享文本（含完整 URL），方便塞 bookmark.share。

    优先用 item.share_url 或 item.share_info.share_url，没有就拼标准长链。
    """
    aweme_id = extract_aweme_id(item)
    if not aweme_id:
        return ""
    # 多种可能的 URL 字段
    url = (
        item.get("share_url")
        or (item.get("share_info") or {}).get("share_url")
        or f"https://www.douyin.com/video/{aweme_id}"
    )
    desc = item.get("desc") or item.get("title") or ""
    if desc:
        return f"{desc} {url}"
    return url


def fetch_user_collections(
    cookie: str,
    *,
    max_pages: int = 5,
    counts: int = 20,
    api_key: str | None = None,
    retries: int = 12,
    page_sleep: float = 5.0,
    start_page: int = 1,
    log_callback=None,
) -> list[dict[str, Any]]:
    """一次性翻页拉取所有收藏视频（去重）。

    走 fetch_user_collection_videos（旧端点）一个 API，拿到的 data.aweme_list
    每个是完整视频条目，含 aweme_id / desc / share_url / author 等。

    TikHub 对 douyin_web 端点有频率限流，连续调用可能返 400；
    我们用 _call_with_retry 做指数退避重试（最多 retries 次，默认 12）。
    每次成功一页之间另加 page_sleep 秒（默认 5s）的间隔避免触发限流。

    最坏情况下：12 次重试 × max_pages 页 × ~3 分钟/次 = 较费时。

    ``log_callback(level, source, msg)`` 可选 — 调用方传一个用于把进度写回 UI
    （本模块默认还是同时 print 到 stderr）。
    """
    import time

    def _log(level: str, msg: str) -> None:
        print(
            f"[tikhub] {msg}",
            file=__import__("sys").stderr, flush=True,
        )
        if log_callback is not None:
            try:
                log_callback(level, "tikhub", msg)
            except Exception:
                # log_callback 报错不能阻塞主流程
                pass

    seen_ids: set[str] = set()
    out: list[dict[str, Any]] = []
    cursor = 0

    _log(
        "info",
        f"拉取收藏视频开始 max_pages={max_pages} counts={counts} retries={retries} start_page={start_page}",
    )

    for page in range(start_page - 1, max_pages):
        _log("info", f"▶ 第 {page+1}/{max_pages} 页 cursor={cursor}")
        try:
            response = _call_with_retry(
                fetch_user_collection_videos,
                cookie, max_cursor=cursor, counts=counts, api_key=api_key,
                retries=retries,
                stage=f"fetch_user_collection_videos(page={page+1})",
                log_callback=log_callback,
            )
        except TikHubAPIError as e:
            # 余额不足直接停
            if "余额不足" in str(e) or "免费额度" in str(e):
                raise
            # 其它错误（连续限流重试失败）→ 终止但保留已拿到的
            _log("error", f"翻第 {page+1} 页彻底失败: {e}")
            return out

        items, next_cursor, has_more = extract_collection_items(response)
        new_in_page = 0
        for it in items:
            aweme_id = extract_aweme_id(it)
            if aweme_id and aweme_id not in seen_ids:
                seen_ids.add(aweme_id)
                out.append(it)
                new_in_page += 1
        _log(
            "info",
            f"✓ 第 {page+1}/{max_pages} 页 拿到 {len(items)} 条 → 新增 {new_in_page}，"
            f"累计 {len(out)} 条 unique (has_more={has_more})",
        )

        if not has_more or next_cursor is None or next_cursor == 0:
            _log("info", f"✓ 第 {page+1} 页 已到底（has_more=False）")
            break
        cursor = next_cursor
        if page + 1 < max_pages and page_sleep > 0:
            # 加 ±30% jitter 防止跟其他用户叠加打服务
            sleep = page_sleep * (0.7 + 0.6 * (hash(str(cursor)) % 100) / 100.0)
            _log("info", f"翻页间隔 {sleep:.1f}s")
            time.sleep(sleep)

    _log("info", f"拉取收藏视频结束，共 {len(out)} 条 unique aweme_id")
    return out


def _sleep_with_progress(total: float, stage: str, attempt: int, total_retries: int, log_callback=None) -> None:
    """睡 total 秒，期间每 30s 打印一次“还在限流等待”进度日志。"""
    import time
    chunk = 30.0
    remaining = total
    while remaining > 0:
        s = min(chunk, remaining)
        time.sleep(s)
        remaining -= s
        if remaining > 0:
            msg = (
                f"{stage} 仍被限流中… 第 {attempt}/{total_retries} 次尝试失败后，"
                f"还需等 ~{remaining:.0f}s（累计本次请求已等 {total - remaining:.0f}s）"
            )
            print(f"[tikhub] {msg}", file=__import__("sys").stderr, flush=True)
            if log_callback is not None:
                try:
                    log_callback("warn", "tikhub", msg)
                except Exception:
                    pass


def _call_with_retry(fn, *args, retries: int = 12, stage: str = "", log_callback=None, **kwargs):
    """调用 fn()，遇到限流/5xx/网络异常时指数退避重试（带 jitter + 进度日志）。

    默认重试 12 次，退避序列（秒，带 ±25% jitter）：
        10, 20, 40, 80, 120, 180, 180, 180, 180, 180, 180, 180
    最坏情况总等待 ≈ 1450 秒 ≈ 24 分钟。

    日志：
      - 每次重试触发：打印“第 N/M 次失败；等待 Xs 后重试（剩余次数，总预计等待 Xs）”
      - 等待期间：每 30s 打印“仍被限流中…”保持活肤输出。

    不重试：
      - 余额不足（402 或含“余额不足”/“免费额度”）
      - 鉴权失败（401 / 403）
      - 404（端点不存在，参数错误）

    ``log_callback(level, source, msg)`` 可选 — 本层若传，则限流重试进度也会推给 UI。
    """
    import random

    def _cb(level: str, msg: str) -> None:
        if log_callback is None:
            return
        try:
            log_callback(level, "tikhub", msg)
        except Exception:
            pass

    last_exc: Exception | None = None

    for attempt in range(retries):
        try:
            return fn(*args, **kwargs)
        except TikHubAPIError as e:
            last_exc = e
            sc = getattr(e, "status_code", None)
            msg = str(e)

            if sc == 402 or "余额不足" in msg or "免费额度" in msg:
                raise
            if sc in (401, 403, 404):
                raise

            remaining = retries - attempt - 1
            if remaining > 0:
                base = min(10 * (2 ** attempt), 180)
                jitter = base * (0.75 + 0.5 * random.random())
                # 本次之后的剩余等待
                after = sum(
                    min(10 * (2 ** a), 180)
                    for a in range(attempt + 1, retries - 1)
                )
                print(
                    f"[tikhub] {stage} 第 {attempt+1}/{retries} 次失败: status={sc}; "
                    f"{jitter:.1f}s 后重试（剩余 {remaining} 次，本页预计再等 {after:.0f}s）",
                    file=__import__("sys").stderr, flush=True,
                )
                _cb("warn", f"{stage} 第 {attempt+1}/{retries} 次失败: status={sc}; "
                            f"{jitter:.1f}s 后重试（剩余 {remaining} 次，本页预计再等 {after:.0f}s）")
                _sleep_with_progress(jitter, stage, attempt + 1, retries, log_callback=log_callback)
                continue
            raise
        except Exception as e:
            # 捕获 httpx.TimeoutException / ConnectError 等网络异常
            last_exc = e
            remaining = retries - attempt - 1
            if remaining > 0:
                base = min(10 * (2 ** attempt), 180)
                jitter = base * (0.75 + 0.5 * random.random())
                after = sum(
                    min(10 * (2 ** a), 180)
                    for a in range(attempt + 1, retries - 1)
                )
                print(
                    f"[tikhub] {stage} 第 {attempt+1}/{retries} 次网络异常: "
                    f"{type(e).__name__}: {e}; {jitter:.1f}s 后重试（剩余 {remaining} 次，本页预计再等 {after:.0f}s）",
                    file=__import__("sys").stderr, flush=True,
                )
                _cb("warn", f"{stage} 第 {attempt+1}/{retries} 次网络异常: "
                            f"{type(e).__name__}: {e}; {jitter:.1f}s 后重试（剩余 {remaining} 次）")
                _sleep_with_progress(jitter, stage, attempt + 1, retries, log_callback=log_callback)
                continue
            raise TikHubAPIError(
                f"{stage} 网络异常重试 {retries} 次后失败: {type(e).__name__}: {e}"
            ) from e
    if last_exc:
        raise last_exc
