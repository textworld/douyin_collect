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
import re
import sys
from datetime import datetime
from pathlib import Path

# 移动端 UA — Genius-Society/tiktok_parser 源码里用的同一个
UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) EdgiOS/121.0.2277.107 "
    "Version/17.0 Mobile/15E148 Safari/604.1"
)

DEFAULT_HISTORY_FILE = (
    Path.home() / '.local' / 'share' / 'douyin-download' / 'history.csv'
)

HISTORY_FIELDS = [
    'aweme_id',
    'title',
    'method',            # tiktok_parser / tikhub
    'source_url',        # 用户输入
    'parsed_url',        # 解析出的无水印 URL
    'output_path',       # 最终本地路径
    'size_bytes',
    'downloaded_at',     # ISO 8601, e.g. 2026-09-06T19:25:00
    'tikhub_cost_usd',   # 走 tikhub 时的估算成本
]


# ───────────────────────────── 输入解析 ─────────────────────────────

def extract_candidate(text: str) -> tuple[str | None, str | None]:
    """从分享文本里提取第一个 URL 或 19 位纯数字 aweme_id。

    返回 (kind, value)，kind 为 'url' 或 'aweme_id'，找不到则 (None, None)。
    """
    if not text:
        return None, None
    # URL 优先；中文 unicode 范围用于排除掉中文标点但保留 URL 里的合法字符
    m = re.search(r'https?://[^\s\u4e00-\u9fff]+', text)
    if m:
        url = m.group(0).rstrip('.,)。，;；!！?？')
        return 'url', url
    # 19 位纯数字（也允许 15-22 位宽松匹配）
    m = re.search(r'\b(\d{15,22})\b', text)
    if m:
        return 'aweme_id', m.group(1)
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
    m = re.search(r'/video/(\d{15,22})', url)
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
        location = r.headers.get('Location', '')
        m = re.search(r'/video/(\d{15,22})', location)
        if m:
            return m.group(1)
        # 兜底：从 Location URL 的最后一段拿
        last = location.split('?')[0].strip('/').split('/')[-1]
        if last.isdigit() and 15 <= len(last) <= 22:
            return last

    # 2) 真的需要 fetch body 的罕见情况（手动 follow 全部 redirect）
    r2 = requests.get(
        url,
        headers={"User-Agent": UA},
        allow_redirects=True,
        timeout=15,
    )
    m = re.search(r'/video/(\d{15,22})', r2.url)
    if m:
        return m.group(1)
    last = r2.url.split('?')[0].strip('/').split('/')[-1]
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

    if kind == 'url':
        aweme_id = get_aweme_id_from_url(val)
    else:
        aweme_id = val

    share_url = f"https://www.iesdouyin.com/share/video/{aweme_id}"
    r = requests.get(share_url, headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()

    pattern = re.compile(r"window\._ROUTER_DATA\s*=\s*(.*?)</script>", re.DOTALL)
    m = pattern.search(r.text)
    if not m or not m.group(1):
        raise ValueError(
            "iesdouyin 页面里找不到 _ROUTER_DATA（可能触发反爬，"
            "或抖音已改版前端结构）"
        )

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

DEFAULT_KEY_FILE = Path.home() / '.config' / 'tikhub' / 'key'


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
            raise EnvironmentError(f"读取 key 文件失败: {key_file}: {e}") from e
        if v:
            # 权限提醒（不阻塞）
            mode = key_file.stat().st_mode & 0o777
            if mode & 0o044:
                print(
                    f"[!] 警告: {key_file} 权限是 {oct(mode)}, 建议 chmod 600",
                    file=sys.stderr,
                )
            return v

    env_val = os.environ.get('TIKHUB_API_KEY', '').strip()
    if env_val:
        return env_val

    raise EnvironmentError(
        "找不到 TikHub API key。按优先级检查：\n"
        "  1. --api-key 参数（程序调用时传入）\n"
        f"  2. 文件 {key_file}\n"
        "  3. 环境变量 TIKHUB_API_KEY\n"
        "\n推荐用文件方式（权限可控、不进 shell history）：\n"
        f"  mkdir -p {key_file.parent} && chmod 700 {key_file.parent}\n"
        f"  umask 077 && printf '%s' 'tk-xxxxx' > {key_file} && chmod 600 {key_file}\n"
        "\n或临时环境变量（会留在 shell history，谨慎）：\n"
        "  export TIKHUB_API_KEY='tk-xxxxx'"
    )


def _find_play_url(obj, depth: int = 0):
    """递归从 TikHub 返回结构里找 play_addr.url_list[0]。

    兼容 dict / list / pydantic 对象，深度上限 10 防递归爆栈。
    """
    if depth > 10:
        return None
    if isinstance(obj, dict):
        if 'play_addr' in obj:
            play = obj['play_addr']
            urls = None
            if isinstance(play, dict):
                urls = play.get('url_list')
            else:
                urls = getattr(play, 'url_list', None)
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
    elif hasattr(obj, '__dict__'):  # pydantic / dataclass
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
    if kind == 'aweme_id':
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
    video_url = video_url.replace('playwm', 'play')

    # 标题 — 递归找 desc 字段
    title = _find_field(result, 'desc') or ''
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
    elif hasattr(obj, '__dict__'):
        v = getattr(obj, field, None)
        if isinstance(v, str):
            return v
        for vv in vars(obj).values():
            r = _find_field(vv, field, depth + 1)
            if r:
                return r
    return None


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
    temp_path = save_path.with_name(save_path.name + '.crdownload')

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
        total = int(r.headers.get('content-length', 0))
        written = 0
        chunk_size = 64 * 1024
        with open(temp_path, 'wb') as f:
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
        with open(path, 'r', encoding='utf-8', newline='') as f:
            return list(csv.DictReader(f))
    except (OSError, csv.Error) as e:
        print(f"[!] 读取 history 失败 {path}: {e}", file=sys.stderr)
        return []


def _save_history(path: Path, records: list[dict]) -> None:
    """原子写入历史 CSV（写到 .tmp 后 rename）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    try:
        with open(tmp, 'w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
            w.writeheader()
            for r in records:
                row = {k: r.get(k, '') for k in HISTORY_FIELDS}
                w.writerow(row)
        os.replace(tmp, path)
    except OSError:
        if tmp.exists():
            tmp.unlink()
        raise


def _find_in_history(aweme_id: str, history: list[dict]) -> dict | None:
    for r in history:
        if r.get('aweme_id') == aweme_id:
            return r
    return None


def _append_history(path: Path, record: dict) -> None:
    """加载 → 追加 → 原子保存。"""
    history = _load_history(path)
    history.append(record)
    _save_history(path, history)


def _print_history_record(rec: dict) -> None:
    """打印一条历史记录（人类可读）。"""
    title = (rec.get('title') or '(无标题)')[:60]
    print(f"    title    : {title}")
    print(f"    路径     : {rec.get('output_path', '?')}")
    print(f"    大小     : {rec.get('size_bytes', '?')} bytes")
    print(f"    时间     : {rec.get('downloaded_at', '?')}")
    print(f"    方法     : {rec.get('method', '?')}")
    print(f"    强制重下 : 加 --force")


def _resolve_output_path(
    output: str | None,
    output_dir: Path | None,
    aweme_id: str,
) -> Path:
    """计算最终输出路径。优先级：

    1. --output（完整路径）。如果以 '/' 结尾则视为目录，加默认文件名
    2. --output-dir（目录 + 默认文件名）
    3. ~/Downloads/<aweme_id>.mp4
    """
    default_name = f'{aweme_id}.mp4'

    if output:
        p = Path(output).expanduser()
        if str(output).endswith('/') or p.is_dir():
            return p / default_name
        return p

    if output_dir:
        return Path(output_dir).expanduser() / default_name

    return Path.home() / 'Downloads' / default_name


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
    if kind == 'aweme_id':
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
    p.add_argument('share', nargs='?', help='抖音分享文本 / URL / 数字 aweme_id')
    p.add_argument('--output', '-o', help='输出文件完整路径。默认 ~/Downloads/<aweme_id>.mp4')
    p.add_argument(
        '--output-dir',
        type=Path,
        help='输出目录（目录中的默认文件名是 <aweme_id>.mp4）。优先级低于 --output',
    )
    p.add_argument(
        '--method',
        choices=['tikhub', 'tiktok_parser'],
        default='tikhub',
        help='解析策略：默认 tikhub（可靠但 0.001 USD/次），可选 tiktok_parser（本地免费但抖音改版后经常失效）',
    )
    p.add_argument('--quiet', '-q', action='store_true', help='静默模式（不打印进度条）')
    p.add_argument(
        '--api-key',
        help='显式传 TikHub API key（最高优先级，不会读文件或 env）',
    )
    p.add_argument(
        '--key-file',
        type=Path,
        help=f'TikHub API key 文件路径（默认 {DEFAULT_KEY_FILE}）',
    )
    p.add_argument(
        '--history-file',
        type=Path,
        default=DEFAULT_HISTORY_FILE,
        help=f'下载历史 CSV 文件（默认 {DEFAULT_HISTORY_FILE}）',
    )
    p.add_argument(
        '--force',
        action='store_true',
        help='忽略 history，强制重新下载',
    )
    p.add_argument(
        '--no-history',
        action='store_true',
        help='不读写 history（一次性下载，不记录）',
    )
    p.add_argument(
        '--list-history',
        action='store_true',
        help='列出历史中所有已下载的 aweme_id，然后退出',
    )
    p.add_argument(
        '--purge-history',
        action='store_true',
        help='清空 history CSV（不会删除已下载的文件）',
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
        if confirm != 'y':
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
        if existing and Path(existing.get('output_path', '')).is_file():
            print(f"[=] {eager_aweme_id} 已在 history 中，跳过下载")
            _print_history_record(existing)
            return 0

    # 选解析方法
    if args.method == 'tiktok_parser':
        methods = [('tiktok_parser', parse_via_tiktok_parser)]
    else:  # tikhub
        methods = [('tikhub', lambda s: parse_via_tikhub(s, api_key=args.api_key))]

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
        if args.method == 'tikhub':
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
            existing_path = Path(existing.get('output_path', ''))
            if existing_path.is_file():
                print(f"    ✓ 文件存在: {existing_path}")
                return 0
            else:
                print(f"    [!] 记录中的文件不存在，将重新下载")
                # 不 return，继续往下走

    # ─── 输出路径 ──────────────────────────────
    # 优先级：--output（完整路径） > --output-dir（目录 + 默认文件名） > ~/Downloads
    out = _resolve_output_path(
        output=args.output,
        output_dir=args.output_dir,
        aweme_id=aweme_id,
    )
    out.parent.mkdir(parents=True, exist_ok=True)

    # ─── Chrome 式下载：先存 .crdownload，原子 rename ──────────
    print(f"\n[*] 下载到 {out}")
    try:
        total, written = download(video_url, out, progress=not args.quiet)
    except Exception as e:
        print(f"\n[x] 下载失败: {e}", file=sys.stderr)
        leftover = out.with_name(out.name + '.crdownload')
        if leftover.exists():
            print(f"    临时文件保留供检查: {leftover}", file=sys.stderr)
        return 2
    size_mb = written / 1024 / 1024
    print(f"[+] 完成: {out}")
    print(f"    大小: {size_mb:.2f} MB ({written:,} bytes)")

    # ─── 写入 history ──────────────────────────
    if not args.no_history:
        record = {
            'aweme_id': aweme_id,
            'title': title,
            'method': succeeded_method or '',
            'source_url': args.share[:500],
            'parsed_url': video_url,
            'output_path': str(out),
            'size_bytes': str(written),
            'downloaded_at': datetime.now().isoformat(timespec='seconds'),
            'tikhub_cost_usd': '0.001' if succeeded_method == 'tikhub' else '0',
        }
        try:
            _append_history(args.history_file, record)
            print(f"[*] 已记录到 history: {args.history_file}")
        except OSError as e:
            print(f"[!] 写入 history 失败: {e}", file=sys.stderr)

    return 0


if __name__ == '__main__':
    sys.exit(main())
