"""测试 database.py: 初始化 + schema_version + transaction 回滚。"""

import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import database  # noqa: E402


def _fresh_db():
    """返回新创建的临时 DB（Path 形式），由调用者负责删除。"""
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    return Path(f.name)


def test_init_db_creates_all_tables():
    db = _fresh_db()
    try:
        database.init_db(db)
        conn = sqlite3.connect(str(db))
        names = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        expected = {
            "users", "lists", "bookmarks", "tags", "bookmark_tags",
            "jobs", "api_tokens", "agents", "download_tasks",
            "transcripts", "schema_version",
        }
        assert expected.issubset(names), f"缺少表：{expected - names}"
        conn.close()
    finally:
        db.unlink()


def test_schema_version_recorded():
    db = _fresh_db()
    try:
        database.init_db(db)
        conn = sqlite3.connect(str(db))
        rows = conn.execute(
            "SELECT version, comment FROM schema_version"
        ).fetchall()
        # 至少有一条记录，且最新版本 == CURRENT_SCHEMA_VERSION
        assert rows
        max_v = max(r[0] for r in rows)
        assert max_v == database.CURRENT_SCHEMA_VERSION
        conn.close()
    finally:
        db.unlink()


def test_init_db_idempotent():
    """重复 init_db 不应出错。"""
    db = _fresh_db()
    try:
        database.init_db(db)
        database.init_db(db)
        database.init_db(db)
    finally:
        db.unlink()


def test_transaction_commit():
    """transaction 正常路径：所有修改一起 commit。"""
    db = _fresh_db()
    try:
        database.init_db(db)
        with database.transaction(db) as conn:
            conn.execute(
                "INSERT INTO users (username, password_hash, created_at) "
                "VALUES (?, ?, ?)",
                ("alice", "h", database.now()),
            )
            conn.execute(
                "INSERT INTO lists (name, created_at) VALUES (?, ?)",
                ("mylist", database.now()),
            )
        # 两个 INSERT 都应该提交
        conn = sqlite3.connect(str(db))
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM lists").fetchone()[0] == 1
        conn.close()
    finally:
        db.unlink()


def test_transaction_rollback():
    """异常路径：transaction 自动 rollback。"""
    db = _fresh_db()
    try:
        database.init_db(db)
        try:
            with database.transaction(db) as conn:
                conn.execute(
                    "INSERT INTO users (username, password_hash, created_at) "
                    "VALUES (?, ?, ?)",
                    ("bad", "h", database.now()),
                )
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        # 不应该有 bad 用户
        conn = sqlite3.connect(str(db))
        rows = conn.execute("SELECT username FROM users").fetchall()
        assert rows == []
        conn.close()
    finally:
        db.unlink()


def test_recover_stuck_jobs():
    """启动恢复：running → failed"""
    db = _fresh_db()
    try:
        database.init_db(db)
        # 插入一个 running job
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO jobs (id, kind, status, progress, created_at, updated_at) "
            "VALUES ('j1', 'download', 'running', 50, '', '')",
        )
        conn.commit()
        conn.close()
        # 重新 init 触发恢复
        database.init_db(db)
        conn = sqlite3.connect(str(db))
        row = conn.execute("SELECT status, error FROM jobs WHERE id='j1'").fetchone()
        assert row[0] == "failed"
        assert "[server restarted]" in row[1]
        conn.close()
    finally:
        db.unlink()


def test_now_returns_iso_string():
    s = database.now()
    # 形如 '2026-09-18T00:11:40+00:00'
    assert "T" in s
    assert s.endswith("+00:00") or s.endswith("Z")


if __name__ == "__main__":
    test_init_db_creates_all_tables()
    test_schema_version_recorded()
    test_init_db_idempotent()
    test_transaction_commit()
    test_transaction_rollback()
    test_recover_stuck_jobs()
    test_now_returns_iso_string()
    print("✓ test_database all passed")
