"""Source-level tests for download-status badges in BookmarkCard / BookmarkDetail / HomePage."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _src(rel: str) -> str:
    return (ROOT / rel).read_text()


def _strip_js_comments(src: str) -> str:
    """删掉 // 行注释 和 /* 块注释，方便后续断言只看代码逻辑。"""
    src = re.sub(r"//[^\n]*", "", src)
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return src


def _strip_py_docstrings(src: str) -> str:
    """删掉三引号 docstring（保留单双引号字符串）。"""
    return re.sub(r'"""[\s\S]*?"""', '', src)


# ─── BookmarkCard ──────────────────────────────────────


def test_bookmark_card_uses_compute_status_helper():
    src = _src("web/frontend/src/components/BookmarkCard.jsx")
    assert "function computeStatus" in src, "BookmarkCard.jsx 缺 computeStatus 函数"
    # 返回值含 state + className
    assert "state:" in src
    assert "className:" in src
    # 六种状态全部覆盖
    for state in ("'cloud'", "'local'", "'downloading'", "'failed'", "'pending'", "'idle'"):
        assert state in src, f"computeStatus 缺状态 {state}"


def test_bookmark_card_renders_status_badge_in_thumb():
    src = _src("web/frontend/src/components/BookmarkCard.jsx")
    assert "status-badge" in src, "BookmarkCard.jsx 缺 .status-badge 节点"
    assert "status.state !== 'idle'" in src, "BookmarkCard 应只在非 idle 时显示 badge"
    assert "status.className" in src, "BookmarkCard 没把 className 拼到 badge"


def test_bookmark_card_prioritizes_running_job_over_content():
    """job=running 状态应优先于 oss_url/content_path（即使有云上文件，仍显示下载中）。"""
    src = _src("web/frontend/src/components/BookmarkCard.jsx")
    # 新语义：先看 running/pending，再看 oss_url（cloud），再看 content_path（local），最后 failed
    idx_running = src.find("'running' || job.status === 'pending'")
    idx_oss = src.find("bookmark.oss_url")
    idx_content = src.find("bookmark.content_path")
    idx_failed = src.find("job.status === 'failed'")
    assert -1 < idx_running < idx_oss, \
        "computeStatus 状态判定顺序不对：running > oss_url"
    assert -1 < idx_oss < idx_content, \
        "computeStatus 状态判定顺序不对：oss_url > content_path"
    assert -1 < idx_content < idx_failed, \
        "computeStatus 状态判定顺序不对：content_path > failed"


def test_bookmark_card_cloud_only_checks_oss_url():
    """cloud 仅看 oss_url，不看 local_released。

    直接检查 BookmarkCard.jsx 源码：computeStatus 函数体里不应把
    local_released 当成 cloud 的判据。说明文档里允许提到，但条件分支里不应出现。
    """
    src = _src("web/frontend/src/components/BookmarkCard.jsx")
    code_only = _strip_js_comments(src)
    # 抽取 computeStatus 函数体（从 function 起到下一个独立 ^} 标记）
    m = re.search(r"function computeStatus\(.*?\n\}\n", code_only, re.S)
    assert m, "computeStatus 函数体未找到"
    body = m.group(0)
    # body 里不应有 local_released（条件分支里）
    assert "local_released" not in body, \
        "computeStatus 不应再用 local_released 区分 cloud/local——cloud 仅看 oss_url"


def test_bookmark_card_status_priority_matches_backend():
    """前后端状态判定优先级应一致：downloading > cloud > local > failed > pending。"""
    front = _src("web/frontend/src/components/BookmarkCard.jsx")
    back = _src("web/backend/routers/bookmarks.py")
    # 前端：检查顺序
    idx_running_front = front.find("'running' || job.status === 'pending'")
    idx_oss_front = front.find("bookmark.oss_url")
    idx_content_front = front.find("bookmark.content_path")
    idx_failed_front = front.find("job.status === 'failed'")
    assert -1 < idx_running_front < idx_oss_front < idx_content_front < idx_failed_front
    # 后端：_classify_status 也是同样顺序
    assert 'if last_job_status in ("running", "pending"):' in back
    assert 'if bookmark.get("oss_url"):' in back
    assert 'if bookmark.get("content_path"):' in back
    assert 'if last_job_status == "failed":' in back
    # 后端不再依赖 local_released
    back_code = _strip_js_comments(back)  # noqa  — Python 没有 // 注释，这一行对 Python 文件无影响
    # Python 源码里 'local_released' 这个字符串出现很多次（DB 字段名、API response 等都正常），
    # 这里只检查 _classify_status 函数体本身
    back_clean = _strip_py_docstrings(back)
    m = re.search(r'def _classify_status.*?return "pending"', back_clean, re.S)
    assert m, "_classify_status 函数体未找到"
    body = m.group(0)
    assert "local_released" not in body, \
        "_classify_status 不应再依赖 local_released"


# ─── BookmarkDetail ──────────────────────────────────────


def test_bookmark_detail_takes_job_prop():
    src = _src("web/frontend/src/components/BookmarkDetail.jsx")
    assert "job," in src, "BookmarkDetail 没接收 job prop"
    assert "job={jobMap[active.id]}" in _src("web/frontend/src/pages/HomePage.jsx"), \
        "HomePage 没把 jobMap[active.id] 传给 BookmarkDetail"


def test_bookmark_detail_renders_status_badge_in_header():
    src = _src("web/frontend/src/components/BookmarkDetail.jsx")
    assert "statusInfo" in src, "BookmarkDetail 缺 statusInfo"
    assert "detail-header-badge" in src, "BookmarkDetail header 缺 detail-header-badge 类"


def test_bookmark_detail_status_uses_oss_url_for_cloud():
    """BookmarkDetail.statusInfo 也应该只用 oss_url 判 cloud，不用 local_released。"""
    src = _src("web/frontend/src/components/BookmarkDetail.jsx")
    code_only = _strip_js_comments(src)
    m = re.search(r"const statusInfo = useMemo.*?\}, \[bookmark, job\]\)", code_only, re.S)
    assert m, "statusInfo useMemo 体未找到"
    body = m.group(0)
    assert "local_released" not in body, \
        "BookmarkDetail statusInfo 不应再依赖 local_released"


# ─── HomePage ListView ──────────────────────────────────


def test_homepage_list_view_renders_status_pill():
    src = _src("web/frontend/src/pages/HomePage.jsx")
    assert "statusLabel" in src and "statusClass" in src, \
        "HomePage ListView 缺 statusLabel/statusClass"
    assert "status-badge status-badge-sm" in src, \
        "HomePage ListView 没渲染 .status-badge.status-badge-sm"


# ─── CSS ─────────────────────────────────────────────────


def test_app_css_has_status_badge_styles():
    src = _src("web/frontend/src/App.css")
    # 通用 status-badge
    assert ".status-badge {" in src
    # 五种颜色
    for cls in (".status-cloud", ".status-local", ".status-downloading",
                ".status-failed", ".status-pending"):
        assert cls in src, f"App.css 缺 {cls}"
    # 详情页 header 专属
    assert ".detail-header-badge" in src, "App.css 缺 .detail-header-badge 详情页专属样式"
    # ListView 小尺寸
    assert ".status-badge-sm" in src, "App.css 缺 .status-badge-sm"
    # 下载中的呼吸动画
    assert "status-pulse" in src, "App.css 缺 status-pulse 动画"


def test_status_priority_order_in_css():
    """确认 CSS 里各类状态的优先级顺序——cloud 应该是绿色（成功语义）。"""
    src = _src("web/frontend/src/App.css")
    rules = {}
    for m in re.finditer(r"^\.status-(\w+)\s*\{[^}]*background:\s*(rgba\([^)]+\)|#[0-9a-fA-F]+)",
                          src, re.M):
        rules[m.group(1)] = m.group(2)
    assert "cloud" in rules, ".status-cloud 没设 background"
    # 绿色：rgba(34, 197, 94, ...)
    assert "34, 197, 94" in rules["cloud"], f".status-cloud 不是绿色（{rules['cloud']!r}）"
    assert "failed" in rules, ".status-failed 没设 background"
    # 红色：rgba(239, 68, 68, ...)
    assert "239, 68, 68" in rules["failed"], f".status-failed 不是红色（{rules['failed']!r}）"
    # 黄色：下载中
    assert "downloading" in rules, ".status-downloading 没设 background"
    assert "234, 179, 8" in rules["downloading"], \
        f".status-downloading 不是黄色（{rules['downloading']!r}）"
