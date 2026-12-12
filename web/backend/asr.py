"""ASR 抽象层。

可插拔的语音识别 provider。当前内置：
- QwenASRProvider（本地 Qwen3-ASR，独立 venv 子进程）
- OpenAIWhisperProvider（openai >= 1.0）
- DashScopeParaformerProvider（阿里达摩院）
- StubProvider（返回空，方便开发）

环境变量：
- ASR_PROVIDER=qwen / stub / whisper / dashscope
- ASR_QWEN_PYTHON=C:\\Users\\textz\\qwen3-asr\\.venv\\Scripts\\python.exe（qwen 必填）
- ASR_QWEN_SCRIPT=C:\\Users\\textz\\qwen3-asr\\transcribe.py（可选，默认 python 同目录）
- ASR_QWEN_DEVICE=cuda:0 / cpu（qwen 可选）
- ASR_QWEN_MODEL=模型目录（qwen 可选，默认 transcribe.py 内置路径）
- ASR_QWEN_TIMEOUT=7200（qwen 可选，单次子进程超时秒数）
- OPENAI_API_KEY=sk-...
- DASHSCOPE_API_KEY=sk-...
- ASR_LANGUAGE=zh / en / auto (默认 auto)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass
class TranscriptSegment:
    start: float      # 秒
    end: float
    text: str


@dataclass
class TranscriptResult:
    provider: str
    language: str
    text: str
    segments: list[TranscriptSegment] = field(default_factory=list)
    duration: float = 0.0

    def to_json(self) -> str:
        import json
        return json.dumps(
            {
                "segments": [
                    {"start": s.start, "end": s.end, "text": s.text}
                    for s in self.segments
                ],
                "duration": self.duration,
            },
            ensure_ascii=False,
        )


class ASRProvider(Protocol):
    name: str

    def transcribe(self, audio_path: Path, language: str = "auto") -> TranscriptResult: ...


# ─── Stub（默认，方便无 key 开发） ──────────────────────

class StubProvider:
    name = "stub"

    def transcribe(self, audio_path: Path, language: str = "auto") -> TranscriptResult:
        return TranscriptResult(provider=self.name, language=language or "auto", text="")


# ─── OpenAI Whisper ─────────────────────────────────────

class OpenAIWhisperProvider:
    name = "whisper"

    def __init__(self, api_key: str, model: str = "whisper-1", base_url: str | None = None):
        try:
            from openai import OpenAI
        except ImportError as e:
            raise RuntimeError("请先安装 openai: pip install openai") from e
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model

    def transcribe(self, audio_path: Path, language: str = "auto") -> TranscriptResult:
        with open(audio_path, "rb") as f:
            kwargs = {"model": self.model, "file": f, "response_format": "verbose_json"}
            if language and language != "auto":
                kwargs["language"] = language
            resp = self.client.audio.transcriptions.create(**kwargs)
        text = getattr(resp, "text", "") or ""
        segments = []
        # verbose_json 时有 segments
        for seg in getattr(resp, "segments", []) or []:
            segments.append(TranscriptSegment(
                start=float(seg.get("start", 0)) if isinstance(seg, dict) else float(seg.start),
                end=float(seg.get("end", 0)) if isinstance(seg, dict) else float(seg.end),
                text=(seg.get("text", "") if isinstance(seg, dict) else seg.text).strip(),
            ))
        return TranscriptResult(
            provider=self.name, language=language or "auto",
            text=text, segments=segments, duration=0.0,
        )


# ─── 阿里 DashScope Paraformer ────────────────────────────

class DashScopeParaformerProvider:
    name = "dashscope"

    def __init__(self, api_key: str, model: str = "paraformer-v2"):
        try:
            import dashscope  # noqa: F401
            from dashscope.audio.asr import Recognition  # noqa: F401
        except ImportError as e:
            raise RuntimeError("请先安装 dashscope: pip install dashscope") from e
        import dashscope
        dashscope.api_key = api_key
        self.model = model

    def transcribe(self, audio_path: Path, language: str = "auto") -> TranscriptResult:
        from dashscope.audio.asr import Recognition, RecognitionCallback
        results: list[str] = []

        class CB(RecognitionCallback):
            def on_result(self, result):  # type: ignore
                sentences = getattr(result, "sentences", None) or []
                for s in sentences:
                    if s.get("text"):
                        results.append(s["text"])

        rec = Recognition(
            model=self.model,
            format="mp3",
            sample_rate=16000,
            language_hints=[language] if language and language != "auto" else ["zh", "en"],
            callback=CB(),
        )
        rec.call(str(audio_path))
        text = "".join(results).strip()
        return TranscriptResult(provider=self.name, language=language or "auto", text=text)


# ─── 本地 Qwen3-ASR（独立 venv 子进程） ────────────────────

class QwenASRProvider:
    """本地部署的 Qwen3-ASR（如 C:\\Users\\textz\\qwen3-asr）。

    通过子进程调用独立 venv 里的 transcribe.py（--json --quiet），
    解析同名 .json 结果。一次子进程可批量转写多个文件，模型只加载一次。

    解码兜底：qwen venv 的 librosa 只能靠 libsndfile 读音频（不支持 mp4/mkv 容器），
    本机又没有 ffmpeg。因此对 mp4/mkv 容器先用 venv 里的 PyAV 转成
    16kHz 单声道 WAV 再喂给模型；伪装 .mp4 的 MP3（ID3 头）libsndfile 1.2+ 可直接读。
    """

    name = "qwen"

    def __init__(
        self,
        python: str,
        script: str | None = None,
        device: str = "cuda:0",
        model: str | None = None,
        timeout: float = 7200.0,
    ):
        self.python = Path(python)
        if script:
            self.script = Path(script)
        else:
            # 默认 venv 根目录（.../qwen3-asr/.venv/Scripts/python.exe → .../qwen3-asr/transcribe.py）
            self.script = self.python.parent.parent.parent / "transcribe.py"
        self.device = device
        self.model = model
        self.timeout = timeout
        if not self.python.is_file():
            raise RuntimeError(f"ASR_PROVIDER=qwen 但找不到 venv python: {self.python}")
        if not self.script.is_file():
            raise RuntimeError(f"ASR_PROVIDER=qwen 但找不到 transcribe.py: {self.script}")

    def transcribe(self, audio_path: Path, language: str = "auto") -> TranscriptResult:
        return self.transcribe_many([audio_path], language=language)[0]

    @staticmethod
    def _sniff_container(p: Path) -> str | None:
        """嗅探容器类型；返回 'mp4' / 'mkv' / None（None = libsndfile 大概率能读）。"""
        try:
            with open(p, "rb") as f:
                head = f.read(12)
        except OSError:
            return None
        if len(head) >= 8 and head[4:8] == b"ftyp":          # mp4 / m4a / mov
            return "mp4"
        if head[:4] == b"\x1a\x45\xdf\xa3":                   # mkv / webm
            return "mkv"
        return None

    #: 由 venv python 执行的转码脚本：av 解码 → 16kHz 单声道 PCM16 WAV
    _CONVERT_CODE = """
import sys
import numpy as np
import av
import soundfile as sf

src, dst = sys.argv[1], sys.argv[2]
c = av.open(src)
astream = next((s for s in c.streams if s.type == "audio"), None)
if astream is None:
    raise SystemExit("NO_AUDIO_STREAM")
res = av.AudioResampler(format="s16", layout="mono", rate=16000)
chunks = []
for packet in c.demux(astream):
    for frame in packet.decode():
        for rf in res.resample(frame):
            chunks.append(rf.to_ndarray().reshape(-1))
c.close()
audio = np.concatenate(chunks).astype(np.float32) / 32768.0
sf.write(dst, audio, 16000, subtype="PCM_16")
"""

    def _convert_to_wav(self, src: Path, work_dir: Path) -> Path:
        """用 venv 里的 PyAV 把 mp4/mkv 解码成 16kHz 单声道 WAV。"""
        work_dir.mkdir(parents=True, exist_ok=True)
        dst = work_dir / f"{src.stem}-{hash(str(src)) & 0xFFFFFF:x}.wav"
        try:
            proc = subprocess.run(
                [str(self.python), "-c", self._CONVERT_CODE, str(src), str(dst)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=min(self.timeout, 1800),
            )
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(f"音频解码超时: {src.name}") from e
        if proc.returncode != 0 or not dst.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()
            if "NO_AUDIO_STREAM" in detail:
                raise RuntimeError(f"视频没有音轨，无法转写: {src.name}")
            raise RuntimeError(f"音频解码失败 ({src.name}): {detail[-300:]}")
        return dst

    def transcribe_many(self, paths: list[Path], language: str = "auto") -> list[TranscriptResult]:
        """批量转写：单次子进程加载一次模型，逐个文件推理。"""
        paths = [Path(p) for p in paths]
        for p in paths:
            if not p.is_file():
                raise RuntimeError(f"音频文件不存在: {p}")

        with tempfile.TemporaryDirectory(prefix="asr-qwen-") as td:
            out_dir = Path(td) / "out"
            work_dir = Path(td) / "work"
            out_dir.mkdir()

            # mp4/mkv 容器先转 WAV（libsndfile 读不了），其余直接喂
            model_inputs: list[tuple[Path, Path]] = []   # (原始文件, 喂给模型的文件)
            for p in paths:
                if self._sniff_container(p):
                    model_inputs.append((p, self._convert_to_wav(p, work_dir)))
                else:
                    model_inputs.append((p, p))

            cmd = [
                str(self.python), str(self.script),
                "--device", self.device,
                "--quiet", "--json",
                "--out-dir", str(out_dir),
            ]
            if self.model:
                cmd += ["--model", self.model]
            if language and language != "auto":
                cmd += ["--language", language]
            cmd += [str(m) for _, m in model_inputs]

            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout,
                )
            except subprocess.TimeoutExpired as e:
                raise RuntimeError(f"qwen-asr 子进程超时（>{self.timeout}s）: {e}") from e

            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-10:]
                raise RuntimeError(
                    f"qwen-asr 转写失败 (exit={proc.returncode}):\n" + "\n".join(tail)
                )

            # 解析 out_dir 下所有 .json：按 json 里的 "file" 字段映射回原始文件
            by_file: dict[str, dict] = {}
            for jf in out_dir.glob("*.json"):
                try:
                    d = json.loads(jf.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if d.get("file"):
                    by_file[Path(d["file"]).resolve().as_posix().lower()] = d

            results: list[TranscriptResult] = []
            for orig, model_path in model_inputs:
                d = by_file.get(model_path.resolve().as_posix().lower())
                if not d:
                    tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
                    detail = f"\n" + "\n".join(tail) if tail else ""
                    raise RuntimeError(f"qwen-asr 未输出 {orig.name} 的结果{detail}")
                results.append(TranscriptResult(
                    provider=self.name,
                    language=d.get("language") or (language or "auto"),
                    text=(d.get("text") or "").strip(),
                    duration=float(d.get("duration_sec") or 0.0),
                ))
        return results


# ─── 工厂 ────────────────────────────────────────────────

def make_provider() -> ASRProvider:
    name = os.environ.get("ASR_PROVIDER", "stub").lower()
    if name == "qwen":
        python = os.environ.get(
            "ASR_QWEN_PYTHON", r"C:\Users\textz\qwen3-asr\.venv\Scripts\python.exe"
        )
        return QwenASRProvider(
            python=python,
            script=os.environ.get("ASR_QWEN_SCRIPT"),
            device=os.environ.get("ASR_QWEN_DEVICE", "cuda:0"),
            model=os.environ.get("ASR_QWEN_MODEL"),
            timeout=float(os.environ.get("ASR_QWEN_TIMEOUT", "7200")),
        )
    if name == "whisper":
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("ASR_PROVIDER=whisper 但缺少 OPENAI_API_KEY")
        base = os.environ.get("OPENAI_BASE_URL")
        model = os.environ.get("WHISPER_MODEL", "whisper-1")
        return OpenAIWhisperProvider(api_key=key, model=model, base_url=base)
    if name == "dashscope":
        key = os.environ.get("DASHSCOPE_API_KEY")
        if not key:
            raise RuntimeError("ASR_PROVIDER=dashscope 但缺少 DASHSCOPE_API_KEY")
        model = os.environ.get("DASHSCOPE_MODEL", "paraformer-v2")
        return DashScopeParaformerProvider(api_key=key, model=model)
    return StubProvider()


def transcribe(audio_path: Path, language: str = "auto") -> TranscriptResult:
    return make_provider().transcribe(audio_path, language=language)
