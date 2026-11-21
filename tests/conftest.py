"""全局测试夹具。

三条硬隔离，缺一不可：

1. **真实数据目录绝不参与测试**
   - ``DOUYIN_WEB_DB`` 在 conftest import 时就指向 session 临时库；
   - ``deps.DATA_DIR`` 每个测试重定向到临时目录 —— 否则 secret.py 会在
     ``web/backend/data/fernet.key`` 自动生成/覆盖密钥，把用户的 cookie
     加密密钥换掉（真实事故：本仓库的 918 条书签差点因此不可解密）。
   - 任何测试都不得写进 ``web/backend/data/``。

2. **watcher 生命周期**
   每个测试前后停掉 pending-jobs-watcher，防止某个测试启动的 lifespan
   watcher（daemon 线程）泄漏到后续测试，去扫描/重启别人的临时 DB。

3. **下载并发信号量**
   每个测试换一个新的信号量，防止前序测试泄漏的 worker 线程占住额度，
   让后续测试卡在「仍在排队」轮询。

注意：测试里同时存在 ``backend.*`` 和 ``web.backend.*`` 两种 import 名
（sys.path 同时加了 ROOT 和 ROOT/web），它们是两个独立的模块实例、
各自有独立的全局状态，所以两个命名空间都要处理。
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "web")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── 隔离 1：DB 路径（必须在 backend 被 import 之前设置）────────────
# deps.py 在 import 时读 DOUYIN_WEB_DB，所以这里要早于任何 backend 导入。
_SESSION_TMP = Path(tempfile.mkdtemp(prefix="douyin_test_session_"))
os.environ.setdefault("DOUYIN_WEB_DB", str(_SESSION_TMP / "test.db"))
# 下载目录也别往用户 ~/Downloads 里写
os.environ.setdefault("DOUYIN_WEB_DOWNLOAD_DIR", str(_SESSION_TMP / "downloads"))


def _backend_modules():
    """返回已加载（或可加载）的 app/jobs/secret 模块，覆盖两种 import 名。"""
    import importlib

    pairs = []
    for prefix in ("backend", "web.backend"):
        try:
            app_mod = importlib.import_module(f"{prefix}.app")
            jobs_mod = importlib.import_module(f"{prefix}.jobs")
            try:
                secret_mod = importlib.import_module(f"{prefix}.secret")
            except ImportError:
                secret_mod = None
            pairs.append((app_mod, jobs_mod, secret_mod))
        except ImportError:
            continue  # 尚未 commit backend 的场景（如 CLI-only 提交）
    return pairs


@pytest.fixture(autouse=True)
def _isolated_backend_globals(tmp_path, monkeypatch):
    """每个测试都在「隔离的数据目录 + 无 watcher + 干净信号量」下运行。"""
    mods = _backend_modules()
    if not mods:
        yield
        return

    saved = []
    for app_mod, jobs_mod, secret_mod in mods:
        app_mod._WATCHER_STOP_EVENT.set()  # 先停掉可能残留的 watcher
        saved.append((app_mod, jobs_mod, secret_mod, jobs_mod._download_semaphore))
        jobs_mod._download_semaphore = threading.BoundedSemaphore(2)

    # 数据目录重定向到临时目录（secret 的 fernet.key 也跟着走）
    for prefix in ("backend", "web.backend"):
        try:
            deps_mod = __import__(f"{prefix}.deps", fromlist=["deps"])
        except ImportError:
            continue
        monkeypatch.setattr(deps_mod, "DATA_DIR", tmp_path / "data", raising=False)

    yield

    for app_mod, jobs_mod, secret_mod, old_sem in saved:
        app_mod._WATCHER_STOP_EVENT.set()  # 测试结束后再停一次（lifespan 启动的也会被停）
        jobs_mod._download_semaphore = old_sem
        # 清掉 secret 的 key 缓存，避免把临时目录的 key 带到下一个测试
        if secret_mod is not None:
            secret_mod._fernet = None
            secret_mod._key_source = None
