"""测试 routers/collection.py：cookie CRUD + sync 触发。
用 FastAPI TestClient + 临时 DB。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def setup_app(monkeypatch, tmp_path):
    """每个测试都用干净的临时 DATA_DIR + DB。"""
    db_path = tmp_path / "test.db"
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()

    # 替换模块常量
    monkeypatch.setattr("backend.deps.DATA_DIR", tmp_path)
    monkeypatch.setattr("backend.deps.DB_PATH", db_path)
    monkeypatch.setattr("backend.deps.DOWNLOAD_DIR", download_dir)
    monkeypatch.setenv("DOUYIN_WEB_DB", str(db_path))
    monkeypatch.setenv("FERNET_KEY", "")  # 触发自动生成到 tmp_path/fernet.key
    monkeypatch.setenv("DOUYIN_WEB_JWT_SECRET", "test-secret-12345")

    # 防止真正调 TikHub：替换 collection.sync_collection 为 noop
    from backend import collection
    monkeypatch.setattr(collection, "sync_collection", lambda *a, **kw: None)

    # 重置 secret cache（让 inits 重新读 env / DATA_DIR）
    from backend import secret
    secret.reset_cache()

    # 现在才能 import app
    from backend import database
    database.init_db(db_path)
    # 注：app.py 的 lifespan 会再 init 一次，幂等

    from backend import auth
    from backend.app import app

    # Router 导入时把 DB_PATH 拷走了，monkeypatch 改了 deps 不够，
    # 也要手动同步 router / auth 模块里那份。
    from backend.routers import collection as collection_router
    collection_router.DB_PATH = db_path
    collection_router.DOWNLOAD_DIR = download_dir
    auth.DB_PATH = db_path

    # 创建测试用户 + 登录拿 cookie
    uid = database.create_user(db_path, "alice", "pbkdf2$xxx$yyy")
    token = auth.make_token(uid)

    # 用 TestClient
    from fastapi.testclient import TestClient
    client = TestClient(app)
    client.cookies.set(auth.COOKIE_NAME, token)
    return client, db_path


def test_status_endpoint(setup_app):
    client, _ = setup_app
    r = client.get("/api/collection/status")
    assert r.status_code == 200
    body = r.json()
    assert body["fernet_ready"] is True
    assert body["fernet_source"] == "file"


def test_cookie_lifecycle(setup_app):
    client, db_path = setup_app

    # list 空
    r = client.get("/api/collection/cookies")
    assert r.status_code == 200
    assert r.json() == []

    # POST 一条
    r = client.post("/api/collection/cookies", json={
        "label": "主号",
        "cookie": "odin_token=abc123; sid=xyz; user_id=001",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    cid = body["id"]
    assert body["label"] == "主号"
    assert body["cookie_len"] > 0
    assert body["cookie_masked"].startswith("****")
    assert "encrypted" not in body  # 不返回密文

    # GET list 有 1 条
    r = client.get("/api/collection/cookies")
    assert len(r.json()) == 1

    # GET 单条（拿不到，要走 /api/collection/cookies/{id} 的 PUT/DELETE）
    # 更新
    r = client.put(f"/api/collection/cookies/{cid}", json={
        "label": "主号-更新",
        "cookie": "new_cookie=456",
    })
    assert r.status_code == 200
    assert r.json()["label"] == "主号-更新"

    # 删
    r = client.delete(f"/api/collection/cookies/{cid}")
    assert r.status_code == 200
    assert client.get("/api/collection/cookies").json() == []


def test_label_unique_returns_409(setup_app):
    client, _ = setup_app
    r1 = client.post("/api/collection/cookies", json={
        "label": "same", "cookie": "cookie-one-long-string",
    })
    assert r1.status_code == 200
    r2 = client.post("/api/collection/cookies", json={
        "label": "same", "cookie": "cookie-two-long-string",
    })
    assert r2.status_code == 409


def test_empty_label_rejected(setup_app):
    client, _ = setup_app
    r = client.post("/api/collection/cookies", json={
        "label": "  ", "cookie": "c1",
    })
    assert r.status_code in (400, 422)


def test_trigger_sync_without_cookie_404(setup_app):
    client, _ = setup_app
    r = client.post("/api/collection/sync", json={"cookie_id": 999})
    assert r.status_code == 404


def test_trigger_sync_happy_path(setup_app):
    client, _ = setup_app
    # 先创建一个 cookie
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]

    # 触发同步
    r = client.post("/api/collection/sync", json={
        "cookie_id": cid,
        "max_pages": 3,
        "count_per_page": 15,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "pending"
    assert body["max_pages"] == 3
    assert body["count_per_page"] == 15
    assert body["cookie_id"] == cid

    # list runs
    r = client.get("/api/collection/sync/runs")
    assert r.status_code == 200
    assert len(r.json()) == 1

    # get run detail
    rid = body["id"]
    r = client.get(f"/api/collection/sync/runs/{rid}")
    assert r.status_code == 200
    assert r.json()["id"] == rid


def test_sync_run_isolation(setup_app):
    """用第二个 token 应该看不到第一个用户的 sync run。"""
    client, db_path = setup_app
    # 创建 alice 的 cookie + run
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    assert r.status_code == 200, f"status={r.status_code} body={r.text}"
    cid = r.json()["id"]
    r = client.post("/api/collection/sync", json={"cookie_id": cid})
    rid = r.json()["id"]

    # 创建 bob + 拿 bob 的 token
    from fastapi.testclient import TestClient

    from backend import auth, database
    from backend.app import app
    bob_uid = database.create_user(db_path, "bob", "h")
    bob_token = auth.make_token(bob_uid)
    bob_client = TestClient(app)
    bob_client.cookies.set(auth.COOKIE_NAME, bob_token)

    # bob 应该看不到 alice 的 run
    r = bob_client.get(f"/api/collection/sync/runs/{rid}")
    assert r.status_code == 404
    r = bob_client.get("/api/collection/sync/runs")
    assert r.json() == []
