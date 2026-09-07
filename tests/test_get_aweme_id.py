"""`get_aweme_id_from_url` 单元测试。

关键测试：长链不应该发起任何 HTTP 请求（避免 iesdouyin SSL 抽风）。
"""

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from douyin_download import get_aweme_id_from_url


class TestGetAwemeIdFromUrl:
    def test_long_url_no_http_request(self):
        """长链：URL 里有 /video/ID 时不应该发任何 HTTP 请求。"""
        with patch("requests.get") as mock_get:
            result = get_aweme_id_from_url(
                "https://www.douyin.com/video/7679827397109140771"
            )
            assert result == "7679827397109140771"
            # 关键：没有发任何请求
            mock_get.assert_not_called()

    def test_long_url_iesdouyin_also_no_request(self):
        """iesdouyin 长链：URL 里有 /video/ID 时也不应该发任何 HTTP 请求。"""
        with patch("requests.get") as mock_get:
            result = get_aweme_id_from_url(
                "https://www.iesdouyin.com/share/video/7679827397109140771"
            )
            assert result == "7679827397109140771"
            mock_get.assert_not_called()

    def test_short_url_uses_location_header(self):
        """短链：从 302 Location header 拿 ID，不跟随 redirect。"""
        mock_response = MagicMock()
        mock_response.is_redirect = True
        mock_response.status_code = 302
        mock_response.headers = {
            "Location": "https://www.iesdouyin.com/share/video/7679827397109140771/?region=CN"
        }

        with patch("requests.get", return_value=mock_response) as mock_get:
            result = get_aweme_id_from_url("https://v.douyin.com/abc123/")
            assert result == "7679827397109140771"
            # 关键：allow_redirects=False，不跟随
            assert mock_get.call_args.kwargs.get("allow_redirects") is False

    def test_short_url_id_from_location_path(self):
        """Location 里没有 /video/ 也能从路径末尾拿。"""
        mock_response = MagicMock()
        mock_response.is_redirect = True
        mock_response.status_code = 302
        mock_response.headers = {
            "Location": "https://example.com/7679827397109140771"
        }

        with patch("requests.get", return_value=mock_response):
            result = get_aweme_id_from_url("https://v.douyin.com/abc/")
            assert result == "7679827397109140771"

    def test_pure_id_raises_or_passes(self):
        """纯 ID 字符串不是 URL，应该让上层处理。"""
        # 这里测的是：纯 ID 进入 get_aweme_id_from_url 也会 try 解析（虽然不是它该处理的）
        # 我们测一下行为
        with patch("requests.get") as mock_get:
            # 纯 ID 没有 /video/ 也没有短链模式，会走兜底 HTTP 请求
            # 这里我们让它失败
            mock_get.return_value = MagicMock(
                is_redirect=False,
                status_code=404,
                headers={},
                url="",
            )
            with pytest.raises((ValueError, Exception)):
                get_aweme_id_from_url("7679827397109140771")
