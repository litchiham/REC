from __future__ import annotations

import csv
from pathlib import Path

import pytest
import requests

from buaa_rec import webapi
from buaa_rec.catalog import Catalog, CatalogError


def _write_catalog(root: Path) -> None:
    directory = root / "catalog"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "autumn2026_courses.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "course_id",
                "course_title",
                "lecturers",
                "n",
                "autumn_n",
                "playback_count",
                "autumn_playback_count",
                "first_autumn_date",
                "last_autumn_date",
                "autumn_duration_hours",
            ]
        )
        writer.writerow(
            ["154930", "俄语二外(1)", "王蓉", "16", "16", "12", "12", "2026-09-10", "2026-12-03", "19.8"]
        )
        writer.writerow(
            ["161450", "形势与政策（3）", "张绍丽", "1", "1", "1", "1", "2026-10-21", "2026-10-21", "1.6"]
        )
    with (directory / "autumn2026_lectures.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "course_id",
                "course_title",
                "sub_id",
                "title",
                "date",
                "is_autumn",
                "playback",
                "duration",
                "url",
            ]
        )
        writer.writerow(
            [
                "154930",
                "俄语二外(1)",
                "6099806",
                "第1周星期4第11,12节",
                "2026-09-10",
                "1",
                "1",
                "5939",
                "https://example.test/teacher.mp4",
            ]
        )
        writer.writerow(
            [
                "154930",
                "俄语二外(1)",
                "6099807",
                "第2周星期4第11,12节",
                "2026-09-17",
                "1",
                "0",
                "",
                "",
            ]
        )


def test_catalog_search_and_lectures(tmp_path):
    _write_catalog(tmp_path)
    catalog = Catalog(tmp_path)
    result = catalog.search_courses("俄语")
    assert result["total"] == 1
    course = result["items"][0]
    assert course["course_id"] == "154930"
    assert course["course_title"] == "俄语二外(1)"
    lectures = catalog.lectures("154930")
    assert [item["sub_id"] for item in lectures] == ["6099806", "6099807"]
    assert catalog.lecture("154930", "6099806")["playback"] is True
    assert catalog.lecture("154930", "6099807")["url"] == ""
    assert catalog.search_courses("1549")["total"] == 1


def test_catalog_merge_refresh_adds_and_persists(tmp_path):
    _write_catalog(tmp_path)
    catalog = Catalog(tmp_path)
    stats = catalog.merge_refresh(
        "154930",
        "俄语二外(1)",
        [
            {
                "sub_id": "6099808",
                "title": "新回放",
                "date": "2026-12-10",
                "playback": True,
                "duration": 100.0,
                "url": "https://example.test/new.mp4",
            }
        ],
    )
    assert stats["added"] == 1
    items = catalog.lectures("154930")
    assert any(item["sub_id"] == "6099808" for item in items)
    assert Catalog(tmp_path).lecture("154930", "6099808")["url"] == "https://example.test/new.mp4"


def test_catalog_missing_directory(tmp_path):
    catalog = Catalog(tmp_path)
    with pytest.raises(CatalogError):
        catalog.search_courses("")


def _serve(app):
    import socket
    import threading
    import time

    import uvicorn

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if requests.get(f"{base}/api/health", timeout=0.5).ok:
                break
        except requests.RequestException:
            time.sleep(0.05)
    return server, thread, base


def test_catalog_webapi_search_and_frame(tmp_path, monkeypatch):
    _write_catalog(tmp_path)
    app = webapi.create_app(tmp_path)
    server, thread, base = _serve(app)
    try:
        response = requests.get(
            f"{base}/api/catalog/courses", params={"q": "俄语"}, timeout=5
        )
        assert response.status_code == 200
        assert response.json()["total"] == 1
        course = requests.get(
            f"{base}/api/catalog/courses/154930", timeout=5
        ).json()
        assert len(course["lectures"]) == 2

        from buaa_rec import media

        def fake_frame(url, t, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"jpeg")
            return dest

        monkeypatch.setattr(media, "extract_remote_frame_at", fake_frame)
        frame = requests.get(
            f"{base}/api/catalog/frame",
            params={
                "course_id": "154930",
                "sub_id": "6099806",
                "t": 10,
                "kind": "teacher",
            },
            timeout=5,
        )
        assert frame.status_code == 200
        assert frame.headers["content-type"] == "image/jpeg"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
