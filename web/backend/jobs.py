"""后台任务：douyin 视频下载 + 页面 metadata 抓取。"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

import requests

_PARENT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PARENT))
import douyin_download  # noqa: E402

from . import cdp, database  # noqa: E402

# ─── 全局下载并发控制 ─────────────────────────────────────────────
# 限制同时进行中的视频下载任务数（跨「收藏同步」+「手动添加书签」两个入口）。
# 默认 2；可通过环境变量 DOUYIN_DOWNLOAD_CONCURRENCY 调整。
# - 太高：TikHub 限流更严，本地 IO 压力大，CPU 高
# - 太低：手动添加书签并发起来变慢
_DEFAULT_CONCURRENCY = 2
_MAX_CONCURRENCY = 16  # 安全上限，防止误调成很大值把服务卡死


def _build_download_semaphore() -> threading.BoundedSemaphore:
    """从环境变量读并发度，构建 BoundedSemaphore。

    用 BoundedSemaphore 而不是普通 Semaphore：后者不会检测「超额 release」，
    多 release 几次会让计数器超过上限，失去限流作用。
    """
    raw = os.environ.get("DOUYIN_DOWNLOAD_CONCURRENCY", str(_DEFAULT_CONCURRENCY)).strip()
    try:
        n = int(raw)
    except ValueError:
        n = _DEFAULT_CONCURRENCY
    n = max(1, min(_MAX_CONCURRENCY, n))
    return threading.BoundedSemaphore(n)


_download_semaphore: threading.BoundedSemaphore = _build_download_semaphore()


def get_download_concurrency() -> int:
    """返回当前全局下载并发上限（供 UI / 诊断 API 调用）。"""
    # 每次都从环境变量重读 + 钳制
    raw = os.environ.get("DOUYIN_DOWNLOAD_CONCURRENCY", str(_DEFAULT_CONCURRENCY)).strip()
    try:
        n = int(raw)
    except ValueError:
        n = _DEFAULT_CONCURRENCY
    return max(1, min(_MAX_CONCURRENCY, n))


def _wait_for_download_slot(stage: str, job_id: str, bookmark_id: int) -> None:
    """acquire 一个下载并发额度。打印“排队中”日志，避免长等看起来像卡住。"""
    n = get_download_concurrency()
    # 没获得 semaphore 就报告
    acquired = _download_semaphore.acquire(blocking=False)
    if acquired:
        return
    print(
        f"[download] {stage} job={job_id} bookmark={bookmark_id} 排队中 （并发上限 {n}），等信号量...",
        file=sys.stderr,
        flush=True,
    )
    waited = 0.0
    # 每 10 秒打一次心跳
    while not _download_semaphore.acquire(blocking=False):
        time.sleep(10.0)
        waited += 10.0
        print(
            f"[download] {stage} job={job_id} 仍在排队，已等 {waited:.0f}s （并发上限 {n}）",
            file=sys.stderr,
            flush=True,
        )


def _release_download_slot() -> None:
    """释放一个并发额度。BoundedSemaphore 在超额 release 时会抛 ValueError，
    我们吞掉以防重复 release（不应发生，但防御性）。
    """
    try:
        _download_semaphore.release()
    except ValueError:
        # 超额 release —— 可能由异常路径外的提前 return 引起，记个 warning
        import traceback

        print(
            f"[download] warning: _release_download_slot 超额 release\n{traceback.format_stack()[-2]}",
            file=__import__("sys").stderr,
            flush=True,
        )


# ─── v8: 状态变更 helper ─────────────────────────────────
# 统一收敛 update_job 调用点，确保:
#   1. running 第一次进入时写入 started_at（后续进度更新不覆盖）
#   2. done/failed 时写入 finished_at
#   3. 每次 status/progress 变更可选择写入一行 job_logs
def _transition(
    db_path: Path,
    job_id: str,
    *,
    status: str | None = None,
    log: str | None = None,
    log_level: str = "info",
    **fields,
) -> None:
    fields["updated_at"] = database.now()
    if status is not None:
        fields["status"] = status
        cur = database.get_job(db_path, job_id) or {}
        # started_at: 仅在 pending→running 这条跳变上设一次
        if status == "running" and not cur.get("started_at"):
            fields["started_at"] = database.now()
        # finished_at: done / failed 都设
        if status in ("done", "failed"):
            fields["finished_at"] = database.now()
            # 老 job 补 started_at = created_at，让 duration 至少能算
            if not cur.get("started_at") and cur.get("created_at"):
                fields["started_at"] = cur["created_at"]
    database.update_job(db_path, job_id, **fields)
    if log:
        database.append_job_log(db_path, job_id, log, level=log_level)


def _log(db_path: Path, job_id: str, message: str, level: str = "info") -> None:
    """追加一行 job 日志（不更新其他字段）。"""
    database.append_job_log(db_path, job_id, message, level=level)


def _download_with_callback(
    url: str,
    save_path: Path,
    callback: Callable[[int, int], None] | None = None,
) -> tuple[int, int]:
    save_path = Path(save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = save_path.with_name(save_path.name + ".crdownload")
    if temp_path.exists():
        temp_path.unlink()
    headers = {"User-Agent": douyin_download.UA}
    # timeout=(connect, read) — 抖音 CDN 有时 read 卡住，给 read 长一些
    with requests.get(url, headers=headers, stream=True, timeout=(15, 300)) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        written = 0
        chunk_size = 64 * 1024
        with open(temp_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=chunk_size):
                if chunk:
                    f.write(chunk)
                    written += len(chunk)
                    if callback and total:
                        callback(written, total)
    os.replace(temp_path, save_path)
    return total, written


# ─── 视频下载任务 ─────────────────────────────────────────────


def process_video_download(
    db_path: Path,
    download_dir: Path,
    job_id: str,
    bookmark_id: int,
    share: str,
    method: str,
    api_key: str | None,
) -> None:
    # 全局下载并发控制：跨「收藏同步」+「手动添加书签」两个入口。
    # 默认上限 2（环境变量 DOUYIN_DOWNLOAD_CONCURRENCY 可调）。
    _wait_for_download_slot("video_download", job_id, bookmark_id)
    try:
        # 全局 download_method 优先（用户改设置后立即生效）。
        # 原 method 参数仅作 fallback（理论上不会走到这里）。
        global_method = database.get_app_setting(db_path, "download_method", default="jiji262")
        if global_method in ("tikhub", "jiji262") and global_method != method:
            print(
                f"[jobs] job={job_id}: override method {method!r} → {global_method!r} (global setting)",
                flush=True,
            )
            method = global_method
        _transition(db_path, job_id, status="running", progress=5, log=f"开始下载（method={method}）")

        download_dir.mkdir(parents=True, exist_ok=True)

        # jiji262 走另一条路径：直接下载到临时目录，返回本地文件路径
        if method == "jiji262":
            return _process_video_download_jiji262(
                db_path,
                download_dir,
                job_id,
                bookmark_id,
                share,
            )

        if method == "tiktok_parser":
            video_url, aweme_id, title = douyin_download.parse_via_tiktok_parser(share)
        else:
            video_url, aweme_id, title = douyin_download.parse_via_tikhub(share, api_key=api_key)

        _transition(
            db_path,
            job_id,
            progress=30,
            payload=f'{{"aweme_id":"{aweme_id}"}}',
            log=f"解析成功，aweme_id={aweme_id}，title={title!r}",
        )

        # 解析成功后立即更新 title/aweme_id，即使下载失败也保留这些元数据
        existing = database.get_bookmark(db_path, bookmark_id)
        database.update_bookmark(
            db_path,
            bookmark_id,
            title=title or (existing or {}).get("title") or aweme_id,
            source_domain="douyin.com",
        )

        save_path = download_dir / f"{aweme_id}.mp4"

        last_pct = -1

        def on_progress(written: int, total: int) -> None:
            nonlocal last_pct
            pct = written * 100 // total if total else 0
            overall = 30 + int(pct * 0.7)
            if overall - last_pct >= 1:
                last_pct = overall
                database.update_job(db_path, job_id, progress=overall)

        total, written = _download_with_callback(video_url, save_path, on_progress)
        _log(db_path, job_id, f"下载完成：{written // 1024} KB / {total // 1024} KB → {save_path.name}")
        _finalize_download(
            db_path,
            download_dir,
            job_id,
            bookmark_id,
            save_path,
            written,
            title,
            aweme_id,
        )

    except Exception as e:
        # 错误信息
        #   error     — 顶层短消息（UI 列表里会显示到一行）
        #   full_error — 完整 traceback + 原始异常详情（UI 详情页 / API 查询用）
        tb = traceback.format_exc()
        short_err = f"{type(e).__name__}: {e}".splitlines()[0][:300] if str(e) else type(e).__name__
        full_err = f"{type(e).__name__}: {e}\n\n--- Traceback ---\n{tb}"
        # 如果是 jiji262 路径包过的异常，把原者输出拼到 full_err
        cur = e.__cause__ or e
        if isinstance(cur, RuntimeError) and "jiji262" in str(cur):
            full_err += f"\n\n--- 原始 jiji262 错误 ---\n{cur}"
        _transition(
            db_path,
            job_id,
            status="failed",
            error=short_err,
            full_error=full_err,
            log=f"异常：{type(e).__name__}: {e}",
            log_level="error",
        )
    finally:
        _release_download_slot()


def _process_video_download_jiji262(
    db_path: Path,
    download_dir: Path,
    job_id: str,
    bookmark_id: int,
    share: str,
) -> None:
    """用 jiji262/douyin-downloader 走 Playwright 补充路径。

    不同于 tikhub/tiktok_parser：拿到的是本地文件（mp4 或多张图）而不是 URL，
    跳过 _download_with_callback 阶段，直接进入 OSS 上传 + bookmark 更新。
    """
    import shutil
    import tempfile

    # 用一个临时目录装 jiji262 产物
    tmp = Path(tempfile.mkdtemp(prefix="jiji262_"))
    try:
        # 报进度：解析 + 下载 同时进行
        _transition(db_path, job_id, progress=10, log="调用 jiji262/douyin-downloader（首次需 git clone）...")

        # 逐行收集 jiji262 输出到 job_logs（让 UI 实时看到进度）
        def _jiji_log(level: str, msg: str) -> None:
            _log(db_path, job_id, msg, level=level)

        try:
            saved_paths, aweme_id, title, kind = douyin_download.parse_via_jiji262(
                share,
                output_dir=tmp,
                on_log=_jiji_log,
            )
        except Exception as e:
            # 包一层：明确提示下一步动作，并保留原始报错
            raise RuntimeError(
                f"jiji262 下载失败: {type(e).__name__}: {e}\n"
                f"提示：jiji262 需要登录的 cookies（运行 `python tools/cookie_fetcher.py`），"
                f"或在 config 里启用 browser_fallback"
            ) from e

        saved_paths = [Path(p) for p in saved_paths]
        if not saved_paths or not all(p.is_file() and p.stat().st_size > 0 for p in saved_paths):
            raise RuntimeError(f"jiji262 产出文件无效: {saved_paths}")

        # 立即更新 title / source_domain（不依赖 type，方便后续 详情面板 查看到）
        existing = database.get_bookmark(db_path, bookmark_id)
        database.update_bookmark(
            db_path,
            bookmark_id,
            title=title or (existing or {}).get("title") or aweme_id,
            source_domain="douyin.com",
        )

        if kind == "video":
            _finalize_jiji262_video(
                db_path,
                download_dir,
                job_id,
                bookmark_id,
                saved_paths[0],
                title,
                aweme_id,
            )
        else:
            _finalize_jiji262_gallery(
                db_path,
                download_dir,
                job_id,
                bookmark_id,
                saved_paths,
                title,
                aweme_id,
            )
    finally:
        # 清理临时目录
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass


def _finalize_jiji262_video(
    db_path: Path,
    download_dir: Path,
    job_id: str,
    bookmark_id: int,
    saved_path: Path,
    title: str,
    aweme_id: str,
) -> None:
    """jiji262 拿到 .mp4 后的最终化。"""
    import shutil

    # 移动到最终位置
    final_path = download_dir / f"{aweme_id}.mp4"
    final_path.parent.mkdir(parents=True, exist_ok=True)
    if final_path.exists():
        final_path.unlink()
    shutil.move(str(saved_path), str(final_path))
    written = final_path.stat().st_size

    _log(db_path, job_id, f"jiji262 下载完成：{written // 1024} KB → {final_path.name}")
    _transition(
        db_path, job_id, progress=70, payload=f'{{"aweme_id":"{aweme_id}"}}',
        log=f"jiji262 下载完成: {final_path.name}",
    )

    _finalize_download(
        db_path, download_dir, job_id, bookmark_id,
        final_path, written, title, aweme_id,
    )


def _finalize_jiji262_gallery(
    db_path: Path,
    download_dir: Path,
    job_id: str,
    bookmark_id: int,
    saved_paths: list[Path],
    title: str,
    aweme_id: str,
) -> None:
    """jiji262 拿到 N 张图片后的最终化：上传到 OSS，填 media_items + bookmark.type='gallery'。"""
    import json
    import shutil

    # 1. 移动到最终位置：download_dir/galleries/<aweme_id>/img_N.<ext>
    gallery_dir = download_dir / "galleries" / aweme_id
    gallery_dir.mkdir(parents=True, exist_ok=True)
    final_paths: list[Path] = []
    for i, src in enumerate(saved_paths, start=1):
        dst = gallery_dir / f"img_{i:02d}{src.suffix.lower()}"
        if dst.exists():
            dst.unlink()
        shutil.move(str(src), str(dst))
        final_paths.append(dst)

    _log(db_path, job_id, f"jiji262 下载完成：{len(final_paths)} 张图 → {gallery_dir.name}")
    _transition(
        db_path, job_id, progress=70, payload=f'{{"aweme_id":"{aweme_id}","media":"gallery","count":{len(final_paths)}}}',
        log=f"jiji262 下载完成: {len(final_paths)} 张图",
    )

    # 2. 切换 bookmark.type 为 gallery （原默认是 video）
    database.update_bookmark(db_path, bookmark_id, type='gallery')

    # 3. 上传所有图片到 OSS（用 galleries/<aweme_id>/img_N.ext 作为 key）
    from . import oss as _oss

    media_items: list[dict] = []
    primary_key: str | None = None
    primary_path: Path | None = None
    primary_size: int | None = None
    any_upload_ok = False

    for i, p in enumerate(final_paths, start=1):
        ext = p.suffix.lower()
        mime = {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".png": "image/png", ".webp": "image/webp",
        }.get(ext, "application/octet-stream")
        key = f"galleries/{aweme_id}/img_{i:02d}{ext}"
        try:
            oss_key = _oss.upload_to_oss(p, remote_key=key)
            if oss_key:
                any_upload_ok = True
                print(
                    f"[oss] gallery upload {p.name} → key={oss_key}",
                    file=sys.stderr, flush=True,
                )
        except Exception as _e:
            oss_key = None
            print(f"[oss] gallery upload error {p.name}: {_e}", file=sys.stderr, flush=True)
            _log(db_path, job_id, f"图片 {p.name} 上传失败：{_e}", level="warn")

        size = p.stat().st_size
        if i == 1:
            primary_key = oss_key
            primary_path = p
            primary_size = size
        else:
            # 第二张及以后：丢到 media_items
            media_items.append({
                "path": str(p),
                "size": size,
                "oss_url": oss_key,
                "mime": mime,
                "local_released": 0,
                "released_at": None,
            })

    # 4. 填回 bookmark —— 第一张走顶层字段，其余走 media_items JSON
    update_fields = {
        "title": title,
        "content_path": str(primary_path) if primary_path else None,
        "content_size": primary_size,
        "source_domain": "douyin.com",
        "oss_url": primary_key,
        "media_items": json.dumps(media_items, ensure_ascii=False) if media_items else None,
    }
    database.update_bookmark(db_path, bookmark_id, **update_fields)

    if any_upload_ok:
        _log(db_path, job_id, f"OSS 上传成功：{len(final_paths)} 张图全部入云")
        # 本地释放（与 video 保持一致）
        from .deps import release_local_after_oss_enabled

        if release_local_after_oss_enabled():
            try:
                for p in final_paths:
                    if p.is_file():
                        p.unlink()
                # gallery_dir 空了也可以删
                try:
                    gallery_dir.rmdir()
                except OSError:
                    pass
                # media_items 里所有 path 置空，标记已释放
                for item in media_items:
                    item["local_released"] = 1
                    item["released_at"] = database.now()
                    item["path"] = None
                database.update_bookmark(
                    db_path, bookmark_id,
                    content_path=None, content_size=None,
                    local_released=1, released_at=database.now(),
                    media_items=json.dumps(media_items, ensure_ascii=False) if media_items else None,
                )
                _log(db_path, job_id, "本地文件已释放（galleries/）", level="info")
            except Exception as _e:
                _log(db_path, job_id, f"本地释放失败：{_e}", level="warn")
        _transition(db_path, job_id, status="done", progress=100, log="图集下载完成")
    else:
        _transition(
            db_path, job_id, status="failed",
            error="所有图片上传到 OSS 都失败",
            log="图集全部上传失败", log_level="error",
        )


def _finalize_download(
    db_path: Path,
    download_dir: Path,
    job_id: str,
    bookmark_id: int,
    save_path: Path,
    written: int,
    title: str,
    aweme_id: str,
) -> None:
    """TikHub / jiji262 路径共享的最终化：OSS 上传 + bookmark 更新 + 本地释放 + done 状态。"""
    # 上传 OSS（返回的是 object key，不是预签名 URL）
    oss_url = None
    try:
        from . import oss as _oss

        oss_url = _oss.upload_to_oss(save_path, remote_key=f"videos/{aweme_id}.mp4")
        if oss_url:
            print(f"[oss] uploaded {save_path.name} → key={oss_url}", file=sys.stderr, flush=True)
            _log(db_path, job_id, f"OSS 上传成功：key={oss_url}")
    except Exception as _e:
        print(f"[oss] upload error: {_e}", file=sys.stderr, flush=True)
        _log(db_path, job_id, f"OSS 上传失败：{_e}", level="warn")

    # 先更新 bookmark（让 oss_url 落库后，才能安全地删除本地）
    existing = database.get_bookmark(db_path, bookmark_id)
    update_fields = {
        "title": title or existing.get("title") or aweme_id,
        "content_path": str(save_path),
        "content_size": written,
        "source_domain": "douyin.com",
        "oss_url": oss_url,
    }
    database.update_bookmark(db_path, bookmark_id, **update_fields)

    # OSS 上传成功 + 环境变量允许 → 删除本地文件，释放磁盘空间
    # 注意：失败时保留本地（兜底可重试）；OSS 未启用时不删（保留本地作为唯一副本）
    if oss_url:
        from .deps import release_local_after_oss_enabled

        if release_local_after_oss_enabled():
            try:
                if save_path.is_file():
                    released_size = save_path.stat().st_size
                    save_path.unlink()
                    database.update_bookmark(
                        db_path,
                        bookmark_id,
                        content_path=None,
                        content_size=None,
                        local_released=1,
                        released_at=database.now(),
                    )
                    print(
                        f"[release] 已删除本地 {save_path.name} ({released_size // 1024} KB) → OSS 已备份",
                        file=sys.stderr,
                        flush=True,
                    )
                    _log(
                        db_path,
                        job_id,
                        f"本地文件已释放 ({released_size // 1024} KB)，后续播放/ASR 走云端",
                        level="info",
                    )
                else:
                    print(
                        f"[release] 本地文件已不在磁盘，跳过 unlink: {save_path}",
                        file=sys.stderr,
                        flush=True,
                    )
            except Exception as _e:
                print(
                    f"[release] 删除本地失败 {save_path}: {type(_e).__name__}: {_e}",
                    file=sys.stderr,
                    flush=True,
                )
                _log(db_path, job_id, f"本地文件释放失败: {_e}", level="warn")

    _transition(db_path, job_id, status="done", progress=100, log="任务完成")


# ─── metadata 抓取任务（异步后台跑） ──────────────────────────


def process_metadata_fetch(
    db_path: Path,
    job_id: str,
    bookmark_id: int,
    url: str,
) -> None:
    try:
        _transition(db_path, job_id, status="running", progress=30, log=f"开始抓 metadata：{url}")
        meta = cdp.fetch_metadata(url)
        method = meta.get("method", "?") if isinstance(meta, dict) else "?"
        _log(db_path, job_id, f"抓取完成（method={method}），title={meta.get('title')!r}")
        _transition(db_path, job_id, progress=80)

        existing = database.get_bookmark(db_path, bookmark_id)
        if not existing:
            _transition(db_path, job_id, status="done", progress=100, log="bookmark 不存在，跳过写入")
            return

        update_fields = {
            "title": meta["title"] or existing.get("title") or url,
            "description": meta["description"],
            "image_url": meta["image"],
            "favicon_url": meta["favicon"],
            "source_domain": meta["source_domain"] or existing.get("source_domain"),
        }
        database.update_bookmark(db_path, bookmark_id, **update_fields)
        _transition(db_path, job_id, status="done", progress=100, log="metadata 抓取完成")
    except Exception as e:
        _transition(
            db_path,
            job_id,
            status="failed",
            error=f"{type(e).__name__}: {e}\n{traceback.format_exc()}",
            log=f"异常：{type(e).__name__}: {e}",
            log_level="error",
        )


# ─── ASR 转写任务（M3） ────────────────────────────────


def process_transcribe(
    db_path: Path,
    job_id: str,
    bookmark_id: int,
) -> None:
    tmp_path: Path | None = None
    try:
        _transition(db_path, job_id, status="running", progress=10, log="开始 ASR 转写")
        row = database.get_bookmark(db_path, bookmark_id)
        if not row:
            raise RuntimeError("bookmark 不存在")

        local_path, tmp_path = _resolve_local_for_transcribe(
            db_path,
            job_id,
            bookmark_id,
            row,
        )
        from . import asr as _asr

        if tmp_path:
            _log(db_path, job_id, f"使用 OSS 临时副本: {local_path.name}")
        else:
            _log(db_path, job_id, f"本地文件：{local_path}")
        _transition(db_path, job_id, progress=30)
        result = _asr.transcribe(local_path)
        _log(
            db_path,
            job_id,
            f"转写完成，provider={result.provider}，duration={result.duration}s，文本长度={len(result.text)}",
        )
        _transition(db_path, job_id, progress=90)
        database.upsert_transcript(
            db_path,
            bookmark_id,
            result.provider,
            result.text,
            language=result.language,
            segments=result.to_json(),
            duration=result.duration,
        )
        _transition(db_path, job_id, status="done", progress=100, log="ASR 完成")
    except Exception as e:
        try:
            database.update_bookmark(db_path, bookmark_id, transcript_status="failed")
        except Exception:
            pass
        _transition(
            db_path,
            job_id,
            status="failed",
            error=f"{type(e).__name__}: {e}\n{traceback.format_exc()}",
            log=f"异常：{type(e).__name__}: {e}",
            log_level="error",
        )
    finally:
        # 清理从 OSS 拉回的临时副本（本地原本就有的文件不删）
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception as _e:
                print(
                    f"[transcribe] cleanup temp failed: {tmp_path}: {_e}",
                    file=sys.stderr,
                    flush=True,
                )


def _resolve_local_for_transcribe(
    db_path: Path,
    job_id: str,
    bookmark_id: int,
    row: dict,
) -> tuple[Path, Path | None]:
    """为 ASR 转写解析本地文件路径。

    返回 (local_path, tmp_path_to_cleanup):
      - 本地文件存在：返回原路径，tmp_path=None
      - 本地已释放 / 文件丢失 但有 oss_url：从 OSS 下载到临时文件，返回临时路径 + tmp_path
      - 都没有：抛 RuntimeError
    """
    path_str = row.get("content_path")
    if path_str:
        local = Path(path_str)
        if local.is_file():
            return local, None

    # 本地缺失 / 已释放 → 从 OSS 兜底拉回
    oss_url = row.get("oss_url")
    if not oss_url:
        raise RuntimeError("本地文件不存在且无 OSS 备份")

    from . import oss as _oss

    remote_key = _oss.extract_remote_key(oss_url)
    if not remote_key:
        raise RuntimeError(f"无法从 oss_url 提取 remote key: {oss_url[:80]}")

    _log(db_path, job_id, f"本地文件已释放，从 OSS 拉临时副本 ({remote_key})")
    data = _oss.download_object(remote_key)
    if not data:
        raise RuntimeError(f"从 OSS 下载失败: {remote_key}")

    import tempfile

    fd, tmp_name = tempfile.mkstemp(suffix=".mp4", prefix=f"asr-{bookmark_id}-")
    os.close(fd)
    tmp = Path(tmp_name)
    with open(tmp, "wb") as f:
        f.write(data)
    return tmp, tmp


# ─── 收藏同步任务 (v10) ─────────────────────────────
# 实际上「同步任务」用的是 collection_sync_runs 表（不是 jobs 表），
# 所以这里只是薄壳——具体的增量同步逻辑在 collection.sync_collection 里。
# 保留这个函数是为了 /jobs 监控页能统一显示（虽然它不走 jobs 表）。


def process_collection_sync(
    db_path: Path,
    download_dir: Path,
    job_id: str,
    run_id: int,
    max_pages: int = 5,
    count_per_page: int = 20,
    api_key: str | None = None,
) -> None:
    """同步任务 worker（被 routers/collection.py 在后台线程启动）。

    注意：这个函数实际不会写 jobs 表——状态都写在 collection_sync_runs 里。
    jobs 里的 job_id 只是为了和监控页兼容（让前端有 job_id 可以看日志）。
    但 collection_sync 任务**通常不需要 jobs 链路**，所以 router 可以选择
    不传 job_id，此时该函数也不会创建 jobs 行。
    """
    try:
        from . import collection as _collection

        if job_id:
            database.update_job(db_path, job_id, status="running", started_at=database.now(), progress=10)
        _collection.sync_collection(
            db_path,
            download_dir,
            run_id,
            max_pages=max_pages,
            count_per_page=count_per_page,
            api_key=api_key,
        )
        if job_id:
            database.update_job(db_path, job_id, status="done", finished_at=database.now(), progress=100)
    except Exception as e:
        if job_id:
            database.update_job(
                db_path,
                job_id,
                status="failed",
                finished_at=database.now(),
                error=f"{type(e).__name__}: {e}",
            )
