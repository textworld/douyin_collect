"""书签统计（时长 / 体积 / 分布）测试。

覆盖：
  - schema 迁移：bookmarks.duration 列（v17）
  - 时长提取：抖音 / TikHub 各种结构的毫秒-秒换算
  - 统计聚合：总数 / 总时长 / 平均 / 中位 / 最长 / 分布 / 分组 / Top N
  - 统计接口 + 筛选条件一致性
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


# ─── 时长提取 ────────────────────────────────────────────


def test_extract_duration_from_aweme_structure():
    from backend import tikhub_client as tk

    # 抖音 aweme：video.duration 是毫秒
    assert tk.extract_duration_seconds({"video": {"duration": 149816}}) == 149
    # aweme 顶层 duration（毫秒）
    assert tk.extract_duration_seconds({"duration": 45000}) == 45
    # aweme_detail 包裹层
    assert tk.extract_duration_seconds({"aweme_detail": {"video": {"duration": 6000}}}) == 6
    # TikHub 单视频响应：data.aweme_detail
    assert tk.extract_duration_seconds(
        {"data": {"aweme_detail": {"video": {"duration": 554098}}}}
    ) == 554
    # music.duration 是秒（video.duration 为 0 时的兜底）
    assert tk.extract_duration_seconds({"video": {"duration": 0}, "music": {"duration": 136}}) == 136
    assert tk.extract_duration_seconds({"music": {"video_duration": 6000}}) == 6


def test_extract_duration_invalid_inputs():
    from backend import tikhub_client as tk

    assert tk.extract_duration_seconds({}) is None
    assert tk.extract_duration_seconds({"video": {"duration": 0}}) is None
    assert tk.extract_duration_seconds({"video": {"duration": "abc"}}) is None
    assert tk.extract_duration_seconds(None) is None
    assert tk.extract_duration_seconds("not a dict") is None


def test_extract_duration_keeps_long_videos():
    """33 分钟的视频（1980 秒）不能被误判成毫秒。"""
    from backend import tikhub_client as tk

    assert tk.extract_duration_seconds({"music": {"duration": 1980}}) == 1980
    assert tk.extract_duration_seconds({"video": {"duration": 1980000}}) == 1980


# ─── schema 迁移 ─────────────────────────────────────────


def test_schema_has_duration_column(tmp_path):
    from backend import database

    db = tmp_path / "s.db"
    database.init_db(db)
    with database.conn_ctx(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(bookmarks)")}
    assert "duration" in cols


def test_migration_adds_duration_to_old_db(tmp_path):
    """v16 老库（没有 duration 列）启动后应被补上，且 schema_version 升到 17。"""
    import sqlite3

    from backend import database

    db = tmp_path / "old.db"
    # 用真实 SCHEMA 去掉 duration 列，模拟 v16 的库
    old_schema = "\n".join(
        line for line in database.SCHEMA.splitlines() if "duration" not in line
    )
    conn = sqlite3.connect(db)
    conn.executescript(old_schema)
    conn.commit()
    conn.close()

    database.init_db(db)
    with database.conn_ctx(db) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(bookmarks)")}
        version = c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert "duration" in cols
    assert version == database.CURRENT_SCHEMA_VERSION


# ─── 统计聚合 ────────────────────────────────────────────


@pytest.fixture
def stat_db(tmp_path):
    from backend import database

    db = tmp_path / "stat.db"
    database.init_db(db)
    rows = [
        # title, type, duration, size, method, source, day
        ("视频A", "video", 60, 1000, "jiji262", "douyin.com", "2026-01-01"),
        ("视频B", "video", 300, 2000, "jiji262", "douyin.com", "2026-02-01"),
        ("视频C", "video", 3600, 3000, "tikhub", "douyin.com", "2026-03-01"),
        ("图集D", "gallery", 120, 4000, "jiji262", "douyin.com", "2026-04-01"),
        ("链接E", "link", None, None, None, "example.com", "2026-05-01"),
    ]
    for title, btype, dur, size, method, src, day in rows:
        database.create_bookmark(
            db,
            url=f"https://example.com/{title}",
            title=title,
            type=btype,
            duration=dur,
            content_size=size,
            method=method,
            source_domain=src,
            created_at=f"{day}T00:00:00+00:00",
            updated_at=f"{day}T00:00:00+00:00",
        )
    return db


def test_statistics_basics(stat_db):
    from backend import database

    st = database.bookmark_statistics(stat_db)
    assert st["counts"]["total"] == 5
    assert st["counts"]["video"] == 3
    assert st["counts"]["link"] == 1

    d = st["duration"]
    assert d["total"] == 60 + 300 + 3600 + 120  # 4080 秒
    assert d["known"] == 4
    assert d["unknown"] == 1
    assert d["max"] == 3600
    assert d["avg"] == 1020
    assert round(d["coverage"], 2) == 0.8


def test_statistics_size(stat_db):
    from backend import database

    st = database.bookmark_statistics(stat_db)
    assert st["size"]["total"] == 1000 + 2000 + 3000 + 4000
    assert st["size"]["known"] == 4


def test_statistics_buckets(stat_db):
    from backend import database

    buckets = {b["label"]: b["count"] for b in database.bookmark_statistics(stat_db)["buckets"]}
    # 时长分别是 60 / 120 / 300 / 3600
    assert buckets["< 1 分钟"] == 1     # 60
    assert buckets["1 – 5 分钟"] == 2   # 120, 300
    assert buckets["5 – 15 分钟"] == 0
    assert buckets["15 – 30 分钟"] == 0
    assert buckets["> 30 分钟"] == 1    # 3600


def test_statistics_groups_and_top(stat_db):
    from backend import database

    st = database.bookmark_statistics(stat_db)
    assert st["by_method"]["jiji262"]["count"] == 3
    assert st["by_method"]["jiji262"]["duration"] == 60 + 300 + 120
    assert "（未记录）" in st["by_method"]  # link 那条没有 method
    assert st["by_source"]["douyin.com"]["count"] == 4
    assert st["by_source"]["example.com"]["count"] == 1

    assert st["longest"][0]["title"] == "视频C"
    assert st["longest"][0]["duration"] == 3600


def test_statistics_respects_filters(stat_db):
    from backend import database

    st = database.bookmark_statistics(stat_db, type="video")
    assert st["counts"]["total"] == 3
    assert st["duration"]["total"] == 60 + 300 + 3600

    st2 = database.bookmark_statistics(stat_db, source_domain="example.com")
    assert st2["counts"]["total"] == 1

    st3 = database.bookmark_statistics(stat_db, date_from="2026-03-01")
    assert st3["counts"]["total"] == 3


def test_statistics_empty_db(tmp_path):
    from backend import database

    db = tmp_path / "empty.db"
    database.init_db(db)
    st = database.bookmark_statistics(db)
    assert st["counts"]["total"] == 0
    assert st["duration"]["total"] == 0
    assert st["duration"]["coverage"] == 0.0
    assert st["longest"] == []


# ─── API ─────────────────────────────────────────────────


@pytest.fixture
def client(stat_db, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import app as app_mod
    from backend import auth, database, deps
    from backend.routers import bookmarks as bookmarks_router

    for mod in (deps, bookmarks_router, app_mod):
        monkeypatch.setattr(mod, "DB_PATH", stat_db)
    uid = database.create_user(stat_db, "tester", auth.hash_password("test123"))
    token = auth.make_token(user_id=uid)
    c = TestClient(app_mod.app)
    c.cookies.set(auth.COOKIE_NAME, token)
    return c


def test_api_statistics(client):
    r = client.get("/api/bookmarks/statistics")
    assert r.status_code == 200
    body = r.json()
    assert body["counts"]["total"] == 5
    assert body["duration"]["total"] == 4080
    assert body["duration"]["known"] == 4
    assert len(body["buckets"]) == 5
    assert body["longest"][0]["title"] == "视频C"


def test_api_statistics_with_filter(client):
    r = client.get("/api/bookmarks/statistics?type=video")
    assert r.status_code == 200
    assert r.json()["counts"]["total"] == 3


def test_api_statistics_requires_auth(stat_db, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import app as app_mod
    from backend import deps
    from backend.routers import bookmarks as bookmarks_router

    for mod in (deps, bookmarks_router, app_mod):
        monkeypatch.setattr(mod, "DB_PATH", stat_db)
    c = TestClient(app_mod.app)
    assert c.get("/api/bookmarks/statistics").status_code == 401
