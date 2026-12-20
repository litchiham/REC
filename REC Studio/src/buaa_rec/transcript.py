"""转录读取：优先使用多模态修复后的派生转录。"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .acq.downloader import sha256_file
from .core.errors import BuaaRecError
from .core.layout import LecturePackage

log = logging.getLogger(__name__)

SOURCE = "transcript/transcript.json"
REPAIRED = "transcript/transcript.repaired.json"


class TranscriptError(BuaaRecError):
    pass


def source_path(package: LecturePackage) -> Path:
    return package.path(SOURCE)


def repaired_path(package: LecturePackage) -> Path:
    return package.path(REPAIRED)


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TranscriptError(f"无法读取转录 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise TranscriptError(f"转录格式错误：{path}")
    return data


def load(package: LecturePackage) -> dict:
    """读取当前有效转录。

    修复文件只有在 source_sha256 与原始转录一致时才生效；否则回退原文，
    避免 ASR 重跑后误用旧修复。
    """
    source = source_path(package)
    if not source.exists():
        raise TranscriptError(f"缺少转录：{source}")
    repaired = repaired_path(package)
    if repaired.exists():
        try:
            data = _read(repaired)
        except TranscriptError as exc:
            log.warning("修复转录不可读，回退原始转录：%s", exc)
            return _read(source)
        if data.get("source_sha256") == sha256_file(source):
            return data
        log.warning("修复转录已过期（源转录哈希变化），回退原始转录")
    return _read(source)


def active_relative(package: LecturePackage) -> str:
    """返回实际生效的转录相对路径，用于 manifest 输入哈希。"""
    repaired = repaired_path(package)
    if repaired.exists():
        try:
            data = _read(repaired)
        except TranscriptError:
            return SOURCE
        if data.get("source_sha256") == sha256_file(source_path(package)):
            return REPAIRED
    return SOURCE


def segments(package: LecturePackage) -> list[dict]:
    return list(load(package).get("segments") or [])
