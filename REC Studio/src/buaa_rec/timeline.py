"""统一时间轴：对齐语音、PPT、板书。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from . import transcript as transcript_mod
from .acq.downloader import sha256_file
from .core.atomic import atomic_write_json
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, save_manifest
from .core.models import now_iso


class TimelineError(BuaaRecError):
    pass


def _read(package: LecturePackage, relative: str) -> dict:
    path = package.path(relative)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TimelineError(f"无法读取 {path}: {exc}") from exc


def _offset(manifest, role: str) -> float:
    entry = manifest.get(role)
    return float(entry.offset or 0.0) if entry else 0.0


def run(
    package: LecturePackage,
    *,
    segment_seconds: float = 180.0,
    force: bool = False,
    progress: Callable[[str, float | None], None] | None = None,
) -> Path:
    if segment_seconds <= 0:
        raise TimelineError("segment_seconds 必须为正数")
    manifest = load_manifest(package)
    slides = _read(package, "slides/slides.json").get("slides", [])
    crops = _read(package, "board/board.json").get("crops", [])
    transcript = transcript_mod.load(package).get("segments", [])
    if not (slides or crops or transcript):
        raise TimelineError("没有可对齐的 Layer 2 产物；先运行 asr/slides/board")

    ppt_offset = _offset(manifest, "ppt")
    teacher_offset = _offset(manifest, "teacher")
    audio_offset = _offset(manifest, "audio") or teacher_offset

    events: list[dict] = []
    for slide in slides:
        events.append(
            {
                "t": round(float(slide["start"]) + ppt_offset, 3),
                "kind": "slide",
                "ref": slide["id"],
            }
        )
    for crop in crops:
        events.append(
            {
                "t": round(float(crop["start"]) + teacher_offset, 3),
                "kind": "board",
                "ref": crop["id"],
            }
        )
    timed_transcript = [
        {
            "start": round(float(item["start"]) + audio_offset, 3),
            "end": round(float(item["end"]) + audio_offset, 3),
            "text": item.get("text", ""),
        }
        for item in transcript
    ]
    events.sort(key=lambda item: item["t"])

    last = max([event["t"] for event in events] + [segment_seconds])
    segments: list[dict] = []
    index = 1
    start = 0.0
    if progress is not None:
        progress("构建时间轴", None)
    while start < last:
        stop = start + segment_seconds
        refs = sorted(
            {
                f"{event['kind']}:{event['ref']}"
                for event in events
                if start <= event["t"] < stop and event.get("ref")
            }
        )
        text = [item for item in timed_transcript if start <= item["start"] < stop]
        segments.append(
            {
                "id": f"seg{index:04d}",
                "start": round(start, 3),
                "end": round(min(stop, last), 3),
                "refs": refs,
                "transcript": text,
            }
        )
        if progress is not None:
            progress(
                f"已生成 {len(segments)} 段",
                min(100.0, stop / last * 100.0),
            )
        start = stop
        index += 1

    output = package.path("timeline.json")
    atomic_write_json(
        output,
        {
            "schema_version": 1,
            "events": events,
            "segments": segments,
        },
    )
    inputs = []
    for relative in (
        transcript_mod.active_relative(package),
        "slides/slides.json",
        "board/board.json",
    ):
        path = package.path(relative)
        if path.exists():
            inputs.append(sha256_file(path))
    manifest.stages["timeline"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "input_hash": sha256_file(output),
        "inputs": inputs,
        "segments": len(segments),
    }
    save_manifest(package, manifest)
    return output
