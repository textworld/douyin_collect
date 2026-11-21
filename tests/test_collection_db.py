"""测试 database.py 的 v10 新增：douyin_cookies + collection_sync_runs。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def db():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    p = Path(f.name)
    from backend import database
    database.init_db(p)
    yield p
    p.unlink(missing_ok=True)


def test_schema_version_bumped_to_15(db):
    """新建库的 schema 版本应与 CURRENT_SCHEMA_VERSION 一致。"""
    from backend import database
    with database.conn_ctx(db) as conn:
        v = database._get_schema_version(conn)
    assert v == database.CURRENT_SCHEMA_VERSION, (
        f"期望 CURRENT_SCHEMA_VERSION={database.CURRENT_SCHEMA_VERSION}，实际 {v}"
    )


def test_new_tables_exist(db):
    import sqlite3
    conn = sqlite3.connect(str(db))
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "douyin_cookies" in names
    assert "collection_sync_runs" in names
    conn.close()


def test_create_and_list_cookie(db):
    from backend import database
    uid = database.create_user(db, "alice", "hash123")
    enc = b"\x00\x01\x02\x03"
    cid = database.create_cookie(db, uid, "主号", enc, cookie_len=42)
    assert cid > 0

    rows = database.list_cookies(db, uid)
    assert len(rows) == 1
    r = rows[0]
    assert r["label"] == "主号"
    assert r["cookie_len"] == 42
    # list_cookies 不返回密文
    assert "encrypted" not in r

    # get_cookie 返回密文
    full = database.get_cookie(db, cid)
    assert full is not None
    assert full["encrypted"] == enc


def test_cookie_user_isolation(db):
    """user_a 不能拿/更新 user_b 的 cookie。"""
    from backend import database
    uid_a = database.create_user(db, "alice", "h")
    uid_b = database.create_user(db, "bob", "h")
    cid = database.create_cookie(db, uid_a, "A的cookie", b"x", cookie_len=1)
    # bob 看不到 alice 的
    assert database.get_cookie(db, cid, user_id=uid_b) is None
    assert database.list_cookies(db, uid_b) == []
    # update alice 的 cookie 但传 user_id=bob 应抛 LookupError
    with pytest.raises(LookupError):
        database.update_cookie(db, cid, uid_b, label="hack")
    # delete 同样失败
    assert database.delete_cookie(db, cid, uid_b) is False
    # alice 自己的还能拿到
    assert database.get_cookie(db, cid, user_id=uid_a) is not None


def test_label_unique_per_user(db):
    import sqlite3

    from backend import database
    uid = database.create_user(db, "alice", "h")
    database.create_cookie(db, uid, "主号", b"x", cookie_len=1)
    with pytest.raises(sqlite3.IntegrityError):
        database.create_cookie(db, uid, "主号", b"y", cookie_len=1)


def test_different_users_same_label_ok(db):
    from backend import database
    uid_a = database.create_user(db, "alice", "h")
    uid_b = database.create_user(db, "bob", "h")
    database.create_cookie(db, uid_a, "主号", b"x", cookie_len=1)
    database.create_cookie(db, uid_b, "主号", b"y", cookie_len=1)  # 不冲突
    assert len(database.list_cookies(db, uid_a)) == 1
    assert len(database.list_cookies(db, uid_b)) == 1


def test_update_cookie_fields(db):
    from backend import database
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "主号", b"old", cookie_len=3)
    database.update_cookie(
        db, cid, uid,
        encrypted=b"new", cookie_len=99, label="新label",
        nickname="Alice", sec_uid="SEC123",
    )
    row = database.get_cookie(db, cid)
    assert row["encrypted"] == b"new"
    assert row["cookie_len"] == 99
    assert row["label"] == "新label"
    assert row["nickname"] == "Alice"
    assert row["sec_uid"] == "SEC123"


def test_touch_and_mark_synced(db):
    from backend import database
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"x", cookie_len=1)
    assert database.get_cookie(db, cid)["last_used"] is None
    database.touch_cookie_used(db, cid)
    assert database.get_cookie(db, cid)["last_used"] is not None
    database.mark_cookie_synced(db, cid, nickname="Alice")
    assert database.get_cookie(db, cid)["last_sync"] is not None
    assert database.get_cookie(db, cid)["nickname"] == "Alice"


# ─── collection_sync_runs ───────────────────────────────

def test_create_and_list_sync_run(db):
    from backend import database
    uid = database.create_user(db, "alice", "h")
    cid = database.create_cookie(db, uid, "x", b"x", cookie_len=1)
    rid = database.create_sync_run(db, uid, cid, max_pages=3, count_per_page=15)
    runs = database.list_sync_runs(db, uid)
    assert len(runs) == 1
    assert runs[0]["status"] == "pending"
    assert runs[0]["max_pages"] == 3
    assert runs[0]["count_per_page"] == 15

    database.update_sync_run(db, rid, status="running", new_count=5)
    run = database.get_sync_run(db, rid, user_id=uid)
    assert run["status"] == "running"
    assert run["new_count"] == 5


def test_sync_run_user_isolation(db):
    from backend import database
    uid_a = database.create_user(db, "alice", "h")
    uid_b = database.create_user(db, "bob", "h")
    cid = database.create_cookie(db, uid_a, "x", b"x", cookie_len=1)
    rid = database.create_sync_run(db, uid_a, cid)

    assert database.get_sync_run(db, rid, user_id=uid_b) is None
    assert database.list_sync_runs(db, uid_b) == []


# ─── list_known_aweme_ids ──────────────────────────────

def test_list_known_aweme_ids_extracts_from_share(db):
    """share 字段里的 19 位数字 ID 应该被识别为已知 ID（增量去重用）。"""
    from backend import database
    # 不需要真的 insert bookmark（涉及 user_id 校验），但要 mock 一行
    with database.conn_ctx(db) as conn:
        conn.execute(
            "INSERT INTO bookmarks (type, share, created_at, updated_at) "
            "VALUES ('video', ?, ?, ?)",
            ("https://v.douyin.com/abc/ 7251234567890123456 测试",
             "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        conn.execute(
            "INSERT INTO bookmarks (type, share, created_at, updated_at) "
            "VALUES ('video', ?, ?, ?)",
            ("plain text without id", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
    ids = database.list_known_aweme_ids(db)
    assert "7251234567890123456" in ids
    assert len(ids) == 1
