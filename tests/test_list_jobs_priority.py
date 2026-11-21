"""Tests for `database.list_jobs` 排序优先级。

monitor/jobs 页面只取前 N 条 jobs（默认 200，前端现调 500）。
按 created_at DESC 排会把一批刚入队的 pending 把 running 挤出可见区。
本测试保证 list_jobs 按 status 优先级排序：running > pending > failed > done > 其它。
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


def _setup_db(tmp_path: Path):
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)
    return db, database


def _job(database, db, *, status: str, bookmark_id: int = 1, offset_seconds: int = 0) -> str:
    """创建一条 job，并可微调时间戳（确保 created_at 可控）。"""
    from datetime import datetime, timedelta, timezone

    from backend.database import conn_ctx
    jid = uuid.uuid4().hex[:12]
    database.create_job(db, {
        "id": jid, "kind": "download", "bookmark_id": bookmark_id,
        "payload": "{}", "status": status,
    })
    # 调整 created_at（如果传了 offset_seconds）
    if offset_seconds:
        ts = (datetime.now(timezone.utc) - timedelta(seconds=offset_seconds)).isoformat(timespec="seconds")
        with conn_ctx(db) as conn:
            conn.execute(
                "UPDATE jobs SET created_at = ? WHERE id = ?",
                (ts, jid),
            )
    return jid


def test_list_jobs_prioritizes_running_over_pending(tmp_path):
    """running 应该排在 pending 之前，即使 pending 是最新创建的。"""
    db, database = _setup_db(tmp_path)
    database.create_bookmark(db, id=1, share="https://v.douyin.com/a")
    database.create_bookmark(db, id=2, share="https://v.douyin.com/b")
    database.create_bookmark(db, id=3, share="https://v.douyin.com/c")

    # 顺序很重要：先创建 pending（最新），再创建 running（旧的）
    # 如果按 created_at 排序，pending 会排在 running 前 → 这是 bug
    _job(database, db, status="pending", bookmark_id=2, offset_seconds=0)
    _job(database, db, status="pending", bookmark_id=3, offset_seconds=5)
    _job(database, db, status="running", bookmark_id=1, offset_seconds=100)  # 最旧但是 running

    result = database.list_jobs(db, limit=10)
    statuses = [j["status"] for j in result]
    assert statuses[0] == "running", f"running 应在最前，实际顺序: {statuses}"
    # pending 应该跟在 running 后
    assert all(s == "pending" for s in statuses[1:])


def test_list_jobs_prioritizes_pending_over_failed(tmp_path):
    db, database = _setup_db(tmp_path)
    database.create_bookmark(db, id=1, share="https://v.douyin.com/a")
    database.create_bookmark(db, id=2, share="https://v.douyin.com/b")

    # failed 是最新创建的，但 pending 应该排在前面
    _job(database, db, status="failed", bookmark_id=2, offset_seconds=0)
    _job(database, db, status="pending", bookmark_id=1, offset_seconds=100)

    result = database.list_jobs(db, limit=10)
    statuses = [j["status"] for j in result]
    assert statuses == ["pending", "failed"], f"顺序错: {statuses}"


def test_list_jobs_prioritizes_failed_over_done(tmp_path):
    db, database = _setup_db(tmp_path)
    database.create_bookmark(db, id=1, share="https://v.douyin.com/a")
    database.create_bookmark(db, id=2, share="https://v.douyin.com/b")

    _job(database, db, status="done", bookmark_id=2, offset_seconds=0)   # 晚
    _job(database, db, status="failed", bookmark_id=1, offset_seconds=100)  # 早

    result = database.list_jobs(db, limit=10)
    statuses = [j["status"] for j in result]
    assert statuses == ["failed", "done"], f"顺序错: {statuses}"


def test_list_jobs_within_same_status_orders_by_created_at_desc(tmp_path):
    """同状态下按 created_at DESC（最新在前）。"""
    db, database = _setup_db(tmp_path)
    database.create_bookmark(db, id=1, share="https://v.douyin.com/a")
    database.create_bookmark(db, id=2, share="https://v.douyin.com/b")
    database.create_bookmark(db, id=3, share="https://v.douyin.com/c")

    a = _job(database, db, status="running", bookmark_id=1, offset_seconds=300)
    b = _job(database, db, status="running", bookmark_id=2, offset_seconds=200)
    c = _job(database, db, status="running", bookmark_id=3, offset_seconds=100)

    result = database.list_jobs(db, limit=10)
    ids = [j["id"] for j in result]
    # a 距现在 300s（最早）→ 应排在最后
    # c 距现在 100s（最新）→ 应排在最前
    assert ids == [c, b, a], f"同状态内排序错: {ids}"


def test_list_jobs_running_not_pushed_out_by_many_pending(tmp_path):
    """模拟刚批量入队的场景：少量 running + 大量 pending。"""
    db, database = _setup_db(tmp_path)
    # 1 个 bookmark 对应 running
    database.create_bookmark(db, id=1, share="https://v.douyin.com/a")
    # 250 个 bookmark 都是 pending
    for i in range(2, 252):
        database.create_bookmark(db, id=i, share=f"https://v.douyin.com/{i}")

    _job(database, db, status="running", bookmark_id=1, offset_seconds=1000)  # 老的 running
    for i in range(2, 252):
        _job(database, db, status="pending", bookmark_id=i, offset_seconds=0)  # 新的 pending

    # limit=200，前 200 个是否包含 running？
    result = database.list_jobs(db, limit=200)
    statuses = [j["status"] for j in result]
    assert "running" in statuses, f"running 被挤出前 200，状态序列前 10: {statuses[:10]}"
    # running 必须排在所有 pending 之前
    running_idx = statuses.index("running")
    pending_indices = [i for i, s in enumerate(statuses) if s == "pending"]
    assert running_idx < min(pending_indices), (
        f"running 应在所有 pending 之前，但 running 在 {running_idx}，pending 在 {pending_indices[:3]}..."
    )


def test_list_jobs_filter_by_status_still_works(tmp_path):
    """过滤 status 时不应影响排序。"""
    db, database = _setup_db(tmp_path)
    database.create_bookmark(db, id=1, share="https://v.douyin.com/a")
    database.create_bookmark(db, id=2, share="https://v.douyin.com/b")
    database.create_bookmark(db, id=3, share="https://v.douyin.com/c")

    _job(database, db, status="running", bookmark_id=1, offset_seconds=100)
    _job(database, db, status="pending", bookmark_id=2, offset_seconds=50)
    _job(database, db, status="pending", bookmark_id=3, offset_seconds=0)

    # status=pending 只返回 pending，按 created_at DESC
    result = database.list_jobs(db, limit=10, status="pending")
    assert len(result) == 2
    assert all(j["status"] == "pending" for j in result)
    # 最新（offset=0）排在前
    assert result[0]["bookmark_id"] == 3
    assert result[1]["bookmark_id"] == 2
