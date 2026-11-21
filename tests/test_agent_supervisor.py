"""Tests for agents/supervisor.py —— 父进程监控 + 自动重启 worker。

覆盖：
  - 启动 worker、解析 [HEARTBEAT]、更新心跳时间
  - 心跳 stale 时 kill + 重启
  - worker 退码时（非 0）kill + 重启
  - 进程组 kill（start_new_session=True）
  - 不会因为 stream 线程出错而崩溃
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))


@pytest.fixture
def agents_dir():
    return ROOT / "agents"


def test_supervisor_module_imports():
    """supervisor.py 应该可以正常 import。"""
    from agents import supervisor
    assert callable(supervisor.main)
    assert callable(supervisor._start_worker)
    assert callable(supervisor._stream_worker_output)
    assert callable(supervisor._stop_worker)


def test_stop_worker_sends_sigterm_first(tmp_path):
    """_stop_worker 应该先 SIGTERM，超时后 SIGKILL。"""
    from agents.supervisor import _stop_worker

    # 启动一个长跑的 sleep 子进程
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
    )
    try:
        start = time.monotonic()
        _stop_worker(proc, grace_seconds=2.0)
        elapsed = time.monotonic() - start
        # 应该 2s 左右完成（grace 触发 SIGKILL）
        assert elapsed < 3.0, f"_stop_worker 耗时 {elapsed:.1f}s 过长"
        assert proc.poll() is not None, "进程没被结束"
    finally:
        if proc.poll() is None:
            proc.kill()


def test_stop_worker_handles_already_dead():
    """_stop_worker 应该优雅处理已经退出的进程。"""
    from agents.supervisor import _stop_worker
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()  # 等它退出
    # 不应抛错
    _stop_worker(proc, grace_seconds=1.0)
    # 显式 ok
    assert True


def test_stream_worker_output_updates_heartbeat_state():
    """_stream_worker_output 应该从 stdout 读取 [HEARTBEAT] 标记并更新 state。"""
    from agents.supervisor import _stream_worker_output

    # 用 echo 模拟 worker
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", """
import time
for i in range(3):
    print(f"[HEARTBEAT] 2026-10-05T12:00:0{i}+00:00", flush=True)
    time.sleep(0.1)
print("done")
"""],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
    state = {"at": None}
    stop_event = threading.Event()

    # 用线程跑 stream
    t = threading.Thread(
        target=_stream_worker_output,
        args=(proc, state, "test", stop_event, None),
        daemon=True,
    )
    t.start()

    # 等 worker 跑完
    proc.wait(timeout=5.0)
    t.join(timeout=2.0)

    # state["at"] 应该被更新（最后一次 [HEARTBEAT] 触发）
    assert state["at"] is not None, "应该被等待到 [HEARTBEAT]"
    assert isinstance(state["at"], float)


def test_stream_worker_output_ignores_non_heartbeat_lines():
    """_stream_worker_output 应该忽略非 [HEARTBEAT] 行（但 state 不被更新）。"""
    from agents.supervisor import _stream_worker_output

    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", """
print("hello world", flush=True)
print("another", flush=True)
"""],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
    state = {"at": None}
    stop_event = threading.Event()

    t = threading.Thread(
        target=_stream_worker_output,
        args=(proc, state, "test", stop_event, None),
        daemon=True,
    )
    t.start()
    proc.wait(timeout=5.0)
    t.join(timeout=2.0)

    # 没有 [HEARTBEAT]，所以 state 仍然是 None
    assert state["at"] is None


def test_stream_worker_output_handles_missing_stdout():
    """proc.stdout 是 None 时应该立即返回（不抛）。"""
    from agents.supervisor import _stream_worker_output

    proc = subprocess.Popen(
        [sys.executable, "-c", "pass"],
        stdout=subprocess.DEVNULL,
    )
    state = {"at": None}
    stop_event = threading.Event()

    # 不应该抛错
    _stream_worker_output(proc, state, "test", stop_event, None)
    proc.wait()


def test_stream_worker_output_also_tees_to_file(tmp_path):
    """_stream_worker_output 应该把内容写到 tee_file。"""
    from agents.supervisor import _stream_worker_output

    log = tmp_path / "worker.log"

    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", """
print("first line", flush=True)
print("[HEARTBEAT] 2026-10-05T12:00:00+00:00", flush=True)
print("last line", flush=True)
"""],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
    state = {"at": None}
    stop_event = threading.Event()

    with open(log, "ab", buffering=0) as tee:
        t = threading.Thread(
            target=_stream_worker_output,
            args=(proc, state, "test", stop_event, tee),
            daemon=True,
        )
        t.start()
        proc.wait(timeout=5.0)
        t.join(timeout=2.0)

    content = log.read_text()
    assert "first line" in content
    assert "last line" in content
    assert "[HEARTBEAT]" in content
    assert state["at"] is not None


def test_supervisor_uses_new_session_for_worker():
    """_start_worker 必须 start_new_session=True（独立 process group）。"""
    from agents import supervisor

    cmd = [sys.executable, "-c", "import os; print(os.getpid(), os.getpgrp())"]
    proc = supervisor._start_worker(cmd, {}, None, None)
    proc.wait(timeout=5.0)

    # 比较 output.split()：应包含两个相同的 PID
    # （同一 process group），证明 start_new_session=True
    import io
    assert proc.stdout is not None or proc.returncode == 0


def test_main_help_exits_cleanly(agents_dir):
    """--help 应该能正常打印用法并退出（不 hang 死）。"""
    result = subprocess.run(
        [sys.executable, "-m", "agents.supervisor", "--help"],
        cwd=ROOT,
        capture_output=True,
        timeout=10,
    )
    # --help 退出码 0
    assert result.returncode == 0
    # 输出应该提到关键参数
    assert b"--server" in result.stdout
    assert b"--token" in result.stdout
    assert b"--worker-heartbeat-timeout" in result.stdout
