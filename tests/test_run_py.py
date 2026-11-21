"""测试 web/run.py 跨平台启动器（不需要真的启 uvicorn）。

只测工具函数：路径、平台检测、PID 文件读写等。
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(ROOT))

from run import (  # noqa: E402
    IS_WINDOWS,
    PID_FILE,
    SCRIPT_DIR,
    pid_alive,
    read_pid,
)

from douyin_download import (  # noqa: E402
    IS_MACOS,
    _default_download_dir,
    _resolve_output_path,
)


def test_script_dir_is_web():
    """SCRIPT_DIR 应是 web/。"""
    assert SCRIPT_DIR.name == "web"
    assert (SCRIPT_DIR / "backend" / "app.py").exists()


def test_pid_file_path():
    """PID_FILE 应该在 web/ 下。"""
    assert PID_FILE.parent == SCRIPT_DIR
    assert PID_FILE.name == "server.pid"


def test_read_pid_no_file():
    """PID 文件不存在时返回 None。"""
    # 确保没有 PID 文件
    PID_FILE.unlink(missing_ok=True)
    assert read_pid() is None


def test_pid_alive_nonexistent():
    """不存在的 PID 一定 dead。"""
    assert pid_alive(99999) is False  # 极不可能存在的 PID


def test_default_download_dir_env_override(monkeypatch):
    """DOUYIN_DOWNLOAD_DIR env 优先。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_DIR", "/env/test/path")
    p = _default_download_dir()
    assert p == Path("/env/test/path")


def test_default_download_dir_xdg(monkeypatch):
    """Linux 上 XDG_DOWNLOAD_DIR 优先。"""
    if IS_WINDOWS or IS_MACOS:
        # Windows/Mac 走 ~/Downloads 分支，跳过这个测试
        return
    monkeypatch.delenv("DOUYIN_DOWNLOAD_DIR", raising=False)
    monkeypatch.setenv("XDG_DOWNLOAD_DIR", "/xdg/dl")
    p = _default_download_dir()
    assert p == Path("/xdg/dl")


def test_default_download_dir_home_fallback(monkeypatch):
    """无 env 时返回 ~/Downloads。"""
    monkeypatch.delenv("DOUYIN_DOWNLOAD_DIR", raising=False)
    monkeypatch.delenv("XDG_DOWNLOAD_DIR", raising=False)
    p = _default_download_dir()
    assert p == Path.home() / "Downloads"


def test_resolve_output_path_with_env(monkeypatch):
    """DOUYIN_DOWNLOAD_DIR 决定默认输出目录。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_DIR", "/my/output")
    p = _resolve_output_path(None, None, "1111111111111111111")
    assert p == Path("/my/output/1111111111111111111.mp4")


def test_resolve_output_path_with_explicit_dir(monkeypatch):
    """传 --output-dir 时使用该目录。"""
    monkeypatch.setenv("DOUYIN_DOWNLOAD_DIR", "/should/not/use")
    with tempfile.TemporaryDirectory() as td:
        p = _resolve_output_path(None, Path(td), "2222222222222222222")
        assert p == Path(td) / "2222222222222222222.mp4"


def test_resolve_output_path_windows_separator(monkeypatch):
    """Windows 风格路径以 \\ 结尾也被识别为目录。"""
    # 用一个临时目录模拟
    with tempfile.TemporaryDirectory() as td:
        sep = "\\" if IS_WINDOWS else "/"
        fake = f"{td}{sep}some{sep}"
        p = _resolve_output_path(fake, None, "3333333333333333333")
        # 在 macOS/Linux 上以 / 结尾也合法
        assert p.name == "3333333333333333333.mp4"


def test_resolve_output_path_explicit_file():
    """--output 完整路径时直接使用。"""
    p = _resolve_output_path("/tmp/my.mp4", None, "4444444444444444444")
    assert p == Path("/tmp/my.mp4")


def test_load_env_file(tmp_path, monkeypatch):
    """web/.env 文件存在时加载。"""
    from run import load_env_file
    env_file = tmp_path / ".env"
    env_file.write_text("FOO_TEST_VAR=hello123\n# comment\nBAR=value\n")
    # 先确保 var 不在 env 里（load_env_file 只设置未设置的）
    monkeypatch.delenv("FOO_TEST_VAR", raising=False)
    monkeypatch.setattr("run.SCRIPT_DIR", tmp_path)
    load_env_file()
    assert os.environ.get("FOO_TEST_VAR") == "hello123"


if __name__ == "__main__":
    test_script_dir_is_web()
    test_pid_file_path()
    test_read_pid_no_file()
    test_pid_alive_nonexistent()
    test_default_download_dir_env_override()
    test_default_download_dir_xdg()
    test_default_download_dir_home_fallback()
    test_resolve_output_path_with_env()
    test_resolve_output_path_with_explicit_dir()
    test_resolve_output_path_windows_separator()
    test_resolve_output_path_explicit_file()
    test_load_env_file()
    print("✓ test_run_py all passed")
