from __future__ import annotations

import pytest

from buaa_rec.core.errors import SchemaError
from buaa_rec.core.layout import LecturePackage
from buaa_rec.core.manifest import load_manifest, load_meta, redact_url, save_manifest, save_meta
from buaa_rec.core.models import CourseInfo, LectureInfo, Manifest, Meta, StreamEntry


def test_meta_roundtrip():
    meta = Meta(
        course=CourseInfo("cs101", "计算机组成原理"),
        lecture=LectureInfo("l01", "概述", source="spoc"),
    )
    restored = Meta.from_dict(meta.to_dict())
    assert restored.to_dict() == meta.to_dict()


def test_manifest_roundtrip_through_package(tmp_path):
    package = LecturePackage.create(tmp_path, "cs101", "l01").ensure()
    save_meta(package, Meta(course=CourseInfo("cs101"), lecture=LectureInfo("l01")))

    manifest = Manifest(lecture_id="l01")
    manifest.upsert(
        StreamEntry(
            role="teacher",
            path="raw/teacher.mp4",
            page_url="https://example.test/a.mp4?sign=secret",
            status="complete",
            size=10,
            sha256="a" * 64,
        )
    )
    save_manifest(package, manifest)

    loaded = load_manifest(package)
    assert loaded.get("teacher") is not None
    assert loaded.get("teacher").size == 10
    assert load_meta(package).lecture.source == "local"


def test_unknown_schema_version_rejected():
    with pytest.raises(SchemaError):
        Meta.from_dict(
            {
                "schema_version": 99,
                "course": {"id": "cs101"},
                "lecture": {"id": "l01"},
            }
        )


def test_duplicate_roles_rejected():
    data = {
        "schema_version": 1,
        "lecture_id": "l01",
        "streams": [
            {"role": "teacher", "path": "raw/a.mp4"},
            {"role": "teacher", "path": "raw/b.mp4"},
        ],
    }
    with pytest.raises(SchemaError):
        Manifest.from_dict(data)


def test_redact_url_strips_query_and_fragment():
    assert redact_url("https://h/p/f.mp4?sign=abc#part") == "https://h/p/f.mp4"
    assert redact_url("") == ""
