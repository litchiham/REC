from __future__ import annotations

import pytest

from buaa_rec.core.errors import PackageError
from buaa_rec.core.layout import LecturePackage, sanitize_id


def test_sanitize_id():
    assert sanitize_id("cs 101") == "cs_101"
    assert sanitize_id("a/b") == "a_b"
    assert sanitize_id("l01") == "l01"


def test_sanitize_id_rejects_unsafe_values():
    with pytest.raises(PackageError):
        sanitize_id("..")
    with pytest.raises(PackageError):
        sanitize_id("")


def test_package_layout(tmp_path):
    package = LecturePackage.create(tmp_path, "cs101", "l01").ensure()
    assert package.meta_path == tmp_path / "cs101" / "l01" / "meta.json"
    for name in ("raw", "transcript", "slides", "board", "material"):
        assert (package.root / name).is_dir()
    assert package.stream_path("teacher") == package.root.resolve() / "raw" / "teacher.mp4"


def test_path_escape_rejected(tmp_path):
    package = LecturePackage.create(tmp_path, "cs101", "l01").ensure()
    with pytest.raises(PackageError):
        package.path("..", "..", "etc", "passwd")


def test_relative_requires_inside_package(tmp_path):
    package = LecturePackage.create(tmp_path, "cs101", "l01").ensure()
    target = package.path("raw", "teacher.mp4")
    assert package.relative(target) == "raw/teacher.mp4"
    with pytest.raises(PackageError):
        package.relative(tmp_path / "outside.txt")
