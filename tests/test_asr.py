"""测试 ASR 抽象（无需真实云服务）。"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

# 清空 ASR env，确保 Stub 走默认路径
for k in ("ASR_PROVIDER", "OPENAI_API_KEY", "DASHSCOPE_API_KEY"):
    os.environ.pop(k, None)

from backend import asr  # noqa: E402


def test_stub_returns_empty():
    # Windows 没有 /tmp，用系统临时目录（跨平台）
    fd, tmp_name = tempfile.mkstemp(suffix=".mp3", prefix="_test_audio_")
    os.close(fd)
    audio = Path(tmp_name)
    audio.write_bytes(b"\x00" * 64)
    try:
        r = asr.transcribe(audio, language="zh")
        assert r.provider == "stub"
        assert r.text == ""
        assert r.language == "zh"
    finally:
        audio.unlink(missing_ok=True)


def test_factory_default_is_stub():
    import importlib
    importlib.reload(asr)
    p = asr.make_provider()
    assert p.name == "stub"


def test_whisper_no_key_raises():
    os.environ["ASR_PROVIDER"] = "whisper"
    import importlib
    importlib.reload(asr)
    try:
        asr.make_provider()
        raise AssertionError("should have raised")
    except RuntimeError as e:
        assert "OPENAI_API_KEY" in str(e)


def test_dashscope_no_key_raises():
    os.environ["ASR_PROVIDER"] = "dashscope"
    import importlib
    importlib.reload(asr)
    try:
        asr.make_provider()
        raise AssertionError("should have raised")
    except RuntimeError as e:
        assert "DASHSCOPE_API_KEY" in str(e)


if __name__ == "__main__":
    test_stub_returns_empty()
    test_factory_default_is_stub()
    test_whisper_no_key_raises()
    test_dashscope_no_key_raises()
    print("✓ test_asr all passed")
