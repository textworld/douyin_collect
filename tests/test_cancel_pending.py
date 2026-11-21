"""Tests for POST /api/jobs/cancel-pending —— 一键取消所有 pending job。

覆盖：
  - 取消全部 pending（无 kind）
  - 仅取消指定 kind 的 pending
  - running job 不被取消
  - done / failed job 不受影响
  - 已取消的 job error='用户取消'，status='failed'，finished_at 有值
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def authed_client(tmp_path, monkeypatch):
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)

    from backend import app as app_mod
    from backend import deps
    from backend.routers import (
        auth as auth_router,
    )
    from backend.routers import (
        bookmarks as bookmarks_router,
    )
    from backend.routers import (
        files as files_router,
    )
    from backend.routers import (
        jobs as jobs_router,
    )
    from backend.routers import (
        tokens as tokens_router,
    )
    for mod in (deps, jobs_router, bookmarks_router, files_router, auth_router, tokens_router, app_mod):
        monkeypatch.setattr(mod, "DB_PATH", db)

    from backend.auth import hash_password, make_token
    uid = database.create_user(db, "tester", hash_password("test123"))
    token = make_token(user_id=uid)

    client = TestClient(app_mod.app)
    from backend import auth as _auth
    client.cookies.set(_auth.COOKIE_NAME, token)

    yield client, db, database


def _create_pending(db, database, kind: str = "download") -> str:
    """创建一条 pending job。"""
    jid = uuid.uuid4().hex[:12]
    bid = uuid.uuid4().int % 10**9
    if database.get_bookmark(db, bid) is None:
        database.create_bookmark(db, id=bid, share="https://x", type="video")
    database.create_job(db, {
        "id": jid,
        "kind": kind,
        "bookmark_id": bid,
        "payload": '{"method": "jiji262"}',
        "status": "pending",
        "progress": 0,
    })
    return jid


def _create_with_status(db, database, status: str, kind: str = "download") -> str:
    """创建一条指定 status 的 job。"""
    jid = uuid.uuid4().hex[:12]
    bid = uuid.uuid4().int % 10**9
    if database.get_bookmark(db, bid) is None:
        database.create_bookmark(db, id=bid, share="https://x", type="video")
    database.create_job(db, {
        "id": jid,
        "kind": kind,
        "bookmark_id": bid,
        "payload": "{}",
        "status": status,
        "progress": 0 if status == "pending" else 50,
    })
    return jid


def test_cancel_pending_no_kind_cancels_all_kinds(authed_client):
    """不传 kind 应该取消所有 kind 的 pending。"""
    client, db, database = authed_client

    for _ in range(3):
        _create_pending(db, database, kind="download")
    for _ in range(2):
        _create_pending(db, database, kind="fetch_meta")

    r = client.post("/api/jobs/cancel-pending")
    assert r.status_code == 200
    data = r.json()
    assert data["cancelled"] == 5
    assert data["kind"] is None

    # 全部应该是 failed
    counts = database.count_jobs_by_status(db)
    assert counts.get("pending", 0) == 0
    assert counts.get("failed", 0) == 5


def test_cancel_pending_with_kind_filter(authed_client):
    """传 kind=download 应该只取消 download pending。"""
    client, db, database = authed_client

    for _ in range(3):
        _create_pending(db, database, kind="download")
    for _ in range(2):
        _create_pending(db, database, kind="fetch_meta")

    r = client.post("/api/jobs/cancel-pending?kind=download")
    assert r.status_code == 200
    data = r.json()
    assert data["cancelled"] == 3
    assert data["kind"] == "download"

    counts = database.count_jobs_by_status(db, kind="download")
    assert counts.get("pending", 0) == 0
    assert counts.get("failed", 0) == 3

    # fetch_meta 仍然 pending
    fetch_counts = database.count_jobs_by_status(db, kind="fetch_meta")
    assert fetch_counts.get("pending", 0) == 2


def test_cancel_pending_does_not_affect_running(authed_client):
    """running job 不应该被取消（不能安全中断下载子进程）。"""
    client, db, database = authed_client

    running_id = _create_with_status(db, database, "running")
    _create_pending(db, database)

    r = client.post("/api/jobs/cancel-pending")
    assert r.json()["cancelled"] == 1

    job = database.get_job(db, running_id)
    assert job["status"] == "running"
    assert job["error"] is None


def test_cancel_pending_does_not_affect_done_or_failed(authed_client):
    """done 和 failed 的 job 不应该被影响。"""
    client, db, database = authed_client

    done_id = _create_with_status(db, database, "done")
    failed_id = _create_with_status(db, database, "failed", kind="download")
    failed_id_2 = _create_with_status(db, database, "failed", kind="fetch_meta")
    _create_pending(db, database)

    r = client.post("/api/jobs/cancel-pending")
    assert r.json()["cancelled"] == 1  # 只取消 1 个 pending

    assert database.get_job(db, done_id)["status"] == "done"
    assert database.get_job(db, failed_id)["status"] == "failed"
    assert database.get_job(db, failed_id_2)["status"] == "failed"


def test_cancel_pending_sets_user_cancel_error(authed_client):
    """被取消的 job error 应该是「用户取消」，finished_at 有值。"""
    client, db, database = authed_client

    jid = _create_pending(db, database)

    r = client.post("/api/jobs/cancel-pending")
    assert r.json()["cancelled"] == 1

    job = database.get_job(db, jid)
    assert job["status"] == "failed"
    assert job["error"] == "用户取消"
    assert job["finished_at"] is not None


def test_cancel_pending_when_no_pending(authed_client):
    """没有 pending 时 cancelled=0。"""
    client, db, database = authed_client

    _create_with_status(db, database, "done")
    _create_with_status(db, database, "failed")

    r = client.post("/api/jobs/cancel-pending")
    data = r.json()
    assert data["cancelled"] == 0


def test_cancel_pending_unauthenticated(authed_client):
    """未认证请求应 401。"""
    client, db, database = authed_client
    client.cookies.clear()
    r = client.post("/api/jobs/cancel-pending")
    assert r.status_code == 401


def test_cancel_pending_after_first_call_returns_zero(authed_client):
    """第二次调用应该取消 0 个（已经全部取消了）。"""
    client, db, database = authed_client

    for _ in range(3):
        _create_pending(db, database)

    r1 = client.post("/api/jobs/cancel-pending")
    assert r1.json()["cancelled"] == 3

    r2 = client.post("/api/jobs/cancel-pending")
    assert r2.json()["cancelled"] == 0


def test_cancel_pending_returns_count_in_response(authed_client):
    """响应里 cancelled 数字应该准确。"""
    client, db, database = authed_client

    for _ in range(7):
        _create_pending(db, database)

    r = client.post("/api/jobs/cancel-pending")
    assert r.json()["cancelled"] == 7
