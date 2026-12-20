"""PPT 流提取：抽帧、去重、保留动画状态。"""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from . import media, visual
from .acq.downloader import sha256_file
from .core.atomic import atomic_write_json
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, save_manifest
from .core.models import now_iso


class SlidesError(BuaaRecError):
    pass


def capture_online(
    package: LecturePackage,
    url: str,
    *,
    fps: float = 0.5,
    merge_diff: float = 0.15,
    sample_width: int = 320,
    final_workers: int = 4,
    progress: Callable[[str, float | None], None] | None = None,
) -> Path:
    """在线低分辨率抽帧去重，只对最终确定的状态截高分辨率图。"""
    if not url:
        raise SlidesError("没有在线 PPT 流")
    work = package.path("slides", ".work")
    if work.exists():
        shutil.rmtree(work)
    if progress is not None:
        progress("在线抽取低分辨率采样帧", None)
    frames = media.extract_remote_frames(
        url,
        work / "sample",
        fps=fps,
        scale_width=sample_width,
        quality=5,
    )
    if not frames:
        raise SlidesError("无法从在线 PPT 流抽取帧")
    if progress is not None:
        progress(f"去重 {len(frames)} 帧", 35.0)
    states = visual.group_frames(
        frames, fps=fps, max_hamming=5, min_diff=0.004
    )
    states = visual.merge_similar_states(states, frames, threshold=merge_diff)
    output_dir = package.path("slides")
    output_dir.mkdir(parents=True, exist_ok=True)
    if progress is not None:
        progress(f"截取 {len(states)} 个最终高分辨率状态", 30.0)

    def capture_final(number: int, state: visual.FrameState, path: Path) -> None:
        media.extract_remote_frame_at(
            url, state.representative / fps, path
        )

    with ThreadPoolExecutor(max_workers=max(1, min(8, final_workers))) as pool:
        futures = {
            pool.submit(
                capture_final,
                number,
                state,
                output_dir / f"s{number:04d}.png",
            ): number
            for number, state in enumerate(states, start=1)
        }
        for done, future in enumerate(as_completed(futures), start=1):
            future.result()
            if progress is not None:
                progress(
                    f"截取高分辨率 {done}/{len(states)}",
                    30.0 + 65.0 * done / max(1, len(states)),
                )

    slides: list[dict] = []
    previous: Path | None = None
    for number, state in enumerate(states, start=1):
        slide_id = f"s{number:04d}"
        path = output_dir / f"{slide_id}.png"
        kind = "single"
        parent = None
        if previous is not None and visual.diff_ratio(previous, path) < 0.05:
            kind = "animation"
            parent = f"s{number - 1:04d}"
        slides.append(
            {
                "id": slide_id,
                "path": package.relative(path),
                "start": round(state.start, 3),
                "end": round(state.end, 3),
                "kind": kind,
                "parent": parent,
            }
        )
        previous = path
    result = package.path("slides", "slides.json")
    atomic_write_json(
        result,
        {
            "schema_version": 1,
            "stream": "online:ppt",
            "source": "online",
            "fps": fps,
            "sample_width": sample_width,
            "slides": slides,
        },
    )
    shutil.rmtree(work, ignore_errors=True)
    manifest = load_manifest(package)
    manifest.stages["slides"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "source": "online",
        "count": len(slides),
    }
    save_manifest(package, manifest)
    if progress is not None:
        progress(f"完成：{len(slides)} 个 PPT 状态", 100.0)
    return result


def run(
    package: LecturePackage,
    *,
    fps: float = 1.0,
    max_hamming: int = 5,
    min_diff: float = 0.004,
    merge_diff: float = 0.15,
    force: bool = False,
    progress: Callable[[str, float | None], None] | None = None,
) -> Path:
    manifest = load_manifest(package)
    entry = manifest.get("ppt")
    if entry is None or entry.status != "complete":
        raise SlidesError("没有可用的 PPT 流；先 fetch --ppt")
    source = package.path(entry.path)
    if not source.exists():
        raise SlidesError(f"PPT 流不存在：{source}")

    work = package.path("slides", ".work")
    if force and work.exists():
        shutil.rmtree(work)
    if progress is not None:
        progress("抽取采样帧", None)
    frames = media.extract_frames(source, work / "sample", fps=fps, scale_width=320)
    if not frames:
        raise SlidesError("未从 PPT 流提取到帧")

    if progress is not None:
        progress(f"去重 {len(frames)} 帧", None)
    states = visual.group_frames(frames, fps=fps, max_hamming=max_hamming, min_diff=min_diff)
    states = visual.merge_similar_states(states, frames, threshold=merge_diff)
    output_dir = package.path("slides")
    output_dir.mkdir(parents=True, exist_ok=True)

    slides: list[dict] = []
    previous: Path | None = None
    for number, state in enumerate(states, start=1):
        if progress is not None:
            progress(
                f"提取第 {number}/{len(states)} 张",
                number / len(states) * 100.0,
            )
        slide_id = f"s{number:04d}"
        path = output_dir / f"{slide_id}.png"
        # representative 是该状态最后一个稳定帧：动画逐条出现时，
        # 它比 start 更可能包含完整内容（最后一条、最后一张图）。
        media.extract_frame_at(
            source, state.representative / fps, path
        )
        kind = "single"
        parent = None
        if previous is not None and visual.diff_ratio(previous, path) < 0.05:
            kind = "animation"
            parent = f"s{number - 1:04d}"
        slides.append(
            {
                "id": slide_id,
                "path": package.relative(path),
                "start": round(state.start, 3),
                "end": round(state.end, 3),
                "kind": kind,
                "parent": parent,
            }
        )
        previous = path

    result = package.path("slides", "slides.json")
    atomic_write_json(
        result,
        {
            "schema_version": 1,
            "stream": package.relative(source),
            "fps": fps,
            "slides": slides,
        },
    )
    shutil.rmtree(work, ignore_errors=True)

    manifest.stages["slides"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "input_hash": sha256_file(source),
        "count": len(slides),
    }
    save_manifest(package, manifest)
    return result
