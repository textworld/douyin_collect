"""Tests for app_settings (download_method) + GET/PUT endpoints。

覆盖：
  - get_app_setting / set_app_setting 基本读写
  - 默认 download_method=jiji262
  - GET /api/settings/download-method 返回当前值
  - PUT /api/settings/download-method 修改并持久化
  - 非法 method 返回 400
  - 未认证请求 401
  - v16 migration 创建表 + 默认行
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def authed_client(tmp_path, monkeypatch):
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
        settings as settings_router,
    )
    from backend.routers import (
        tokens as tokens_router,
    )
    for mod in (deps, jobs_router, bookmarks_router, files_router, auth_router, tokens_router, settings_router, app_mod):
        monkeypatch.setattr(mod, "DB_PATH", db)

    from backend.auth import hash_password, make_token
    uid = database.create_user(db, "tester", hash_password("test123"))
    token = make_token(user_id=uid)

    client = TestClient(app_mod.app)
    from backend import auth as _auth
    client.cookies.set(_auth.COOKIE_NAME, token)

    yield client, db, database


# ─── 数据库 helper ──────────────────────────────────────────


def test_get_app_setting_returns_default_when_missing(authed_client):
    client, db, database = authed_client

    # 默认 download_method 已在 init_db 时插入
    val = database.get_app_setting(db, "download_method", default="jiji262")
    assert val == "jiji262"


def test_get_app_setting_returns_none_when_missing_with_no_default(authed_client):
    client, db, database = authed_client

    val = database.get_app_setting(db, "no_such_key")
    assert val is None


def test_set_app_setting_persists(authed_client):
    client, db, database = authed_client

    database.set_app_setting(db, "foo", "bar")
    assert database.get_app_setting(db, "foo") == "bar"

    # 覆盖
    database.set_app_setting(db, "foo", "baz")
    assert database.get_app_setting(db, "foo") == "baz"


# ─── schema v16 迁移 ────────────────────────────────────────


def test_v16_migration_creates_app_settings_with_default(authed_client):
    client, db, database = authed_client

    # init_db 已经在 v16，应该有 app_settings 表 + 默认 download_method
    with database.conn_ctx(db) as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(app_settings)").fetchall()]
        assert "key" in cols
        assert "value" in cols

        # 默认 download_method=jiji262
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key='download_method'"
        ).fetchone()
        assert row is not None
        assert row["value"] == "jiji262"


# ─── GET endpoint ───────────────────────────────────────────


def test_get_download_method_returns_default(authed_client):
    client, db, database = authed_client

    r = client.get("/api/settings/download-method")
    assert r.status_code == 200
    assert r.json() == {"method": "jiji262"}


def test_get_download_method_unauthenticated(authed_client):
    client, db, database = authed_client
    client.cookies.clear()
    r = client.get("/api/settings/download-method")
    assert r.status_code == 401


# ─── PUT endpoint ───────────────────────────────────────────


def test_put_download_method_updates_value(authed_client):
    client, db, database = authed_client

    r = client.put(
        "/api/settings/download-method",
        json={"method": "tikhub"},
    )
    assert r.status_code == 200
    assert r.json() == {"method": "tikhub"}

    # 持久化到 DB
    assert database.get_app_setting(db, "download_method") == "tikhub"

    # 再 GET 应该看到新值
    r2 = client.get("/api/settings/download-method")
    assert r2.json() == {"method": "tikhub"}


def test_put_download_method_can_switch_back(authed_client):
    client, db, database = authed_client

    client.put("/api/settings/download-method", json={"method": "tikhub"})
    client.put("/api/settings/download-method", json={"method": "jiji262"})

    assert database.get_app_setting(db, "download_method") == "jiji262"


def test_put_download_method_rejects_invalid(authed_client):
    client, db, database = authed_client

    for bad in ["invalid", "", "tiktok_parser", "TIKHUB", "JIJI262"]:
        r = client.put("/api/settings/download-method", json={"method": bad})
        assert r.status_code == 400, f"应该拒绝 {bad!r}，实际 {r.status_code}"

    # 数据库值不变
    assert database.get_app_setting(db, "download_method") == "jiji262"


def test_put_download_method_unauthenticated(authed_client):
    client, db, database = authed_client
    client.cookies.clear()
    r = client.put("/api/settings/download-method", json={"method": "tikhub"})
    assert r.status_code == 401


# ─── agent 集成（不需要启动 server，模拟调用即可）────────────


def test_fetch_global_download_method_parses_response():
    """fetch_global_download_method 应该能从 JSON 响应解析 method。"""
    # Mock requests.get
    import unittest.mock as mock

    from agents import agent as agent_mod

    class FakeResp:
        def __init__(self, data, ok=True):
            self._data = data
            self.ok = ok
        def json(self):
            return self._data

    captured = {}
    def fake_get(url, headers, timeout):
        captured["url"] = url
        return FakeResp({"method": "tikhub"})

    with mock.patch.object(agent_mod.requests, "get", side_effect=fake_get):
        result = agent_mod.fetch_global_download_method("http://x", {"k": "v"})

    assert result == "tikhub"
    assert "/api/settings/download-method" in captured["url"]


def test_fetch_global_download_method_falls_back_on_error():
    """服务端报错时返回 default。"""
    import unittest.mock as mock

    from agents import agent as agent_mod

    with mock.patch.object(agent_mod.requests, "get", side_effect=Exception("net err")):
        result = agent_mod.fetch_global_download_method("http://x", {}, default="jiji262")
    assert result == "jiji262"


def test_fetch_global_download_method_rejects_unknown_value():
    """服务端返非法 method 时回退到 default。"""
    import unittest.mock as mock

    from agents import agent as agent_mod

    class FakeResp:
        ok = True
        def json(self):
            return {"method": "something_weird"}

    with mock.patch.object(agent_mod.requests, "get", return_value=FakeResp()):
        result = agent_mod.fetch_global_download_method("http://x", {}, default="jiji262")
    assert result == "jiji262"


# ─── Bearer token (agent) 也能访问 ─────────────────────────────


def test_settings_endpoint_accepts_bearer_token(authed_client):
    """agent 用 Bearer token 调 GET/PUT，必须能拿到 download_method。"""
    client, db, database = authed_client
    from backend import database as db_mod
    from backend.auth import hash_token, issue_api_token
    raw = issue_api_token()
    th = hash_token(raw)
    db_mod.create_api_token(db, user_id=1, name="agent-test", token_hash=hash_token(th))

    # GET 用 Bearer
    r = client.get(
        "/api/settings/download-method",
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert r.status_code == 200, f"agent Bearer 应能 GET，实际 {r.status_code}: {r.text}"
    assert r.json() == {"method": "jiji262"}

    # PUT 用 Bearer
    r = client.put(
        "/api/settings/download-method",
        json={"method": "tikhub"},
        headers={"Authorization": f"Bearer {raw}"},
    )
    assert r.status_code == 200, f"agent Bearer 应能 PUT，实际 {r.status_code}: {r.text}"
    assert r.json() == {"method": "tikhub"}
    assert db_mod.get_app_setting(db, "download_method") == "tikhub"


def test_settings_endpoint_rejects_random_bearer(authed_client):
    """Bearer token 错了应该 401。"""
    client, db, database = authed_client
    # 未登录 + 错 bearer
    client.cookies.clear()
    r = client.get(
        "/api/settings/download-method",
        headers={"Authorization": "Bearer dct_garbage_garbage_garbage"},
    )
    assert r.status_code == 401


def test_agent_fetch_download_method_end_to_end(authed_client):
    """模拟 agent：get_current_user_or_token 应该能用 Bearer 通过认证拿到值。"""
    client, db, database = authed_client
    from backend import database as db_mod
    from backend.auth import hash_token, issue_api_token
    th = issue_api_token()
    db_mod.create_api_token(db, user_id=1, name="agent-e2e", token_hash=hash_token(th))

    # 把全局设置切到 tikhub
    db_mod.set_app_setting(db, "download_method", "tikhub")

    # 用 client 模拟 agent 调用
    r = client.get(
        "/api/settings/download-method",
        headers={"Authorization": f"Bearer {th}"},
    )
    assert r.status_code == 200
    assert r.json()["method"] == "tikhub"

    # 再切回 jiji262
    r = client.put(
        "/api/settings/download-method",
        json={"method": "jiji262"},
        headers={"Authorization": f"Bearer {th}"},
    )
    assert r.status_code == 200
    assert r.json()["method"] == "jiji262"


# ─── process_video_download 全局 override ─────────────────────


def test_process_video_download_overrides_with_global_method(tmp_path, monkeypatch):
    """process_video_download 应该用全局 download_method 覆盖传入的 method。

    这是核心防回归：之前用户改成 tikhub 但 job 还用 jiji262，就是因为
    process_video_download 没读全局设置。
    """
    import backend.jobs as jobs_mod
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)
    database.create_job(db, {
        "id": "test_job", "kind": "download", "bookmark_id": 1,
        "payload": "{}", "status": "pending",
        "created_at": database.now(), "updated_at": database.now(),
    })
    database.set_app_setting(db, "download_method", "tikhub")

    called = {"jiji262": 0}

    def fake_jiji262(*args, **kwargs):
        # 只统计本测试自己的 job（args = db_path, download_dir, job_id, ...）。
        # 早前测试泄漏的 worker 线程可能在 monkeypatch 活跃期间撞进来，
        # 但它们的 job_id 不同，不属于本测试的断言范围。
        if args[2] == "test_job":
            called["jiji262"] += 1
        return None

    monkeypatch.setattr(jobs_mod, "_process_video_download_jiji262", fake_jiji262)

    try:
        jobs_mod.process_video_download(
            db_path=db,
            download_dir=tmp_path,
            job_id="test_job",
            bookmark_id=1,
            share="https://v.douyin.com/test",
            method="jiji262",
            api_key=None,
        )
    except Exception:
        pass

    # jiji262 分支不应该被调用（被 override 成了 tikhub）
    assert called["jiji262"] == 0, (
        f"全局=tikhub 但仍调用 jiji262 分支，count={called['jiji262']}"
    )


def test_process_video_download_respects_jiji262_global(tmp_path, monkeypatch):
    """全局 download_method=jiji262 时，process_video_download 走 jiji262 分支。"""
    import backend.jobs as jobs_mod
    from backend import database
    db = tmp_path / "t.db"
    database.init_db(db)
    # 先创建 test_job（_transition 需要它存在）
    database.create_job(db, {
        "id": "test_job", "kind": "download", "bookmark_id": 1,
        "payload": "{}", "status": "pending",
        "created_at": database.now(), "updated_at": database.now(),
    })
    database.set_app_setting(db, "download_method", "jiji262")

    called = {"jiji262": 0}

    def spy_jiji262(*args, **kwargs):
        # 只统计本测试自己的 job（args = db_path, download_dir, job_id, ...）。
        # 早前测试泄漏的 worker 线程可能在 monkeypatch 活跃期间撞进来，
        # 但它们的 job_id 不同，不属于本测试的断言范围。
        if args[2] == "test_job":
            called["jiji262"] += 1
        return None  # 不真跑

    monkeypatch.setattr(jobs_mod, "_process_video_download_jiji262", spy_jiji262)

    try:
        jobs_mod.process_video_download(
            db_path=db,
            download_dir=tmp_path,
            job_id="test_job",
            bookmark_id=1,
            share="https://v.douyin.com/test",
            method="tikhub",  # 故意传错的，全局是 jiji262，应该被 override
            api_key=None,
        )
    except Exception as e:
        print(f"[test] got exception: {e}")

    assert called["jiji262"] == 1, f"全局=jiji262 应该走 jiji262 分支，实际 count={called['jiji262']}"
