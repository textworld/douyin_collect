"""Tests for live execution log streaming (collection_sync_runs.log_lines).

覆盖：
  - schema v14: collection_sync_runs.log_lines 列存在
  - database.append_sync_log: 追加 + 自动截断 +500 上限
  - database.clear_sync_logs: 重置为 []
  - database.create_sync_run: 默认 log_lines='[]'
  - SyncRunView.log_lines: API 返回字段
  - routers/collection.py::_decode_log_lines: 坏 JSON / 非 dict 项不会炸前端
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import database  # noqa: E402


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "test.db"
    database.init_db(p)
    return p


def test_log_lines_column_exists(db):
    """schema v14: collection_sync_runs.log_lines 列存在。"""
    with database.conn_ctx(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(collection_sync_runs)")}
    assert "log_lines" in cols, f"缺 log_lines 列；现有列：{cols}"


def test_create_sync_run_starts_with_empty_logs(db):
    """新建的 run log_lines 默认为 '[]'。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"abc", cookie_len=3)
    run_id = database.create_sync_run(db, uid, cid)
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    assert row["log_lines"] == "[]"


def test_append_sync_log_single(db):
    """追加一行，DB 立刻能查到。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)

    database.append_sync_log(db, run_id, "info", "collection", "run started")

    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert len(lines) == 1
    assert lines[0]["msg"] == "run started"
    assert lines[0]["level"] == "info"
    assert lines[0]["source"] == "collection"
    assert "ts" in lines[0]


def test_append_sync_log_multiple_preserves_order(db):
    """追加顺序保留。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    msgs = ["step 1", "step 2", "step 3"]
    for m in msgs:
        database.append_sync_log(db, run_id, "info", "tikhub", m)
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert [line["msg"] for line in lines] == msgs


def test_append_sync_log_truncates_long_message(db):
    """单条 msg > 4000 字符应该被截断。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    long_msg = "x" * 5000
    database.append_sync_log(db, run_id, "info", "collection", long_msg)
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert len(lines) == 1
    assert len(lines[0]["msg"]) <= 4100  # 4000 + 截断标记
    assert lines[0]["msg"].endswith("…")


def test_append_sync_log_caps_at_500(db):
    """超过 500 条时只保留最后 500 条。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    for i in range(550):
        database.append_sync_log(db, run_id, "info", "tikhub", f"msg {i}")
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert len(lines) == 500
    # 最早的 50 条被丢弃（i=0..49），留下的第一条是 msg 50
    assert lines[0]["msg"] == "msg 50"
    assert lines[-1]["msg"] == "msg 549"


def test_append_sync_log_normalizes_level(db):
    """level 应该统一小写。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    database.append_sync_log(db, run_id, "WARN", "jiji262_collect", "rate limited")
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert lines[0]["level"] == "warn"


def test_append_sync_log_normalizes_source(db):
    """source > 32 字符会被截断。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    database.append_sync_log(db, run_id, "info", "x" * 100, "msg")
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert len(lines[0]["source"]) == 32


def test_append_sync_log_silent_on_unknown_run_id(db):
    """run_id 不存在时不应该抛异常（容错）。"""
    # 不会崩就行
    database.append_sync_log(db, 99999, "info", "collection", "no run")


def test_clear_sync_logs_resets_to_empty(db):
    """clear 后重新查询应该是 []。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    database.append_sync_log(db, run_id, "info", "x", "y")
    database.clear_sync_logs(db, run_id)
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    assert row["log_lines"] == "[]"


def test_append_sync_log_recovers_from_corrupted_json(db):
    """DB 里 log_lines 被损坏时不应崩，应自动重置。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    # 手动写坏数据
    with database.conn_ctx(db) as conn:
        conn.execute(
            "UPDATE collection_sync_runs SET log_lines = ? WHERE id = ?",
            ("not-json{{{", run_id),
        )
    # 再追加一条：应该正常 append，不会炸
    database.append_sync_log(db, run_id, "info", "x", "after-corruption")
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert len(lines) == 1
    assert lines[0]["msg"] == "after-corruption"


def test_append_sync_log_recovers_from_non_list_json(db):
    """log_lines 是 dict/str 时也应正常 append（容错）。"""
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)
    with database.conn_ctx(db) as conn:
        conn.execute(
            "UPDATE collection_sync_runs SET log_lines = ? WHERE id = ?",
            ('{"key": "val"}', run_id),  # dict 不是 list
        )
    database.append_sync_log(db, run_id, "info", "x", "msg")
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?", (run_id,),
        ).fetchone()
    lines = json.loads(row["log_lines"])
    assert len(lines) == 1
    assert lines[0]["msg"] == "msg"


# ─── routers/collection.py::_decode_log_lines ──────────────


def test_decode_log_lines_handles_bad_json():
    from backend.routers.collection import _decode_log_lines
    assert _decode_log_lines("not json") == []
    assert _decode_log_lines(None) == []
    assert _decode_log_lines("") == []
    assert _decode_log_lines(123) == []  # 非 str 也安全


def test_decode_log_lines_filters_non_dict_items():
    from backend.routers.collection import _decode_log_lines
    raw = json.dumps([
        {"ts": "x", "msg": "ok"},
        "string item",
        123,
        None,
        {"ts": "y", "msg": "ok2"},
    ])
    out = _decode_log_lines(raw)
    assert len(out) == 2
    assert out[0]["msg"] == "ok"
    assert out[1]["msg"] == "ok2"


def test_decode_log_lines_accepts_already_decoded_list():
    from backend.routers.collection import _decode_log_lines
    out = _decode_log_lines([{"msg": "x"}])
    assert out == [{"msg": "x"}]


# ─── 拒绝路径也要写 log（避免 LogPanel 在空状态下不展开看不见原因） ─


def test_concurrent_rejection_writes_warn_log(db, monkeypatch):
    """同一 cookie 上两个并发同步，第二个被拒绝时也要写 log_line。"""
    from backend import collection as coll_mod

    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"a", cookie_len=1)
    run_id = database.create_sync_run(db, uid, cid)

    # 占住 cid 对应的 cookie 单飞锁，让 sync_collection 被拒绝
    ev = coll_mod._acquire_sync_slot(cid)
    assert ev is None  # 拿锁成功

    try:
        coll_mod.sync_collection(
            db, Path("/tmp/dl"),
            run_id=run_id,
            max_pages=5, count_per_page=20, method="tikhub",
        )
    finally:
        coll_mod._release_sync_slot(cid)

    # 刚才那个被拒的 run 应该有 1 条 warn log
    with database.conn_ctx(db) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
    import json as _json
    lines = _json.loads(row["log_lines"])
    assert len(lines) >= 1, f"被拒同步应写至少 1 条 log，实际 {lines}"
    assert any("跳过" in line.get("msg", "") for line in lines), \
        f"被拒同步应写含『跳过』的日志，实际 {lines}"
