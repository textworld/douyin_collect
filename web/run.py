"""跨平台启动 / 停止 douyin-collect web 服务。

Usage:
    python run.py              # 前台运行
    python run.py --bg         # 后台运行（写 PID 到 server.pid）
    python run.py stop         # 停止后台进程
    python run.py restart      # 重启
    python run.py status       # 查看状态
    python run.py dev          # 开发模式（热重载）

替代 start.sh / stop.sh / dev.sh，在 Linux / macOS / Windows 都能用。
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

# ─── 路径 ──────────────────────────────────────
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
BACKEND_DIR = SCRIPT_DIR / "backend"
FRONTEND_DIR = SCRIPT_DIR / "frontend"
LOG_FILE = SCRIPT_DIR / "server.log"
PID_FILE = SCRIPT_DIR / "server.pid"
PORT = int(os.environ.get("PORT", "9700"))
HOST = "127.0.0.1"

IS_WINDOWS = platform.system() == "Windows"


# ─── 颜色（跨平台）─────────────────────────────
def _enable_windows_color():
    if not IS_WINDOWS:
        return
    # 让 ANSI 转义码在 Windows Terminal / cmd 都能用
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x4
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        pass


_enable_windows_color()

GREEN = "\033[0;32m"
YELLOW = "\033[1;33m"
RED = "\033[0;31m"
CYAN = "\033[0;36m"
NC = "\033[0m"


def info(msg: str):
    print(f"{GREEN}[✓]{NC} {msg}")


def warn(msg: str):
    print(f"{YELLOW}[!]{NC}")


def err(msg: str):
    print(f"{RED}[✗]{NC} {msg}", file=sys.stderr)


def cmd(msg: str):
    print(f"{CYAN}[→]{NC} {msg}")


# ─── 工具函数 ──────────────────────────────────
def load_env_file():
    """读取 web/.env（如果存在），设置到当前进程环境。"""
    env_path = SCRIPT_DIR / ".env"
    if not env_path.exists():
        return
    info(f"加载 {env_path}")
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def check_python_deps() -> bool:
    """检查关键 Python 依赖，缺则尝试自动安装。"""
    cmd_call = [sys.executable, "-c",
                 "import fastapi, uvicorn, requests, tikhub"]
    try:
        subprocess.run(cmd_call, check=True, capture_output=True)
        return True
    except subprocess.CalledProcessError:
        warn("缺少依赖，正在安装...")
        req = BACKEND_DIR / "requirements.txt"
        if not req.exists():
            err(f"未找到 {req}")
            return False
        subprocess.run([sys.executable, "-m", "pip", "install",
                        "--user", "-r", str(req)], check=False)
        # 再验一次
        try:
            subprocess.run(cmd_call, check=True, capture_output=True)
            return True
        except subprocess.CalledProcessError:
            err("依赖仍缺失，请手动 pip install -r backend/requirements.txt")
            return False


def ensure_frontend_built() -> bool:
    """确保前端已构建。"""
    dist_html = FRONTEND_DIR / "dist" / "index.html"
    if dist_html.exists():
        return True
    npm = shutil.which("npm")
    if not npm:
        err("未找到 npm，且前端未构建。请先安装 Node.js ≥ 18。")
        return False
    info("首次启动，构建前端...")
    subprocess.run([npm, "install", "--no-audit", "--no-fund", "--silent"],
                   cwd=str(FRONTEND_DIR), check=False)
    subprocess.run([npm, "run", "build"],
                   cwd=str(FRONTEND_DIR), check=False)
    return dist_html.exists()


def read_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    try:
        pid = int(PID_FILE.read_text().strip())
    except (ValueError, OSError):
        return None
    return pid


def find_port_pid() -> int | None:
    """找出占用 PORT 的进程 PID（没有则 None）。

    PID 文件可能丢（被误删 / 手工清理 / 机器重启），但进程还在跑——
    只认 PID 文件的话，stop 杀不掉、start 又撞端口，只能手动 kill。
    """
    if IS_WINDOWS:
        return None
    try:
        out = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{PORT}", "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    pids = [int(x) for x in out.stdout.split() if x.strip().isdigit()]
    return pids[0] if pids else None


def is_our_server(pid: int) -> bool:
    """确认 PID 是本项目的 uvicorn 进程（别误杀别的服务）。"""
    try:
        out = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    cmd = out.stdout.strip()
    return "uvicorn" in cmd and "backend.app:app" in cmd


def pid_alive(pid: int) -> bool:
    """跨平台检查进程是否还活着。"""
    try:
        if IS_WINDOWS:
            # tasklist 不依赖 psutil
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, check=False,
                encoding="utf-8", errors="replace",
            )
            return str(pid) in out.stdout
        else:
            os.kill(pid, 0)
            return True
    except (OSError, ProcessLookupError):
        return False


def kill_pid(pid: int, force: bool = False):
    """跨平台杀进程。"""
    try:
        if IS_WINDOWS:
            # /T = kill 子进程树，/F = force
            args = ["taskkill", "/PID", str(pid)]
            if force:
                args.append("/F")
            else:
                args.append("/T")
            subprocess.run(args, capture_output=True, check=False)
        else:
            os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass


def wait_dead(pid: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.3)
    return not pid_alive(pid)


def stop() -> int:
    pid = read_pid()
    if pid is None:
        # PID 文件丢了，但服务可能还活着（孤儿进程）——按端口找回来
        port_pid = find_port_pid()
        if port_pid and is_our_server(port_pid):
            warn(f"PID 文件缺失，但端口 {PORT} 上有本项目的进程 (PID {port_pid})，按端口清理")
            pid = port_pid
        else:
            warn("未找到 PID 文件，服务可能未在后台运行")
            return 0
    if not pid_alive(pid):
        warn(f"进程 {pid} 已退出，清理 PID 文件")
        PID_FILE.unlink(missing_ok=True)
        return 0

    info(f"停止服务 (PID {pid})...")
    kill_pid(pid)
    if wait_dead(pid, timeout=8):
        PID_FILE.unlink(missing_ok=True)
        info("已停止")
        return 0

    warn("进程未响应 SIGTERM，强制 kill -9")
    kill_pid(pid, force=True)
    if wait_dead(pid, timeout=3):
        PID_FILE.unlink(missing_ok=True)
        info("已强制停止")
        return 0
    err("无法停止进程")
    return 1


def status() -> int:
    pid = read_pid()
    if pid is None:
        # 兜底：PID 文件没了，但端口上可能是本项目在跑
        port_pid = find_port_pid()
        if port_pid and is_our_server(port_pid):
            print(f"状态: 运行中 (PID {port_pid}) — PID 文件缺失（stop 时会按端口清理）")
            return 0
        print("状态: 未运行")
        return 1
    if pid_alive(pid):
        print(f"状态: 运行中 (PID {pid})")
        return 0
    print(f"状态: 僵尸 (PID {pid}) — 进程已死但 PID 文件残留")
    return 1


def start(bg: bool) -> int:
    load_env_file()

    if not check_python_deps():
        return 1
    if not ensure_frontend_built():
        return 1

    # 清掉旧进程
    pid = read_pid()
    if pid and pid_alive(pid):
        warn(f"旧进程仍在运行 (PID {pid})，先杀掉...")
        kill_pid(pid)
        wait_dead(pid, timeout=5)
    else:
        # PID 文件丢了/进程已死，但端口上可能还挂着本项目的孤儿进程
        # （不清理的话新进程会直接 "address already in use" 起不来）
        port_pid = find_port_pid()
        if port_pid and is_our_server(port_pid):
            warn(f"发现孤儿进程占用端口 {PORT} (PID {port_pid})，先杀掉...")
            kill_pid(port_pid)
            wait_dead(port_pid, timeout=5)
    PID_FILE.unlink(missing_ok=True)

    info(f"启动服务 http://{HOST}:{PORT}")
    info(f"API 文档 http://{HOST}:{PORT}/docs")
    print()

    uvicorn_args = [
        sys.executable, "-m", "uvicorn", "backend.app:app",
        "--host", HOST, "--port", str(PORT),
        "--app-dir", str(SCRIPT_DIR),
    ]

    if bg:
        # 后台：fork + 重定向输出
        log_f = open(LOG_FILE, "ab", buffering=0)
        if IS_WINDOWS:
            # Windows 没 fork，用 CREATE_NEW_PROCESS_GROUP 走 detach
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            proc = subprocess.Popen(
                uvicorn_args,
                stdout=log_f,
                stderr=log_f,
                stdin=subprocess.DEVNULL,
                creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
        else:
            proc = subprocess.Popen(
                uvicorn_args,
                stdout=log_f,
                stderr=log_f,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        PID_FILE.write_text(str(proc.pid))
        time.sleep(2)
        if pid_alive(proc.pid):
            info(f"后台运行中 (PID {proc.pid})，日志: {LOG_FILE}")
            info(f"停止: python {Path(__file__).name} stop")
            return 0
        else:
            err("启动失败，查看日志:")
            try:
                tail = LOG_FILE.read_text(errors="replace").splitlines()[-20:]
                for line in tail:
                    print("  " + line)
            except Exception:
                pass
            return 1
    else:
        # 前台：exec 替换当前进程
        try:
            os.execvp(uvicorn_args[0], uvicorn_args)
        except OSError as e:
            err(f"exec 失败: {e}")
            return 1
        return 0  # never reached


def dev() -> int:
    """开发模式：后端 + 前端 dev server 都启。"""
    load_env_file()
    if not check_python_deps():
        return 1
    npm = shutil.which("npm")
    if not npm:
        err("未找到 npm，请先安装 Node.js ≥ 18。")
        return 1
    if not (FRONTEND_DIR / "node_modules").exists():
        warn("安装前端依赖...")
        subprocess.run([npm, "install", "--no-audit", "--no-fund"],
                       cwd=str(FRONTEND_DIR), check=False)

    log_dir = SCRIPT_DIR / ".dev-logs"
    log_dir.mkdir(exist_ok=True)

    info(f"启动后端 :{PORT} (日志 {log_dir}/backend.log)")
    back_log = open(log_dir / "backend.log", "ab")
    backend_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.app:app",
         "--host", HOST, "--port", str(PORT),
         "--app-dir", str(SCRIPT_DIR), "--reload"],
        stdout=back_log, stderr=subprocess.STDOUT,
        cwd=str(PROJECT_ROOT),
    )

    info(f"启动前端 :5173 (日志 {log_dir}/frontend.log)")
    front_log = open(log_dir / "frontend.log", "ab")
    frontend_proc = subprocess.Popen(
        [npm, "run", "dev"],
        stdout=front_log, stderr=subprocess.STDOUT,
        cwd=str(FRONTEND_DIR),
    )

    def cleanup():
        cmd("关闭开发服务...")
        for p in (backend_proc, frontend_proc):
            try:
                if IS_WINDOWS:
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                                   capture_output=True, check=False)
                else:
                    p.terminate()
            except Exception:
                pass

    # Ctrl-C
    def sigint(_signum, _frame):
        cleanup()
        sys.exit(0)

    if not IS_WINDOWS:
        signal.signal(signal.SIGINT, sigint)
        signal.signal(signal.SIGTERM, sigint)

    time.sleep(2)
    info(f"前端 http://{HOST}:5173  ·  API 文档 http://{HOST}:{PORT}/docs")
    info("Ctrl-C 退出")
    print()

    try:
        backend_proc.wait()
    except KeyboardInterrupt:
        pass
    finally:
        cleanup()
        if frontend_proc.poll() is None:
            frontend_proc.wait(timeout=3)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="douyin-collect web 服务跨平台启动器",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=False)

    p_start = sub.add_parser("start", help="启动服务 (前台)")
    p_start.add_argument("--bg", action="store_true", help="后台运行")

    sub.add_parser("stop", help="停止后台服务")
    sub.add_parser("status", help="查看状态")
    sub.add_parser("dev", help="开发模式 (热重载)")

    # 默认行为：无参数 = 前台启动
    args = ap.parse_args()
    if args.cmd is None or args.cmd == "start":
        return start(bg=getattr(args, "bg", False))
    if args.cmd == "stop":
        return stop()
    if args.cmd == "status":
        return status()
    if args.cmd == "dev":
        return dev()
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
