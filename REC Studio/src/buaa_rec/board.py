"""板书提取：ROI 裁剪、变化分组。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Callable

from . import media, visual
from .acq.downloader import sha256_file
from .core.atomic import atomic_write_json
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, save_manifest
from .core.models import now_iso


class BoardError(BuaaRecError):
    pass


def load_rois(package: LecturePackage) -> list[dict]:
    for name in ("roi.json", "board.json"):
        path = package.path("board", name)
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BoardError(f"无法读取 {path}: {exc}") from exc
        rois = data.get("rois") or []
        if rois:
            return rois
    raise BoardError("未配置黑板 ROI；用 buaa-rec roi set <package> --id r1 --box x0,y0,x1,y1")


def save_rois(package: LecturePackage, rois: list[dict]) -> Path:
    package.path("board").mkdir(parents=True, exist_ok=True)
    path = package.path("board", "roi.json")
    atomic_write_json(path, {"schema_version": 1, "rois": rois})
    return path


def add_roi(
    package: LecturePackage,
    *,
    roi_id: str,
    box: tuple[float, float, float, float],
    label: str = "",
) -> Path:
    try:
        rois = load_rois(package)
    except BoardError:
        rois = []
    polygon = [
        [box[0], box[1]],
        [box[2], box[1]],
        [box[2], box[3]],
        [box[0], box[3]],
    ]
    rois = [roi for roi in rois if roi.get("id") != roi_id]
    rois.append({"id": roi_id, "label": label or roi_id, "polygon": polygon})
    return save_rois(package, rois)


def run(
    package: LecturePackage,
    *,
    fps: float = 1.0,
    max_hamming: int = 5,
    min_diff: float = 0.006,
    sample_width: int = 1440,
    force: bool = False,
    progress: Callable[[str, float | None], None] | None = None,
) -> Path:
    manifest = load_manifest(package)
    entry = manifest.get("teacher")
    if entry is None or entry.status != "complete":
        raise BoardError("没有可用的教师流；先 fetch --teacher")
    source = package.path(entry.path)
    if not source.exists():
        raise BoardError(f"教师流不存在：{source}")

    rois = load_rois(package)
    work = package.path("board", ".work")
    if force and work.exists():
        shutil.rmtree(work)
    if progress is not None:
        progress("抽取采样帧", None)
    frames = media.extract_frames(
        source, work / "sample", fps=fps, scale_width=sample_width
    )
    if not frames:
        raise BoardError("未从教师流提取到帧")
    if progress is not None:
        progress(f"已抽取 {len(frames)} 帧", None)

    output_dir = package.path("board")
    output_dir.mkdir(parents=True, exist_ok=True)
    crops: list[dict] = []

    for roi in rois:
        roi_id = str(roi.get("id") or "r1")
        box = visual.polygon_bbox(roi.get("polygon") or [])
        if box[2] <= box[0] or box[3] <= box[1]:
            raise BoardError(f"ROI {roi_id} 的坐标非法")
        if progress is not None:
            progress(f"ROI {roi_id} 去重", None)

        def group_progress(
            done: int, total: int, _roi: str = roi_id
        ) -> None:
            if progress is not None:
                progress(
                    f"ROI {_roi} 分组 {done}/{total}",
                    done / total * 100.0 if total else None,
                )

        states = visual.group_frames(
            frames,
            fps=fps,
            crop=box,
            max_hamming=max_hamming,
            min_diff=min_diff,
            progress=group_progress,
        )
        report_step = max(1, len(states) // 20)
        for number, state in enumerate(states, start=1):
            if progress is not None and (
                number == 1
                or number % report_step == 0
                or number == len(states)
            ):
                progress(
                    f"ROI {roi_id}：裁剪 {number}/{len(states)}",
                    number / len(states) * 100.0,
                )
            crop_id = f"b{roi_id}_{number:04d}".replace("-", "_")
            dest = output_dir / f"{crop_id}.png"
            # 直接裁采样帧：每状态一次 ffmpeg seek 是板书阶段的主要瓶颈。
            visual.crop_image(
                frames[state.representative], dest, box
            )
            crops.append(
                {
                    "id": crop_id,
                    "path": package.relative(dest),
                    "roi": roi_id,
                    "start": round(state.start, 3),
                    "end": round(state.end, 3),
                    "kind": "single",
                    "sources": [{"start": round(state.start, 3), "end": round(state.end, 3)}],
                    "uncertain": False,
                }
            )

    result = package.path("board", "board.json")
    atomic_write_json(
        result,
        {
            "schema_version": 1,
            "stream": package.relative(source),
            "rois": rois,
            "crops": crops,
        },
    )
    shutil.rmtree(work, ignore_errors=True)

    manifest.stages["board"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "input_hash": sha256_file(source),
        "count": len(crops),
    }
    save_manifest(package, manifest)
    return result
