"""数据模型与 JSON Schema 校验。

字段定义见 .claude/ARCHITECTURE.md §5。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .errors import SchemaError

SCHEMA_VERSION = 1
ROLES = ("teacher", "ppt", "audio")
STREAM_STATUSES = ("pending", "downloading", "complete", "failed")
LECTURE_SOURCES = ("spoc", "local")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _obj(data: Any, ctx: str) -> dict:
    if not isinstance(data, dict):
        raise SchemaError(f"{ctx} must be a JSON object")
    return data


def _req_str(data: dict, key: str, ctx: str) -> str:
    if key not in data:
        raise SchemaError(f"{ctx}: missing field {key!r}")
    value = data[key]
    if not isinstance(value, str) or not value:
        raise SchemaError(f"{ctx}.{key} must be a non-empty string")
    return value


def _opt_str(data: dict, key: str, ctx: str) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise SchemaError(f"{ctx}.{key} must be a string or null")
    return value


def _opt_int(data: dict, key: str, ctx: str) -> int | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise SchemaError(f"{ctx}.{key} must be an integer or null")
    return value


def _opt_float(data: dict, key: str, ctx: str) -> float | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise SchemaError(f"{ctx}.{key} must be a number or null")
    return float(value)


def _check_version(data: dict, ctx: str) -> int:
    version = data.get("schema_version")
    if version is None:
        raise SchemaError(f"{ctx}: missing schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise SchemaError(f"{ctx}: schema_version must be an integer")
    if version != SCHEMA_VERSION:
        raise SchemaError(
            f"{ctx}: unsupported schema_version {version} (expected {SCHEMA_VERSION})"
        )
    return version


@dataclass
class CourseInfo:
    id: str
    title: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title}

    @classmethod
    def from_dict(cls, data: Any) -> "CourseInfo":
        data = _obj(data, "course")
        return cls(id=_req_str(data, "id", "course"), title=_opt_str(data, "title", "course") or "")


@dataclass
class LectureInfo:
    id: str
    title: str = ""
    source: str = "local"
    captured_at: str = field(default_factory=now_iso)

    def __post_init__(self) -> None:
        if self.source not in LECTURE_SOURCES:
            raise SchemaError(f"unknown lecture source {self.source!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "source": self.source,
            "captured_at": self.captured_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "LectureInfo":
        data = _obj(data, "lecture")
        source = _opt_str(data, "source", "lecture") or "local"
        if source not in LECTURE_SOURCES:
            raise SchemaError(f"lecture.source must be one of {LECTURE_SOURCES}")
        return cls(
            id=_req_str(data, "id", "lecture"),
            title=_opt_str(data, "title", "lecture") or "",
            source=source,
            captured_at=_opt_str(data, "captured_at", "lecture") or now_iso(),
        )


@dataclass
class Meta:
    course: CourseInfo
    lecture: LectureInfo
    schema_version: int = SCHEMA_VERSION
    language: str = "zh"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "course": self.course.to_dict(),
            "lecture": self.lecture.to_dict(),
            "language": self.language,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Meta":
        data = _obj(data, "meta")
        _check_version(data, "meta")
        return cls(
            course=CourseInfo.from_dict(data.get("course")),
            lecture=LectureInfo.from_dict(data.get("lecture")),
            language=_opt_str(data, "language", "meta") or "zh",
        )


@dataclass
class StreamEntry:
    role: str
    path: str
    status: str = "pending"
    size: int | None = None
    sha256: str | None = None
    fetched_at: str | None = None
    page_url: str | None = None
    resolved_url: str | None = None
    offset: float = 0.0
    duration: float | None = None
    attempts: int = 0

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise SchemaError(f"unknown stream role {self.role!r}")
        if self.status not in STREAM_STATUSES:
            raise SchemaError(f"unknown stream status {self.status!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "path": self.path,
            "status": self.status,
            "size": self.size,
            "sha256": self.sha256,
            "fetched_at": self.fetched_at,
            "page_url": self.page_url,
            "resolved_url": self.resolved_url,
            "offset": self.offset,
            "duration": self.duration,
            "attempts": self.attempts,
        }

    @classmethod
    def from_dict(cls, data: Any, ctx: str = "stream") -> "StreamEntry":
        data = _obj(data, ctx)
        role = _req_str(data, "role", ctx)
        if role not in ROLES:
            raise SchemaError(f"{ctx}.role must be one of {ROLES}")
        status = _opt_str(data, "status", ctx) or "pending"
        if status not in STREAM_STATUSES:
            raise SchemaError(f"{ctx}.status must be one of {STREAM_STATUSES}")
        return cls(
            role=role,
            path=_req_str(data, "path", ctx),
            status=status,
            size=_opt_int(data, "size", ctx),
            sha256=_opt_str(data, "sha256", ctx),
            fetched_at=_opt_str(data, "fetched_at", ctx),
            page_url=_opt_str(data, "page_url", ctx),
            resolved_url=_opt_str(data, "resolved_url", ctx),
            offset=_opt_float(data, "offset", ctx) or 0.0,
            duration=_opt_float(data, "duration", ctx),
            attempts=_opt_int(data, "attempts", ctx) or 0,
        )


@dataclass
class Manifest:
    lecture_id: str
    schema_version: int = SCHEMA_VERSION
    updated_at: str = field(default_factory=now_iso)
    streams: list[StreamEntry] = field(default_factory=list)
    stages: dict[str, Any] = field(default_factory=dict)

    def get(self, role: str) -> StreamEntry | None:
        for entry in self.streams:
            if entry.role == role:
                return entry
        return None

    def upsert(self, entry: StreamEntry) -> None:
        for index, existing in enumerate(self.streams):
            if existing.role == entry.role:
                self.streams[index] = entry
                self.updated_at = now_iso()
                return
        self.streams.append(entry)
        self.updated_at = now_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "lecture_id": self.lecture_id,
            "updated_at": self.updated_at,
            "streams": [entry.to_dict() for entry in self.streams],
            "stages": self.stages,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Manifest":
        data = _obj(data, "manifest")
        _check_version(data, "manifest")
        raw_streams = data.get("streams", [])
        if not isinstance(raw_streams, list):
            raise SchemaError("manifest.streams must be an array")
        streams = [StreamEntry.from_dict(item, f"streams[{i}]") for i, item in enumerate(raw_streams)]
        roles = [entry.role for entry in streams]
        if len(roles) != len(set(roles)):
            raise SchemaError("manifest.streams contains duplicate roles")
        stages = data.get("stages", {})
        if not isinstance(stages, dict):
            raise SchemaError("manifest.stages must be an object")
        return cls(
            lecture_id=_req_str(data, "lecture_id", "manifest"),
            updated_at=_opt_str(data, "updated_at", "manifest") or now_iso(),
            streams=streams,
            stages=stages,
        )
