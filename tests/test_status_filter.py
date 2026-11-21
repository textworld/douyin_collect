"""Tests for download-status filter (sidebar filter + /api/bookmarks?status=)."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


def _setup_db(tmp_path: Path):
    from backend import database

    db = tmp_path / "t.db"
    database.init_db(db)
    return db, database


def _create_video_bookmark(db, bookmark_id, *, oss_url=None, content_path=None,
                            local_released=False, status=None):
    """Create a video bookmark + optional download job."""
    from backend import database

    if database.get_bookmark(db, bookmark_id) is None:
        database.create_bookmark(db, id=bookmark_id, type="video",
                                  share=f"https://www.douyin.com/video/{bookmark_id}",
                                  oss_url=oss_url, content_path=content_path,
                                  local_released=local_released)
    else:
        # update existing
        with database.conn_ctx(db) as conn:
            conn.execute(
                "UPDATE bookmarks SET oss_url=?, content_path=?, local_released=? WHERE id=?",
                (oss_url, content_path, local_released, bookmark_id),
            )
    if status:
        database.create_job(db, {
            "id": uuid.uuid4().hex[:12], "kind": "download", "bookmark_id": bookmark_id,
            "payload": "{}", "status": status,
        })


# ─── 数据库层 ────────────────────────────────


def test_count_status_breakdown_groups_by_state(tmp_path):
    """每个状态的书签应被分到正确的 bucket。

    新语义：cloud 仅看 oss_url；local 仅 content_path 无 oss_url；其余看 job。
    """
    db, database = _setup_db(tmp_path)
    _create_video_bookmark(db, 1, oss_url="videos/1.mp4", local_released=True)   # cloud
    _create_video_bookmark(db, 2, oss_url="videos/2.mp4", local_released=False)  # cloud（oss 有就是 cloud）
    _create_video_bookmark(db, 3, content_path="/tmp/3.mp4", local_released=False)  # local
    _create_video_bookmark(db, 4, status="running")                              # downloading
    _create_video_bookmark(db, 5, status="failed")                               # failed
    _create_video_bookmark(db, 6)                                                # pending
    # 非视频
    if database.get_bookmark(db, 99) is None:
        database.create_bookmark(db, id=99, type="link", url="https://example.com")

    r = database.count_status_breakdown(db, type="video")
    assert r["cloud"] == 2, f"cloud 应为 2（两个都有 oss_url），实际 {r['cloud']}"
    assert r["local"] == 1, f"local 应为 1（仅 content_path），实际 {r['local']}"
    assert r["downloading"] == 1, f"downloading 应为 1，实际 {r['downloading']}"
    assert r["failed"] == 1, f"failed 应为 1，实际 {r['failed']}"
    assert r["pending"] == 1, f"pending 应为 1，实际 {r['pending']}"
    assert r["media_total"] == 6
    assert r["total"] == 6


def test_count_status_breakdown_failed_does_not_override_cloud(tmp_path):
    """已有 oss_url 的书签即使最近失败，仍归为 cloud（不归 failed）。"""
    db, database = _setup_db(tmp_path)
    _create_video_bookmark(db, 1, oss_url="videos/1.mp4", local_released=False, status="failed")

    r = database.count_status_breakdown(db, type="video")
    assert r["cloud"] == 1, f"cloud 应为 1，实际 {r['cloud']}"
    assert r["failed"] == 0, f"failed 应为 0（已有 oss_url），实际 {r['failed']}"


def test_latest_download_job_status_picks_newest(tmp_path):
    """同 bookmark 多条 job，应只返回最新那条的 status。"""
    db, database = _setup_db(tmp_path)
    _create_video_bookmark(db, 1)
    # 添加两条 job：先 failed 后 running
    # 先后插入两条 job（最新一条 status='running'）
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "download", "bookmark_id": 1,
        "payload": "{}", "status": "failed",
    })
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "download", "bookmark_id": 1,
        "payload": "{}", "status": "running",
    })
    # ROWID 单调递增，是最可靠的新旧判断
    # created_at 在同一秒插入会相同
    latest = database.latest_download_job_status(db, [1])
    assert latest == {1: "running"}, f"应返回最新一条 running，实际 {latest}"


def test_latest_download_job_status_excludes_other_kinds(tmp_path):
    """fetch_meta job 不应被算为 download job。"""
    db, database = _setup_db(tmp_path)
    _create_video_bookmark(db, 1)
    database.create_job(db, {
        "id": uuid.uuid4().hex[:12], "kind": "fetch_meta", "bookmark_id": 1,
        "payload": "{}", "status": "running",
    })
    latest = database.latest_download_job_status(db, [1])
    assert latest == {}, "fetch_meta 不应被算为 download job"


def test_count_status_breakdown_empty_db(tmp_path):
    db, database = _setup_db(tmp_path)
    r = database.count_status_breakdown(db, type="video")
    assert r == {
        "cloud": 0, "local": 0, "downloading": 0, "failed": 0, "pending": 0,
        "media_total": 0, "total": 0,
    }


# ─── 路由层 ────────────────────────────────


def test_status_counts_endpoint_returns_breakdown(tmp_path, monkeypatch):
    """GET /api/bookmarks/status-counts?type=video 应返回各状态计数。"""
    from backend import database
    from backend.routers import bookmarks as bm_router

    db, _ = _setup_db(tmp_path)
    _create_video_bookmark(db, 1, oss_url="v/1.mp4", local_released=True)
    _create_video_bookmark(db, 2, status="failed")

    bm_router.DB_PATH = db
    r = bm_router.status_counts(type="video", _user={"id": 1})
    assert r["cloud"] == 1
    assert r["failed"] == 1


def test_list_bookmarks_filters_by_status_param(tmp_path, monkeypatch):
    """GET /api/bookmarks?type=video&status=failed 应只返回 failed 书签。"""
    from backend import database
    from backend.routers import bookmarks as bm_router

    db, _ = _setup_db(tmp_path)
    _create_video_bookmark(db, 1, oss_url="v/1.mp4", local_released=True)  # cloud
    _create_video_bookmark(db, 2, status="failed")                          # failed
    _create_video_bookmark(db, 3, status="running")                         # downloading
    _create_video_bookmark(db, 4, content_path="/tmp/4.mp4")                # local
    _create_video_bookmark(db, 5)                                           # pending

    bm_router.DB_PATH = db

    # status=failed
    rows = bm_router.list_bookmarks_endpoint(type="video", status="failed", limit=100, offset=0, _user={"id": 1})
    ids = {r.id for r in rows}
    assert ids == {2}, f"failed 应只含 2，实际 {ids}"

    # status=cloud（仅看 oss_url，与 local_released 无关）
    rows = bm_router.list_bookmarks_endpoint(type="video", status="cloud", limit=100, offset=0, _user={"id": 1})
    ids = {r.id for r in rows}
    assert ids == {1}, f"cloud 应只含 1，实际 {ids}"

    # status=downloading
    rows = bm_router.list_bookmarks_endpoint(type="video", status="downloading", limit=100, offset=0, _user={"id": 1})
    ids = {r.id for r in rows}
    assert ids == {3}, f"downloading 应只含 3，实际 {ids}"

    # status=local（仅 content_path，无 oss_url）
    rows = bm_router.list_bookmarks_endpoint(type="video", status="local", limit=100, offset=0, _user={"id": 1})
    ids = {r.id for r in rows}
    assert ids == {4}, f"local 应只含 4，实际 {ids}"

    # status=pending
    rows = bm_router.list_bookmarks_endpoint(type="video", status="pending", limit=100, offset=0, _user={"id": 1})
    ids = {r.id for r in rows}
    assert ids == {5}, f"pending 应只含 5，实际 {ids}"


def test_list_bookmarks_status_failed_does_not_match_cloud_bookmark(tmp_path):
    """已有 oss_url 的书签不应被 status=failed 过滤命中。"""
    from backend.routers import bookmarks as bm_router

    db, _ = _setup_db(tmp_path)
    _create_video_bookmark(db, 1, oss_url="v/1.mp4", local_released=True, status="failed")

    bm_router.DB_PATH = db
    rows = bm_router.list_bookmarks_endpoint(type="video", status="failed", limit=100, offset=0, _user={"id": 1})
    assert len(rows) == 0, "已有 cloud 文件的书签不应被 status=failed 命中"


def test_list_bookmarks_status_filter_skips_non_media(tmp_path):
    """status filter 只对 video/gallery 生效；link/note/image 一律排除。"""
    from backend import database
    from backend.routers import bookmarks as bm_router

    db, _ = _setup_db(tmp_path)
    _create_video_bookmark(db, 1, status="failed")
    database.create_bookmark(db, id=2, type="link", url="https://example.com")

    bm_router.DB_PATH = db
    rows = bm_router.list_bookmarks_endpoint(status="failed", limit=100, offset=0, _user={"id": 1})
    ids = {r.id for r in rows}
    # status 仅对视频/图集生效，link 直接被排除
    assert 1 in ids and 2 not in ids, f"link 应被排除，实际 {ids}"


# ─── 前端层（源码检查） ────────────────────────


def test_sidebar_renders_status_section_in_media_mode():
    src = (ROOT / "web" / "frontend" / "src" / "components" / "Sidebar.jsx").read_text()
    assert "下载状态" in src, "Sidebar 缺「下载状态」section 标题"
    assert "STATUS_ITEMS" in src, "Sidebar 缺 STATUS_ITEMS 定义"
    assert "inMediaType" in src, "Sidebar 缺 inMediaType 判定"
    for s in ("cloud", "local", "downloading", "failed", "pending"):
        assert s in src, f"Sidebar 缺 {s} 状态项"


def test_api_client_exposes_status_counts():
    src = (ROOT / "web" / "frontend" / "src" / "api.js").read_text()
    assert "statusCounts" in src, "api.js 缺 statusCounts 方法"
    assert "/api/bookmarks/status-counts" in src, "api.js 缺 /status-counts 端点"


def test_homepage_passes_status_to_list_endpoint():
    src = (ROOT / "web" / "frontend" / "src" / "pages/HomePage.jsx").read_text()
    # status 参数应被加到 listBookmarks 请求
    assert "current.status" in src, "HomePage 没读 current.status"
    assert "params.status = current.status" in src, "HomePage 没把 status 传给 API"


def test_sidebar_context_exposes_status_counts():
    src = (ROOT / "web" / "frontend" / "src" / "contexts/SidebarContext.jsx").read_text()
    assert "statusCounts" in src, "SidebarContext 缺 statusCounts state"
    assert "refreshStatusCounts" in src, "SidebarContext 缺 refreshStatusCounts"
    assert "statusCountsType" in src, "SidebarContext 缺 statusCountsType 追踪"
