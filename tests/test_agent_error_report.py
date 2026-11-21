"""测试：jobs.full_error 字段 + POST /api/jobs/{id}/agent-report 接口。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.backend import database
from web.backend.auth import make_token
from web.backend.deps import DB_PATH as DEFAULT_DB


@pytest.fixture
def temp_db(monkeypatch):
    """临时数据库 + 临时 app 实例（使用 tmp DB_PATH）。"""
    tmp = tempfile.mkdtemp(prefix="agent_report_test_")
    db_path = Path(tmp) / "test.db"
    database.init_db(db_path)

    # 改 DB_PATH 模块常量，让 routers 看到我们的临时库
    from web.backend import deps
    from web.backend.routers import auth as auth_router
    from web.backend.routers import bookmarks as bookmarks_router
    from web.backend.routers import files as files_router
    from web.backend.routers import jobs as jobs_router

    for mod in (deps, jobs_router, bookmarks_router, files_router, auth_router):
        monkeypatch.setattr(mod, "DB_PATH", db_path)

    # 创建一个 admin user + 登录拿 token
    from web.backend.auth import hash_password
    uid = database.create_user(db_path, "tester", hash_password("test123"))
    token = make_token(user_id=uid)

    # 重新 import app（避开模块加载时的 DB_PATH）
    from web.backend.app import app
    client = TestClient(app)
    # 同时也设上 cookie（router 用 get_current_user_or_token，可读 cookie 或 Bearer）
    from web.backend import auth as _auth
    client.cookies.set(_auth.COOKIE_NAME, token)
    yield client, db_path, token

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


def _create_job(db_path, **overrides):
    """塞一条 fake job 进库。"""
    job_id = overrides.get("id", "testjob01")
    database.create_job(db_path, {
        "id": job_id,
        "kind": "download",
        "bookmark_id": 1,
        "payload": None,
        "status": "failed",
        "progress": 0,
    })
    database.update_job(db_path, job_id, error="init error")
    return job_id


def test_agent_report_basic(temp_db):
    """基本功能：上传后 full_error 被填充。"""
    client, db_path, token = temp_db
    job_id = _create_job(db_path)

    resp = client.post(
        f"/api/jobs/{job_id}/agent-report",
        json={
            "source": "jiji262",
            "error": "Cookies may be invalid or incomplete",
            "stdout": "[INFO] Started\n[WARN] Cookies may be invalid or incomplete\n[ERROR] Aborted\n",
            "stderr": "trace: ...",
            "traceback": "Traceback (most recent call last):\n  File ...\nRuntimeError: cookies invalid",
            "extra": "python 3.11.4 / jiji262 0.4.2 / chromium 132",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["appended_chars"] > 100

    job = database.get_job(db_path, job_id)
    assert "完整" in job["full_error"] or "source: jiji262" in job["full_error"]
    assert "Cookies may be invalid" in job["full_error"]
    assert "[INFO] Started" in job["full_error"]
    assert "Traceback" in job["full_error"]
    assert "python 3.11.4" in job["full_error"]
    # 原始 error 不丢
    assert job["error"] == "init error"


def test_agent_report_appends_to_existing(temp_db):
    """第二次上报会拼接到原来的 full_error 后面。"""
    client, db_path, token = temp_db
    job_id = _create_job(db_path)

    # 第一次
    client.post(
        f"/api/jobs/{job_id}/agent-report",
        json={"source": "agent1", "stdout": "first run"},
    )
    # 第二次
    client.post(
        f"/api/jobs/{job_id}/agent-report",
        json={"source": "agent2", "stdout": "second run"},
    )

    job = database.get_job(db_path, job_id)
    assert "first run" in job["full_error"]
    assert "second run" in job["full_error"]
    # 顺序：先来的在前
    assert job["full_error"].index("first run") < job["full_error"].index("second run")


def test_agent_report_short_error_first_time(temp_db):
    """job 没有 error 字段时，agent_report 的 error 会被写进 jobs.error。"""
    client, db_path, token = temp_db
    job_id = _create_job(db_path)
    # 清掉 error
    database.update_job(db_path, job_id, error=None)

    client.post(
        f"/api/jobs/{job_id}/agent-report",
        json={"source": "cli", "error": "captured from CLI"},
    )

    job = database.get_job(db_path, job_id)
    assert job["error"] == "captured from CLI"


def test_agent_report_truncates_huge_stdout(temp_db):
    """超大 stdout 会被截断到 8KB。"""
    client, db_path, token = temp_db
    job_id = _create_job(db_path)

    huge = "A" * 50_000
    client.post(
        f"/api/jobs/{job_id}/agent-report",
        json={"source": "x", "stdout": huge},
    )

    job = database.get_job(db_path, job_id)
    assert len(job["full_error"]) < 15_000, f"应被截断到 8KB，但实际 {len(job['full_error'])}"


def test_agent_report_404(temp_db):
    client, db_path, token = temp_db
    resp = client.post(
        "/api/jobs/nonexistent/agent-report",
        json={"source": "x"},
    )
    assert resp.status_code == 404


def test_agent_report_empty_body(temp_db):
    """全空 body 也 OK（appended_chars=0）。"""
    client, db_path, token = temp_db
    job_id = _create_job(db_path)
    resp = client.post(
        f"/api/jobs/{job_id}/agent-report",
        json={},
    )
    assert resp.status_code == 200
    assert resp.json()["appended_chars"] == 0


def test_full_error_column_migration(temp_db):
    """schema v12 后 jobs 表有 full_error 列。"""
    client, db_path, token = temp_db
    # 直接 PRAGMA 看
    import sqlite3
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("PRAGMA table_info(jobs)").fetchall()
        names = {r[1] for r in rows}
        assert "full_error" in names


def test_short_error_strips_traceback(temp_db):
    """我们 process_video_download 失败时：error=第一行（短），full_error=完整 traceback。"""
    client, db_path, token = temp_db
    job_id = _create_job(db_path)

    # 模拟 process_video_download 的失败逻辑
    import traceback
    try:
        raise RuntimeError("下载失败:\n第一行\n第二行\n第三行\ntraceback follow")
    except Exception as e:
        tb = traceback.format_exc()
        short_err = f"{type(e).__name__}: {e}".splitlines()[0][:300]
        full_err = f"{type(e).__name__}: {e}\n\n--- Traceback ---\n{tb}"
        database.update_job(
            db_path, job_id,
            status="failed",
            error=short_err,
            full_error=full_err,
        )

    job = database.get_job(db_path, job_id)
    assert job["error"] == "RuntimeError: 下载失败:"
    assert "Traceback" in job["full_error"]
