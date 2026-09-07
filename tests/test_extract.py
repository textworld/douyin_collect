"""URL/ID 提取的单元测试。"""

import sys
from pathlib import Path

# 让测试可以直接 import 仓库根的 douyin_download
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from douyin_download import extract_candidate


class TestExtractCandidate:
    def test_short_url(self):
        kind, val = extract_candidate("https://v.douyin.com/6BDPx7b91uQ")
        assert kind == "url"
        assert val == "https://v.douyin.com/6BDPx7b91uQ"

    def test_long_url(self):
        kind, val = extract_candidate("https://www.douyin.com/video/7251234567890123456")
        assert kind == "url"
        assert val == "https://www.douyin.com/video/7251234567890123456"

    def test_pure_id(self):
        kind, val = extract_candidate("7251234567890123456")
        assert kind == "aweme_id"
        assert val == "7251234567890123456"

    def test_id_with_surrounding_text(self):
        kind, val = extract_candidate("aweme_id: 7251234567890123456")
        assert kind == "aweme_id"
        assert val == "7251234567890123456"

    def test_full_share_text_chinese(self):
        text = "6.41 复制打开抖音，看看【阿布档案的作品】教你何如两分钟入睡｜睡眠管理 # 睡眠管理 # 助眠 # 睡眠质量 # 科学 # 失眠 https://v.douyin.com/21vrbWQIWXU/ 07/19 qeb:/ W@M.jc :5pm"
        kind, val = extract_candidate(text)
        assert kind == "url"
        assert val == "https://v.douyin.com/21vrbWQIWXU/"

    def test_share_text_with_trailing_punctuation(self):
        # URL 后跟中文逗号句号，需要 trim
        text = "看看这个视频 https://v.douyin.com/6BDPx7b91uQ/ 复制打开"
        kind, val = extract_candidate(text)
        assert kind == "url"
        assert not val.endswith(("。", "，", " ", "."))

    def test_empty_input(self):
        kind, val = extract_candidate("")
        assert kind is None
        assert val is None

    def test_garbage_input(self):
        kind, val = extract_candidate("hello world, no link here")
        assert kind is None

    def test_short_url_id_too_short(self):
        # 19 位以下的纯数字不应被当成 ID
        kind, val = extract_candidate("12345")
        assert kind is None

    def test_url_among_other_text(self):
        text = "打开抖音看看 https://v.douyin.com/abc123/ 这个视频很赞"
        kind, val = extract_candidate(text)
        assert kind == "url"
        assert val == "https://v.douyin.com/abc123/"

    def test_returns_first_url_when_multiple(self):
        # 多个 URL 时返回第一个（不挑 douyin）
        text = "随便 https://example.com/foo 然后看 https://v.douyin.com/abc123/ 这个"
        kind, val = extract_candidate(text)
        assert kind == "url"
        assert val == "https://example.com/foo"


class TestExtractCandidateEdgeCases:
    """边界情况。"""

    def test_iesdouyin_url_also_recognized(self):
        # iesdouyin.com 也是合法的分享 URL
        kind, val = extract_candidate("https://www.iesdouyin.com/share/video/7251234567890123456")
        assert kind == "url"
        assert val == "https://www.iesdouyin.com/share/video/7251234567890123456"

    def test_url_with_trailing_slash(self):
        kind, val = extract_candidate("https://v.douyin.com/6BDPx7b91uQ/")
        assert kind == "url"
        assert val == "https://v.douyin.com/6BDPx7b91uQ/"

    def test_id_19_digits(self):
        kind, val = extract_candidate("7679827397109140771")
        assert kind == "aweme_id"
        assert val == "7679827397109140771"

    def test_id_with_too_many_digits(self):
        # 23+ 位不是合法 ID
        kind, val = extract_candidate("72512345678901234567890")
        assert kind is None

    def test_id_too_few_digits(self):
        # 少于 15 位不算（脚本接受 15-22 位宽松匹配）
        kind, val = extract_candidate("12345678901234")  # 14 位
        assert kind is None

    def test_id_at_lower_boundary_15_digits(self):
        # 15 位是脚本接受的下限
        kind, val = extract_candidate("123456789012345")
        assert kind == "aweme_id"
        assert val == "123456789012345"
