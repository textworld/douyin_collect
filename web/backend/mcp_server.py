"""MCP (Model Context Protocol) JSON-RPC 2.0 over HTTP。

支持的 tool：
- list_bookmarks
- get_bookmark
- create_link_bookmark
- create_video_bookmark
- create_note_bookmark
- delete_bookmark
- search_by_tag
- list_tags
- list_lists
- transcribe_video

请求格式（JSON-RPC 2.0）：
{
    "jsonrpc": "2.0",
    "id": "1",
    "method": "tools/list"
}

响应：
{
    "jsonrpc": "2.0",
    "id": "1",
    "result": { ... }
}
"""

from __future__ import annotations

import json
from typing import Any

from . import asr as _asr
from . import database

TOOLS: list[dict] = [
    {
        "name": "list_bookmarks",
        "description": "列出书签，可按 list_id / tag_id / search 过滤。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "list_id": {"type": "integer"},
                "tag_id": {"type": "integer"},
                "search": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "get_bookmark",
        "description": "按 ID 获取单个书签。",
        "inputSchema": {
            "type": "object",
            "required": ["id"],
            "properties": {"id": {"type": "integer"}},
        },
    },
    {
        "name": "create_link_bookmark",
        "description": "创建一个 link 书签。",
        "inputSchema": {
            "type": "object",
            "required": ["url"],
            "properties": {
                "url": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "create_video_bookmark",
        "description": "创建一个 video 书签（抖音分享文本触发下载）。",
        "inputSchema": {
            "type": "object",
            "required": ["share"],
            "properties": {
                "share": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "create_note_bookmark",
        "description": "创建一个 note 书签（标题+内容）。",
        "inputSchema": {
            "type": "object",
            "required": ["title", "content"],
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "delete_bookmark",
        "description": "删除一个书签。",
        "inputSchema": {
            "type": "object",
            "required": ["id"],
            "properties": {"id": {"type": "integer"}},
        },
    },
    {
        "name": "search_by_tag",
        "description": "按标签名搜索书签。",
        "inputSchema": {
            "type": "object",
            "required": ["tag"],
            "properties": {"tag": {"type": "string"}},
        },
    },
    {
        "name": "list_tags",
        "description": "列出所有标签。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_lists",
        "description": "列出所有列表。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "transcribe_video",
        "description": "转写书签对应的视频（已下载的）。返回转写文本。",
        "inputSchema": {
            "type": "object",
            "required": ["bookmark_id"],
            "properties": {"bookmark_id": {"type": "integer"}},
        },
    },
]


def _bookmark_to_dict(row: dict) -> dict:
    return {
        "id": row["id"],
        "title": row.get("title"),
        "url": row.get("url"),
        "description": row.get("description"),
        "type": row.get("type"),
        "tags": [t["name"] for t in (row.get("tags") or [])],
        "oss_url": row.get("oss_url"),
        "created_at": row.get("created_at"),
    }


def _call_tool(db_path, name: str, args: dict) -> Any:
    if name == "list_bookmarks":
        rows = database.list_bookmarks(
            db_path,
            list_id=args.get("list_id"),
            tag_id=args.get("tag_id"),
            search=args.get("search"),
            limit=args.get("limit", 20),
        )
        return [_bookmark_to_dict(r) for r in rows]
    if name == "get_bookmark":
        row = database.get_bookmark(db_path, int(args["id"]))
        return _bookmark_to_dict(row) if row else None
    if name == "create_link_bookmark":
        fields = {
            "url": args["url"],
            "title": args.get("title"),
            "description": args.get("description"),
            "type": "link",
        }
        bid = database.create_bookmark(db_path, **fields)
        if args.get("tags"):
            database.set_bookmark_tags(db_path, bid, args["tags"])
        return _bookmark_to_dict(database.get_bookmark(db_path, bid))
    if name == "create_video_bookmark":
        bid = database.create_bookmark(
            db_path,
            share=args["share"],
            type="video",
            method="jiji262",
            source_domain="douyin.com",
        )
        if args.get("tags"):
            database.set_bookmark_tags(db_path, bid, args["tags"])
        return _bookmark_to_dict(database.get_bookmark(db_path, bid))
    if name == "create_note_bookmark":
        bid = database.create_bookmark(
            db_path,
            title=args["title"],
            description=args["content"],
            type="note",
        )
        if args.get("tags"):
            database.set_bookmark_tags(db_path, bid, args["tags"])
        return _bookmark_to_dict(database.get_bookmark(db_path, bid))
    if name == "delete_bookmark":
        database.delete_bookmark(db_path, int(args["id"]))
        return {"ok": True}
    if name == "search_by_tag":
        tag_id = database.get_or_create_tag(db_path, args["tag"])
        if not tag_id:
            return []
        rows = database.list_bookmarks(db_path, tag_id=tag_id, limit=50)
        return [_bookmark_to_dict(r) for r in rows]
    if name == "list_tags":
        return [
            {"id": t["id"], "name": t["name"], "color": t["color"]}
            for t in database.list_tags(db_path)
        ]
    if name == "list_lists":
        return [
            {"id": lst["id"], "name": lst["name"], "icon": lst["icon"], "color": lst["color"]}
            for lst in database.list_lists(db_path)
        ]
    if name == "transcribe_video":
        bid = int(args["bookmark_id"])
        row = database.get_bookmark(db_path, bid)
        if not row or not row.get("content_path"):
            return {"error": "no content_path"}
        from pathlib import Path
        try:
            result = _asr.transcribe(Path(row["content_path"]))
            database.upsert_transcript(
                db_path, bid, result.provider, result.text,
                language=result.language, segments=result.to_json(),
                duration=result.duration,
            )
            return {"text": result.text, "language": result.language}
        except Exception as e:
            return {"error": str(e)}
    raise ValueError(f"unknown tool: {name}")


def handle(db_path, payload: dict) -> dict:
    """处理单个 JSON-RPC 请求，返回响应 dict。"""
    if payload.get("jsonrpc") != "2.0":
        return _err(payload.get("id"), -32600, "Invalid Request")
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}

    try:
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"protocolVersion": "2024-11-05",
                               "serverInfo": {"name": "douyin-collect", "version": "0.3.0"},
                               "capabilities": {"tools": {}}}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if not name:
                return _err(req_id, -32602, "missing tool name")
            result = _call_tool(db_path, name, args)
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                               "isError": False}}
        return _err(req_id, -32601, f"Method not found: {method}")
    except Exception as e:
        return _err(req_id, -32603, str(e))


def _err(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}
