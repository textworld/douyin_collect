#!/usr/bin/env python3
"""重置 Web 服务的 admin 密码。

适用场景：
  - 忘记密码
  - 密码被改后无法登录（开发 / 测试时容易踩）
  - 第一次启动服务，需要初始化一个已知密码

用法：
    python tools/reset_admin_password.py                       # 交互式输入新密码
    python tools/reset_admin_password.py --password newpass    # 直接指定
    python tools/reset_admin_password.py --username textworld    # 指定用户（默认 textworld）

环境变量：
    DOUYIN_WEB_DB  SQLite 文件路径，默认 web/backend/data/douyin.db

注意：
  - 服务不需要停，但改完后需要重新登录（旧的 cookie / token 都失效）
  - 重置后密码用 bcrypt 或 pbkdf2 散列（取决于 backend 是否装了 bcrypt），两者都能登录
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import auth, database  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(
        description="重置 admin 密码（无需登录）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--username", default="textworld",
                    help="要重置的用户名（默认 textworld）")
    ap.add_argument("--password", default=None,
                    help="新密码（不传则交互输入；输入为空字符串会拒绝）")
    ap.add_argument("--db", default=None,
                    help="SQLite 路径；不传用默认 web/backend/data/douyin.db")
    args = ap.parse_args()

    db_path = Path(args.db) if args.db else (ROOT / "web" / "backend" / "data" / "douyin.db")
    if not db_path.exists():
        print(f"[!] 找不到数据库：{db_path}", file=sys.stderr)
        print(f"    提示：用 --db 指定，或检查 DOUYIN_WEB_DB 环境变量", file=sys.stderr)
        return 1

    # 校验用户存在
    user_id = database.get_user_id_by_username(db_path, args.username)
    if user_id is None:
        print(f"[!] 用户 {args.username!r} 不存在", file=sys.stderr)
        return 1

    # 收密码
    pw = args.password
    if pw is None:
        pw = getpass.getpass(f"新密码（用户 {args.username!r}）: ")
        pw2 = getpass.getpass("再输一遍: ")
        if pw != pw2:
            print("[!] 两次输入不一致", file=sys.stderr)
            return 1

    if not pw or len(pw) < 4:
        print("[!] 密码太短（至少 4 个字符）", file=sys.stderr)
        return 1

    # 散列 + 更新
    new_hash = auth.hash_password(pw)
    database.update_user_password(db_path, user_id, new_hash)

    # 提示
    hash_algo = "bcrypt" if new_hash.startswith("$2") else "pbkdf2"
    print(f"[✓] 用户 {args.username!r} (id={user_id}) 密码已重置")
    print(f"    算法: {hash_algo}")
    print(f"    数据库: {db_path}")
    print(f"    提示: 旧的登录 cookie / token 会失效，需要重新登录")
    return 0


if __name__ == "__main__":
    sys.exit(main())