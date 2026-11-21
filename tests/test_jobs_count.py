"""Tests for database.count_jobs_by_status 和 list_jobs_endpoint 的新结构。

覆盖：
  - count_jobs_by_status 正确按 status 聚合
  - kind 过滤生效
  - 全数据库聚合（不限 limit），与 list_jobs 的前 N 条不同
  - /api/jobs 返回 {jobs, counts} 结构
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def authed_client(tmp_path, monkeypatch):
    """提供一个已认证的 TestClient + 临时 DB。"""
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)

    # Patch 所有模块的 DB_PATH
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

    from fastapi.testclient import TestClient
    client = TestClient(app_mod.app)
    from backend import auth as _auth
    client.cookies.set(_auth.COOKIE_NAME, token)

    yield client, db, database


def _create_job(db, database, status: str, kind: str = "download", bookmark_id: int | None = None):
    import uuid
    if bookmark_id is None:
        # 生成唯一 bookmark_id
        bookmark_id = uuid.uuid4().int % 10**9
    if database.get_bookmark(db, bookmark_id) is None:
        database.create_bookmark(db, id=bookmark_id, share="https://x", type="video")
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid,
        "kind": kind,
        "bookmark_id": bookmark_id,
        "payload": "{}",
        "status": status,
        "progress": 0,
    })
    return jid


def test_count_jobs_by_status_empty(authed_client):
    client, db, database = authed_client
    counts = database.count_jobs_by_status(db)
    assert counts == {}


def test_count_jobs_by_status_groups_correctly(authed_client):
    client, db, database = authed_client

    for _ in range(3):
        _create_job(db, database, "done")
    for _ in range(2):
        _create_job(db, database, "failed")
    _create_job(db, database, "running")
    _create_job(db, database, "pending")

    counts = database.count_jobs_by_status(db)
    assert counts == {"done": 3, "failed": 2, "running": 1, "pending": 1}


def test_count_jobs_by_status_filters_by_kind(authed_client):
    client, db, database = authed_client

    _create_job(db, database, "done", kind="download")
    _create_job(db, database, "done", kind="fetch_meta")
    _create_job(db, database, "failed", kind="download")

    download_counts = database.count_jobs_by_status(db, kind="download")
    assert download_counts == {"done": 1, "failed": 1}

    fetch_counts = database.count_jobs_by_status(db, kind="fetch_meta")
    assert fetch_counts == {"done": 1}

    all_counts = database.count_jobs_by_status(db)
    assert all_counts == {"done": 2, "failed": 1}


def test_list_jobs_returns_full_db_counts(authed_client):
    """list_jobs 只返 limit 条，但 counts 应该是全数据库聚合。"""
    client, db, database = authed_client

    for _ in range(5):
        _create_job(db, database, "done")
    for _ in range(5):
        _create_job(db, database, "failed")

    rows = database.list_jobs(db, limit=3)
    assert len(rows) == 3

    counts = database.count_jobs_by_status(db)
    assert counts == {"done": 5, "failed": 5}


def test_list_jobs_endpoint_returns_jobs_and_counts(authed_client):
    """GET /api/jobs 应该返回 {jobs: [...], counts: {...}}。"""
    client, db, database = authed_client

    _create_job(db, database, "done")
    _create_job(db, database, "failed")
    _create_job(db, database, "running")

    r = client.get("/api/jobs?limit=10")
    assert r.status_code == 200
    data = r.json()
    assert "jobs" in data
    assert "counts" in data
    assert isinstance(data["jobs"], list)
    assert data["counts"]["done"] == 1
    assert data["counts"]["failed"] == 1
    assert data["counts"]["running"] == 1
    assert data["counts"]["pending"] == 0
    assert data["counts"]["all"] == 3


def test_list_jobs_endpoint_counts_unaffected_by_limit(authed_client):
    """counts 应该独立于 limit，反映全数据库。"""
    client, db, database = authed_client

    for _ in range(20):
        _create_job(db, database, "done")

    r = client.get("/api/jobs?limit=5")
    data = r.json()
    assert len(data["jobs"]) == 5
    assert data["counts"]["done"] == 20


def test_list_jobs_endpoint_filters_kind_in_counts(authed_client):
    """kind=download 应该过滤 jobs 和 counts。"""
    client, db, database = authed_client

    _create_job(db, database, "done", kind="download")
    _create_job(db, database, "done", kind="fetch_meta")
    _create_job(db, database, "failed", kind="download")

    r = client.get("/api/jobs?kind=download")
    data = r.json()
    assert data["counts"] == {"running": 0, "pending": 0, "done": 1,
                              "failed": 1, "all": 2}


def test_list_jobs_endpoint_empty_returns_zero_counts(authed_client):
    client, db, database = authed_client

    r = client.get("/api/jobs")
    data = r.json()
    assert data["jobs"] == []
    assert data["counts"] == {"running": 0, "pending": 0, "done": 0,
                              "failed": 0, "all": 0}


def test_list_jobs_endpoint_status_filter_unlocks_higher_limit(authed_client):
    """指定 status filter 后，limit 可以超过 500 的默认页大小。

    背景：未指定 status 时，jobs 返 500 个（按优先级截断），可能导致某些
    status 完全不被显示。指定 status 后，无视 limit 上限 500，
    直接返该 status 的全部。
    """
    client, db, database = authed_client

    # 创建 600 个 done jobs（超过默认 limit=500）
    for _ in range(600):
        _create_job(db, database, "done")

    r = client.get("/api/jobs?status=done&limit=2000")
    assert r.status_code == 200
    data = r.json()
    assert data["counts"]["done"] == 600
    assert len(data["jobs"]) == 600
    assert all(j["status"] == "done" for j in data["jobs"])


def test_list_jobs_endpoint_no_filter_respects_limit(authed_client):
    """未指定 status 时，jobs 返 limit 条（避免巨量返回）。"""
    client, db, database = authed_client

    # 创建 600 个 done jobs
    for _ in range(600):
        _create_job(db, database, "done")

    r = client.get("/api/jobs?limit=200")  # 指定 limit 但不传 status
    data = r.json()
    # 只返 limit 条
    assert len(data["jobs"]) == 200
    # 但 counts 还是全量
    assert data["counts"]["done"] == 600


def test_list_jobs_endpoint_status_filter_rejects_too_high_limit(authed_client):
    """超过 le=2000 的 limit 应该被 Pydantic 拒绝。"""
    client, db, database = authed_client

    r = client.get("/api/jobs?status=done&limit=5000")
    assert r.status_code == 422  # le=2000 限制
