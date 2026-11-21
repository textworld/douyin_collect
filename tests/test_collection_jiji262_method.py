"""jiji262 collect 模式接入到「收藏同步」的测试。

覆盖范围
--------
1. SyncRunIn schema 接受 ``method`` 字段（tikhub / jiji262）
2. SyncRunView 把 payload 里的 method 解码出来（默认 tikhub）
3. ``/api/collection/sync`` 接受 method 参数并写到 payload
4. ``_do_sync`` 通过 method=jiji262 走到 jiji262_collect_browser 路径
5. ``_do_sync`` 失败时（jiji262 抛异常）正确写 error
6. jiji262_collect_browser 模块本身：
   - DEFAULT_JIJI262_REPO 路径正确
   - 临时配置生成 / cookie 解析 / 扫描 JSON 逻辑
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def setup_app(monkeypatch, tmp_path):
    """每个测试都用干净的临时 DATA_DIR + DB。"""
    db_path = tmp_path / "test.db"
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()

    monkeypatch.setattr("backend.deps.DATA_DIR", tmp_path)
    monkeypatch.setattr("backend.deps.DB_PATH", db_path)
    monkeypatch.setattr("backend.deps.DOWNLOAD_DIR", download_dir)
    monkeypatch.setenv("DOUYIN_WEB_DB", str(db_path))
    monkeypatch.setenv("FERNET_KEY", "")
    monkeypatch.setenv("DOUYIN_WEB_JWT_SECRET", "test-secret-12345")

    from backend import collection
    monkeypatch.setattr(collection, "sync_collection", lambda *a, **kw: None)

    from backend import secret
    secret.reset_cache()

    from backend import database
    database.init_db(db_path)

    from backend import auth
    from backend.app import app
    from backend.routers import collection as collection_router
    monkeypatch.setattr(collection_router, "DB_PATH", db_path)
    monkeypatch.setattr(collection_router, "DOWNLOAD_DIR", download_dir)

    client = TestClient(app)

    from backend import auth as auth_mod
    auth_mod.DB_PATH = db_path
    uid = database.create_user(db_path, "alice", auth_mod.hash_password("longer-password"))
    token = auth_mod.make_token(uid)
    client.cookies.set(auth_mod.COOKIE_NAME, token)

    return client, db_path


from fastapi.testclient import TestClient  # noqa: E402

from backend import database, jiji262_collect_browser  # noqa: E402
from backend.routers import collection as collection_router  # noqa: E402
from backend.schemas import SyncRunIn, SyncRunView  # noqa: E402

# ─── Schema 层 ──────────────────────────────────────────


def test_sync_run_in_accepts_method_default():
    """不传 method 时默认 tikhub（HTTP API，快）。"""
    in_ = SyncRunIn(cookie_id=1)
    assert in_.method == "tikhub"


def test_sync_run_in_accepts_method_jiji262():
    in_ = SyncRunIn(cookie_id=1, method="jiji262")
    assert in_.method == "jiji262"


def test_sync_run_in_rejects_unknown_method():
    """未知 method 应该 422（Pydantic pattern 校验）。"""
    with pytest.raises(ValidationError):
        SyncRunIn(cookie_id=1, method="doucheng")


# ─── Router 层：payload + _run_view ──────────────────────


def test_sync_run_view_decodes_method_from_payload():
    """SyncRunView 应该从 payload JSON 解出 method。"""
    row = {
        "id": 1, "cookie_id": 1, "status": "pending",
        "cursor": 0, "max_pages": 5, "count_per_page": 20,
        "total_seen": 0, "new_count": 0, "skipped_count": 0,
        "failed_count": 0, "last_cursor": None,
        "logs": "[]", "error": None,
        "payload": json.dumps({"method": "jiji262"}),
        "created_at": "2026-01-01T00:00:00",
        "started_at": None, "finished_at": None,
    }
    view = collection_router._run_view(row)
    assert view.method == "jiji262", f"应解出 jiji262，实际 {view.method!r}"


def test_sync_run_view_defaults_to_tikhub_for_missing_payload():
    """payload 为空（老 run）时 method 默认 tikhub。"""
    row = {
        "id": 1, "cookie_id": 1, "status": "done",
        "cursor": 0, "max_pages": 5, "count_per_page": 20,
        "total_seen": 0, "new_count": 0, "skipped_count": 0,
        "failed_count": 0, "last_cursor": None,
        "logs": "[]", "error": None,
        "payload": None,
        "created_at": "2026-01-01T00:00:00",
        "started_at": None, "finished_at": None,
    }
    view = collection_router._run_view(row)
    assert view.method == "tikhub"


def test_trigger_sync_writes_method_to_payload(setup_app, monkeypatch):
    """POST /api/collection/sync 带 method=jiji262 时应写入 payload。"""
    client, db_path = setup_app

    # 创建 cookie
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]

    # 阻止后台 worker 实际跑（不调 sync_collection）
    monkeypatch.setattr(collection_router.collection, "sync_collection", lambda *a, **kw: None)

    r = client.post("/api/collection/sync", json={
        "cookie_id": cid,
        "method": "jiji262",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["method"] == "jiji262"

    # 直接查 DB 确认 payload 写入了
    runs = database.list_sync_runs(db_path, user_id=1, limit=10)
    assert len(runs) == 1
    payload = json.loads(runs[0]["payload"])
    assert payload.get("method") == "jiji262"


def test_trigger_sync_default_method_is_tikhub(setup_app, monkeypatch):
    client, db_path = setup_app
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    cid = r.json()["id"]
    monkeypatch.setattr(collection_router.collection, "sync_collection", lambda *a, **kw: None)
    r = client.post("/api/collection/sync", json={"cookie_id": cid})
    assert r.status_code == 200
    assert r.json()["method"] == "tikhub"


def test_trigger_sync_rejects_invalid_method(setup_app):
    client, _ = setup_app
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    cid = r.json()["id"]
    r = client.post("/api/collection/sync", json={"cookie_id": cid, "method": "weibo"})
    assert r.status_code == 422, r.text


# ─── Worker dispatch 层 ────────────────────────────────


def test_do_sync_calls_jiji262_helper_when_method_jiji262(setup_app, monkeypatch):
    """method=jiji262 时 _do_sync 应该走 jiji262_collector.collect_my_favorites。"""
    client, db_path = setup_app
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    cid = r.json()["id"]

    called = {"via": None}

    def fake_fetch_via_jiji262(cookie_str, *, max_pages=5, log_callback=None):
        called["via"] = "jiji262"
        # 假装返回一条收藏
        return [
            {"aweme_id": "7688940704789237038", "desc": "测试视频",
             "share_url": "https://www.douyin.com/video/7688940704789237038",
             "author": {"nickname": "tester", "sec_uid": "MS4w..."}}
        ]

    def fake_fetch_via_tikhub(cookie_str, *, max_pages=5, counts=20, api_key=None, log_callback=None):
        called["via"] = "tikhub"
        return []

    # stub 替换：保证不会真跑任何外部调用
    monkeypatch.setattr(collection_router.collection, "_fetch_via_jiji262", fake_fetch_via_jiji262)
    monkeypatch.setattr(collection_router.collection.tikhub_client, "fetch_user_collections", fake_fetch_via_tikhub)
    monkeypatch.setattr(collection_router.collection, "_enqueue_download",
                        lambda db, dl, bm_id, share: None)

    # 调一次 _do_sync（不走 trigger 接口，绕过 BackgroundTasks 线程）
    run_id = database.create_sync_run(
        db_path, 1, cid,
        max_pages=5, count_per_page=20,
        payload=json.dumps({"method": "jiji262"}),
    )
    collection_router.collection._do_sync(
        db_path, Path("/tmp/dl"), run_id,
        max_pages=5, count_per_page=20, api_key=None,
        method="jiji262",
    )

    assert called["via"] == "jiji262", f"method=jiji262 但实际走了 {called['via']}"

    # 确认 run 写入了 new_count=1（一条 fake aweme 应被处理）
    run = database.get_sync_run(db_path, run_id, user_id=1)
    assert run["new_count"] == 1
    assert run["status"] == "done"


def test_do_sync_calls_tikhub_when_method_tikhub(setup_app, monkeypatch):
    client, db_path = setup_app
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    cid = r.json()["id"]

    called = {"via": None}

    def fake_fetch_via_jiji262(cookie_str, *, max_pages=5, log_callback=None, start_page=1):
        called["via"] = "jiji262"
        return []

    def fake_fetch_via_tikhub(cookie_str, *, max_pages=5, counts=20, api_key=None, log_callback=None, start_page=1):
        called["via"] = "tikhub"
        return []

    monkeypatch.setattr(collection_router.collection, "_fetch_via_jiji262", fake_fetch_via_jiji262)
    monkeypatch.setattr(collection_router.collection.tikhub_client, "fetch_user_collections", fake_fetch_via_tikhub)
    monkeypatch.setattr(collection_router.collection, "_enqueue_download",
                        lambda db, dl, bm_id, share: None)

    run_id = database.create_sync_run(
        db_path, 1, cid,
        max_pages=5, count_per_page=20,
        payload=json.dumps({"method": "tikhub"}),
    )
    collection_router.collection._do_sync(
        db_path, Path("/tmp/dl"), run_id,
        max_pages=5, count_per_page=20, api_key=None,
        method="tikhub",
    )
    assert called["via"] == "tikhub"


def test_do_sync_writes_error_on_jiji262_failure(setup_app, monkeypatch):
    """jiji262 路径抛异常时 run 应该写 failed + error 字段。"""
    client, db_path = setup_app
    r = client.post("/api/collection/cookies", json={"label": "x", "cookie": "long-cookie-string-here"})
    cid = r.json()["id"]

    def fake_fetch_via_jiji262_fail(cookie_str, *, max_pages=5, log_callback=None):
        raise RuntimeError("Cookie 解析后为空，请重新粘贴抖音网页版完整 Cookie")

    monkeypatch.setattr(collection_router.collection, "_fetch_via_jiji262", fake_fetch_via_jiji262_fail)
    monkeypatch.setattr(collection_router.collection, "_enqueue_download",
                        lambda db, dl, bm_id, share: None)

    run_id = database.create_sync_run(
        db_path, 1, cid,
        max_pages=5, count_per_page=20,
        payload=json.dumps({"method": "jiji262"}),
    )
    collection_router.collection._do_sync(
        db_path, Path("/tmp/dl"), run_id,
        max_pages=5, count_per_page=20, api_key=None,
        method="jiji262",
    )

    run = database.get_sync_run(db_path, run_id, user_id=1)
    assert run["status"] == "failed"
    assert "Cookie 解析后为空" in (run["error"] or ""), \
        f"应把 jiji262 异常写入 error，实际 {run['error']!r}"


# ─── jiji262_collect_browser 模块本身 ─────────────────────────


def test_default_repo_is_jiji262_clone():
    assert jiji262_collect_browser.DEFAULT_JIJI262_REPO == \
        Path.home() / ".local" / "share" / "douyin_collect" / "jiji262-douyin-downloader"


def test_parse_cookie_str_basic():
    out = jiji262_collect_browser._parse_cookie_str("a=1; b=2; c=3")
    assert out == {"a": "1", "b": "2", "c": "3"}


def test_parse_cookie_str_empty():
    assert jiji262_collect_browser._parse_cookie_str("") == {}
    assert jiji262_collect_browser._parse_cookie_str(None) == {}


def test_parse_cookie_str_value_with_equals():
    """value 含 = 只切第一个。"""
    out = jiji262_collect_browser._parse_cookie_str("a=1=2")
    assert out == {"a": "1=2"}


def test_parse_cookie_str_skips_empty_keys():
    """``=value`` 应该被跳过。"""
    out = jiji262_collect_browser._parse_cookie_str("a=1; =bad; c=3")
    assert "a" in out
    assert "" not in out
    assert out["c"] == "3"


def test_build_temp_config_includes_collect_settings():
    """临时配置应该包含手册 §3 必备字段。"""
    cfg = jiji262_collect_browser._build_temp_config(
        cookies={"ttwid": "x", "odin_tt": "y"},
        output_dir=Path("/tmp/o"),
    )
    # 必备字段都在
    for needed in (
        "link:", "https://www.douyin.com/user/self",
        "mode:", "- collect",
        "json: true",
        "video: false", "music: false", "cover: false", "avatar: false",
        "database: false",
        "browser_fallback:",
        "enabled: false",
        'ttwid: "x"',
    ):
        assert needed in cfg, f"缺字段: {needed}"


def test_build_temp_config_rejects_empty_cookies():
    """空 cookies 应该报错。"""
    with pytest.raises(jiji262_collect_browser._Jiji262CollectError, match="为空"):
        jiji262_collect_browser._build_temp_config(
            cookies={}, output_dir=Path("/tmp/o"),
        )


def test_build_temp_config_escapes_quotes():
    """value 里的引号必须 escape，避免 yaml 注入。"""
    cfg = jiji262_collect_browser._build_temp_config(
        cookies={"a": 'val"with"quote'},
        output_dir=Path("/tmp/o"),
    )
    assert 'val\\"with\\"quote' in cfg


def test_aweme_id_from_dir_name():
    """叶子目录名 ``{date}_{title}_{id}`` 末尾应是 15-20 位数字。"""
    assert jiji262_collect_browser._aweme_id_from_dir_name(
        "2026-10-04_我的标题_7688940704789237038"
    ) == "7688940704789237038"
    # 标题里含下划线也不算 — aweme_id 在最后
    assert jiji262_collect_browser._aweme_id_from_dir_name(
        "2026-10-04_标题_含_下划线_7688940704789237038"
    ) == "7688940704789237038"
    # 不在末尾的不算
    assert jiji262_collect_browser._aweme_id_from_dir_name("7688940704789237038_garbage") is None
    assert jiji262_collect_browser._aweme_id_from_dir_name("no-id-here") is None


def test_scan_metadata_jsons_dedup(tmp_path):
    """扫描应该去重并跳过无 aweme_id 的。"""
    json1 = tmp_path / "self" / "collect" / "2026_a_b_7688940704789237038"
    json2 = tmp_path / "self" / "collect" / "2026_c_d_7688940704789237038"  # dup id
    json3 = tmp_path / "self" / "collect" / "2026_e_f_1234567890123456789"
    for d in (json1, json2, json3):
        d.mkdir(parents=True, exist_ok=True)
    # json1 / json2: same id
    (json1 / "x_data.json").write_text(
        json.dumps({"aweme_id": "7688940704789237038", "desc": "first"})
    )
    (json2 / "y_data.json").write_text(
        json.dumps({"aweme_id": "7688940704789237038", "desc": "second"})
    )
    # json3: valid
    (json3 / "z_data.json").write_text(
        json.dumps({"aweme_id": "1234567890123456789", "desc": "third"})
    )
    # extra bad json
    (json1 / "broken_data.json").write_text("{not json")
    (json1 / "no_id_data.json").write_text(json.dumps({"desc": "no id here"}))

    items = jiji262_collect_browser._scan_metadata_jsons(tmp_path)
    ids = sorted(it["aweme_id"] for it in items)
    assert ids == ["1234567890123456789", "7688940704789237038"], f"应去重并跳过无 id，实际 {ids}"


def test_scan_metadata_jsons_empty_dir(tmp_path):
    assert jiji262_collect_browser._scan_metadata_jsons(tmp_path) == []
