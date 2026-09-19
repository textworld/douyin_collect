"""ASR 抽象层。

可插拔的语音识别 provider。当前内置：
- OpenAIWhisperProvider（openai >= 1.0）
- DashScopeParaformerProvider（阿里达摩院）
- StubProvider（返回空，方便开发）

环境变量：
- ASR_PROVIDER=stub / whisper / dashscope
- OPENAI_API_KEY=sk-...
- DASHSCOPE_API_KEY=sk-...
- ASR_LANGUAGE=zh / en / auto (默认 auto)
"""

from __future__ import annotations

import os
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


# ─── 工厂 ────────────────────────────────────────────────

def make_provider() -> ASRProvider:
    name = os.environ.get("ASR_PROVIDER", "stub").lower()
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
