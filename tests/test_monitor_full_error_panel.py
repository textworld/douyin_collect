"""回归测试：监控中心失败任务显示 full_error 面板。

模拟前端 JSX 渲染逻辑里 `expandedJob?.status === 'failed' && ...` 这条分支：
1. expandedJob 必须能从 jobs 列表里被找到（不是 undefined）
2. 失败任务展开时，full_error 面板必须被渲染
3. 老 job (full_error=null) 也要展示"无 full_error"提示而不是静默失败
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def test_jobs_monitor_page_declares_expandedJob():
    """源码里必须有 expandedJob = jobs.find(...) 这一行，否则完整错误面板永远不显示。"""
    src_path = ROOT / "web/frontend/src/pages/JobsMonitorPage.jsx"
    src = src_path.read_text()

    # 必须有 expandedJob 的声明
    assert re.search(r"const\s+expandedJob\s*=\s*", src), \
        "JobsMonitorPage.jsx 缺少 `expandedJob` 声明，🐞 完整错误面板不会渲染"

    # 必须从 jobs 里 find
    assert "jobs.find" in src or "jobs.filter" in src, \
        "expandedJob 没从 jobs 列表里查找"


def test_jobs_monitor_page_renders_full_error_for_failed():
    """失败任务必须渲染 full_error 面板，并且默认展开（无需再点击）。"""
    src_path = ROOT / "web/frontend/src/pages/JobsMonitorPage.jsx"
    src = src_path.read_text()

    # 必须有 status === 'failed' 的判断
    assert "status === 'failed'" in src, \
        "未找到失败任务判断条件"

    # 必须引用 full_error
    assert "full_error" in src, \
        "未找到 full_error 引用"

    # 必须默认展开：open 属性硬编码为 true，无需点击
    assert re.search(r'<details\s+className="monitor-full-error"\s+open>', src), \
        "失败任务完整错误面板未默认展开，用户看不到 traceback"


def test_jobs_monitor_page_handles_null_full_error():
    """full_error 为 null 时也要给提示，不能静默失败。"""
    src_path = ROOT / "web/frontend/src/pages/JobsMonitorPage.jsx"
    src = src_path.read_text()

    # 必须有 "无 full_error" 或类似兜底文案
    assert "无 full_error" in src or "full_error 为空" in src or "老 job" in src, \
        "full_error 为空时没有兜底文案，用户体验差"


def test_built_bundle_contains_full_error_string():
    """构建产物里必须包含中文标签（需要先 npm run build；CI 会跑）。"""
    dist_dir = ROOT / "web/frontend/dist/assets"
    if not dist_dir.exists():
        pytest.skip(f"前端 dist 未构建（本地可跑 npm run build 后再测）: {dist_dir}")

    # 找最新生成的 index-*.js
    js_bundles = sorted(dist_dir.glob("index-*.js"))
    assert js_bundles, f"找不到 index-*.js bundle: {dist_dir}"

    bundle_text = "".join(b.read_text() for b in js_bundles)
    assert "完整错误" in bundle_text, "bundle 里没有 '完整错误' 中文标签，构建可能没刷新"
    # 新增：bundle 里必须存在 open 属性硬编码为 true
    assert 'open' in bundle_text, "bundle 里没有 open 属性，面板可能不会默认展开"


def test_jobs_router_returns_full_error_in_api(monkeypatch):
    """API 必须返回 full_error 字段（回归）。"""
    import shutil
    import tempfile
    from pathlib import Path

    import pytest
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")

    from fastapi.testclient import TestClient

    from web.backend import app as app_module
    from web.backend import auth, database, deps
    from web.backend.routers import jobs as jobs_router

    tmp = Path(tempfile.mkdtemp(prefix="full_err_panel_"))
    db_path = tmp / "test.db"
    database.init_db(db_path)

    # 改 DB_PATH —— 用 monkeypatch 保证测试结束后还原。
    # 直接赋值会在测试结束后残留，把后续测试指向已删除的 tmp 目录
    # （典型症状：后续测试报 "no such table"）。
    for mod in (deps, jobs_router, app_module):
        monkeypatch.setattr(mod, "DB_PATH", db_path)

    try:
        # 创建用户 + 登录
        uid = database.create_user(db_path, "tester", auth.hash_password("test123"))
        token = auth.make_token(user_id=uid)

        client = TestClient(app_module.app)
        client.cookies.set(auth.COOKIE_NAME, token)

        # 创建失败 job + full_error
        database.create_job(db_path, {
            "id": "j001",
            "kind": "download",
            "bookmark_id": 1,
            "payload": None,
            "status": "failed",
            "progress": 0,
        })
        database.update_job(
            db_path, "j001",
            error="short err",
            full_error="LONG TRACEBACK\n" * 200,
        )

        # GET /api/jobs/{id} 应该返回 full_error
        r = client.get("/api/jobs/j001")
        assert r.status_code == 200
        body = r.json()
        assert "full_error" in body, f"API 返回里没有 full_error 字段: {body.keys()}"
        assert body["full_error"] is not None
        assert "LONG TRACEBACK" in body["full_error"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
