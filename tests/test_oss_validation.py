"""测试 OSS 配置加载与校验。

oss.py 现在是 DB-backed 运行时配置（reload_from_db 优先，reload_from_env 为
旧部署兼容回退）。本文件测的是 env 回退路径的行为，以及 region 校验是否
在配置错误时给出警告而不是等到上传才失败。
"""

import contextlib
import importlib
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


def _reload_oss():
    """重新加载 oss.py 并走一遍 env 回退加载（让 env var 生效）。"""
    if "backend.oss" in sys.modules:
        oss = importlib.reload(sys.modules["backend.oss"])
    else:
        import backend.oss

        oss = sys.modules["backend.oss"]
    oss.reload_from_env()
    return oss


def _env_snapshot(monkeypatch):
    """把 OSS 相关 env 全部清掉，避免宿主机环境泄漏进测试。"""
    for k in (
        "QINIU_BUCKET", "QINIU_ACCESS_KEY", "QINIU_SECRET_KEY",
        "QINIU_REGION", "QINIU_DOMAIN",
        "AWS_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
        "AWS_ENDPOINT_URL", "AWS_REGION",
    ):
        monkeypatch.delenv(k, raising=False)


def test_valid_qiniu_region(monkeypatch):
    _env_snapshot(monkeypatch)
    monkeypatch.setenv("QINIU_BUCKET", "test-bucket")
    monkeypatch.setenv("QINIU_ACCESS_KEY", "ak")
    monkeypatch.setenv("QINIU_SECRET_KEY", "sk")
    monkeypatch.setenv("QINIU_REGION", "z0")
    oss = _reload_oss()
    assert oss.oss_enabled() is True
    assert oss.oss_provider() == "qiniu"
    assert oss.snapshot()["region"] in oss._VALID_QINIU_REGIONS


def test_invalid_qiniu_region_warns(monkeypatch, capsys):
    """误填 AWS 风格 region 应该 warn（stderr），但配置本身仍生效。"""
    _env_snapshot(monkeypatch)
    monkeypatch.setenv("QINIU_BUCKET", "test-bucket")
    monkeypatch.setenv("QINIU_ACCESS_KEY", "ak")
    monkeypatch.setenv("QINIU_SECRET_KEY", "sk")
    monkeypatch.setenv("QINIU_REGION", "cn-east-1")
    oss = _reload_oss()
    assert oss.oss_enabled() is True
    assert oss.snapshot()["region"] not in oss._VALID_QINIU_REGIONS
    err = capsys.readouterr().err
    assert "QINIU_REGION" in err, "非法 region 没有写警告到 stderr"


def test_no_oss_is_ok(monkeypatch):
    """OSS 完全没配置时不警告（允许纯本地模式）。"""
    _env_snapshot(monkeypatch)
    oss = _reload_oss()
    assert oss.oss_enabled() is False
    assert oss.oss_provider() is None
    assert oss.snapshot()["_has_qiniu"] is False
    assert oss.snapshot()["_has_aws"] is False


def test_aws_without_endpoint_is_ok(monkeypatch):
    """AWS 不配 endpoint 是合法的（走 amazonaws 默认端点），不应报错。"""
    _env_snapshot(monkeypatch)
    monkeypatch.setenv("AWS_BUCKET", "test")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "ak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "sk")
    oss = _reload_oss()
    assert oss.oss_enabled() is True
    assert oss.oss_provider() == "s3"
    assert oss.snapshot()["endpoint_url"] is None


def test_reset_cfg(monkeypatch):
    _env_snapshot(monkeypatch)
    monkeypatch.setenv("QINIU_BUCKET", "b")
    monkeypatch.setenv("QINIU_ACCESS_KEY", "ak")
    monkeypatch.setenv("QINIU_SECRET_KEY", "sk")
    oss = _reload_oss()
    assert oss.oss_enabled() is True
    oss.reset_cfg()
    assert oss.oss_enabled() is False
    assert oss.oss_bucket() is None


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("✓ test_oss_validation all passed")
