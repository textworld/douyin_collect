"""导入导出：支持 Pocket CSV / Raindrop JSON / Karakeep JSON / Netscape HTML / 自家 JSON / Markdown。"""

from __future__ import annotations

import csv
import io
import json
import re
from xml.sax.saxutils import escape

# ─── Export ─────────────────────────────────────────────────

def _safe_filename(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:80]


def _row_to_dict(row: dict) -> dict:
    """统一从 BookmarkView row 抽出导出字段。"""
    return {
        "title": row.get("title") or row.get("url") or "",
        "url": row.get("url") or "",
        "description": row.get("description") or "",
        "image_url": row.get("image_url") or "",
        "type": row.get("type") or "link",
        "tags": [t["name"] for t in (row.get("tags") or [])],
        "created_at": row.get("created_at"),
        "source_domain": row.get("source_domain") or "",
    }


def export(rows: list[dict], fmt: str) -> tuple[bytes, str, str]:
    items = [_row_to_dict(r) for r in rows]
    if fmt == "json":
        content = json.dumps(items, ensure_ascii=False, indent=2).encode("utf-8")
        return content, "application/json", "bookmarks.json"
    if fmt == "csv":
        buf = io.StringIO()
        fields = ["title", "url", "description", "tags", "type", "created_at"]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for it in items:
            row = {**it, "tags": ",".join(it.get("tags") or [])}
            writer.writerow(row)
        return buf.getvalue().encode("utf-8"), "text/csv", "bookmarks.csv"
    if fmt == "pocket":
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=["title", "url", "time_added", "tags"])
        writer.writeheader()
        for it in items:
            writer.writerow({
                "title": it["title"],
                "url": it["url"],
                "time_added": it["created_at"] or "",
                "tags": ",".join(it["tags"]),
            })
        return buf.getvalue().encode("utf-8"), "text/csv", "pocket.csv"
    if fmt == "markdown":
        lines = ["# 拾光 书签导出\n"]
        for it in items:
            t = it["title"] or it["url"]
            lines.append(f"- [{t}]({it['url']})" if it["url"] else f"- {t}")
            if it["description"]:
                lines.append(f"  - {it['description'][:200]}")
            if it["tags"]:
                lines.append(f"  - `#{' #'.join(it['tags'])}`")
        return ("\n".join(lines) + "\n").encode("utf-8"), "text/markdown", "bookmarks.md"
    if fmt == "netscape":
        lines = ["<!DOCTYPE NETSCAPE-Bookmark-file-1>", '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
                 "<TITLE>Bookmarks</TITLE>", "<H1>Bookmarks</H1>", "<DL><p>"]
        for it in items:
            url = it["url"] or "about:blank"
            lines.append(f'<DT><A HREF="{escape(url)}">{escape(it["title"])}</A>')
            if it["description"]:
                lines.append(f'<DD>{escape(it["description"])}')
        lines.append("</DL><p>")
        return ("\n".join(lines)).encode("utf-8"), "text/html", "bookmarks.html"
    if fmt == "karakeep":
        content = json.dumps({"version": 1, "bookmarks": items}, ensure_ascii=False, indent=2).encode("utf-8")
        return content, "application/json", "karakeep.json"
    raise ValueError(f"unsupported format: {fmt}")


# ─── Import ──────────────────────────────────────────────

def _parse_html_bookmarks(html: str) -> list[dict]:
    items: list[dict] = []
    # Netscape: <DT><A HREF="...">title</A>\n<DD>desc?
    for m in re.finditer(
        r'<A\s+HREF="([^"]+)"[^>]*>(.*?)</A>(?:\s*<DD>\s*([^<]*))?',
        html, re.IGNORECASE | re.DOTALL,
    ):
        url, title, desc = m.group(1), m.group(2), m.group(3) or ""
        items.append({"url": url, "title": _strip_tags(title), "description": _strip_tags(desc)})
    return items


_TAG_RE = re.compile(r"<[^>]+>")


def _strip_tags(s: str) -> str:
    return _TAG_RE.sub("", s).strip()


def _parse_pocket_csv(text: str) -> list[dict]:
    items: list[dict] = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        items.append({
            "url": row.get("url") or "",
            "title": row.get("title") or "",
            "description": "",
            "tags": [t.strip() for t in (row.get("tags") or "").split(",") if t.strip()],
        })
    return items


def _parse_karakeep_json(text: str) -> list[dict]:
    data = json.loads(text)
    return data.get("bookmarks", []) or []


def _parse_json(text: str) -> list[dict]:
    data = json.loads(text)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("bookmarks") or data.get("items") or []
    return []


def import_(raw: bytes, fmt: str) -> list[dict]:
    text = raw.decode("utf-8", errors="replace")
    if fmt == "json":
        items = _parse_json(text)
    elif fmt == "karakeep":
        items = _parse_karakeep_json(text)
    elif fmt == "pocket":
        items = _parse_pocket_csv(text)
    elif fmt in ("html", "netscape"):
        items = _parse_html_bookmarks(text)
    elif fmt == "markdown":
        items = []
        for line in text.splitlines():
            m = re.match(r"-\s+\[(.+?)\]\((.+?)\)", line)
            if m:
                items.append({"title": m.group(1), "url": m.group(2)})
    elif fmt == "csv":
        reader = csv.DictReader(io.StringIO(text))
        items = [{"title": r.get("title", ""), "url": r.get("url", ""),
                  "description": r.get("description", ""),
                  "tags": [t.strip() for t in (r.get("tags") or "").split(",") if t.strip()]}
                 for r in reader]
    else:
        raise ValueError(f"unsupported format: {fmt}")

    # 标准化输出（保留 tags 以便调用者可选设置）
    out: list[dict] = []
    for it in items:
        if not it.get("url"):
            continue
        out.append({
            "url": it["url"],
            "title": it.get("title"),
            "description": it.get("description"),
            "image_url": it.get("image_url"),
            "type": it.get("type", "link"),
            "source_domain": it.get("source_domain") or "",
            "tags": it.get("tags", []),
        })
    return out


# ─── Samples ────────────────────────────────────────────

def sample(fmt: str) -> tuple[bytes, str, str]:
    _samples = {
        "json": ([{"title": "示例标题", "url": "https://example.com", "description": "示例描述", "type": "link"}], "application/json", "sample.json"),
        "csv": (None, "text/csv", "sample.csv"),
        "pocket": (None, "text/csv", "sample-pocket.csv"),
        "html": (None, "text/html", "sample.html"),
        "markdown": (None, "text/markdown", "sample.md"),
        "karakeep": ([{"version": 1, "bookmarks": [{"title": "示例", "url": "https://example.com"}]}], "application/json", "sample-karakeep.json"),
    }
    if fmt in ("html", "netscape"):
        body = ('<!DOCTYPE NETSCAPE-Bookmark-file-1>\n<TITLE>Bookmarks</TITLE>\n'
                '<H1>Bookmarks</H1>\n<DL><p>\n'
                '<DT><A HREF="https://example.com">示例书签</A>\n'
                '<DD>示例描述\n</DL><p>')
        return body.encode("utf-8"), "text/html", "sample.html"
    if fmt == "csv":
        body = "title,url,description,tags,type\n示例,https://example.com,desc,tag1,link\n"
        return body.encode("utf-8"), "text/csv", "sample.csv"
    if fmt == "pocket":
        body = "title,url,time_added,tags\n示例,https://example.com,2025-01-01,tag1\n"
        return body.encode("utf-8"), "text/csv", "sample-pocket.csv"
    if fmt == "markdown":
        body = "# 示例\n\n- [示例](https://example.com)\n"
        return body.encode("utf-8"), "text/markdown", "sample.md"
    if fmt == "karakeep":
        body = json.dumps({"version": 1, "bookmarks": [{"title": "示例", "url": "https://example.com"}]}, ensure_ascii=False, indent=2)
        return body.encode("utf-8"), "application/json", "sample-karakeep.json"
    if fmt == "json":
        body = json.dumps([{"title": "示例", "url": "https://example.com", "description": "示例"}], ensure_ascii=False, indent=2)
        return body.encode("utf-8"), "application/json", "sample.json"
    raise ValueError(fmt)
