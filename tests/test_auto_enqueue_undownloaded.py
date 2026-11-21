"""Tests for `_enqueue_undownloaded_bookmarks` in app.py.

启动时检查未下载视频 bookmark，自动创建 download job。

覆盖：
  - 没有任何未下载 bookmark → 0 个 job
  - 有一个未下载 video → 创建 1 个 download job（payload 含 auto_resume: true）
  - 已有 pending / running job 的 bookmark 被跳过（不造重）
  - 没有 share 的 video 被跳过
  - batch_size 上限生效（一次性创建很多 job 也没问题）
  - non-video 类型的 bookmark 不被处理
  - 数据库函数 list_bookmarks_undownloaded 行为正确
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


# ─── 数据库层单元测试 ──────────────────────────────────────


def _setup_db(tmp_path: Path):
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)
    return db, database


def test_database_list_bookmarks_undownloaded_filters(tmp_path):
    db, database = _setup_db(tmp_path)

    # video 且 oss_url 空 → 应该返回
    database.create_bookmark(db, id=1, type="video",
                             share="https://v.douyin.com/a", oss_url=None)
    # video 且 oss_url 非空 → 不应该返回（已下载）
    database.create_bookmark(db, id=2, type="video",
                             share="https://v.douyin.com/b", oss_url="videos/2.mp4")
    # 非 video（article）即使 oss_url 空也不应该返回
    database.create_bookmark(db, id=3, type="article",
                             share="https://example.com/article", oss_url=None)
    # video 且 oss_url 空字符串 → 应该返回
    database.create_bookmark(db, id=4, type="video",
                             share="https://v.douyin.com/c", oss_url="")

    rows = database.list_bookmarks_undownloaded(db, limit=10)
    ids = {r["id"] for r in rows}
    assert ids == {1, 4}, f"expected {{1, 4}}, got {ids}"


def test_database_list_bookmarks_undownloaded_limit(tmp_path):
    db, database = _setup_db(tmp_path)
    for i in range(10):
        database.create_bookmark(db, id=i, type="video", share=f"https://v.douyin.com/{i}")
    rows = database.list_bookmarks_undownloaded(db, limit=3)
    assert len(rows) == 3
    # ORDER BY id DESC，所以是 9, 8, 7
    assert [r["id"] for r in rows] == [9, 8, 7]


def test_database_list_bookmarks_undownloaded_empty(tmp_path):
    db, database = _setup_db(tmp_path)
    assert database.list_bookmarks_undownloaded(db, limit=10) == []


def test_database_list_bookmarks_undownloaded_no_limit(tmp_path):
    """limit=0 或负数表示无限制，返回所有未下载的 bookmark。"""
    db, database = _setup_db(tmp_path)
    for i in range(50):
        database.create_bookmark(db, id=i, type="video", share=f"https://v.douyin.com/{i}")
    # 已下载的（不应返回）
    database.create_bookmark(db, id=100, type="video",
                             share="https://v.douyin.com/x", oss_url="videos/x.mp4")

    rows0 = database.list_bookmarks_undownloaded(db, limit=0)
    rows_neg = database.list_bookmarks_undownloaded(db, limit=-5)
    assert len(rows0) == 50
    assert len(rows_neg) == 50
    assert {r["id"] for r in rows0} == set(range(50))


# ─── app._enqueue_undownloaded_bookmarks 测试 ─────────────


@pytest.fixture
def patched_db(tmp_path):
    """monkeypatch app 模块里的 DB_PATH 指向临时数据库。"""
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)

    # app.py 模块顶部 `from .deps import DB_PATH`，所以 app 模块的 DB_PATH
    # 是闭包里的全局变量（实际上是模块级全局），覆盖它即可。
    from backend import app as app_mod
    monkey = pytest.MonkeyPatch()
    monkey.setattr(app_mod, "DB_PATH", db)

    yield db, database
    monkey.undo()


def test_auto_enqueue_no_undownloaded_videos(patched_db, capsys):
    """没有未下载视频时，函数只是打印一行，不会创建任何 job。"""
    db, database = patched_db
    database.create_bookmark(db, id=1, type="video", share="https://v.douyin.com/a", oss_url="videos/1.mp4")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)
    out = capsys.readouterr().out
    assert "auto-enqueue: 0 undownloaded video bookmarks" in out
    assert database.list_jobs(db, limit=10) == []


def test_auto_enqueue_creates_job_for_undownloaded_video(patched_db, capsys):
    db, database = patched_db
    database.create_bookmark(db, id=10, type="video", share="https://v.douyin.com/abc")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)
    out = capsys.readouterr().out
    assert "created 1 download jobs" in out

    jobs = database.list_jobs(db, kind="download", limit=10)
    assert len(jobs) == 1
    payload = json.loads(jobs[0]["payload"])
    assert payload["auto_resume"] is True
    assert jobs[0]["bookmark_id"] == 10
    # 可能是 pending （还没调起）或 running （ daemon 线程已启动）
    assert jobs[0]["status"] in ("pending", "running")


def test_auto_enqueue_skips_already_active_job(patched_db):
    """已经有 pending / running download job 的 bookmark 不应该被重复入队。"""
    db, database = patched_db
    database.create_bookmark(db, id=20, type="video", share="https://v.douyin.com/def")

    existing_jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": existing_jid, "kind": "download", "bookmark_id": 20,
        "payload": "{}", "status": "pending",
    })

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)

    jobs = database.list_jobs(db, kind="download", limit=10)
    assert len(jobs) == 1
    assert jobs[0]["id"] == existing_jid


def test_auto_enqueue_skips_bookmark_without_share(patched_db, capsys):
    db, database = patched_db
    database.create_bookmark(db, id=30, type="video", share=None, url=None)

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)
    out = capsys.readouterr().out
    assert "no-share=1" in out
    assert database.list_jobs(db, limit=10) == []


def test_auto_enqueue_skips_non_video_bookmarks(patched_db):
    db, database = patched_db
    database.create_bookmark(db, id=40, type="article", share="https://example.com/article")
    database.create_bookmark(db, id=41, type="note", share="https://example.com/note")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)
    assert database.list_jobs(db, limit=10) == []


def test_auto_enqueue_respects_batch_size(patched_db, capsys):
    """batch_size 限制扫描候选数。"""
    db, database = patched_db
    for i in range(20):
        database.create_bookmark(db, id=i, type="video", share=f"https://v.douyin.com/{i}")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=5)
    out = capsys.readouterr().out
    assert "scanned=5" in out
    assert "created 5 download jobs" in out
    jobs = database.list_jobs(db, kind="download", limit=20)
    assert len(jobs) == 5


def test_auto_enqueue_no_limit_creates_all(patched_db, capsys):
    """默认 batch_size=0（无限制），20 个未下载 bookmark 应全部入队。"""
    db, database = patched_db
    for i in range(20):
        database.create_bookmark(db, id=i, type="video", share=f"https://v.douyin.com/{i}")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks()  # 默认参数 = 0 = 无限制
    out = capsys.readouterr().out
    assert "created 20 download jobs" in out
    assert "batch=all" in out
    jobs = database.list_jobs(db, kind="download", limit=30)
    assert len(jobs) == 20


def test_auto_enqueue_handles_large_batch(patched_db, capsys):
    """一次性创建 200 个 job 只创建 daemon 线程（不实际下载，限流管）。"""
    db, database = patched_db
    for i in range(200):
        database.create_bookmark(db, id=i, type="video", share=f"https://v.douyin.com/{i}")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks()  # 默认 = 无限制
    out = capsys.readouterr().out
    assert "created 200 download jobs" in out
    jobs = database.list_jobs(db, kind="download", limit=300)
    assert len(jobs) == 200


def test_auto_enqueue_negative_batch_means_all(patched_db, capsys):
    """负数 batch_size 也视为无限制。"""
    db, database = patched_db
    for i in range(10):
        database.create_bookmark(db, id=i, type="video", share=f"https://v.douyin.com/{i}")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=-1)
    out = capsys.readouterr().out
    assert "created 10 download jobs" in out


def test_auto_enqueue_method_defaults_to_jiji262(patched_db):
    """即使 bookmark.method 是无效值，函数应该归一化为 jiji262。"""
    db, database = patched_db
    database.create_bookmark(db, id=50, type="video",
                             share="https://v.douyin.com/x", method="bogus")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)
    jobs = database.list_jobs(db, kind="download", limit=10)
    assert len(jobs) == 1
    payload = json.loads(jobs[0]["payload"])
    assert payload["method"] == "jiji262"


def test_auto_enqueue_uses_global_download_method_tikhub(patched_db):
    """全局 download_method=tikhub 优先于 bookmark.method=jiji262。"""
    from backend import database
    db, database = patched_db

    database.create_bookmark(db, id=60, type="video",
                             share="https://v.douyin.com/y", method="jiji262")
    database.set_app_setting(db, "download_method", "tikhub")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)
    jobs = database.list_jobs(db, kind="download", limit=10)
    assert len(jobs) == 1
    payload = json.loads(jobs[0]["payload"])
    assert payload["method"] == "tikhub"


def test_auto_enqueue_uses_global_download_method_jiji262(patched_db):
    """全局 download_method=jiji262 优先于 bookmark.method=tikhub。"""
    from backend import database
    db, database = patched_db

    database.create_bookmark(db, id=70, type="video",
                             share="https://v.douyin.com/z", method="tikhub")
    database.set_app_setting(db, "download_method", "jiji262")

    from backend.app import _enqueue_undownloaded_bookmarks
    _enqueue_undownloaded_bookmarks(batch_size=10)
    jobs = database.list_jobs(db, kind="download", limit=10)
    assert len(jobs) == 1
    payload = json.loads(jobs[0]["payload"])
    assert payload["method"] == "jiji262"
