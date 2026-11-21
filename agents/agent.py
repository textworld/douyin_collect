"""拾光 Agent —— 从服务端拉取下载任务、调用 douyin 解析器下载、上传到 OSS。

运行：
    python3 -m agents.agent --server http://127.0.0.1:9700 --token dct_xxx --name my-laptop

环境变量（替代命令行）：
    DOUYIN_AGENT_SERVER      服务端地址
    DOUYIN_AGENT_TOKEN       API token
    DOUYIN_AGENT_NAME        agent 名（默认 hostname）
    DOUYIN_AGENT_DOWNLOAD_DIR 下载保存目录（默认 ~/Downloads）
    DOUYIN_AGENT_PROXY_MODE  none / static / round_robin
    DOUYIN_AGENT_PROXIES     逗号分隔代理列表
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time
import uuid
from pathlib import Path

import requests

# 让父项目的 douyin_download 可导入
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents import proxy_pool  # noqa: E402
from douyin_download import parse_via_jiji262, parse_via_tikhub, parse_via_tiktok_parser  # noqa: E402


def _read_tikhub_key() -> str | None:
    p = Path.home() / ".config" / "tikhub" / "key"
    if p.is_file():
        return p.read_text().strip()
    return os.environ.get("TIKHUB_API_KEY")


def _download(url: str, dest: Path, proxy: proxy_pool.Proxy | None,
              chunk: int = 64 * 1024) -> int:
    proxies = {"http": proxy.url, "https": proxy.url} if proxy else None
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.douyin.com/",
    }
    with requests.get(url, stream=True, timeout=(15, 300),
                      proxies=proxies, headers=headers) as r:
        r.raise_for_status()
        dest.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with open(dest, "wb") as f:
            for chunk_data in r.iter_content(chunk_size=chunk):
                if chunk_data:
                    f.write(chunk_data)
                    written += len(chunk_data)
        return written


def _upload_oss(local: Path, remote_key: str, server: str, headers: dict) -> str | None:
    """调服务端的 /api/agent/upload，依赖服务端的 OSS 上传（避免 agent 端要配 AK/SK）。"""
    try:
        with open(local, "rb") as f:
            r = requests.post(
                f"{server}/api/agent/upload",
                params={"key": remote_key},
                files={"file": (local.name, f)},
                headers=headers,
                timeout=600,
            )
        if r.ok:
            return r.json().get("oss_url")
        print(f"[upload] server returned {r.status_code}: {r.text[:200]}", file=sys.stderr)
        return None
    except Exception as e:
        print(f"[upload] failed: {e}", file=sys.stderr)
        return None


def fetch_global_download_method(server: str, headers: dict, default: str = "jiji262") -> str:
    """从服务端拉取当前全局 download_method（不缓存）。

    用户改了 web 设置后，下次拉任务前会拿到新值。
    拉不到时返回 default。
    """
    try:
        r = requests.get(
            f"{server}/api/settings/download-method",
            headers=headers, timeout=10,
        )
        if r.ok:
            data = r.json()
            m = data.get("method")
            if m in ("tikhub", "jiji262"):
                return m
    except Exception as e:
        print(f"[agent] fetch download_method failed: {e}", file=sys.stderr)
    return default


def process_task(task: dict, server: str, headers: dict, download_dir: Path,
                 proxy_provider: proxy_pool.ProxyProvider,
                 upload_to_server: bool = True,
                 method_override: str | None = None) -> dict:
    """处理一个任务，返回 report dict。

    method 优先级：
      1. ``method_override``（调用者明确指定，例如测试用）
      2. 服务端全局设置（GET /api/settings/download-method，每次任务都拉）
      3. task['method']（任务本身携带，作为后备）
      4. 默认值 ``jiji262``
    """
    task_id = task["id"]
    share = task["share"]
    # 拉全局设置（不缓存）：用户改设置后下次任务生效
    if method_override:
        method = method_override
    else:
        method = fetch_global_download_method(server, headers)
    # task 里也可以携带 method（手动创建任务时），作为后备
    if not method_override and method in (None, ""):
        method = task.get("method") or "jiji262"
    print(f"[task {task_id}] processing share={share[:60]!r} method={method}")

    proxy = proxy_provider.get_proxy()
    if proxy:
        print(f"[task {task_id}] using proxy {proxy.label or proxy.url}")

    # 1. 解析 + 下载
    save_path: Path | None = None
    aweme_id: str | None = None
    title: str | None = None
    try:
        if method == "tikhub":
            key = _read_tikhub_key()
            if not key:
                return {"status": "failed", "error": "no tikhub key"}
            video_url, aweme_id, title = parse_via_tikhub(share, key)
            if not video_url or not aweme_id:
                return {"status": "failed", "error": "parse returned empty"}
            # 下载到本地
            save_path = download_dir / f"{aweme_id}.mp4"
            size = _download(video_url, save_path, proxy)
            if proxy:
                proxy_provider.report_success(proxy)
        elif method == "tiktok_parser":
            video_url, aweme_id, title = parse_via_tiktok_parser(share)
            if not video_url or not aweme_id:
                return {"status": "failed", "error": "parse returned empty"}
            save_path = download_dir / f"{aweme_id}.mp4"
            size = _download(video_url, save_path, proxy)
            if proxy:
                proxy_provider.report_success(proxy)
        elif method == "jiji262":
            # jiji262 是 CLI 子进程，内部已完成下载，返本地路径列表
            import tempfile
            with tempfile.TemporaryDirectory(prefix="agent_jiji262_") as tmpdir:
                saved_paths, aweme_id, title, _kind = parse_via_jiji262(
                    share, output_dir=tmpdir,
                )
            if not saved_paths:
                return {"status": "failed", "error": "jiji262 没产出可用文件"}
            src = Path(saved_paths[0])
            if not src.is_file():
                return {"status": "failed", "error": f"jiji262 产物不存在: {src}"}
            save_path = download_dir / f"{aweme_id}{src.suffix}"
            import shutil as _shutil
            _shutil.copy2(src, save_path)
            size = save_path.stat().st_size
            if proxy:
                proxy_provider.report_success(proxy)
        else:
            return {"status": "failed", "error": f"unknown method {method}"}
        proxy_provider.report_success(proxy) if proxy else None
    except Exception as e:
        if proxy:
            proxy_provider.report_failure(proxy)
        return {"status": "failed", "error": f"parse/download: {e}"}

    if not save_path or not aweme_id:
        return {"status": "failed", "error": "parse returned empty"}

    # 3. 上传 OSS（通过 server 代理）
    oss_url: str | None = None
    if upload_to_server:
        oss_url = _upload_oss(save_path, f"videos/{aweme_id}.mp4", server, headers)

    return {
        "status": "uploaded" if oss_url else "downloaded",
        "aweme_id": aweme_id,
        "title": title,
        "result_path": str(save_path),
        "result_size": size,
        "oss_url": oss_url,
        "proxy_used": proxy.url if proxy else None,
    }


def heartbeat_loop(server: str, headers: dict, interval: int = 30):
    """每 interval 秒向服务端发心跳。

    被 supervisor 调用时（env DOUYIN_AGENT_SUPERVISED=1）会在 stdout 打
    [HEARTBEAT] 标记，supervisor 通过这个标记检测心跳新鲜度。
    """
    supervised = os.environ.get("DOUYIN_AGENT_SUPERVISED") == "1"
    while True:
        try:
            r = requests.post(f"{server}/api/agent/heartbeat", headers=headers, timeout=10)
            if not r.ok:
                print(f"[heartbeat] {r.status_code}", file=sys.stderr)
        except Exception as e:
            print(f"[heartbeat] {e}", file=sys.stderr)
        if supervised:
            from datetime import datetime, timezone
            ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
            print(f"[HEARTBEAT] {ts}", flush=True)
        time.sleep(interval)


def main_loop(server: str, headers: dict, download_dir: Path,
              proxy_provider: proxy_pool.ProxyProvider,
              poll_interval: int = 5):
    import threading
    threading.Thread(target=heartbeat_loop,
                     args=(server, headers, 30), daemon=True).start()

    while True:
        try:
            r = requests.get(f"{server}/api/agent/tasks",
                             params={"limit": 1}, headers=headers, timeout=30)
            r.raise_for_status()
            data = r.json()
            if not data.get("task"):
                time.sleep(poll_interval)
                continue
            task = data["task"]
            result = process_task(task, server, headers, download_dir, proxy_provider)
            # 上报结果
            if result.get("status") == "failed":
                requests.post(
                    f"{server}/api/agent/tasks/{task['id']}/fail",
                    json={"error": result.get("error", "")},
                    headers=headers, timeout=30,
                ).raise_for_status()
            else:
                requests.post(
                    f"{server}/api/agent/tasks/{task['id']}/result",
                    json=result, headers=headers, timeout=30,
                ).raise_for_status()
        except KeyboardInterrupt:
            print("\n[stop] bye", file=sys.stderr)
            return
        except Exception as e:
            print(f"[main] {e}", file=sys.stderr)
            time.sleep(poll_interval)


def main():
    parser = argparse.ArgumentParser(description="拾光 Agent")
    parser.add_argument("--server", default=os.environ.get("DOUYIN_AGENT_SERVER", "http://127.0.0.1:9700"))
    parser.add_argument("--token", default=os.environ.get("DOUYIN_AGENT_TOKEN"))
    parser.add_argument("--name", default=os.environ.get("DOUYIN_AGENT_NAME", socket.gethostname()))
    parser.add_argument("--download-dir", default=os.environ.get(
        "DOUYIN_AGENT_DOWNLOAD_DIR", str(Path.home() / "Downloads")))
    parser.add_argument("--register", action="store_true",
                        help="首次使用：到服务端注册自己（需要 username/password）")
    parser.add_argument("--username", help="首次注册时用")
    parser.add_argument("--password", help="首次注册时用")
    parser.add_argument("--supervised", action="store_true",
                        help="被 supervisor 监督：额外在 stdout 打 [HEARTBEAT] 标记")
    parser.add_argument("--proxy-mode", default=None,
                        help="代理模式（none / static / round_robin），默认 none")
    parser.add_argument("--proxies", default=None,
                        help="代理列表（逗号分隔），与 --proxy-mode 配合使用")
    args = parser.parse_args()

    # supervisor 模式：优先从命令行取参数
    if args.supervised:
        if args.proxy_mode:
            os.environ["DOUYIN_AGENT_PROXY_MODE"] = args.proxy_mode
        if args.proxies:
            os.environ["DOUYIN_AGENT_PROXIES"] = args.proxies
        # 心跳间隔由 supervisor 决定（不要被 env 里别的值覆盖）
        os.environ["DOUYIN_AGENT_SUPERVISED"] = "1"

    download_dir = Path(args.download_dir)
    download_dir.mkdir(parents=True, exist_ok=True)

    # 如果没有 token 又给了 username/password → 自动注册
    token = args.token
    if not token and args.username and args.password:
        agent_id = uuid.uuid4().hex[:12]
        r = requests.post(
            f"{args.server}/api/agent/register",
            json={"agent_id": agent_id, "name": args.name},
            auth=(args.username, args.password),
            timeout=10,
        )
        r.raise_for_status()
        token = r.json()["api_token"]
        print(f"[register] got token: {token[:16]}...（请保存，下次用 --token 复用）")
    if not token:
        parser.error("需要 --token 或 (--username --password)")

    headers = {"Authorization": f"Bearer {token}"}

    proxy_provider = proxy_pool.make_provider()

    print(f"[agent] server={args.server} name={args.name} dir={download_dir}")
    print(f"[agent] proxy_mode={os.environ.get('DOUYIN_AGENT_PROXY_MODE', 'none')}")
    main_loop(args.server, headers, download_dir, proxy_provider)


if __name__ == "__main__":
    main()
