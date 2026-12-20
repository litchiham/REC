"""Lecture Package 目录布局。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .errors import PackageError

_SAFE = re.compile(r"[^A-Za-z0-9._-]")

SUBDIRS = ("raw", "transcript", "slides", "board", "material")
ROLE_FILENAMES = {"teacher": "teacher.mp4", "ppt": "ppt.mp4", "audio": "audio.m4a"}


def sanitize_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PackageError("id must be a non-empty string")
    cleaned = _SAFE.sub("_", value.strip())
    cleaned = cleaned.replace("..", "_").strip("._")
    if not cleaned:
        raise PackageError(f"id {value!r} contains no safe characters")
    return cleaned


@dataclass(frozen=True)
class LecturePackage:
    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root))

    @classmethod
    def create(cls, base: Path, course_id: str, lecture_id: str) -> "LecturePackage":
        return cls(Path(base) / sanitize_id(course_id) / sanitize_id(lecture_id))

    @property
    def course_dir(self) -> Path:
        return self.root.parent

    @property
    def meta_path(self) -> Path:
        return self.root / "meta.json"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    def ensure(self) -> "LecturePackage":
        self.root.mkdir(parents=True, exist_ok=True)
        for name in SUBDIRS:
            (self.root / name).mkdir(exist_ok=True)
        return self

    def path(self, *parts: str) -> Path:
        candidate = self.root.joinpath(*parts).resolve()
        base = self.root.resolve()
        if candidate != base and base not in candidate.parents:
            raise PackageError(f"path escapes package: {candidate}")
        return candidate

    def stream_path(self, role: str, filename: str | None = None) -> Path:
        if role not in ROLE_FILENAMES:
            raise PackageError(f"unknown role {role!r}")
        return self.path("raw", filename or ROLE_FILENAMES[role])

    def relative(self, path: Path) -> str:
        resolved = Path(path).resolve()
        base = self.root.resolve()
        try:
            rel = resolved.relative_to(base)
        except ValueError as exc:
            raise PackageError(f"{path} is outside package {base}") from exc
        return rel.as_posix()


def is_inside(base: Path, candidate: Path) -> bool:
    base = base.resolve()
    candidate = candidate.resolve()
    return candidate == base or base in candidate.parents


def package_from_path(path: Path) -> LecturePackage:
    root = Path(path)
    if not root.exists():
        raise PackageError(f"package does not exist: {root}")
    if not (root / "meta.json").exists():
        raise PackageError(f"not a lecture package (missing meta.json): {root}")
    return LecturePackage(root)
