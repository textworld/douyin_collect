#!/usr/bin/env python3
"""
Douyin 无水印视频下载器

策略：默认走 TikHub 官方 SDK，需要 ~/.config/tikhub/key（chmod 600）里的 API key。
如果你在中国大陆、咡欢手动尝试本地免费算法，可以用 --method tiktok_parser。

特点：
1. 默认走 TikHub douyin_web.fetch_one_video（每下 0.001 USD）
2. 同样支持 ModelScope tiktok_parser 算法（--method tiktok_parser），但抖音 2026 年改版后
   iesdouyin 页面的 _ROUTER_DATA 结构变了，经常取不到视频信息。留作遗产业。
3. Chrome 式下载：先存为 .crdownload，下载完再 rename 为最终文件名
4. 用 CSV 记录下载历史，已下载的 aweme_id 自动跳过（可用 --force 重下）
5. 默认下载到 ~/Downloads/<aweme_id>.mp4（可 --output 覆盖）

License: MIT
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

IS_WINDOWS = platform.system() == "Windows"
IS_MACOS = platform.system() == "Darwin"

# Windows: 启用 ANSI 转义码（win10+）
if IS_WINDOWS:
    try:
        import colorama  # type: ignore

        colorama.init()
    except ImportError:
        # 没有装也能跑，只是没颜色
        pass

# 移动端 UA — Genius-Society/tiktok_parser 源码里用的同一个
UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) EdgiOS/121.0.2277.107 "
    "Version/17.0 Mobile/15E148 Safari/604.1"
)

DEFAULT_HISTORY_FILE = Path.home() / ".local" / "share" / "douyin-download" / "history.csv"

HISTORY_FIELDS = [
    "aweme_id",
    "title",
    "method",  # tiktok_parser / tikhub
    "source_url",  # 用户输入
    "parsed_url",  # 解析出的无水印 URL
    "output_path",  # 最终本地路径
    "size_bytes",
    "downloaded_at",  # ISO 8601, e.g. 2026-09-06T19:25:00
    "tikhub_cost_usd",  # 走 tikhub 时的估算成本
]


# ───────────────────────────── 输入解析 ─────────────────────────────


def extract_candidate(text: str) -> tuple[str | None, str | None]:
    """从分享文本里提取第一个 URL 或 19 位纯数字 aweme_id。

    返回 (kind, value)，kind 为 'url' 或 'aweme_id'，找不到则 (None, None)。
    """
    if not text:
        return None, None
    # URL 优先；中文 unicode 范围用于排除掉中文标点但保留 URL 里的合法字符
    m = re.search(r"https?://[^\s\u4e00-\u9fff]+", text)
    if m:
        url = m.group(0).rstrip(".,)。，;；!！?？")
        return "url", url
    # 19 位纯数字（也允许 15-22 位宽松匹配）
    m = re.search(r"\b(\d{15,22})\b", text)
    if m:
        return "aweme_id", m.group(1)
    return None, None


def get_aweme_id_from_url(url: str) -> str:
    """从抖音 URL（短链或长链）解析出 aweme_id。

    短链：https://v.douyin.com/xxx/ → 302 跳转到 www.iesdouyin.com/share/video/{ID}
    长链：直接 /video/{ID}
    兜底：从 HTML 里找 aweme_id

    优化：先从 URL 模式拿，拿不到才发请求。手动 follow redirect（不自动跳），
    从 Location header 拿 ID。这样可以避免向 iesdouyin 发起 SSL 连接——
    它偶尔会因为 LibreSSL / 老 TLS 配置而握手失败。我们只用 v.douyin.com
    的 302 响应就能拿到 ID。
    """
    import requests

    # 0) URL 里直接有 /video/{ID}（长链 www.douyin.com/video/ID 走这里）
    m = re.search(r"/video/(\d{15,22})", url)
    if m:
        return m.group(1)

    # 1) 短链：手动拿 Location header，不跟随 redirect
    r = requests.get(
        url,
        headers={"User-Agent": UA},
        allow_redirects=False,  # 手动跟，避免 iesdouyin SSL 抽风
        timeout=15,
    )
    r.close()  # 释放连接

    if r.is_redirect or r.status_code in (301, 302, 303, 307, 308):
        location = r.headers.get("Location", "")
        m = re.search(r"/video/(\d{15,22})", location)
        if m:
            return m.group(1)
        # 兜底：从 Location URL 的最后一段拿
        last = location.split("?")[0].strip("/").split("/")[-1]
        if last.isdigit() and 15 <= len(last) <= 22:
            return last

    # 2) 真的需要 fetch body 的罕见情况（手动 follow 全部 redirect）
    r2 = requests.get(
        url,
        headers={"User-Agent": UA},
        allow_redirects=True,
        timeout=15,
    )
    m = re.search(r"/video/(\d{15,22})", r2.url)
    if m:
        return m.group(1)
    last = r2.url.split("?")[0].strip("/").split("/")[-1]
    if last.isdigit() and 15 <= len(last) <= 22:
        return last
    m = re.search(r'aweme_id["\s:=]+(\d{15,22})', r2.text)
    if m:
        return m.group(1)

    raise ValueError(f"无法从 URL 提取 aweme_id: {url}")


# ───────────────────────────── 方法 A：tiktok_parser ─────────────────────────────


def parse_via_tiktok_parser(share_text: str) -> tuple[str, str, str]:
    """复刻 Genius-Society/tiktok_parser 的核心算法。

    算法：
      1. 跳转到 www.iesdouyin.com/share/video/{aweme_id}
      2. 从 HTML 里正则提取 window._ROUTER_DATA = {...}
      3. 解析 JSON: loaderData["video_(id)/page"]["videoInfoRes"]["item_list"][0]
      4. 取 play_addr.url_list[0]，把 'playwm' 替换成 'play' 拿到无水印
    """
    import requests

    kind, val = extract_candidate(share_text)
    if not kind:
        raise ValueError("输入里没找到 URL 或数字 ID")

    if kind == "url":
        aweme_id = get_aweme_id_from_url(val)
    else:
        aweme_id = val

    share_url = f"https://www.iesdouyin.com/share/video/{aweme_id}"
    r = requests.get(share_url, headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()

    pattern = re.compile(r"window\._ROUTER_DATA\s*=\s*(.*?)</script>", re.DOTALL)
    m = pattern.search(r.text)
    if not m or not m.group(1):
        raise ValueError("iesdouyin 页面里找不到 _ROUTER_DATA（可能触发反爬，或抖音已改版前端结构）")

    jd = json.loads(m.group(1).strip())
    try:
        data = jd["loaderData"]["video_(id)/page"]["videoInfoRes"]["item_list"][0]
        video_url = data["video"]["play_addr"]["url_list"][0]
    except (KeyError, IndexError, TypeError) as e:
        raise ValueError(f"_ROUTER_DATA 结构解析失败（抖音前端可能改版）: {e}") from e

    # 关键 trick：playwm → play 就是无水印
    video_url = video_url.replace("playwm", "play")
    title = data.get("desc", "")
    return video_url, aweme_id, title


# ───────────────────────────── 方法 B：TikHub SDK ─────────────────────────────

DEFAULT_KEY_FILE = Path.home() / ".config" / "tikhub" / "key"


def _resolve_tikhub_api_key(
    explicit: str | None = None,
    key_file: Path | None = None,
) -> str:
    """按优先级解析 TikHub API key：

    1. explicit 参数（程序化覆盖，最优先）
    2. 文件 ~/.config/tikhub/key（推荐：权限可锁 600，不进 shell history）
    3. 环境变量 TIKHUB_API_KEY（兜底）

    全部失败抛 EnvironmentError 并给出三步修复说明。
    """
    if explicit:
        v = explicit.strip()
        if v:
            return v

    key_file = key_file or DEFAULT_KEY_FILE
    if key_file.is_file():
        try:
            v = key_file.read_text().strip()
        except OSError as e:
            raise OSError(f"读取 key 文件失败: {key_file}: {e}") from e
        if v:
            # 权限提醒（不阻塞）
            mode = key_file.stat().st_mode & 0o777
            if mode & 0o044:
                print(
                    f"[!] 警告: {key_file} 权限是 {oct(mode)}, 建议 chmod 600",
                    file=sys.stderr,
                )
            return v

    env_val = os.environ.get("TIKHUB_API_KEY", "").strip()
    if env_val:
        return env_val

    raise OSError(
        "找不到 TikHub API key。按优先级检查：\n"
        "  1. --api-key 参数（程序调用时传入）\n"
        f"  2. 文件 {key_file}\n"
        "  3. 环境变量 TIKHUB_API_KEY\n"
        "\n推荐用文件方式（权限可控、不进 shell history）：\n"
        f"  {_key_setup_hint_unix(key_file) if not IS_WINDOWS else _key_setup_hint_windows(key_file)}\n"
        "\n或临时环境变量（会留在 shell history，谨慎）：\n"
        + ("  export TIKHUB_API_KEY='tk-xxxxx'" if not IS_WINDOWS else "  $env:TIKHUB_API_KEY = 'tk-xxxxx'")
    )


def _key_setup_hint_unix(key_file: Path) -> str:
    return (
        f"  mkdir -p {key_file.parent} && chmod 700 {key_file.parent}\n"
        f"  umask 077 && printf '%s' 'tk-xxxxx' > {key_file} && chmod 600 {key_file}"
    )


def _key_setup_hint_windows(key_file: Path) -> str:
    return (
        f"  New-Item -ItemType Directory -Force -Path '{key_file.parent}'\n"
        f"  Set-Content -Path '{key_file}' -Value 'tk-xxxxx'\n"
        "  icacls.exe '$file' /inheritance:r /grant:r $env:USERNAME:R"
    )


def _find_play_url(obj, depth: int = 0):
    """递归从 TikHub 返回结构里找 play_addr.url_list[0]。

    兼容 dict / list / pydantic 对象，深度上限 10 防递归爆栈。
    """
    if depth > 10:
        return None
    if isinstance(obj, dict):
        if "play_addr" in obj:
            play = obj["play_addr"]
            urls = None
            if isinstance(play, dict):
                urls = play.get("url_list")
            else:
                urls = getattr(play, "url_list", None)
            if isinstance(urls, list) and urls:
                return urls[0]
        for v in obj.values():
            r = _find_play_url(v, depth + 1)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_play_url(v, depth + 1)
            if r:
                return r
    elif hasattr(obj, "__dict__"):  # pydantic / dataclass
        for v in vars(obj).values():
            r = _find_play_url(v, depth + 1)
            if r:
                return r
    return None


def parse_via_tikhub(share_text: str, api_key: str | None = None) -> tuple[str, str, str]:
    """用 TikHub douyin_web.fetch_one_video 拿无水印 URL。

    api_key: 显式传入的 key（最高优先级）；None 则走 _resolve_tikhub_api_key 解析
    """
    from tikhub import TikHub  # 失败说明没装 tikhub

    kind, val = extract_candidate(share_text)
    if not kind:
        raise ValueError("输入里没找到 URL 或数字 ID")
    if kind == "aweme_id":
        aweme_id = val
    else:
        aweme_id = get_aweme_id_from_url(val)

    api_key = _resolve_tikhub_api_key(explicit=api_key)

    with TikHub(api_key=api_key) as client:
        result = client.douyin_web.fetch_one_video(aweme_id=aweme_id)

    video_url = _find_play_url(result)
    if not video_url:
        raise ValueError("TikHub 返回结构里找不到 play_addr.url_list")

    # 同样的 playwm → play trick 兜底
    video_url = video_url.replace("playwm", "play")

    # 标题 — 递归找 desc 字段
    title = _find_field(result, "desc") or ""
    return video_url, aweme_id, title


def _find_field(obj, field: str, depth: int = 0):
    if depth > 10:
        return None
    if isinstance(obj, dict):
        if field in obj and isinstance(obj[field], str):
            return obj[field]
        for v in obj.values():
            r = _find_field(v, field, depth + 1)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_field(v, field, depth + 1)
            if r:
                return r
    elif hasattr(obj, "__dict__"):
        v = getattr(obj, field, None)
        if isinstance(v, str):
            return v
        for vv in vars(obj).values():
            r = _find_field(vv, field, depth + 1)
            if r:
                return r
    return None


# ───────────────────────────── 方法 C：jiji262/douyin-downloader CLI ─────────────────────────────
# 作为 TikHub 限流后的备选。
# 实现思路：subprocess 调 `python run.py -u URL -p out_dir`。
# 不嵌代码到本项目；首次调用时自动 git clone 到 ~/.local/share/douyin_collect/jiji262-douyin-downloader/。

DEFAULT_JIJI262_CACHE_DIR = Path.home() / ".local" / "share" / "douyin_collect" / "jiji262-douyin-downloader"
JIJI262_REPO_URL = "https://github.com/jiji262/douyin-downloader.git"

# 仓库自带的最小 config，驱动 parse_via_jiji262 调用。
# - 为什么不用 jiji262 自带的 config.example.yml：里面有一个示例用户 URL (link:)，会
#   被 jiji262 一并处理，导致我们只传 -u 的时候输出目录里什么都没有。
# - 优先级：用户 --config > ~/.config/douyin-collect/jiji262.yml > 本仓库默认
_PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_JIJI262_CONFIG = _PROJECT_ROOT / "jiji262_config" / "config.min.yml"
USER_JIJI262_CONFIG = Path.home() / ".config" / "douyin-collect" / "jiji262.yml"

# 匹配 jiji262 config.yml 顶层 link: 块的正则
# 例：
#   link:
#   - https://www.douyin.com/user/xxx
#   - https://www.douyin.com/user/yyy
# 改成 link: []。^link:$ 必须在行首；后续 ^- （可能带前导空格）都算列表项。
_JIJI262_LINK_BLOCK_RE = re.compile(
    r"(?m)^link:\s*\n(?:[ \t]*-[ \t]*.*\n?)*"
)


def _strip_jiji262_link_block(cfg_path: Path) -> bool:
    """把 jiji262 配置里的顶层 link: 列表清空，避免和 -u 传入的 URL 混在一起下载。

    Returns
    -------
    bool
        True 表示文件被修改；False 表示原本就 link: [] 或文件不存在 / 读不到。

    Notes
    -----
    - 用纯文本替换而不是 yaml.safe_load，避免引入 PyYAML 依赖。
    - 写回用临时文件 + os.replace 原子替换，防止半截文件被 jiji262 读到。
    - 如果 jiji262 把 link: 写成 ``link: []``（已经在空列表），正则不会匹配，返回 False。
    """
    if not cfg_path.is_file():
        return False
    try:
        text = cfg_path.read_text(encoding="utf-8")
    except OSError:
        return False
    new_text, n_repl = _JIJI262_LINK_BLOCK_RE.subn("link: []\n", text)
    if n_repl == 0:
        return False
    if new_text == text:
        return False
    tmp = cfg_path.with_suffix(cfg_path.suffix + ".tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, cfg_path)
    return True


def _ensure_jiji262_installed(cache_dir: Path | None = None) -> Path:
    """检查/克隆 jiji262/douyin-downloader 到 cache_dir。

    返回本地 repo 路径。
    """
    target = cache_dir or DEFAULT_JIJI262_CACHE_DIR
    run_py = target / "run.py"
    if not run_py.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        # 优先浅克隆（历史太深不必要）
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", JIJI262_REPO_URL, str(target)],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0 or not run_py.is_file():
            raise RuntimeError(
                f"jiji262 clone 失败: {proc.stderr.strip()[-500:] or proc.stdout.strip()[-500:]}\n"
                f"请手动 git clone {JIJI262_REPO_URL} {target}"
            )
    return target


def parse_via_jiji262(
    share_text: str,
    output_dir: str | Path | None = None,
    *,
    timeout: int = 600,
    cookies_json: str | Path | None = None,
    config_yaml: str | Path | None = None,
    on_log: Callable[[str, str], None] | None = None,
) -> tuple[list[str], str, str, str]:
    """用 jiji262/douyin-downloader 走 Playwright/TikHub 补充路径下载。

    与 parse_via_tikhub 不同：本函数返回的不是 URL，而是**已下载的本地 .mp4 路径**。
    调用方（web/backend/jobs.py）需要负责 cp/mv 到最终位置。

    Parameters
    ----------
    share_text : str
        抖音分享文本（含链接或 aweme_id）。
    output_dir : str | Path | None
        jiji262 下载产物的临时目录。None = 用系统 tempdir 创建。
    timeout : int
        subprocess 超时（秒）。jiji262 可能会引 Playwright 慢一点。
    cookies_json : str | Path | None
        显式指定 cookies 文件。None = 用 jiji262 默认 config/cookies.json。
        若 jiji262 config 里启用了 browser_fallback，还需要 cookie。
    config_yaml : str | Path | None
        指定 jiji262 配置文件。优先级：None > ~/.config/douyin-collect/jiji262.yml > 本仓库默认
        （jiji262_config/config.min.yml）。不要传 jiji262 自带的 config.example.yml，里面
        有示例 link: 会混在一起下载，导致输出目录里找不到 -u 指定的视频。

        **每次调用都会把所用配置里的顶层 ``link:`` 列表清空**，避免里面存的收藏 URL
        跟 -u 一并被 jiji262 下载。本仓库默认配置 ``link: []``，不受影响。
    on_log : Callable[[level, message], None] | None
        可选的日志回调。每收到一行 jiji262 输出就会调一次（level ∈ "info" / "warn" / "error"）。
        调用方可以把这个接上 job_logs 表 / 远程上报 / 本地文件。

    Returns
    -------
    (paths, aweme_id, title, kind)
        paths: list[str]
            - kind="video"   → 1 个路径（mp4）
            - kind="gallery" → N 个路径（jpg/jpeg/png/webp）
        aweme_id: 从文件名解析的 aweme_id。
        title: 从文件名解析的标题（可能为空）。
        kind: "video" | "gallery"

    Raises
    ------
    RuntimeError: jiji262 clone 失败、下载超时、退出码非 0、产出文件为空。
    ValueError: share_text 里没找到 URL 或 19 位 ID。
    """
    kind, val = extract_candidate(share_text)
    if not kind:
        raise ValueError(f"输入里没找到 URL 或 19 位数字 ID: {share_text[:80]!r}")

    if kind == "aweme_id":
        # jiji262 支持纯 ID：https://www.douyin.com/video/{id}
        url = f"https://www.douyin.com/video/{val}"
    else:
        url = val

    repo = _ensure_jiji262_installed()

    # 准备临时输出目录
    if output_dir is None:
        tmp = Path(tempfile.mkdtemp(prefix="jiji262_dl_"))
    else:
        tmp = Path(output_dir)
        tmp.mkdir(parents=True, exist_ok=True)

    # 调 subprocess - 使用与用户成功相同的方式
    # 在 jiji262 目录下执行: python run.py -c config.yml -u <url> -p <tmp> -t 1 -v
    config_path = Path(cookies_json) if cookies_json else (repo / "config" / "cookies.json")
    # 选配置文件：显式传入 > 用户 ~/.config/douyin-collect/jiji262.yml > jiji262 config.yml > 本仓库默认
    if config_yaml:
        cfg_path = Path(config_yaml)
    elif USER_JIJI262_CONFIG.is_file():
        cfg_path = USER_JIJI262_CONFIG
    else:
        # 检查 jiji262 的 config.yml 是否存在（用户成功使用的）
        jiji_config_yml = repo / "config.yml"
        if jiji_config_yml.is_file():
            cfg_path = jiji_config_yml
        else:
            cfg_path = DEFAULT_JIJI262_CONFIG

    # 根据 cfg_path 决定如何在命令中使用 -c
    # 如果 cfg_path 是绝对路径，或者不是 repo 目录的子路径，就用绝对路径
    # 否则使用相对路径 config.yml
    if cfg_path.is_absolute() or not str(cfg_path).startswith(str(repo)):
        cfg_arg = str(cfg_path)
    else:
        cfg_arg = "config.yml"

    # 清空配置里的 link: 列表，避免和 -u 传入的 URL 混在一起被 jiji262 一并处理。
    # 我们的本仓库默认 config.min.yml 本身就是 link: []，不用动；这里只动用户配置
    # （包括 ~/.config/douyin-collect/jiji262.yml 和 ~/.local/share/.../config.yml）。
    if cfg_path.resolve() != DEFAULT_JIJI262_CONFIG.resolve():
        try:
            _strip_jiji262_link_block(cfg_path)
        except Exception as _e:  # noqa: BLE001 - 不能让清理失败导致下载崩
            sys.stderr.write(
                f"[warn] 清空 {cfg_path} 的 link: 失败：{_e}\n"
            )

    cmd = [
        sys.executable,
        str(repo / "run.py"),
        "-u",
        url,
        "-p",
        str(tmp),
        "-t",
        "1",  # 单线程（不与我们的并发控制叠加）
        "-c",
        cfg_arg,
        "-v",  # 启用详细日志
    ]
    if cookies_json:
        env = os.environ.copy()
        env["DOUYIN_COOKIES_PATH"] = str(config_path)
    else:
        env = None

    proc = _run_jiji262_subprocess(
        cmd, repo=repo, env=env, timeout=timeout, on_log=on_log,
    )

    if proc.returncode != 0:
        err = proc.stderr.strip()[-600:] or proc.stdout.strip()[-600:]
        raise RuntimeError(f"jiji262 CLI 退出码 {proc.returncode}\n{err}")

    # 产出扫描：可能是视频（*.mp4） 也可能是图集（*.jpg/*.jpeg/*.png/*.webp）
    # jiji262 会按 filename_template 套一层 author_dir / date_dir，要 rglob
    media_kind, media_files = _classify_jiji262_output(tmp)
    if not media_files:
        stdout = proc.stdout
        tail = stdout[-1500:] if len(stdout) > 1500 else stdout
        raise RuntimeError(
            f"jiji262 没产出可用文件（没 mp4 / 没 *.jpg/*.png/*.webp），输出目录: {tmp}\n"
            f"--- jiji262 输出末尾 ---\n{tail}"
        )

    # 以第一个文件解析 aweme_id / title（jiji262 命名一致）
    first = media_files[0]
    aweme_id, title = _extract_aweme_id_and_title(first)

    # 统一返回 4 元组：(paths, aweme_id, title, kind)
    # - kind="video"   → paths 是 1 个 str（mp4 路径）
    # - kind="gallery" → paths 是 N 个 str（图片路径列表）
    # 列表是 list[str] / str 的互变后，原型仅 jobs.py 调用，容易统一调用点
    if media_kind == "video":
        return [str(first)], aweme_id, title, "video"
    return [str(p) for p in media_files], aweme_id, title, "gallery"


# 允许的图片后缀（按出现顺序排序：jpeg 优于 jpg）
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def _classify_jiji262_output(out_dir: Path) -> tuple[str, list[Path]]:
    """扫描 jiji262 产出目录，返回 (kind, sorted_paths)。

    - 找到 .mp4 → ("video", [mp4_path])
    - 找到 ≥1 张图片 → ("gallery", [img1, img2, ...] 按文件名排序）
    - 都没有 → ("video", [])
    """
    out_dir = Path(out_dir)
    mp4_files = sorted(out_dir.rglob("*.mp4"))
    if mp4_files:
        return "video", mp4_files

    images: list[Path] = []
    for ext in _IMAGE_EXTS:
        images.extend(sorted(out_dir.rglob(f"*{ext}")))
    if images:
        # 去重（同一个文件被多个后缀规则匹配会重复，比如 .jpeg + .jpg）
        seen: set[Path] = set()
        unique: list[Path] = []
        for p in images:
            if p not in seen:
                seen.add(p)
                unique.append(p)
        return "gallery", unique
    return "video", []


def _guess_mime(p: Path) -> str:
    ext = p.suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(ext, "application/octet-stream")


# jiji262 的 aweme_id 是 19 位数字（官方定义），但偶尔也出现 15–20 位的变种。
# 与 jiji262 utils/patterns.py 中的 aweme_id_pattern 保持一致。
_AWEME_ID_RE = re.compile(r"(?<!\d)(\d{15,20})(?!\d)")


def _extract_aweme_id_and_title(file_path: Path) -> tuple[str, str]:
    """从 jiji262 产出文件名里抽 (aweme_id, title)。

    为什么不用 ``file_stem.split("_")[-1]``：
        video 文件名是 ``<date>_<title>_<aweme_id>`` —— 最后一段是 id。OK。
        gallery 文件名是 ``<date>_<title>_<aweme_id>_<index>`` —— 最后一段是 index，不是 id。
        title 里也可能含下划线，于是 split-by-_ 不可靠。
    应对：
        扫文件名里的连续 15–20 位数字，取最后一个当作 aweme_id（jiji262 默认模板里只有 id 是这么长的纯数字）。
        title 则是把该 id 之前、首个下划线分隔块之后的剩余内容拼回去。
    """
    stem = file_path.stem
    # 找最后一个匹配的 15-20 位数字
    matches = list(_AWEME_ID_RE.finditer(stem))
    if not matches:
        return "", ""
    # 取最后一个作为 aweme_id
    last = matches[-1]
    aweme_id = last.group(1)

    # title：取第一个 _ 之后、aweme_id 之前的部分（适配 ``<date>_<title>_<id>``）
    # jiji262 默认模板结构是固定的：{date}_{title}_{id}
    before_id = stem[: last.start()].rstrip("_")
    # date 部分是 ``YYYY-MM-DD`` ，第一个 _ 就是分隔 date 与 title
    first_un = before_id.find("_")
    title = before_id[first_un + 1 :] if first_un >= 0 else ""
    return aweme_id, title


# ───────────────────────────── jiji262 子进程调用 ─────────────────────────────

_ANSI_ESC = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")  # 去 ANSI 颜色码


def _strip_ansi(s: str) -> str:
    """去 jiji262 输出里的 ANSI 转义（颜色 / 框线 ANSI 表）。"""
    return _ANSI_ESC.sub("", s)


def _classify_level(line: str) -> str:
    """根据一行输出推断 log 级别。jiji262 使用 ⚠/✗/✘ 当 warn/error。"""
    if any(sym in line for sym in ("✗", "✘", "Traceback")):
        return "error"
    # ERROR / Error / warn / Warning / ⚠ （大小写不敏感）
    lower = line.lower()
    if "error" in lower or "warn" in lower or "⚠" in line:
        # error 优先于 warn（“WARN” 不会在 “ERROR” 里出现，但防隐含）
        if "error" in lower and "warn" not in lower:
            return "error"
        if "warn" in lower or "⚠" in line:
            return "warn"
    return "info"


def _run_jiji262_subprocess(
    cmd: list[str],
    *,
    repo: Path,
    env: dict | None,
    timeout: int,
    on_log: Callable[[str, str], None] | None,
) -> subprocess.CompletedProcess[str]:
    """跑 jiji262 子进程。

    - 传了 on_log：Popen + 读线程，逐行调 on_log(level, line) 且存到 collected。
    - 未传 on_log：subprocess.run 一次性收，行为与原代码一致。

    返回值：subprocess.CompletedProcess[returncode, stdout, stderr]，调用方可统一用
    proc.returncode / proc.stdout / proc.stderr。
    """
    if on_log is None:
        # 原行为：一次性收
        return subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=timeout, cwd=str(repo), env=env,
        )

    # 需要逐行：Popen + 读线程。stdout + stderr 合并到一起以免顺序混乱。
    import threading

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # merge
        text=True,
        cwd=str(repo),
        env=env,
        bufsize=1,  # line-buffered
    )
    collected: list[str] = []
    died = threading.Event()

    def _reader():
        try:
            for raw in proc.stdout:
                line = _strip_ansi(raw.rstrip("\n"))
                if not line:
                    continue
                collected.append(line)
                try:
                    on_log(_classify_level(line), line)
                except Exception:
                    pass  # 回调报错不应中断子进程读取
        except Exception:
            pass
        finally:
            died.set()

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        t.join(timeout=2)
        raise subprocess.TimeoutExpired(cmd, timeout) from None
    t.join(timeout=2)

    class _CP:
        pass
    cp = _CP()
    cp.returncode = proc.returncode
    cp.stdout = "\n".join(collected)
    cp.stderr = ""
    return cp


# ───────────────────────────── 下载 ─────────────────────────────


def download(url: str, save_path: Path, progress: bool = True) -> tuple[int, int]:
    """Chrome 式下载：先存为 <save_path>.crdownload，下载完再原子 rename。

    失败时保留 .crdownload 供检查，不删不重试。
    Returns (content_length, written_bytes).
    """
    import requests

    save_path = Path(save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)

    # temp = final + '.crdownload'，如 video.mp4 -> video.mp4.crdownload
    temp_path = save_path.with_name(save_path.name + ".crdownload")

    # 如果上次的 .crdownload 还在（中断了），删除重下（Chrome 也会这么处理）
    if temp_path.exists():
        print(f"[*] 清理上次的临时文件: {temp_path.name}")
        temp_path.unlink()

    # 如果 final 已存在且不是从 history 跳过来的，提醒一下
    if save_path.exists():
        print(f"[!] 注意：目标文件已存在，将覆盖: {save_path}")

    print(f"[*] 临时文件: {temp_path}")

    with requests.get(url, headers={"User-Agent": UA}, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        written = 0
        chunk_size = 64 * 1024
        with open(temp_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=chunk_size):
                if chunk:
                    f.write(chunk)
                    written += len(chunk)
                    if progress and total:
                        pct = written * 100 // total
                        sys.stdout.write(f"\r    progress: {pct:3d}% ({written:,}/{total:,})")
                        sys.stdout.flush()
        if progress and total:
            sys.stdout.write("\n")

    # 原子重命名（同文件系统下 POSIX rename 原子，跨盘会失败但这里都在同一目录）
    os.replace(temp_path, save_path)
    return total, written


# ───────────────────────────── CSV 历史记录 ─────────────────────────────


def _load_history(path: Path) -> list[dict]:
    """读取历史 CSV。文件不存在返回 []，读失败也返回 [] 并警告。"""
    if not path.is_file():
        return []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    except (OSError, csv.Error) as e:
        print(f"[!] 读取 history 失败 {path}: {e}", file=sys.stderr)
        return []


def _save_history(path: Path, records: list[dict]) -> None:
    """原子写入历史 CSV（写到 .tmp 后 rename）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
            w.writeheader()
            for r in records:
                row = {k: r.get(k, "") for k in HISTORY_FIELDS}
                w.writerow(row)
        os.replace(tmp, path)
    except OSError:
        if tmp.exists():
            tmp.unlink()
        raise


def _find_in_history(aweme_id: str, history: list[dict]) -> dict | None:
    for r in history:
        if r.get("aweme_id") == aweme_id:
            return r
    return None


def _append_history(path: Path, record: dict) -> None:
    """加载 → 追加 → 原子保存。"""
    history = _load_history(path)
    history.append(record)
    _save_history(path, history)


def _print_history_record(rec: dict) -> None:
    """打印一条历史记录（人类可读）。"""
    title = (rec.get("title") or "(无标题)")[:60]
    print(f"    title    : {title}")
    print(f"    路径     : {rec.get('output_path', '?')}")
    print(f"    大小     : {rec.get('size_bytes', '?')} bytes")
    print(f"    时间     : {rec.get('downloaded_at', '?')}")
    print(f"    方法     : {rec.get('method', '?')}")
    print("    强制重下 : 加 --force")


def _default_download_dir() -> Path:
    """跨平台默认下载目录。

    优先级：
    1. 环境变量 DOUYIN_DOWNLOAD_DIR
    2. 系统标准目录：
       - Windows:  %USERPROFILE%/Downloads
       - macOS:    ~/Downloads
       - Linux:    $XDG_DOWNLOAD_DIR 或 ~/Downloads
    """
    env = os.environ.get("DOUYIN_DOWNLOAD_DIR")
    if env:
        return Path(env).expanduser()

    home = Path.home()

    if IS_WINDOWS:
        # Windows 上 USERPROFILE 几乎一定是真实家目录
        return home / "Downloads"

    if IS_MACOS:
        return home / "Downloads"

    # Linux / *BSD: 遵循 XDG Base Directory
    xdg = os.environ.get("XDG_DOWNLOAD_DIR")
    if xdg:
        return Path(xdg)

    # 尝试 xdg-user-dir（如果装了）
    try:
        import subprocess

        out = subprocess.run(
            ["xdg-user-dir", "DOWNLOAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass

    return home / "Downloads"


def _resolve_output_path(
    output: str | None,
    output_dir: Path | None,
    aweme_id: str,
) -> Path:
    """计算最终输出路径。优先级：

    1. --output（完整路径）。如果以 '/' 结尾则视为目录，加默认文件名
       - Windows 上可以用 '\\' 结尾或直接传存在的目录
    2. --output-dir（目录 + 默认文件名）
    3. _default_download_dir() / <aweme_id>.mp4
    """
    default_name = f"{aweme_id}.mp4"

    if output:
        p = Path(output).expanduser()
        # 跨平台判定“路径结尾是否为分隔符”
        if output.endswith(("/", "\\")) or (not p.suffix and p.exists() and p.is_dir()):
            return p / default_name
        return p

    if output_dir:
        return Path(output_dir).expanduser() / default_name

    return _default_download_dir() / default_name


def _extract_aweme_id_eagerly(share_text: str) -> str | None:
    """不需要调 API 就能拿到 aweme_id：

    - 纯数字 ID：直接返回
    - URL：调 get_aweme_id_from_url 跟一次重定向拿到 ID

    返回 None 表示拿不到。
    """
    if not share_text:
        return None
    kind, val = extract_candidate(share_text)
    if not kind:
        return None
    if kind == "aweme_id":
        return val
    try:
        return get_aweme_id_from_url(val)
    except Exception:
        return None


# ───────────────────────────── CLI ─────────────────────────────


def main() -> int:
    global DEFAULT_KEY_FILE
    p = argparse.ArgumentParser(
        description="下载抖音无水印视频",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  %(prog)s "4.38 ULJ:/ ... https://v.douyin.com/6BDPx7b91uQ/ ..."
  %(prog)s "https://v.douyin.com/6BDPx7b91uQ"
  %(prog)s "https://www.douyin.com/video/7251234567890123456"
  %(prog)s "7251234567890123456"
  %(prog)s "https://v.douyin.com/xxx" -o ~/Movies/cool.mp4
  %(prog)s "https://v.douyin.com/xxx" --method tiktok_parser   # 强制本地算法
  %(prog)s "https://v.douyin.com/xxx" --method tikhub          # 强制走 SDK
  %(prog)s "https://v.douyin.com/xxx" --api-key 'tk-xxxxx'     # 临时传 key（不走文件/env）
  %(prog)s "https://v.douyin.com/xxx" --key-file /path/to/key  # 自定义 key 文件位置
  %(prog)s --list-history                                      # 列出已下载所有视频
  %(prog)s <url> --force                                       # 忽略 history 强制重下
  %(prog)s --purge-history                                     # 清空 history（不删文件）
        """,
    )
    p.add_argument("share", nargs="?", help="抖音分享文本 / URL / 数字 aweme_id")
    p.add_argument("--output", "-o", help="输出文件完整路径。默认 ~/Downloads/<aweme_id>.mp4")
    p.add_argument(
        "--output-dir",
        type=Path,
        help="输出目录（目录中的默认文件名是 <aweme_id>.mp4）。优先级低于 --output",
    )
    p.add_argument(
        "--method",
        choices=["jiji262", "tikhub", "tiktok_parser"],
        default="jiji262",
        help="解析策略：默认 jiji262（jiji262/douyin-downloader；带 Playwright 后备），可选 tikhub（可靠但 0.001 USD/次）、tiktok_parser（本地免费但抖音改版后经常失效）",
    )
    p.add_argument("--quiet", "-q", action="store_true", help="静默模式（不打印进度条）")
    p.add_argument(
        "--api-key",
        help="显式传 TikHub API key（最高优先级，不会读文件或 env）",
    )
    p.add_argument(
        "--key-file",
        type=Path,
        help=f"TikHub API key 文件路径（默认 {DEFAULT_KEY_FILE}）",
    )
    p.add_argument(
        "--history-file",
        type=Path,
        default=DEFAULT_HISTORY_FILE,
        help=f"下载历史 CSV 文件（默认 {DEFAULT_HISTORY_FILE}）",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="忽略 history，强制重新下载",
    )
    p.add_argument(
        "--no-history",
        action="store_true",
        help="不读写 history（一次性下载，不记录）",
    )
    p.add_argument(
        "--list-history",
        action="store_true",
        help="列出历史中所有已下载的 aweme_id，然后退出",
    )
    p.add_argument(
        "--purge-history",
        action="store_true",
        help="清空 history CSV（不会删除已下载的文件）",
    )
    args = p.parse_args()

    # ─── 特殊命令：list / purge ──────────────────────
    if args.list_history:
        history = _load_history(args.history_file)
        if not history:
            print(f"[=] 历史为空: {args.history_file}")
            return 0
        print(f"[*] {len(history)} 条记录 @ {args.history_file}\n")
        for i, r in enumerate(history, 1):
            print(f"  {i:3d}. {r.get('aweme_id', '?')}")
            _print_history_record(r)
            print()
        return 0

    if args.purge_history:
        history = _load_history(args.history_file)
        n = len(history)
        if not args.history_file.exists():
            print(f"[=] 历史不存在: {args.history_file}")
            return 0
        confirm = input(f"清空 {n} 条历史？(y/N) ").strip().lower()
        if confirm != "y":
            print("已取消")
            return 0
        args.history_file.unlink()
        print(f"[+] 已清空 {n} 条历史")
        return 0

    # ─── 校验：普通下载必须有 share 参数 ───────────────
    if not args.share:
        p.error("缺少 share 参数（除非用 --list-history / --purge-history）")

    # 把用户指定的 key_file 设为模块默认值（影响 parse_via_tikhub 内部解析）
    if args.key_file is not None:
        DEFAULT_KEY_FILE = args.key_file

    # ─── 预先抽 aweme_id（不调 API），提前检查 dedup ─────
    # 这样重复下载时不会跳一次 TikHub 调用，既省钱也免踩临时 400
    eager_aweme_id = _extract_aweme_id_eagerly(args.share)
    if eager_aweme_id and not args.no_history and not args.force:
        existing = _find_in_history(eager_aweme_id, _load_history(args.history_file))
        if existing and Path(existing.get("output_path", "")).is_file():
            print(f"[=] {eager_aweme_id} 已在 history 中，跳过下载")
            _print_history_record(existing)
            return 0

    # 选解析方法
    if args.method == "tiktok_parser":
        methods = [("tiktok_parser", parse_via_tiktok_parser)]
    elif args.method == "tikhub":
        methods = [("tikhub", lambda s: parse_via_tikhub(s, api_key=args.api_key))]
    elif args.method == "jiji262":
        # jiji262 返回本地文件路径（不走 URL 下载），下面特殊处理
        methods = [("jiji262", parse_via_jiji262)]
    else:
        p.error(f"未知 method: {args.method}")

    # ─── 解析（可能调用 API，需要拿 aweme_id 才能查 history）────
    video_url = aweme_id = title = None
    succeeded_method = None
    last_err = None
    for name, method in methods:
        print(f"[*] 尝试方法: {name}")
        try:
            video_url, aweme_id, title = method(args.share)
            print(f"[+] {name} 成功")
            succeeded_method = name
            break
        except Exception as e:
            print(f"[!] {name} 失败: {type(e).__name__}: {e}")
            last_err = e
    else:
        print(f"\n[x] 解析失败。最后错误: {last_err}", file=sys.stderr)
        if args.method == "tikhub":
            print("\n排查建议：")
            print("  1. 检查 ~/.config/tikhub/key 是否存在且 chmod 600")
            print("  2. 去 https://user.tikhub.io 看余额 / 重新生成 key")
            print("  3. 临时换 env：export TIKHUB_API_KEY=tk-xxx")
        else:
            print("\n提示：抖音 2026 改版后 tiktok_parser 算法经常失败，")
            print("     这是预期行为。直接用默认的 tikhub 方法即可。")
        return 1

    print(f"    aweme_id : {aweme_id}")
    print(f"    title    : {(title or '(无标题)')[:80]}")
    print(f"    url      : {video_url[:120]}{'...' if len(video_url) > 120 else ''}")

    # ─── history 去重检查 ──────────────────────────
    if not args.no_history and not args.force:
        history = _load_history(args.history_file)
        existing = _find_in_history(aweme_id, history)
        if existing:
            print(f"\n[=] {aweme_id} 已在 history 中，跳过下载")
            _print_history_record(existing)
            existing_path = Path(existing.get("output_path", ""))
            if existing_path.is_file():
                print(f"    ✓ 文件存在: {existing_path}")
                return 0
            else:
                print("    [!] 记录中的文件不存在，将重新下载")
                # 不 return，继续往下走

    # ─── 输出路径 ──────────────────────────────
    # 优先级：--output（完整路径） > --output-dir（目录 + 默认文件名） > ~/Downloads
    out = _resolve_output_path(
        output=args.output,
        output_dir=args.output_dir,
        aweme_id=aweme_id,
    )
    out.parent.mkdir(parents=True, exist_ok=True)

    # ─── jiji262 返回的是本地文件路径，不是 URL ──────────
    if succeeded_method == "jiji262":
        import shutil

        src = Path(video_url)
        if not src.is_file():
            print(f"\n[x] jiji262 产出文件不存在: {src}", file=sys.stderr)
            return 2
        if out.exists():
            out.unlink()
        shutil.move(str(src), str(out))
        total = out.stat().st_size
        written = total
        print(f"\n[*] jiji262 产物移到 {out}")
        print(f"[+] 完成: {out}")
        print(f"    大小: {written / 1024 / 1024:.2f} MB ({written:,} bytes)")
    else:
        # ─── Chrome 式下载：先存 .crdownload，原子 rename ──────────
        print(f"\n[*] 下载到 {out}")
        try:
            total, written = download(video_url, out, progress=not args.quiet)
        except Exception as e:
            print(f"\n[x] 下载失败: {e}", file=sys.stderr)
            leftover = out.with_name(out.name + ".crdownload")
            if leftover.exists():
                print(f"    临时文件保留供检查: {leftover}", file=sys.stderr)
            return 2
        size_mb = written / 1024 / 1024
        print(f"[+] 完成: {out}")
        print(f"    大小: {size_mb:.2f} MB ({written:,} bytes)")

    # ─── 写入 history ──────────────────────────
    if not args.no_history:
        record = {
            "aweme_id": aweme_id,
            "title": title,
            "method": succeeded_method or "",
            "source_url": args.share[:500],
            "parsed_url": video_url,
            "output_path": str(out),
            "size_bytes": str(written),
            "downloaded_at": datetime.now().isoformat(timespec="seconds"),
            "tikhub_cost_usd": "0.001" if succeeded_method == "tikhub" else "0",
        }
        try:
            _append_history(args.history_file, record)
            print(f"[*] 已记录到 history: {args.history_file}")
        except OSError as e:
            print(f"[!] 写入 history 失败: {e}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
