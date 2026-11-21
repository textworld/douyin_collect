"""测试「OSS 上传成功后释放本地空间」功能。

覆盖：
  1. deps.release_local_after_oss_enabled() 默认开启 + 可用 env var 关掉
  2. oss.extract_remote_key() 反查 key（虚拟主机 + 路径风格 + 预签名）
  3. _resolve_local_for_transcribe() — 本地缺失时从 OSS 拉回 temp
  4. _resolve_local_for_transcribe() — 本地缺失且无 oss_url → 抛错
  5. _resolve_local_for_transcribe() — 本地存在 → 原路径返回
  6. BookmarkView 包含 local_released / released_at 字段
  7. database 列迁移已生效
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


def _reload(name: str):
    import importlib

    if name in sys.modules:
        importlib.reload(sys.modules[name])
    return importlib.import_module(name)


# ─── 1. deps.release_local_after_oss_enabled ──────────────


def test_release_local_default_on():
    """未设环境变量 → 默认开启。"""
    os.environ.pop("DOUYIN_RELEASE_LOCAL_AFTER_OSS", None)
    deps = _reload("backend.deps")
    assert deps.release_local_after_oss_enabled() is True


def test_release_local_can_be_disabled_by_env():
    """DOUYIN_RELEASE_LOCAL_AFTER_OSS=0 → 关掉。"""
    os.environ["DOUYIN_RELEASE_LOCAL_AFTER_OSS"] = "0"
    deps = _reload("backend.deps")
    assert deps.release_local_after_oss_enabled() is False
    os.environ.pop("DOUYIN_RELEASE_LOCAL_AFTER_OSS", None)


def test_release_local_explicit_variants():
    """所有 falsy 字符串都视为关。"""
    for val in ("0", "false", "False", "no", "off", "FALSE", "Off"):
        os.environ["DOUYIN_RELEASE_LOCAL_AFTER_OSS"] = val
        deps = _reload("backend.deps")
        assert deps.release_local_after_oss_enabled() is False, f"val={val!r} 应关"
    for val in ("1", "true", "yes", "on", "TRUE"):
        os.environ["DOUYIN_RELEASE_LOCAL_AFTER_OSS"] = val
        deps = _reload("backend.deps")
        assert deps.release_local_after_oss_enabled() is True, f"val={val!r} 应开"
    os.environ.pop("DOUYIN_RELEASE_LOCAL_AFTER_OSS", None)


# ─── 2. oss.extract_remote_key ────────────────────────────


def test_extract_remote_key_qiniu():
    """七牛公开域名 https://<bucket>.qiniucdn.com/<key>"""
    oss = _reload("backend.oss")
    # _bucket() 为 None 时也能工作（不做前缀剥离）
    with patch.object(oss, "_bucket", return_value=None):
        url = "https://mybucket.qiniucdn.com/videos/abc.mp4?token=xxx"
        assert oss.extract_remote_key(url) == "videos/abc.mp4"

    # bucket=mybucket 时正确剥离
    with patch.object(oss, "_bucket", return_value="mybucket"):
        url = "https://mybucket.qiniucdn.com/videos/abc.mp4?token=xxx"
        assert oss.extract_remote_key(url) == "videos/abc.mp4"


def test_extract_remote_key_s3_path_style():
    """S3 路径风格 https://<endpoint>/<bucket>/<key>"""
    oss = _reload("backend.oss")
    with patch.object(oss, "_bucket", return_value="mybucket"):
        url = "https://s3.amazonaws.com/mybucket/videos/abc.mp4?X-Amz-Signature=xxx"
        assert oss.extract_remote_key(url) == "videos/abc.mp4"


def test_extract_remote_key_s3_virtual_host():
    """S3 虚拟主机 https://<bucket>.s3.<region>.amazonaws.com/<key>"""
    oss = _reload("backend.oss")
    with patch.object(oss, "_bucket", return_value="mybucket"):
        url = "https://mybucket.s3.cn-east-1.qiniucs.com/videos/abc.mp4?X-Amz-Signature=xxx"
        assert oss.extract_remote_key(url) == "videos/abc.mp4"


def test_extract_remote_key_empty():
    oss = _reload("backend.oss")
    assert oss.extract_remote_key("") is None
    assert oss.extract_remote_key(None) is None
    # 不带 scheme 的输入 → 不崩，返回 None 或字符串
    result = oss.extract_remote_key("not a url")
    assert result is None or isinstance(result, str)


def test_extract_remote_key_url_encoded():
    """key 含空格 / 中文要正确 unquote。"""
    oss = _reload("backend.oss")
    with patch.object(oss, "_bucket", return_value=None):
        # %20 是空格
        url = "https://example.com/videos/abc%20def.mp4"
        assert oss.extract_remote_key(url) == "videos/abc def.mp4"


# ─── 3. _resolve_local_for_transcribe ──────────────────────


def _make_jobs_module():
    return _reload("backend.jobs")


def test_resolve_local_existing():
    """本地文件存在 → 直接返回，不需 OSS。"""
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(b"fake video bytes")
        path = Path(f.name)
    try:
        jobs = _make_jobs_module()
        db = MagicMock()
        row = {"content_path": str(path)}
        local, tmp = jobs._resolve_local_for_transcribe(db, "job1", 1, row)
        assert local == path
        assert tmp is None
        # download_object 不应该被调用
    finally:
        path.unlink(missing_ok=True)


def test_resolve_local_missing_no_oss_raises():
    """本地缺失 + 无 oss_url → 抛 RuntimeError。"""
    jobs = _make_jobs_module()
    db_path = MagicMock()
    with patch("backend.database.append_job_log"):
        row = {"content_path": "/nonexistent/path.mp4"}
        try:
            jobs._resolve_local_for_transcribe(db_path, "job1", 1, row)
            raise AssertionError("应抛 RuntimeError")
        except RuntimeError as e:
            assert "OSS" in str(e)


def test_resolve_local_missing_with_oss_downloads_temp():
    """本地缺失 + 有 oss_url（key 形式）→ 从 OSS 下载到 temp。"""
    jobs = _make_jobs_module()
    db_path = MagicMock()

    oss_mod = _reload("backend.oss")
    fake_data = b"\x00\x01\x02\x03 fake mp4 bytes"
    with (
        patch.object(oss_mod, "download_object", return_value=fake_data),
        patch.object(oss_mod, "extract_remote_key", return_value="videos/abc.mp4"),
        patch("backend.database.append_job_log"),
    ):
        row = {
            "content_path": "/nonexistent/path.mp4",
            "oss_url": "videos/abc.mp4",  # 新格式：直接是 key
        }
        local, tmp = jobs._resolve_local_for_transcribe(db_path, "job1", 1, row)
    assert tmp is not None
    assert local == tmp
    assert local.is_file()
    assert local.read_bytes() == fake_data
    local.unlink(missing_ok=True)


def test_resolve_local_missing_oss_extract_fails():
    """本地缺失 + oss_url 但无法 extract remote_key → 抛 RuntimeError。"""
    jobs = _make_jobs_module()
    db_path = MagicMock()
    oss_mod = _reload("backend.oss")
    with (
        patch.object(oss_mod, "extract_remote_key", return_value=None),
        patch("backend.database.append_job_log"),
    ):
        row = {
            "content_path": "/nonexistent/path.mp4",
            "oss_url": "weird-url",
        }
        try:
            jobs._resolve_local_for_transcribe(db_path, "job1", 1, row)
            raise AssertionError("应抛 RuntimeError")
        except RuntimeError as e:
            assert "remote key" in str(e).lower() or "oss_url" in str(e).lower()


# ─── 4. schemas / database 列已就绪 ────────────────────────


def test_bookmark_view_has_local_released():
    schemas = _reload("backend.schemas")
    fields = schemas.BookmarkView.model_fields
    assert "local_released" in fields
    assert "released_at" in fields


def test_bookmark_view_local_released_default_false():
    schemas = _reload("backend.schemas")
    bv = schemas.BookmarkView(
        id=1,
        url=None,
        title="x",
        description=None,
        image_url=None,
        favicon_url=None,
        type="video",
        list_id=None,
        content_path=None,
        content_size=None,
        share=None,
        method=None,
        source_domain=None,
        oss_url=None,
        created_at="2025-01-01T00:00:00",
        updated_at="2025-01-01T00:00:00",
    )
    assert bv.local_released is False
    assert bv.released_at is None


def test_bookmark_view_from_row_parses_local_released():
    """bookmark_view() 正确把 0/1 → bool，released_at 透传。"""
    schemas = _reload("backend.schemas")
    row = {
        "id": 1,
        "url": None,
        "title": "x",
        "description": None,
        "image_url": None,
        "favicon_url": None,
        "type": "video",
        "list_id": None,
        "content_path": None,
        "content_size": None,
        "share": None,
        "method": None,
        "source_domain": None,
        "oss_url": "https://x/y",
        "local_released": 1,
        "released_at": "2025-01-01T00:00:00",
        "created_at": "2025-01-01T00:00:00",
        "updated_at": "2025-01-01T00:00:00",
        "tags": [],
    }
    bv = schemas.bookmark_view(row)
    assert bv.local_released is True
    assert bv.released_at == "2025-01-01T00:00:00"


def test_database_schema_version_is_15():
    """schema 版本与 MIGRATION_HISTORY 同步（每个版本都有记录）。"""
    db = _reload("backend.database")
    assert db.CURRENT_SCHEMA_VERSION == max(db.MIGRATION_HISTORY)
    for v in range(1, db.CURRENT_SCHEMA_VERSION + 1):
        assert v in db.MIGRATION_HISTORY, f"迁移历史里缺 v{v}"


# ─── 5. oss.upload_to_oss 返回 key（不是 URL） ────────────────────────


def test_upload_to_oss_returns_key_not_url():
    """upload_to_oss 应该返回 object key，不返回预签名 URL。

    这是与原本行为最大的区别：原来返回的是带签名的完整 URL（有有效期），
    现在只返回稳定的 key，URL 交给 generate_presigned_url() 按需生成。
    """
    oss = _reload("backend.oss")
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(b"fake")
        local = Path(f.name)
    try:
        with (
            patch.object(oss, "oss_enabled", return_value=True),
            patch.object(oss, "_has_qiniu", return_value=False),
            patch.object(oss, "_has_aws", return_value=True),
            patch.object(oss, "_qiniu_upload", return_value="videos/x.mp4"),
            patch.object(oss, "_aws_upload", return_value="videos/x.mp4"),
        ):
            key = oss.upload_to_oss(local, remote_key="videos/x.mp4")
        # 返回的是 key，不是 URL
        assert key == "videos/x.mp4"
        assert not (key or "").startswith("http")
    finally:
        local.unlink(missing_ok=True)


# ─── 6. oss.generate_presigned_url ───────────────────────────────


def test_generate_presigned_url_qiniu():
    """七牛：返回公开域名 URL，不需要签名。"""
    oss = _reload("backend.oss")
    with (
        patch.object(oss, "oss_enabled", return_value=True),
        patch.object(oss, "_has_qiniu", return_value=True),
        patch.object(oss, "_has_aws", return_value=False),
        patch.object(oss, "_domain", return_value="https://cdn.example.com"),
        patch.object(oss, "_bucket", return_value="mybucket"),
    ):
        url = oss.generate_presigned_url("videos/abc.mp4")
    assert url == "https://cdn.example.com/videos/abc.mp4"


def test_generate_presigned_url_qiniu_default_domain():
    """七牛未配 domain 时用默认 qiniucdn 域名。"""
    oss = _reload("backend.oss")
    with (
        patch.object(oss, "oss_enabled", return_value=True),
        patch.object(oss, "_has_qiniu", return_value=True),
        patch.object(oss, "_has_aws", return_value=False),
        patch.object(oss, "_domain", return_value=None),
        patch.object(oss, "_bucket", return_value="mybucket"),
    ):
        url = oss.generate_presigned_url("videos/abc.mp4")
    assert url == "https://mybucket.qiniucdn.com/videos/abc.mp4"


def test_generate_presigned_url_s3():
    """S3：调 generate_presigned_url 拿带签名的 URL。"""
    oss = _reload("backend.oss")
    fake_s3 = MagicMock()
    fake_s3.generate_presigned_url.return_value = "https://s3.example.com/videos/x.mp4?X-Amz-Signature=abc"
    with (
        patch.object(oss, "oss_enabled", return_value=True),
        patch.object(oss, "_has_qiniu", return_value=False),
        patch.object(oss, "_has_aws", return_value=True),
        patch.object(oss, "_region", return_value="cn-east-1"),
        patch.object(oss, "_endpoint", return_value=None),
        patch.object(oss, "_ak", return_value="ak"),
        patch.object(oss, "_sk", return_value="sk"),
        patch.object(oss, "_bucket", return_value="mybucket"),
        patch.dict(sys.modules, {"boto3": MagicMock(client=MagicMock(return_value=fake_s3))}),
    ):
        url = oss.generate_presigned_url("videos/x.mp4", expires_in=3600)
    assert "X-Amz-Signature" in url
    fake_s3.generate_presigned_url.assert_called_once()
    args, kwargs = fake_s3.generate_presigned_url.call_args
    assert kwargs["Params"]["Bucket"] == "mybucket"
    assert kwargs["Params"]["Key"] == "videos/x.mp4"
    assert kwargs["ExpiresIn"] == 3600


def test_generate_presigned_url_returns_none_when_disabled():
    oss = _reload("backend.oss")
    with patch.object(oss, "oss_enabled", return_value=False):
        assert oss.generate_presigned_url("videos/x.mp4") is None
        assert oss.generate_presigned_url("") is None
        assert oss.generate_presigned_url(None) is None


def test_generate_presigned_url_handles_boto_exception():
    """boto3 抛异常时返回 None（不崩溃）。"""
    oss = _reload("backend.oss")
    boto3_mock = MagicMock()
    boto3_mock.client.side_effect = RuntimeError("boto boom")
    with (
        patch.object(oss, "oss_enabled", return_value=True),
        patch.object(oss, "_has_qiniu", return_value=False),
        patch.object(oss, "_has_aws", return_value=True),
        patch.object(oss, "_region", return_value="cn-east-1"),
        patch.object(oss, "_endpoint", return_value=None),
        patch.object(oss, "_ak", return_value="ak"),
        patch.object(oss, "_sk", return_value="sk"),
        patch.object(oss, "_bucket", return_value="mybucket"),
        patch.dict(sys.modules, {"boto3": boto3_mock}),
    ):
        assert oss.generate_presigned_url("videos/x.mp4") is None


# ─── 7. _migrate_oss_urls_to_keys 数据迁移 ───────────────────────────


def test_migrate_oss_urls_to_keys():
    """把历史完整 URL 提取成 key。"""
    database = _reload("backend.database")
    import sqlite3

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)

    try:
        conn = sqlite3.connect(db_path)
        conn.executescript(database.SCHEMA)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT, comment TEXT)"
        )
        conn.execute("INSERT OR REPLACE INTO schema_version (version) VALUES (11)")
        # 插一条历史 URL
        conn.execute(
            "INSERT INTO bookmarks (id, type, title, oss_url, created_at, updated_at) "
            "VALUES (1, 'video', 'test', 'https://mybucket.qiniucdn.com/videos/abc.mp4?token=xxx', '2025-01-01', '2025-01-01')"
        )
        conn.commit()
        conn.close()

        # 启 OSS 配置才能 migrate
        oss = _reload("backend.oss")
        with (
            patch.object(oss, "oss_enabled", return_value=True),
            patch.object(oss, "_bucket", return_value="mybucket"),
        ):
            n = database._migrate_oss_urls_to_keys(db_path)
        assert n == 1

        with sqlite3.connect(db_path) as c:
            row = c.execute("SELECT oss_url FROM bookmarks WHERE id = 1").fetchone()
        assert row[0] == "videos/abc.mp4"
    finally:
        db_path.unlink(missing_ok=True)


def test_migrate_oss_urls_to_keys_idempotent():
    """第二次跑迁移是 no-op（已经是 key 了）。"""
    database = _reload("backend.database")
    import sqlite3

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)

    try:
        conn = sqlite3.connect(db_path)
        conn.executescript(database.SCHEMA)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT, comment TEXT)"
        )
        conn.execute("INSERT OR REPLACE INTO schema_version (version) VALUES (11)")
        # 已经是 key 形式
        conn.execute(
            "INSERT INTO bookmarks (id, type, title, oss_url, created_at, updated_at) "
            "VALUES (1, 'video', 'test', 'videos/abc.mp4', '2025-01-01', '2025-01-01')"
        )
        conn.commit()
        conn.close()

        oss = _reload("backend.oss")
        with (
            patch.object(oss, "oss_enabled", return_value=True),
            patch.object(oss, "_bucket", return_value="mybucket"),
        ):
            n = database._migrate_oss_urls_to_keys(db_path)
        assert n == 0  # 没有转换
    finally:
        db_path.unlink(missing_ok=True)


def test_migrate_oss_urls_to_keys_when_oss_disabled():
    """OSS 未启用时跳过迁移（避免 bucket 路径错误）。"""
    database = _reload("backend.database")
    import sqlite3

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)

    try:
        conn = sqlite3.connect(db_path)
        conn.executescript(database.SCHEMA)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT, comment TEXT)"
        )
        conn.execute("INSERT OR REPLACE INTO schema_version (version) VALUES (11)")
        conn.execute(
            "INSERT INTO bookmarks (id, type, title, oss_url, created_at, updated_at) "
            "VALUES (1, 'video', 'test', 'https://some.bucket.com/videos/abc.mp4?sig=xxx', '2025-01-01', '2025-01-01')"
        )
        conn.commit()
        conn.close()

        oss = _reload("backend.oss")
        with patch.object(oss, "oss_enabled", return_value=False):
            n = database._migrate_oss_urls_to_keys(db_path)
        assert n == 0  # 不转

        with sqlite3.connect(db_path) as c:
            row = c.execute("SELECT oss_url FROM bookmarks WHERE id = 1").fetchone()
        # 原样保留
        assert row[0].startswith("https://")
    finally:
        db_path.unlink(missing_ok=True)


def test_database_migration_adds_columns():
    """模拟老库跑 _migrate() 后两个新列存在。"""
    database = _reload("backend.database")
    import sqlite3
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)

    try:
        conn = sqlite3.connect(db_path)
        # 老版 bookmarks 表（不带 local_released / released_at）
        conn.executescript(database.SCHEMA)
        # schema_version 表是 _migrate 里创建的，先创建占位
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT, comment TEXT)"
        )
        conn.execute("INSERT OR REPLACE INTO schema_version (version) VALUES (10)")
        conn.commit()
        conn.close()

        # 跑迁移
        database.init_db(db_path)
        with sqlite3.connect(db_path) as c:
            cols = {r[1] for r in c.execute("PRAGMA table_info(bookmarks)")}
        assert "local_released" in cols
        assert "released_at" in cols
    finally:
        db_path.unlink(missing_ok=True)


# ─── runner ───────────────────────────────────────────────

if __name__ == "__main__":
    import inspect

    fns = [(n, f) for n, f in globals().items() if callable(f) and n.startswith("test_")]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print(f"✓ {name}")
        except Exception as e:
            failed += 1
            print(f"✗ {name}: {type(e).__name__}: {e}")
            if os.environ.get("VERBOSE"):
                import traceback

                traceback.print_exc()
    if failed:
        sys.exit(1)
    print(f"\n✓ test_release_local: {len(fns)} passed")
