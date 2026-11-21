#!/usr/bin/env python3
"""回填书签的视频时长（duration）。

背景
----
统计「所有视频的总时长」需要每个视频的时长，而抖音 aweme 元数据里
（``video.duration``）本来就带这个值——只是以前入库时没存。

数据来源（按优先级）
--------------------
1. **收藏同步**（默认，免费）：用库里存的 cookie 跑一次 jiji262 collect，
   拿到的 aweme 结构里自带 duration。已存在的书签也会顺带补上。
   一轮 collect 就能覆盖全部收藏，零 API 费用。
2. **TikHub**（``--method tikhub``）：逐条查 aweme 详情，按量计费
   （约 0.001 USD/次），适合只补少量缺失。

用法
----
    python tools/backfill_duration.py                     # 用收藏 cookie 回填（免费）
    python tools/backfill_duration.py --limit 200         # 只处理前 200 条
    python tools/backfill_duration.py --method tikhub     # 改用 TikHub 逐条查
    python tools/backfill_duration.py --dry-run           # 只看会补多少，不写库

环境变量：
    DOUYIN_WEB_DB  SQLite 文件路径，默认 web/backend/data/douyin.db
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import (  # noqa: E402
    database,
    secret,
    tikhub_client,  # noqa: E402
)


def _fmt(seconds: int | None) -> str:
    if not seconds:
        return "-"
    h, m, s = divmod(int(seconds), 3600)
    if h:
        return f"{h}小时{m}分"
    if m:
        return f"{m}分{s}秒"
    return f"{s}秒"


def collect_items_via_cookie(db_path: Path, cookie_id: int | None) -> list[dict]:
    """用库里存的 cookie 跑一次 jiji262 collect，拿全部 aweme（免费）。"""
    from backend import jiji262_collect_browser

    cookie_str, label = _load_cookie(db_path, cookie_id)
    print(f"[collect] 用 cookie（{label}）跑 jiji262 collect…")
    return jiji262_collect_browser.collect_my_favorites_via_jiji262_cli(cookie_str)


def collect_items_via_tikhub(db_path: Path, cookie_id: int | None, max_pages: int = 60,
                             on_page=None) -> list[dict]:
    """用 TikHub 的收藏列表接口翻页拿全部 aweme（每页 20 条，含时长）。

    比逐条查 aweme 详情便宜 20 倍（一次调用 20 条），
    而且实测存量的 cookie 在这个接口上仍然可用（抖音直连的收藏接口则已失效）。

    ``on_page(items)`` 回调：每页拿到就回调（用于增量写库 / 实时看进度）。
    """
    from backend import tikhub_client as tk

    cookie_str, label = _load_cookie(db_path, cookie_id)
    print(f"[tikhub] 用 cookie（{label}）翻页拉收藏（每页 20 条，最多 {max_pages} 页）", flush=True)
    items: list[dict] = []
    cursor = 0
    seen_cursors: set[int] = set()
    for page in range(max_pages):
        try:
            res = tk.fetch_user_collection_videos(cookie_str, max_cursor=cursor, counts=20)
        except Exception as e:
            print(f"  第 {page + 1} 页失败：{type(e).__name__}: {str(e)[:120]}", flush=True)
            break
        data = res.get("data") or {}
        lst = data.get("aweme_list") or []
        items.extend(lst)
        if on_page:
            on_page(lst)
        print(f"  第 {page + 1} 页：+{len(lst)} 条（累计 {len(items)}）", flush=True)
        if not data.get("has_more") or not lst:
            break
        next_cursor = data.get("cursor") or 0
        # 防死循环：cursor 不变就停（接口限流时会返回老 cursor）
        if not next_cursor or next_cursor == cursor or next_cursor in seen_cursors:
            print("  cursor 未推进，停止翻页", flush=True)
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
        time.sleep(0.8)  # 别把接口打太猛
    return items


def _load_cookie(db_path: Path, cookie_id: int | None) -> tuple[str, str]:
    """从库里取一条 cookie 并解密。"""
    rows = database.list_cookies(db_path, user_id=1)
    if not rows:
        raise SystemExit("库里没有 cookie，先在「收藏同步」页面添加一个")
    cid = cookie_id or rows[0]["id"]
    row = database.get_cookie(db_path, cid)
    if not row:
        raise SystemExit(f"cookie #{cid} 不存在")
    label = row.get("label") or row.get("nickname") or f"#{cid}"
    return secret.decrypt_cookie(bytes(row["encrypted"])), label


def fetch_items_via_tikhub(db_path: Path, limit: int) -> list[dict]:
    """用 TikHub 逐条查 aweme 详情（按量计费）。"""
    from backend import tikhub_client as tk

    with database.conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT id, url, share FROM bookmarks WHERE type = 'video' AND duration IS NULL LIMIT ?",
            (limit,),
        ).fetchall()
    items = []
    key = tk._resolve_key()
    client = tk._make_client(api_key=key)
    for i, r in enumerate(rows, start=1):
        aid = tk.extract_aweme_id({"aweme_id": _digits(r["url"]) or _digits(r["share"])})
        if not aid:
            continue
        try:
            res = client.douyin_web.fetch_one_video(aweme_id=aid)
        except Exception as e:
            print(f"  [{i}/{len(rows)}] {aid} 查询失败: {type(e).__name__}: {e}")
            continue
        items.append({"aweme_id": aid, "duration": res, "_raw": res})
        print(f"  [{i}/{len(rows)}] {aid} ✓")
        time.sleep(0.3)
    return items


def _digits(text: str | None) -> str | None:
    import re

    if not text:
        return None
    m = re.search(r"\b(\d{15,22})\b", text)
    return m.group(1) if m else None


def main() -> int:
    ap = argparse.ArgumentParser(description="回填书签视频时长")
    ap.add_argument("--db", default=None, help="SQLite 路径；默认 web/backend/data/douyin.db")
    ap.add_argument("--method", choices=["tikhub", "collect", "detail"], default="tikhub",
                    help="数据来源：tikhub=收藏列表翻页（默认，一次20条）/ "
                         "collect=jiji262 collect 模式（免费但要有效 cookie）/ "
                         "detail=逐条查 aweme 详情（最贵，约 0.001 USD/条）")
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少条（0=不限）")
    ap.add_argument("--max-pages", type=int, default=60, help="最多翻多少页（每页 20 条）")
    ap.add_argument("--cookie-id", type=int, default=None, help="指定用哪个 cookie")
    ap.add_argument("--dry-run", action="store_true", help="只统计不写库")
    args = ap.parse_args()

    db_path = Path(args.db) if args.db else (ROOT / "web" / "backend" / "data" / "douyin.db")
    if not db_path.exists():
        print(f"找不到数据库：{db_path}", file=sys.stderr)
        return 1

    with database.conn_ctx(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM bookmarks WHERE type = 'video'").fetchone()[0]
        known = conn.execute("SELECT COUNT(*) FROM bookmarks WHERE duration IS NOT NULL").fetchone()[0]
    print(f"[stats] 视频共 {total} 条，其中 {known} 条已有时长，待补 {total - known} 条")

    updated = 0
    skipped = 0
    seen_ids: set[str] = set()

    def _apply(items: list[dict]) -> None:
        """把一页 aweme 的时长写进库（增量写，可中断可续跑）。"""
        nonlocal updated, skipped
        for it in items:
            aid = tikhub_client.extract_aweme_id(it)
            dur = tikhub_client.extract_duration_seconds(it)
            if not aid or not dur or aid in seen_ids:
                continue
            seen_ids.add(aid)
            row = database.find_bookmark_by_aweme_id(db_path, aid)
            if not row:
                skipped += 1
                continue
            if row.get("duration"):
                skipped += 1
                continue
            if not args.dry_run:
                database.update_bookmark(db_path, row["id"], duration=dur)
            updated += 1

    if args.method == "tikhub":
        collect_items_via_tikhub(db_path, args.cookie_id, max_pages=args.max_pages, on_page=_apply)
    elif args.method == "collect":
        items = collect_items_via_cookie(db_path, args.cookie_id)
        _apply(items)
    else:
        raw_items = fetch_items_via_tikhub(db_path, args.limit or 50)
        _apply([{"aweme_id": it["aweme_id"], **it["_raw"]} for it in raw_items])

    verb = "可回填" if args.dry_run else "已回填"
    print(f"\n{verb} {updated} 条，跳过 {skipped} 条（已有时长 / 找不到对应书签）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
