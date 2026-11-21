"""测试管理员密码重置脚本。

覆盖：
  1. database.get_user_id_by_username / update_user_password 正常工作
  2. 重置后用 auth.verify_password 能登录
  3. 不存在用户名返回 None
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


def _fresh_db(tmp_dir: Path) -> Path:
    """创建一个临时 DB 并插入一个用户，返回 (db_path, user_id)。"""
    import sqlite3
    db_path = tmp_dir / "test.db"
    from backend import database
    conn = sqlite3.connect(db_path)
    conn.executescript(database.SCHEMA)
    conn.close()
    from backend import auth
    uid = database.create_user(db_path, "testuser", auth.hash_password("oldpass"))
    return db_path, uid


def test_get_user_id_by_username():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        db_path, uid = _fresh_db(Path(d))
        from backend import database
        assert database.get_user_id_by_username(db_path, "testuser") == uid
        assert database.get_user_id_by_username(db_path, "nope") is None


def test_update_user_password():
    """重置密码后，新密码可用、旧密码可读不通。"""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        db_path, uid = _fresh_db(Path(d))
        from backend import auth, database

        # 旧密码可用
        u = database.get_user_by_id(db_path, uid)
        assert auth.verify_password("oldpass", u["password_hash"]) is True
        assert auth.verify_password("newpass", u["password_hash"]) is False

        # 重置
        database.update_user_password(db_path, uid, auth.hash_password("newpass"))

        # 新密码可用，旧密码不通
        u2 = database.get_user_by_id(db_path, uid)
        assert auth.verify_password("newpass", u2["password_hash"]) is True
        assert auth.verify_password("oldpass", u2["password_hash"]) is False


def test_cli_happy_path(tmp_path=None):
    """用 subprocess 跑 CLI 一次。"""
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        db_path, _ = _fresh_db(Path(d))
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "reset_admin_password.py"),
                "--username", "testuser",
                "--password", "clitest",
                "--db", str(db_path),
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"stderr={result.stderr}"
        assert "密码已重置" in result.stdout

        # 校验新密码
        from backend import auth, database
        uid = database.get_user_id_by_username(db_path, "testuser")
        u = database.get_user_by_id(db_path, uid)
        assert auth.verify_password("clitest", u["password_hash"]) is True


def test_cli_wrong_username():
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        # 用临时 DB，不能碰机器上的真实库（web/backend/data/douyin.db）
        db_path, _ = _fresh_db(Path(d))
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "reset_admin_password.py"),
                "--username", "ghost",
                "--password", "abcd",
                "--db", str(db_path),
            ],
            capture_output=True,
            text=True,
        )
    assert result.returncode != 0
    assert "不存在" in result.stderr


def test_cli_short_password():
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        db_path, _ = _fresh_db(Path(d))
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "reset_admin_password.py"),
                "--username", "testuser",
                "--password", "ab",
                "--db", str(db_path),
            ],
            capture_output=True,
            text=True,
        )
    assert result.returncode != 0
    assert "太短" in result.stderr


if __name__ == "__main__":
    fns = [(n, f) for n, f in globals().items() if callable(f) and n.startswith("test_")]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print(f"✓ {name}")
        except Exception as e:
            failed += 1
            print(f"✗ {name}: {type(e).__name__}: {e}")
    if failed:
        sys.exit(1)
    print(f"\n✓ test_admin_password_reset: {len(fns)} passed")
