"""测试 Qwen3-ASR provider（不跑真模型，只测工厂/路径校验/子进程结果解析）。"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import asr  # noqa: E402


@pytest.fixture()
def fake_venv(tmp_path):
    """造一个假 venv：Scripts/python.exe + transcribe.py。"""
    scripts = tmp_path / "qwen3-asr" / ".venv" / "Scripts"
    scripts.mkdir(parents=True)
    py = scripts / "python.exe"
    py.write_bytes(b"")
    (tmp_path / "qwen3-asr" / "transcribe.py").write_text("# fake\n", encoding="utf-8")
    return tmp_path / "qwen3-asr" / ".venv" / "Scripts" / "python.exe"


_TRACKED_KEYS = (
    "ASR_PROVIDER", "ASR_QWEN_PYTHON", "ASR_QWEN_SCRIPT",
    "ASR_QWEN_DEVICE", "ASR_QWEN_MODEL", "ASR_QWEN_TIMEOUT",
    "OPENAI_API_KEY", "DASHSCOPE_API_KEY",
)


@pytest.fixture(autouse=True)
def _restore_env():
    saved = {k: os.environ.pop(k) for k in _TRACKED_KEYS if k in os.environ}
    yield
    for k in _TRACKED_KEYS:
        os.environ.pop(k, None)   # 清掉测试期间新设置的
    for k, v in saved.items():    # 恢复原有的
        os.environ[k] = v


def test_factory_default_is_stub():
    assert asr.make_provider().name == "stub"


def test_qwen_missing_python_raises():
    os.environ["ASR_PROVIDER"] = "qwen"
    os.environ["ASR_QWEN_PYTHON"] = "Z:\\no\\such\\python.exe"
    with pytest.raises(RuntimeError) as ei:
        asr.make_provider()
    assert "ASR_QWEN_PYTHON" in str(ei.value) or "python" in str(ei.value).lower()


def test_qwen_provider_created(fake_venv):
    os.environ["ASR_PROVIDER"] = "qwen"
    os.environ["ASR_QWEN_PYTHON"] = str(fake_venv)
    p = asr.make_provider()
    assert p.name == "qwen"
    assert p.script.name == "transcribe.py"
    assert p.device == "cuda:0"


def test_qwen_transcribe_many_parses_json(fake_venv, tmp_path, monkeypatch):
    """用一个假 python 脚本冒充 qwen-asr：写出 json 结果，验证解析与清理。"""
    audio = tmp_path / "sample.mp3"
    audio.write_bytes(b"\x00" * 64)

    import json as _json

    # 真 transcribe.py 会被调用；这里换成 stub 脚本，模拟其 --json 输出行为
    stub = fake_venv.parent.parent / "transcribe.py"
    stub.write_text(
        "import json, sys, pathlib\n"
        "args = sys.argv[1:]\n"
        "outdir = pathlib.Path(args[args.index('--out-dir') + 1])\n"
        "for a in args[args.index('--out-dir') + 2:]:\n"
        "    p = pathlib.Path(a)\n"
        "    (outdir / (p.stem + '.json')).write_text(json.dumps({\n"
        "        'file': str(p), 'language': 'Chinese', 'text': ' 你好世界 ',\n"
        "        'duration_sec': 12.5,\n"
        "    }, ensure_ascii=False), encoding='utf-8')\n",
        encoding="utf-8",
    )
    # 假 python.exe 不可执行——把 provider 指向当前真 python、script 指向 stub
    os.environ["ASR_PROVIDER"] = "qwen"
    os.environ["ASR_QWEN_PYTHON"] = sys.executable
    os.environ["ASR_QWEN_SCRIPT"] = str(stub)

    prov = asr.make_provider()
    results = prov.transcribe_many([audio])
    assert len(results) == 1
    r = results[0]
    assert r.provider == "qwen"
    assert r.language == "Chinese"
    assert r.text == "你好世界"          # strip 过
    assert r.duration == pytest.approx(12.5)


def test_qwen_sniff_container(fake_venv, tmp_path):
    """容器嗅探：ftyp→mp4，EBML→mkv，ID3(mp3)/wav→None。"""
    os.environ["ASR_PROVIDER"] = "qwen"
    os.environ["ASR_QWEN_PYTHON"] = str(fake_venv)
    prov = asr.make_provider()

    def w(name: str, data: bytes) -> Path:
        p = tmp_path / name
        p.write_bytes(data)
        return p

    mp4 = w("a.mp4", b"\x00\x00\x00 ftypisom" + b"\x00" * 20)
    mkv = w("b.mkv", b"\x1a\x45\xdf\xa3" + b"\x00" * 20)
    mp3 = w("c.mp4", b"ID3\x04" + b"\x00" * 20)          # 伪装 .mp4 的 MP3
    wav = w("d.wav", b"RIFF" + b"\x00" * 20)
    assert prov._sniff_container(mp4) == "mp4"
    assert prov._sniff_container(mkv) == "mkv"
    assert prov._sniff_container(mp3) is None
    assert prov._sniff_container(wav) is None


def test_qwen_transcribe_file_missing(fake_venv):
    os.environ["ASR_PROVIDER"] = "qwen"
    os.environ["ASR_QWEN_PYTHON"] = str(fake_venv)
    prov = asr.make_provider()
    with pytest.raises(RuntimeError) as ei:
        prov.transcribe(Path("Z:\\no\\audio.mp3"))
    assert "不存在" in str(ei.value)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
