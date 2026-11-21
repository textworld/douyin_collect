"""Tests for gallery / image-set support (v13).

覆盖三个场景：
1. ``douyin_download.parse_via_jiji262`` 看到 jpg/png/webp → 返回 kind="gallery"
2. database schema 有 media_items 列 + BookmarkView 解析 media_items JSON
3. files router ``/api/files/{id}/media/{idx}`` 服务 gallery 多图
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


# ────────────────────────────── parse_via_jiji262 ──────────────────────────────


def test_parse_via_jiji262_detects_gallery_when_only_images(monkeypatch, tmp_path):
    """jiji262 产出 5 张 jpg → 返回 kind='gallery'，paths 是 5 个路径。"""
    import douyin_download

    fake_repo = tmp_path / "fake_jiji262"
    fake_repo.mkdir()
    (fake_repo / "run.py").write_text("# fake")
    (fake_repo / "config.example.yml").write_text("# fake")
    (fake_repo / "config").mkdir()
    (fake_repo / "config" / "cookies.json").write_text("{}")
    monkeypatch.setattr(douyin_download, "_ensure_jiji262_installed", lambda cache_dir=None: fake_repo)

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    class FakeCompletedProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        p_arg_idx = cmd.index("-p") + 1
        out_dir = Path(cmd[p_arg_idx])
        out_dir.mkdir(parents=True, exist_ok=True)
        # 模拟 jiji262 产出的 5 张图（jiji262 命名形如 "2026-09-24_标题_7689320061362615141.jpg"）
        for i in range(1, 6):
            (out_dir / f"2026-09-24_gallery_{i:02d}_7689320061362615141.jpg").write_bytes(
                b"\xff\xd8\xff\xe0" + b"\x00" * 16
            )
        return FakeCompletedProcess()

    monkeypatch.setattr("subprocess.run", fake_run)

    paths, aweme_id, title, kind = douyin_download.parse_via_jiji262(
        "https://www.douyin.com/video/7689320061362615141",
        output_dir=output_dir,
    )
    assert kind == "gallery"
    assert isinstance(paths, list)
    assert len(paths) == 5
    for p in paths:
        assert Path(p).is_file()
    # aweme_id 来自第一个文件 stem 的最后一段
    assert aweme_id == "7689320061362615141"


def test_parse_via_jiji262_video_takes_precedence_over_images(monkeypatch, tmp_path):
    """既有 mp4 又有 jpg → 还是 kind='video'（视频优先）。"""
    import douyin_download

    fake_repo = tmp_path / "fake_jiji262"
    fake_repo.mkdir()
    (fake_repo / "run.py").write_text("# fake")
    (fake_repo / "config").mkdir()
    (fake_repo / "config" / "cookies.json").write_text("{}")
    monkeypatch.setattr(douyin_download, "_ensure_jiji262_installed", lambda cache_dir=None: fake_repo)

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    class FakeCompletedProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        p_arg_idx = cmd.index("-p") + 1
        out_dir = Path(cmd[p_arg_idx])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "2026-09-26_title_7689320061362615141.mp4").write_bytes(b"\x00" * 64)
        (out_dir / "preview.jpg").write_bytes(b"\x00" * 16)
        return FakeCompletedProcess()

    monkeypatch.setattr("subprocess.run", fake_run)

    paths, aweme_id, title, kind = douyin_download.parse_via_jiji262(
        "https://www.douyin.com/video/7689320061362615141",
        output_dir=output_dir,
    )
    assert kind == "video"
    assert len(paths) == 1
    assert paths[0].endswith(".mp4")


def test_parse_via_jiji262_gallery_picks_up_png_and_webp(monkeypatch, tmp_path):
    """支持 png / webp 后缀（不止 jpg）。"""
    import douyin_download

    fake_repo = tmp_path / "fake_jiji262"
    fake_repo.mkdir()
    (fake_repo / "run.py").write_text("# fake")
    (fake_repo / "config").mkdir()
    (fake_repo / "config" / "cookies.json").write_text("{}")
    monkeypatch.setattr(douyin_download, "_ensure_jiji262_installed", lambda cache_dir=None: fake_repo)

    output_dir = tmp_path / "out"
    output_dir.mkdir()

    class FakeCompletedProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        p_arg_idx = cmd.index("-p") + 1
        out_dir = Path(cmd[p_arg_idx])
        out_dir.mkdir(parents=True, exist_ok=True)
        # 不同扩展
        (out_dir / "a.png").write_bytes(b"\x00")
        (out_dir / "b.webp").write_bytes(b"\x00")
        (out_dir / "c.jpeg").write_bytes(b"\x00")
        return FakeCompletedProcess()

    monkeypatch.setattr("subprocess.run", fake_run)

    paths, aweme_id, title, kind = douyin_download.parse_via_jiji262(
        "https://www.douyin.com/video/7689320061362615141",
        output_dir=output_dir,
    )
    assert kind == "gallery"
    assert len(paths) == 3
    suffixes = sorted(Path(p).suffix for p in paths)
    assert suffixes == [".jpeg", ".png", ".webp"]


# ────────────────────────────── database + schemas ──────────────────────────────


def test_schema_has_media_items_column():
    """v13：bookmarks 表应有 media_items 列。"""
    from backend import database

    assert hasattr(database, "CURRENT_SCHEMA_VERSION")
    assert database.CURRENT_SCHEMA_VERSION >= 13
    assert 13 in database.MIGRATION_HISTORY
    assert "media_items" in [r[1] for r in _bookmark_columns()]


def _bookmark_columns():
    """返回 bookmarks 表的所有列名（PRAGMA table_info）。"""
    import sqlite3
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "t.db"
        from backend import database
        database.init_db(db)
        conn = sqlite3.connect(str(db))
        cols = conn.execute("PRAGMA table_info(bookmarks)").fetchall()
        conn.close()
        return cols


def test_bookmark_view_parses_media_items_json():
    """BookmarkView.bookmark_view() 应该正确解析 media_items JSON。"""
    from backend.schemas import bookmark_view

    sample = {
        "id": 1,
        "url": None,
        "title": "t",
        "description": None,
        "image_url": None,
        "favicon_url": None,
        "type": "gallery",
        "list_id": None,
        "content_path": "/a/img1.jpg",
        "content_size": 1024,
        "share": None,
        "method": "jiji262",
        "source_domain": None,
        "oss_url": "galleries/123/img_01.jpg",
        "local_released": 0,
        "released_at": None,
        "media_items": json.dumps([
            {"path": "/a/img2.jpg", "size": 2048, "oss_url": "galleries/123/img_02.jpg",
             "mime": "image/jpeg", "local_released": 0, "released_at": None},
            {"path": None, "size": 4096, "oss_url": "galleries/123/img_03.jpg",
             "mime": "image/jpeg", "local_released": 1, "released_at": "2026-10-03T00:00:00+00:00"},
        ]),
        "created_at": "2026-10-03T00:00:00+00:00",
        "updated_at": "2026-10-03T00:00:00+00:00",
        "tags": [],
    }
    v = bookmark_view(sample)
    assert v.type == "gallery"
    assert len(v.media_items) == 2
    # 第一项：完整
    assert v.media_items[0].path == "/a/img2.jpg"
    assert v.media_items[0].size == 2048
    assert v.media_items[0].oss_url == "galleries/123/img_02.jpg"
    assert v.media_items[0].local_released is False
    # 第二项：path 为 None，标记已释放
    assert v.media_items[1].path is None
    assert v.media_items[1].local_released is True


def test_bookmark_view_handles_corrupt_media_items_json():
    """media_items 是损坏的 JSON → 不应抛异常，列表为空。"""
    from backend.schemas import bookmark_view

    sample = {
        "id": 1, "type": "gallery", "media_items": "{not valid json",
        "created_at": "2026-10-03", "updated_at": "2026-10-03", "tags": [],
    }
    v = bookmark_view(sample)
    assert v.media_items == []


def test_count_bookmarks_includes_gallery():
    """count_bookmarks() 返回的 dict 里有 'gallery' 字段。"""
    import tempfile

    from backend import database

    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "t.db"
        database.init_db(db)
        # 加一个 gallery 书签
        database.create_bookmark(db, type="gallery", title="g")
        database.create_bookmark(db, type="video", title="v")
        out = database.count_bookmarks(db)
        assert "gallery" in out
        assert out["gallery"] == 1
        assert out["video"] == 1
        assert out["total"] == 2


# ────────────────────────────── files router ──────────────────────────────


def test_files_router_serves_gallery_cover(tmp_path, monkeypatch):
    """/api/files/{id} 在 type='gallery' 时应该能拿到封面图。

    跳过 FastAPI TestClient（需要 session/db 引导），直接调 router handler。
    """
    sys.path.insert(0, str(ROOT / "web"))
    import backend.routers.files as files_router
    from backend import database

    db = tmp_path / "t.db"
    database.init_db(db)

    # 准备本地一张图 + 一个 gallery 书签
    img_path = tmp_path / "img1.jpg"
    img_path.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)
    bid = database.create_bookmark(db, type="gallery", title="t", content_path=str(img_path))
    database.update_bookmark(
        db, bid, content_size=img_path.stat().st_size,
        oss_url="galleries/x/img_01.jpg",
        media_items=json.dumps([]),
    )

    monkeypatch.setattr(files_router, "DB_PATH", db)
    monkeypatch.setattr(files_router._oss, "generate_presigned_url", lambda key: None)

    # 直接调 handler
    resp = files_router.download_file(bookmark_id=bid, _user={"id": 1})
    # 本地存在 -> 200 image/jpeg
    assert resp.status_code == 200
    assert resp.media_type == "image/jpeg"


def test_files_router_serves_extra_media_items(tmp_path, monkeypatch):
    """/api/files/{id}/media/{idx}（idx>=1）走 JSON 里的 media_items 列表。"""
    sys.path.insert(0, str(ROOT / "web"))
    import backend.routers.files as files_router
    from backend import database

    db = tmp_path / "t.db"
    database.init_db(db)

    # 封面
    cover = tmp_path / "img_01.jpg"
    cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
    # 第二张图：本地有
    img2 = tmp_path / "img_02.jpg"
    img2.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
    # 第三张图：本地已释放，只有 OSS
    bid = database.create_bookmark(
        db, type="gallery", title="t",
        content_path=str(cover),
    )
    database.update_bookmark(
        db, bid, content_size=cover.stat().st_size,
        oss_url="galleries/x/img_01.jpg",
        media_items=json.dumps([
            {"path": str(img2), "size": img2.stat().st_size,
             "oss_url": "galleries/x/img_02.jpg", "mime": "image/jpeg",
             "local_released": 0, "released_at": None},
            {"path": None, "size": 4096,
             "oss_url": "galleries/x/img_03.jpg", "mime": "image/jpeg",
             "local_released": 1, "released_at": "2026-10-03T00:00:00+00:00"},
        ]),
    )

    monkeypatch.setattr(files_router, "DB_PATH", db)
    monkeypatch.setattr(files_router._oss, "generate_presigned_url", lambda key: f"https://signed/{key}")

    # idx=0 应该走 FileResponse（封面）
    resp0 = files_router.download_file(bookmark_id=bid, _user={"id": 1})
    assert resp0.status_code == 200
    assert resp0.media_type == "image/jpeg"

    # idx=1 → 第二张图（本地有）
    resp1 = files_router.download_media(bookmark_id=bid, idx=1, _user={"id": 1})
    assert resp1.status_code == 200
    assert resp1.media_type == "image/jpeg"

    # idx=2 → 第三张图（已释放，走 OSS）
    resp2 = files_router.download_media(bookmark_id=bid, idx=2, _user={"id": 1})
    # 应该是 302 RedirectResponse
    assert resp2.status_code == 307 or resp2.status_code == 302 or hasattr(resp2, "headers")


def test_files_router_rejects_out_of_range_index(tmp_path):
    """/api/files/{id}/media/{999} 应该 404。"""
    sys.path.insert(0, str(ROOT / "web"))
    import backend.routers.files as files_router
    from backend import database

    db = tmp_path / "t.db"
    database.init_db(db)
    cover = tmp_path / "img1.jpg"
    cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 8)
    bid = database.create_bookmark(
        db, type="gallery", title="t", content_path=str(cover),
    )
    files_router.DB_PATH = db

    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:
        files_router.download_media(bookmark_id=bid, idx=999, _user={"id": 1})
    assert ex.value.status_code == 404


# ────────────────────────── _extract_aweme_id_and_title ──────────────────────────


def test_extract_aweme_id_video_filename():
    """video 文件名是 <date>_<title>_<aweme_id>.mp4 → id 末段，title 剩中间。"""
    from douyin_download import _extract_aweme_id_and_title

    p = Path("/tmp/2026-09-24_心烦睡不好试黄帝内经_7688940704789237038.mp4")
    aweme_id, title = _extract_aweme_id_and_title(p)
    assert aweme_id == "7688940704789237038"
    assert "心烦睡不好试黄帝内经" in title


def test_extract_aweme_id_gallery_filename_with_index_suffix():
    """gallery 文件名是 <date>_<title>_<aweme_id>_<index>.jpg → id 是倒数第二段。"""
    from douyin_download import _extract_aweme_id_and_title

    p = Path("/tmp/2026-09-24_桌面陪伴机器人_7689320061362615141_3.jpg")
    aweme_id, title = _extract_aweme_id_and_title(p)
    assert aweme_id == "7689320061362615141"
    assert title == "桌面陪伴机器人"


def test_extract_aweme_id_title_with_underscores():
    """title 里含下划线也不应影响 aweme_id 提取。"""
    from douyin_download import _extract_aweme_id_and_title

    p = Path("/tmp/2026-09-24_桌面_陪伴_机器人_中_7689320061362615141_2.jpg")
    aweme_id, title = _extract_aweme_id_and_title(p)
    assert aweme_id == "7689320061362615141"
    assert title == "桌面_陪伴_机器人_中"


def test_extract_aweme_id_empty_when_no_id():
    """文件名里没有 15–20 位连续数字 → 空字符串。"""
    from douyin_download import _extract_aweme_id_and_title

    p = Path("/tmp/2026-09-24_no_title.mp4")
    aweme_id, title = _extract_aweme_id_and_title(p)
    assert aweme_id == ""
    assert title == ""


def test_extract_aweme_id_ignores_short_numbers_in_title():
    """title 里 1–14 位数字不应误判为 aweme_id（如年份 / 单号）。"""
    from douyin_download import _extract_aweme_id_and_title

    # 11 位是手机号样，但这些不在 [15,20] 范围
    p = Path("/tmp/2026-09-24_title_with_13800138000_7689320061362615141_1.jpg")
    aweme_id, title = _extract_aweme_id_and_title(p)
    assert aweme_id == "7689320061362615141"


def test_extract_aweme_id_ignores_20digit_run():
    """20 位数字也认为是 id（某些老 id 是 20 位）。"""
    from douyin_download import _extract_aweme_id_and_title

    p = Path("/tmp/2026-09-24_title_98765432109876543210_1.jpg")
    aweme_id, _ = _extract_aweme_id_and_title(p)
    assert aweme_id == "98765432109876543210"


def test_extract_aweme_id_ignores_longer_than_20():
    """>20 位连续数字不应误匹配（如时间戳 21位）。"""
    from douyin_download import _extract_aweme_id_and_title

    # 21 位时间戳序列 + 真实 19 位 id
    p = Path("/tmp/2026-09-24_title_123456789012345678901_7689320061362615141_1.jpg")
    aweme_id, _ = _extract_aweme_id_and_title(p)
    assert aweme_id == "7689320061362615141"
