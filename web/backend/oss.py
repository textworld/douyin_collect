"""云存储客户端：七牛 + S3 通用接口。

配置来源优先级（按顺序取第一个有值的）：
  1. 数据库 oss_settings 表（通过 reload_from_db 加载，API 可写）
  2. 环境变量 QINIU_* / AWS_*（旧兼容，进程启动时快照）

配置更新流程：
  - API 调用 POST/PUT /api/settings/oss → database.update_oss_settings()
  - 立即调用 reload_from_db(DB_PATH) 刷新模块级 _cfg
  - 此后所有 oss.* 调用都使用新配置

上传时机：jobs.process_video_download 在视频下载完成后调用 upload_to_oss，
成功则把返回 URL 存入 bookmarks.oss_url。
"""

from __future__ import annotations

import sys
from pathlib import Path

_VALID_QINIU_REGIONS = {"z0", "z1", "z2", "na0", "as0"}

# ─── 模块级配置快照 ──────────────────────────────────────
_cfg: dict = {
    "provider": None,  # "s3" | "qiniu" | None
    "enabled": False,
    "bucket": None,
    "region": None,
    "endpoint_url": None,
    "domain": None,
    "access_key": None,
    "secret_key": None,
    "_has_qiniu": False,
    "_has_aws": False,
}


def reload_from_db(db_path: Path) -> dict:
    """从数据库读取 OSS 配置并覆盖模块级 _cfg。"""
    try:
        from . import database

        row = database.get_oss_settings(db_path)
        enabled = bool(row.get("enabled"))
        provider = (
            row.get("provider") or ("qiniu" if (row.get("access_key") or "") else "s3") if enabled else None
        )
        _cfg["provider"] = provider
        _cfg["enabled"] = enabled
        _cfg["bucket"] = row.get("bucket") if enabled else None
        _cfg["region"] = row.get("region") if enabled else None
        _cfg["endpoint_url"] = row.get("endpoint_url") if enabled else None
        _cfg["domain"] = row.get("domain") if enabled else None
        _cfg["access_key"] = row.get("access_key") if enabled else None
        _cfg["secret_key"] = row.get("secret_key") if enabled else None
        # 按 provider 计算内部标志位
        _cfg["_has_qiniu"] = enabled and (provider == "qiniu")
        _cfg["_has_aws"] = enabled and (provider == "s3")
    except Exception as e:
        print(f"[oss] reload_from_db failed: {e}", file=sys.stderr, flush=True)
    # region 校验（qiniu 时）——配置错误尽早暴露，不要等到上传才失败
    if _cfg["_has_qiniu"] and _cfg["region"] not in _VALID_QINIU_REGIONS:
        print(
            f"[oss] 警告: 七牛 region={_cfg['region']!r} 不在合法列表 {sorted(_VALID_QINIU_REGIONS)} 中，"
            "可能是把 AWS region 填到了七牛配置里",
            file=sys.stderr,
            flush=True,
        )
    return snapshot()


def reload_from_env() -> dict:
    """
    回退模式：DB 未启用时从环境变量读取配置。
    旧部署迁移期间用。正常流程走 reload_from_db。
    """
    global _cfg
    import os

    ak = os.environ.get("QINIU_ACCESS_KEY")
    sk = os.environ.get("QINIU_SECRET_KEY")
    bucket = os.environ.get("QINIU_BUCKET")
    domain = os.environ.get("QINIU_DOMAIN")
    region = os.environ.get("QINIU_REGION", "z0")
    aws_endpoint = os.environ.get("AWS_ENDPOINT_URL")
    aws_bucket = os.environ.get("AWS_BUCKET")
    aws_key = os.environ.get("AWS_ACCESS_KEY_ID")
    aws_secret = os.environ.get("AWS_SECRET_ACCESS_KEY")
    aws_region = os.environ.get("AWS_REGION", "us-east-1")

    has_qiniu = bool(bucket and ak and sk)
    has_aws = bool(aws_bucket and aws_key and aws_secret)

    _cfg["provider"] = "qiniu" if has_qiniu else ("s3" if has_aws else None)
    _cfg["enabled"] = has_qiniu or has_aws
    _cfg["bucket"] = bucket if has_qiniu else (aws_bucket if has_aws else None)
    _cfg["region"] = region if has_qiniu else (aws_region if has_aws else None)
    _cfg["endpoint_url"] = aws_endpoint if has_aws else None
    _cfg["domain"] = domain if has_qiniu else None
    _cfg["access_key"] = ak if has_qiniu else (aws_key if has_aws else None)
    _cfg["secret_key"] = sk if has_qiniu else (aws_secret if has_aws else None)
    _cfg["_has_qiniu"] = has_qiniu
    _cfg["_has_aws"] = has_aws

    if has_qiniu and region not in _VALID_QINIU_REGIONS:
        print(
            f"[oss] 警告: QINIU_REGION={region!r} 不在合法列表 {sorted(_VALID_QINIU_REGIONS)} 中，"
            "可能误填了 AWS region（如 us-east-1 / cn-east-1），上传可能失败",
            file=sys.stderr,
            flush=True,
        )

    print(
        f"[oss] reload from env: enabled={_cfg['enabled']} provider={_cfg['provider']}", file=sys.stderr, flush=True
    )
    return snapshot()


def snapshot() -> dict:
    return dict(_cfg)


def get_cfg() -> dict:
    """读取当前生效的配置快照（只读）。"""
    return snapshot()


def reset_cfg() -> None:
    """重置为未配置状态（全 None）。"""
    global _cfg
    _cfg.update(
        {
            "provider": None,
            "enabled": False,
            "bucket": None,
            "region": None,
            "endpoint_url": None,
            "domain": None,
            "access_key": None,
            "secret_key": None,
            "_has_qiniu": False,
            "_has_aws": False,
        }
    )


# ─── 对外只读属性（替代原有的 HAS_QINIU / HAS_AWS 等常量）──


def oss_enabled() -> bool:
    return bool(_cfg["enabled"])


def oss_provider() -> str | None:
    return _cfg["provider"]


def oss_bucket() -> str | None:
    return _cfg["bucket"]


# ─── 上传辅助（内部用，向后兼容） ────────────────────────


def _provider() -> str | None:
    return _cfg["provider"]


def _bucket() -> str | None:
    return _cfg["bucket"]


def _region() -> str | None:
    return _cfg["region"]


def _endpoint() -> str | None:
    return _cfg["endpoint_url"]


def _domain() -> str | None:
    return _cfg["domain"]


def _ak() -> str | None:
    return _cfg["access_key"]


def _sk() -> str | None:
    return _cfg["secret_key"]


def _has_qiniu() -> bool:
    return bool(_cfg["_has_qiniu"])


def _has_aws() -> bool:
    return bool(_cfg["_has_aws"])


# ─── 七牛上传 ────────────────────────────────────────────


def _qiniu_upload(local_path: Path, remote_key: str) -> str:
    import qiniu

    q = qiniu.Auth(_ak(), _sk())
    token = q.upload_token(_bucket(), remote_key)
    ret, info = qiniu.put_file(token, remote_key, str(local_path))
    if info.status_code != 200 or ret is None:
        raise RuntimeError(f"qiniu upload failed: {info.text_body}")
    return remote_key


def _make_qiniu_auth():
    import qiniu

    return qiniu.Auth(_ak(), _sk())


# ─── S3 上传 ─────────────────────────────────────────────


def _aws_upload(local_path: Path, remote_key: str) -> str:
    import boto3
    from botocore.config import Config

    cfg = Config(retries={"max_attempts": 3, "mode": "adaptive"}, connect_timeout=10, read_timeout=300)
    kwargs = dict(
        region_name=_region(),
        aws_access_key_id=_ak(),
        aws_secret_access_key=_sk(),
        config=cfg,
    )
    ep = _endpoint()
    if ep:
        kwargs["endpoint_url"] = ep

    s3 = boto3.client("s3", **kwargs)
    content_type = {
        ".mp4": "video/mp4",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(local_path.suffix.lower(), "application/octet-stream")

    try:
        s3.upload_file(str(local_path), _bucket(), remote_key, ExtraArgs={"ContentType": content_type})
    except Exception:
        s3.upload_file(str(local_path), _bucket(), remote_key)

    return remote_key


# ─── 统一入口 ────────────────────────────────────────────


def upload_to_oss(local_path: Path, remote_key: str | None = None) -> str | None:
    """上传本地文件，返回 object key（不是预签名 URL）。

    为什么要返回 key 而不是 URL：
      - 预签名 URL 会过期（默认 7 天），存进 DB 会很快失效
      - key 是稳定标识，URL 可以随时用 generate_presigned_url() 重新算
      - 调用方拿到 key 后可以：
          - 存进 bookmarks.oss_url
          - 调 generate_presigned_url(key) 获取一个临时可访问的 URL
          - 调 download_object(key) 拉取文件内容
    """
    if not oss_enabled():
        return None
    if remote_key is None:
        remote_key = f"videos/{local_path.name}"
    try:
        key = (
            _qiniu_upload(local_path, remote_key)
            if _has_qiniu()
            else (_aws_upload(local_path, remote_key) if _has_aws() else None)
        )
        if key:
            print(f"[oss] uploaded {local_path.name} → key={key}", file=sys.stderr, flush=True)
        return key
    except Exception as e:
        print(f"[oss] upload failed {local_path.name}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None


def generate_presigned_url(remote_key: str, expires_in: int = 7 * 24 * 3600) -> str | None:
    """计算一个临时可访问的 URL（不存 DB，按需生成）。

    - 七牛：返回公开域名 URL（不需要签名）
    - S3：返回预签名 URL，默认 7 天有效期

    文件路由 /api/files/{id} 本地缺失时会调本函数拿 URL 然后 302 跳转。
    """
    if not oss_enabled() or not remote_key:
        return None
    try:
        if _has_qiniu():
            # 七牛原生 SDK 用公开域名，不需要签名
            domain = _domain().rstrip("/") if _domain() else f"https://{_bucket()}.qiniucdn.com"
            return f"{domain}/{remote_key}"
        if _has_aws():
            import boto3
            from botocore.config import Config

            cfg = Config(
                retries={"max_attempts": 3, "mode": "adaptive"},
                connect_timeout=10,
                read_timeout=60,
            )
            kwargs = dict(
                region_name=_region(),
                aws_access_key_id=_ak(),
                aws_secret_access_key=_sk(),
                config=cfg,
            )
            ep = _endpoint()
            if ep:
                kwargs["endpoint_url"] = ep
            s3 = boto3.client("s3", **kwargs)
            return s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": _bucket(), "Key": remote_key},
                ExpiresIn=expires_in,
            )
    except Exception as e:
        print(
            f"[oss] generate_presigned_url failed {remote_key}: {type(e).__name__}: {e}",
            file=sys.stderr,
            flush=True,
        )
    return None


# ─── 额外操作：备份管理所需 ──────────────────────────────


def list_objects(prefix: str = "") -> list[dict]:
    if _has_aws() and not _has_qiniu():
        return _aws_list_objects(prefix)
    if _has_qiniu():
        return _qiniu_list_objects(prefix)
    return []


def download_object(key: str) -> bytes | None:
    if _has_aws() and not _has_qiniu():
        return _aws_download_object(key)
    if _has_qiniu():
        return _qiniu_download_object(key)
    return None


def extract_remote_key(oss_url: str) -> str | None:
    """从 oss_url 提取 remote key（用于从书签的 oss_url 反查对象）。

    支持:
      - 七牛/S3 公开域名:  https://<bucket>.<endpoint>/<key>?...
      - S3 虚拟主机:        https://<bucket>.s3.<region>.amazonaws.com/<key>?...
      - S3 路径风格:        https://<endpoint>/<bucket>/<key>?...
    """
    from urllib.parse import unquote, urlparse

    if not oss_url:
        return None
    try:
        p = urlparse(oss_url)
        path = p.path.lstrip("/")
        if not path:
            return None
        # 如果域名第一段是 bucket（虚拟主机风格），path 已经不包含 bucket
        # 如果是路径风格（自定义 endpoint），path 可能以 bucket/ 开头
        bucket = _bucket()
        if bucket and path.startswith(f"{bucket}/"):
            path = path[len(bucket) + 1 :]
        return unquote(path) if path else None
    except Exception:
        return None


def delete_object(key: str) -> bool:
    if _has_aws() and not _has_qiniu():
        return _aws_delete_object(key)
    if _has_qiniu():
        return _qiniu_delete_object(key)
    return False


# ─── AWS/S3 辅助 ─────────────────────────────────────────


def _aws_list_objects(prefix: str) -> list[dict]:
    try:
        import boto3

        kwargs = {"endpoint_url": _endpoint()} if _endpoint() else {}
        client = boto3.client(
            "s3", aws_access_key_id=_ak(), aws_secret_access_key=_sk(), region_name=_region(), **kwargs
        )
        full_prefix = f"{_bucket()}/{prefix}" if prefix else _bucket()
        paginator = client.get_paginator("list_objects_v2")
        items: list[dict] = []
        bucket_prefix = f"{_bucket()}/"
        for page in paginator.paginate(Bucket=_bucket(), Prefix=full_prefix):
            for o in page.get("Contents", []):
                k = o["Key"]
                if k.startswith(bucket_prefix):
                    k = k[len(bucket_prefix) :]
                items.append(
                    {
                        "key": k,
                        "size": o.get("Size", 0),
                        "last_modified": o.get("LastModified").isoformat() if o.get("LastModified") else None,
                    }
                )
        return items
    except Exception as e:
        print(f"[oss] list_objects failed: {e}", file=sys.stderr, flush=True)
        return []


def _aws_download_object(key: str) -> bytes | None:
    try:
        import io

        import boto3

        kwargs = {"endpoint_url": _endpoint()} if _endpoint() else {}
        client = boto3.client(
            "s3", aws_access_key_id=_ak(), aws_secret_access_key=_sk(), region_name=_region(), **kwargs
        )
        buf = io.BytesIO()
        client.download_fileobj(_bucket(), key, buf)
        return buf.getvalue()
    except Exception as e:
        print(f"[oss] download failed: {e}", file=sys.stderr, flush=True)
        return None


def _aws_delete_object(key: str) -> bool:
    try:
        import boto3

        kwargs = {"endpoint_url": _endpoint()} if _endpoint() else {}
        client = boto3.client(
            "s3", aws_access_key_id=_ak(), aws_secret_access_key=_sk(), region_name=_region(), **kwargs
        )
        client.delete_object(Bucket=_bucket(), Key=key)
        return True
    except Exception as e:
        print(f"[oss] delete failed: {e}", file=sys.stderr, flush=True)
        return False


# ─── 七牛辅助 ────────────────────────────────────────────


def _qiniu_list_objects(prefix: str) -> list[dict]:
    try:
        from qiniu import BucketManager

        q = _make_qiniu_auth()
        bm = BucketManager(q)
        marker = None
        items: list[dict] = []
        while True:
            ret, eof, info = bm.list(_bucket(), prefix=prefix, marker=marker, limit=1000)
            if info.status_code != 200:
                break
            for item in ret.get("items", []):
                items.append(
                    {"key": item["key"], "size": item.get("fsize", 0), "last_modified": item.get("putTime")}
                )
            if eof or not ret.get("marker"):
                break
            marker = ret.get("marker")
        return items
    except Exception as e:
        print(f"[oss] qiniu list failed: {e}", file=sys.stderr, flush=True)
        return []


def _qiniu_download_object(key: str) -> bytes | None:
    try:
        import requests

        url = f"{_domain()}/{key}" if _domain() else None
        if not url:
            from qiniu import BucketManager

            q = _make_qiniu_auth()
            bm = BucketManager(q)
            base = bm.bucket_host(_bucket(), domain=_domain())
            url = f"{base}/{key}"
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        return r.content
    except Exception as e:
        print(f"[oss] qiniu download failed: {e}", file=sys.stderr, flush=True)
        return None


def _qiniu_delete_object(key: str) -> bool:
    try:
        from qiniu import BucketManager

        q = _make_qiniu_auth()
        bm = BucketManager(q)
        ret, info = bm.delete(_bucket(), key)
        return info.status_code == 200 or info.status_code == 204
    except Exception as e:
        print(f"[oss] qiniu delete failed: {e}", file=sys.stderr, flush=True)
        return False
