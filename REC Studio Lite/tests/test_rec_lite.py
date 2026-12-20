from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

import pytest

import rec_lite


def _write_catalog(root: Path) -> None:
    directory = root / "catalog"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "autumn2026_courses.csv").open("w", encoding="utf-8-sig", newline="") as h:
        w = csv.writer(h)
        w.writerow(["course_id", "course_title", "lecturers", "n", "autumn_n", "playback_count", "autumn_playback_count", "first_autumn_date", "last_autumn_date", "autumn_duration_hours"])
        w.writerow(["160718", "数字电子学", "张三", "8", "8", "7", "7", "2026-09-01", "2026-12-01", "20"])
        w.writerow(["154930", "俄语二外(1)", "王蓉", "16", "16", "12", "12", "2026-09-10", "2026-12-03", "19.8"])
    with (directory / "autumn2026_lectures.csv").open("w", encoding="utf-8-sig", newline="") as h:
        w = csv.writer(h)
        w.writerow(["course_id", "course_title", "sub_id", "title", "date", "is_autumn", "playback", "duration", "url"])
        w.writerow(["160718", "数字电子学", "5979018", "第5周星期4第2,3节", "2026-10-08", "1", "1", "2951", "https://example.test/t.mp4"])
        w.writerow(["160718", "数字电子学", "5979019", "第6周星期4第2,3节", "2026-10-15", "1", "0", "", ""])


def test_search_and_catalog(tmp_path):
    _write_catalog(tmp_path)
    catalog = rec_lite.load_catalog(tmp_path)
    result = rec_lite.search_courses(catalog, "数字")
    assert result["total"] == 1
    assert result["items"][0]["course_id"] == "160718"
    assert len(catalog["lectures"]["160718"]) == 2
    assert catalog["lectures"]["160718"][0]["playback"] is True


def test_parse_ppt_url_prefers_segment_ppt_list():
    payload = {
        "data": {
            "segment_video_list": [
                {"ppt_list": {"preview_url": "https://example.test/ppt.mp4"}}
            ]
        }
    }
    assert rec_lite.parse_ppt_url(payload) == "https://example.test/ppt.mp4"


def test_parse_ppt_url_falls_back_to_video_list():
    payload = {
        "data": {
            "video_list": [
                {"preview_url": "https://example.test/teache/x.mp4"},
                {"preview_url": "https://example.test/ppt2026/x.mp4"},
            ]
        }
    }
    assert rec_lite.parse_ppt_url(payload) == "https://example.test/ppt2026/x.mp4"


def test_parse_ppt_url_raises_when_no_ppt():
    with pytest.raises(RuntimeError):
        rec_lite.parse_ppt_url({"data": {"video_list": [{"preview_url": "https://x/teache.mp4"}]}})


def test_group_frames_merges_identical_and_change(tmp_path):
    from PIL import Image, ImageDraw

    frames = []
    for i in range(4):
        image = Image.new("L", (100, 100), 255)
        if i >= 2:
            ImageDraw.Draw(image).rectangle((10, 10, 60, 60), fill=0)
        path = tmp_path / f"f{i}.png"
        image.save(path)
        frames.append(path)
    states = rec_lite.group_frames(frames, fps=1.0)
    assert len(states) == 2
    assert states[0][2] == 1
    assert states[1][2] == 3


def test_export_zip_contains_slides(tmp_path):
    directory = tmp_path / "courses" / "160718" / "5979018"
    (directory / "slides").mkdir(parents=True)
    (directory / "slides" / "s0001.png").write_bytes(b"png")
    (directory / "slides.json").write_text(
        json.dumps({"slides": [{"id": "s0001", "path": "slides/s0001.png"}]}),
        encoding="utf-8",
    )
    payload = rec_lite.export_zip(tmp_path, [{"course_id": "160718", "sub_id": "5979018"}])
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = archive.namelist()
    assert "160718/5979018/slides/s0001.png" in names
    assert "160718/5979018/slides.json" in names
