"""测试 secret.py：Fernet 加解密 round trip + 各种 key 来源。"""

from __future__ import annotations

import base64
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    """每个测试都用临时 DATA_DIR + 清空 FERNET_KEY + 重置模块缓存。"""
    monkeypatch.setenv("FERNET_KEY", "")
    monkeypatch.setattr("backend.deps.DATA_DIR", tmp_path)
    # 必须在改 DATA_DIR 之后再 reset_cache（因为 get_fernet 启动时读 DATA_DIR）
    from backend import secret
    secret.reset_cache()
    yield


def test_round_trip():
    from backend import secret
    plain = "odin_token=abc123; sid=xyz789"
    ct = secret.encrypt_cookie(plain)
    assert isinstance(ct, bytes) and len(ct) > 0
    assert secret.decrypt_cookie(ct) == plain


def test_round_trip_from_str():
    """密文以 base64 str 形式传入也应能解（兼容未来导入路径）。"""
    from backend import secret
    plain = "ttl=1760000000"
    ct = secret.encrypt_cookie(plain)
    b64 = base64.b64encode(ct).decode()
    assert secret.decrypt_cookie(b64) == plain


def test_empty_raises():
    from backend import secret
    with pytest.raises(ValueError):
        secret.encrypt_cookie("")
    with pytest.raises(ValueError):
        secret.decrypt_cookie(b"")


def test_wrong_type_raises():
    from backend import secret
    with pytest.raises(TypeError):
        secret.encrypt_cookie(123)  # type: ignore[arg-type]


def test_corrupted_ciphertext_raises():
    from backend import secret
    bad = b"not-a-real-fernet-token"
    with pytest.raises(secret.SecretError):
        secret.decrypt_cookie(bad)


def test_key_persisted_to_file(tmp_path):
    """自动生成 key 文件，第二次 import 仍能解密。"""
    from backend import secret
    ct = secret.encrypt_cookie("first cookie")
    assert (tmp_path / "fernet.key").is_file()

    # 重置缓存，重新读
    secret.reset_cache()
    assert secret.key_source() == "file"
    assert secret.decrypt_cookie(ct) == "first cookie"


def test_env_key_takes_precedence(tmp_path, monkeypatch):
    """显式 FERNET_KEY env 应该被优先用，不写文件。"""
    from cryptography.fernet import Fernet
    env_key = Fernet.generate_key().decode()
    monkeypatch.setenv("FERNET_KEY", env_key)

    from backend import secret
    secret.reset_cache()
    ct = secret.encrypt_cookie("env key test")
    assert not (tmp_path / "fernet.key").exists()
    assert secret.key_source() == "env"

    # 用 env key 解密应成功
    assert secret.decrypt_cookie(ct) == "env key test"


def test_invalid_env_key_raises(tmp_path, monkeypatch):
    """非 base64 env 应报 SecretError。"""
    monkeypatch.setenv("FERNET_KEY", "not-valid-base64!!!")

    from backend import secret
    secret.reset_cache()
    with pytest.raises(secret.SecretError):
        secret.get_fernet()


def test_unicode_content():
    from backend import secret
    plain = "中文 cookie 测试 🎉"
    assert secret.decrypt_cookie(secret.encrypt_cookie(plain)) == plain
