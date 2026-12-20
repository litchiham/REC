from __future__ import annotations

import io
import json
import shutil
import socket
import subprocess
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

from buaa_rec import asr, board, pipeline
from buaa_rec.acq.downloader import sha256_file
from buaa_rec.core.atomic import atomic_write_json
from buaa_rec.core.layout import LecturePackage
from buaa_rec.core.manifest import load_manifest, save_manifest, save_meta
from buaa_rec.core.models import CourseInfo, LectureInfo, Manifest, Meta, StreamEntry
from buaa_rec.llm import LlmConfig

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="需要 ffmpeg")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        content = json.dumps(
            {
                "sections": [
                    {
                        "heading": "测试小节",
                        "points": [
                            {
                                "text": "这是一段测试内容。",
                                "formula": "x^2 + 1",
                                "refs": [],
                                "uncertain": False,
                                "ai_supplement": False,
                            }
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        )
        body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def mock_llm():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()


def _make_video(path: Path, source: str, *, audio: bool = False) -> None:
    args = [FFMPEG, "-y", "-f", "lavfi", "-i", source]
    if audio:
        args += ["-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-shortest"]
    args += ["-t", "6", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(args, check=True, capture_output=True)


def _make_package(tmp_path: Path) -> LecturePackage:
    package = LecturePackage.create(tmp_path / "data", "cs101", "l01").ensure()
    save_meta(
        package,
        Meta(course=CourseInfo("cs101", "测试课"), lecture=LectureInfo("l01", "第一讲")),
    )
    teacher = package.path("raw", "teacher.mp4")
    ppt = package.path("raw", "ppt.mp4")
    _make_video(teacher, "testsrc2=size=320x240:rate=2", audio=True)
    _make_video(ppt, "testsrc=size=320x240:rate=2")
    manifest = Manifest(lecture_id="l01")
    for role, path in (("teacher", teacher), ("ppt", ppt)):
        manifest.upsert(
            StreamEntry(
                role=role,
                path=package.relative(path),
                status="complete",
                size=path.stat().st_size,
                sha256=sha256_file(path),
            )
        )
    save_manifest(package, manifest)
    board.add_roi(package, roi_id="r1", box=(0.0, 0.0, 1.0, 1.0))
    return package


def test_pipeline_end_to_end(tmp_path, mock_llm):
    package = _make_package(tmp_path)
    events: list[dict] = []
    options = pipeline.RunOptions(
        progress=events.append,
        asr_backend=asr.StubBackend(
            [
                {"start": 0.0, "end": 2.5, "text": "第一段课堂内容"},
                {"start": 2.5, "end": 5.5, "text": "第二段课堂内容"},
            ]
        ),
        fps=1.0,
        segment_seconds=3.0,
        llm_config=LlmConfig(base_url=mock_llm, api_key="test-key", max_retries=1),
    )

    results = pipeline.run(package, options=options)

    assert results["asr"] == "complete"
    assert results["slides"] == "complete"
    assert results["board"] == "complete"
    assert results["timeline"] == "complete"
    assert results["material"] == "complete"
    assert results["render"] == "complete"
    assert package.path("transcript", "transcript.json").exists()
    assert package.path("slides", "slides.json").exists()
    assert package.path("board", "board.json").exists()
    assert package.path("timeline.json").exists()
    markdown = package.path("material", "material.md").read_text(encoding="utf-8")
    assert "测试小节" in markdown
    assert "$$" in markdown
    assert "#t=" in markdown
    html = package.path("material", "index.html").read_text(encoding="utf-8")
    assert "<html" in html
    assert 'class="toc"' in html
    assert "<blockquote>" in html

    assert any(event.get("stage") == "asr" for event in events)
    assert any(
        event.get("stage") == "render" and event.get("status") == "complete"
        for event in events
    )


def test_recover_running_stage_with_output(tmp_path):
    from buaa_rec import webapi

    package = _make_package(tmp_path)
    atomic_write_json(
        package.path("transcript", "transcript.json"),
        {"schema_version": 1, "segments": []},
    )
    manifest = load_manifest(package)
    manifest.stages["asr"] = {"status": "running"}
    save_manifest(package, manifest)

    webapi.create_app(package.root.parents[1])

    assert load_manifest(package).stages["asr"]["status"] == "complete"


def test_recover_running_stage_without_output(tmp_path):
    from buaa_rec import webapi

    package = _make_package(tmp_path)
    manifest = load_manifest(package)
    manifest.stages["timeline"] = {"status": "running"}
    save_manifest(package, manifest)

    webapi.create_app(package.root.parents[1])

    record = load_manifest(package).stages["timeline"]
    assert record["status"] == "failed"
    assert "中断" in record["error"]


def test_webapi_lists_and_serves(tmp_path):
    import uvicorn

    from buaa_rec import webapi

    package = _make_package(tmp_path)
    package.path("slides", "s0001.png").write_bytes(b"png-slide")
    package.path("board", "b0001.png").write_bytes(b"png-board")
    material = package.path("material")
    (material / "assets" / "katex").mkdir(parents=True, exist_ok=True)
    (material / "assets" / "katex" / "katex.min.css").write_text(
        "body{color:#111}", encoding="utf-8"
    )
    (material / "assets" / "refs.js").write_text(
        "console.log('refs');", encoding="utf-8"
    )
    (material / "index.html").write_text(
        '<!doctype html><html><head>'
        '<link rel="stylesheet" href="assets/katex/katex.min.css">'
        "</head><body>"
        '<img src="../board/b0001.png">'
        '<script src="assets/refs.js"></script>'
        "</body></html>",
        encoding="utf-8",
    )
    app = webapi.create_app(package.root.parents[1])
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
    try:
        for _ in range(100):
            try:
                if requests.get(f"{base}/api/health", timeout=0.5).ok:
                    break
            except requests.RequestException:
                time.sleep(0.05)
        assert requests.get(f"{base}/api/health", timeout=5).json()["ok"] is True
        missing = requests.get(f"{base}/api/does-not-exist", timeout=5)
        assert missing.status_code == 404
        assert "application/json" in missing.headers.get("content-type", "")
        courses = requests.get(f"{base}/api/courses", timeout=5).json()
        assert courses == [{"course": "cs101", "title": "测试课", "lectures": 1}]
        lectures = requests.get(f"{base}/api/lectures?course=cs101", timeout=5).json()
        assert lectures and lectures[0]["lecture"] == "l01"
        detail = requests.get(f"{base}/api/lectures/cs101/l01", timeout=5).json()
        assert detail["meta"]["course"]["id"] == "cs101"
        files = requests.get(f"{base}/api/lectures/cs101/l01/files", timeout=5).json()
        assert any(item["path"] == "raw/teacher.mp4" for item in files)
        slides_zip = requests.get(
            f"{base}/api/lectures/cs101/l01/export/slides", timeout=5
        )
        assert slides_zip.status_code == 200
        assert slides_zip.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(slides_zip.content)) as archive:
            assert "slides/s0001.png" in archive.namelist()
        board_zip = requests.get(
            f"{base}/api/lectures/cs101/l01/export/board", timeout=5
        )
        assert board_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(board_zip.content)) as archive:
            assert "board/b0001.png" in archive.namelist()
        material_export = requests.get(
            f"{base}/api/lectures/cs101/l01/export/material", timeout=5
        )
        assert material_export.status_code == 200
        assert "text/html" in material_export.headers["content-type"]
        material_html = material_export.text
        assert "<style>" in material_html
        assert "data:image/png;base64," in material_html
        assert "console.log('refs');" in material_html
        assert 'href="assets/' not in material_html
        report = requests.get(
            f"{base}/api/lectures/cs101/l01/export/report", timeout=5
        )
        assert report.status_code == 200
        assert "课程资料报告" in report.text
        pack = requests.get(
            f"{base}/api/lectures/cs101/l01/export/pack", timeout=5
        )
        assert pack.status_code == 200
        with zipfile.ZipFile(io.BytesIO(pack.content)) as archive:
            names = archive.namelist()
            assert "report.md" in names
            assert "slides/s0001.png" in names
            assert "board/b0001.png" in names
            assert "meta.json" in names
            assert not any(name.startswith("raw/") for name in names)
        response = requests.get(
            f"{base}/api/lectures/cs101/l01/pkg/raw/teacher.mp4", timeout=5
        )
        assert response.status_code == 200
        assert response.headers.get("accept-ranges") == "bytes"

        ranged = requests.get(
            f"{base}/api/lectures/cs101/l01/pkg/raw/teacher.mp4",
            headers={"Range": "bytes=0-99"},
            timeout=5,
        )
        assert ranged.status_code == 206
        assert len(ranged.content) == 100
        assert ranged.headers["content-range"].startswith("bytes 0-99/")
        roi = requests.put(
            f"{base}/api/lectures/cs101/l01/roi",
            json={
                "id": "r1",
                "polygon": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]],
            },
            timeout=5,
        )
        assert roi.status_code == 200
        assert requests.get(f"{base}/api/lectures/cs101/l01/roi", timeout=5).json()[
            "rois"
        ][0]["id"] == "r1"

        video_bytes = package.path("raw", "ppt.mp4").read_bytes()
        created = requests.post(
            f"{base}/api/lectures",
            data={
                "course": "cs101",
                "course_title": "测试课",
                "lecture": "l02",
                "title": "第二讲",
            },
            files={"teacher": ("teacher.mp4", video_bytes, "video/mp4")},
            timeout=10,
        )
        assert created.status_code == 200
        assert created.json()["streams"] == 1
        after = requests.get(f"{base}/api/lectures?course=cs101", timeout=5).json()
        assert {item["lecture"] for item in after} == {"l01", "l02"}

        deleted = requests.delete(f"{base}/api/lectures/cs101/l02", timeout=5)
        assert deleted.status_code == 200
        assert not (package.root.parent / "cs101" / "l02").exists()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
