"""测试 tikhub_client.py：mock SDK 调用，验证参数映射 + 响应解析。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _fast_sleep(monkeypatch):
    """所有测试里 time.sleep 都立即返回，避免 retry 测试等几十秒。"""
    import time as _time
    monkeypatch.setattr(_time, "sleep", lambda *_a, **_kw: None)


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


def _install_fake_sdk(monkeypatch, *, collect_factory=None):
    """注入一个假的 client.douyin_web.fetch_user_collection_videos（旧端点）。"""
    from backend import tikhub_client

    calls = []

    class FakeDouyinWeb:
        def fetch_user_collection_videos(self, *args, **kwargs):
            calls.append({"args": args, "kwargs": kwargs})
            return collect_factory() if collect_factory else {}

    class FakeTikHub:
        def __init__(self, api_key=None):
            self.douyin_web = FakeDouyinWeb()
            self.api_key = api_key

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        tikhub_client, "_make_client",
        lambda api_key=None: FakeTikHub(api_key=api_key),
    )
    return calls


# ─── fetch_user_collection_videos ────────────────────────

def test_basic_call_with_kwargs(monkeypatch):
    """默认走 SDK 的 kwargs 形式。"""
    def make_resp():
        return {
            "code": 200,
            "data": {
                "aweme_list": [
                    {"aweme_id": "7251234567890123456", "desc": "v1",
                     "share_url": "https://v.douyin.com/abc/"},
                ],
                "cursor": 1790084024468451,
                "has_more": 1,
                "status_code": 0,
            },
        }
    calls = _install_fake_sdk(monkeypatch, collect_factory=make_resp)

    from backend import tikhub_client
    r = tikhub_client.fetch_user_collection_videos(
        cookie="odin_token=abc", max_cursor=0, counts=20,
    )
    assert r["code"] == 200
    assert len(r["data"]["aweme_list"]) == 1
    assert calls[0]["kwargs"]["cookie"] == "odin_token=abc"
    assert calls[0]["kwargs"]["max_cursor"] == 0
    assert calls[0]["kwargs"]["counts"] == 20


def test_non_200_raises(monkeypatch):
    from backend import tikhub_client

    def make_resp():
        return {"code": 401, "message_zh": "Cookie 已失效"}

    _install_fake_sdk(monkeypatch, collect_factory=make_resp)
    with pytest.raises(tikhub_client.TikHubAPIError) as ex:
        tikhub_client.fetch_user_collection_videos(cookie="x")
    assert "401" in str(ex.value)


def test_empty_cookie_rejected():
    from backend import tikhub_client
    with pytest.raises(tikhub_client.TikHubAPIError):
        tikhub_client.fetch_user_collection_videos(cookie="")


def test_invalid_counts_rejected():
    from backend import tikhub_client
    with pytest.raises(tikhub_client.TikHubAPIError):
        tikhub_client.fetch_user_collection_videos(cookie="x", counts=0)
    with pytest.raises(tikhub_client.TikHubAPIError):
        tikhub_client.fetch_user_collection_videos(cookie="x", counts=100)


# ─── extract_collection_items ─────────────────────────────

def test_extract_items_basic():
    """aweme_list 解析。"""
    from backend import tikhub_client
    items, cursor, has_more = tikhub_client.extract_collection_items({
        "data": {
            "aweme_list": [{"aweme_id": "1"}, {"aweme_id": "2"}],
            "cursor": 1790084024468451,
            "has_more": 1,
        },
    })
    assert len(items) == 2
    assert cursor == 1790084024468451
    assert has_more is True


def test_extract_items_top_level_aweme_list():
    """兼容顶层 aweme_list（无 data 包裹）。"""
    from backend import tikhub_client
    items, _, _ = tikhub_client.extract_collection_items({
        "aweme_list": [{"aweme_id": "9"}],
        "has_more": 0,
    })
    assert len(items) == 1


def test_extract_items_cursor_zero_preserved():
    """cursor=0 是合法值（最后一页），不能被替换。"""
    from backend import tikhub_client
    _, cursor, has_more = tikhub_client.extract_collection_items({
        "data": {"cursor": 0, "has_more": 0},
    })
    assert cursor == 0
    assert has_more is False


def test_extract_items_empty():
    from backend import tikhub_client
    items, cursor, has_more = tikhub_client.extract_collection_items({})
    assert items == []
    assert has_more is False


# ─── extract_aweme_id ────────────────────────────────────

def test_extract_aweme_id_priority():
    from backend import tikhub_client
    assert tikhub_client.extract_aweme_id({"aweme_id": "111"}) == "111"
    assert tikhub_client.extract_aweme_id({"awemeId": "222"}) == "222"
    assert tikhub_client.extract_aweme_id({"aweme": {"aweme_id": "333"}}) == "333"
    assert tikhub_client.extract_aweme_id({"nothing": "here"}) is None
    assert tikhub_client.extract_aweme_id("not a dict") is None


# ─── build_share_text ────────────────────────────────────

def test_build_share_text_with_share_url():
    from backend import tikhub_client
    item = {"aweme_id": "7251234567890123456", "desc": "测试",
            "share_url": "https://v.douyin.com/abc/"}
    s = tikhub_client.build_share_text(item)
    assert s.startswith("测试 ")
    assert s.endswith("https://v.douyin.com/abc/")


def test_build_share_text_with_share_info():
    """嵌套 share_info.share_url 也能拿到。"""
    from backend import tikhub_client
    item = {"aweme_id": "7251234567890123456", "desc": "测试",
            "share_info": {"share_url": "https://v.douyin.com/xyz/"}}
    s = tikhub_client.build_share_text(item)
    assert "https://v.douyin.com/xyz/" in s


def test_build_share_text_fallback_url():
    from backend import tikhub_client
    item = {"aweme_id": "7251234567890123456", "desc": "测试"}
    s = tikhub_client.build_share_text(item)
    assert "www.douyin.com/video/7251234567890123456" in s


def test_build_share_text_no_desc():
    from backend import tikhub_client
    item = {"aweme_id": "7251234567890123456"}
    s = tikhub_client.build_share_text(item)
    assert s == "https://www.douyin.com/video/7251234567890123456"


def test_build_share_text_no_aweme_id():
    from backend import tikhub_client
    assert tikhub_client.build_share_text({}) == ""


# ─── fetch_user_collections（翻页 + 去重 + retry）────────────

def test_fetch_user_collections_single_page(monkeypatch):
    """一页数据，正常返回。"""
    def make_resp():
        return {
            "code": 200,
            "data": {
                "aweme_list": [
                    {"aweme_id": "7251111111111111111", "desc": "v1"},
                    {"aweme_id": "7251111111111111112", "desc": "v2"},
                ],
                "cursor": 1790084024468451,
                "has_more": 0,
            },
        }
    _install_fake_sdk(monkeypatch, collect_factory=make_resp)

    from backend import tikhub_client
    items = tikhub_client.fetch_user_collections("c", max_pages=3, counts=10)
    assert len(items) == 2


def test_fetch_user_collections_pagination(monkeypatch):
    """翻页：第 1 页 has_more=1，第 2 页 has_more=0。"""
    page_calls = {"count": 0}

    def make_resp():
        page_calls["count"] += 1
        if page_calls["count"] == 1:
            return {
                "code": 200,
                "data": {
                    "aweme_list": [{"aweme_id": "7250000000000000001", "desc": "v1"}],
                    "cursor": 12345,
                    "has_more": 1,
                },
            }
        return {
            "code": 200,
            "data": {
                "aweme_list": [{"aweme_id": "7250000000000000002", "desc": "v2"}],
                "cursor": 0,
                "has_more": 0,
            },
        }

    _install_fake_sdk(monkeypatch, collect_factory=make_resp)
    from backend import tikhub_client
    items = tikhub_client.fetch_user_collections("c", max_pages=5, counts=10)
    assert len(items) == 2
    assert page_calls["count"] == 2


def test_fetch_user_collections_dedup_across_pages(monkeypatch):
    """同一 aweme_id 出现在多页时只保留一份。"""
    page_calls = {"count": 0}

    def make_resp():
        page_calls["count"] += 1
        if page_calls["count"] == 1:
            return {
                "code": 200,
                "data": {
                    "aweme_list": [{"aweme_id": "7259999999999999999", "desc": "same"}],
                    "cursor": 12345,
                    "has_more": 1,
                },
            }
        return {
            "code": 200,
            "data": {
                "aweme_list": [{"aweme_id": "7259999999999999999", "desc": "same dup"}],
                "cursor": 0,
                "has_more": 0,
            },
        }

    _install_fake_sdk(monkeypatch, collect_factory=make_resp)
    from backend import tikhub_client
    items = tikhub_client.fetch_user_collections("c", max_pages=5, counts=10)
    assert len(items) == 1


def test_fetch_user_collections_stops_on_insufficient_balance(monkeypatch):
    """余额不足时直接抛异常，不吞。"""
    from backend import tikhub_client

    class FakeDouyinWeb:
        def fetch_user_collection_videos(self, *a, **kw):
            raise tikhub_client.TikHubAPIError(
                "模拟余额不足",
                status_code=402,
            )

    class FakeTikHub:
        def __init__(self, api_key=None):
            self.douyin_web = FakeDouyinWeb()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    tikhub_client._make_client = lambda api_key=None: FakeTikHub()
    with pytest.raises(tikhub_client.TikHubAPIError) as ex:
        tikhub_client.fetch_user_collections("c")
    assert "余额不足" in str(ex.value)


def test_fetch_user_collections_handles_rate_limit_with_retry(monkeypatch):
    """连续 400 后端点恢复正常，retry 应该能拿到结果。"""
    from backend import tikhub_client

    call_count = {"n": 0}

    class FakeDouyinWeb:
        def fetch_user_collection_videos(self, *a, **kw):
            call_count["n"] += 1
            if call_count["n"] <= 3:
                raise tikhub_client.TikHubAPIError(
                    "限流 400", status_code=400,
                )
            return {
                "code": 200,
                "data": {
                    "aweme_list": [{"aweme_id": "7258888888888888888"}],
                    "cursor": 0,
                    "has_more": 0,
                },
            }

    class FakeTikHub:
        def __init__(self, api_key=None):
            self.douyin_web = FakeDouyinWeb()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    tikhub_client._make_client = lambda api_key=None: FakeTikHub()
    items = tikhub_client.fetch_user_collections("c", retries=5)
    assert len(items) == 1
    assert call_count["n"] == 4  # 3 次失败 + 1 次成功


def test_douyin_web_400_with_misleading_msg_still_retries(monkeypatch, capsys):
    """douyin_web 端点返 400 + "本次请求不会被扣费" 是限流提示，不是余额不足，
    必须重试！（上一版代码被启发式误判为余额不足、跳过 retry，是个 bug）
    """
    from backend import tikhub_client

    call_count = {"n": 0}

    class FakeDouyinWeb:
        def fetch_user_collection_videos(self, *a, **kw):
            call_count["n"] += 1
            if call_count["n"] <= 2:
                # 模拟 TikHub 限流的误导性 400
                raise tikhub_client.TikHubAPIError(
                    "fetch_user_collection_videos 调用失败: TikHubBadRequestError: "
                    "400 POST https://api.tikhub.io/api/v1/douyin/web/fetch_user_collection_videos "
                    "request_id=test: HTTP 400 | TikHub: 请求失败，请重试...本次请求不会被扣费。",
                    request_id="test",
                    status_code=400,
                    url="https://api.tikhub.io/api/v1/douyin/web/fetch_user_collection_videos",
                )
            return {
                "code": 200,
                "data": {
                    "aweme_list": [{"aweme_id": "7257777777777777777"}],
                    "cursor": 0,
                    "has_more": 0,
                },
            }

    class FakeTikHub:
        def __init__(self, api_key=None):
            self.douyin_web = FakeDouyinWeb()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    tikhub_client._make_client = lambda api_key=None: FakeTikHub()
    items = tikhub_client.fetch_user_collections("c", max_pages=1, retries=5)

    # 应该拿到的不是空 list（不应被误判为余额不足跳过）
    assert len(items) == 1
    assert call_count["n"] == 3  # 2 次失败 + 1 次成功

    # 错误信息不应包含 "余额不足" 提示（这是限流，不是余额）
    captured = capsys.readouterr().err
    assert "余额不足" not in captured


def test_retry_logs_progress(monkeypatch, capsys):
    """每次重试都应该打印剩余次数 + 剩余等待时间。"""
    from backend import tikhub_client

    class FakeDouyinWeb:
        def fetch_user_collection_videos(self, *a, **kw):
            raise tikhub_client.TikHubAPIError("限流", status_code=400)

    class FakeTikHub:
        def __init__(self, api_key=None):
            self.douyin_web = FakeDouyinWeb()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    tikhub_client._make_client = lambda api_key=None: FakeTikHub()
    # fetch_user_collections 在重试用完后返回空 list（保留已拿到的），
    # 只有余额不足才往外抛。验证日志格式。
    items = tikhub_client.fetch_user_collections("c", max_pages=1, retries=3)
    assert items == []

    captured = capsys.readouterr().err
    # 必须包含「剩余 N 次」「预计再等 Xs」「/3」等日志关键词
    assert "剩余 2 次" in captured
    assert "预计再等" in captured
    assert "/3" in captured
    # 还应包含「彻底失败」总结日志
    assert "彻底失败" in captured
