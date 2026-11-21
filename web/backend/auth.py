"""单用户认证：bcrypt + JWT cookie。"""

from __future__ import annotations

import os
import time
from pathlib import Path

import jwt
from fastapi import Cookie, Header, HTTPException, status

from . import database
from . import deps

JWT_SECRET = os.environ.get("DOUYIN_WEB_JWT_SECRET") or os.urandom(32).hex()
JWT_ALGO = "HS256"
JWT_TTL_SECONDS = 60 * 60 * 24 * 30
COOKIE_NAME = "dc_session"


try:
    import bcrypt

    def hash_password(password: str) -> str:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    def verify_password(password: str, hashed: str) -> bool:
        try:
            return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
        except ValueError:
            return False
except ImportError:
    import hashlib
    import hmac
    import secrets

    def hash_password(password: str) -> str:
        salt = secrets.token_hex(8)
        h = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode(), 200_000)
        return f"pbkdf2${salt}${h.hex()}"

    def verify_password(password: str, hashed: str) -> bool:
        try:
            algo, salt, digest = hashed.split("$", 2)
            if algo != "pbkdf2":
                return False
            h = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode(), 200_000)
            return hmac.compare_digest(h.hex(), digest)
        except (ValueError, AttributeError):
            return False


def make_token(user_id: int) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": str(user_id), "iat": now, "exp": now + JWT_TTL_SECONDS},
        JWT_SECRET, algorithm=JWT_ALGO,
    )


def decode_token(token: str) -> int | None:
    try:
        data = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        return int(data["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        return None


# ─── 公开 helpers ──────────────────────────────────────

def auth_status(db_path: Path) -> dict:
    """是否需要初始化。"""
    return {
        "needs_setup": database.count_users(db_path) == 0,
        "auth_backend": "bcrypt" if _has_bcrypt() else "pbkdf2",
    }


def _has_bcrypt() -> bool:
    try:
        import bcrypt  # noqa: F401
        return True
    except ImportError:
        return False


# ─── FastAPI dependencies ────────────────────────────────

def get_current_user(
    dc_session: str | None = Cookie(default=None, alias=COOKIE_NAME),
) -> dict:
    if not dc_session:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录")
    user_id = decode_token(dc_session)
    if not user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "会话已过期")
    user = database.get_user_by_id(deps.DB_PATH, user_id)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户不存在")
    return user


# ─── Bearer Token 认证（M1） ─────────────────────────

def hash_token(token: str) -> str:
    """用 sha256 哈希 API token（类似 GitHub PAT）。"""
    import hashlib
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_token_hash(token: str, hashed: str) -> bool:
    import hmac
    return hmac.compare_digest(hash_token(token), hashed)


def issue_api_token() -> str:
    """生成一个新的 API token（原始值，只在创建时返回）。"""
    import secrets
    return "dct_" + secrets.token_urlsafe(32)


# ─── last_used 节流（避免每请求都 UPDATE） ──────────────────
_LAST_USED_CACHE: dict[int, str] = {}   # {token_id: last_touch_iso}
_LAST_USED_INTERVAL_SEC = 60


def _should_touch(token_id: int) -> bool:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    last = _LAST_USED_CACHE.get(token_id)
    if last and (datetime.fromisoformat(now) - datetime.fromisoformat(last)).total_seconds() < _LAST_USED_INTERVAL_SEC:
        return False
    _LAST_USED_CACHE[token_id] = now
    return True


def get_current_user_or_token(
    dc_session: str | None = Cookie(default=None, alias=COOKIE_NAME),
    authorization: str | None = Header(default=None),
) -> dict:
    """同时接受 cookie 和 Bearer token。"""
    # 优先 cookie
    if dc_session:
        user_id = decode_token(dc_session)
        if user_id:
            user = database.get_user_by_id(deps.DB_PATH, user_id)
            if user:
                return user
    # 然后 Bearer
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
        rec_hash = hash_token(raw)
        record = database.get_api_token_by_hash(deps.DB_PATH, rec_hash)
        if record:
            # token 是否过期
            if record.get("expires_at"):
                from datetime import datetime, timezone
                try:
                    if datetime.fromisoformat(record["expires_at"]) < datetime.now(timezone.utc):
                        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token 已过期")
                except ValueError:
                    pass
            if _should_touch(record["id"]):
                database.touch_api_token(deps.DB_PATH, record["id"])
            user = database.get_user_by_id(deps.DB_PATH, record["user_id"])
            if user:
                return user
        # 检查 agent token（与 API token 是同一格式 "dct_..."）
        agent = database.get_agent_by_token(deps.DB_PATH, raw)
        if agent:
            if _should_touch(agent["id"]):
                database.touch_agent(deps.DB_PATH, agent["id"])
            user = database.get_user_by_id(deps.DB_PATH, agent["user_id"])
            if user:
                # 加 agent_id 以便 endpoint 知道是 agent 请求
                user["_agent_id"] = agent["id"]
                return user
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录")
