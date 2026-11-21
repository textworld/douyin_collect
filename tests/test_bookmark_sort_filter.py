"""书签列表的排序与筛选测试。

覆盖：
  - 排序：created_desc/created_asc/updated_desc/updated_asc/title_asc/title_desc/size_desc/size_asc
  - 筛选：status / storage / method / source_domain / date_from-date_to / size 区间 / type 多选
  - count 接口与 list 的筛选条件一致
  - facets 接口返回可选项
  - 非法 sort / status 在 API 层被拒（422）
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def bm_db(tmp_path):
    """造一批带各种特征的书签 + 下载 job。"""
    from backend import database

    db = tmp_path / "bm.db"
    database.init_db(db)
    now = database.now()

    def add(**kw):
        row = {
            "url": kw.pop("url", "https://www.douyin.com/video/1"),
            "title": kw.pop("title", "t"),
            "description": None,
            "image_url": None,
            "favicon_url": None,
            "type": kw.pop("type", "video"),
            "list_id": None,
            "content_path": kw.pop("content_path", None),
            "content_size": kw.pop("content_size", None),
            "share": None,
            "method": kw.pop("method", "jiji262"),
            "source_domain": kw.pop("source_domain", "douyin.com"),
            "oss_url": kw.pop("oss_url", None),
            "local_released": kw.pop("local_released", 0),
            "created_at": kw.pop("created_at", now),
            "updated_at": kw.pop("updated_at", now),
        }
        return database.create_bookmark(db, **row)

    ids = {
        "cloud": add(title="B-云端", oss_url="videos/1.mp4", content_size=1000, created_at="2026-01-01T00:00:00+00:00"),
        "local": add(title="A-本地", content_path="/tmp/a.mp4", content_size=2000, created_at="2026-02-01T00:00:00+00:00"),
        "pending": add(title="C-待下载", created_at="2026-03-01T00:00:00+00:00"),
        "failed": add(title="D-失败", created_at="2026-04-01T00:00:00+00:00"),
        "running": add(title="E-下载中", created_at="2026-05-01T00:00:00+00:00"),
        "link": add(title="F-链接", type="link", method=None, source_domain="example.com", created_at="2026-06-01T00:00:00+00:00"),
        "big": add(title="G-大文件", oss_url="videos/2.mp4", content_size=50 * 1024 * 1024, created_at="2026-07-01T00:00:00+00:00"),
    }
    # 下载 job：pending 失败 / running 进行中
    database.create_job(db, {
        "id": "j-failed", "kind": "download", "bookmark_id": ids["failed"],
        "payload": None, "status": "failed", "created_at": now, "updated_at": now,
    })
    database.create_job(db, {
        "id": "j-running", "kind": "download", "bookmark_id": ids["running"],
        "payload": None, "status": "running", "created_at": now, "updated_at": now,
    })
    return db, ids


# ─── 排序 ──────────────────────────────────────────────────


def test_sort_created_desc_default(bm_db):
    from backend import database

    db, ids = bm_db
    rows = database.list_bookmarks(db, limit=50)
    assert [r["id"] for r in rows][0] == ids["big"]  # 2026-07-01 最新


def test_sort_created_asc(bm_db):
    from backend import database

    db, ids = bm_db
    rows = database.list_bookmarks(db, sort="created_asc", limit=50)
    assert rows[0]["id"] == ids["cloud"]  # 2026-01-01 最早


def test_sort_title_asc_and_desc(bm_db):
    from backend import database

    db, _ = bm_db
    asc = [r["title"] for r in database.list_bookmarks(db, sort="title_asc", limit=50)]
    desc = [r["title"] for r in database.list_bookmarks(db, sort="title_desc", limit=50)]
    assert asc == sorted(asc)
    assert desc == sorted(desc, reverse=True)


def test_sort_size_desc_puts_null_last(bm_db):
    from backend import database

    db, _ = bm_db
    rows = database.list_bookmarks(db, sort="size_desc", limit=50)
    sizes = [r["content_size"] for r in rows]
    # 非空体积在前且降序；NULL 排最后
    non_null = [s for s in sizes if s is not None]
    assert non_null == sorted(non_null, reverse=True)
    assert sizes[len(non_null):] == [None] * (len(sizes) - len(non_null))


def test_sort_unknown_falls_back_to_default(bm_db):
    from backend import database

    db, _ = bm_db
    rows = database.list_bookmarks(db, sort="; DROP TABLE bookmarks; --", limit=50)
    assert len(rows) == 7  # 非法值回退到默认排序，不报错也不注入


# ─── 筛选 ──────────────────────────────────────────────────


def test_filter_status_cloud(bm_db):
    from backend import database

    db, ids = bm_db
    rows = database.list_bookmarks(db, status="cloud", limit=50)
    assert ids["cloud"] in [r["id"] for r in rows]
    assert ids["failed"] not in [r["id"] for r in rows]
    # 状态只对 video/gallery 生效，link 不参与
    assert ids["link"] not in [r["id"] for r in rows]


def test_filter_status_failed_and_running(bm_db):
    from backend import database

    db, ids = bm_db
    failed = [r["id"] for r in database.list_bookmarks(db, status="failed", limit=50)]
    assert failed == [ids["failed"]]
    running = [r["id"] for r in database.list_bookmarks(db, status="downloading", limit=50)]
    assert running == [ids["running"]]


def test_filter_storage(bm_db):
    from backend import database

    db, ids = bm_db
    cloud = {r["id"] for r in database.list_bookmarks(db, storage="cloud", limit=50)}
    local = {r["id"] for r in database.list_bookmarks(db, storage="local", limit=50)}
    none = {r["id"] for r in database.list_bookmarks(db, storage="none", limit=50)}
    assert ids["cloud"] in cloud
    assert ids["local"] in local
    assert ids["pending"] in none
    assert ids["failed"] in none
    assert not (cloud & local & none)


def test_filter_method_and_source_domain(bm_db):
    from backend import database

    db, _ = bm_db
    jiji = database.list_bookmarks(db, method="jiji262", limit=50)
    assert all(r["method"] == "jiji262" for r in jiji)
    assert len(jiji) == 6  # link 的 method 是 None
    src = database.list_bookmarks(db, source_domain="example.com", limit=50)
    assert [r["id"] for r in src] and all(r["source_domain"] == "example.com" for r in src)


def test_filter_date_range(bm_db):
    from backend import database

    db, _ = bm_db
    rows = database.list_bookmarks(db, date_from="2026-04-01", date_to="2026-06-01", limit=50)
    assert len(rows) == 3  # 04-01 / 05-01 / 06-01


def test_filter_size_range(bm_db):
    from backend import database

    db, _ = bm_db
    rows = database.list_bookmarks(db, size_min=10 * 1024 * 1024, limit=50)
    assert len(rows) == 1
    assert rows[0]["title"] == "G-大文件"


def test_filter_type_multi(bm_db):
    from backend import database

    db, ids = bm_db
    rows = database.list_bookmarks(db, type="video,link", limit=50)
    kinds = {r["type"] for r in rows}
    assert kinds == {"video", "link"}
    assert ids["link"] in [r["id"] for r in rows]


def test_filter_combined(bm_db):
    from backend import database

    db, ids = bm_db
    rows = database.list_bookmarks(db, status="cloud", storage="cloud", limit=50)
    assert ids["cloud"] in [r["id"] for r in rows]
    assert ids["big"] in [r["id"] for r in rows]
    assert ids["failed"] not in [r["id"] for r in rows]


# ─── count / facets ───────────────────────────────────────


def test_count_matches_filter(bm_db):
    from backend import database

    db, _ = bm_db
    assert database.count_bookmarks_filtered(db) == 7
    assert database.count_bookmarks_filtered(db, status="cloud") == 2
    assert database.count_bookmarks_filtered(db, type="link") == 1
    assert database.count_bookmarks_filtered(db, storage="none") == 3


def test_facets(bm_db):
    from backend import database

    db, _ = bm_db
    f = database.bookmark_facets(db)
    assert "douyin.com" in f["source_domains"]
    assert "jiji262" in f["methods"]
    assert set(f["types"]) == {"video", "link"}
    assert f["date_min"] == "2026-01-01"


def test_status_breakdown_respects_new_filters(bm_db):
    from backend import database

    db, _ = bm_db
    r = database.count_status_breakdown(db, source_domain="douyin.com")
    assert r["total"] == 6  # 排除 link
    r2 = database.count_status_breakdown(db, date_from="2026-06-01")
    assert r2["total"] == 2


# ─── API 层 ────────────────────────────────────────────────


@pytest.fixture
def client(bm_db, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import app as app_mod
    from backend import auth, database, deps
    from backend.routers import bookmarks as bookmarks_router

    db, _ = bm_db
    for mod in (deps, bookmarks_router, app_mod):
        monkeypatch.setattr(mod, "DB_PATH", db)
    uid = database.create_user(db, "tester", auth.hash_password("test123"))
    token = auth.make_token(user_id=uid)
    c = TestClient(app_mod.app)
    c.cookies.set(auth.COOKIE_NAME, token)
    return c


def test_api_sort_and_filter(client):
    r = client.get("/api/bookmarks?sort=title_asc&limit=50")
    assert r.status_code == 200
    titles = [b["title"] for b in r.json()]
    assert titles == sorted(titles)

    r = client.get("/api/bookmarks?status=cloud&limit=50")
    assert r.status_code == 200
    assert all(b["oss_url"] for b in r.json())

    r = client.get("/api/bookmarks?storage=none&limit=50")
    assert r.status_code == 200
    assert all(not b["oss_url"] for b in r.json())


def test_api_count_and_facets(client):
    r = client.get("/api/bookmarks/count")
    assert r.status_code == 200
    assert r.json()["total"] == 7

    r = client.get("/api/bookmarks/count?status=cloud")
    assert r.json()["total"] == 2

    r = client.get("/api/bookmarks/facets")
    assert r.status_code == 200
    body = r.json()
    assert "douyin.com" in body["source_domains"]
    assert body["date_min"] == "2026-01-01"


def test_api_rejects_invalid_sort_and_status(client):
    assert client.get("/api/bookmarks?sort=bogus").status_code == 422
    assert client.get("/api/bookmarks?status=bogus").status_code == 422
    assert client.get("/api/bookmarks?storage=bogus").status_code == 422
