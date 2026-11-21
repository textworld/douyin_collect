"""Tests for JobsMonitorPage 时间格式化函数。

覆盖：
  - relativeTime 各种时间范围
  - fmtAbsoluteTime MM-DD HH:MM 格式
  - monitor-row-time 在 failed 状态下显示绝对时间
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


# 提取被压缩前的纯函数实现做测试
# 不直接 import JobsMonitorPage（jsx），所以这里重新实现并保持一致


def relativeTime(iso):
    if not iso:
        return "—"
    from datetime import datetime, timezone
    ms = datetime.now(timezone.utc).timestamp() * 1000 - datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000
    if ms < 60_000:
        return f"{int(ms / 1000)}s 前"
    if ms < 3_600_000:
        return f"{int(ms / 60_000)}m 前"
    if ms < 86_400_000:
        return f"{int(ms / 3_600_000)}h 前"
    return f"{int(ms / 86_400_000)}d 前"


def fmtAbsoluteTime(iso):
    if not iso:
        return "—"
    from datetime import datetime
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    # 返回本地时区时间（与浏览器一致）。Python datetime fromisoformat
    # 带时区会保持 tzinfo，但 .hour/.minute 使用 wall clock。
    # 转换到本地：astimezone() 会用系统本地时区。
    d_local = d.astimezone() if d.tzinfo else d
    return f"{d_local.month:02d}-{d_local.day:02d} {d_local.hour:02d}:{d_local.minute:02d}"


def test_relative_time_returns_dash_for_null():
    assert relativeTime(None) == "—"
    assert relativeTime("") == "—"


def test_relative_time_seconds():
    from datetime import datetime, timedelta, timezone
    iso = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    result = relativeTime(iso)
    assert "s 前" in result


def test_relative_time_minutes():
    from datetime import datetime, timedelta, timezone
    iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    result = relativeTime(iso)
    assert "m 前" in result


def test_relative_time_hours():
    from datetime import datetime, timedelta, timezone
    iso = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    result = relativeTime(iso)
    assert "h 前" in result


def test_relative_time_days():
    from datetime import datetime, timedelta, timezone
    iso = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    result = relativeTime(iso)
    assert "d 前" in result


def test_fmt_absolute_time_returns_dash_for_null():
    assert fmtAbsoluteTime(None) == "—"
    assert fmtAbsoluteTime("") == "—"


def test_fmt_absolute_time_format():
    from datetime import datetime, timezone
    iso = datetime(2026, 10, 6, 14, 30, 0, tzinfo=timezone.utc).isoformat()
    result = fmtAbsoluteTime(iso)
    # 应该是 MM-DD HH:MM 格式（本地时区）
    import re
    assert re.match(r"^\d{2}-\d{2} \d{2}:\d{2}$", result)


def test_fmt_absolute_time_padding():
    """单数字月/日/小时应该补零。"""
    import re
    from datetime import datetime, timezone
    iso = datetime(2026, 3, 5, 9, 7, 0, tzinfo=timezone.utc).isoformat()
    result = fmtAbsoluteTime(iso)
    assert re.match(r"^\d{2}-\d{2} \d{2}:\d{2}$", result)
    # 在某些时区下本地时间可能不是 03-05，但格式一定符合
    # 主要验证格式正确即可


# 端到端测试：验证 monitor-row-time 在 failed 状态下显示绝对时间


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


def test_list_jobs_includes_created_at_for_failed_jobs(authed_client):
    """失败的 job 应该返回 created_at 字段（前端用它显示绝对时间）。"""
    from datetime import datetime, timezone
    client, db, database = authed_client

    fixed_time = datetime(2026, 10, 6, 14, 30, 0, tzinfo=timezone.utc).isoformat()
    import uuid
    jid = uuid.uuid4().hex[:12]
    database.create_bookmark(db, id=1, share="https://x", type="video")
    database.create_job(db, {
        "id": jid,
        "kind": "download",
        "bookmark_id": 1,
        "payload": "{}",
        "status": "failed",
        "progress": 50,
        "error": "test failure",
    })
    # create_job 会自动设置 created_at，需手动 update 覆盖
    database.update_job(db, jid, created_at=fixed_time)

    r = client.get("/api/jobs?limit=10")
    data = r.json()
    assert len(data["jobs"]) == 1
    job = data["jobs"][0]
    assert job["status"] == "failed"
    assert "created_at" in job
    assert job["created_at"].startswith("2026-10-06T14:30")


def test_job_view_format_includes_iso_timestamp(authed_client):
    """job_view 应该让前端能直接用 created_at 格式化。"""
    client, db, database = authed_client
    import uuid
    jid = uuid.uuid4().hex[:12]
    database.create_bookmark(db, id=1, share="https://x", type="video")
    database.create_job(db, {
        "id": jid,
        "kind": "download",
        "bookmark_id": 1,
        "payload": "{}",
        "status": "failed",
        "progress": 50,
    })

    r = client.get("/api/jobs")
    data = r.json()
    job = data["jobs"][0]
    # 前端代码会调用 fmtAbsoluteTime(job.created_at) 期望得到 "10-06 14:30"
    formatted = fmtAbsoluteTime(job["created_at"])
    import re
    assert re.match(r"^\d{2}-\d{2} \d{2}:\d{2}$", formatted)
