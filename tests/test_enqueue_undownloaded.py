"""Tests for POST /api/jobs/enqueue-undownloaded —— 一键下载所有待下载视频。

覆盖：
  - 扫描 oss_url 为空的 video bookmark
  - 跳过已有 active download job 的 bookmark
  - 跳过没有 share 的 bookmark
  - 不跳过已失败过的 bookmark（与 lifespan 自动入队的区别）
  - 创建的 job 用 method=jiji262、payload 含 manual_enqueue=true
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


def _make_undownloaded_video(db, database, bid: int, share: str = "https://v.douyin.com/a") -> None:
    """创建一个 oss_url 为空的 video bookmark（待下载）。"""
    database.create_bookmark(db, id=bid, share=share, type="video")


def _make_downloaded_video(db, database, bid: int) -> None:
    """创建一个 oss_url 不为空的 video bookmark（已下载）。"""
    database.create_bookmark(db, id=bid, share="https://x", type="video",
                             oss_url="douyin/videos/test.mp4")


def _make_note(db, database, bid: int) -> None:
    """创建一个 note bookmark（不是 video）。"""
    database.create_bookmark(db, id=bid, share="https://x", type="note")


def _make_active_download_job(db, database, bid: int, status: str = "running") -> None:
    """为某个 bookmark 创建一条 active (pending/running) download job。"""
    import uuid
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid,
        "kind": "download",
        "bookmark_id": bid,
        "payload": "{}",
        "status": status,
        "progress": 0 if status == "pending" else 50,
    })


def _patch_process_video_download(monkeypatch):
    """替换 process_video_download 以防它实际执行下载。"""
    calls = []
    def fake(*args, **kwargs):
        calls.append(args)
    monkeypatch.setattr("backend.jobs.process_video_download", fake)
    return calls


def test_enqueue_creates_job_for_each_undownloaded_video(authed_client, monkeypatch):
    """每个待下载视频都应该创建一个 download job。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    for i in range(3):
        _make_undownloaded_video(db, database, bid=100 + i)

    r = client.post("/api/jobs/enqueue-undownloaded")
    assert r.status_code == 200
    data = r.json()
    assert data["created"] == 3
    assert data["skipped_active"] == 0
    assert sorted(data["bookmark_ids"]) == [100, 101, 102]


def test_enqueue_skips_already_active_jobs(authed_client, monkeypatch):
    """有 pending/running job 的 bookmark 跳过。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    _make_undownloaded_video(db, database, bid=200)
    _make_undownloaded_video(db, database, bid=201)
    _make_active_download_job(db, database, bid=201, status="running")
    _make_undownloaded_video(db, database, bid=202)
    _make_active_download_job(db, database, bid=202, status="pending")

    r = client.post("/api/jobs/enqueue-undownloaded")
    data = r.json()
    assert data["created"] == 1  # 只有 bid=200
    assert data["skipped_active"] == 2
    assert data["bookmark_ids"] == [200]


def test_enqueue_does_not_skip_failed_jobs(authed_client, monkeypatch):
    """已失败过的 bookmark 也应该重新入队（用户手动点的语义）。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    _make_undownloaded_video(db, database, bid=300)

    # 模拟之前失败过
    import uuid
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12],
        "kind": "download",
        "bookmark_id": 300,
        "payload": "{}",
        "status": "failed",
        "progress": 10,
        "error": "old failure",
    })

    r = client.post("/api/jobs/enqueue-undownloaded")
    data = r.json()
    assert data["created"] == 1
    assert data["bookmark_ids"] == [300]


def test_enqueue_skips_already_downloaded_videos(authed_client, monkeypatch):
    """oss_url 已有的 video 不算「待下载」。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    _make_undownloaded_video(db, database, bid=400)
    _make_downloaded_video(db, database, bid=401)

    r = client.post("/api/jobs/enqueue-undownloaded")
    data = r.json()
    assert data["created"] == 1
    assert data["bookmark_ids"] == [400]


def test_enqueue_skips_non_video_bookmarks(authed_client, monkeypatch):
    """note / link 类型不应被入队。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    _make_undownloaded_video(db, database, bid=500)
    _make_note(db, database, bid=501)

    r = client.post("/api/jobs/enqueue-undownloaded")
    data = r.json()
    assert data["created"] == 1
    assert data["bookmark_ids"] == [500]


def test_enqueue_skips_bookmarks_without_share(authed_client, monkeypatch):
    """share 为空的 bookmark 跳过。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    _make_undownloaded_video(db, database, bid=600, share="https://x")
    _make_undownloaded_video(db, database, bid=601, share="")

    r = client.post("/api/jobs/enqueue-undownloaded")
    data = r.json()
    assert data["created"] == 1
    assert data["skipped_no_share"] == 1
    assert data["bookmark_ids"] == [600]


def test_enqueue_job_uses_jiji262_method(authed_client, monkeypatch):
    """创建的 job 强制 method=jiji262，payload 含 manual_enqueue=true。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    _make_undownloaded_video(db, database, bid=700)

    r = client.post("/api/jobs/enqueue-undownloaded")
    assert r.json()["created"] == 1

    # 检查创建的 job
    rows = database.list_jobs(db, kind="download", limit=10)
    assert len(rows) == 1
    job = rows[0]
    import json
    payload = json.loads(job["payload"])
    assert payload["method"] == "jiji262"
    assert payload["manual_enqueue"] is True
    assert job["status"] == "pending"


def test_enqueue_unauthenticated(authed_client):
    """未认证请求应 401。"""
    client, db, database = authed_client
    # 临时清空 cookie
    client.cookies.clear()
    r = client.post("/api/jobs/enqueue-undownloaded")
    assert r.status_code == 401


def test_enqueue_no_undownloaded_videos(authed_client, monkeypatch):
    """没有任何待下载视频时返回空。"""
    client, db, database = authed_client
    _patch_process_video_download(monkeypatch)

    r = client.post("/api/jobs/enqueue-undownloaded")
    data = r.json()
    assert data["created"] == 0
    assert data["bookmark_ids"] == []
