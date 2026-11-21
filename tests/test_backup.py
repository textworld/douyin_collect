"""测试 backup 模块的 tar/untar 逻辑（OSS 部分需要真实配置，跳过）。"""

import io
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

from backend import backup  # noqa: E402


def test_now_stamp():
    s = backup._now_stamp()
    assert len(s) == 15  # YYYYMMDD-HHMMSS
    assert s[8] == "-"


def test_make_tar_includes_db(tmp_path):
    db = tmp_path / "test.db"
    db.write_bytes(b"SQLite db")
    wal = tmp_path / "test.db-wal"
    wal.write_bytes(b"wal data")
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")

    blob = backup._make_tar(db, dist)
    assert len(blob) > 100

    # 反向解压验证
    buf = io.BytesIO(blob)
    with tarfile.open(fileobj=buf, mode="r:gz") as tar:
        names = tar.getnames()
        assert "data/test.db" in names
        assert "data/test.db-wal" in names
        assert any(n.startswith("dist/") for n in names)


def test_make_tar_without_dist(tmp_path):
    db = tmp_path / "x.db"
    db.write_bytes(b"abc")
    blob = backup._make_tar(db, None)
    buf = io.BytesIO(blob)
    with tarfile.open(fileobj=buf, mode="r:gz") as tar:
        assert "data/x.db" in tar.getnames()


if __name__ == "__main__":
    import tempfile
    test_now_stamp()
    with tempfile.TemporaryDirectory() as td:
        test_make_tar_includes_db(Path(td))
    with tempfile.TemporaryDirectory() as td:
        test_make_tar_without_dist(Path(td))
    print("✓ test_backup all passed")
