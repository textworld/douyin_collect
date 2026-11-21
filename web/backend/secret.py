"""对称加密工具：抖音 Cookie 加密存储。

设计要点：
- 用 cryptography.fernet（带时间戳的 AES-128-CBC + HMAC），自动过期 + 防篡改
- Key 优先级：
    1. 环境变量 FERNET_KEY（推荐，部署时注入）
    2. 文件 <DATA_DIR>/fernet.key（自动生成，权限 600）
    3. 都不存在：启动时报错并给出修复说明
- 调用方零感知：secret.encrypt_cookie(plaintext) → bytes
                secret.decrypt_cookie(ciphertext) → str
                都自动从任一来源加载 key
- 同步执行同步模块内 str() 一次，避免每次调用都读盘

FERNET_KEY 格式：base64 编码的 32 字节 key（Fernet.generate_key() 返回）

生成命令（首次部署或 key 轮换时）：
    python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

文件位置（自动生成）：<DATA_DIR>/fernet.key
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from threading import Lock

# 不在模块顶层 from .deps import DATA_DIR，是为了支持测试 monkeypatch
# （顶层导入会拍一次，monkeypatch 改不动）

_lock = Lock()
_fernet = None
_key_source: str | None = None  # "env" | "file" | None


class SecretError(RuntimeError):
    """加密模块错误（key 未配置 / 文件权限不对 / 解密失败）。"""


def _data_dir():
    """延后解析 DATA_DIR（测试可以 monkeypatch）。"""
    from .deps import DATA_DIR
    return DATA_DIR


def _try_load_env_key() -> bytes | None:
    raw = os.environ.get("FERNET_KEY", "").strip()
    if not raw:
        return None
    try:
        return base64.urlsafe_b64decode(raw.encode("ascii"))
    except Exception as e:
        raise SecretError(
            f"FERNET_KEY 环境变量不是合法的 base64: {e}\n"
            "生成新 key：python3 -c \"from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())\""
        ) from e


def _try_load_file_key(key_path: Path) -> bytes | None:
    if not key_path.is_file():
        return None
    try:
        raw = key_path.read_text().strip()
    except OSError as e:
        raise SecretError(f"读取 key 文件失败: {key_path}: {e}") from e
    if not raw:
        return None
    try:
        return base64.urlsafe_b64decode(raw.encode("ascii"))
    except Exception as e:
        raise SecretError(
            f"{key_path} 内容不是合法的 base64（损坏？）：{e}\n"
            "建议：删掉这个文件并重启服务，让它自动重新生成。"
        ) from e


def _ensure_file_key(key_path: Path) -> bytes:
    """自动生成 key 文件（幂等：已存在则直接读）。"""
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if not key_path.is_file():
        try:
            from cryptography.fernet import Fernet
            new_key = Fernet.generate_key()
            # 用 umask 保证生成时权限为 600
            old_umask = os.umask(0o077)
            try:
                key_path.write_bytes(new_key)
            finally:
                os.umask(old_umask)
            print(
                f"[secret] 已自动生成 FERNET_KEY 到 {key_path}（权限 600）。\n"
                f"        备份建议：把 key 也存到 password manager，"
                f"丢了会导致所有加密 cookie 不可恢复。",
                file=sys.stderr,
                flush=True,
            )
            return base64.urlsafe_b64decode(new_key)
        except ImportError as e:
            raise SecretError(
                "未安装 cryptography。pip install cryptography>=41.0"
            ) from e
        except OSError as e:
            raise SecretError(
                f"无法写入 key 文件: {key_path}: {e}\n"
                "方案 A：手动 FERNET_KEY='xxx' export 后重启\n"
                "方案 B：给 DATA_DIR 写权限"
            ) from e

    # 文件存在 → 检查权限（不强制阻塞，只提醒）
    try:
        mode = key_path.stat().st_mode & 0o777
        if mode & 0o044:
            print(
                f"[secret] 警告: {key_path} 权限是 {oct(mode)}，"
                f"建议 chmod 600（其他人可读会泄露加密密钥）",
                file=sys.stderr,
                flush=True,
            )
    except OSError:
        pass

    return _try_load_file_key(key_path)  # type: ignore[return-value]


def get_fernet():
    """获取 Fernet 实例（线程安全懒加载）。"""
    global _fernet, _key_source
    with _lock:
        if _fernet is not None:
            return _fernet

        from cryptography.fernet import Fernet, InvalidToken  # noqa: F401

        key_path = _data_dir() / "fernet.key"
        key: bytes | None = None

        key = _try_load_env_key()
        if key is not None:
            _key_source = "env"
        else:
            key = _ensure_file_key(key_path)
            _key_source = "file"

        try:
            _fernet = Fernet(base64.urlsafe_b64encode(key))
        except Exception as e:
            raise SecretError(f"FERNET key 长度不合法: {e}") from e

        print(f"[secret] FERNET loaded from {_key_source}", file=sys.stderr, flush=True)
        return _fernet


def key_source() -> str | None:
    """当前 key 来源（"env" / "file" / None）。便于诊断 endpoint 显示。"""
    if _key_source is None:
        try:
            get_fernet()
        except SecretError:
            return None
    return _key_source


def encrypt_cookie(plaintext: str) -> bytes:
    """加密抖音 Cookie 字符串，返回二进制密文（直接存 BLOB 列）。"""
    if not isinstance(plaintext, str):
        raise TypeError(f"plaintext 必须是 str，得到 {type(plaintext).__name__}")
    if not plaintext:
        raise ValueError("cookie 不能为空")
    return get_fernet().encrypt(plaintext.encode("utf-8"))


def decrypt_cookie(ciphertext: bytes | str) -> str:
    """解密 BLOB / str 形式的密文。

    DB 里存的是 BLOB，但有些备份/导入路径可能是 base64 str，统一接受。
    """
    if isinstance(ciphertext, str):
        try:
            ciphertext = base64.b64decode(ciphertext.encode("ascii"))
        except Exception as e:
            raise SecretError(f"密文不是合法 base64: {e}") from e
    if not isinstance(ciphertext, (bytes, bytearray)):
        raise TypeError(f"ciphertext 必须是 bytes，得到 {type(ciphertext).__name__}")
    if not ciphertext:
        raise ValueError("ciphertext 为空")
    try:
        return get_fernet().decrypt(bytes(ciphertext)).decode("utf-8")
    except Exception as e:
        # cryptography.fernet.InvalidToken 是密文错误或 key 错误
        raise SecretError(
            "Cookie 解密失败（FERNET_KEY 可能换了，或者密文损坏）。"
            "如果刚换了 FERNET_KEY，旧 cookie 已无法恢复，需要重新添加。"
        ) from e


def reset_cache() -> None:
    """清空模块缓存（测试用，生产不要调用）。"""
    global _fernet, _key_source
    with _lock:
        _fernet = None
        _key_source = None
