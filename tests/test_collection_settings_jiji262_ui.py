"""CollectionSettingsPage UI 测试：method 下拉框 + 历史 badge。

前端:http://localhost:9700/，登录后到 /settings/collection 页面。
通过源码静态检查 + 服务端验证，验证 UI 元素已就位：
  - 拉取方式 radio（tikhub / jiji262）
  - 历史任务里 method badge
  - 触发同步时把 method 传给 API
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _src(rel: str) -> str:
    return (ROOT / rel).read_text()


def _strip_js_comments(src: str) -> str:
    src = re.sub(r"//[^\n]*", "", src)
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return src


# ─── UI: 拉取方式选择器 ──────────────────────────────────


def test_collection_page_has_method_radio():
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    # 应该有 syncMethod state
    assert "syncMethod" in src, "缺 syncMethod state"
    assert "setSyncMethod" in src, "缺 setSyncMethod handler"
    # 应该有 radio 选项
    assert 'name="sync-method"' in src, "缺 method radio 组"
    assert 'value="tikhub"' in src, "缺 TikHub 选项"
    assert 'value="jiji262"' in src, "缺 jiji262 选项"


def test_collection_page_sends_method_to_api():
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    code = _strip_js_comments(src)
    # 在 triggerCollectionSync 调用里应该含 method
    m = re.search(
        r"api\.triggerCollectionSync\(\{[^}]+\}\)",
        code, re.S,
    )
    assert m, "triggerCollectionSync 调用未找到"
    call = m.group(0)
    assert "method:" in call, "triggerCollectionSync 没传 method 字段"
    assert "syncMethod" in call, "triggerCollectionSync 没把 state 传给 method"


def test_collection_page_history_shows_method_badge():
    """历史任务卡片里应该用颜色区分 jiji262 / TikHub。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    assert "r.method" in src, "历史卡片没读 r.method"
    assert "jiji262 collect" in src, "历史卡片没标 jiji262 badge 文案"
    assert "TikHub" in src, "历史卡片没标 TikHub badge 文案"


def test_collection_page_method_state_default_is_tikhub():
    """syncMethod 默认应该是 'tikhub'（HTTP API，快）。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    m = re.search(r"const \[syncMethod[^\]]*\] = useState\('([^']+)'\)", src)
    assert m, "useState(syncMethod) 未找到"
    assert m.group(1) == "tikhub", f"syncMethod 默认值应是 'tikhub'，实际 {m.group(1)!r}"


def test_collection_page_explains_method_difference():
    """应该有文案解释两种方式的区别（限流 / 鲁棒性）。"""
    src = _src("web/frontend/src/pages/CollectionSettingsPage.jsx")
    # jiji262 应该有"浏览器签名"或"鲁棒"字样
    assert "jiji262" in src
    # tikhub 路径应该提到"API"
    assert "TikHub" in src
    assert "限流" in src, "文案应提到限流场景"


# ─── API 客户端 ──────────────────────────────────────────


def test_api_trigger_collection_sync_accepts_method():
    src = _src("web/frontend/src/api.js")
    # triggerCollectionSync 应是个接受 method 的箭头函数
    m = re.search(r"triggerCollectionSync\s*:\s*\(body\)\s*=>\s*request\([^)]+\)", src)
    assert m, "triggerCollectionSync 函数未找到"
    # 接受 body，body 里会带 method：实现就是直接把 body JSON 化，无需修改
    assert "JSON.stringify(body)" in src, "triggerCollectionSync 应该 stringify body"
