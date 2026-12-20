"""meta.json / manifest.json 的读写与脱敏。"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from .atomic import atomic_write_json
from .errors import SchemaError
from .layout import LecturePackage
from .models import Manifest, Meta


def _read_json(path: Path, ctx: str):
    if not path.exists():
        raise SchemaError(f"{ctx} not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise SchemaError(f"{ctx} is not valid JSON: {path}: {exc}") from exc


def load_meta(package: LecturePackage) -> Meta:
    return Meta.from_dict(_read_json(package.meta_path, "meta.json"))


def save_meta(package: LecturePackage, meta: Meta) -> None:
    atomic_write_json(package.meta_path, meta.to_dict())


def load_manifest(package: LecturePackage) -> Manifest:
    return Manifest.from_dict(_read_json(package.manifest_path, "manifest.json"))


def save_manifest(package: LecturePackage, manifest: Manifest) -> None:
    atomic_write_json(package.manifest_path, manifest.to_dict())


def redact_url(url: str) -> str:
    """去掉 query 与 fragment，避免把签名写入 manifest 或日志。"""
    if not url:
        return url
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return parts.path or url
    return f"{parts.scheme}://{parts.netloc}{parts.path}"
