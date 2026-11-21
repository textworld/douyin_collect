"""Tests for clear-failed endpoint (POST /api/jobs/clear-failed).

覆盖：
  - kind=download 时只清 failed download jobs
  - 不传 kind 时清所有 failed jobs（含 fetch_meta / transcribe）
  - 已 done 的 job 绝不被误删
  - pending / running 的 job 绝不被误删（端点只匹配 failed）
  - database.delete_jobs_by_status 直接接口也测一遍
  - 未登录 401
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


# ─── 数据库层单元测试（不需要 FastAPI 路由） ───────────────────


def _setup_db(tmp_path: Path):
    """返回 (db_path, database 模块)。"""
    from backend import database

    db = tmp_path / "t.db"
    database.init_db(db)
    return db, database


def _bm(db, database, bid: int, share: str) -> None:
    if database.get_bookmark(db, bid) is None:
        database.create_bookmark(db, id=bid, type="video", share=share)


def _job(db, database, *, kind: str, status: str, bookmark_id: int = 1) -> str:
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid,
        "kind": kind,
        "bookmark_id": bookmark_id,
        "payload": json.dumps({"method": "tikhub"}),
        "status": status,
    })
    return jid


def test_database_delete_jobs_by_status_kind_filter(tmp_path):
    db, database = _setup_db(tmp_path)
    _bm(db, database, 1, "https://v.douyin.com/a")
    _bm(db, database, 2, "https://v.douyin.com/b")

    _job(db, database, kind="download", status="failed", bookmark_id=1)
    _job(db, database, kind="download", status="failed", bookmark_id=2)
    _job(db, database, kind="fetch_meta", status="failed", bookmark_id=1)
    _job(db, database, kind="transcribe", status="failed", bookmark_id=1)
    _job(db, database, kind="download", status="done", bookmark_id=1)
    _job(db, database, kind="download", status="pending", bookmark_id=2)

    deleted = database.delete_jobs_by_status(db, "failed", kind="download")
    assert deleted == 2

    remaining = {(r["kind"], r["status"]) for r in database.list_jobs(db, limit=20)}
    assert ("fetch_meta", "failed") in remaining
    assert ("transcribe", "failed") in remaining
    assert ("download", "failed") not in remaining
    assert ("download", "done") in remaining
    assert ("download", "pending") in remaining


def test_database_delete_jobs_by_status_all_kinds(tmp_path):
    db, database = _setup_db(tmp_path)
    _bm(db, database, 1, "https://v.douyin.com/a")
    _bm(db, database, 2, "https://v.douyin.com/b")

    _job(db, database, kind="download", status="failed", bookmark_id=1)
    _job(db, database, kind="fetch_meta", status="failed", bookmark_id=2)
    _job(db, database, kind="transcribe", status="failed", bookmark_id=1)
    _job(db, database, kind="download", status="done", bookmark_id=1)

    deleted = database.delete_jobs_by_status(db, "failed")
    assert deleted == 3
    remaining = list(database.list_jobs(db, limit=20))
    assert len(remaining) == 1
    assert remaining[0]["status"] == "done"


def test_database_delete_jobs_does_not_touch_other_statuses(tmp_path):
    """重点：只删 status=参数 的 job，其它状态（即便同 kind）绝不动。"""
    db, database = _setup_db(tmp_path)
    _bm(db, database, 1, "https://v.douyin.com/a")

    for st in ("pending", "running", "done", "failed"):
        _job(db, database, kind="download", status=st, bookmark_id=1)

    deleted = database.delete_jobs_by_status(db, "failed")
    assert deleted == 1
    remaining = {r["status"] for r in database.list_jobs(db, limit=20)}
    assert remaining == {"pending", "running", "done"}


def test_database_delete_jobs_by_status_empty(tmp_path):
    db, database = _setup_db(tmp_path)
    assert database.delete_jobs_by_status(db, "failed") == 0
    assert database.delete_jobs_by_status(db, "failed", kind="download") == 0


def test_database_delete_jobs_cascades_logs(tmp_path):
    """job_logs 外键 ON DELETE CASCADE：删 job 时日志跟着没了。"""
    db, database = _setup_db(tmp_path)
    _bm(db, database, 1, "https://v.douyin.com/a")
    jid = _job(db, database, kind="download", status="failed", bookmark_id=1)
    database.append_job_log(db, jid, "boom", level="error")

    logs_before = database.list_job_logs(db, jid)
    assert len(logs_before) == 1

    deleted = database.delete_jobs_by_status(db, "failed")
    assert deleted == 1
    assert database.list_job_logs(db, jid) == []


# ─── HTTP 路由层（用 web.backend 路径，确保 deps 覆盖） ──────────


@pytest.fixture
def temp_db(monkeypatch):
    """临时数据库 + 临时 app 实例（覆盖所有路由模块的 DB_PATH）。"""
    tmp = tempfile.mkdtemp(prefix="clear_failed_test_")
    db_path = Path(tmp) / "test.db"
    from web.backend import database
    database.init_db(db_path)

    from web.backend import deps
    from web.backend.routers import (
        auth as auth_router,
    )
    from web.backend.routers import (
        bookmarks as bookmarks_router,
    )
    from web.backend.routers import (
        files as files_router,
    )
    from web.backend.routers import (
        jobs as jobs_router,
    )
    from web.backend.routers import (
        tokens as tokens_router,
    )
    for mod in (deps, jobs_router, bookmarks_router, files_router, auth_router, tokens_router):
        monkeypatch.setattr(mod, "DB_PATH", db_path)

    from web.backend.auth import hash_password, make_token
    uid = database.create_user(db_path, "tester", hash_password("test123"))
    token = make_token(user_id=uid)

    from fastapi.testclient import TestClient

    from web.backend.app import app
    client = TestClient(app)
    from web.backend import auth as _auth
    client.cookies.set(_auth.COOKIE_NAME, token)

    yield client, db_path, database

    shutil.rmtree(tmp, ignore_errors=True)


def test_clear_failed_unauthenticated(temp_db):
    client, _, _ = temp_db
    # 清掉 cookie 测未登录
    client.cookies.clear()
    r = client.post("/api/jobs/clear-failed")
    assert r.status_code == 401


def test_clear_failed_kind_filter(temp_db):
    client, db_path, database = temp_db

    database.create_bookmark(db_path, id=1, share="https://v.douyin.com/a")
    database.create_bookmark(db_path, id=2, share="https://v.douyin.com/b")

    _job(db_path, database, kind="download", status="failed", bookmark_id=1)
    _job(db_path, database, kind="download", status="failed", bookmark_id=2)
    _job(db_path, database, kind="fetch_meta", status="failed", bookmark_id=1)
    _job(db_path, database, kind="download", status="done", bookmark_id=1)

    r = client.post("/api/jobs/clear-failed?kind=download")
    assert r.status_code == 200
    assert r.json() == {"deleted": 2, "kind": "download"}

    import sqlite3
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT kind, status FROM jobs").fetchall()
    conn.close()
    kinds_statuses = {(k, s) for (k, s) in rows}
    assert ("fetch_meta", "failed") in kinds_statuses
    assert ("download", "done") in kinds_statuses
    assert ("download", "failed") not in kinds_statuses


def test_clear_failed_all_kinds(temp_db):
    client, db_path, database = temp_db

    database.create_bookmark(db_path, id=1, share="https://v.douyin.com/a")

    _job(db_path, database, kind="download", status="failed", bookmark_id=1)
    _job(db_path, database, kind="fetch_meta", status="failed", bookmark_id=1)
    _job(db_path, database, kind="transcribe", status="failed", bookmark_id=1)
    _job(db_path, database, kind="download", status="done", bookmark_id=1)
    _job(db_path, database, kind="download", status="pending", bookmark_id=1)
    _job(db_path, database, kind="download", status="running", bookmark_id=1)

    r = client.post("/api/jobs/clear-failed")
    assert r.status_code == 200
    assert r.json() == {"deleted": 3, "kind": None}

    import sqlite3
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT status FROM jobs").fetchall()
    conn.close()
    assert {s for (s,) in rows} == {"done", "pending", "running"}


def test_clear_failed_no_failed_jobs(temp_db):
    """没有 failed job 时 deleted=0，不报错。"""
    client, db_path, database = temp_db

    database.create_bookmark(db_path, id=1, share="https://v.douyin.com/a")
    _job(db_path, database, kind="download", status="done", bookmark_id=1)

    r = client.post("/api/jobs/clear-failed")
    assert r.status_code == 200
    assert r.json() == {"deleted": 0, "kind": None}


def test_clear_failed_unknown_kind_returns_zero(temp_db):
    client, _, _ = temp_db

    r = client.post("/api/jobs/clear-failed?kind=does_not_exist")
    assert r.status_code == 200
    assert r.json() == {"deleted": 0, "kind": "does_not_exist"}


def test_clear_failed_logs_cascade(temp_db):
    """HTTP 接口走的是同一条 delete_jobs_by_status 路径，日志也应该级联删除。"""
    client, db_path, database = temp_db

    database.create_bookmark(db_path, id=1, share="https://v.douyin.com/a")
    jid = _job(db_path, database, kind="download", status="failed", bookmark_id=1)
    database.append_job_log(db_path, jid, "boom", level="error")

    assert len(database.list_job_logs(db_path, jid)) == 1

    r = client.post("/api/jobs/clear-failed?kind=download")
    assert r.status_code == 200
    assert r.json()["deleted"] == 1
    assert database.list_job_logs(db_path, jid) == []
