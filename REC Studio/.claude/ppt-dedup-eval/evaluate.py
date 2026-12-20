from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, r"d:\Project\Buaa_Class_REC\REC Studio\src")
from buaa_rec import visual  # noqa: E402

FRAMES_DIR = Path(
    sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\Lenovo\AppData\Local\Temp\ppt_gt\frames"
)
GT_PATH = Path(
    sys.argv[2]
    if len(sys.argv) > 2
    else r"d:\Project\Buaa_Class_REC\REC Studio\.claude\ppt-dedup-eval\gt.json"
)
FRAMES = sorted(FRAMES_DIR.glob("*.png"))
GT = json.loads(GT_PATH.read_text(encoding="utf-8"))
OFFSET = float(GT["window_seconds"][0])
GT_STARTS = [float(item["start"]) for item in GT["states"]]


def starts(states) -> list[float]:
    return [OFFSET + float(state.start) for state in states]


def score(predicted: list[float], tolerance: float = 2.0) -> dict:
    """贪心匹配预测切换点到真值切换点。"""
    unmatched = list(GT_STARTS)
    matched = 0
    for value in predicted:
        if not unmatched:
            break
        nearest = min(unmatched, key=lambda item: abs(item - value))
        if abs(nearest - value) <= tolerance:
            unmatched.remove(nearest)
            matched += 1
    precision = matched / max(1, len(predicted))
    recall = matched / max(1, len(GT_STARTS))
    f1 = 2 * precision * recall / max(1e-9, precision + recall)
    return {
        "pred": len(predicted),
        "matched": matched,
        "precision": round(precision, 2),
        "recall": round(recall, 2),
        "f1": round(f1, 2),
    }


def merge_near(states, crop, threshold):
    """合并代表帧差异很小的相邻状态。"""
    if not states:
        return states
    merged = [states[0]]
    for state in states[1:]:
        left = merged[-1]
        diff = visual.diff_ratio(
            FRAMES[left.representative],
            FRAMES[state.representative],
            crop=crop,
        )
        if diff < threshold:
            merged[-1] = visual.FrameState(
                start=left.start,
                end=state.end,
                representative=state.representative,
                indices=left.indices + state.indices,
            )
        else:
            merged.append(state)
    return merged


def run_variant(
    name: str,
    *,
    crop=None,
    min_diff: float = 0.004,
    stable_diff: float = 0.0015,
    max_hamming: int = 5,
    merge: float | None = None,
):
    states = visual.group_frames(
        FRAMES,
        fps=1.0,
        crop=crop,
        min_diff=min_diff,
        stable_diff=stable_diff,
        max_hamming=max_hamming,
    )
    if merge is not None:
        states = merge_near(states, crop, merge)
    result = score(starts(states))
    print(
        f"{name:36s} states={result['pred']:3d} matched={result['matched']} "
        f"P={result['precision']:.2f} R={result['recall']:.2f} F1={result['f1']:.2f}"
    )
    return states


print("GT states:", len(GT_STARTS), GT_STARTS)
run_variant("baseline current")
run_variant("crop 2%-96%", crop=(0.0, 0.02, 1.0, 0.96))
run_variant("crop 0%-93% (taskbar)", crop=(0.0, 0.0, 1.0, 0.93))
run_variant("crop 5%-95%", crop=(0.05, 0.05, 0.95, 0.95))
run_variant("min_diff 0.010", min_diff=0.010)
run_variant("min_diff 0.020", min_diff=0.020)
run_variant("min_diff 0.030", min_diff=0.030)
run_variant("stable_diff 0.005", stable_diff=0.005)
run_variant("stable_diff 0.010", stable_diff=0.010)
run_variant("hamming 0", max_hamming=0)
run_variant("hamming 8", max_hamming=8)
run_variant("baseline + merge 0.01", merge=0.01)
run_variant("baseline + merge 0.02", merge=0.02)
run_variant("baseline + merge 0.05", merge=0.05)
run_variant("baseline + merge 0.10", merge=0.10)
run_variant("baseline + merge 0.15", merge=0.15)
run_variant("baseline + merge 0.20", merge=0.20)
run_variant("crop + merge 0.02", crop=(0.0, 0.02, 1.0, 0.96), merge=0.02)
run_variant("min_diff .02 + merge .02", min_diff=0.020, merge=0.02)
