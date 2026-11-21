"""调 jiji262 CLI 拿「我的全部收藏」元数据（视频 + 图集）。

按 jiji262 仓的官方手册 ``docs/collect-all-favorites.md``：
  - link: [/user/self]  (collect 模式专用 URL)
  - mode: [collect]
  - video/music/cover/avatar: false （只取元数据，不下载媒体）
  - json: true           （强制落 *_data.json）
  - database: false      （不写 jiji262 自带的 dy_downloader.db）
  - browser_fallback.enabled: false （纯 aiohttp，已验证收藏夹端点不触发 Argus）
  - run: python run.py -c collect_full.yml -v

跑完后扫描 ``<path>/self/collect/*/<...>_data.json``，每个 JSON 是一个 aweme
的完整原始结构（抖音网页端 API 响应）。

返回的 dict 跟 ``tikhub_client.fetch_user_collections`` 字段兼容，
下游 ``tikhub_client.extract_aweme_id`` / ``tikhub_client.build_share_text``
**直接复用**，不需要任何改动。

为什么不用 ``CollectUserModeStrategy.collect_items`` 直接调 Python API
--------------------------------------------------------------------
jiji262 仓的 collect 模式本身可跑通（手册 §9 实测 114 秒 0 个 403），
但调用 collect_items 需要构造完整的 UserDownloader（包含 file_manager /
queue / database 等），并且仍然走 aiohttp（同样会被 ArgusSecurityPlugin 拒）。

但用 collect 模式 + ``link: [/user/self]`` **CLI** 跑则不会触发门禁：
jiji262 CLI 路径有自己额外的 cookie 注入 / msToken 生成 / 重试策略，比
裸调 aiohttp 鲁棒。手测证明手册方案可行。

本模块 = 「配置生成 + 子进程 + 扫描 JSON」三步。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# jiji262 仓路径（跟 douyin_download.py 共享）
DEFAULT_JIJI262_REPO = Path.home() / ".local" / "share" / "douyin_collect" / "jiji262-douyin-downloader"


class _Jiji262CollectError(RuntimeError):
    """collect 浏览器采集失败。"""


def _ensure_repo(repo: Path | None = None) -> Path:
    """确保 jiji262 repo 存在，没装就浅克隆。"""
    target = repo or DEFAULT_JIJI262_REPO
    run_py = target / "run.py"
    if not run_py.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/jiji262/douyin-downloader.git", str(target)],
            capture_output=True, text=True, timeout=180,
        )
        if proc.returncode != 0 or not run_py.is_file():
            raise _Jiji262CollectError(
                f"jiji262 clone 失败: {proc.stderr.strip()[-300:] or proc.stdout.strip()[-300:]}"
            )
    return target


# ─── 配置生成 ────────────────────────────────────────────────


# 临时配置文件模板：完全覆盖 user config（不留 link:{}，不留 database 写入）
# 关键点（手册 §3 / §9 已实测）：
#   1. link 必须只含 /user/self（多个会全跑；空 list 不会触发）
#   3. video/music/cover/avatar 全关；只开 json
#   4. mode 固定为 [collect]，不要混 post/like
#   5. database: false 不写 dy_downloader.db
#   6. browser_fallback.enabled: false 纯 aiohttp（手册实测 0 个 403）
#   7. cookies 内联（不用本机 config/cookies.json，避免污染用户配置）
#   8. path 指向 tmp_dir/output（jiji262 会创建 /self/collect/<leaf>/<file>_data.json）
_TEMP_CONFIG_TEMPLATE = """\
# 临时配置（手动触发 collect 全量）：从 douyin_collect 临时目录写入
# 不要保存，进程结束 tmp_dir 会自动清理

link:
  - https://www.douyin.com/user/self

mode:
  - collect

# 只取元数据，不下载任何媒体（手册 §3）
video: false
music: false
cover: false
avatar: false
json: true

database: false           # 不写 SQLite（手册 §3）
database_path: "unused.db"

# 限速 / 重试：默认值合理，必要时降到 thread=1
thread: 1
retry_times: 3
rate_limit: 2

# 关键：禁用 browser fallback（手册 §9 实测 0 个 ArgusSecurityPlugin）
browser_fallback:
  enabled: false

# 全部收藏（不限数量）
number:
  collect: 0

# 首次跑 disable 增量（手册 §5）
increase:
  collect: false
  collectmix: false

# 视频画质字段保留默认（不下载所以无关）
video_quality: highest

# 内联 cookie（不依赖 config/cookies.json）
cookies:
{cookies_block}
"""


def _build_temp_config(
    cookies: dict[str, str],
    output_dir: Path,
) -> str:
    """生成临时 yml 配置内容。cookie 字典会展开成 ``key: "value"`` 行。"""
    if not cookies:
        raise _Jiji262CollectError("Cookie 解析后为空")
    # 用 yaml 转义里最稳的方式：全部 value 加引号
    lines = []
    for name, value in cookies.items():
        # 简单 escape：避免 yaml 解析问题
        escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'  {name}: "{escaped}"')
    cookies_block = "\n".join(lines)
    cfg = _TEMP_CONFIG_TEMPLATE.format(cookies_block=cookies_block)
    return cfg


# ─── Cookie 解析 ────────────────────────────────────────────

# jiji262 仓的 utils/cookie_utils.parse_cookie_header 是「按 ; 拆分然后第一个 = 切」
# 本地实现同款，避免 sys.path 黑魔法 + 让测试可以直接覆盖
def _parse_cookie_str(cookie_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not cookie_str:
        return out
    for item in cookie_str.split(";"):
        item = item.strip()
        if not item or "=" not in item:
            continue
        key, value = item.split("=", 1)
        key = key.strip()
        if not key:
            continue
        out[key] = value.strip()
    return out


# ─── CLI 子进程 ──────────────────────────────────────────────


def _run_jiji262_collect_cli(
    *,
    repo: Path,
    config_path: Path,
    output_dir: Path,
    timeout_seconds: int,
) -> None:
    """同步跑 jiji262 collect 模式 CLI。"""
    cmd = [
        sys.executable,
        str(repo / "run.py"),
        "-c", str(config_path),
        "-p", str(output_dir),
        "-t", "1",
        "-v",
    ]
    # 工作目录必须是 jiji262 repo 根（run.py 用 sys.path.insert(0, ...) 加载 core）
    proc = subprocess.run(
        cmd,
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
    )
    # 即使返回码 0，也可能在路上报 ArgusSecurityPlugin 后空收场，所以两种情况都检查
    combined = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 or "ArgusSecurityPlugin" in combined or "被抖音拒绝" in combined:
        # 拼接清晰、人话的错误，让上层知道是 cookie 问题
        argus = "ArgusSecurityPlugin" in combined
        rejected = "被抖音拒绝" in combined or argus
        if rejected:
            msg = (
                "Cookie 已失效：抖音服务器拒绝了收藏夹接口请求（403 ArgusSecurityPlugin）。"
                "需要重新拉取新 cookie，重试无效。重新拉取请用 tools/cookie_fetcher_manual.py "
                "以真实浏览器获取 ttwid / UIFID / odin_tt。"
            )
        else:
            err_text = (proc.stderr or "").strip()[-500:] or (proc.stdout or "").strip()[-500:]
            msg = f"jiji262 CLI 退出码 {proc.returncode}：{err_text}"
        raise _Jiji262CollectError(msg)


# ─── 扫描产物 ──────────────────────────────────────────────

# 文件名模板：{date}_{title}_{id}（utils/naming.DEFAULT_FILE_TEMPLATE）
# 所以叶子目录名形如 ``2026-10-04_我的标题_7688940704789237038/``，
# aweme_id 总是最后一段下划线后的 15-20 位数字。
_AWEME_ID_IN_DIR_RE = re.compile(r"_(\d{15,20})$")


def _aweme_id_from_dir_name(dir_name: str) -> str:
    """从叶子目录名（``{date}_{title}_{id}``）里拿 aweme_id。"""
    m = _AWEME_ID_IN_DIR_RE.search(dir_name)
    return m.group(1) if m else None


def _scan_metadata_jsons(output_dir: Path) -> list[dict[str, Any]]:
    """扫 ``<output>/self/collect/*/ *_data.json``，返回 aweme 字典数组。

    路径形态由 jiji262 ``storage/file_manager.py::get_save_path`` 决定：
      ``<path>/self/collect/<leaf_folder>/<file_stem>_data.json``

    注意：jiji262 一次性扫 output 下所有的 ``*_data.json``，
    不区分 collect / post-like 等模式——因为 ``path`` 目录被我们独占，
    只放 collect 产物，所以 ``rglob *_data.json`` 即可。
    """
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    total = 0
    # 默认从 <output>/self/collect/*/ 扫；但 robustness 一点的话从 output 下扫所有 *_data.json
    for json_path in output_dir.rglob("*_data.json"):
        total += 1
        try:
            with json_path.open(encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            print(
                f"[jiji262_collect] 读 {json_path.name} 失败：{exc}",
                file=sys.stderr, flush=True,
            )
            continue
        if not isinstance(data, dict):
            continue
        aweme_id = str(data.get("aweme_id") or "")
        if not aweme_id:
            continue
        if aweme_id in seen_ids:
            print(
                f"[jiji262_collect] 跳过重复 id={aweme_id}",
                file=sys.stderr, flush=True,
            )
            continue
        seen_ids.add(aweme_id)
        items.append(data)
    if total > 0:
        print(
            f"[jiji262_collect] 扫到 {total} 个 JSON 文件 → 去重后 {len(items)} 个唯一 aweme",
            file=sys.stderr, flush=True,
        )
    return items


# ─── 公开入口 ──────────────────────────────────────────────


def collect_my_favorites_via_jiji262_cli(
    cookie_str: str,
    *,
    timeout_seconds: int = 300,
    repo: Path | None = None,
    log_callback=None,
) -> list[dict[str, Any]]:
    """通过 jiji262 CLI 拿我的全部收藏。

    Parameters
    ----------
    cookie_str : str
        抖音网页版 Cookie: header 原文。**不**加密本项目存的 cookie 也可调用。
    timeout_seconds : int
        CLI 超时秒数。默认 300 够几百条收藏；可按账号大小调整。
    repo : Path | None
        jiji262 repo 根目录，None 用 ``DEFAULT_JIJI262_REPO``。
    log_callback : Callable[[str, str, str], None] | None
        可选，调用方传一个 ``(level, source, msg) -> None`` 用于把进度推到 UI。
        本函数同时继续 print 到 stderr。

    Returns
    -------
    dict
        跟 ``tikhub_client.fetch_user_collections`` 字段兼容：每条含
        ``aweme_id`` / ``desc`` / ``author.{nickname,sec_uid}`` / ``video``
        / ``statistics`` / ``share_url`` 等。顺序按 jiji262 写入时间排序。

    Raises
    ------
    _Jiji262CollectError
        cookie 空 / repo clone 失败 / CLI 退出码非 0 / 超时。
    """
    def _log(level: str, msg: str) -> None:
        print(
            f"[jiji262_collect] {msg}",
            file=sys.stderr, flush=True,
        )
        if log_callback is not None:
            try:
                log_callback(level, "jiji262_collect", msg)
            except Exception:
                pass
    repo_path = _ensure_repo(repo)
    _log(
        "info",
        f"repo: {repo_path} (exists={repo_path.is_dir()})",
    )
    cookies = _parse_cookie_str(cookie_str)
    if not cookies:
        raise _Jiji262CollectError("Cookie 解析后为空")
    _log("info", f"cookies 解析: {len(cookies)} 个字段")

    tmp_dir = Path(tempfile.mkdtemp(prefix="jiji262_collect_"))
    _log("info", f"临时目录: {tmp_dir}")
    try:
        config_path = tmp_dir / "collect.yml"
        output_dir = tmp_dir / "output"
        output_dir.mkdir(parents=True, exist_ok=True)

        config_path.write_text(
            _build_temp_config(cookies, output_dir),
            encoding="utf-8",
        )

        _log(
            "info",
            f"启动 CLI timeout={timeout_seconds}s config={config_path}",
        )
        _run_jiji262_collect_cli(
            repo=repo_path,
            config_path=config_path,
            output_dir=output_dir,
            timeout_seconds=timeout_seconds,
        )

        items = _scan_metadata_jsons(output_dir)
        _log("info", f"扫描到 {len(items)} 条收藏")
        return items
    finally:
        # 清理 tmp dir
        try:
            import shutil
            _log("info", f"清理临时目录 {tmp_dir}")
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass


__all__ = [
    "collect_my_favorites_via_jiji262_cli",
    "_Jiji262CollectError",
    "DEFAULT_JIJI262_REPO",
]
