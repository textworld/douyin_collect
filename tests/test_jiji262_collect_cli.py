"""jiji262 CLI collect 路径测试。

覆盖：
  - _parse_cookie_str
  - _build_temp_config（手册 §3 必备字段 + 转义）
  - _aweme_id_from_dir_name（叶子目录名解析）
  - _scan_metadata_jsons（扫描 + 去重 + 跳过损坏）
  - _ensure_repo 路径正确

不真跑 jiji262 CLI（CI 太慢且依赖网络/git），覆盖：
    错误路径（参数校验）+ 子进程 + 扫描的纯函数部分。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import jiji262_collect_browser  # noqa: E402

# ─── _parse_cookie_str ────────────────────────────────────


def test_parse_cookie_str_basic():
    assert jiji262_collect_browser._parse_cookie_str("a=1; b=2") == {"a": "1", "b": "2"}


def test_parse_cookie_str_handles_whitespace():
    assert jiji262_collect_browser._parse_cookie_str("  a = 1 ;  b=2  ") == {"a": "1", "b": "2"}


def test_parse_cookie_str_empty_inputs():
    assert jiji262_collect_browser._parse_cookie_str("") == {}
    assert jiji262_collect_browser._parse_cookie_str(None) == {}
    assert jiji262_collect_browser._parse_cookie_str("   ") == {}


def test_parse_cookie_str_skips_malformed():
    """没有 = 的 token 应该跳过。"""
    assert jiji262_collect_browser._parse_cookie_str("a=1; bad; b=2") == {"a": "1", "b": "2"}


def test_parse_cookie_str_value_with_equals():
    """value 含 = 只切第一个。"""
    assert jiji262_collect_browser._parse_cookie_str("a=1=2=3") == {"a": "1=2=3"}


# ─── _build_temp_config ──────────────────────────────────


def test_build_temp_config_required_fields_present():
    """手册 §3 必备字段。"""
    cfg = jiji262_collect_browser._build_temp_config(
        cookies={"ttwid": "abc", "odin_tt": "def", "passport_csrf_token": "ghi"},
        output_dir=Path("/tmp/x"),
    )
    assert "https://www.douyin.com/user/self" in cfg
    assert "mode:" in cfg
    assert "- collect" in cfg
    assert "json: true" in cfg
    assert "video: false" in cfg
    assert "music: false" in cfg
    assert "cover: false" in cfg
    assert "avatar: false" in cfg
    assert "database: false" in cfg
    assert "browser_fallback:" in cfg
    assert "enabled: false" in cfg
    assert "thread: 1" in cfg
    # cookies 内联
    assert 'ttwid: "abc"' in cfg
    assert 'odin_tt: "def"' in cfg


def test_build_temp_config_rejects_empty_cookies():
    with pytest.raises(jiji262_collect_browser._Jiji262CollectError):
        jiji262_collect_browser._build_temp_config(cookies={}, output_dir=Path("/tmp"))


def test_build_temp_config_escapes_yaml_special_chars():
    """value 里的引号必须 escape，避免 yaml 注入。"""
    cfg = jiji262_collect_browser._build_temp_config(
        cookies={"a": 'has "quotes" inside'},
        output_dir=Path("/tmp"),
    )
    # \\" 在 yaml 里是合法 escape
    assert 'has \\"quotes\\" inside' in cfg


def test_build_temp_config_handles_backslash():
    """value 里的反斜杠要双写。"""
    cfg = jiji262_collect_browser._build_temp_config(
        cookies={"a": "with\\backslash"},
        output_dir=Path("/tmp"),
    )
    assert 'with\\\\backslash' in cfg


# ─── _aweme_id_from_dir_name ──────────────────────────────


def test_aweme_id_extracted_from_end():
    """id 必须在末尾（避免标题里的数字误匹配）。"""
    assert jiji262_collect_browser._aweme_id_from_dir_name(
        "2026-10-04_标题_7688940704789237038"
    ) == "7688940704789237038"


def test_aweme_id_handles_underscore_in_title():
    """标题里含下划线：aweme_id 在末尾仍可识别。"""
    assert jiji262_collect_browser._aweme_id_from_dir_name(
        "2026-10-04_标题_含_下划线_7688940704789237038"
    ) == "7688940704789237038"


def test_aweme_id_returns_none_when_not_at_end():
    """id 不在末尾应返回 None（避免误匹配）。"""
    assert jiji262_collect_browser._aweme_id_from_dir_name(
        "garbage_7688940704789237038_more"
    ) is None


def test_aweme_id_returns_none_for_invalid_length():
    """id 必须 15-20 位。"""
    assert jiji262_collect_browser._aweme_id_from_dir_name("12345") is None  # 太短
    assert jiji262_collect_browser._aweme_id_from_dir_name(
        "x_" + "1" * 25
    ) is None  # 太长


def test_aweme_id_returns_none_for_no_digits():
    assert jiji262_collect_browser._aweme_id_from_dir_name("plain_text") is None


# ─── _scan_metadata_jsons ──────────────────────────────────


def test_scan_metadata_jsons_dedup(tmp_path):
    """多个 ai，重复扫描应去重 + 跳过损坏文件。"""
    a = tmp_path / "self" / "collect" / "leaf1"
    b = tmp_path / "self" / "collect" / "leaf2"
    c = tmp_path / "self" / "collect" / "leaf3"
    for d in (a, b, c):
        d.mkdir(parents=True, exist_ok=True)

    # a / b 同 id（去重）
    (a / "x_data.json").write_text(json.dumps({"aweme_id": "7688940704789237038", "desc": "first"}))
    (b / "y_data.json").write_text(json.dumps({"aweme_id": "7688940704789237038", "desc": "second"}))
    # c 独立
    (c / "z_data.json").write_text(json.dumps({"aweme_id": "1234567890123456789"}))
    # 损坏 + 无 id 应该跳过
    (a / "broken_data.json").write_text("{not json")
    (a / "no_id_data.json").write_text(json.dumps({"desc": "no id"}))

    items = jiji262_collect_browser._scan_metadata_jsons(tmp_path)
    ids = sorted(it["aweme_id"] for it in items)
    assert ids == ["1234567890123456789", "7688940704789237038"]


def test_scan_metadata_jsons_empty_dir(tmp_path):
    assert jiji262_collect_browser._scan_metadata_jsons(tmp_path) == []


def test_scan_metadata_jsons_returns_dicts_only(tmp_path):
    """非 dict 内容（数组、null）应该跳过。"""
    d = tmp_path / "self" / "collect" / "leaf"
    d.mkdir(parents=True, exist_ok=True)
    (d / "valid_data.json").write_text(json.dumps({"aweme_id": "7688940704789237038"}))
    (d / "list_data.json").write_text(json.dumps([1, 2, 3]))
    (d / "null_data.json").write_text("null")
    assert len(jiji262_collect_browser._scan_metadata_jsons(tmp_path)) == 1


# ─── DEFAULT_JIJI262_REPO ─────────────────────────────────


def test_default_repo_path():
    """默认 repo 路径跟 douyin_download.py 的 DEFAULT_JIJI262_CACHE_DIR 一致。"""
    expected = Path.home() / ".local" / "share" / "douyin_collect" / "jiji262-douyin-downloader"
    assert jiji262_collect_browser.DEFAULT_JIJI262_REPO == expected


# ─── 公开入口契约 ─────────────────────────────────────────


def test_public_api_exports():
    """暴露给其他模块的符号必须稳定。"""
    assert hasattr(jiji262_collect_browser, "collect_my_favorites_via_jiji262_cli")
    assert hasattr(jiji262_collect_browser, "_Jiji262CollectError")
    assert hasattr(jiji262_collect_browser, "DEFAULT_JIJI262_REPO")
    # __all__ 也要列出
    assert "collect_my_favorites_via_jiji262_cli" in jiji262_collect_browser.__all__
    assert "_Jiji262CollectError" in jiji262_collect_browser.__all__


def test_module_top_level_has_no_playwright_import():
    """jiji262_collect_browser 不应该 import playwright（CLI 方案 vs 显式 浏览器方案）。"""
    src = Path(jiji262_collect_browser.__file__).read_text()
    assert "playwright" not in src, \
        "jiji262_collect_browser 不应该依赖 playwright（CLI 方案不需要）"


# ─── _run_jiji262_collect_cli 错误检测 ───────────────────────────


def test_run_cli_raises_on_argus_rejection(monkeypatch):
    """模拟 CLI 输出含 ArgusSecurityPlugin 关键字时应该报错。"""
    fake_proc = type("P", (), {
        "returncode": 0,
        "stdout": "全部收藏 第 1 页被抖音拒绝",
        "stderr": "APIClient - ERROR - Blocked by ArgusSecurityPlugin Uifid Not Found",
    })()
    monkeypatch.setattr(
        "subprocess.run", lambda *a, **kw: fake_proc,
    )
    with pytest.raises(jiji262_collect_browser._Jiji262CollectError, match="Cookie 已失效"):
        jiji262_collect_browser._run_jiji262_collect_cli(
            repo=Path("/tmp"), config_path=Path("/tmp/c.yml"),
            output_dir=Path("/tmp/o"), timeout_seconds=10,
        )


def test_run_cli_raises_on_nonzero_returncode(monkeypatch):
    """returncode != 0 时也应该报错。"""
    fake_proc = type("P", (), {
        "returncode": 1, "stdout": "", "stderr": "some error",
    })()
    monkeypatch.setattr("subprocess.run", lambda *a, **kw: fake_proc)
    with pytest.raises(jiji262_collect_browser._Jiji262CollectError, match="退出码 1"):
        jiji262_collect_browser._run_jiji262_collect_cli(
            repo=Path("/tmp"), config_path=Path("/tmp/c.yml"),
            output_dir=Path("/tmp/o"), timeout_seconds=10,
        )


def test_run_cli_does_not_raise_on_clean_exit(monkeypatch, tmp_path):
    """returncode 0 + 无关键词 + 产生 _data.json → 不报错。"""
    out = tmp_path / "output"
    out.mkdir()
    fav_leaf = out / "self" / "collect" / "leaf"
    fav_leaf.mkdir(parents=True)
    (fav_leaf / "x_data.json").write_text(
        json.dumps({"aweme_id": "7688940704789237038"})
    )
    fake_proc = type("P", (), {
        "returncode": 0, "stdout": "Found 1 item", "stderr": "",
    })()
    monkeypatch.setattr("subprocess.run", lambda *a, **kw: fake_proc)
    # Should not raise
    jiji262_collect_browser._run_jiji262_collect_cli(
        repo=tmp_path, config_path=tmp_path / "c.yml",
        output_dir=out, timeout_seconds=10,
    )
