"""图像比较、去重、ROI 裁剪。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

Box = tuple[float, float, float, float]


def _gray(path: Path, crop: Box | None = None, size: tuple[int, int] = (64, 64)) -> np.ndarray:
    image = Image.open(path).convert("L")
    if crop is not None:
        width, height = image.size
        image = image.crop(
            (
                int(crop[0] * width),
                int(crop[1] * height),
                int(crop[2] * width),
                int(crop[3] * height),
            )
        )
    return np.asarray(image.resize(size, Image.BILINEAR), dtype=np.float32)


def _gray_and_hash(
    path: Path,
    crop: Box | None = None,
    size: tuple[int, int] = (64, 64),
) -> tuple[np.ndarray, int]:
    """一次打开图片，同时得到分组用灰度数组和 dHash。"""
    image = Image.open(path).convert("L")
    if crop is not None:
        width, height = image.size
        image = image.crop(
            (
                int(crop[0] * width),
                int(crop[1] * height),
                int(crop[2] * width),
                int(crop[3] * height),
            )
        )
    small = np.asarray(
        image.resize((9, 8), Image.BILINEAR), dtype=np.int16
    )
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    gray = np.asarray(
        image.resize(size, Image.BILINEAR), dtype=np.float32
    )
    return gray, value


def diff_ratio(a: Path, b: Path, *, crop: Box | None = None, threshold: float = 16.0) -> float:
    left = _gray(a, crop)
    right = _gray(b, crop)
    return float(np.mean(np.abs(left - right) > threshold))


def dhash(path: Path, *, crop: Box | None = None) -> int:
    image = Image.open(path).convert("L")
    if crop is not None:
        width, height = image.size
        image = image.crop(
            (
                int(crop[0] * width),
                int(crop[1] * height),
                int(crop[2] * width),
                int(crop[3] * height),
            )
        )
    image = image.resize((9, 8), Image.BILINEAR)
    array = np.asarray(image, dtype=np.int16)
    bits = (array[:, 1:] > array[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value


def hamming(a: int, b: int) -> int:
    return int((a ^ b).bit_count())


def polygon_bbox(polygon: list[list[float]]) -> Box:
    xs = [float(point[0]) for point in polygon]
    ys = [float(point[1]) for point in polygon]
    return (min(xs), min(ys), max(xs), max(ys))


def crop_image(src: Path, dest: Path, box: Box) -> Path:
    image = Image.open(src)
    width, height = image.size
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.crop(
        (
            int(box[0] * width),
            int(box[1] * height),
            int(box[2] * width),
            int(box[3] * height),
        )
    ).save(dest)
    return dest


@dataclass
class FrameState:
    start: float
    end: float
    representative: int
    indices: list[int]


def merge_similar_states(
    states: list[FrameState],
    frames: list[Path],
    *,
    crop: Box | None = None,
    threshold: float = 0.15,
) -> list[FrameState]:
    """合并代表帧差异很小的相邻状态。

    只用于删除“同一屏幕状态内的鼠标/通知/压缩噪声”造成的伪切换；
    差异达到阈值的相邻状态仍保留。
    """
    if not states:
        return []
    merged = [states[0]]
    for state in states[1:]:
        left = merged[-1]
        diff = diff_ratio(
            frames[left.representative],
            frames[state.representative],
            crop=crop,
        )
        if diff < threshold:
            merged[-1] = FrameState(
                start=left.start,
                end=state.end,
                representative=state.representative,
                indices=left.indices + state.indices,
            )
        else:
            merged.append(state)
    return merged


def group_frames(
    frames: list[Path],
    *,
    fps: float = 1.0,
    crop: Box | None = None,
    max_hamming: int = 5,
    min_diff: float = 0.004,
    stable_diff: float = 0.0015,
    progress: Callable[[int, int], None] | None = None,
) -> list[FrameState]:
    """把连续帧合并为稳定状态。

    变化只有在下一帧仍然存在时才被接受，用于过滤鼠标/光标这类瞬时扰动。
    """
    if not frames:
        return []
    interval = 1.0 / fps
    times = [index * interval for index in range(len(frames))]
    # 每帧只打开一次：分组用灰度和 dHash 同时得到。
    prepared = [_gray_and_hash(frame, crop=crop) for frame in frames]
    grays = [item[0] for item in prepared]
    hashes = [item[1] for item in prepared]

    def frame_diff(left: int, right: int) -> float:
        return float(np.mean(np.abs(grays[left] - grays[right]) > 16.0))

    states: list[FrameState] = []
    representative = 0
    group_start = 0
    index = 1
    progress_step = max(100, len(frames) // 20)

    while index < len(frames):
        if progress is not None and index % progress_step == 0:
            progress(index, len(frames))
        changed = (
            hamming(hashes[representative], hashes[index]) > max_hamming
            or frame_diff(representative, index) >= min_diff
        )
        if changed:
            stable = index + 1 >= len(frames)
            if index + 1 < len(frames):
                next_changed = (
                    hamming(hashes[representative], hashes[index + 1]) > max_hamming
                    or frame_diff(representative, index + 1) >= min_diff
                )
                stable = next_changed and (
                    frame_diff(index, index + 1) <= stable_diff
                )
            if stable:
                end_time = max(times[group_start], times[index] - interval)
                states.append(
                    FrameState(
                        start=times[group_start],
                        end=end_time,
                        representative=index - 1,
                        indices=list(range(group_start, index)),
                    )
                )
                representative = index
                group_start = index
        index += 1

    states.append(
        FrameState(
            start=times[group_start],
            end=times[-1] + interval,
            representative=len(frames) - 1,
            indices=list(range(group_start, len(frames))),
        )
    )
    if progress is not None:
        progress(len(frames), len(frames))
    return states
