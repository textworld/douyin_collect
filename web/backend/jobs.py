"""后台任务：douyin 视频下载 + 页面 metadata 抓取。
"""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path
from typing import Callable

import requests

_PARENT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PARENT))
import douyin_download  # noqa: E402

from . import cdp, database  # noqa: E402


# ─── v8: 状态变更 helper ─────────────────────────────────
# 统一收敛 update_job 调用点，确保:
#   1. running 第一次进入时写入 started_at（后续进度更新不覆盖）
#   2. done/failed 时写入 finished_at
#   3. 每次 status/progress 变更可选择写入一行 job_logs
def _transition(db_path: Path, job_id: str, *, status: str | None = None,
                log: str | None = None, log_level: str = "info",
                **fields) -> None:
    fields["updated_at"] = database.now()
    if status is not None:
        fields["status"] = status
        cur = database.get_job(db_path, job_id) or {}
        prev_status = cur.get("status")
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
    try:
        _transition(db_path, job_id, status="running", progress=5,
                    log=f"开始下载（method={method}）")
        if method == "tiktok_parser":
            video_url, aweme_id, title = douyin_download.parse_via_tiktok_parser(share)
        else:
            video_url, aweme_id, title = douyin_download.parse_via_tikhub(
                share, api_key=api_key
            )

        _transition(db_path, job_id, progress=30,
                    payload=f'{{"aweme_id":"{aweme_id}"}}',
                    log=f"解析成功，aweme_id={aweme_id}，title={title!r}")

        # 解析成功后立即更新 title/aweme_id，即使下载失败也保留这些元数据
        existing = database.get_bookmark(db_path, bookmark_id)
        database.update_bookmark(
            db_path, bookmark_id,
            title=title or (existing or {}).get("title") or aweme_id,
            source_domain="douyin.com",
        )

        download_dir.mkdir(parents=True, exist_ok=True)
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

        # 上传 OSS
        oss_url = None
        try:
            from . import oss as _oss
            oss_url = _oss.upload_to_oss(save_path, remote_key=f"videos/{aweme_id}.mp4")
            if oss_url:
                print(f"[oss] uploaded {save_path.name} → {oss_url}", file=sys.stderr, flush=True)
                _log(db_path, job_id, f"OSS 上传成功：{oss_url}")
        except Exception as _e:
            print(f"[oss] upload error: {_e}", file=sys.stderr, flush=True)
            _log(db_path, job_id, f"OSS 上传失败：{_e}", level="warn")

        # 先更新 bookmark（避免与 job done 状态的竞态）
        existing = database.get_bookmark(db_path, bookmark_id)
        update_fields = {
            "title": title or existing.get("title") or aweme_id,
            "content_path": str(save_path),
            "content_size": written,
            "source_domain": "douyin.com",
            "oss_url": oss_url,
        }
        database.update_bookmark(db_path, bookmark_id, **update_fields)

        _transition(db_path, job_id, status="done", progress=100,
                    log="任务完成")

    except Exception as e:
        _transition(db_path, job_id, status="failed",
                    error=f"{type(e).__name__}: {e}\n{traceback.format_exc()}",
                    log=f"异常：{type(e).__name__}: {e}",
                    log_level="error")


# ─── metadata 抓取任务（异步后台跑） ──────────────────────────

def process_metadata_fetch(
    db_path: Path,
    job_id: str,
    bookmark_id: int,
    url: str,
) -> None:
    try:
        _transition(db_path, job_id, status="running", progress=30,
                    log=f"开始抓 metadata：{url}")
        meta = cdp.fetch_metadata(url)
        method = meta.get("method", "?") if isinstance(meta, dict) else "?"
        _log(db_path, job_id, f"抓取完成（method={method}），title={meta.get('title')!r}")
        _transition(db_path, job_id, progress=80)

        existing = database.get_bookmark(db_path, bookmark_id)
        if not existing:
            _transition(db_path, job_id, status="done", progress=100,
                        log="bookmark 不存在，跳过写入")
            return

        update_fields = {
            "title": meta["title"] or existing.get("title") or url,
            "description": meta["description"],
            "image_url": meta["image"],
            "favicon_url": meta["favicon"],
            "source_domain": meta["source_domain"] or existing.get("source_domain"),
        }
        database.update_bookmark(db_path, bookmark_id, **update_fields)
        _transition(db_path, job_id, status="done", progress=100,
                    log="metadata 抓取完成")
    except Exception as e:
        _transition(db_path, job_id, status="failed",
                    error=f"{type(e).__name__}: {e}\n{traceback.format_exc()}",
                    log=f"异常：{type(e).__name__}: {e}",
                    log_level="error")


# ─── ASR 转写任务（M3） ────────────────────────────────

def process_transcribe(
    db_path: Path,
    job_id: str,
    bookmark_id: int,
) -> None:
    try:
        _transition(db_path, job_id, status="running", progress=10,
                    log="开始 ASR 转写")
        row = database.get_bookmark(db_path, bookmark_id)
        if not row or not row.get("content_path"):
            raise RuntimeError("bookmark 或 content_path 不存在")
        from . import asr as _asr
        _log(db_path, job_id, f"本地文件：{row['content_path']}")
        _transition(db_path, job_id, progress=30)
        result = _asr.transcribe(Path(row["content_path"]))
        _log(db_path, job_id, f"转写完成，provider={result.provider}，duration={result.duration}s，"
                              f"文本长度={len(result.text)}")
        _transition(db_path, job_id, progress=90)
        database.upsert_transcript(
            db_path, bookmark_id, result.provider, result.text,
            language=result.language, segments=result.to_json(),
            duration=result.duration,
        )
        _transition(db_path, job_id, status="done", progress=100,
                    log="ASR 完成")
    except Exception as e:
        try:
            database.update_bookmark(db_path, bookmark_id, transcript_status="failed")
        except Exception:
            pass
        _transition(db_path, job_id, status="failed",
                    error=f"{type(e).__name__}: {e}\n{traceback.format_exc()}",
                    log=f"异常：{type(e).__name__}: {e}",
                    log_level="error")
