"""Pydantic 模型集中地。

之前散在 app.py 的 6 个 section 里的 Model 都搬到这里，
router 文件只 import 不再自己定义。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

# ─── Auth ─────────────────────────────────────────────


class SetupRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    password: str = Field(..., min_length=4, max_length=128)


class LoginRequest(BaseModel):
    username: str
    password: str


class UserView(BaseModel):
    id: int
    username: str
    created_at: str

    @classmethod
    def from_row(cls, row: dict) -> UserView:
        return cls(id=row["id"], username=row["username"], created_at=row["created_at"])


# ─── Lists / Tags ─────────────────────────────────────


class ListIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    icon: str = "📁"
    color: str = "#888"


class ListView(BaseModel):
    id: int
    name: str
    icon: str
    color: str
    sort_order: int = 0
    bookmark_count: int = 0


class TagView(BaseModel):
    id: int
    name: str
    color: str
    bookmark_count: int = 0


class TagIn(BaseModel):
    name: str
    color: str = "#888"


# ─── Bookmarks ────────────────────────────────────────


class BookmarkIn(BaseModel):
    """手动新增书签（也支持 douyin 视频的特殊字段）。"""

    url: str | None = None
    share: str | None = None  # 抖音分享文本
    title: str | None = None
    description: str | None = None
    image_url: str | None = None
    list_id: int | None = None
    type: str = "link"  # link / video / note / image
    method: str = "jiji262"  # 解析方法（仅 type=video 有用；默认走 jiji262/douyin-downloader）
    tags: list[str] = Field(default_factory=list)
    fetch_metadata: bool = True  # 是否后台抓 metadata


class BookmarkPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    image_url: str | None = None
    list_id: int | None = None
    tags: list[str] | None = None


class MediaItem(BaseModel):
    """图集 / gallery 中的一张图片。

    与 BookmarkView 顶层字段的关系：
      - 第一张图同时存在 content_path/content_size/oss_url/local_released（与 video 一致）
      - 从第二张开始存在 media_items 列表里（避免表结构大幅变动）
    """

    path: str | None = None
    size: int | None = None
    oss_url: str | None = None  # object key；前端用 fileMediaUrl 拼访问 URL
    mime: str | None = None  # image/jpeg 等
    local_released: bool = False
    released_at: str | None = None


class BookmarkView(BaseModel):
    id: int
    url: str | None
    title: str | None
    description: str | None
    image_url: str | None
    favicon_url: str | None
    type: str  # link / video / note / image / gallery
    list_id: int | None
    content_path: str | None
    content_size: int | None
    share: str | None
    method: str | None
    source_domain: str | None
    oss_url: str | None
    local_released: bool = False
    released_at: str | None = None
    # v13：图集 / gallery 额外图片列表（除第一张以外的图）
    media_items: list[MediaItem] = Field(default_factory=list)
    created_at: str
    updated_at: str
    tags: list[TagView] = Field(default_factory=list)


class JobView(BaseModel):
    id: str
    kind: str
    bookmark_id: int | None
    status: str
    progress: float
    error: str | None = None
    full_error: str | None = None
    payload: str | None = None
    created_at: str
    updated_at: str
    started_at: str | None = None
    finished_at: str | None = None
    duration_ms: int | None = None


def job_view(row: dict) -> JobView:
    """从 dict 行构造 JobView，自动算 duration_ms。

    started_at/finished_at 都齐：duration = (finished - started) ms
    只齐 started_at 且 status==running：duration = (now - started)
    否则 duration=None。
    """
    started = row.get("started_at")
    finished = row.get("finished_at")
    duration_ms: int | None = None
    try:
        from datetime import datetime

        if started and finished:
            s = datetime.fromisoformat(started)
            f = datetime.fromisoformat(finished)
            duration_ms = max(0, int((f - s).total_seconds() * 1000))
        elif started and row.get("status") == "running":
            from datetime import datetime, timezone

            s = datetime.fromisoformat(started)
            now = datetime.now(s.tzinfo or timezone.utc)
            duration_ms = max(0, int((now - s).total_seconds() * 1000))
    except Exception:
        duration_ms = None
    return JobView(
        id=row["id"],
        kind=row["kind"],
        bookmark_id=row.get("bookmark_id"),
        status=row["status"],
        progress=row.get("progress", 0),
        error=row.get("error"),
        full_error=row.get("full_error"),
        payload=row.get("payload"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=started,
        finished_at=finished,
        duration_ms=duration_ms,
    )


class JobLogView(BaseModel):
    id: int
    job_id: str
    level: str
    message: str
    ts: str


# ─── API Tokens ───────────────────────────────────────


class TokenIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    scopes: str = "read,write"
    expires_in_days: int | None = None


class TokenView(BaseModel):
    id: int
    name: str
    scopes: str
    last_used: str | None
    expires_at: str | None
    created_at: str


class TokenCreated(BaseModel):
    id: int
    name: str
    token: str
    scopes: str
    created_at: str


# ─── Agents ───────────────────────────────────────────


class AgentRegisterIn(BaseModel):
    agent_id: str = Field(..., min_length=4, max_length=64)
    name: str = Field(..., min_length=1, max_length=64)
    meta: str | None = None


class AgentView(BaseModel):
    id: str
    name: str
    meta: str | None
    last_seen: str | None
    created_at: str
    online: bool = False
    current_task_id: int | None = None
    current_task_status: str | None = None


class AgentCreated(BaseModel):
    id: str
    name: str
    api_token: str
    created_at: str


class TaskIn(BaseModel):
    share: str | None = None
    url: str | None = None
    method: str = "jiji262"
    priority: int = 0
    bookmark_id: int | None = None


class TaskView(BaseModel):
    id: int
    share: str | None
    url: str | None
    method: str
    priority: int
    status: str
    agent_id: str | None
    proxy_used: str | None
    result_path: str | None
    result_size: int | None
    oss_url: str | None
    aweme_id: str | None
    title: str | None
    error: str | None
    bookmark_id: int | None
    created_at: str
    updated_at: str


# ─── ASR ──────────────────────────────────────────────


class TranscriptView(BaseModel):
    id: int
    bookmark_id: int
    provider: str
    language: str
    text: str
    duration: float | None = None
    created_at: str
    updated_at: str


class TranscriptSegmentView(BaseModel):
    start: float = 0.0
    end: float = 0.0
    text: str = ""


class TranscriptDetailView(TranscriptView):
    """文稿详情（含时间轴分段）。"""
    segments: list[TranscriptSegmentView] = []


class TranscriptListItem(BaseModel):
    """文稿列表行：视频信息 + 转写状态 + 文稿预览。"""
    id: int                      # bookmark_id
    title: str | None = None
    url: str | None = None
    duration: float | None = None
    created_at: str | None = None
    updated_at: str | None = None
    transcript_status: str | None = None
    transcript_id: int | None = None
    provider: str | None = None
    language: str | None = None
    transcribe_duration: float | None = None
    transcribed_at: str | None = None
    preview: str = ""
    has_text: bool = False


class TranscriptListResponse(BaseModel):
    items: list[TranscriptListItem]
    total: int
    counts: dict[str, int]


# ─── Import / Export ──────────────────────────────────


class ImportResult(BaseModel):
    imported: int
    failed: int
    errors: list[str]


# ─── Backups ──────────────────────────────────────────


class BackupView(BaseModel):
    key: str
    size: int
    last_modified: str | None


# ─── Config ───────────────────────────────────────────


class ConfigView(BaseModel):
    download_dir: str
    key_file: str
    key_file_exists: bool
    cdp_available: bool
    cdp_proxy_url: str | None
    oss_enabled: bool
    oss_provider: str | None
    oss_bucket: str | None
    download_concurrency: int | None = None  # 全局下载并发上限


# ─── v10: 收藏同步（TikHub fetch_user_collection_videos）──────────


class CookieIn(BaseModel):
    """新增/更新 Cookie。label 必填。"""

    label: str = Field(..., min_length=1, max_length=32)
    cookie: str = Field(
        ...,
        min_length=6,
        max_length=16384,
        description="网页版抖音 Cookie 原文，服务端会 Fernet 加密后存 BLOB。"
        "正常 200-2000 字符，超过 8000 可能是复制了非 cookie 内容（请求头/其他字段），请只粘贴 Cookie 行。",
    )


class CookieView(BaseModel):
    """返回给前端的 Cookie 列表项（不含密文，只示脱敏元数据）。"""

    id: int
    label: str
    nickname: str | None = None
    sec_uid: str | None = None
    cookie_len: int  # 原文字符串长度
    cookie_masked: str  # ****xxxx，示末 4 位字符
    created_at: str
    updated_at: str
    last_used: str | None = None
    last_sync: str | None = None


class SyncRunIn(BaseModel):
    """触发一次同步任务。

    ``method`` 决定用什么后端拉收藏列表：
      - ``tikhub``（默认）：HTTP API，一次性翻页拿全部「我的收藏」，
        速度快但受 TikHub 限流影响，详 见 ``tikhub_client.fetch_user_collections``。
      - ``jiji262``：走 jiji262/douyin-downloader 的 collect 模式，
        浏览器签名 + xbogus，对限流更鲁棒；只列不下载。可能在现有 cookie
        被抖音 ArgusSecurityPlugin 拒的情况下仍然失败。
    """

    cookie_id: int = Field(..., ge=1)
    max_pages: int = Field(5, ge=1, le=50)
    count_per_page: int = Field(20, ge=1, le=50)
    start_page: int = Field(1, ge=1, le=50, description="从第几页开始同步（1-indexed）")
    method: str = Field(
        "tikhub",
        pattern="^(tikhub|jiji262)$",
        description="收藏拉取方式：tikhub (默认) / jiji262",
    )


class SyncRunView(BaseModel):
    id: int
    cookie_id: int
    status: str  # pending/running/done/failed/stopped
    cursor: int
    max_pages: int
    count_per_page: int
    start_page: int = 1
    total_seen: int
    new_count: int
    skipped_count: int
    failed_count: int
    last_cursor: int | None
    logs: list[dict] = Field(default_factory=list)
    error: str | None = None
    payload: str | None = None
    method: str | None = None  # tikhub / jiji262，从 payload JSON 解出
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    stopped_at: str | None = None
    duration_ms: int | None = None
    log_lines: list[dict] = Field(
        default_factory=list,
        description="实时执行日志；运行中可读，结束后也可看历史。格式 [{ts, level, source, msg}]。",
    )


class SecretStatus(BaseModel):
    """FERNET key 状态（前端显示用）。"""

    fernet_ready: bool
    fernet_source: str | None  # "env" / "file"
    fernet_key_file: str


# ─── OSS Settings ─────────────────────────────────────


class OssSettingsView(BaseModel):
    """OSS 当前配置状态（密钥脱敏，只示末 4 位）。"""

    enabled: bool
    provider: str | None  # qiniu / s3 / None
    bucket: str | None
    region: str | None
    endpoint_url: str | None
    domain: str | None
    # 脱敏后密钥：None 表示未配置；字符串 "****xxxx" 示末 4 位
    access_key_masked: str | None
    secret_key_masked: str | None
    # 原始配置中有些字段未设置 → 那些项为 None
    qiniu_configured: bool  # QINIU_* 一组是否都设了
    aws_configured: bool  # AWS_* 一组是否都设了
    # 走哪个 provider（qiniu 优先，未配七牛走 s3）
    note: str | None = None  # 额外提示，如 region 非法


class OssTestResult(BaseModel):
    ok: bool
    provider: str | None
    bucket: str | None
    object_count: int  # list_objects 返回的对象数
    sample_key: str | None  # 第一个对象的 key（证明可访问）
    error: str | None  # 失败信息
    latency_ms: int  # 探测耗时


# ─── Helpers ──────────────────────────────────────────


def bookmark_view(row: dict) -> BookmarkView:
    """从 dict 行构造 BookmarkView（保留向后兼容 _bookmark_view 函数名）。"""
    # media_items 是 JSON；可能为 None / 损坏 JSON / 旧库 NULL
    media_items_raw = row.get("media_items")
    media_items: list[MediaItem] = []
    if media_items_raw:
        try:
            import json

            data = json.loads(media_items_raw) if isinstance(media_items_raw, str) else media_items_raw
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        media_items.append(
                            MediaItem(
                                path=item.get("path"),
                                size=item.get("size"),
                                oss_url=item.get("oss_url"),
                                mime=item.get("mime"),
                                local_released=bool(item.get("local_released") or 0),
                                released_at=item.get("released_at"),
                            )
                        )
        except Exception:
            # JSON 损坏不应让列表 API 挂掉；记个默认空列表
            media_items = []
    return BookmarkView(
        id=row["id"],
        url=row.get("url"),
        title=row.get("title"),
        description=row.get("description"),
        image_url=row.get("image_url"),
        favicon_url=row.get("favicon_url"),
        type=row["type"],
        list_id=row.get("list_id"),
        content_path=row.get("content_path"),
        content_size=row.get("content_size"),
        share=row.get("share"),
        method=row.get("method"),
        source_domain=row.get("source_domain"),
        oss_url=row.get("oss_url"),
        local_released=bool(row.get("local_released") or 0),
        released_at=row.get("released_at"),
        media_items=media_items,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        tags=[TagView(**t) for t in row.get("tags", [])],
    )


# 向后兼容
_bookmark_view = bookmark_view
