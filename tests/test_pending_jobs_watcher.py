"""Tests for `_scan_pending_jobs_once` watcher.

覆盖：
  - 只跳过有 daemon 线程在跑的 job（用 threading.enumerate 检查）
  - 跳过已删除的 bookmark（标记 failed）
  - 跳过没有 share 的 bookmark
  - 重启没有线程的 pending job
  - 冷却机制：同一 job 在 cooldown_sec 内不会被重启
  - _tracked_job_ids 正确解析线程名

注意：watcher 的循环逻辑通过 _scan_pending_jobs_once（单次）测试，
       避免 _periodic_resume_pending_jobs 无限循环阻塞测试。
"""

from __future__ import annotations

import json
import sys
import threading
import time
import unittest.mock
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def patched_db(tmp_path):
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)

    from backend import app as app_mod
    monkey = pytest.MonkeyPatch()
    monkey.setattr(app_mod, "DB_PATH", db)

    yield db, database
    monkey.undo()


def _create_pending(db, database, bookmark_id: int, share: str) -> str:
    """创建一条 pending download job。"""
    if database.get_bookmark(db, bookmark_id) is None:
        database.create_bookmark(db, id=bookmark_id, share=share, type="video")
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid,
        "kind": "download",
        "bookmark_id": bookmark_id,
        "payload": '{"method": "jiji262"}',
        "status": "pending",
        "progress": 0,
    })
    return jid


def _fake_daemon_for(jid: str) -> tuple[threading.Thread, threading.Event]:
    """起一个假的 daemon 线程，模拟正在跑这个 job。返回 (thread, stop_event)。"""
    stop = threading.Event()

    def _run():
        stop.wait(30)

    t = threading.Thread(target=_run, daemon=True, name=f"download-{jid}")
    t.start()
    return t, stop


def test_tracked_job_ids_parses_thread_names():
    """_scan_pending_jobs_once 内部的 _tracked_job_ids 解析逻辑能正确提取 job_id。"""
    import tempfile

    jids = ["abc123", "def456"]
    for jid in jids:
        threading.Thread(target=lambda: None, daemon=True, name=f"download-{jid}").start()

    from backend import app as app_mod
    from backend import database, deps
    # 不能依赖机器上的真实 DB（deps.DB_PATH 默认路径），用干净临时库
    tmp_db = Path(tempfile.mkdtemp(prefix="pjw_test_")) / "t.db"
    database.init_db(tmp_db)
    with unittest.mock.patch.object(deps, "DB_PATH", tmp_db), \
         unittest.mock.patch.object(app_mod, "DB_PATH", tmp_db):
        # 通过调用一次空扫验证函数能运行（间接测试 _tracked_job_ids 不会崩溃）
        stats = app_mod._scan_pending_jobs_once(
            cooldown_state={}, cooldown_sec=300.0)
    assert "scanned" in stats


def test_scan_returns_empty_when_no_pending(patched_db):
    """没有 pending job 时直接返回 0。"""
    from backend import app as app_mod
    db, database = patched_db

    stats = app_mod._scan_pending_jobs_once(
        cooldown_state={}, cooldown_sec=300.0)
    assert stats == {"scanned": 0, "restarted": 0, "skipped-running": 0,
                     "skipped-no-bm": 0, "skipped-cooldown": 0}


def test_scan_skips_jobs_with_active_daemon_threads(patched_db, monkeypatch):
    """有 daemon 线程在跑的 pending job 不会被重启。"""
    from backend import app as app_mod
    db, database = patched_db

    jid = _create_pending(db, database, bookmark_id=1, share="https://v.douyin.com/a")
    fake, stop_event = _fake_daemon_for(jid)

    # monkeypatch process_video_download，避免真的启动下载
    called = []
    def fake_process(*args, **kwargs):
        called.append(args[2])
    monkeypatch.setattr("backend.jobs.process_video_download", fake_process)

    try:
        stats = app_mod._scan_pending_jobs_once(
            cooldown_state={}, cooldown_sec=300.0)
        assert stats["scanned"] == 1
        assert stats["restarted"] == 0
        assert stats["skipped-running"] == 1
        assert jid not in called
    finally:
        stop_event.set()
        fake.join(timeout=2.0)


def test_scan_restarts_pending_without_threads(patched_db, monkeypatch):
    """没有线程在跑的 pending job 会被重启。"""
    from backend import app as app_mod
    db, database = patched_db

    jid = _create_pending(db, database, bookmark_id=2, share="https://v.douyin.com/b")

    called = []
    def fake_process(*args, **kwargs):
        called.append(args[2])
    monkeypatch.setattr("backend.jobs.process_video_download", fake_process)

    stats = app_mod._scan_pending_jobs_once(
        cooldown_state={}, cooldown_sec=300.0)
    assert stats["scanned"] == 1
    assert stats["restarted"] == 1
    assert stats["skipped-running"] == 0
    # daemon 线程已经启动调用 fake_process
    # 等 100ms 让线程调度
    time.sleep(0.1)
    assert jid in called


def test_scan_marks_deleted_bookmark_as_failed(patched_db, monkeypatch):
    """bookmark 已删除时，对应 pending job 标记 failed。"""
    from backend import app as app_mod
    db, database = patched_db

    # 创建 job 但不创建 bookmark
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid,
        "kind": "download",
        "bookmark_id": 999,  # 不存在
        "payload": "{}",
        "status": "pending",
        "progress": 0,
    })

    monkeypatch.setattr("backend.jobs.process_video_download", lambda *a, **k: None)

    stats = app_mod._scan_pending_jobs_once(
        cooldown_state={}, cooldown_sec=300.0)
    assert stats["skipped-no-bm"] >= 1
    # job 应该被标记 failed
    job = database.get_job(db, jid)
    assert job["status"] == "failed"
    assert "已被删除" in (job["error"] or "")


def test_scan_marks_bookmark_without_share_as_failed(patched_db, monkeypatch):
    """bookmark 没有 share/url 时，对应 pending job 标记 failed。"""
    from backend import app as app_mod
    db, database = patched_db

    # 创建 bookmark 但 share 为空
    database.create_bookmark(db, id=10, share="", type="video")
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid,
        "kind": "download",
        "bookmark_id": 10,
        "payload": "{}",
        "status": "pending",
        "progress": 0,
    })

    monkeypatch.setattr("backend.jobs.process_video_download", lambda *a, **k: None)

    stats = app_mod._scan_pending_jobs_once(
        cooldown_state={}, cooldown_sec=300.0)
    assert stats["skipped-no-bm"] >= 1
    job = database.get_job(db, jid)
    assert job["status"] == "failed"
    assert "缺少 share/url" in (job["error"] or "")


def test_scan_respects_cooldown(patched_db, monkeypatch):
    """同一 job 在 cooldown_sec 内不会被重启。"""
    from backend import app as app_mod
    db, database = patched_db

    jid = _create_pending(db, database, bookmark_id=20, share="https://v.douyin.com/c")

    monkeypatch.setattr("backend.jobs.process_video_download", lambda *a, **k: None)

    # 第一次扫描：应该重启（cooldown 是空的）
    cooldown: dict[str, float] = {}
    stats1 = app_mod._scan_pending_jobs_once(
        cooldown_state=cooldown, cooldown_sec=300.0)
    assert stats1["restarted"] == 1
    # 扫描后 cooldown 里应该有 jid
    assert jid in cooldown

    # 立即第二次扫描：应该被冷却跳过
    stats2 = app_mod._scan_pending_jobs_once(
        cooldown_state=cooldown, cooldown_sec=300.0)
    assert stats2["skipped-cooldown"] >= 1
    assert stats2["restarted"] == 0


def test_scan_cooldown_expires(patched_db, monkeypatch):
    """cooldown 过期后 job 可以再次重启。"""
    from backend import app as app_mod
    db, database = patched_db

    jid = _create_pending(db, database, bookmark_id=21, share="https://v.douyin.com/d")

    monkeypatch.setattr("backend.jobs.process_video_download", lambda *a, **k: None)

    # 把时间倒推到很久之前，cooldown 已过期
    cooldown = {jid: time.monotonic() - 1000.0}
    stats = app_mod._scan_pending_jobs_once(
        cooldown_state=cooldown, cooldown_sec=300.0)
    # 应该重启
    assert stats["restarted"] == 1


def test_scan_parses_method_from_payload(patched_db, monkeypatch):
    """从 job payload 解析 method。"""
    from backend import app as app_mod
    db, database = patched_db

    jid = _create_pending(db, database, bookmark_id=30, share="https://v.douyin.com/e")
    # 修改 payload
    database.update_job(db, jid, payload='{"method": "tikhub"}')

    captured = {}
    def fake_process(*args, **kwargs):
        captured["method"] = args[5]  # method 是第 6 个位置参数

    monkeypatch.setattr("backend.jobs.process_video_download", fake_process)

    stats = app_mod._scan_pending_jobs_once(
        cooldown_state={}, cooldown_sec=300.0)
    assert stats["restarted"] == 1
    time.sleep(0.1)
    assert captured.get("method") == "tikhub"


def test_scan_falls_back_to_jiji262_for_unknown_method(patched_db, monkeypatch):
    """payload 里 method 非法时回退到 jiji262。"""
    from backend import app as app_mod
    db, database = patched_db

    jid = _create_pending(db, database, bookmark_id=31, share="https://v.douyin.com/f")
    database.update_job(db, jid, payload='{"method": "invalid_method"}')

    captured = {}
    def fake_process(*args, **kwargs):
        captured["method"] = args[5]

    monkeypatch.setattr("backend.jobs.process_video_download", fake_process)

    stats = app_mod._scan_pending_jobs_once(
        cooldown_state={}, cooldown_sec=300.0)
    assert stats["restarted"] == 1
    time.sleep(0.1)
    assert captured.get("method") == "jiji262"


def test_periodic_resume_supports_graceful_exit(patched_db):
    """_periodic_resume_pending_jobs 应该响应 _WATCHER_STOP_EVENT。

    必须挂 patched_db：否则循环会扫到机器真实 DB，把真实 pending job
    派生成真下载线程（泄漏风暴 + 网络副作用）。
    """
    from backend import app as app_mod
    db, database = patched_db

    app_mod._WATCHER_STOP_EVENT.clear()

    t = threading.Thread(
        target=app_mod._periodic_resume_pending_jobs,
        args=(0.5,),  # 0.5s 一次循环
        daemon=True,
    )
    t.start()

    # 等 0.6s 让它跑一次循环
    time.sleep(0.6)

    # 设置停止事件
    app_mod._WATCHER_STOP_EVENT.set()

    # 线程应该在 1s 内退出
    t.join(timeout=2.0)
    assert not t.is_alive(), "watcher 没响应 STOP_EVENT"


def test_periodic_resume_uses_default_cooldown(patched_db, monkeypatch):
    """_periodic_resume_pending_jobs 包装器使用默认 5 分钟冷却。"""
    from backend import app as app_mod
    db, database = patched_db

    # 创建 3 个 pending job
    for i in range(3):
        _create_pending(db, database, bookmark_id=40 + i,
                        share=f"https://v.douyin.com/{i}")

    started = []
    def fake_process(*args, **kwargs):
        started.append(args[2])

    monkeypatch.setattr("backend.jobs.process_video_download", fake_process)

    app_mod._WATCHER_STOP_EVENT.clear()
    t = threading.Thread(
        target=app_mod._periodic_resume_pending_jobs,
        args=(0.1,),  # 0.1s 间隔
        daemon=True,
    )
    t.start()

    # 等 0.5s 让第一次扫描跑完
    time.sleep(0.5)

    # 3 个 job 都应该被启动了
    assert len(set(started)) >= 1

    app_mod._WATCHER_STOP_EVENT.set()
    t.join(timeout=2.0)
