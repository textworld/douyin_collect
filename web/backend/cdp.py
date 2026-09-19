"""Chrome DevTools Protocol 客户端。

通过 web-access skill 的 CDP Proxy（默认 http://localhost:3456）连接用户日常 Chrome，
自动 await 页面加载并提取 <title> / og:image / og:description。

Proxy 不可达时降级为纯 HTTP requests（也能拿到 og 标签，区别在于：
  - CDP 渲染 JS 后的 og 标签（部分 SPA 站点）
  - HTTP 只能拿原始 HTML 中的 og 标签
多数情况下 og 标签是服务端渲染的，HTTP 足够。
"""

from __future__ import annotations

import logging
import os
import re
from urllib.parse import urlparse

import requests

log = logging.getLogger(__name__)


CDP_PROXY_URL = os.environ.get("CDP_PROXY_URL", "http://localhost:3456")
CDP_TIMEOUT_NAV = 20      # 新建 tab 后等待加载的最长时间（秒）
CDP_TIMEOUT_EVAL = 10
CDP_OPEN_TTL = 60         # 创建后超过这个时间没活跃的 tab，CDP proxy 也会自动回收


# ─── 底层 CDP proxy 调用 ─────────────────────────────────────

def _cdp_post(path: str, body: str = "", timeout: int = 15) -> dict | None:
    """POST 到 CDP proxy，body 走 raw。失败返回 None（proxy 未启动）。"""
    try:
        r = requests.post(
            f"{CDP_PROXY_URL}{path}",
            data=body.encode("utf-8") if body else None,
            timeout=timeout,
        )
        if r.status_code != 200:
            log.warning("CDP %s returned %s: %s", path, r.status_code, r.text[:200])
            return None
        return r.json()
    except requests.RequestException as e:
        log.info("CDP proxy 不可达 %s: %s", path, e)
        return None


def _cdp_get(path: str, timeout: int = 10) -> dict | None:
    try:
        r = requests.get(f"{CDP_PROXY_URL}{path}", timeout=timeout)
        if r.status_code != 200:
            return None
        return r.json()
    except requests.RequestException as e:
        log.info("CDP proxy 不可达 %s: %s", path, e)
        return None


def cdp_available() -> bool:
    """CDP proxy 是否在运行。"""
    return _cdp_get("/health", timeout=3) is not None


# ─── 抓取元数据 ─────────────────────────────────────────────

_META_JS = r"""
(function() {
    function pickMeta(propList) {
        for (var i = 0; i < propList.length; i++) {
            var sel = 'meta[property="' + propList[i] + '"], meta[name="' + propList[i] + '"]';
            var el = document.querySelector(sel);
            if (el && el.content) return el.content;
        }
        return '';
    }
    var desc = pickMeta(['og:description', 'twitter:description', 'description']);
    if (!desc) {
        var p = document.querySelector('p');
        if (p) desc = (p.innerText || '').trim().slice(0, 240);
    }
    return JSON.stringify({
        title: document.title || '',
        description: desc,
        image: pickMeta(['og:image', 'twitter:image', 'twitter:image:src']),
        favicon: (function() {
            var link = document.querySelector('link[rel*="icon"]');
            return link ? link.href : '';
        })(),
        canonical: (function() {
            var link = document.querySelector('link[rel="canonical"]');
            return link ? link.href : location.href;
        })(),
    });
})()
"""


def _fetch_via_cdp(url: str) -> dict | None:
    """通过 CDP proxy 抓取页面 metadata。"""
    log.info("CDP fetch: %s", url)
    new = _cdp_post("/new", url, timeout=CDP_TIMEOUT_NAV)
    if not new or "targetId" not in new:
        return None
    target_id = new["targetId"]
    try:
        resp = _cdp_post(f"/eval?target={target_id}", _META_JS, timeout=CDP_TIMEOUT_EVAL)
        if not resp or "value" not in resp:
            return None
        import json as _json
        data = _json.loads(resp["value"])
        return _normalize_meta(url, data)
    finally:
        # 关掉我们自己创建的 tab
        try:
            requests.get(f"{CDP_PROXY_URL}/close?target={target_id}", timeout=5)
        except requests.RequestException:
            pass


# ─── HTTP 降级 ───────────────────────────────────────────────

_OG_PATTERNS = [
    (r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', "description"),
    (r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', "description"),
    (r'<meta[^>]+name=["\']twitter:description["\'][^>]+content=["\']([^"\']+)["\']', "description"),
    (r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', "image"),
    (r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']', "image"),
    (r'<meta[^>]+name=["\']twitter:image:src["\'][^>]+content=["\']([^"\']+)["\']', "image"),
    (r'<link[^>]+rel=["\']icon["\'][^>]+href=["\']([^"\']+)["\']', "favicon"),
    (r'<link[^>]+rel=["\']shortcut icon["\'][^>]+href=["\']([^"\']+)["\']', "favicon"),
    (r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']', "canonical"),
]


def _fetch_via_http(url: str) -> dict | None:
    log.info("HTTP fallback fetch: %s", url)
    try:
        r = requests.get(
            url,
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0 (DouyinCollectBot/0.1)"},
            allow_redirects=True,
        )
        r.raise_for_status()
    except requests.RequestException as e:
        log.warning("HTTP fetch failed %s: %s", url, e)
        return None
    html = r.text

    out: dict = {"title": "", "description": "", "image": "", "favicon": "", "canonical": url}
    # title
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.DOTALL | re.IGNORECASE)
    if m:
        out["title"] = re.sub(r"\s+", " ", m.group(1)).strip()

    for pat, key in _OG_PATTERNS:
        if out.get(key):
            continue
        m = re.search(pat, html, re.IGNORECASE)
        if m:
            out[key] = m.group(1).strip()

    return _normalize_meta(url, out)


# ─── 公共入口 ────────────────────────────────────────────────

def fetch_metadata(url: str) -> dict:
    """抓取页面 metadata。优先 CDP，失败降级 HTTP。再失败返回空 metadata。

    返回字段：title, description, image, favicon, canonical, source_domain, method。
    """
    if not url:
        return _normalize_meta("", {})

    meta: dict | None = None
    method = "none"

    if cdp_available():
        try:
            meta = _fetch_via_cdp(url)
            if meta:
                method = "cdp"
        except Exception as e:
            log.warning("CDP fetch crashed: %s", e)

    if not meta:
        meta = _fetch_via_http(url)
        if meta:
            method = "http"

    if not meta:
        meta = {"title": "", "description": "", "image": "", "favicon": "", "canonical": url}

    meta["method"] = method
    meta["url"] = url
    return meta


def _normalize_meta(original_url: str, data: dict) -> dict:
    """提取 source_domain，补齐 canonical 等字段。"""
    parsed = urlparse(data.get("canonical") or original_url or "")
    return {
        "title": (data.get("title") or "").strip()[:500],
        "description": (data.get("description") or "").strip()[:1000],
        "image": (data.get("image") or "").strip(),
        "favicon": (data.get("favicon") or "").strip(),
        "canonical": (data.get("canonical") or original_url or "").strip(),
        "source_domain": parsed.netloc,
    }
