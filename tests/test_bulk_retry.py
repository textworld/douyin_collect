"""Tests for bulk-retry endpoint (POST /api/jobs/retry-failed)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


def _setup_db(tmp_path: Path):
    """Return (db_path, database module)."""
    from backend import database

    db = tmp_path / "t.db"
    database.init_db(db)
    return db, database


def _create_failed_download_job(db, bookmark_id: int, share: str | None = None) -> str:
    import uuid

    from backend import database

    if share is None:
        share = f"https://www.douyin.com/video/{bookmark_id}"
    # 先创建 bookmark
    if database.get_bookmark(db, bookmark_id) is None:
        database.create_bookmark(db, id=bookmark_id, type="video", share=share)
    # 创建 failed job
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid, "kind": "download", "bookmark_id": bookmark_id,
        "payload": json.dumps({"method": "tikhub"}),
        "status": "failed",
    })
    return jid


def test_bookmarks_with_failed_download_jobs_groups_by_bookmark(tmp_path):
    """多个 failed job 同一 bookmark_id 应合并成一行。"""
    db, database = _setup_db(tmp_path)
    _create_failed_download_job(db, bookmark_id=10)
    _create_failed_download_job(db, bookmark_id=10)
    _create_failed_download_job(db, bookmark_id=11)

    rows = database.bookmarks_with_failed_download_jobs(db)
    by_id = {r["bookmark_id"]: r for r in rows}
    assert 10 in by_id and 11 in by_id
    assert by_id[10]["failed_count"] == 2
    assert by_id[11]["failed_count"] == 1


def test_bookmarks_with_failed_download_jobs_excludes_done(tmp_path):
    """done 状态的 job 不应该被算作 failed。"""
    db, database = _setup_db(tmp_path)
    _create_failed_download_job(db, bookmark_id=10)
    # 第二个 bookmark 只 done
    if database.get_bookmark(db, 11) is None:
        database.create_bookmark(db, id=11, type="video", share="x")
    import uuid
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "download", "bookmark_id": 11,
        "payload": "{}", "status": "done",
    })

    rows = database.bookmarks_with_failed_download_jobs(db)
    ids = {r["bookmark_id"] for r in rows}
    assert ids == {10}


def test_bookmarks_with_failed_download_jobs_excludes_other_kinds(tmp_path):
    """非 download 的 failed job 不应该被算。"""
    db, database = _setup_db(tmp_path)
    _create_failed_download_job(db, bookmark_id=10)
    # fetch_meta 失败
    if database.get_bookmark(db, 11) is None:
        database.create_bookmark(db, id=11, type="link", url="x")
    import uuid
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "fetch_meta", "bookmark_id": 11,
        "payload": "{}", "status": "failed",
    })

    rows = database.bookmarks_with_failed_download_jobs(db)
    ids = {r["bookmark_id"] for r in rows}
    assert 10 in ids and 11 not in ids


def test_bookmarks_with_active_download_job_returns_running_pending(tmp_path):
    """running / pending 状态的 download job 对应的 bookmark 应在 active 集合。"""
    db, database = _setup_db(tmp_path)
    import uuid
    # failed 不算
    _create_failed_download_job(db, bookmark_id=10)
    # running + pending + done
    if database.get_bookmark(db, 11) is None:
        database.create_bookmark(db, id=11, type="video", share="x")
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "download", "bookmark_id": 11,
        "payload": "{}", "status": "running",
    })
    if database.get_bookmark(db, 12) is None:
        database.create_bookmark(db, id=12, type="video", share="x")
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "download", "bookmark_id": 12,
        "payload": "{}", "status": "pending",
    })
    if database.get_bookmark(db, 13) is None:
        database.create_bookmark(db, id=13, type="video", share="x")
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "download", "bookmark_id": 13,
        "payload": "{}", "status": "done",
    })

    active = database.bookmarks_with_active_download_job(db)
    assert 11 in active
    assert 12 in active
    assert 13 not in active
    assert 10 not in active  # failed 不算 active


# ────────────────────────── 路由测试 ──────────────────────────


def test_bulk_retry_endpoint_creates_jobs_per_bookmark(tmp_path, monkeypatch):
    """POST /api/jobs/retry-failed 给每个 failed bookmark 创建一条新 job。"""
    from backend import database
    from backend import jobs as jobs_mod
    from backend.routers import jobs as jobs_router

    db, _ = _setup_db(tmp_path)
    _create_failed_download_job(db, bookmark_id=10)
    _create_failed_download_job(db, bookmark_id=11)

    monkeypatch.setattr(jobs_router, "DB_PATH", db)

    # 拦截 process_video_download，避免真正启动线程跑下载
    captured: list[dict] = []

    def fake_process_video_download(db_path, dl_dir, _job, bid, share, method, _api_key):
        captured.append({
            "bookmark_id": bid, "share": share, "method": method,
        })

    monkeypatch.setattr(jobs_mod, "process_video_download", fake_process_video_download)

    # 调路由（同步版）
    result = jobs_router.retry_all_failed_downloads(_user={"id": 1})

    assert result["created"] == 2
    assert sorted(result["bookmark_ids"]) == [10, 11]
    # 验证 capture：两个书签都被传 jiji262 + 正确 share
    assert len(captured) == 2
    assert all(c["method"] == "jiji262" for c in captured)
    # 验证 DB 里新增了两条 pending job
    pending = database.list_jobs(db, kind="download", status="pending")
    assert len(pending) == 2
    # payload 应包含 bulk_retry=True
    assert all(json.loads(p["payload"]).get("bulk_retry") is True for p in pending)


def test_bulk_retry_skips_active_bookmarks(tmp_path, monkeypatch):
    """已有 running/pending download job 的书签应被跳过。"""
    from backend import database
    from backend import jobs as jobs_mod
    from backend.routers import jobs as jobs_router

    db, _ = _setup_db(tmp_path)
    _create_failed_download_job(db, bookmark_id=10)  # failed
    _create_failed_download_job(db, bookmark_id=11)  # failed
    # bookmark 11 也放一条 running job
    database.create_job(db, {
        "id": "abc123456789", "kind": "download", "bookmark_id": 11,
        "payload": "{}", "status": "running",
    })

    monkeypatch.setattr(jobs_router, "DB_PATH", db)

    captured: list[dict] = []

    def fake_process(*args, **kwargs):
        captured.append(args)

    monkeypatch.setattr(jobs_mod, "process_video_download", fake_process)

    result = jobs_router.retry_all_failed_downloads(_user={"id": 1})
    assert result["created"] == 1
    assert result["bookmark_ids"] == [10]
    assert result["skipped_active"] == 1


def test_bulk_retry_skips_deleted_bookmarks(tmp_path, monkeypatch):
    """bookmark 已被删的 failed job → skipped_missing。"""
    from backend import database
    from backend import jobs as jobs_mod
    from backend.routers import jobs as jobs_router

    db, _ = _setup_db(tmp_path)
    # 创建 job 但随后把 bookmark 删了
    _create_failed_download_job(db, bookmark_id=20)
    database.delete_bookmark(db, 20)

    monkeypatch.setattr(jobs_router, "DB_PATH", db)
    monkeypatch.setattr(jobs_mod, "process_video_download", lambda *a, **k: None)

    result = jobs_router.retry_all_failed_downloads(_user={"id": 1})
    assert result["created"] == 0
    assert result["skipped_missing"] == 1


def test_bulk_retry_empty_when_no_failures(tmp_path):
    """没有 failed job 时直接返回 0/0/0。"""
    from backend.routers import jobs as jobs_router

    db, _ = _setup_db(tmp_path)
    jobs_router.DB_PATH = db

    result = jobs_router.retry_all_failed_downloads(_user={"id": 1})
    assert result["created"] == 0
    assert result["bookmark_ids"] == []
    assert result["skipped_active"] == 0
    assert result["skipped_missing"] == 0


def test_bulk_retry_dedupes_multiple_failures_per_bookmark(tmp_path, monkeypatch):
    """同 bookmark 有 3 个 failed job → 只创建 1 个 retry job。"""
    from backend import jobs as jobs_mod
    from backend.routers import jobs as jobs_router

    db, _ = _setup_db(tmp_path)
    _create_failed_download_job(db, bookmark_id=99)
    _create_failed_download_job(db, bookmark_id=99)
    _create_failed_download_job(db, bookmark_id=99)

    jobs_router.DB_PATH = db
    calls = []

    def fake(*a, **k):
        calls.append(a)

    monkeypatch.setattr(jobs_mod, "process_video_download", fake)

    result = jobs_router.retry_all_failed_downloads(_user={"id": 1})
    assert result["created"] == 1
    assert result["bookmark_ids"] == [99]
    assert len(calls) == 1


# ────────────────────────── 前端依赖检查 ──────────────────────────


def test_api_exposes_retryAllFailedDownloads():
    """api.js 里要导出 retryAllFailedDownloads，供 BookmarkDetail 使用。"""
    src = (ROOT / "web" / "frontend" / "src" / "api.js").read_text()
    assert "retryAllFailedDownloads" in src, \
        "api.js 里找不到 retryAllFailedDownloads（BookmarkDetail 详情页一键重试按钮依赖）"
    assert "retry-failed" in src, \
        "api.js 里未指向 /api/jobs/retry-failed"


def test_bookmark_detail_has_bulk_retry_button():
    """BookmarkDetail.jsx 详情页要有「一键重试所有失败」按钮。"""
    src = (ROOT / "web" / "frontend" / "src" / "components" / "BookmarkDetail.jsx").read_text()
    assert "retryAllFailedDownloads" in src, \
        "BookmarkDetail.jsx 没调 api.retryAllFailedDownloads"
    assert "bulk-retry" in src, \
        "BookmarkDetail.jsx 没加 .bulk-retry 按钮 class"
    assert "bulkRetrying" in src, \
        "BookmarkDetail.jsx 缺少 bulkRetrying state 防重复点击"


def test_css_has_bulk_retry_styling():
    """App.css 里要有 .btn.bulk-retry 样式（详情页用 .btn 不是 .monitor-chip）。"""
    src = (ROOT / "web" / "frontend" / "src" / "App.css").read_text()
    assert ".btn.bulk-retry" in src, "App.css 缺少 .btn.bulk-retry 样式"
