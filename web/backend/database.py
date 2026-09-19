"""SQLite3 存储层。

六张表：
- users         单用户账号
- lists         用户自定义列表（收藏夹）
- bookmarks     书签主体，支持 link / video / note / image 四种类型
- tags          标签
- bookmark_tags 书签-标签多对多
- jobs          异步任务（douyin 下载 + metadata 抓取）
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lists (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    icon       TEXT DEFAULT '📁',
    color      TEXT DEFAULT '#888',
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bookmarks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    url           TEXT,
    title         TEXT,
    description   TEXT,
    image_url     TEXT,
    favicon_url   TEXT,
    type          TEXT NOT NULL DEFAULT 'link',   -- link / video / note / image
    list_id       INTEGER,
    content_path  TEXT,                          -- 本地文件路径（下载的视频/图片）
    content_size  INTEGER,
    share         TEXT,                          -- 原始分享文本（douyin 等）
    method        TEXT,                          -- 解析方法
    source_domain TEXT,                          -- 从 url 提取的域名
    oss_url       TEXT,                          -- 云端存储 URL（七牛/S3 私有链接）
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    FOREIGN KEY (list_id) REFERENCES lists(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT UNIQUE NOT NULL,
    color      TEXT DEFAULT '#888',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bookmark_tags (
    bookmark_id INTEGER NOT NULL,
    tag_id      INTEGER NOT NULL,
    PRIMARY KEY (bookmark_id, tag_id),
    FOREIGN KEY (bookmark_id) REFERENCES bookmarks(id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id)      REFERENCES tags(id)      ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS jobs (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,                   -- download / fetch_meta
    bookmark_id INTEGER,                        -- 关联的书签
    payload    TEXT,                            -- JSON
    status     TEXT NOT NULL,                   -- pending / running / done / failed
    progress   REAL DEFAULT 0,
    error      TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_bookmarks_list    ON bookmarks(list_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_type    ON bookmarks(type);
CREATE INDEX IF NOT EXISTS idx_bookmarks_created ON bookmarks(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_bookmarks_updated ON bookmarks(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_bookmarks_source  ON bookmarks(source_domain);
CREATE INDEX IF NOT EXISTS idx_jobs_status       ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_created      ON jobs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_bookmark     ON jobs(bookmark_id);
CREATE INDEX IF NOT EXISTS idx_bookmark_tags_tag ON bookmark_tags(tag_id);

-- ─── M1: API Tokens ───
CREATE TABLE IF NOT EXISTS api_tokens (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    name        TEXT NOT NULL,
    token_hash  TEXT UNIQUE NOT NULL,
    scopes      TEXT DEFAULT 'read,write',
    last_used   TEXT,
    expires_at  TEXT,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_tokens_user ON api_tokens(user_id);

-- ─── M2: Agents (远程下载代理) ───
CREATE TABLE IF NOT EXISTS agents (
    id          TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    name        TEXT NOT NULL,
    api_token   TEXT UNIQUE NOT NULL,           -- 用来调服务端 API
    last_seen   TEXT,
    meta        TEXT,                           -- JSON：版本/平台/能力
    created_at  TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- ─── M2: Download Tasks (Agent 拉取) ───
CREATE TABLE IF NOT EXISTS download_tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    bookmark_id  INTEGER,
    share        TEXT NOT NULL,
    url          TEXT,
    method       TEXT DEFAULT 'tikhub',
    priority     INTEGER DEFAULT 0,
    status       TEXT DEFAULT 'pending',        -- pending / claimed / downloading / uploaded / failed
    agent_id     TEXT,                          -- 哪个 agent 认领
    proxy_used   TEXT,                          -- 用了哪个代理
    result_path  TEXT,                          -- agent 上报本地路径
    result_size  INTEGER,
    oss_url      TEXT,
    aweme_id     TEXT,
    title        TEXT,
    error        TEXT,
    payload      TEXT,                          -- JSON: 额外参数
    claimed_at   TEXT,
    finished_at  TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    FOREIGN KEY (bookmark_id) REFERENCES bookmarks(id) ON DELETE SET NULL,
    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status  ON download_tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_agent   ON download_tasks(agent_id);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON download_tasks(created_at DESC);

-- ─── M3: Transcripts (ASR) ───
CREATE TABLE IF NOT EXISTS transcripts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    bookmark_id   INTEGER NOT NULL UNIQUE,
    provider      TEXT NOT NULL,
    language      TEXT DEFAULT 'auto',
    text          TEXT NOT NULL,
    segments      TEXT,                         -- JSON: [{start, end, text}]
    duration      REAL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    FOREIGN KEY (bookmark_id) REFERENCES bookmarks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_transcripts_bookmark ON transcripts(bookmark_id);

-- ─── v8: job 持久化日志（监控页用） ───
CREATE TABLE IF NOT EXISTS job_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT NOT NULL,
    level      TEXT NOT NULL DEFAULT 'info',   -- info / warn / error
    message    TEXT NOT NULL,
    ts         TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_job_logs_job ON job_logs(job_id, id);

-- ─── v9: OSS 设置（从 .env 迁到 DB） ─────────────────
-- 单行表，id=1 唯一。保存后调用 oss.reload() 立即生效，不需要重启。
CREATE TABLE IF NOT EXISTS oss_settings (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    enabled      INTEGER NOT NULL DEFAULT 0,    -- 0/1
    provider     TEXT,                          -- 's3' | 'qiniu'
    bucket       TEXT,
    region       TEXT,
    endpoint_url TEXT,
    domain       TEXT,
    access_key   TEXT,
    secret_key   TEXT,
    updated_at   TEXT,
    updated_by   TEXT
);
"""


# ─── Schema 版本号 ──────────────────────────────
# 迁移必须递增，每次加新字段/表都要 bump
CURRENT_SCHEMA_VERSION = 9

# 迁移历史（version → 描述）
MIGRATION_HISTORY = {
    1: "initial (users/lists/bookmarks/tags/bookmark_tags/jobs)",
    2: "M1: api_tokens",
    3: "M2: agents + download_tasks",
    4: "M3: transcripts",
    5: "bookmarks.oss_url",
    6: "bookmarks.transcript_status + transcript_id",
    7: "extra indexes (bookmarks.updated/source, jobs.bookmark)",
    8: "jobs.started_at + finished_at + job_logs table (monitor page)",
    9: "oss_settings table (OSS config from .env → DB)",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Public alias
now = _now


@contextmanager
def conn_ctx(db_path: Path) -> Iterator[sqlite3.Connection]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(db_path: Path) -> Iterator[sqlite3.Connection]:
    """跨多个 DB 操作的原子事务。

    SQLite 默认 autocommit 模式 (isolation_level=None) 下，每个语句隐式提交，
    一旦中途崩溃会造成不一致。包在 transaction 里能原子完成多个语句。

    用法：
        with transaction(DB_PATH) as conn:
            conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))
            conn.execute("UPDATE bookmarks SET content_path = ? WHERE id = ?", (path, bm_id))
            # 两个 UPDATE 一起提交，任何一个失败都回滚
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30)  # 默认 isolation_level="" 启用事务
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path) -> None:
    """初始化数据库 + 迁移 + 恢复 stuck jobs."""
    with conn_ctx(db_path) as conn:
        conn.executescript(SCHEMA)
        _ensure_migration_table(conn)
        _migrate(conn)
        _set_schema_version(conn, CURRENT_SCHEMA_VERSION)
        _recover_stuck_jobs(conn)


def _recover_stuck_jobs(conn: sqlite3.Connection) -> None:
    """服务器崩溃/重启后，把所有 running 状态的 job 标为 failed。"""
    cur = conn.execute(
        "UPDATE jobs SET status = 'failed', "
        "error = COALESCE(error, '') || ' [server restarted]', "
        "updated_at = ? WHERE status IN ('running', 'pending')",
        (_now(),),
    )
    if cur.rowcount:
        import sys
        print(f"[db] recovered {cur.rowcount} stuck jobs", file=sys.stderr, flush=True)


def _ensure_migration_table(conn: sqlite3.Connection) -> None:
    """创建 schema_version 表（如果不存在）。"""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version    INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            comment    TEXT
        )
    """)


def _get_schema_version(conn: sqlite3.Connection) -> int:
    """读取当前 schema 版本。表不存在则返 0（表示需要全初始化）。"""
    try:
        row = conn.execute(
            "SELECT MAX(version) AS v FROM schema_version"
        ).fetchone()
        return int(row["v"] or 0)
    except sqlite3.OperationalError:
        return 0


def _set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    """记录当前 schema 版本（幂等）。"""
    conn.execute(
        "INSERT OR IGNORE INTO schema_version (version, applied_at, comment) VALUES (?, ?, ?)",
        (version, _now(), MIGRATION_HISTORY.get(version, "")),
    )


def _migrate(conn: sqlite3.Connection) -> None:
    """简单迁移：给老库补新字段。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(bookmarks)")}
    if "oss_url" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN oss_url TEXT")
    if "transcript_status" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN transcript_status TEXT")  # pending/done/failed/null
    if "transcript_id" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN transcript_id INTEGER REFERENCES transcripts(id)")

    # v8: jobs 表加 started_at / finished_at（计算耗时用）
    job_cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "started_at" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN started_at TEXT")
    if "finished_at" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN finished_at TEXT")

    # v9: oss_settings 单行表
    conn.execute("""
        CREATE TABLE IF NOT EXISTS oss_settings (
            id           INTEGER PRIMARY KEY CHECK (id = 1),
            enabled      INTEGER NOT NULL DEFAULT 0,
            provider     TEXT,
            bucket       TEXT,
            region       TEXT,
            endpoint_url TEXT,
            domain       TEXT,
            access_key   TEXT,
            secret_key   TEXT,
            updated_at   TEXT,
            updated_by   TEXT
        )
    """)


# ─── users ────────────────────────────────────────────────────

def get_user_by_username(db_path: Path, username: str) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        return dict(row) if row else None


def get_user_by_id(db_path: Path, user_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        return dict(row) if row else None


def create_user(db_path: Path, username: str, password_hash: str) -> int:
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
            (username, password_hash, _now()),
        )
        return cur.lastrowid


def count_users(db_path: Path) -> int:
    with conn_ctx(db_path) as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


# ─── lists ────────────────────────────────────────────────────

def list_lists(db_path: Path) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM lists ORDER BY sort_order, id"
        ).fetchall()
        return [dict(r) for r in rows]


def get_list(db_path: Path, list_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM lists WHERE id = ?", (list_id,)
        ).fetchone()
        return dict(row) if row else None


def create_list(db_path: Path, name: str, icon: str = "📁", color: str = "#888") -> int:
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO lists (name, icon, color, created_at) VALUES (?, ?, ?, ?)",
            (name, icon, color, _now()),
        )
        return cur.lastrowid


def update_list(db_path: Path, list_id: int, **fields) -> None:
    if not fields:
        return
    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = list_id
    with conn_ctx(db_path) as conn:
        conn.execute(f"UPDATE lists SET {set_clause} WHERE id = :id", fields)


def delete_list(db_path: Path, list_id: int) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM lists WHERE id = ?", (list_id,))


def count_bookmarks_by_list(db_path: Path) -> dict[int, int]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT list_id, COUNT(*) AS n FROM bookmarks WHERE list_id IS NOT NULL GROUP BY list_id"
        ).fetchall()
        return {r["list_id"]: r["n"] for r in rows}


# ─── tags ─────────────────────────────────────────────────────

def list_tags(db_path: Path) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute("SELECT * FROM tags ORDER BY name").fetchall()
        return [dict(r) for r in rows]


def get_tag_by_name(db_path: Path, name: str) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM tags WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None


def get_tag(db_path: Path, tag_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()
        return dict(row) if row else None


def create_tag(db_path: Path, name: str, color: str = "#888") -> int:
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO tags (name, color, created_at) VALUES (?, ?, ?)",
            (name, color, _now()),
        )
        return cur.lastrowid


def delete_tag(db_path: Path, tag_id: int) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))


def get_or_create_tag(db_path: Path, name: str) -> int:
    name = name.strip().lstrip("#")
    if not name:
        raise ValueError("tag name 不能为空")
    existing = get_tag_by_name(db_path, name)
    if existing:
        return existing["id"]
    return create_tag(db_path, name)


def count_bookmarks_by_tag(db_path: Path) -> dict[int, int]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            """
            SELECT bt.tag_id AS tag_id, COUNT(*) AS n
            FROM bookmark_tags bt
            GROUP BY bt.tag_id
            """
        ).fetchall()
        return {r["tag_id"]: r["n"] for r in rows}


# ─── bookmarks ────────────────────────────────────────────────

def list_bookmarks(
    db_path: Path,
    *,
    list_id: int | None = None,
    type: str | None = None,
    tag_id: int | None = None,
    search: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    where: list[str] = []
    params: list = []
    if list_id is not None:
        where.append("b.list_id = ?")
        params.append(list_id)
    if type:
        where.append("b.type = ?")
        params.append(type)
    if search:
        where.append("(b.title LIKE ? OR b.description LIKE ? OR b.url LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like])
    sql = "SELECT b.* FROM bookmarks b"
    if tag_id is not None:
        sql += " JOIN bookmark_tags bt ON bt.bookmark_id = b.id"
        where.append("bt.tag_id = ?")
        params.append(tag_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY b.created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with conn_ctx(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        bookmarks = [dict(r) for r in rows]
    # 附加 tag 列表
    if bookmarks:
        ids = [b["id"] for b in bookmarks]
        tag_map = _tags_for_bookmarks(db_path, ids)
        for b in bookmarks:
            b["tags"] = tag_map.get(b["id"], [])
    return bookmarks


def _tags_for_bookmarks(db_path: Path, bookmark_ids: list[int]) -> dict[int, list[dict]]:
    if not bookmark_ids:
        return {}
    placeholders = ",".join("?" * len(bookmark_ids))
    sql = f"""
        SELECT bt.bookmark_id AS bookmark_id, t.id AS id, t.name AS name, t.color AS color
        FROM bookmark_tags bt
        JOIN tags t ON t.id = bt.tag_id
        WHERE bt.bookmark_id IN ({placeholders})
        ORDER BY t.name
    """
    with conn_ctx(db_path) as conn:
        rows = conn.execute(sql, bookmark_ids).fetchall()
    out: dict[int, list[dict]] = {bid: [] for bid in bookmark_ids}
    for r in rows:
        out[r["bookmark_id"]].append({
            "id": r["id"], "name": r["name"], "color": r["color"],
        })
    return out


def count_bookmarks(
    db_path: Path,
    *,
    type: str | None = None,
) -> dict[str, int]:
    sql = "SELECT type, COUNT(*) AS n FROM bookmarks"
    params: list = []
    if type:
        sql += " WHERE type = ?"
        params.append(type)
    sql += " GROUP BY type"
    with conn_ctx(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    out = {"link": 0, "video": 0, "note": 0, "image": 0, "total": 0}
    for r in rows:
        out[r["type"]] = r["n"]
        out["total"] += r["n"]
    return out


def get_bookmark(db_path: Path, bookmark_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM bookmarks WHERE id = ?", (bookmark_id,)
        ).fetchone()
        if not row:
            return None
        b = dict(row)
    b["tags"] = [t for t in _tags_for_bookmarks(db_path, [bookmark_id]).get(bookmark_id, [])]
    return b


def create_bookmark(db_path: Path, **fields) -> int:
    now = _now()
    fields.setdefault("created_at", now)
    fields.setdefault("updated_at", now)
    cols = ", ".join(fields.keys())
    placeholders = ", ".join(f":{k}" for k in fields)
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            f"INSERT INTO bookmarks ({cols}) VALUES ({placeholders})", fields
        )
        return cur.lastrowid


def update_bookmark(db_path: Path, bookmark_id: int, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = _now()
    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = bookmark_id
    with conn_ctx(db_path) as conn:
        conn.execute(f"UPDATE bookmarks SET {set_clause} WHERE id = :id", fields)


def delete_bookmark(db_path: Path, bookmark_id: int) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM bookmarks WHERE id = ?", (bookmark_id,))


def set_bookmark_tags(db_path: Path, bookmark_id: int, tag_names: list[str]) -> None:
    """替换书签的所有 tag（按名字，自动创建不存在的）。"""
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM bookmark_tags WHERE bookmark_id = ?", (bookmark_id,))
        for raw in tag_names:
            name = raw.strip().lstrip("#")
            if not name:
                continue
            tag_id = get_or_create_tag(db_path, name)
            conn.execute(
                "INSERT OR IGNORE INTO bookmark_tags (bookmark_id, tag_id) VALUES (?, ?)",
                (bookmark_id, tag_id),
            )


# ─── jobs ─────────────────────────────────────────────────────

def create_job(db_path: Path, job: dict) -> None:
    now = _now()
    with conn_ctx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, kind, bookmark_id, payload, status, progress, created_at, updated_at)
            VALUES (:id, :kind, :bookmark_id, :payload, :status, :progress, :created_at, :updated_at)
            """,
            {**job, "progress": job.get("progress", 0), "created_at": now, "updated_at": now},
        )


def update_job(db_path: Path, job_id: str, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = _now()
    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = job_id
    with conn_ctx(db_path) as conn:
        conn.execute(f"UPDATE jobs SET {set_clause} WHERE id = :id", fields)


def get_job(db_path: Path, job_id: str) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None


def list_jobs(db_path: Path, limit: int = 50, status: str | None = None,
              kind: str | None = None) -> list[dict]:
    """列出 jobs。可选过滤 status/kind。"""
    where: list[str] = []
    params: list = []
    if status:
        where.append("status = ?")
        params.append(status)
    if kind:
        where.append("kind = ?")
        params.append(kind)
    sql = "SELECT * FROM jobs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    with conn_ctx(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def append_job_log(db_path: Path, job_id: str, message: str,
                   level: str = "info") -> None:
    """追加一行 job 日志（监控页 /jobs/{id}/logs）。"""
    with conn_ctx(db_path) as conn:
        conn.execute(
            "INSERT INTO job_logs (job_id, level, message, ts) VALUES (?, ?, ?, ?)",
            (job_id, level, message, _now()),
        )


def list_job_logs(db_path: Path, job_id: str, limit: int = 2000) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT id, job_id, level, message, ts FROM job_logs "
            "WHERE job_id = ? ORDER BY id ASC LIMIT ?",
            (job_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def clear_job_logs(db_path: Path, job_id: str) -> None:
    """清空指定 job 的日志（重试前调用）。"""
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM job_logs WHERE job_id = ?", (job_id,))


def delete_job(db_path: Path, job_id: str) -> None:
    """删除一条 job（含日志，靠外键 ON DELETE CASCADE）。"""
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))


# ─── API Tokens (M1) ─────────────────────────────────────────

def create_api_token(db_path: Path, user_id: int, name: str, token_hash: str,
                     scopes: str = "read,write", expires_at: str | None = None) -> int:
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, scopes, expires_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, name, token_hash, scopes, expires_at, _now()),
        )
        return cur.lastrowid


def get_api_token_by_hash(db_path: Path, token_hash: str) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM api_tokens WHERE token_hash = ?", (token_hash,)
        ).fetchone()
        return dict(row) if row else None


def list_api_tokens(db_path: Path, user_id: int) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT id, name, scopes, last_used, expires_at, created_at "
            "FROM api_tokens WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def delete_api_token(db_path: Path, token_id: int, user_id: int) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM api_tokens WHERE id = ? AND user_id = ?", (token_id, user_id))


def touch_api_token(db_path: Path, token_id: int) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute("UPDATE api_tokens SET last_used = ? WHERE id = ?", (_now(), token_id))


# ─── Agents (M2) ─────────────────────────────────────────────

def create_agent(db_path: Path, agent_id: str, user_id: int, name: str,
                 api_token: str, meta: str | None = None) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute(
            "INSERT INTO agents (id, user_id, name, api_token, meta, last_seen, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (agent_id, user_id, name, api_token, meta, _now(), _now()),
        )


def list_agents(db_path: Path, user_id: int) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT id, name, meta, last_seen, created_at FROM agents "
            "WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_agents_extended(db_path: Path, user_id: int,
                         online_threshold_sec: int = 60) -> list[dict]:
    """agents 表 JOIN 最新一条 active download_task，返回监控页需要的字段。

    额外字段：
    - online: bool，last_seen 在 threshold 秒以内为 true
    - current_task_id: int | None
    - current_task_status: str | None
    - current_task_progress: int | None   （从 task status 推断，pending/running→True）
    """
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
              a.id, a.name, a.meta, a.last_seen, a.created_at,
              (
                SELECT dt.id FROM download_tasks dt
                WHERE dt.agent_id = a.id
                  AND dt.status IN ('claimed', 'downloading')
                ORDER BY dt.updated_at DESC LIMIT 1
              ) AS current_task_id,
              (
                SELECT dt.status FROM download_tasks dt
                WHERE dt.agent_id = a.id
                  AND dt.status IN ('claimed', 'downloading')
                ORDER BY dt.updated_at DESC LIMIT 1
              ) AS current_task_status
            FROM agents a
            WHERE a.user_id = ?
            ORDER BY a.created_at DESC
            """,
            (user_id,),
        ).fetchall()
    # 计算 online（不在 SQL 里是为了用 Python 时间、避免时区问题）
    import time as _time
    now_ts = _time.time()
    out = []
    for r in rows:
        d = dict(r)
        online = False
        if d.get("last_seen"):
            try:
                # last_seen 是 ISO8601，例如 "2026-09-19T03:32:11+00:00"
                from datetime import datetime
                last = datetime.fromisoformat(d["last_seen"]).timestamp()
                online = (now_ts - last) <= online_threshold_sec
            except Exception:
                online = False
        d["online"] = online
        out.append(d)
    return out


def delete_agent(db_path: Path, agent_id: str, user_id: int) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute("DELETE FROM agents WHERE id = ? AND user_id = ?", (agent_id, user_id))


def touch_agent(db_path: Path, agent_id: str) -> None:
    with conn_ctx(db_path) as conn:
        conn.execute("UPDATE agents SET last_seen = ? WHERE id = ?", (_now(), agent_id))


def get_agent_by_token(db_path: Path, api_token: str) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM agents WHERE api_token = ?", (api_token,)
        ).fetchone()
        return dict(row) if row else None


# ─── Download Tasks (M2) ─────────────────────────────────────

def create_download_task(db_path: Path, share: str, url: str | None = None,
                         method: str = "tikhub", priority: int = 0,
                         bookmark_id: int | None = None,
                         payload: str | None = None) -> int:
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO download_tasks "
            "(share, url, method, priority, bookmark_id, payload, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (share, url, method, priority, bookmark_id, payload, _now(), _now()),
        )
        return cur.lastrowid


def claim_next_task(db_path: Path, agent_id: str) -> dict | None:
    """原子领取一个 pending 任务（priority DESC + created_at ASC）。"""
    with conn_ctx(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT * FROM download_tasks WHERE status = 'pending' "
                "ORDER BY priority DESC, created_at ASC LIMIT 1"
            ).fetchone()
            if not row:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE download_tasks SET status = 'claimed', agent_id = ?, "
                "claimed_at = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
                (agent_id, _now(), _now(), row["id"]),
            )
            conn.execute("COMMIT")
            row = conn.execute(
                "SELECT * FROM download_tasks WHERE id = ?", (row["id"],)
            ).fetchone()
            return dict(row) if row else None
        except Exception:
            conn.execute("ROLLBACK")
            raise


def update_task(db_path: Path, task_id: int, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = _now()
    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = task_id
    with conn_ctx(db_path) as conn:
        conn.execute(f"UPDATE download_tasks SET {set_clause} WHERE id = :id", fields)


def get_task(db_path: Path, task_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM download_tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None


def list_tasks(db_path: Path, status: str | None = None, limit: int = 50) -> list[dict]:
    with conn_ctx(db_path) as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM download_tasks WHERE status = ? "
                "ORDER BY priority DESC, created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM download_tasks ORDER BY priority DESC, created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


# ─── Transcripts (M3) ────────────────────────────────────────

def upsert_transcript(db_path: Path, bookmark_id: int, provider: str,
                      text: str, language: str = "auto",
                      segments: str | None = None,
                      duration: float | None = None) -> int:
    """插入或更新书签的转写结果，返回 id。"""
    with conn_ctx(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM transcripts WHERE bookmark_id = ?", (bookmark_id,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE transcripts SET provider = ?, language = ?, text = ?, "
                "segments = ?, duration = ?, updated_at = ? WHERE id = ?",
                (provider, language, text, segments, duration, _now(), existing["id"]),
            )
            tid = existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO transcripts (bookmark_id, provider, language, text, "
                "segments, duration, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (bookmark_id, provider, language, text, segments, duration, _now(), _now()),
            )
            tid = cur.lastrowid
        conn.execute(
            "UPDATE bookmarks SET transcript_id = ?, transcript_status = 'done' WHERE id = ?",
            (tid, bookmark_id),
        )
        return tid


def get_transcript(db_path: Path, bookmark_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM transcripts WHERE bookmark_id = ?", (bookmark_id,)
        ).fetchone()
        return dict(row) if row else None


# ─── OSS Settings（单行表 id=1）───────────────────────────

def _oss_default_row() -> dict:
    return {
        "id": 1, "enabled": 0, "provider": None, "bucket": None,
        "region": None, "endpoint_url": None, "domain": None,
        "access_key": None, "secret_key": None,
        "updated_at": None, "updated_by": None,
    }


def init_oss_settings(db_path: Path) -> None:
    """确保 oss_settings 行存在（幂等）。"""
    with conn_ctx(db_path) as conn:
        existing = conn.execute("SELECT id FROM oss_settings WHERE id = 1").fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO oss_settings (id, enabled) VALUES (1, 0)",
            )


def get_oss_settings(db_path: Path) -> dict:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM oss_settings WHERE id = 1").fetchone()
        return dict(row) if row else _oss_default_row()


def update_oss_settings(db_path: Path, data: dict, updated_by: str | None = None) -> None:
    """
    写入 OSS 配置行（UPSERT）。
    data 键：enabled(bool|int), provider, bucket, region, endpoint_url, domain, access_key, secret_key。
    传入 None 会清空字段；未传字段保持原值。
    """
    allowed = {"enabled", "provider", "bucket", "region", "endpoint_url", "domain", "access_key", "secret_key"}
    payload = {k: v for k, v in data.items() if k in allowed and v is not None}
    if not payload:
        return
    # 布尔转 int
    if "enabled" in payload:
        payload["enabled"] = 1 if bool(payload["enabled"]) else 0
    payload["updated_at"] = _now()
    if updated_by is not None:
        payload["updated_by"] = updated_by
    cols = list(payload.keys())
    vals = [payload[c] for c in cols]
    set_clause = ", ".join(f"{c} = excluded.{c}" for c in cols)
    with conn_ctx(db_path) as conn:
        placeholders = ", ".join(["?"] * len(cols))
        sql = f"INSERT INTO oss_settings (id, {', '.join(cols)}) VALUES (1, {placeholders}) ON CONFLICT(id) DO UPDATE SET {set_clause}"
        conn.execute(sql, vals)
    # init 后补 updated_at
    with conn_ctx(db_path) as conn:
        conn.execute("UPDATE oss_settings SET updated_at = ? WHERE id = 1", (_now(),))


def delete_oss_settings_access_keys(db_path: Path) -> None:
    """清除 access_key / secret_key（保留其他配置字段）。"""
    with conn_ctx(db_path) as conn:
        conn.execute("UPDATE oss_settings SET access_key = NULL, secret_key = NULL WHERE id = 1")
