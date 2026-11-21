"""验证默认 method 是 jiji262 而不是 tikhub。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def test_schema_default_method_is_jiji262():
    from web.backend.schemas import BookmarkIn, TaskIn
    bi = BookmarkIn(share="https://www.douyin.com/video/123", type="video")
    assert bi.method == "jiji262", f"BookmarkIn.method default 应该是 'jiji262', got {bi.method!r}"
    ti = TaskIn(share="https://www.douyin.com/video/123")
    assert ti.method == "jiji262", f"TaskIn.method default 应该是 'jiji262', got {ti.method!r}"


def test_database_create_download_task_default_method():
    import inspect

    from web.backend.database import create_download_task
    sig = inspect.signature(create_download_task)
    default = sig.parameters["method"].default
    assert default == "jiji262", f"create_download_task 默认 method 应是 'jiji262', got {default!r}"


def test_agent_default_method_is_jiji262():
    """agents/agent.py 默认 method 应是 jiji262。"""
    p = ROOT / "agents" / "agent.py"
    src = p.read_text()
    assert 'method = task.get("method") or "jiji262"' in src, \
        "agents/agent.py 缺少默认 method='jiji262'"
    # 不能用 tikhub 作为默认
    assert 'method = task.get("method") or "tikhub"' not in src, \
        "agents/agent.py 还有 'tikhub' 默认值"


def test_bookmarks_router_default_method_is_jiji262():
    """routers/bookmarks.py 所有兜底默认值应是 jiji262。"""
    p = ROOT / "web" / "backend" / "routers" / "bookmarks.py"
    src = p.read_text()
    # 不应该再有 "tikhub" 字面量
    assert '"tikhub"' not in src, "routers/bookmarks.py 仍有 \"tikhub\" 默认值"


def test_jobs_router_default_method_is_jiji262():
    p = ROOT / "web" / "backend" / "routers" / "jobs.py"
    src = p.read_text()
    assert 'or "tikhub"' not in src, "routers/jobs.py 仍有 tikhub 兜底"


def test_jobs_retry_endpoint_uses_jiji262():
    """POST /api/jobs/{id}/retry 重试时强制用 jiji262，不沿用 bookmark.method。

    原因：jiji262 是当前唯一靠谱的下载路径，TikHub 限流下会 400。
    """
    import re
    p = ROOT / "web" / "backend" / "routers" / "jobs.py"
    src = p.read_text()
    # 抽出 retry_job 函数的函数体
    m = re.search(r"def retry_job.*?(?=\n@router\.|\n#\u2500|\Z)", src, re.S)
    assert m, "retry_job 函数体未找到"
    body = m.group(0)
    # 不应再调 ``bm.get(\"method\") or \"jiji262\"``
    assert 'bm.get("method") or "jiji262"' not in body, \
        "retry_job 还在调 bm.get('method')，应重试强制用 jiji262"
    # 应硬编码成 "jiji262"
    assert '"jiji262"' in body, "retry_job 应显式用 'jiji262'"


def test_bookmarks_redownload_endpoint_uses_jiji262():
    """POST /api/bookmarks/{id}/redownload 重下载时强制用 jiji262。

    即使 bookmark.method=='tikhub' 也改用 jiji262——与 retry_job 保持一致语义。
    """
    import re
    p = ROOT / "web" / "backend" / "routers" / "bookmarks.py"
    src = p.read_text()
    m = re.search(r"def redownload.*?(?=\n@router\.|\n#\u2500|\Z)", src, re.S)
    assert m, "redownload 函数体未找到"
    body = m.group(0)
    # 不应再调 ``row.get(\"method\") or \"jiji262\"``
    assert 'row.get("method") or "jiji262"' not in body, \
        "redownload 还在用 row.get('method')，应重试强制用 jiji262"
    # bg.add_task 调用里应有硬编码的 "jiji262" 参数
    assert '"jiji262"' in body, "redownload 应显式传 'jiji262' 给 process_video_download"


def test_collection_default_method_is_coherent():
    """收藏同步默认 method 要全链路一致（tikhub 是收藏列表的默认后端）。

    注意：单视频下载默认是 jiji262，但「收藏列表拉取」默认是 tikhub——
    前端 CollectionSettingsPage 的 radio 默认值、SyncRunIn schema、
    collection.py 函数签名三处必须一致，否则 UI 传的和后端跑的会分叉。
    """
    import inspect

    from web.backend import collection
    from web.backend.schemas import SyncRunIn

    schema_default = SyncRunIn.model_fields["method"].default
    sig_default = inspect.signature(collection.sync_collection).parameters["method"].default
    do_sync_default = inspect.signature(collection._do_sync).parameters["method"].default
    assert schema_default == sig_default == do_sync_default, (
        f"收藏同步默认 method 不一致: schema={schema_default!r} "
        f"sync_collection={sig_default!r} _do_sync={do_sync_default!r}"
    )


def test_mcp_server_default_method_is_jiji262():
    p = ROOT / "web" / "backend" / "mcp_server.py"
    src = p.read_text()
    assert 'method="tikhub"' not in src, "mcp_server.py 仍有 method=tikhub"


def test_douyin_download_cli_default_method():
    """CLI --method 默认应是 jiji262。"""
    src = (ROOT / "douyin_download.py").read_text()
    # 不绑定引号风格（default="jiji262" / default='jiji262' 都算过）
    assert re.search(r'''default=["']jiji262["']''', src), \
        "douyin_download.py CLI --method default 应是 'jiji262'"
    assert "'jiji262'" in src or '"jiji262"' in src, \
        "douyin_download.py CLI --method choices 应包含 'jiji262'"
