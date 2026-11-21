"""测试 MCP JSON-RPC handler。"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import database, mcp_server  # noqa: E402


def _setup_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db = Path(tmp.name)
    database.init_db(db)
    database.create_user(db, "alice", "$2b$12$dummy")
    return db


def test_initialize():
    db = _setup_db()
    try:
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert r["id"] == 1
        assert r["result"]["serverInfo"]["name"] == "douyin-collect"
        assert r["result"]["capabilities"]["tools"] == {}
    finally:
        db.unlink()


def test_tools_list():
    db = _setup_db()
    try:
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in r["result"]["tools"]]
        assert "list_bookmarks" in names
        assert "create_link_bookmark" in names
        assert "transcribe_video" in names
        assert len(names) >= 10
    finally:
        db.unlink()


def test_tools_call_list_tags():
    db = _setup_db()
    try:
        database.get_or_create_tag(db, "test")
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 3,
                                    "method": "tools/call",
                                    "params": {"name": "list_tags", "arguments": {}}})
        text = r["result"]["content"][0]["text"]
        import json
        tags = json.loads(text)
        assert any(t["name"] == "test" for t in tags)
    finally:
        db.unlink()


def test_tools_call_create_and_list():
    db = _setup_db()
    try:
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 4,
                                    "method": "tools/call",
                                    "params": {"name": "create_link_bookmark",
                                               "arguments": {"url": "https://example.com",
                                                              "title": "MCP test",
                                                              "tags": ["x"]}}})
        import json
        bm = json.loads(r["result"]["content"][0]["text"])
        assert bm["title"] == "MCP test"
        assert "x" in bm["tags"]

        # list
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 5,
                                    "method": "tools/call",
                                    "params": {"name": "list_bookmarks", "arguments": {}}})
        bms = json.loads(r["result"]["content"][0]["text"])
        assert any(b["title"] == "MCP test" for b in bms)
    finally:
        db.unlink()


def test_search_by_tag_uses_tag_id():
    """回归测试：search_by_tag 修复后能用 tag_id 正确过滤。"""
    db = _setup_db()
    try:
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 6,
                                    "method": "tools/call",
                                    "params": {"name": "create_link_bookmark",
                                               "arguments": {"url": "https://a.com", "tags": ["alpha"]}}})
        mcp_server.handle(db, {"jsonrpc": "2.0", "id": 7,
                                "method": "tools/call",
                                "params": {"name": "create_link_bookmark",
                                           "arguments": {"url": "https://b.com", "tags": ["beta"]}}})
        # 搜索 alpha
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 8,
                                    "method": "tools/call",
                                    "params": {"name": "search_by_tag", "arguments": {"tag": "alpha"}}})
        import json
        bms = json.loads(r["result"]["content"][0]["text"])
        assert any("a.com" in b["url"] for b in bms)
        assert not any("b.com" in b["url"] for b in bms)
    finally:
        db.unlink()


def test_invalid_method():
    db = _setup_db()
    try:
        r = mcp_server.handle(db, {"jsonrpc": "2.0", "id": 9, "method": "nonexistent"})
        assert r["error"]["code"] == -32601
    finally:
        db.unlink()


def test_missing_jsonrpc():
    db = _setup_db()
    try:
        r = mcp_server.handle(db, {"id": 10, "method": "initialize"})
        assert r["error"]["code"] == -32600
    finally:
        db.unlink()


if __name__ == "__main__":
    test_initialize()
    test_tools_list()
    test_tools_call_list_tags()
    test_tools_call_create_and_list()
    test_search_by_tag_uses_tag_id()
    test_invalid_method()
    test_missing_jsonrpc()
    print("✓ test_mcp all passed")
