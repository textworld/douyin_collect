"""拾光 Agent Supervisor —— 父进程，监控 + 自动重启 worker。

设计：
    - 启动一个 worker 子进程（运行 agents/agent.py 的 main_loop）
    - 通过读取 worker 的 stdout 解析 [HEARTBEAT] 行，追踪心跳新鲜度
    - 如果心跳 stale 超过阈值：kill worker 并重启
    - 如果 worker 自己退出了（非 0 退出码）：重启
    - 父进程响应 SIGINT/SIGTERM：先 kill worker，再自己退出

为什么需要这个：
    旧的单进程 agent 跑得久了会被 jiji262 / 网络阻塞卡住，前端看还在线
    （因为心跳线程独立），但实际上已经不工作。
    现在用父进程监控 worker 健康度，stale 就重启。

用法：
    python3 -m agents.supervisor \\
        --server http://127.0.0.1:9700 \\
        --token dct_xxx \\
        --name my-laptop \\
        --download-dir ~/Downloads \\
        --worker-heartbeat-timeout 300 \\
        --worker-restart-cooldown 5
"""

from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _start_worker(
        cmd: list[str],
        env: dict,
        stdout_log: Path | None,
        stderr_log: Path | None,
) -> subprocess.Popen:
    """启动 worker 子进程。stdout 同时重定向到文件 + PIPE（让 supervisor 能读）。

    返回 (Popen 对象, stdout 文件句柄)。
    """
    stdout_fh = open(stdout_log, "ab", buffering=0) if stdout_log else None
    stderr_fh = open(stderr_log, "ab", buffering=0) if stderr_log else subprocess.DEVNULL

    # 让 supervisor 能读到 worker stdout（用于心跳检测）
    # 用 PIPE 模式（我们自己负责后续转写到文件）
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=stderr_fh,
        stdin=subprocess.DEVNULL,
        start_new_session=True,  # 独立 process group
        bufsize=0,
    )
    # 把 stdout pipe 转写到文件 + 返回给 stream 线程
    if stdout_fh is not None:
        # 把文件句柄藏在 Popen 上，让 stream 线程同时写到文件
        proc._tee_stdout_file = stdout_fh
    return proc


def _stop_worker(proc: subprocess.Popen, grace_seconds: float = 5.0) -> None:
    """优雅停止 worker：先 SIGTERM，超时后 SIGKILL。"""
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.2)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _stream_worker_output(proc: subprocess.Popen, heartbeat_state: dict,
                          prefix: str, stop_event, tee_file=None):
    """从 worker 读 stdout，识别 [HEARTBEAT] 标记，更新 heartbeat_state["at"]。

    这个函数在父进程的一个 daemon 线程里调用。
    同时把 worker 的输出转写到 tee_file（如果提供了），保证日志持久化。
    """
    if proc.stdout is None or proc.stdout.closed:
        return
    for raw_line in iter(proc.stdout.readline, b""):
        try:
            line = raw_line.decode("utf-8", errors="replace").rstrip()
        except Exception:
            continue
        if stop_event.is_set():
            break
        # 转写到 supervisor 的 stderr（调试可见）
        print(f"[worker:{prefix}] {line}", file=sys.stderr, flush=True)
        # 同时写到文件（持久化）
        if tee_file is not None:
            try:
                tee_file.write((line + "\n").encode("utf-8"))
                tee_file.flush()
            except Exception:
                pass
        # 解析心跳标记（worker 在 stdout 里打印 [HEARTBEAT] <iso>）
        if "[HEARTBEAT]" in line:
            heartbeat_state["at"] = time.monotonic()


def main():
    parser = argparse.ArgumentParser(description="拾光 Agent Supervisor（父进程）")
    parser.add_argument("--server", required=True, help="服务端地址")
    parser.add_argument("--token", required=True, help="agent API token")
    parser.add_argument("--name", default=None, help="agent 名（透传）")
    parser.add_argument("--download-dir", default=None, help="下载目录（透传）")
    parser.add_argument("--proxy-mode", default=None, help="代理模式（透传）")
    parser.add_argument("--proxies", default=None, help="代理列表（透传）")
    parser.add_argument("--register", action="store_true", help="首次注册（透传给 worker）")
    parser.add_argument("--username", default=None, help="注册用（透传）")
    parser.add_argument("--password", default=None, help="注册用（透传）")
    parser.add_argument(
        "--worker-heartbeat-timeout",
        type=float,
        default=300.0,
        help="worker 心跳 stale 超过 N 秒则重启（默认 300s = 5 分钟）",
    )
    parser.add_argument(
        "--worker-restart-cooldown",
        type=float,
        default=5.0,
        help="worker 重启间隔最少 N 秒（默认 5s，避免快速重启循环）",
    )
    parser.add_argument(
        "--worker-max-restarts",
        type=int,
        default=10,
        help="5 分钟内最多重启 N 次（默认 10），超过就父进程自杀",
    )
    parser.add_argument(
        "--log-dir",
        default=None,
        help="worker 日志目录（默认 ~/.local/share/douyin-collect/agents/logs/）",
    )
    args = parser.parse_args()

    # 准备 worker 命令
    worker_cmd = [
        sys.executable,
        "-u",
        "-m",
        "agents.agent",
        "--server", args.server,
        "--token", args.token,
        "--supervised",
    ]
    if args.name:
        worker_cmd += ["--name", args.name]
    if args.download_dir:
        worker_cmd += ["--download-dir", args.download_dir]
    if args.proxy_mode:
        worker_cmd += ["--proxy-mode", args.proxy_mode]
    if args.proxies:
        worker_cmd += ["--proxies", args.proxies]
    if args.register:
        worker_cmd.append("--register")
    if args.username:
        worker_cmd += ["--username", args.username]
    if args.password:
        worker_cmd += ["--password", args.password]

    # worker 日志目录
    log_dir = Path(args.log_dir) if args.log_dir else (
        Path.home() / ".local/share/douyin-collect/agents/logs"
    )
    log_dir.mkdir(parents=True, exist_ok=True)

    # 透传环境
    env = os.environ.copy()
    env["DOUYIN_AGENT_SUPERVISED"] = "1"
    env["PYTHONUNBUFFERED"] = "1"

    print(f"[supervisor] starting (pid={os.getpid()})", flush=True)
    print(f"[supervisor] cmd: {' '.join(shlex.quote(c) for c in worker_cmd)}", flush=True)
    print(f"[supervisor] log_dir: {log_dir}", flush=True)
    print(
        f"[supervisor] heartbeat_timeout={args.worker_heartbeat_timeout}s "
        f"restart_cooldown={args.worker_restart_cooldown}s "
        f"max_restarts={args.worker_max_restarts}/5min",
        flush=True,
    )

    # 父进程自己也要支持退出
    stop_requested = threading.Event()

    def _handle_signal(signum, frame):
        print(f"[supervisor] received signal {signum}, shutting down", flush=True)
        stop_requested.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    # 启动 worker 循环
    restart_times: list[float] = []
    worker_log = log_dir / f"worker-{args.name or 'agent'}.log"
    worker_err_log = log_dir / f"worker-{args.name or 'agent'}.err.log"

    worker_state: dict = {"proc": None, "thread": None, "heartbeat_at": None}
    heartbeat_state: dict = {"at": None}

    while not stop_requested.is_set():
        # 清理过期 restart 记录（5 分钟前的）
        now = time.monotonic()
        restart_times = [t for t in restart_times if now - t < 300]
        if len(restart_times) >= args.worker_max_restarts:
            print(
                f"[supervisor] too many restarts ({len(restart_times)}) in last 5min, exiting",
                flush=True,
            )
            break

        # 启动 worker
        proc = _start_worker(worker_cmd, env, worker_log, worker_err_log)
        worker_state["proc"] = proc
        heartbeat_state["at"] = time.monotonic()
        print(f"[supervisor] worker started pid={proc.pid}", flush=True)
        restart_times.append(time.monotonic())

        # 后台线程：读 worker 输出，更新心跳
        stop_event = threading.Event()
        worker_state["thread"] = threading.Thread(
            target=_stream_worker_output,
            args=(proc, heartbeat_state, args.name or "agent", stop_event,
                  getattr(proc, "_tee_stdout_file", None)),
            daemon=True,
        )
        worker_state["thread"].start()

        # 监控 worker
        last_status = _now_iso()
        while not stop_requested.is_set():
            time.sleep(2.0)

            # 1) 检查 worker 是否还活着
            poll = proc.poll()
            if poll is not None:
                print(
                    f"[supervisor] worker exited with code {poll}, "
                    f"restarting in {args.worker_restart_cooldown}s",
                    flush=True,
                )
                stop_event.set()
                break

            # 2) 检查心跳是否 stale
            last_hb = heartbeat_state.get("at") or time.monotonic()
            hb_age = time.monotonic() - last_hb
            if hb_age > args.worker_heartbeat_timeout:
                print(
                    f"[supervisor] worker heartbeat stale for {hb_age:.0f}s "
                    f"(> {args.worker_heartbeat_timeout}s), killing and restarting",
                    flush=True,
                )
                _stop_worker(proc, grace_seconds=5.0)
                stop_event.set()
                break

            # 3) 周期性打印状态（每 60s）
            now_iso = _now_iso()
            if now_iso != last_status:
                last_status = now_iso
                print(
                    f"[supervisor] worker alive pid={proc.pid} "
                    f"heartbeat_age={hb_age:.0f}s",
                    flush=True,
                )

        # 收尾上一个 worker
        _stop_worker(proc, grace_seconds=5.0)
        stop_event.set()
        worker_state["thread"].join(timeout=2.0)

        if stop_requested.is_set():
            break

        # 重启前 cooldown
        time.sleep(args.worker_restart_cooldown)

    print("[supervisor] exiting", flush=True)


if __name__ == "__main__":
    main()
