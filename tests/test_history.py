"""CSV history 管理的单元测试。"""

import sys
import csv
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from douyin_download import (
    HISTORY_FIELDS,
    _load_history,
    _save_history,
    _find_in_history,
    _append_history,
)


@pytest.fixture
def history_file(tmp_path):
    """每个测试拿到一个临时 history 文件。"""
    return tmp_path / "history.csv"


class TestLoadHistory:
    def test_nonexistent_file_returns_empty(self, tmp_path):
        result = _load_history(tmp_path / "missing.csv")
        assert result == []

    def test_empty_file(self, history_file):
        # 只有 header
        with history_file.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
            w.writeheader()
        result = _load_history(history_file)
        assert result == []

    def test_normal_file(self, history_file):
        with history_file.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
            w.writeheader()
            w.writerow({
                "aweme_id": "111",
                "title": "测试",
                "method": "tikhub",
                "source_url": "https://example.com",
                "parsed_url": "https://video.example.com/abc",
                "output_path": "/tmp/111.mp4",
                "size_bytes": "12345",
                "downloaded_at": "2026-01-01T00:00:00",
                "tikhub_cost_usd": "0.001",
            })
        result = _load_history(history_file)
        assert len(result) == 1
        assert result[0]["aweme_id"] == "111"
        assert result[0]["title"] == "测试"

    def test_csv_with_commas_and_quotes(self, history_file):
        """标题里有逗号、引号、换行（CSV 边界情况）。"""
        with history_file.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS, quoting=csv.QUOTE_MINIMAL)
            w.writeheader()
            w.writerow({
                "aweme_id": "222",
                "title": '标题,带"逗号"和\n换行',
                "method": "tikhub",
                "source_url": "https://example.com",
                "parsed_url": "https://video.example.com",
                "output_path": "/tmp/222.mp4",
                "size_bytes": "0",
                "downloaded_at": "2026-01-01",
                "tikhub_cost_usd": "0",
            })
        result = _load_history(history_file)
        assert result[0]["title"] == '标题,带"逗号"和\n换行'


class TestSaveHistory:
    def test_round_trip(self, history_file):
        original = [
            {
                "aweme_id": "333",
                "title": "test",
                "method": "tikhub",
                "source_url": "x",
                "parsed_url": "y",
                "output_path": "/tmp/333.mp4",
                "size_bytes": "100",
                "downloaded_at": "2026-01-01",
                "tikhub_cost_usd": "0.001",
            }
        ]
        _save_history(history_file, original)
        result = _load_history(history_file)
        assert result == original

    def test_atomic_write_uses_tmp_then_replace(self, history_file, monkeypatch):
        """原子写入：先写 .tmp，再 rename。"""
        import os
        seen_calls = []

        real_replace = os.replace
        def track_replace(src, dst):
            seen_calls.append((src, dst))
            return real_replace(src, dst)

        monkeypatch.setattr("douyin_download.os.replace", track_replace)
        _save_history(history_file, [])
        # 应该有 .tmp → 最终的 replace
        assert seen_calls, "expected os.replace to be called"
        # .tmp 临时文件作为 src（src 是 Path 或 str）
        assert any(".tmp" in str(src) for src, _ in seen_calls)


class TestFindInHistory:
    def test_found(self):
        history = [{"aweme_id": "111", "title": "x"}]
        result = _find_in_history("111", history)
        assert result["title"] == "x"

    def test_not_found(self):
        history = [{"aweme_id": "111", "title": "x"}]
        result = _find_in_history("999", history)
        assert result is None

    def test_empty_history(self):
        result = _find_in_history("111", [])
        assert result is None


class TestAppendHistory:
    def test_append_creates_file(self, history_file):
        rec = {
            "aweme_id": "444",
            "title": "first",
            "method": "tikhub",
            "source_url": "x",
            "parsed_url": "y",
            "output_path": "/tmp/444.mp4",
            "size_bytes": "100",
            "downloaded_at": "2026-01-01",
            "tikhub_cost_usd": "0.001",
        }
        _append_history(history_file, rec)
        result = _load_history(history_file)
        assert len(result) == 1
        assert result[0]["aweme_id"] == "444"

    def test_append_preserves_existing(self, history_file):
        # 先写一条
        rec1 = {
            "aweme_id": "555",
            "title": "first",
            "method": "tikhub",
            "source_url": "x",
            "parsed_url": "y",
            "output_path": "/tmp/555.mp4",
            "size_bytes": "100",
            "downloaded_at": "2026-01-01",
            "tikhub_cost_usd": "0.001",
        }
        _append_history(history_file, rec1)
        # 再 append 一条
        rec2 = dict(rec1, aweme_id="666", title="second")
        _append_history(history_file, rec2)
        result = _load_history(history_file)
        assert len(result) == 2
        assert [r["aweme_id"] for r in result] == ["555", "666"]
