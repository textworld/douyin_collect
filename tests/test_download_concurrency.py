"""测试全局下载并发控制。

验证：
  - DOUYIN_DOWNLOAD_CONCURRENCY 环境变量被读取并钳制在 [1, 16]
  - 默认 2
  - Semaphore 真的限制同时进行的下载数
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture(autouse=True)
def _fresh_env(monkeypatch):
    """每个测试独立环境变量 + 重置 semaphore 到默认状态。"""
    from backend import jobs as jobs_mod
    monkeypatch.delenv("DOUYIN_DOWNLOAD_CONCURRENCY", raising=False)
    # 重置 semaphore 为默认 2（防上一个测试污染状态）
    old_sem = jobs_mod._download_semaphore
    jobs_mod._download_semaphore = threading.BoundedSemaphore(2)
    yield
    # 还原
    jobs_mod._download_semaphore = old_sem


def test_default_concurrency_is_2():
    """未设环境变量时默认 2。"""
    from backend import jobs as jobs_mod
    assert jobs_mod.get_download_concurrency() == 2


def test_env_var_overrides(monkeypatch):
    """环境变量能改并发度。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_CONCURRENCY", "5")
    from backend import jobs as jobs_mod
    assert jobs_mod.get_download_concurrency() == 5


def test_env_var_invalid_uses_default(monkeypatch):
    """非法值（非数字）回落到默认 2。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_CONCURRENCY", "abc")
    from backend import jobs as jobs_mod
    assert jobs_mod.get_download_concurrency() == 2


def test_env_var_zero_clamped_to_one(monkeypatch):
    """0 → 钳到 1。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_CONCURRENCY", "0")
    from backend import jobs as jobs_mod
    assert jobs_mod.get_download_concurrency() == 1


def test_env_var_negative_clamped_to_one(monkeypatch):
    """负数 → 钳到 1。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_CONCURRENCY", "-3")
    from backend import jobs as jobs_mod
    assert jobs_mod.get_download_concurrency() == 1


def test_env_var_too_large_clamped_to_max(monkeypatch):
    """太大 → 钳到 16（安全上限）。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_CONCURRENCY", "9999")
    from backend import jobs as jobs_mod
    assert jobs_mod.get_download_concurrency() == 16


def test_semaphore_actually_limits_concurrency():
    """Semaphore 真的限制并发数。启动 N+1 个 acquire，第 N+1 个必须阻塞。"""
    from backend import jobs as jobs_mod

    sem = jobs_mod._download_semaphore
    # acquire 全部（默认 2 个）
    acquired = []
    for _ in range(2):
        ok = sem.acquire(blocking=False)
        acquired.append(ok)
    assert all(acquired)
    # 第 3 个拿不到
    assert sem.acquire(blocking=False) is False

    # release 后下一个能拿到
    sem.release()
    assert sem.acquire(blocking=False) is True
    sem.release()


def test_release_helper_is_idempotent():
    """BoundedSemaphore 会检测超额 release——我们用 helper 吞掉这个异常，
    只记 warning，不崩溃。
    """
    from backend import jobs as jobs_mod

    sem = jobs_mod._download_semaphore
    # 初始 value=2。release 一次：value=3 > initial=2 → 抛
    with pytest.raises(ValueError):
        sem.release()

    # helper 能保护调用者不崩
    sem.acquire()       # value=2
    sem.release()       # value=3 → 内部超额，已抛了（上面 pytest 已接住）
    # 用 helper 调 release：被吞 + 打 warning
    jobs_mod._release_download_slot()  # 不会崩
    # 后续还能 acquire/release 正常运作
    assert sem.acquire(blocking=False) is True
    assert sem.acquire(blocking=False) is True
    assert sem.acquire(blocking=False) is False
