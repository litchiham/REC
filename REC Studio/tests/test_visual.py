from __future__ import annotations

from PIL import Image, ImageDraw

from buaa_rec import visual


def _frame(path, *, box=None):
    image = Image.new("L", (100, 100), 255)
    if box:
        ImageDraw.Draw(image).rectangle(box, fill=0)
    image.save(path)
    return path


def test_group_frames_merges_identical(tmp_path):
    frames = [_frame(tmp_path / f"f{i}.png") for i in range(3)]
    states = visual.group_frames(frames, fps=1.0)
    assert len(states) == 1
    assert states[0].start == 0.0
    assert states[0].end == 3.0


def test_group_frames_accepts_persistent_change(tmp_path):
    frames = [
        _frame(tmp_path / "a.png"),
        _frame(tmp_path / "b.png"),
        _frame(tmp_path / "c.png", box=(10, 10, 60, 60)),
        _frame(tmp_path / "d.png", box=(10, 10, 60, 60)),
    ]
    states = visual.group_frames(frames, fps=1.0, min_diff=0.002)
    assert len(states) == 2
    assert states[0].start == 0.0
    assert states[1].start == 2.0
    # 每个状态取最后一个稳定帧，而不是第一个（动画可能逐条出现）
    assert states[0].representative == 1
    assert states[1].representative == 3


def test_group_frames_ignores_transient_change(tmp_path):
    frames = [
        _frame(tmp_path / "a.png"),
        _frame(tmp_path / "b.png", box=(10, 10, 14, 14)),
        _frame(tmp_path / "c.png"),
    ]
    states = visual.group_frames(frames, fps=1.0, min_diff=0.0001)
    assert len(states) == 1


def test_merge_similar_states_merges_noise_but_keeps_real_change(tmp_path):
    frames = [
        _frame(tmp_path / "a.png"),
        _frame(tmp_path / "b.png", box=(10, 10, 14, 14)),
        _frame(tmp_path / "c.png", box=(10, 10, 60, 60)),
    ]
    states = [
        visual.FrameState(0.0, 1.0, 0, [0]),
        visual.FrameState(1.0, 2.0, 1, [1]),
        visual.FrameState(2.0, 3.0, 2, [2]),
    ]
    merged = visual.merge_similar_states(states, frames, threshold=0.15)
    assert len(merged) == 2
    assert merged[0].start == 0.0
    assert merged[0].end == 2.0
    assert merged[1].start == 2.0


def test_crop_image(tmp_path):
    src = _frame(tmp_path / "src.png", box=(0, 0, 50, 50))
    dest = tmp_path / "crop.png"
    visual.crop_image(src, dest, (0.1, 0.1, 0.5, 0.5))
    with Image.open(dest) as image:
        assert image.size == (40, 40)


def test_polygon_bbox():
    assert visual.polygon_bbox([[0.2, 0.1], [0.8, 0.1], [0.8, 0.9], [0.2, 0.9]]) == (
        0.2,
        0.1,
        0.8,
        0.9,
    )
