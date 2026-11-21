"""Agent 端代理池抽象。

内置：
- NoProxyProvider（直连）
- StaticProxyProvider（从列表读取）
- RoundRobinProxyProvider（轮换）
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Protocol


@dataclass
class Proxy:
    url: str                          # http://user:pass@host:port 或 socks5://...
    label: str = ""
    fail_count: int = 0
    success_count: int = 0
    last_used: float = 0.0


class ProxyProvider(Protocol):
    def get_proxy(self) -> Proxy | None: ...
    def report_success(self, proxy: Proxy) -> None: ...
    def report_failure(self, proxy: Proxy) -> None: ...


# ─── NoProxyProvider ─────────────────────────────────────

class NoProxyProvider:
    def get_proxy(self) -> Proxy | None:
        return None
    def report_success(self, proxy: Proxy) -> None: pass
    def report_failure(self, proxy: Proxy) -> None: pass


# ─── StaticProxyProvider ─────────────────────────────────

class StaticProxyProvider:
    """从环境变量 `DOUYIN_AGENT_PROXIES`（逗号分隔）或 yaml 列表读取。"""

    def __init__(self, proxies: list[str] | None = None):
        if proxies is None:
            env = os.environ.get("DOUYIN_AGENT_PROXIES", "").strip()
            proxies = [p.strip() for p in env.split(",") if p.strip()]
        self._proxies: list[Proxy] = [Proxy(url=p, label=p) for p in proxies]
        self._lock = threading.Lock()
        self._idx = 0

    def get_proxy(self) -> Proxy | None:
        if not self._proxies:
            return None
        with self._lock:
            # 优先选择 fail_count 最低的
            best = min(range(len(self._proxies)),
                       key=lambda i: (self._proxies[i].fail_count, -self._proxies[i].success_count))
            p = self._proxies[best]
            p.last_used = time.time()
            return p

    def report_success(self, proxy: Proxy) -> None:
        with self._lock:
            for p in self._proxies:
                if p.url == proxy.url:
                    p.success_count += 1
                    if p.fail_count > 0:
                        p.fail_count -= 1
                    return

    def report_failure(self, proxy: Proxy) -> None:
        with self._lock:
            for p in self._proxies:
                if p.url == proxy.url:
                    p.fail_count += 1
                    return


# ─── RoundRobinProxyProvider ─────────────────────────────

class RoundRobinProxyProvider:
    def __init__(self, proxies: list[str]):
        self._proxies = [Proxy(url=p, label=p) for p in proxies]
        self._idx = 0
        self._lock = threading.Lock()

    def get_proxy(self) -> Proxy | None:
        if not self._proxies:
            return None
        with self._lock:
            p = self._proxies[self._idx % len(self._proxies)]
            self._idx += 1
            p.last_used = time.time()
            return p

    def report_success(self, proxy: Proxy) -> None: pass
    def report_failure(self, proxy: Proxy) -> None: pass


def make_provider(name: str | None = None, proxies: list[str] | None = None) -> ProxyProvider:
    name = (name or os.environ.get("DOUYIN_AGENT_PROXY_MODE", "none")).lower()
    if name == "static":
        return StaticProxyProvider(proxies)
    if name == "round_robin":
        return RoundRobinProxyProvider(proxies or [])
    return NoProxyProvider()
