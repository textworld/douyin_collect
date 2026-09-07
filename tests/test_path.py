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
