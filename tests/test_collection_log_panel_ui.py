"""Tests for the live log panel UI in CollectionSettingsPage.

覆盖：
  - LogPanel / LogLine 组件源码存在
  - log_lines 数组从 API 透传到 LogPanel
  - running / pending 状态下默认展开
  - 历史 task（done/failed）有 log_lines 也可查看
  - 轮询机制会调 getCollectionSyncRun
  - 日志级别颜色 / source 颜色 source 三档齐全
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


def _src(rel: str) -> str:
    return (ROOT / rel).read_text()


# ─── Component presence ──────────────────────────────────────


def test_log_panel_component_defined():
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    assert "function LogPanel(" in src, "LogPanel 组件未定义"
    assert "function LogLine(" in src, "LogLine 组件未定义"


def test_log_panel_renders_in_run_card():
    """LogPanel 必须在每个 run card 内被使用。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    assert "<LogPanel" in src, "LogPanel 组件没被任何卡片使用"
    # 必须传 lines + status
    m = re.search(r"<LogPanel[^/]*/>", src)
    assert m, "LogPanel 调用未找到（自闭合语法）"
    assert "lines=" in m.group(), "LogPanel 必须传 lines prop"
    assert "status=" in m.group(), "LogPanel 必须传 status prop"


def test_log_panel_only_shown_when_there_are_lines_or_running():
    """LogPanel 不应该在空 task 上凭空显示（避免空面板）。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    # 包裹条件：r.status === 'running' || r.status === 'pending' || (r.log_lines && ...)
    m = re.search(
        r"\(r\.status === 'running' \|\| r\.status === 'pending' \|\| \(r\.log_lines && r\.log_lines\.length > 0\)\)",
        src,
    )
    assert m, "LogPanel 包裹条件没找到"


# ─── Auto-open behavior ────────────────────────────────────


def test_log_panel_default_open_for_running():
    """running / pending 状态下 LogPanel 应该默认展开，历史日志也展开。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    assert "status === 'running' || status === 'pending'" in src, "缺 running/pending 默认展开"
    assert "lines?.length > 0" in src, "缺历史日志展开逻辑"


# ─── Level / source styling ──────────────────────────────────


def test_log_panel_supports_three_levels():
    """至少支持 info / warn / error 三档颜色。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    # 用方括号 key 形式（不限于带引号）
    for lvl in ("info", "warn", "error"):
        assert f"{lvl}:" in src or f"'{lvl}'" in src, f"缺级别: {lvl}"


def test_log_panel_supports_three_sources():
    """至少标 collection / tikhub / jiji262_collect 三种 source。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    for s in ("collection", "tikhub", "jiji262_collect"):
        assert s in src, f"缺 source: {s}"


# ─── Polling ──────────────────────────────────────────────


def test_poll_refreshes_log_lines_via_getCollectionSyncRun():
    """轮询会调 getCollectionSyncRun 拿最新 log_lines。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    # 必须出现在 setInterval 的回调里
    interval_block = re.search(
        r"setInterval\(\s*async\s*\(\)\s*=>\s*\{.*?getCollectionSyncRun.*?\}\s*,\s*\d+\s*\)",
        src, re.DOTALL,
    )
    assert interval_block, "setInterval 里没调 getCollectionSyncRun"
    assert "log_lines" in interval_block.group(0), \
        "轮询回调里没读 log_lines"


# ─── API contract ───────────────────────────────────────────


def test_sync_run_view_includes_log_lines_field():
    """SyncRunView schema 必须有 log_lines 字段。"""
    src = _src("web/backend/schemas.py")
    m = re.search(r"class SyncRunView.*?(?=\nclass |\Z)", src, re.DOTALL)
    assert m, "SyncRunView 类没找到"
    assert "log_lines" in m.group(0), "SyncRunView 缺 log_lines 字段"


def test_router_decode_log_lines_helper_exists():
    """_decode_log_lines helper 必须存在。"""
    src = _src("web/backend/routers/collection.py")
    assert "def _decode_log_lines(" in src, "_decode_log_lines helper 缺失"
    assert "log_lines=_decode_log_lines" in src, "SyncRunView 没走 _decode_log_lines"


# ─── Schema v14 ────────────────────────────────────────────


def test_database_log_lines_column_added_in_v14():
    """schema v14 加 collection_sync_runs.log_lines。"""
    src = _src("web/backend/database.py")
    assert 'ALTER TABLE collection_sync_runs ADD COLUMN log_lines' in src, \
        "v14 迁移里没加 log_lines 列"
    assert 'DEFAULT ' + "'[]'" in src.split("ALTER TABLE collection_sync_runs ADD COLUMN log_lines")[1].split(";")[0], \
        "log_lines 应该 DEFAULT '[]'"


def test_database_append_sync_log_helper_exists():
    """database.append_sync_log 必须存在。"""
    src = _src("web/backend/database.py")
    assert "def append_sync_log(" in src, "append_sync_log helper 缺失"


def test_database_clear_sync_logs_helper_exists():
    """database.clear_sync_logs 必须存在。"""
    src = _src("web/backend/database.py")
    assert "def clear_sync_logs(" in src, "clear_sync_logs helper 缺失"


def test_schema_version_is_15():
    """CURRENT_SCHEMA_VERSION 必须 >= 15（v15+ 为现行）。"""
    src = _src("web/backend/database.py")
    m = re.search(r"CURRENT_SCHEMA_VERSION\s*=\s*(\d+)", src)
    assert m, "CURRENT_SCHEMA_VERSION 缺失"
    assert int(m.group(1)) >= 15, f"期望 >= 15，实际 {m.group(1)}"
    # MIGRATION_HISTORY 也得含 15
    assert "15:" in src, "MIGRATION_HISTORY 缺 15"


# ─── Worker integration ────────────────────────────────────


def test_collection_module_calls_append_sync_log():
    """collection._do_sync 走 database.append_sync_log。"""
    src = _src("web/backend/collection.py")
    assert "database.append_sync_log" in src, "_do_sync 没调 append_sync_log"
    assert "clear_sync_logs" in src, "_do_sync 没调 clear_sync_logs"


def test_tikhub_client_passes_log_callback():
    """tikhub_client.fetch_user_collections 必须接 log_callback 参数。"""
    src = _src("web/backend/tikhub_client.py")
    # 函数签名
    assert re.search(
        r"def fetch_user_collections\([^)]*log_callback[^)]*\)",
        src, re.DOTALL,
    ), "fetch_user_collections 缺 log_callback 参数"
    # 必须把 log_callback 传给 _call_with_retry（跨行多参数）
    assert re.search(
        r"_call_with_retry\(\s*fetch_user_collection_videos,.*?log_callback=log_callback",
        src, re.DOTALL,
    ), "_call_with_retry 没接 log_callback"


def test_jiji262_collect_browser_passes_log_callback():
    """jiji262_collect_browser.collect_my_favorites_via_jiji262_cli 必须接 log_callback。"""
    src = _src("web/backend/jiji262_collect_browser.py")
    assert re.search(
        r"def collect_my_favorites_via_jiji262_cli\([^)]*log_callback[^)]*\)",
        src, re.DOTALL,
    ), "collect_my_favorites_via_jiji262_cli 缺 log_callback 参数"
