"""测试导入导出所有 6 种格式。"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import importer  # noqa: E402

SAMPLE = {
    "title": "测试书签",
    "url": "https://example.com/1",
    "description": "desc",
    "image_url": "https://example.com/1.png",
}


def _check_export(data: bytes, fmt: str):
    assert data, f"{fmt} returned empty"
    if fmt == "json":
        items = json.loads(data)
        assert isinstance(items, list)
        assert any(it["url"] == SAMPLE["url"] for it in items)
    elif fmt == "csv":
        assert "title,url" in data.decode("utf-8")
        assert "测试书签" in data.decode("utf-8")
    elif fmt == "pocket":
        text = data.decode("utf-8")
        assert "title,url,time_added,tags" in text
    elif fmt == "markdown":
        text = data.decode("utf-8")
        assert "[测试书签](https://example.com/1)" in text
    elif fmt == "netscape":
        text = data.decode("utf-8")
        assert "<!DOCTYPE NETSCAPE-Bookmark-file-1>" in text
        assert "https://example.com/1" in text
    elif fmt == "karakeep":
        d = json.loads(data)
        assert d.get("version") == 1
        assert d.get("bookmarks")


def test_export_all_formats():
    rows = [SAMPLE]
    for fmt in ["json", "csv", "pocket", "markdown", "netscape", "karakeep"]:
        data, media_type, filename = importer.export(rows, fmt)
        assert media_type, f"{fmt} no media_type"
        assert filename, f"{fmt} no filename"
        _check_export(data, fmt)


def test_import_json():
    data = json.dumps([SAMPLE, SAMPLE], ensure_ascii=False).encode()
    items = importer.import_(data, "json")
    assert len(items) == 2
    assert items[0]["url"] == SAMPLE["url"]


def test_import_pocket_csv():
    csv = "title,url,time_added,tags\nT1,https://example.com/a,2025-01-01,tag1\nT2,https://example.com/b,2025-01-02,tag2\n"
    items = importer.import_(csv.encode(), "pocket")
    assert len(items) == 2
    assert items[0]["tags"] == ["tag1"]
    assert items[1]["tags"] == ["tag2"]


def test_import_netscape_html():
    html = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<DT><A HREF="https://example.com/x">Title X</A>
<DD>Description X
<DT><A HREF="https://example.com/y">Title Y</A>"""
    items = importer.import_(html.encode(), "netscape")
    assert len(items) == 2
    assert items[0]["title"] == "Title X"
    assert items[0]["description"] == "Description X"


def test_import_skips_no_url():
    data = json.dumps([{"title": "no url"}]).encode()
    items = importer.import_(data, "json")
    assert items == []


def test_sample_all_formats():
    for fmt in ["json", "csv", "pocket", "html", "markdown", "karakeep", "netscape"]:
        data, mt, fn = importer.sample(fmt)
        assert data
        assert mt


if __name__ == "__main__":
    test_export_all_formats()
    test_import_json()
    test_import_pocket_csv()
    test_import_netscape_html()
    test_import_skips_no_url()
    test_sample_all_formats()
    print("✓ test_importer all passed")
