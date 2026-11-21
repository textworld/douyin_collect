"""全局测试夹具。

- autouse：每个测试前后停掉 pending-jobs-watcher，防止某个测试启动的
  lifespan watcher（daemon 线程）泄漏到后续测试，去扫描/重启别人的临时 DB。
- autouse：每个测试换一个新的下载并发信号量，防止前序测试泄漏的
  worker 线程占住额度，让后续测试卡在「仍在排队」。

注意：测试里同时存在 ``backend.*`` 和 ``web.backend.*`` 两种 import 名
（sys.path 同时加了 ROOT 和 ROOT/web），它们是两个独立的模块实例、
各自有独立的全局状态，所以两个命名空间都要处理。
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "web")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _backend_modules():
    """返回已加载（或可加载）的 app/jobs 模块，覆盖两种 import 名。"""
    import importlib

    pairs = []
    for prefix in ("backend", "web.backend"):
        try:
            app_mod = importlib.import_module(f"{prefix}.app")
            jobs_mod = importlib.import_module(f"{prefix}.jobs")
            pairs.append((app_mod, jobs_mod))
        except ImportError:
            continue  # 尚未 commit backend 的场景（如 CLI-only 提交）
    return pairs


@pytest.fixture(autouse=True)
def _isolated_backend_globals():
    """确保每个测试都在「无 watcher + 干净并发额度」的干净状态下运行。"""
    mods = _backend_modules()
    if not mods:
        yield
        return

    saved = []
    for app_mod, jobs_mod in mods:
        app_mod._WATCHER_STOP_EVENT.set()  # 先停掉可能残留的 watcher
        saved.append((app_mod, jobs_mod, jobs_mod._download_semaphore))
        jobs_mod._download_semaphore = threading.BoundedSemaphore(2)

    yield

    for app_mod, jobs_mod, old_sem in saved:
        app_mod._WATCHER_STOP_EVENT.set()  # 测试结束后再停一次（lifespan 启动的也会被停）
        jobs_mod._download_semaphore = old_sem
