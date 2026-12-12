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
import sys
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
    content_path   TEXT,                          -- 本地文件路径（下载的视频/图片）
    content_size   INTEGER,
    share          TEXT,                          -- 原始分享文本（douyin 等）
    method         TEXT,                          -- 解析方法
    source_domain  TEXT,                          -- 从 url 提取的域名
    oss_url        TEXT,                          -- 云端存储对象 key（如 videos/<aweme_id>.mp4）—— 不是预签名 URL
    local_released INTEGER NOT NULL DEFAULT 0,   -- 0=本地保留  1=已删除本地（OSS 已备份）
    released_at    TEXT,                          -- local_released=1 的时间戳
    duration       INTEGER,                       -- 视频时长（秒），来自 aweme 元数据；NULL=未知
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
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

-- ─── v10: 抖音 Cookie 加密存储（收藏同步用）──────────
-- 一个用户可存多条 Cookie（多账号），label 用于区分。
CREATE TABLE IF NOT EXISTS douyin_cookies (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    label        TEXT NOT NULL,                 -- "主号" / "工作号" 等
    nickname     TEXT,                          -- 抖音昵称（首次同步后回填）
    sec_uid      TEXT,                          -- 抖音 sec_uid（首次同步后回填）
    encrypted    BLOB NOT NULL,                 -- fernet 加密后的 cookie 原文
    cookie_len   INTEGER NOT NULL,              -- 原文字符串长度（脱敏显示用）
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    last_used    TEXT,                          -- 上次用来同步的时间
    last_sync    TEXT,                          -- 上次成功同步时间
    UNIQUE (user_id, label),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_cookies_user ON douyin_cookies(user_id);

-- ─── v10: 收藏同步任务 ────────────────────────────
CREATE TABLE IF NOT EXISTS collection_sync_runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    cookie_id      INTEGER NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending',  -- pending/running/done/failed
    cursor         INTEGER DEFAULT 0,
    max_pages      INTEGER DEFAULT 5,
    count_per_page INTEGER DEFAULT 20,
    total_seen     INTEGER DEFAULT 0,
    new_count      INTEGER DEFAULT 0,
    skipped_count  INTEGER DEFAULT 0,
    failed_count   INTEGER DEFAULT 0,
    last_cursor    INTEGER,
    logs           TEXT,                             -- JSON 数组（每页一行摘要）
    error          TEXT,                             -- 顶层错误
    payload        TEXT,                             -- JSON 额外参数
    created_at     TEXT NOT NULL,
    started_at     TEXT,
    finished_at    TEXT,
    FOREIGN KEY (user_id)   REFERENCES users(id)        ON DELETE CASCADE,
    FOREIGN KEY (cookie_id) REFERENCES douyin_cookies(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sync_runs_user   ON collection_sync_runs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_sync_runs_status ON collection_sync_runs(status);
"""


# ─── Schema 版本号 ──────────────────────────────
# 迁移必须递增，每次加新字段/表都要 bump
CURRENT_SCHEMA_VERSION = 17

# 迁移历史（version → 描述）
MIGRATION_HISTORY = {
    1: "initial (users/lists/bookmarks/tags/bookmark_tags/jobs)",
    2: "M1: api_tokens",
    3: "M2: agents + download_tasks",
    4: "M3: transcripts",
    5: "bookmarks.oss_url",
    5.1: "oss_url: full URL → object key (presigned URLs regenerated on demand)",
    12: "jobs.full_error + agent_report endpoint (full stack + subprocess output for debugging)",
    6: "bookmarks.transcript_status + transcript_id",
    7: "extra indexes (bookmarks.updated/source, jobs.bookmark)",
    8: "jobs.started_at + finished_at + job_logs table (monitor page)",
    9: "oss_settings table (OSS config from .env → DB)",
    10: "douyin_cookies + collection_sync_runs tables (TikHub fetch_user_collection_videos)",
    11: "bookmarks.local_released + released_at (release local after OSS upload)",
    13: "bookmarks.media_items (JSON list of {path,size,oss_url,...}) for galleries; type=gallery",
    14: "collection_sync_runs.log_lines (JSON array of {ts,level,source,msg} for live UI streaming)",
    15: "collection_sync_runs.start_page + stopped_at (manual stop + starting page)",
    16: "app_settings table (global KV; download_method=tikhub|jiji262, agent fetches each task)",
    17: "bookmarks.duration (视频时长，秒；统计用，来自 aweme 元数据)",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Public alias
now = _now


# ─── app_settings (v16) ─────────────────────────────────────
def get_app_setting(db_path: Path, key: str, default: str | None = None) -> str | None:
    """读取 app_settings 表里的一个值。"""
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?", (key,)
        ).fetchone()
    return row["value"] if row else default


def set_app_setting(db_path: Path, key: str, value: str) -> None:
    """设置 app_settings 表里的一个值（INSERT OR REPLACE）。"""
    with conn_ctx(db_path) as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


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
    """初始化数据库 + 迁移 + 恢复 stuck jobs.

    注意：_migrate_oss_urls_to_keys 不在这里调 —— 它需要在 OSS 配置加载后跑
    （需要 _bucket() 才能正确提取 key）。调用方必须在 lifespan 里 reload_from_db
    后显式调用。
    """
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
        row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        return int(row["v"] or 0)
    except sqlite3.OperationalError:
        return 0


def _set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    """记录当前 schema 版本（幂等）。"""
    conn.execute(
        "INSERT OR IGNORE INTO schema_version (version, applied_at, comment) VALUES (?, ?, ?)",
        (version, _now(), MIGRATION_HISTORY.get(version, "")),
    )


def _migrate_oss_urls_to_keys(db_path: Path) -> int:
    """把历史 oss_url (完整预签名 URL) 提取成 object key。

    幂等：已以 http:// 开头的才转；不是 http(s) 头的（key 形式）跳过。
    只在 OSS 启用时跑（需要 bucket 配置来识别 path 中的 bucket 前缀）。
    返回转换的行数。
    """
    try:
        from . import oss as _oss
    except ImportError:
        return 0
    if not _oss.oss_enabled():
        return 0
    converted = 0
    with conn_ctx(db_path) as conn:
        rows = conn.execute("SELECT id, oss_url FROM bookmarks WHERE oss_url IS NOT NULL").fetchall()
        for bid, url in rows:
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                continue
            key = _oss.extract_remote_key(url)
            if key and key != url:
                conn.execute(
                    "UPDATE bookmarks SET oss_url = ? WHERE id = ?",
                    (key, bid),
                )
                converted += 1
    if converted:
        print(
            f"[migrate] oss_url → key: 转换了 {converted} 条历史记录",
            file=sys.stderr,
            flush=True,
        )
    return converted


def _migrate(conn: sqlite3.Connection) -> None:
    """简单迁移：给老库补新字段。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(bookmarks)")}
    if "oss_url" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN oss_url TEXT")
    if "transcript_status" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN transcript_status TEXT")  # pending/done/failed/null
    if "transcript_id" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN transcript_id INTEGER REFERENCES transcripts(id)")

    # v11: 本地磁盘释放标记（OSS 上传成功后按需删除本地文件）
    if "local_released" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN local_released INTEGER NOT NULL DEFAULT 0")
    if "released_at" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN released_at TEXT")

    # v8: jobs 表加 started_at / finished_at（计算耗时用）
    job_cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "started_at" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN started_at TEXT")
    if "finished_at" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN finished_at TEXT")
    # v12: jobs.full_error — 完整错误报告（traceback + subprocess stdout/stderr）
    # 与 jobs.error 区别：error 是顶层错误信息，full_error 是供排查的完整上下文
    if "full_error" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN full_error TEXT")

    # v13: bookmarks.media_items — gallery / 图集额外图片存储（JSON 列表）
    # 形如 [{path,size,oss_url,local_released,released_at,mime}, ...]
    # 第一张图（封面）仍存 content_path/content_size/oss_url，与 video 保持一致
    # type='gallery' 的书签才填这列
    if "media_items" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN media_items TEXT")

    # v14: collection_sync_runs.log_lines — live 执行日志（同步任务运行中可在 UI 看到）
    # 形如 [{ts, level, source, msg}, ...]，source: collection/tikhub/jiji262_collect
    run_sync_cols = {r[1] for r in conn.execute("PRAGMA table_info(collection_sync_runs)")}
    if "log_lines" not in run_sync_cols:
        conn.execute("ALTER TABLE collection_sync_runs ADD COLUMN log_lines TEXT DEFAULT '[]'")

    # v15: collection_sync_runs.start_page + stopped_at
    #   start_page: 从第几页开始同步（1-indexed；0/null = 默认从第 1 页）
    #   stopped_at: 手动停止的时间戳；非空表示该任务是被用户取消的
    if "start_page" not in run_sync_cols:
        conn.execute("ALTER TABLE collection_sync_runs ADD COLUMN start_page INTEGER DEFAULT 1")
    if "stopped_at" not in run_sync_cols:
        conn.execute("ALTER TABLE collection_sync_runs ADD COLUMN stopped_at TEXT")

    # v17: bookmarks.duration — 视频时长（秒）
    #   统计用：总时长 / 平均时长 / 时长分布。
    #   来源：收藏同步时的 aweme 元数据（video.duration，毫秒 → 秒）。
    #   老数据为 NULL（未知），需要回填才有统计意义。
    if "duration" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN duration INTEGER")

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

    # v10: 加密 Cookie 存储 + 收藏同步任务表
    conn.execute("""
        CREATE TABLE IF NOT EXISTS douyin_cookies (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id      INTEGER NOT NULL,
            label        TEXT NOT NULL,
            nickname     TEXT,
            sec_uid      TEXT,
            encrypted    BLOB NOT NULL,
            cookie_len   INTEGER NOT NULL,
            created_at   TEXT NOT NULL,
            updated_at   TEXT NOT NULL,
            last_used    TEXT,
            last_sync    TEXT,
            UNIQUE (user_id, label),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    # v16: app_settings KV 表
    # 存储全局设置（不跟 user 绑定）。agent 每次拉任务前调
    # GET /api/settings/<key> 拉最新值，不缓存。
    conn.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    # 默认 download_method=jiji262
    cur = conn.execute(
        "SELECT 1 FROM app_settings WHERE key='download_method' LIMIT 1"
    ).fetchone()
    if cur is None:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('download_method', ?)",
            ('jiji262',),
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cookies_user ON douyin_cookies(user_id)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS collection_sync_runs (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL,
            cookie_id      INTEGER NOT NULL,
            status         TEXT NOT NULL DEFAULT 'pending',
            cursor         INTEGER DEFAULT 0,
            max_pages      INTEGER DEFAULT 5,
            count_per_page INTEGER DEFAULT 20,
            total_seen     INTEGER DEFAULT 0,
            new_count      INTEGER DEFAULT 0,
            skipped_count  INTEGER DEFAULT 0,
            failed_count   INTEGER DEFAULT 0,
            last_cursor    INTEGER,
            logs           TEXT,
            error          TEXT,
            payload        TEXT,
            created_at     TEXT NOT NULL,
            started_at     TEXT,
            finished_at    TEXT,
            FOREIGN KEY (user_id)   REFERENCES users(id)        ON DELETE CASCADE,
            FOREIGN KEY (cookie_id) REFERENCES douyin_cookies(id) ON DELETE CASCADE
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sync_runs_user   ON collection_sync_runs(user_id, created_at DESC)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sync_runs_status ON collection_sync_runs(status)")


# ─── users ────────────────────────────────────────────────────


def get_user_by_username(db_path: Path, username: str) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None


def get_user_by_id(db_path: Path, user_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None


def create_user(db_path: Path, username: str, password_hash: str) -> int:
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
            (username, password_hash, _now()),
        )
        return cur.lastrowid


def get_user_id_by_username(db_path: Path, username: str) -> int | None:
    """根据用户名取 id（不存在返 None）。"""
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        return row["id"] if row else None


def update_user_password(db_path: Path, user_id: int, password_hash: str) -> None:
    """重置密码（被 tools/reset_admin_password.py 等恢复场景调用）。"""
    with conn_ctx(db_path) as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (password_hash, user_id),
        )


def count_users(db_path: Path) -> int:
    with conn_ctx(db_path) as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


# ─── lists ────────────────────────────────────────────────────


def list_lists(db_path: Path) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute("SELECT * FROM lists ORDER BY sort_order, id").fetchall()
        return [dict(r) for r in rows]


def get_list(db_path: Path, list_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM lists WHERE id = ?", (list_id,)).fetchone()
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

#: 排序方式 → ORDER BY 片段（白名单，杜绝把用户输入拼进 SQL）
BOOKMARK_SORTS: dict[str, str] = {
    "created_desc": "b.created_at DESC, b.id DESC",
    "created_asc": "b.created_at ASC, b.id ASC",
    "updated_desc": "b.updated_at DESC, b.id DESC",
    "updated_asc": "b.updated_at ASC, b.id ASC",
    "title_asc": "b.title COLLATE NOCASE ASC, b.id ASC",
    "title_desc": "b.title COLLATE NOCASE DESC, b.id DESC",
    # NULL 体积排最后（无论升序降序）
    "size_desc": "b.content_size IS NULL, b.content_size DESC, b.id DESC",
    "size_asc": "b.content_size IS NULL, b.content_size ASC, b.id ASC",
}

DEFAULT_BOOKMARK_SORT = "created_desc"

#: 最新一条 download job（按 ROWID 倒序，created_at 相同也能取到最新那条）
_LATEST_JOB_JOIN = """
    LEFT JOIN (
        SELECT bookmark_id, status FROM (
            SELECT bookmark_id, status,
                   ROW_NUMBER() OVER (PARTITION BY bookmark_id ORDER BY ROWID DESC) AS rn
            FROM jobs WHERE kind = 'download'
        ) WHERE rn = 1
    ) lj ON lj.bookmark_id = b.id
"""

#: 下载状态判定（与 routers/bookmarks._classify_status 语义一致）
_STATUS_EXPR = """
    CASE
        WHEN lj.status IN ('running', 'pending') THEN 'downloading'
        WHEN b.oss_url IS NOT NULL AND b.oss_url != '' THEN 'cloud'
        WHEN b.content_path IS NOT NULL AND b.content_path != '' THEN 'local'
        WHEN lj.status = 'failed' THEN 'failed'
        ELSE 'pending'
    END
"""


def _bookmark_filters(
    *,
    list_id: int | None = None,
    type: str | None = None,
    tag_id: int | None = None,
    search: str | None = None,
    method: str | None = None,
    source_domain: str | None = None,
    storage: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    size_min: int | None = None,
    size_max: int | None = None,
    status: str | None = None,
) -> tuple[list[str], list, bool]:
    """构造书签筛选条件。

    返回 ``(where 片段, params, 是否需要 join 最新 job 表)``。

    - ``type`` 支持逗号分隔多选（``"video,gallery"``）
    - ``storage``: cloud=有 OSS 副本 / local=仅本地有文件 / none=都没有
    - ``date_from`` / ``date_to``: YYYY-MM-DD，按 created_at 的日期部分比较
    - ``size_min`` / ``size_max``: content_size 字节数区间
    - ``status``: cloud/local/downloading/failed/pending（只对 video/gallery 有意义）
    """
    where: list[str] = []
    params: list = []
    need_job = False

    if list_id is not None:
        where.append("b.list_id = ?")
        params.append(list_id)
    if type:
        types = [t.strip() for t in type.split(",") if t.strip()]
        if len(types) == 1:
            where.append("b.type = ?")
            params.append(types[0])
        elif types:
            where.append(f"b.type IN ({','.join('?' * len(types))})")
            params.extend(types)
    if search:
        where.append("(b.title LIKE ? OR b.description LIKE ? OR b.url LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like])
    if method:
        where.append("b.method = ?")
        params.append(method)
    if source_domain:
        where.append("b.source_domain = ?")
        params.append(source_domain)
    if storage == "cloud":
        where.append("(b.oss_url IS NOT NULL AND b.oss_url != '')")
    elif storage == "local":
        where.append("(b.oss_url IS NULL OR b.oss_url = '') AND b.content_path IS NOT NULL AND b.content_path != ''")
    elif storage == "none":
        where.append(
            "(b.oss_url IS NULL OR b.oss_url = '') AND (b.content_path IS NULL OR b.content_path = '')"
        )
    if storage:
        # 存储位置只对媒体类有意义（link/note 谈不上「已下载」），与 status 一致
        where.append("b.type IN ('video', 'gallery')")
    if date_from:
        where.append("substr(b.created_at, 1, 10) >= ?")
        params.append(date_from)
    if date_to:
        where.append("substr(b.created_at, 1, 10) <= ?")
        params.append(date_to)
    if size_min is not None:
        where.append("b.content_size IS NOT NULL AND b.content_size >= ?")
        params.append(size_min)
    if size_max is not None:
        where.append("b.content_size IS NOT NULL AND b.content_size <= ?")
        params.append(size_max)
    if status:
        need_job = True
        # 状态只对视频/图集有意义（非媒体类一律不参与）
        where.append("b.type IN ('video', 'gallery')")
        where.append(f"({_STATUS_EXPR}) = ?")
        params.append(status)

    return where, params, need_job


def list_bookmarks(
    db_path: Path,
    *,
    list_id: int | None = None,
    type: str | None = None,
    tag_id: int | None = None,
    search: str | None = None,
    sort: str = DEFAULT_BOOKMARK_SORT,
    status: str | None = None,
    method: str | None = None,
    source_domain: str | None = None,
    storage: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    size_min: int | None = None,
    size_max: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    """列出书签，支持排序与多维筛选。

    筛选全部下推到 SQL（不在 Python 层过滤）——否则 limit/offset 会先截断再过滤，
    结果数会少于用户预期，翻页也会漏数据。
    """
    where, params, need_job = _bookmark_filters(
        list_id=list_id,
        type=type,
        tag_id=tag_id,
        search=search,
        method=method,
        source_domain=source_domain,
        storage=storage,
        date_from=date_from,
        date_to=date_to,
        size_min=size_min,
        size_max=size_max,
        status=status,
    )
    sql = "SELECT b.* FROM bookmarks b"
    if need_job:
        sql += _LATEST_JOB_JOIN
    if tag_id is not None:
        sql += " JOIN bookmark_tags bt ON bt.bookmark_id = b.id"
        where.append("bt.tag_id = ?")
        params.append(tag_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    order = BOOKMARK_SORTS.get(sort or DEFAULT_BOOKMARK_SORT, BOOKMARK_SORTS[DEFAULT_BOOKMARK_SORT])
    sql += f" ORDER BY {order} LIMIT ? OFFSET ?"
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


def count_bookmarks_filtered(
    db_path: Path,
    *,
    list_id: int | None = None,
    type: str | None = None,
    tag_id: int | None = None,
    search: str | None = None,
    status: str | None = None,
    method: str | None = None,
    source_domain: str | None = None,
    storage: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    size_min: int | None = None,
    size_max: int | None = None,
) -> int:
    """筛选后的书签总数（与 list_bookmarks 的筛选条件完全一致）。

    用于前端显示「显示 N 条 / 共 M 条」——列表接口有 limit 上限，
    只看列表长度会误以为那就是全部。
    """
    where, params, need_job = _bookmark_filters(
        list_id=list_id,
        type=type,
        tag_id=tag_id,
        search=search,
        method=method,
        source_domain=source_domain,
        storage=storage,
        date_from=date_from,
        date_to=date_to,
        size_min=size_min,
        size_max=size_max,
        status=status,
    )
    sql = "SELECT COUNT(*) FROM bookmarks b"
    if need_job:
        sql += _LATEST_JOB_JOIN
    if tag_id is not None:
        sql += " JOIN bookmark_tags bt ON bt.bookmark_id = b.id"
        where.append("bt.tag_id = ?")
        params.append(tag_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    with conn_ctx(db_path) as conn:
        return conn.execute(sql, params).fetchone()[0]


def bookmark_statistics(
    db_path: Path,
    *,
    list_id: int | None = None,
    type: str | None = None,
    tag_id: int | None = None,
    search: str | None = None,
    method: str | None = None,
    source_domain: str | None = None,
    storage: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    size_min: int | None = None,
    size_max: int | None = None,
    top_n: int = 10,
) -> dict:
    """书签统计（支持与列表相同的筛选条件）。

    返回：
      - counts        : 按 type 的数量 + total
      - duration      : 总时长 / 平均 / 最长 / 中位 / 已知条数 / 覆盖率（秒）
      - size          : 总体积（字节）/ 有体积数据的条数
      - buckets       : 时长分布（<1min / 1-5min / 5-15min / 15-30min / >30min）
      - by_method     : 按解析方法分组（数量 + 总时长）
      - by_source     : 按来源域名分组（数量 + 总时长）
      - longest       : 最长的 N 条（id / 标题 / 时长 / 大小）
    """
    where, params, need_job = _bookmark_filters(
        list_id=list_id,
        type=type,
        tag_id=tag_id,
        search=search,
        method=method,
        source_domain=source_domain,
        storage=storage,
        date_from=date_from,
        date_to=date_to,
        size_min=size_min,
        size_max=size_max,
    )
    sql = "SELECT b.id, b.type, b.title, b.duration, b.content_size, b.method, b.source_domain FROM bookmarks b"
    if need_job:
        sql += _LATEST_JOB_JOIN
    if tag_id is not None:
        sql += " JOIN bookmark_tags bt ON bt.bookmark_id = b.id"
        where.append("bt.tag_id = ?")
        params.append(tag_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    with conn_ctx(db_path) as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["type"]] = counts.get(r["type"], 0) + 1
    counts["total"] = len(rows)

    durations = sorted(r["duration"] for r in rows if r["duration"] is not None and r["duration"] > 0)
    total_duration = sum(durations)
    known = len(durations)
    median = durations[len(durations) // 2] if durations else 0

    sizes = [r["content_size"] for r in rows if r["content_size"] is not None]
    total_size = sum(sizes)

    def bucket(lo, hi):
        if lo == hi:
            return sum(1 for d in durations if d == lo)
        return sum(1 for d in durations if lo < d <= hi)

    buckets = [
        {"label": "< 1 分钟", "count": bucket(0, 60)},
        {"label": "1 – 5 分钟", "count": bucket(60, 300)},
        {"label": "5 – 15 分钟", "count": bucket(300, 900)},
        {"label": "15 – 30 分钟", "count": bucket(900, 1800)},
        {"label": "> 30 分钟", "count": sum(1 for d in durations if d > 1800)},
    ]

    def group(key):
        out: dict[str, dict] = {}
        for r in rows:
            k = r.get(key) or "（未记录）"
            g = out.setdefault(k, {"count": 0, "duration": 0})
            g["count"] += 1
            if r["duration"]:
                g["duration"] += r["duration"]
        return dict(sorted(out.items(), key=lambda kv: -kv[1]["count"]))

    longest = sorted(
        (r for r in rows if r["duration"]),
        key=lambda r: -r["duration"],
    )[:top_n]

    return {
        "counts": counts,
        "duration": {
            "total": total_duration,
            "avg": round(total_duration / known) if known else 0,
            "median": median,
            "max": max(durations) if durations else 0,
            "known": known,
            "unknown": len(rows) - known,
            "coverage": round(known / len(rows), 4) if rows else 0.0,
        },
        "size": {
            "total": total_size,
            "known": len(sizes),
            "unknown": len(rows) - len(sizes),
        },
        "buckets": buckets,
        "by_method": group("method"),
        "by_source": group("source_domain"),
        "longest": [
            {
                "id": r["id"],
                "title": r["title"],
                "duration": r["duration"],
                "size": r["content_size"],
                "type": r["type"],
            }
            for r in longest
        ],
    }


def bookmark_facets(db_path: Path) -> dict:
    """返回筛选器的可选项（来源域名 / 解析方法 / 类型 / 日期范围 / 体积范围）。

    前端据此渲染下拉选项，避免把整个列表拉回来自己统计。
    """
    with conn_ctx(db_path) as conn:
        domains = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT source_domain FROM bookmarks "
                "WHERE source_domain IS NOT NULL AND source_domain != '' ORDER BY source_domain"
            )
        ]
        methods = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT method FROM bookmarks WHERE method IS NOT NULL AND method != '' ORDER BY method"
            )
        ]
        types = [r[0] for r in conn.execute("SELECT DISTINCT type FROM bookmarks ORDER BY type")]
        rng = conn.execute(
            "SELECT MIN(substr(created_at, 1, 10)), MAX(substr(created_at, 1, 10)), "
            "MIN(content_size), MAX(content_size) FROM bookmarks"
        ).fetchone()
    return {
        "source_domains": domains,
        "methods": methods,
        "types": types,
        "date_min": rng[0],
        "date_max": rng[1],
        "size_min": rng[2],
        "size_max": rng[3],
    }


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
        out[r["bookmark_id"]].append(
            {
                "id": r["id"],
                "name": r["name"],
                "color": r["color"],
            }
        )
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
    out = {"link": 0, "video": 0, "note": 0, "image": 0, "gallery": 0, "total": 0}
    for r in rows:
        out[r["type"]] = r["n"]
        out["total"] += r["n"]
    return out


def count_status_breakdown(
    db_path: Path,
    *,
    type: str | None = None,
    list_id: int | None = None,
    tag_id: int | None = None,
    search: str | None = None,
    method: str | None = None,
    source_domain: str | None = None,
    storage: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    size_min: int | None = None,
    size_max: int | None = None,
) -> dict[str, int]:
    """按「下载状态」统计 video/gallery 书签数。

    状态定义（与前端 BookmarkCard.computeStatus 一致）：
      - cloud       : oss_url IS NOT NULL（canonical 副本在云上）
      - local       : oss_url IS NULL AND content_path IS NOT NULL（仅本地有文件）
      - downloading : 有 status IN ('running','pending') 的 download job
      - failed      : 没 content，最近一条 download job status='failed'
      - pending     : 没 content，也无 active/failed job
      - idle        : 非视频/图集

    Returns: {"cloud": N, "local": N, "downloading": N, "failed": N, "pending": N,
              "media_total": N, "total": N}

    ``media_total`` 是视频+图集总数（不含 link/note/image），``total`` 是同 filter 下全部书签数。

    筛选条件与 ``list_bookmarks`` 共用 ``_bookmark_filters``，保证「列表条数」
    与「状态统计数字」始终一致。
    """
    where, params, _need_job = _bookmark_filters(
        list_id=list_id,
        type=type,
        tag_id=tag_id,
        search=search,
        method=method,
        source_domain=source_domain,
        storage=storage,
        date_from=date_from,
        date_to=date_to,
        size_min=size_min,
        size_max=size_max,
    )

    base_sql = "SELECT b.id, b.type, b.oss_url, b.content_path, b.local_released FROM bookmarks b"
    if tag_id is not None:
        base_sql += " JOIN bookmark_tags bt ON bt.bookmark_id = b.id"
        where.append("bt.tag_id = ?")
        params.append(tag_id)
    if where:
        base_sql += " WHERE " + " AND ".join(where)

    with conn_ctx(db_path) as conn:
        rows = conn.execute(base_sql, params).fetchall()

    if not rows:
        return {
            "cloud": 0, "local": 0, "downloading": 0, "failed": 0, "pending": 0,
            "media_total": 0, "total": 0,
        }

    # 收集 media 类型 id，一次查 jobs
    media_ids = [r["id"] for r in rows if r["type"] in ("video", "gallery")]
    latest_job_by_bm: dict[int, str] = {}
    if media_ids:
        placeholders = ",".join("?" * len(media_ids))
        sql_jobs = f"""
            SELECT j.bookmark_id, j.status, j.created_at
            FROM jobs j
            WHERE j.bookmark_id IN ({placeholders})
              AND j.kind = 'download'
            ORDER BY j.created_at DESC
        """
        with conn_ctx(db_path) as conn2:
            for r in conn2.execute(sql_jobs, media_ids).fetchall():
                bid = r["bookmark_id"]
                if bid not in latest_job_by_bm:  # ORDER BY DESC, first hit = newest
                    latest_job_by_bm[bid] = r["status"]

    out = {
        "cloud": 0, "local": 0, "downloading": 0, "failed": 0, "pending": 0,
        "media_total": 0, "total": 0,
    }
    for r in rows:
        out["total"] += 1
        if r["type"] not in ("video", "gallery"):
            continue
        out["media_total"] += 1
        bid = r["id"]
        last_job = latest_job_by_bm.get(bid)
        # 优先级：downloading > cloud > local > failed > pending
        # cloud 仅看 oss_url；不再用 local_released 区分 cloud/local
        if last_job in ("running", "pending"):
            out["downloading"] += 1
        elif r["oss_url"]:
            out["cloud"] += 1
        elif r["content_path"]:
            out["local"] += 1
        elif last_job == "failed":
            out["failed"] += 1
        else:
            out["pending"] += 1
    return out


def get_bookmark(db_path: Path, bookmark_id: int) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM bookmarks WHERE id = ?", (bookmark_id,)).fetchone()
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
        cur = conn.execute(f"INSERT INTO bookmarks ({cols}) VALUES ({placeholders})", fields)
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


def list_jobs(
    db_path: Path, limit: int = 50, status: str | None = None, kind: str | None = None
) -> list[dict]:
    """列出 jobs。可选过滤 status/kind。

    排序顺序：同状态内按 created_at DESC，**不同状态间**按下面优先级：
        running > pending > failed > done > 其它
    原因：monitor 页面只返前 200 条，按 created_at 排会让一批刚入队的
    pending 把仍进行的 running 挤到看不见。
    """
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
    # 状态优先级：running=0, pending=1, failed=2, done=3, 其它=4
    sql += (
        " ORDER BY "
        " CASE status "
        "  WHEN 'running' THEN 0 "
        "  WHEN 'pending' THEN 1 "
        "  WHEN 'failed' THEN 2 "
        "  WHEN 'done' THEN 3 "
        "  ELSE 4 "
        " END, "
        " created_at DESC LIMIT ?"
    )
    params.append(limit)
    with conn_ctx(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def count_jobs_by_status(
    db_path: Path, kind: str | None = None
) -> dict[str, int]:
    """返回 {status: count}，反映全表（不限 limit）的状态分布。

    用途：JobsMonitorPage 需要看到全数据库的状态计数，而不只是当前
    分页里的 500 条。
    """
    with conn_ctx(db_path) as conn:
        if kind:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs WHERE kind = ? GROUP BY status",
                (kind,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
            ).fetchall()
    return {r["status"]: r["n"] for r in rows}


def append_job_log(db_path: Path, job_id: str, message: str, level: str = "info") -> None:
    """追加一行 job 日志（监控页 /jobs/{id}/logs）。"""
    with conn_ctx(db_path) as conn:
        conn.execute(
            "INSERT INTO job_logs (job_id, level, message, ts) VALUES (?, ?, ?, ?)",
            (job_id, level, message, _now()),
        )


def bookmarks_with_failed_download_jobs(db_path: Path) -> list[dict]:
    """查出有 ``status='failed'`` 且 ``kind='download'`` job 的书签（去重）。

    返回 ``[{bookmark_id, failed_count, last_failed_at, last_job_id}, ...]``
    按最近失败时间降序。
    """
    sql = """
        SELECT
            bookmark_id,
            COUNT(*)        AS failed_count,
            MAX(created_at) AS last_failed_at,
            (SELECT id FROM jobs j2
              WHERE j2.bookmark_id = j.bookmark_id
                AND j2.kind = 'download'
                AND j2.status = 'failed'
              ORDER BY j2.created_at DESC LIMIT 1) AS last_job_id
        FROM jobs j
        WHERE kind = 'download' AND status = 'failed' AND bookmark_id IS NOT NULL
        GROUP BY bookmark_id
        ORDER BY last_failed_at DESC
    """
    with conn_ctx(db_path) as conn:
        rows = conn.execute(sql).fetchall()
        return [dict(r) for r in rows]


def bookmarks_with_active_download_job(db_path: Path) -> set[int]:
    """返回有 running / pending download job 的 bookmark_id 集合。"""
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT bookmark_id FROM jobs
            WHERE kind = 'download'
              AND status IN ('running', 'pending')
              AND bookmark_id IS NOT NULL
            """
        ).fetchall()
        return {r["bookmark_id"] for r in rows}


def bookmarks_with_any_download_job(db_path: Path) -> set[int]:
    """返回有任何一条 download job (任意状态) 的 bookmark_id 集合。

    用于服务启动时过滤：只对「从未尝试过下载」的 video bookmark 入队。
    避免对已失败过的 bookmark 重入队列（这些会让 jiji262 刷屏失败）。
    失败过的 bookmark 需要用户在 monitor 页面手动点重试。
    """
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT bookmark_id FROM jobs
            WHERE kind = 'download'
              AND bookmark_id IS NOT NULL
            """
        ).fetchall()
        return {r["bookmark_id"] for r in rows}


def list_bookmarks_undownloaded(db_path: Path, limit: int = 100) -> list[dict]:
    """返回所有「未下载过」的视频 bookmark（oss_url 为空），按 id 倒序。

    用途：服务启动时需查找哪些 video 没上传过 OSS，需要补下载 job。
    不是「未下载」状态才返回（bookmarks 表无 status 字段；依赖 oss_url 是否为空）。

    Args:
        limit: 最多返回多少条；传 0 或负数表示不限制。
    """
    with conn_ctx(db_path) as conn:
        if limit and limit > 0:
            rows = conn.execute(
                """
                SELECT id, type, url, share, title, method, oss_url
                FROM bookmarks
                WHERE type = 'video'
                  AND (oss_url IS NULL OR oss_url = '')
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, type, url, share, title, method, oss_url
                FROM bookmarks
                WHERE type = 'video'
                  AND (oss_url IS NULL OR oss_url = '')
                ORDER BY id DESC
                """,
            ).fetchall()
        return [dict(r) for r in rows]


def latest_download_job_status(db_path: Path, bookmark_ids: list[int]) -> dict[int, str]:
    """返回 {bookmark_id: 最新一条 download job 的 status}。

    未找到任何 download job 的 bookmark 不会出现。

    用 ``ROWID`` 作为"哪条最新"的判断（而不是 ``created_at``）——
    因为 ``create_job`` 里同一秒会插多条 job，``created_at`` 一致时退到 ``ROWID``。
    """
    if not bookmark_ids:
        return {}
    placeholders = ",".join("?" * len(bookmark_ids))
    sql = f"""
        SELECT bookmark_id, status FROM (
            SELECT bookmark_id, status, ROW_NUMBER() OVER (
                PARTITION BY bookmark_id ORDER BY ROWID DESC
            ) AS rn
            FROM jobs
            WHERE kind = 'download' AND bookmark_id IN ({placeholders})
        ) WHERE rn = 1
    """
    with conn_ctx(db_path) as conn:
        rows = conn.execute(sql, bookmark_ids).fetchall()
    return {r["bookmark_id"]: r["status"] for r in rows}


def list_job_logs(db_path: Path, job_id: str, limit: int = 2000) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT id, job_id, level, message, ts FROM job_logs WHERE job_id = ? ORDER BY id ASC LIMIT ?",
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


def delete_jobs_by_status(db_path: Path, status: str, kind: str | None = None) -> int:
    """批量删除指定 status 的 jobs（含日志），返回删除条数。

    用于「一键清理 failed jobs」类运维操作；不可用于 pending / running。
    """
    with conn_ctx(db_path) as conn:
        if kind:
            cur = conn.execute(
                "DELETE FROM jobs WHERE status = ? AND kind = ?",
                (status, kind),
            )
        else:
            cur = conn.execute("DELETE FROM jobs WHERE status = ?", (status,))
        return cur.rowcount


# ─── API Tokens (M1) ─────────────────────────────────────────


def create_api_token(
    db_path: Path,
    user_id: int,
    name: str,
    token_hash: str,
    scopes: str = "read,write",
    expires_at: str | None = None,
) -> int:
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, scopes, expires_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, name, token_hash, scopes, expires_at, _now()),
        )
        return cur.lastrowid


def get_api_token_by_hash(db_path: Path, token_hash: str) -> dict | None:
    with conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM api_tokens WHERE token_hash = ?", (token_hash,)).fetchone()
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


def create_agent(
    db_path: Path, agent_id: str, user_id: int, name: str, api_token: str, meta: str | None = None
) -> None:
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


def list_agents_extended(db_path: Path, user_id: int, online_threshold_sec: int = 60) -> list[dict]:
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
        row = conn.execute("SELECT * FROM agents WHERE api_token = ?", (api_token,)).fetchone()
        return dict(row) if row else None


# ─── Download Tasks (M2) ─────────────────────────────────────


def create_download_task(
    db_path: Path,
    share: str,
    url: str | None = None,
    method: str = "jiji262",
    priority: int = 0,
    bookmark_id: int | None = None,
    payload: str | None = None,
) -> int:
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
            row = conn.execute("SELECT * FROM download_tasks WHERE id = ?", (row["id"],)).fetchone()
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


def upsert_transcript(
    db_path: Path,
    bookmark_id: int,
    provider: str,
    text: str,
    language: str = "auto",
    segments: str | None = None,
    duration: float | None = None,
) -> int:
    """插入或更新书签的转写结果，返回 id。"""
    with conn_ctx(db_path) as conn:
        existing = conn.execute("SELECT id FROM transcripts WHERE bookmark_id = ?", (bookmark_id,)).fetchone()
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
        row = conn.execute("SELECT * FROM transcripts WHERE bookmark_id = ?", (bookmark_id,)).fetchone()
        return dict(row) if row else None


#: 文稿列表排序白名单
TRANSCRIPT_SORTS = {
    "created_desc":  "b.created_at DESC",
    "created_asc":   "b.created_at ASC",
    "updated_desc":  "(t.updated_at IS NULL), t.updated_at DESC",
    "updated_asc":   "(t.updated_at IS NULL) DESC, t.updated_at ASC",
    "duration_desc": "(COALESCE(t.duration, b.duration) IS NULL), COALESCE(t.duration, b.duration) DESC",
}

#: 文稿状态筛选白名单（none = 尚未转写）
TRANSCRIPT_STATUS_VALUES = ("done", "pending", "failed", "none")


def list_transcripts(
    db_path: Path,
    *,
    status: str | None = None,
    search: str | None = None,
    sort: str = "created_desc",
    limit: int = 30,
    offset: int = 0,
) -> dict:
    """列出云端视频的文稿情况（视频信息 + 转写状态 + 文稿预览）。

    只统计有 OSS 副本的 video 书签（与批量转写的候选池一致）。

    Returns: {"items": [...], "total": n, "counts": {"total","done","pending","failed","none"}}
    """
    base_where = "b.type = 'video' AND b.oss_url IS NOT NULL AND b.oss_url != ''"
    params: list = []
    if search:
        base_where += " AND b.title LIKE ?"
        params.append(f"%{search}%")
    if status in TRANSCRIPT_STATUS_VALUES:
        if status == "none":
            base_where += " AND b.transcript_status IS NULL"
        else:
            base_where += " AND b.transcript_status = ?"
            params.append(status)
    order = TRANSCRIPT_SORTS.get(sort, TRANSCRIPT_SORTS["created_desc"])

    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT b.id, b.title, b.url, b.duration, b.created_at, b.updated_at,
                   b.transcript_status,
                   t.id AS transcript_id, t.provider, t.language, t.text,
                   t.duration AS transcribe_duration, t.updated_at AS transcribed_at
            FROM bookmarks b
            LEFT JOIN transcripts t ON t.bookmark_id = b.id
            WHERE {base_where}
            ORDER BY {order}
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()

        counts = {"total": 0, "done": 0, "pending": 0, "failed": 0, "none": 0}
        for r in conn.execute(
            f"""
            SELECT COALESCE(b.transcript_status, 'none') AS s, COUNT(*) AS n
            FROM bookmarks b
            WHERE {base_where}
            GROUP BY s
            """,
            params,
        ).fetchall():
            counts[r["s"]] = r["n"]
            counts["total"] += r["n"]

    items = []
    for r in rows:
        d = dict(r)
        text = d.pop("text") or ""
        d["preview"] = text[:120].strip()
        d["has_text"] = bool(text.strip())
        items.append(d)
    return {"items": items, "total": counts["total"], "counts": counts}


# ─── OSS Settings（单行表 id=1）───────────────────────────


def _oss_default_row() -> dict:
    return {
        "id": 1,
        "enabled": 0,
        "provider": None,
        "bucket": None,
        "region": None,
        "endpoint_url": None,
        "domain": None,
        "access_key": None,
        "secret_key": None,
        "updated_at": None,
        "updated_by": None,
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
    allowed = {
        "enabled",
        "provider",
        "bucket",
        "region",
        "endpoint_url",
        "domain",
        "access_key",
        "secret_key",
    }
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


# ─── v10: 抖音 Cookie 加密存储 ─────────────────────────────


def create_cookie(
    db_path: Path,
    user_id: int,
    label: str,
    encrypted: bytes,
    cookie_len: int,
    nickname: str | None = None,
    sec_uid: str | None = None,
) -> int:
    """新增一条 Cookie（label 在同一 user 内唯一，重复则抛 ValueError）。

    encrypted 是 fernet 加密后的密文（bytes）。
    """
    if not label.strip():
        raise ValueError("label 不能为空")
    now = _now()
    with transaction(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO douyin_cookies "
            "(user_id, label, nickname, sec_uid, encrypted, cookie_len, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, label.strip(), nickname, sec_uid, encrypted, cookie_len, now, now),
        )
        return cur.lastrowid


def get_cookie(db_path: Path, cookie_id: int, user_id: int | None = None) -> dict | None:
    """拿一条 Cookie 记录（含密文）。

    user_id 不为空时做隔离校验（防止越权访问别人的 cookie）。
    """
    sql = "SELECT * FROM douyin_cookies WHERE id = ?"
    params: list = [cookie_id]
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(user_id)
    with conn_ctx(db_path) as conn:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None


def list_cookies(db_path: Path, user_id: int) -> list[dict]:
    """列出某用户的所有 Cookie（不含密文，只返回元数据）。"""
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT id, label, nickname, sec_uid, cookie_len, "
            "       created_at, updated_at, last_used, last_sync "
            "FROM douyin_cookies WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def update_cookie(
    db_path: Path,
    cookie_id: int,
    user_id: int,
    *,
    encrypted: bytes | None = None,
    cookie_len: int | None = None,
    label: str | None = None,
    nickname: str | None = None,
    sec_uid: str | None = None,
) -> None:
    """更新 Cookie。至少传一个字段才生效。"""
    fields: dict = {}
    if encrypted is not None:
        fields["encrypted"] = encrypted
    if cookie_len is not None:
        fields["cookie_len"] = cookie_len
    if label is not None:
        fields["label"] = label.strip()
    if nickname is not None:
        fields["nickname"] = nickname
    if sec_uid is not None:
        fields["sec_uid"] = sec_uid
    if not fields:
        return
    fields["updated_at"] = _now()
    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = cookie_id
    fields["user_id"] = user_id
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            f"UPDATE douyin_cookies SET {set_clause} WHERE id = :id AND user_id = :user_id",
            fields,
        )
        if cur.rowcount == 0:
            raise LookupError(f"cookie {cookie_id} not found or not owned by user {user_id}")


def touch_cookie_used(db_path: Path, cookie_id: int) -> None:
    """更新 last_used = now（每次同步启动时调）。"""
    with conn_ctx(db_path) as conn:
        conn.execute(
            "UPDATE douyin_cookies SET last_used = ? WHERE id = ?",
            (_now(), cookie_id),
        )


def mark_cookie_synced(
    db_path: Path,
    cookie_id: int,
    nickname: str | None = None,
    sec_uid: str | None = None,
) -> None:
    """同步成功后更新 last_sync + 昵称/sec_uid（如果返回了）。"""
    fields: dict = {"last_sync": _now()}
    if nickname:
        fields["nickname"] = nickname
    if sec_uid:
        fields["sec_uid"] = sec_uid
    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = cookie_id
    with conn_ctx(db_path) as conn:
        conn.execute(f"UPDATE douyin_cookies SET {set_clause} WHERE id = :id", fields)


def delete_cookie(db_path: Path, cookie_id: int, user_id: int) -> bool:
    """删除 Cookie（同步任务靠外键 CASCADE 一并删）。"""
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM douyin_cookies WHERE id = ? AND user_id = ?",
            (cookie_id, user_id),
        )
        return cur.rowcount > 0


# ─── v10: 收藏同步任务 ──────────────────────────────────────


def create_sync_run(
    db_path: Path,
    user_id: int,
    cookie_id: int,
    max_pages: int = 5,
    count_per_page: int = 20,
    cursor: int = 0,
    start_page: int = 1,
    payload: str | None = None,
) -> int:
    now = _now()
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO collection_sync_runs "
            "(user_id, cookie_id, status, cursor, max_pages, count_per_page, "
            "start_page, payload, created_at, log_lines) "
            "VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, '[]')",
            (user_id, cookie_id, cursor, max_pages, count_per_page,
             start_page, payload, now),
        )
        return cur.lastrowid


def get_sync_run(db_path: Path, run_id: int, user_id: int | None = None) -> dict | None:
    sql = "SELECT * FROM collection_sync_runs WHERE id = ?"
    params: list = [run_id]
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(user_id)
    with conn_ctx(db_path) as conn:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None


def list_sync_runs(db_path: Path, user_id: int, limit: int = 50) -> list[dict]:
    with conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM collection_sync_runs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def update_sync_run(db_path: Path, run_id: int, **fields) -> None:
    if not fields:
        return
    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = run_id
    with conn_ctx(db_path) as conn:
        conn.execute(f"UPDATE collection_sync_runs SET {set_clause} WHERE id = :id", fields)


def stop_sync_run(db_path: Path, run_id: int, user_id: int) -> bool:
    """手动停止一个 sync_run（仅 pending/running 可停）。

    返回 True 表示成功标记停止，False 表示任务不存在 / 不是当前用户 / 已停 / 已终态。

    真正的终止动作由 collection._do_sync 在每次写日志 / 翻页时
    检查 stopped_at 字段决定，所以这是个「软停」标记，不是 SIGKILL。
    """
    now = _now()
    with conn_ctx(db_path) as conn:
        cur = conn.execute(
            "UPDATE collection_sync_runs "
            "SET stopped_at = ?, status = 'failed', "
            "finished_at = COALESCE(finished_at, ?) "
            "WHERE id = ? AND user_id = ? AND status IN ('pending', 'running')",
            (now, now, run_id, user_id),
        )
        return cur.rowcount > 0


def append_sync_log(
    db_path: Path,
    run_id: int,
    level: str,
    source: str,
    msg: str,
) -> None:
    """追加一条执行日志到 sync_run。供 UI 实时轮询看进度。

    存储格式：JSON 数组，每条元素 ``{"ts", "level", "source", "msg"}``。
    内部用「读 → append → 写」同一把锁（conn_ctx 是 _lock 全局），不会撞到并发。
    消息太长 (> 4000 字符) 会截断，避免 row 膨胀。
    """
    import json as _json

    safe_msg = msg if len(msg) <= 4000 else msg[:4000] + "…"
    entry = {
        "ts": _now(),
        "level": (level or "info").lower(),
        "source": (source or "collection")[:32],
        "msg": safe_msg,
    }
    with conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT log_lines FROM collection_sync_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if not row:
            return
        try:
            lines = _json.loads(row["log_lines"] or "[]")
        except (TypeError, ValueError):
            lines = []
        if not isinstance(lines, list):
            lines = []
        lines.append(entry)
        # 上限 500 条，避免无限增长
        if len(lines) > 500:
            lines = lines[-500:]
        conn.execute(
            "UPDATE collection_sync_runs SET log_lines = ? WHERE id = ?",
            (_json.dumps(lines, ensure_ascii=False), run_id),
        )


def clear_sync_logs(db_path: Path, run_id: int) -> None:
    """重置 sync_run 的日志数组（启动新一轮同步时调）。"""
    with conn_ctx(db_path) as conn:
        conn.execute(
            "UPDATE collection_sync_runs SET log_lines = '[]' WHERE id = ?",
            (run_id,),
        )


def find_bookmark_by_aweme_id(db_path: Path, aweme_id: str) -> dict | None:
    """按 aweme_id 找书签（从 share / url 里正则取 15-22 位数字匹配）。

    收藏同步回填时长时用：已存在的书签要补 duration。
    """
    import re

    if not aweme_id:
        return None
    pat = re.compile(rf"\b{re.escape(str(aweme_id))}\b")
    with conn_ctx(db_path) as conn:
        rows = conn.execute("SELECT * FROM bookmarks").fetchall()
    for r in rows:
        for field in ("share", "url"):
            s = r[field]
            if s and pat.search(s):
                return dict(r)
    return None


def list_known_aweme_ids(db_path: Path, user_id: int | None = None) -> set[str]:
    """返回系统中所有已知 19 位数字 ID（用于增量去重）。

    系统是单用户设计，bookmarks 不带 user_id 列，所以这里忽略参数。
    用 SQL 提取（避免全量 load 到 Python）。share 字段里的纯数字也兜一下。
    """
    import re

    pat = re.compile(r"\b(\d{15,22})\b")
    out: set[str] = set()
    with conn_ctx(db_path) as conn:
        rows = conn.execute("SELECT share FROM bookmarks", ()).fetchall()
        for r in rows:
            s = r["share"]
            if not s:
                continue
            m = pat.search(s)
            if m:
                out.add(m.group(1))
    return out
