"""输出路径解析的单元测试。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from douyin_download import _resolve_output_path


class TestResolveOutputPath:
    AID = "7251234567890123456"

    def test_default_is_downloads(self):
        p = _resolve_output_path(None, None, self.AID)
        assert p == Path.home() / "Downloads" / f"{self.AID}.mp4"

    def test_explicit_file_path(self):
        p = _resolve_output_path("/tmp/myvideo.mp4", None, self.AID)
        assert p == Path("/tmp/myvideo.mp4")

    def test_tilde_expansion(self):
        p = _resolve_output_path("~/Videos/test.mp4", None, self.AID)
        assert p == Path.home() / "Videos" / "test.mp4"

    def test_trailing_slash_makes_directory(self):
        p = _resolve_output_path("/tmp/dy_dir/", None, self.AID)
        assert p == Path("/tmp/dy_dir") / f"{self.AID}.mp4"

    def test_existing_directory(self, tmp_path):
        p = _resolve_output_path(str(tmp_path), None, self.AID)
        assert p == tmp_path / f"{self.AID}.mp4"

    def test_output_dir_arg(self, tmp_path):
        p = _resolve_output_path(None, tmp_path, self.AID)
        assert p == tmp_path / f"{self.AID}.mp4"

    def test_output_takes_priority_over_output_dir(self, tmp_path):
        p = _resolve_output_path(
            "/tmp/explicit.mp4",
            tmp_path,
            self.AID,
        )
        assert p == Path("/tmp/explicit.mp4")

    def test_output_dir_takes_priority_over_default(self):
        # tmp_path ensures it's not /Downloads
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p = _resolve_output_path(None, td_path, self.AID)
            assert p == td_path / f"{self.AID}.mp4"
            assert p != Path.home() / "Downloads" / f"{self.AID}.mp4"

    def test_filename_always_uses_aweme_id_when_directory(self, tmp_path):
        # 即使用户传了看起来像文件名的目录，也应该当目录处理
        p = _resolve_output_path(str(tmp_path), None, "1234567890123456789")
        assert p.name == "1234567890123456789.mp4"

    def test_aweme_id_in_filename(self):
        p = _resolve_output_path(None, None, "1111111111111111111")
        assert "1111111111111111111" in str(p)


class TestCrossPlatformDefaults:
    """_default_download_dir 跨平台检测。"""

    def test_env_override(self, monkeypatch):
        import os
        monkeypatch.setenv("DOUYIN_DOWNLOAD_DIR", "/custom/dir")
        from douyin_download import _default_download_dir
        assert _default_download_dir() == Path("/custom/dir")

    def test_env_override_tilde(self, monkeypatch):
        monkeypatch.setenv("DOUYIN_DOWNLOAD_DIR", "~/Movies")
        from douyin_download import _default_download_dir
        assert _default_download_dir() == Path.home() / "Movies"

    def test_xdg_override_linux(self, monkeypatch):
        """Linux 上 $XDG_DOWNLOAD_DIR 优先。"""
        monkeypatch.delenv("DOUYIN_DOWNLOAD_DIR", raising=False)
        monkeypatch.setenv("XDG_DOWNLOAD_DIR", "/xdg/dl")
        # 如果当前平台不是 Windows/macOS，返回 XDG；否则返回 ~/Downloads
        from douyin_download import IS_MACOS, IS_WINDOWS, _default_download_dir
        if not IS_WINDOWS and not IS_MACOS:
            assert _default_download_dir() == Path("/xdg/dl")

    def test_windows_path_uses_home(self, monkeypatch):
        """Windows / Mac 默认 ~/Downloads。"""
        monkeypatch.delenv("DOUYIN_DOWNLOAD_DIR", raising=False)
        monkeypatch.delenv("XDG_DOWNLOAD_DIR", raising=False)
        from douyin_download import IS_MACOS, IS_WINDOWS, _default_download_dir
        if IS_WINDOWS or IS_MACOS:
            assert _default_download_dir() == Path.home() / "Downloads"


class TestWindowsPathSemantics:
    """Windows 路径分隔符处理。"""

    def test_windows_trailing_backslash(self, monkeypatch):
        """Windows 路径以 \\ 结尾也被识别为目录。"""
        import os
        monkeypatch.setenv("DOUYIN_DOWNLOAD_DIR", None)
        # 不管当前平台，`_resolve_output_path` 在 output 以 \\ 结尾时也当成目录
        # （在 macOS/Linux 上传反斜杠路径是 odd，但函数应该 graceful 处理）
        # 使用一个跨平台安全的测试：传一个实际存在的目录
        with __import__("tempfile").TemporaryDirectory() as td:
            sep = "\\" if __import__("platform").system() == "Windows" else "/"
            fake_path = f"{td}{sep}fake{sep}"  # 假装用户传了路径+分隔符
            # 如果不是 Windows，这个 fake_path 不会以分隔符结尾，但会指不存在的目录
            # 只在 Windows 上验证反斜杠场景
            if sep == "\\":
                p = _resolve_output_path(fake_path, None, "9999999999999999999")
                assert p.name == "9999999999999999999.mp4"
