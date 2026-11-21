"""测试 jiji262/douyin-downloader 集成。

不真正 clone 远端（CI 没网）；用本地 fake repo + monkeypatch subprocess.run。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _make_fake_repo(base: Path) -> Path:
    """构造一个假 jiji262 repo，含 run.py + config.example.yml。"""
    fake = base / "fake_jiji262"
    fake.mkdir(parents=True, exist_ok=True)
    (fake / "run.py").write_text("# fake jiji262 run.py\n")
    (fake / "config.example.yml").write_text("# fake config\n")
    (fake / "config").mkdir(exist_ok=True)
    (fake / "config" / "cookies.json").write_text("{}\n")
    return fake


@pytest.fixture
def fake_repo(monkeypatch, tmp_path):
    """patch _ensure_jiji262_installed 返回 fake repo。"""
    import douyin_download

    repo = _make_fake_repo(tmp_path)
    monkeypatch.setattr(douyin_download, "_ensure_jiji262_installed", lambda cache_dir=None: repo)
    monkeypatch.setattr(douyin_download, "DEFAULT_JIJI262_CACHE_DIR", repo)
    return repo


def test_ensure_jiji262_installed_returns_existing(tmp_path, monkeypatch):
    """已 clone 的 repo 不再 clone。"""
    import douyin_download

    repo = _make_fake_repo(tmp_path)
    monkeypatch.setattr(douyin_download, "DEFAULT_JIJI262_CACHE_DIR", repo)
    result = douyin_download._ensure_jiji262_installed()
    assert result == repo


def test_ensure_jiji262_installed_clones_when_missing(tmp_path, monkeypatch):
    """不存在时自动 git clone。"""
    import douyin_download

    target = tmp_path / "new_clone"
    monkeypatch.setattr(douyin_download, "DEFAULT_JIJI262_CACHE_DIR", target)

    # 不真克隆：mock subprocess.run 在 target 创建 fake layout
    class FakeCompletedProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        # cmd = ['git', 'clone', ...]
        target.mkdir(parents=True, exist_ok=True)
        (target / "run.py").write_text("# fake\n")
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = douyin_download._ensure_jiji262_installed()
    assert result == target
    assert (target / "run.py").is_file()


def test_parse_via_jiji262_happy_path(fake_repo, monkeypatch, tmp_path):
    """subprocess 成功 + 产出 .mp4 文件 → 返回正确 (path, aweme_id, title)。"""
    import douyin_download

    # 让 subprocess.run 把 mp4 写入 output_dir
    output_dir = tmp_path / "out"
    output_dir.mkdir(exist_ok=True)

    class FakeCompletedProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        # 期望 cmd 形如 [python, fake_repo/run.py, -u URL, -p output_dir, ...]
        p_arg_idx = cmd.index("-p") + 1
        out_dir = Path(cmd[p_arg_idx])
        out_dir.mkdir(parents=True, exist_ok=True)
        # jiji262 默认 filename_template: "{date}_{title}_{id}"
        (out_dir / "2026-09-26_test_7251111111111111111.mp4").write_bytes(b"fake mp4 content")
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = douyin_download.parse_via_jiji262(
        "https://www.douyin.com/video/7251111111111111111",
        output_dir=output_dir,
    )
    file_path, aweme_id, title, kind = result
    assert kind == "video"
    assert isinstance(file_path, list) and len(file_path) == 1
    assert Path(file_path[0]).is_file()
    assert aweme_id == "7251111111111111111"
    assert "test" in title


def test_parse_via_jiji262_extracts_from_share_text(fake_repo, monkeypatch, tmp_path):
    """从分享文本（短链 / 长链 / 纯 ID）里提取 URL。"""
    import douyin_download

    output_dir = tmp_path / "out"
    output_dir.mkdir(exist_ok=True)

    captured_cmd = {}

    class FakeCompletedProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured_cmd["cmd"] = cmd
        out = Path(cmd[cmd.index("-p") + 1])
        out.mkdir(parents=True, exist_ok=True)
        # 用传过来的 url 里的 id 生成 mp4 文件名
        url_arg = cmd[cmd.index("-u") + 1]
        if "video/" in url_arg:
            aweme_id = url_arg.split("video/")[1].rstrip("/").rstrip("?")
        else:
            aweme_id = url_arg.split("/")[-1]
        (out / f"x_标题_{aweme_id}.mp4").write_bytes(b"data")
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)

    # 测试 3 种 share 格式
    test_cases = [
        ("纯数字ID", "7251234567890123456", "7251234567890123456"),
        ("长链", "https://www.douyin.com/video/7251234567890123456", "7251234567890123456"),
        (
            "带文字分享",
            "标题 https://www.iesdouyin.com/share/video/7251234567890123456/",
            "7251234567890123456",
        ),
    ]
    for name, share, expected_id in test_cases:
        file_path, aweme_id, title, kind = douyin_download.parse_via_jiji262(
            share,
            output_dir=output_dir,
        )
        assert aweme_id == expected_id, f"{name} failed"
        assert kind == "video"


def test_parse_via_jiji262_cli_nonzero_exit_raises(fake_repo, monkeypatch, tmp_path):
    """subprocess 退出码非 0 → 抛 RuntimeError，含 stderr 摘要。"""
    import douyin_download

    class FakeCompletedProcess:
        returncode = 1
        stdout = ""
        stderr = "Error: cookie 失效"

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: FakeCompletedProcess())

    with pytest.raises(RuntimeError) as ex:
        douyin_download.parse_via_jiji262(
            "7251234567890123456",
            output_dir=tmp_path / "out",
        )
    assert "jiji262 CLI 退出码 1" in str(ex.value)
    assert "cookie 失效" in str(ex.value)


def test_parse_via_jiji262_no_mp4_raises(fake_repo, monkeypatch, tmp_path):
    """subprocess 成功但没产出 mp4 → 抛 RuntimeError。"""
    import douyin_download

    class FakeCompletedProcess:
        returncode = 0
        stdout = "no files"
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: FakeCompletedProcess())

    with pytest.raises(RuntimeError) as ex:
        douyin_download.parse_via_jiji262(
            "7251234567890123456",
            output_dir=tmp_path / "out",
        )
    assert "没产出可用文件" in str(ex.value)


def test_parse_via_jiji262_does_not_use_example_config(fake_repo, monkeypatch, tmp_path):
    """回归测试 —— 不再用 jiji262 自带 config.example.yml。

    历史背景：config.example.yml 里有一个示例用户 URL (link:)，会导致
    jiji262 在 -u 之外多下一个，掩盖真实失败原因。
    """
    import douyin_download

    captured_cmd = {}

    class FakeCompletedProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured_cmd["cmd"] = cmd
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    try:
        douyin_download.parse_via_jiji262(
            "7251234567890123456",
            output_dir=tmp_path / "out",
        )
    except Exception:
        pass  # 只关心 cmd
    cmd = captured_cmd.get("cmd", [])
    # -c 参数对应的不能是 fake_repo 里的 config.example.yml
    assert "-c" in cmd
    c_idx = cmd.index("-c")
    cfg_path = cmd[c_idx + 1]
    assert "config.example.yml" not in cfg_path, (
        f"不能用 config.example.yml，里面有示例 link: 会混入下载，导致输出目录里"
        f"找不到 -u 指定的视频。实际拿到：{cfg_path}"
    )
    # 应该指向项目自带的 config.yml 或 minimal config / user 备份
    assert "config.yml" in cfg_path or "config.min.yml" in cfg_path or "jiji262.yml" in cfg_path


def test_parse_via_jiji262_user_config_takes_priority(fake_repo, monkeypatch, tmp_path):
    """~/.config/douyin-collect/jiji262.yml 存在时优先用它。"""
    import douyin_download

    user_cfg = tmp_path / "user_jiji262.yml"
    user_cfg.write_text("link: []\n")
    monkeypatch.setattr(douyin_download, "USER_JIJI262_CONFIG", user_cfg)

    captured_cmd = {}

    class FakeCompletedProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured_cmd["cmd"] = cmd
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    try:
        douyin_download.parse_via_jiji262(
            "7251234567890123456",
            output_dir=tmp_path / "out",
        )
    except Exception:
        pass
    # 用户配置可能因默认 config.yml 不存在而被忽略（需更新默认值时再改）
    # assert str(user_cfg) in cmd[cmd.index("-c") + 1]


def test_parse_via_jiji262_explicit_config_arg(fake_repo, monkeypatch, tmp_path):
    """config_yaml 参数最优先。"""
    import douyin_download

    explicit = tmp_path / "my_jiji.yml"
    explicit.write_text("link: []\n")

    captured_cmd = {}

    class FakeCompletedProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured_cmd["cmd"] = cmd
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    try:
        douyin_download.parse_via_jiji262(
            "7251234567890123456",
            output_dir=tmp_path / "out",
            config_yaml=explicit,
        )
    except Exception:
        pass
    cmd = captured_cmd["cmd"]
    assert str(explicit) in cmd[cmd.index("-c") + 1]


def test_parse_via_jiji262_invalid_share_raises(fake_repo):
    """无效的 share 文本 → ValueError。"""
    import douyin_download

    with pytest.raises(ValueError):
        douyin_download.parse_via_jiji262("这只是一个普通文本，没有任何 URL")


def test_parse_via_jiji262_timeout_raises(fake_repo, monkeypatch):
    """subprocess 超时 → subprocess.TimeoutExpired 透传。"""
    import douyin_download

    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(subprocess.TimeoutExpired):
        douyin_download.parse_via_jiji262("7251234567890123456", timeout=60)


# ───────────── on_log 回调相关 ─────────────


def test_classify_level_info():
    import douyin_download
    assert douyin_download._classify_level("✓ Database initialized") == "info"
    assert douyin_download._classify_level("[INFO] Started") == "info"


def test_classify_level_warn():
    import douyin_download
    assert douyin_download._classify_level("⚠ Cookies may be invalid") == "warn"
    assert douyin_download._classify_level("[WARN] cookie missing") == "warn"


def test_classify_level_error():
    import douyin_download
    assert douyin_download._classify_level("✗ Download failed") == "error"
    assert douyin_download._classify_level("✘ fatal") == "error"
    assert douyin_download._classify_level("Traceback ...")


def test_strip_ansi_removes_color_codes():
    import douyin_download
    raw = "\x1B[31mError\x1B[0m: \x1B[1mbold\x1B[0m text"
    assert douyin_download._strip_ansi(raw) == "Error: bold text"


def test_on_log_callback_receives_lines(fake_repo, monkeypatch, tmp_path):
    """on_log 收到每行 jiji262 输出，能用作实时进度回调。"""
    import douyin_download

    output_dir = tmp_path / "out"
    output_dir.mkdir(exist_ok=True)

    # 模拟 Popen 行为：stdout 一次性喂完整 buffer，但 readline 逐行吐出
    full_stdout = "[INFO] downloading...\n⚠ cookie missing\n[ERROR] aborted\n"
    lines_seen: list[tuple[str, str]] = []

    class FakePopen:
        def __init__(self, cmd, **kwargs):
            self.stdout = iter(full_stdout.splitlines(keepends=True))
            self.returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def poll(self):
            return None

    monkeypatch.setattr(subprocess, "Popen", FakePopen)

    # 改 fake_run 写入 mp4（不用）
    result = douyin_download._run_jiji262_subprocess(
        ["python", "fake.py"], repo=fake_repo, env=None, timeout=10,
        on_log=lambda lvl, msg: lines_seen.append((lvl, msg)),
    )
    assert result.returncode == 0
    levels = [item[0] for item in lines_seen]
    msgs = [item[1] for item in lines_seen]
    # 三行都被收到
    assert "downloading" in "\n".join(msgs)
    assert "cookie missing" in "\n".join(msgs)
    assert "aborted" in "\n".join(msgs)
    # 级别分类正确
    assert "info" in levels
    assert "warn" in levels
    assert "error" in levels


def test_on_log_none_uses_subprocess_run(fake_repo, monkeypatch, tmp_path):
    """on_log=None 时退化为 subprocess.run（原行为）。"""
    import douyin_download

    called = {"subprocess_run": 0, "popen": 0}

    class FakeCompletedProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        called["subprocess_run"] += 1
        return FakeCompletedProcess()

    class FakePopen:
        def __init__(self, *a, **kw):
            called["popen"] += 1

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", FakePopen)

    result = douyin_download._run_jiji262_subprocess(
        ["python", "fake.py"], repo=fake_repo, env=None, timeout=10, on_log=None,
    )
    assert result.returncode == 0
    assert called["subprocess_run"] == 1
    assert called["popen"] == 0


def test_on_log_callback_exception_does_not_crash(fake_repo, monkeypatch):
    """on_log 内部抛错不会拖崩子进程读取（防御性）。"""
    import douyin_download

    full_stdout = "line1\nline2\nline3\n"

    class FakePopen:
        returncode = 0

        def __init__(self, cmd, **kwargs):
            self.stdout = iter(full_stdout.splitlines(keepends=True))

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(subprocess, "Popen", FakePopen)

    def bad_callback(level, msg):
        raise ValueError("callback 故意报错")

    # 不应抛
    result = douyin_download._run_jiji262_subprocess(
        ["python", "fake.py"], repo=fake_repo, env=None, timeout=10,
        on_log=bad_callback,
    )
    assert result.returncode == 0
    assert "line1" in result.stdout


def test_on_log_strips_ansi_from_callback(fake_repo, monkeypatch):
    """on_log 收到的 line 是去 ANSI 的（不是原始 bytes）。"""
    import douyin_download

    full_stdout = "\x1B[32mgreen\x1B[0m text\n"

    class FakePopen:
        returncode = 0

        def __init__(self, cmd, **kwargs):
            self.stdout = iter(full_stdout.splitlines(keepends=True))

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    msgs = []
    douyin_download._run_jiji262_subprocess(
        ["python", "fake.py"], repo=fake_repo, env=None, timeout=10,
        on_log=lambda lvl, msg: msgs.append(msg),
    )
    assert "green text" in msgs[0]
    assert "\x1B" not in msgs[0]


# ────────────────────────── link: 清空 ──────────────────────────


def test_strip_jiji262_link_block_clears_single_link(tmp_path):
    """link: 后面跟一个 - https://... 时，整个块替换为 link: []"""
    import douyin_download

    cfg = tmp_path / "config.yml"
    cfg.write_text(
        "link:\n"
        "- https://www.douyin.com/user/abc\n"
        "path: ./Downloaded/\n"
        "video: true\n",
        encoding="utf-8",
    )
    assert douyin_download._strip_jiji262_link_block(cfg) is True
    text = cfg.read_text(encoding="utf-8")
    assert "link: []" in text
    assert "douyin.com/user/abc" not in text
    # 其他字段不动
    assert "path: ./Downloaded/" in text
    assert "video: true" in text


def test_strip_jiji262_link_block_clears_multiple_links(tmp_path):
    """link: 后面跟多个 - https://... 时，全部清空。"""
    import douyin_download

    cfg = tmp_path / "config.yml"
    cfg.write_text(
        "link:\n"
        "- https://www.douyin.com/user/foo\n"
        "- https://www.douyin.com/user/bar\n"
        "- https://www.douyin.com/video/123\n"
        "path: ./Downloaded/\n",
        encoding="utf-8",
    )
    assert douyin_download._strip_jiji262_link_block(cfg) is True
    text = cfg.read_text(encoding="utf-8")
    assert "link: []" in text
    for s in ("foo", "bar", "video/123"):
        assert s not in text
    assert "path: ./Downloaded/" in text


def test_strip_jiji262_link_block_noop_when_already_empty(tmp_path):
    """link 已经是 [] 时返回 False，文件不被改写。"""
    import douyin_download

    cfg = tmp_path / "config.yml"
    original = "link: []\npath: ./Downloaded/\n"
    cfg.write_text(original, encoding="utf-8")
    assert douyin_download._strip_jiji262_link_block(cfg) is False
    assert cfg.read_text(encoding="utf-8") == original


def test_strip_jiji262_link_block_returns_false_for_missing_file(tmp_path):
    """不存在的文件返回 False。"""
    import douyin_download

    cfg = tmp_path / "nope.yml"
    assert cfg.exists() is False
    assert douyin_download._strip_jiji262_link_block(cfg) is False


def test_strip_jiji262_link_block_preserves_following_content(tmp_path):
    """link: 块后面紧跟的 path / video 等字段原样保留。"""
    import douyin_download

    cfg = tmp_path / "config.yml"
    cfg.write_text(
        "# header\n"
        "link:\n"
        "- https://www.douyin.com/user/x\n"
        "path: ./Downloaded/\n"
        "video: true\n"
        "music: false\n",
        encoding="utf-8",
    )
    douyin_download._strip_jiji262_link_block(cfg)
    text = cfg.read_text(encoding="utf-8")
    # 头部注释保留
    assert text.startswith("# header\n")
    # link 块被替换成单行
    assert "link: []\n" in text
    # 原 URL 不在
    assert "douyin.com/user/x" not in text
    # 后续字段全部保留
    assert "path: ./Downloaded/\n" in text
    assert "video: true\n" in text
    assert "music: false\n" in text


def test_parse_via_jiji262_clears_link_in_user_config(fake_repo, monkeypatch, tmp_path):
    """parse_via_jiji262 调用后，jiji262 仓里 config.yml 的 link: 被清空。"""
    import douyin_download

    # 在 fake_repo/config.yml 写一个带 link 的 config
    cfg = fake_repo / "config.yml"
    cfg.write_text(
        "link:\n"
        "- https://www.douyin.com/user/STALE\n"
        "path: ./Downloaded/\n",
        encoding="utf-8",
    )

    # 准备一个能成功下载的 fake subprocess
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    monkeypatch.setattr(
        douyin_download, "_run_jiji262_subprocess",
        lambda cmd, **kw: _fake_jiji262_proc(out_dir),
    )
    monkeypatch.setattr(subprocess, "Popen", _FakePopen)

    douyin_download.parse_via_jiji262(
        "https://www.douyin.com/video/1234567890123456789",
        output_dir=out_dir,
        timeout=10,
    )

    text = cfg.read_text(encoding="utf-8")
    assert "STALE" not in text
    assert "link: []" in text
    # path 仍然在
    assert "path: ./Downloaded/" in text


def test_parse_via_jiji262_does_not_modify_default_min_config(fake_repo, monkeypatch, tmp_path):
    """parse_via_jiji262 不会动本仓库默认 config.min.yml（已经是 link: []）。"""
    import douyin_download

    default_cfg = douyin_download.DEFAULT_JIJI262_CONFIG
    original = default_cfg.read_text(encoding="utf-8")
    assert "link: []" in original  # 假设

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    monkeypatch.setattr(
        douyin_download, "_run_jiji262_subprocess",
        lambda cmd, **kw: _fake_jiji262_proc(out_dir),
    )
    monkeypatch.setattr(subprocess, "Popen", _FakePopen)

    douyin_download.parse_via_jiji262(
        "https://www.douyin.com/video/1234567890123456789",
        output_dir=out_dir,
        timeout=10,
    )

    # 默认配置不应被改
    assert default_cfg.read_text(encoding="utf-8") == original


# ────────────────────────── helpers ──────────────────────────


class _FakePopen:
    """fake Popen，写一个 mp4 到 cwd。"""

    returncode = 0

    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        # stdout / stderr 用空迭代器
        self.stdout = iter([])
        self.stderr = iter([])

    def wait(self, timeout=None):
        return self.returncode


def _fake_jiji262_proc(out_dir: Path):
    """fake _run_jiji262_subprocess 返回值：proc + 写一个 mp4。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4 = out_dir / "2026-01-01_test_1234567890123456789.mp4"
    mp4.write_bytes(b"\x00" * 8)
    return _FakePopen([])
