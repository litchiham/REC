"""REC Studio Lite：浏览全部课程、批量提取 PPT、批量导出 PPT。

独立运行：
    python rec_lite.py --port 8792

依赖：Python 3.10+、requests、Pillow、numpy、ffmpeg。
PPT 流地址解析复用 REC Studio 的 SPOC 会话（可通过 --session 指定）。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import numpy as np
from PIL import Image
import requests

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE / "web"
DEFAULT_DATA = HERE / "data"
DEFAULT_STUDIO_DATA = HERE.parent / "REC Studio" / "data"

SUB_INFO_URL = "https://classroom.msa.buaa.edu.cn/courseapi/v3/portal-home-setting/get-sub-info"
ORIGIN = "https://classroom.msa.buaa.edu.cn"

SAMPLE_FPS = 0.5
SAMPLE_WIDTH = 320
MIN_DIFF = 0.004
STABLE_DIFF = 0.0015
MEAN_DIFF_THRESHOLD = 16.0
COARSE_STEP = 25.0
SEEK_WORKERS = 8
FINAL_WORKERS = 4

TASKS: dict[str, dict[str, Any]] = {}
TASKS_LOCK = threading.Lock()
CATALOG_LOCK = threading.Lock()
EXTRACT_LOCK = threading.BoundedSemaphore(1)


def _ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise RuntimeError("找不到 ffmpeg，请安装或加入 PATH")
    return path


# ---------- 目录 ----------

_CATALOG_CACHE: dict[str, Any] = {}


def load_catalog(data_root: Path) -> dict[str, Any]:
    courses_path = data_root / "catalog" / "autumn2026_courses.csv"
    lectures_path = data_root / "catalog" / "autumn2026_lectures.csv"
    if not courses_path.exists() or not lectures_path.exists():
        raise RuntimeError(f"课程目录不存在：{courses_path} / {lectures_path}")
    signature = (courses_path.stat().st_mtime, lectures_path.stat().st_mtime)
    with CATALOG_LOCK:
        if _CATALOG_CACHE.get("signature") == signature:
            return _CATALOG_CACHE
        courses: list[dict[str, Any]] = []
        with courses_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                cid = (row.get("course_id") or "").strip()
                if not cid:
                    continue
                courses.append(
                    {
                        "course_id": cid,
                        "course_title": (row.get("course_title") or "").strip(),
                        "lecturers": (row.get("lecturers") or "").strip(),
                        "n": _int(row.get("n")),
                        "autumn_playback_count": _int(row.get("autumn_playback_count")),
                    }
                )
        lectures: dict[str, list[dict[str, Any]]] = {}
        with lectures_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                cid = (row.get("course_id") or "").strip()
                sid = (row.get("sub_id") or "").strip()
                if not cid or not sid:
                    continue
                lectures.setdefault(cid, []).append(
                    {
                        "course_id": cid,
                        "course_title": (row.get("course_title") or "").strip(),
                        "sub_id": sid,
                        "title": (row.get("title") or "").strip(),
                        "date": (row.get("date") or "").strip(),
                        "playback": (row.get("playback") or "0").strip() == "1",
                        "duration": _float(row.get("duration")),
                        "url": (row.get("url") or "").strip(),
                    }
                )
        for items in lectures.values():
            items.sort(key=lambda item: (item["date"], item["title"], item["sub_id"]))
        _CATALOG_CACHE.update(
            {
                "signature": signature,
                "courses": courses,
                "lectures": lectures,
                "by_id": {course["course_id"]: course for course in courses},
            }
        )
        return _CATALOG_CACHE


def _int(value: Any) -> int:
    try:
        return int(float(str(value).strip() or 0))
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def search_courses(
    catalog: dict[str, Any], query: str, limit: int = 40, offset: int = 0
) -> dict[str, Any]:
    terms = [term for term in query.casefold().split() if term]
    matched = []
    for course in catalog["courses"]:
        hay = " ".join(
            (course["course_title"], course["lecturers"], course["course_id"])
        ).casefold()
        if terms and not all(term in hay for term in terms):
            continue
        matched.append(course)
    matched.sort(
        key=lambda item: (
            -item["autumn_playback_count"],
            -item["n"],
            item["course_title"],
            item["course_id"],
        )
    )
    limit = max(1, min(200, limit))
    return {
        "total": len(matched),
        "limit": limit,
        "offset": max(0, offset),
        "items": matched[offset : offset + limit],
    }


# ---------- SPOC 会话与 PPT 地址 ----------

_SESSION_LOCK = threading.Lock()
_SESSION_CACHE: dict[str, Any] = {}


def load_spoc_session(session_path: Path) -> dict[str, Any]:
    with _SESSION_LOCK:
        key = str(session_path.resolve()) if session_path.exists() else ""
        if key and _SESSION_CACHE.get("path") == key:
            if _SESSION_CACHE.get("mtime") == session_path.stat().st_mtime:
                return _SESSION_CACHE["data"]
        if not session_path.exists():
            raise RuntimeError(
                f"找不到 SPOC 会话：{session_path}。请先登录 REC Studio 或指定 --session。"
            )
        data = json.loads(session_path.read_text(encoding="utf-8-sig"))
        _SESSION_CACHE.update(
            {"path": key, "mtime": session_path.stat().st_mtime, "data": data}
        )
        return data


def build_spoc_session(session_path: Path) -> requests.Session:
    data = load_spoc_session(session_path)
    http = requests.Session()
    for cookie in data.get("cookies") or []:
        if not isinstance(cookie, dict) or not cookie.get("name"):
            continue
        domain = str(cookie.get("domain") or "").lstrip(".")
        kwargs: dict[str, str] = {"path": str(cookie.get("path") or "/")}
        if domain:
            kwargs["domain"] = domain
        http.cookies.set(
            str(cookie["name"]), str(cookie.get("value") or ""), **kwargs
        )
    for name, value in (data.get("headers") or {}).items():
        if value is not None:
            http.headers[str(name)] = str(value)
    return http


def resolve_ppt_url(session_path: Path, course_id: str, sub_id: str) -> str:
    http = build_spoc_session(session_path)
    headers = {
        "Origin": ORIGIN,
        "Referer": f"{ORIGIN}/livingroom",
        "Accept": "application/json, text/plain, */*",
    }
    try:
        response = http.get(
            SUB_INFO_URL,
            params={"course_id": course_id, "sub_id": sub_id},
            headers=headers,
            timeout=(10, 60),
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"请求讲次信息失败：{exc}") from exc
    if response.status_code in (401, 403):
        raise RuntimeError("SPOC 会话无效或已过期，请重新登录 REC Studio")
    if response.status_code >= 400:
        raise RuntimeError(f"讲次接口返回 HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("讲次接口返回非 JSON") from exc
    return parse_ppt_url(payload)


def parse_ppt_url(payload: Any) -> str:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise RuntimeError("讲次接口数据为空")
    segments = data.get("segment_video_list")
    if isinstance(segments, dict):
        segments = list(segments.values())
    if isinstance(segments, list):
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            ppt_list = segment.get("ppt_list")
            if isinstance(ppt_list, dict):
                url = ppt_list.get("preview_url")
                if isinstance(url, str) and url:
                    return url
    videos = data.get("video_list")
    if isinstance(videos, dict):
        videos = list(videos.values())
    if isinstance(videos, list):
        for video in videos:
            if not isinstance(video, dict):
                continue
            url = str(video.get("preview_url") or "")
            low = url.lower()
            if url and ("/ppt" in low or "ppt202" in low):
                return url
    raise RuntimeError("该讲次没有 PPT 流")


# ---------- 去重 ----------

def _prepare(path: Path) -> tuple[np.ndarray, int]:
    image = Image.open(path).convert("L")
    small = np.asarray(image.resize((9, 8), Image.BILINEAR), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    gray = np.asarray(image.resize((64, 64), Image.BILINEAR), dtype=np.float32)
    return gray, value


def _diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.abs(a - b) > MEAN_DIFF_THRESHOLD))


def _hamming(a: int, b: int) -> int:
    return int((a ^ b).bit_count())


def group_frames(frames: list[Path], fps: float) -> list[tuple[float, float, int]]:
    """返回 (start, end, representative_index)。"""
    if not frames:
        return []
    interval = 1.0 / fps
    prepared = [_prepare(frame) for frame in frames]
    grays = [item[0] for item in prepared]
    hashes = [item[1] for item in prepared]
    states: list[tuple[float, float, int]] = []
    rep = 0
    start_idx = 0
    index = 1
    while index < len(frames):
        changed = (
            _hamming(hashes[rep], hashes[index]) > 5
            or _diff(grays[rep], grays[index]) >= MIN_DIFF
        )
        if changed:
            stable = index + 1 >= len(frames)
            if index + 1 < len(frames):
                next_changed = (
                    _hamming(hashes[rep], hashes[index + 1]) > 5
                    or _diff(grays[rep], grays[index + 1]) >= MIN_DIFF
                )
                stable = (
                    next_changed
                    and _diff(grays[index], grays[index + 1]) <= STABLE_DIFF
                )
            if stable:
                states.append(
                    (
                        start_idx * interval,
                        max(start_idx * interval, (index - 1) * interval),
                        index - 1,
                    )
                )
                rep = index
                start_idx = index
        index += 1
    states.append((start_idx * interval, len(frames) * interval, len(frames) - 1))
    merged: list[tuple[float, float, int]] = []
    for state in states:
        if merged and _diff(grays[merged[-1][2]], grays[state[2]]) < 0.15:
            prev = merged[-1]
            merged[-1] = (prev[0], state[1], state[2])
        else:
            merged.append(state)
    return merged


def probe_duration(url: str) -> float:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            url,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def _seek_frame(
    url: str,
    t: float,
    dest: Path,
    width: int,
    *,
    quality: str = "5",
    timeout: float = 60.0,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part" + dest.suffix)
    args = [
        _ffmpeg(),
        "-y",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, t):.3f}",
        "-i",
        url,
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-2",
    ]
    if dest.suffix.lower() in (".jpg", ".jpeg"):
        args += ["-q:v", quality]
    args.append(str(tmp))
    proc = subprocess.run(args, capture_output=True, timeout=timeout)
    if proc.returncode != 0 or not tmp.exists():
        raise RuntimeError(
            f"截帧失败 t={t:.1f}s：{proc.stderr.decode('utf-8', 'ignore')[:160]}"
        )
    tmp.replace(dest)


def _parallel_seek(
    url: str,
    times: list[float],
    dests: list[Path],
    width: int,
    workers: int,
    *,
    progress=None,
    label: str = "",
) -> None:
    done = 0
    lock = threading.Lock()
    errors: list[str] = []

    def task(index: int) -> None:
        nonlocal done
        try:
            _seek_frame(url, times[index], dests[index], width)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
            return
        with lock:
            done += 1
            if progress:
                progress(label, 100.0 * done / max(1, len(times)))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(task, range(len(times))))
    if errors and len(errors) >= max(1, len(times) // 2):
        raise RuntimeError(errors[0])


def _is_changed(
    gray: np.ndarray, digest: int, ref_gray: np.ndarray, ref_digest: int
) -> bool:
    return _hamming(ref_digest, digest) > 5 or _diff(ref_gray, gray) >= MIN_DIFF


def extract_ppt(
    data_root: Path,
    session_path: Path,
    course_id: str,
    sub_id: str,
    fps: float = SAMPLE_FPS,
    progress=None,
) -> dict[str, Any]:
    """远程 seek 抽帧去重，不下载原视频：粗扫 + 边界二分 + 高分辨率截取。"""
    url = resolve_ppt_url(session_path, course_id, sub_id)
    directory = lecture_dir(data_root, course_id, sub_id)
    slides_dir = directory / "slides"
    work = directory / ".work"
    if work.exists():
        shutil.rmtree(work)
    if progress:
        progress("探测时长", 3.0)
    duration = probe_duration(url)
    if duration <= 0:
        duration = 3600.0
    step = COARSE_STEP if duration <= 7200 else 60.0
    coarse_times = [index * step for index in range(int(duration // step) + 1)]
    if duration - coarse_times[-1] > 1.0:
        coarse_times.append(duration - 1.0)
    coarse_dir = work / "coarse"
    coarse_dests = [
        coarse_dir / f"c_{index:05d}.jpg" for index in range(len(coarse_times))
    ]
    if progress:
        progress(f"粗扫 {len(coarse_times)} 个时间点", 5.0)
    _parallel_seek(
        url,
        coarse_times,
        coarse_dests,
        SAMPLE_WIDTH,
        SEEK_WORKERS,
        progress=progress,
        label="粗扫",
    )
    coarse_prepared = [_prepare(path) for path in coarse_dests]
    coarse_states = group_frames(coarse_dests, 1.0 / step)
    if not coarse_states:
        raise RuntimeError("未抽到可用采样帧")
    if progress:
        progress(f"粗扫得到 {len(coarse_states)} 个状态，细化边界", 45.0)

    boundaries = [list(state) for state in coarse_states]
    pending: dict[int, tuple[float, float, int]] = {}
    for index in range(1, len(boundaries)):
        hi = boundaries[index][0]
        lo = max(0.0, hi - step)
        ref_idx = boundaries[index - 1][2]
        pending[index] = (lo, hi, ref_idx)
    rounds = 0
    mid_dir = work / "mid"
    while pending and rounds < 6:
        rounds += 1
        jobs = []
        for index, (lo, hi, ref_idx) in list(pending.items()):
            if hi - lo <= 2.0:
                boundaries[index][0] = hi
                del pending[index]
                continue
            mid = (lo + hi) / 2.0
            jobs.append((index, mid))
        if not jobs:
            break
        dests = [mid_dir / f"m_{index:05d}_{rounds}.jpg" for index, _ in jobs]
        times = [mid for _, mid in jobs]
        _parallel_seek(
            url,
            times,
            dests,
            SAMPLE_WIDTH,
            SEEK_WORKERS,
            progress=progress,
            label="细化边界",
        )
        for (index, mid), dest in zip(jobs, dests):
            lo, hi, ref_idx = pending[index]
            gray, digest = _prepare(dest)
            ref_gray, ref_digest = coarse_prepared[ref_idx]
            if _is_changed(gray, digest, ref_gray, ref_digest):
                hi = mid
            else:
                lo = mid
            pending[index] = (lo, hi, ref_idx)
            boundaries[index][0] = (lo + hi) / 2.0
    for index, (lo, hi, _ref_idx) in pending.items():
        boundaries[index][0] = hi if hi - lo <= 2.0 else (lo + hi) / 2.0

    final_states: list[tuple[float, int]] = []
    previous_prepared = None
    for index, (start, _end, rep) in enumerate(boundaries):
        rep_idx = int(min(len(coarse_dests) - 1, max(0, rep)))
        gray, digest = coarse_prepared[rep_idx]
        if previous_prepared is not None:
            ref_gray, ref_digest = previous_prepared
            if not _is_changed(gray, digest, ref_gray, ref_digest):
                continue
        state_start = 0.0 if index == 0 else float(start)
        final_states.append((round(state_start, 3), rep_idx))
        previous_prepared = (gray, digest)
    if not final_states:
        final_states = [(0.0, 0)]

    final_times = [start for start, _rep in final_states]
    extract_times = [coarse_times[rep] for _start, rep in final_states]
    if progress:
        progress(f"截取 {len(final_times)} 张高分辨率", 75.0)
    final_dir = work / "final"
    final_dests = [
        final_dir / f"s{number:04d}.png" for number in range(1, len(final_times) + 1)
    ]
    _parallel_seek(
        url,
        extract_times,
        final_dests,
        1920,
        FINAL_WORKERS,
        progress=progress,
        label="高分辨率",
    )

    if slides_dir.exists():
        shutil.rmtree(slides_dir)
    slides_dir.mkdir(parents=True, exist_ok=True)
    slides = []
    for number, (time_value, dest) in enumerate(
        zip(final_times, final_dests), start=1
    ):
        if not dest.exists():
            continue
        name = f"s{number:04d}.png"
        shutil.copyfile(dest, slides_dir / name)
        end = final_times[number] if number < len(final_times) else duration
        slides.append(
            {
                "id": f"s{number:04d}",
                "path": f"slides/{name}",
                "start": round(time_value, 3),
                "end": round(end, 3),
                "kind": "single",
            }
        )
    (directory / "slides.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "course_id": course_id,
                "sub_id": sub_id,
                "fps": fps,
                "source": "online",
                "slides": slides,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    shutil.rmtree(work, ignore_errors=True)
    if progress:
        progress(f"完成：{len(slides)} 张", 100.0)
    return {"count": len(slides)}


def lecture_dir(data_root: Path, course_id: str, sub_id: str) -> Path:
    return data_root / "courses" / course_id / sub_id


def slides_info(data_root: Path, course_id: str, sub_id: str) -> dict[str, Any]:
    directory = lecture_dir(data_root, course_id, sub_id)
    path = directory / "slides.json"
    if not path.exists():
        return {"extracted": False, "count": 0, "slides": []}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    slides = []
    for item in data.get("slides") or []:
        slides.append(
            {
                "id": item["id"],
                "start": item.get("start"),
                "end": item.get("end"),
                "kind": item.get("kind"),
                "file": Path(item["path"]).name,
            }
        )
    return {"extracted": True, "count": len(slides), "slides": slides}


def export_zip(data_root: Path, items: list[dict[str, str]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for item in items:
            course_id = item["course_id"]
            sub_id = item["sub_id"]
            directory = lecture_dir(data_root, course_id, sub_id)
            slides_json = directory / "slides.json"
            if not slides_json.exists():
                continue
            data = json.loads(slides_json.read_text(encoding="utf-8-sig"))
            for slide in data.get("slides") or []:
                file_path = directory / slide["path"]
                if file_path.is_file():
                    archive.write(
                        file_path,
                        arcname=f"{course_id}/{sub_id}/{slide['path']}",
                    )
            archive.write(slides_json, arcname=f"{course_id}/{sub_id}/slides.json")
    return buffer.getvalue()


# ---------- HTTP ----------

def make_handler(data_root: Path, session_path: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _send(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra: dict | None = None,
        ):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: Any):
            self._send(
                status,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return {}

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if parsed.path in ("/", "/index.html"):
                page = (WEB_DIR / "index.html").read_bytes()
                self._send(200, page, "text/html; charset=utf-8")
                return
            if parsed.path == "/api/health":
                self._json(200, {"ok": True})
                return
            if parsed.path == "/api/catalog/courses":
                try:
                    catalog = load_catalog(data_root)
                    result = search_courses(
                        catalog,
                        (query.get("q") or [""])[0],
                        int((query.get("limit") or ["40"])[0]),
                        int((query.get("offset") or ["0"])[0]),
                    )
                    self._json(200, result)
                except Exception as exc:  # noqa: BLE001
                    self._json(500, {"error": str(exc)})
                return
            if parsed.path.startswith("/api/catalog/courses/"):
                course_id = parsed.path.rsplit("/", 1)[-1]
                try:
                    catalog = load_catalog(data_root)
                    course = catalog["by_id"].get(course_id)
                    if course is None:
                        self._json(404, {"error": "课程不存在"})
                        return
                    lectures = []
                    for lecture in catalog["lectures"].get(course_id, []):
                        status = slides_info(data_root, course_id, lecture["sub_id"])
                        lectures.append(
                            {
                                **lecture,
                                "extracted": status["extracted"],
                                "slides_count": status["count"],
                            }
                        )
                    self._json(200, {"course": course, "lectures": lectures})
                except Exception as exc:  # noqa: BLE001
                    self._json(500, {"error": str(exc)})
                return
            if parsed.path == "/api/tasks":
                with TASKS_LOCK:
                    self._json(200, {"tasks": list(TASKS.values())})
                return
            if parsed.path.startswith("/api/tasks/"):
                task_id = parsed.path.rsplit("/", 1)[-1]
                with TASKS_LOCK:
                    task = TASKS.get(task_id)
                if task is None:
                    self._json(404, {"error": "任务不存在"})
                else:
                    self._json(200, task)
                return
            if parsed.path.startswith("/api/slides/"):
                parts = parsed.path.split("/")
                if len(parts) == 6:
                    course_id, sub_id, name = parts[3], parts[4], parts[5]
                    if re.match(r"^s\d+\.png$", name):
                        target = (
                            lecture_dir(data_root, course_id, sub_id)
                            / "slides"
                            / name
                        )
                        if target.is_file():
                            self._send(200, target.read_bytes(), "image/png")
                            return
                self._json(404, {"error": "文件不存在"})
                return
            if parsed.path.startswith("/api/lecture/"):
                parts = parsed.path.split("/")
                if len(parts) == 5:
                    course_id, sub_id = parts[3], parts[4]
                    self._json(200, slides_info(data_root, course_id, sub_id))
                    return
            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            body = self._body()
            if parsed.path == "/api/extract":
                items = body.get("items") or []
                if not items:
                    self._json(400, {"error": "items 不能为空"})
                    return
                task_id = uuid.uuid4().hex
                with TASKS_LOCK:
                    TASKS[task_id] = {
                        "id": task_id,
                        "status": "running",
                        "total": len(items),
                        "current": 0,
                        "percent": 0,
                        "detail": "排队",
                        "results": [],
                    }

                def run():
                    results = []
                    for index, item in enumerate(items, start=1):
                        course_id = str(item.get("course_id") or "")
                        sub_id = str(item.get("sub_id") or "")
                        with TASKS_LOCK:
                            TASKS[task_id].update(
                                {
                                    "current": index - 1,
                                    "detail": f"正在提取 {index}/{len(items)}：{course_id}/{sub_id}",
                                    "percent": (index - 1) / len(items) * 100,
                                }
                            )
                        try:
                            with EXTRACT_LOCK:
                                info = extract_ppt(
                                    data_root, session_path, course_id, sub_id
                                )
                            results.append(
                                {
                                    "course_id": course_id,
                                    "sub_id": sub_id,
                                    "status": "complete",
                                    "count": info["count"],
                                    "error": "",
                                }
                            )
                        except Exception as exc:  # noqa: BLE001
                            results.append(
                                {
                                    "course_id": course_id,
                                    "sub_id": sub_id,
                                    "status": "failed",
                                    "count": 0,
                                    "error": str(exc),
                                }
                            )
                        with TASKS_LOCK:
                            TASKS[task_id].update(
                                {
                                    "current": index,
                                    "percent": index / len(items) * 100,
                                    "results": list(results),
                                }
                            )
                    failed = sum(1 for r in results if r["status"] != "complete")
                    with TASKS_LOCK:
                        TASKS[task_id].update(
                            {
                                "status": "partial" if failed else "complete",
                                "detail": f"完成：{len(results) - failed}/{len(results)} 成功",
                                "results": list(results),
                            }
                        )

                threading.Thread(target=run, daemon=True).start()
                self._json(200, {"task_id": task_id})
                return
            if parsed.path == "/api/export":
                items = body.get("items") or []
                if not items:
                    self._json(400, {"error": "items 不能为空"})
                    return
                try:
                    payload = export_zip(data_root, items)
                except Exception as exc:  # noqa: BLE001
                    self._json(500, {"error": str(exc)})
                    return
                self._send(
                    200,
                    payload,
                    "application/zip",
                    {
                        "Content-Disposition": 'attachment; filename="rec_lite_ppt.zip"'
                    },
                )
                return
            self._json(404, {"error": "not found"})

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="REC Studio Lite")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8792)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="Lite 数据目录")
    parser.add_argument(
        "--session",
        type=Path,
        default=DEFAULT_STUDIO_DATA / "spoc_session.json",
        help="SPOC 会话文件（默认复用 REC Studio 的 spoc_session.json）",
    )
    args = parser.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)
    handler = make_handler(args.data, args.session)
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"REC Studio Lite: http://{args.host}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
