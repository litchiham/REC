"""本地 WebUI 后端（FastAPI）。仅监听 127.0.0.1。"""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

import requests
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import __version__, asr, board, catalog, media, pipeline, slides, visual
from .acq.downloader import Downloader
from .acq.session import Session, parse_cookie_string
from .core.atomic import atomic_write_bytes, atomic_write_json
from .core.errors import BuaaRecError, ConfigError, DownloadCancelled
from .core.layout import LecturePackage
from .core.manifest import load_manifest, load_meta, save_manifest, save_meta
from .core.models import CourseInfo, LectureInfo, Manifest, Meta, StreamEntry, now_iso
from .llm import LlmConfig
from .spoc_msa import (
    SpocAuthError,
    SpocError,
    SpocMsaClient,
    extract_course_id,
    import_lecture,
    load_endpoints,
    load_spoc_session,
    parse_curl_headers,
    save_spoc_session,
)
from .sso import (
    SsoAuthError,
    SsoCaptchaRequired,
    SsoClient,
    SsoError,
    load_sso_endpoints,
)

logger = logging.getLogger(__name__)


class RunRequest(BaseModel):
    stages: list[str] | None = None
    force: bool = False
    backend: str | None = None
    stub_json: str | None = None
    fps: float = 1.0
    segment_seconds: float = 180.0
    max_segments: int | None = None
    chapterized: bool = False
    repair: bool = True
    repair_workers: int = 8


class RoiRequest(BaseModel):
    id: str
    label: str = ""
    box: list[float] | None = None
    polygon: list[list[float]] | None = None


class ConfigRequest(BaseModel):
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    api_key: str | None = None


class StorageRequest(BaseModel):
    root: str


class SpocSessionRequest(BaseModel):
    cookie: str = ""
    headers: dict[str, str] = {}
    curl: str = ""


class SpocImportRequest(BaseModel):
    course: str
    lecture: str
    title: str = ""
    course_title: str = ""


class SpocBuildRequest(BaseModel):
    course: str
    lecture: str
    title: str = ""
    course_title: str = ""
    roi: RoiRequest | None = None
    backend: str | None = None
    fps: float = 1.0
    segment_seconds: float = 180.0
    chapterized: bool = True
    repair: bool = True
    repair_workers: int = 8
    skip_board: bool = False


class SpocLoginRequest(BaseModel):
    username: str
    password: str


class CatalogCaptureRequest(BaseModel):
    course_id: str
    sub_id: str
    title: str = ""
    course_title: str = ""
    fps: float = 0.5


class CatalogBatchItem(BaseModel):
    course_id: str
    sub_id: str
    title: str = ""
    course_title: str = ""
    roi: list[list[float]] | None = None


class CatalogBatchRequest(BaseModel):
    items: list[CatalogBatchItem]
    mode: str = "ppt"
    fps: float = 0.5


def _config_path(root: Path) -> Path:
    return root / "config.json"


def _load_config(root: Path) -> dict[str, Any]:
    path = _config_path(root)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_config(root: Path, data: dict[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = _config_path(root)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _package(root: Path, course: str, lecture: str) -> LecturePackage:
    package = LecturePackage.create(root, course, lecture)
    if not package.meta_path.exists():
        raise HTTPException(status_code=404, detail="讲次不存在")
    return package


def _file_response(path: Path, request: Request) -> Response:
    """支持 Range 的文件响应，浏览器才能拖动视频进度。"""
    size = path.stat().st_size
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    headers = {"Accept-Ranges": "bytes"}
    range_header = request.headers.get("range")
    if not range_header:
        def stream() -> Any:
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(1 << 20)
                    if not chunk:
                        break
                    yield chunk

        headers["Content-Length"] = str(size)
        return StreamingResponse(stream(), media_type=media_type, headers=headers)

    match = re.match(r"bytes=(\d*)-(\d*)", range_header)
    if not match:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    start = int(match.group(1) or 0)
    end = int(match.group(2)) if match.group(2) else size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )
    length = end - start + 1

    def stream_range() -> Any:
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(1 << 20, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers.update(
        {
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
        }
    )
    return StreamingResponse(
        stream_range(), status_code=206, media_type=media_type, headers=headers
    )


async def _save_upload(upload: UploadFile, target: Path) -> tuple[int, str]:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f"{target.stem}.part{target.suffix}")
    digest = hashlib.sha256()
    size = 0
    try:
        with part.open("wb") as handle:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, target)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return size, digest.hexdigest()


_STAGE_OUTPUTS = {
    "asr": "transcript/transcript.json",
    "slides": "slides/slides.json",
    "board": "board/board.json",
    "repair": "transcript/transcript.repaired.json",
    "timeline": "timeline.json",
    "material": "material/material.md",
    "render": "material/index.html",
}


def _recover_packages(root: Path) -> None:
    """进程退出后恢复中间态：有产物则 complete，否则 failed。"""
    for manifest_path in root.glob("*/*/manifest.json"):
        package = LecturePackage(manifest_path.parent)
        try:
            manifest = load_manifest(package)
        except BuaaRecError:
            continue
        changed = False
        for stage, record in list(manifest.stages.items()):
            if not isinstance(record, dict) or record.get("status") != "running":
                continue
            output = _STAGE_OUTPUTS.get(stage)
            if output and package.path(output).exists():
                record["status"] = "complete"
            else:
                record["status"] = "failed"
                record["error"] = "上次运行中断（进程退出）"
            record["updated_at"] = now_iso()
            changed = True
        for stream in manifest.streams:
            if stream.status == "downloading":
                stream.status = "failed"
                changed = True
        if changed:
            save_manifest(package, manifest)


def _data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _standalone_material(package: LecturePackage, source: Path) -> str:
    """把 material/index.html 内联为单文件 HTML。"""
    material = package.path("material")
    html = source.read_text(encoding="utf-8")
    html = re.sub(
        r'<meta\s+http-equiv=["\']Content-Security-Policy["\'][^>]*>',
        "",
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    def inline_link(match: re.Match) -> str:
        href = match.group(1)
        if not href.startswith("assets/"):
            return match.group(0)
        css_path = (material / href).resolve()
        if not css_path.is_file():
            raise HTTPException(status_code=500, detail=f"教案样式缺失：{href}")
        css = css_path.read_text(encoding="utf-8")

        def inline_font(font_match: re.Match) -> str:
            value = font_match.group(1).strip().strip("\"'")
            if value.startswith(("data:", "http:", "https:")):
                return font_match.group(0)
            font_path = (css_path.parent / value).resolve()
            if not font_path.is_file():
                raise HTTPException(
                    status_code=500, detail=f"教案字体缺失：{value}"
                )
            return f"url({_data_uri(font_path)})"

        css = re.sub(r"url\(([^)]+)\)", inline_font, css)
        return f"<style>\n{css}\n</style>"

    html = re.sub(
        r'<link\b[^>]*href=["\']([^"\']+)["\'][^>]*>',
        inline_link,
        html,
        flags=re.IGNORECASE,
    )

    def inline_script(match: re.Match) -> str:
        src = match.group(1)
        if not src.startswith("assets/"):
            return match.group(0)
        script_path = (material / src).resolve()
        if not script_path.is_file():
            raise HTTPException(status_code=500, detail=f"教案脚本缺失：{src}")
        return "<script>\n" + script_path.read_text(encoding="utf-8") + "\n</script>"

    html = re.sub(
        r'<script\b[^>]*src=["\']([^"\']+)["\'][^>]*>\s*</script>',
        inline_script,
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    def inline_image(match: re.Match) -> str:
        attribute, value = match.group(1), match.group(2)
        target = (material / value).resolve()
        try:
            target.relative_to(package.root.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=500, detail="教案图片路径越界") from exc
        if not target.is_file():
            raise HTTPException(status_code=500, detail=f"教案图片缺失：{value}")
        return f'{attribute}="{_data_uri(target)}"'

    html = re.sub(
        r'(src|data-src)=["\'](\.\./(?:board|slides)/[^"\']+)["\']',
        inline_image,
        html,
        flags=re.IGNORECASE,
    )
    return html


def _lecture_report(package: LecturePackage) -> str:
    """生成单讲次报告，供报告导出和 Pack 内使用。"""
    try:
        meta = load_meta(package)
        manifest = load_manifest(package)
    except BuaaRecError:
        meta = None
        manifest = None
    lines = ["# 课程资料报告", ""]
    if meta is not None:
        lines += [
            f"- 课程：{meta.course.title}（{meta.course.id}）",
            f"- 讲次：{meta.lecture.title}（{meta.lecture.id}）",
            f"- 语言：{meta.language}",
        ]
    else:
        lines.append("- 元数据：缺失")
    if manifest is not None:
        lines += ["", "## 阶段状态", "", "| 阶段 | 状态 | 数量 | 错误 |", "|---|---|---|---|"]
        for stage, record in manifest.stages.items():
            if not isinstance(record, dict):
                continue
            count = record.get("count")
            if count is None and isinstance(record.get("segments"), int):
                count = record.get("segments")
            lines.append(
                f"| {stage} | {record.get('status', '')} | "
                f"{count if count is not None else '-'} | "
                f"{str(record.get('error', '') or '').replace('|', '/')} |"
            )
        lines += ["", "## 资源流", "", "| 流 | 状态 | 大小 | 路径 |", "|---|---|---|---|"]
        for stream in manifest.streams:
            lines.append(
                f"| {stream.role} | {stream.status} | {stream.size or '-'} | {stream.path} |"
            )
    lines += ["", "## 产物统计", ""]
    report_counts = [
        ("slides/slides.json", "PPT 状态"),
        ("board/board.json", "板书状态"),
        ("transcript/transcript.json", "原始转录段"),
        ("transcript/transcript.repaired.json", "修复转录段"),
    ]
    for relative, label in report_counts:
        path = package.path(relative)
        if not path.exists():
            lines.append(f"- {label}：无")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if relative.startswith("slides"):
                value = len(data.get("slides") or [])
            elif relative.startswith("board"):
                value = len(data.get("crops") or [])
            else:
                value = len(data.get("segments") or [])
            lines.append(f"- {label}：{value}")
        except (OSError, json.JSONDecodeError):
            lines.append(f"- {label}：读取失败")
    material_path = package.path("material", "material.md")
    lines.append(
        f"- 教案：{material_path.stat().st_size if material_path.exists() else 0} 字节"
    )
    lines += ["", f"生成时间：{now_iso()}", ""]
    return "\n".join(lines)


def _pack_archive(package: LecturePackage) -> Path:
    handle, temp_name = tempfile.mkstemp(
        prefix=f"{package.root.name}_pack_", suffix=".zip"
    )
    os.close(handle)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_STORED) as archive:
            for name in ("meta.json", "manifest.json"):
                source = package.root / name
                if source.is_file():
                    archive.write(source, arcname=name)
            for directory in ("slides", "board", "transcript", "material"):
                folder = package.path(directory)
                if not folder.is_dir():
                    continue
                for path in sorted(folder.rglob("*")):
                    if not path.is_file():
                        continue
                    relative = path.relative_to(package.root)
                    if any(part in (".work", ".segments") for part in relative.parts):
                        continue
                    if path.name.endswith((".part", ".tmp")):
                        continue
                    archive.write(path, arcname=str(relative).replace("\\", "/"))
            archive.writestr("report.md", _lecture_report(package))
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return temp_path


def create_app(root: Path) -> FastAPI:
    app = FastAPI(title="BUAA-spec-REC", docs_url=None, redoc_url=None)
    tasks: dict[str, dict[str, Any]] = {}
    lock = threading.Lock()
    capture_lock = threading.BoundedSemaphore(1)
    catalog_store = catalog.Catalog(root)
    catalog_ppt_cache: dict[tuple[str, str], str] = {}
    _recover_packages(root)

    def summary(package: LecturePackage) -> dict[str, Any]:
        meta = load_meta(package)
        manifest = load_manifest(package)
        return {
            "course": meta.course.id,
            "lecture": meta.lecture.id,
            "title": meta.lecture.title or meta.lecture.id,
            "course_title": meta.course.title,
            "stages": {name: record.get("status") for name, record in manifest.stages.items()},
            "streams": [
                {"role": entry.role, "status": entry.status, "size": entry.size}
                for entry in manifest.streams
            ],
        }

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "features": [
                "spoc-semesters",
                "spoc-courses",
                "spoc-resolve",
                "spoc-refresh",
            ],
        }

    @app.get("/api/courses")
    def list_courses() -> list[dict[str, Any]]:
        courses: dict[str, dict[str, Any]] = {}
        for meta_path in sorted(root.glob("*/*/meta.json")):
            try:
                meta = load_meta(LecturePackage(meta_path.parent))
            except BuaaRecError:
                continue
            item = courses.setdefault(
                meta.course.id,
                {
                    "course": meta.course.id,
                    "title": meta.course.title,
                    "lectures": 0,
                },
            )
            item["lectures"] += 1
        return sorted(courses.values(), key=lambda item: item["course"])

    @app.get("/api/lectures")
    def list_lectures(course: str | None = None) -> list[dict[str, Any]]:
        items = []
        for meta_path in sorted(root.glob("*/*/meta.json")):
            package = LecturePackage(meta_path.parent)
            try:
                meta = load_meta(package)
                if course and meta.course.id != course:
                    continue
                items.append(summary(package))
            except BuaaRecError:
                continue
        return items

    @app.post("/api/lectures")
    async def create_lecture(
        course: str = Form(...),
        lecture: str = Form(...),
        title: str = Form(""),
        course_title: str = Form(""),
        teacher: UploadFile | None = File(None),
        ppt: UploadFile | None = File(None),
    ) -> dict[str, Any]:
        if not course.strip() or not lecture.strip():
            raise HTTPException(status_code=400, detail="course 与 lecture 不能为空")
        package = LecturePackage.create(root, course, lecture)
        if package.meta_path.exists():
            raise HTTPException(status_code=409, detail="讲次已存在")
        package.ensure()
        save_meta(
            package,
            Meta(
                course=CourseInfo(course.strip(), course_title.strip()),
                lecture=LectureInfo(lecture.strip(), title.strip(), source="local"),
            ),
        )
        manifest = Manifest(lecture_id=lecture.strip())
        uploaded = 0
        for role, upload in (("teacher", teacher), ("ppt", ppt)):
            if upload is None or not upload.filename:
                continue
            suffix = Path(upload.filename).suffix.lower() or ".mp4"
            target = package.path("raw", f"{role}{suffix}")
            size, digest = await _save_upload(upload, target)
            manifest.upsert(
                StreamEntry(
                    role=role,
                    path=package.relative(target),
                    status="complete",
                    size=size,
                    sha256=digest,
                    fetched_at=now_iso(),
                )
            )
            uploaded += 1
        save_manifest(package, manifest)
        return {
            "ok": True,
            "course": course.strip(),
            "lecture": lecture.strip(),
            "streams": uploaded,
        }

    @app.delete("/api/lectures/{course}/{lecture}")
    def delete_lecture(course: str, lecture: str) -> dict[str, Any]:
        package = _package(root, course, lecture)
        with lock:
            for task in tasks.values():
                if (
                    task.get("package") == str(package.root)
                    and task.get("status") == "running"
                ):
                    raise HTTPException(status_code=409, detail="该讲次有任务在运行")
        shutil.rmtree(package.root)
        return {"ok": True}

    @app.get("/api/lectures/{course}/{lecture}")
    def lecture_detail(course: str, lecture: str) -> dict[str, Any]:
        package = _package(root, course, lecture)
        return {
            "meta": load_meta(package).to_dict(),
            "manifest": load_manifest(package).to_dict(),
        }

    @app.get("/api/lectures/{course}/{lecture}/pkg/{path:path}")
    def package_file(course: str, lecture: str, path: str, request: Request) -> Response:
        package = _package(root, course, lecture)
        try:
            target = package.path(*path.split("/"))
        except BuaaRecError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        return _file_response(target, request)

    @app.get("/api/lectures/{course}/{lecture}/files")
    def list_files(course: str, lecture: str) -> list[dict[str, Any]]:
        package = _package(root, course, lecture)
        items = []
        for path in sorted(package.root.rglob("*")):
            if not path.is_file():
                continue
            relative = package.relative(path)
            if relative.startswith(("board/.work", "slides/.work", "material/.segments")):
                continue
            items.append(
                {
                    "path": relative,
                    "size": path.stat().st_size,
                    "url": f"/api/lectures/{course}/{lecture}/pkg/{relative}",
                }
            )
        return items

    @app.get("/api/lectures/{course}/{lecture}/export/{group}")
    def export_group(course: str, lecture: str, group: str) -> FileResponse:
        if group not in ("slides", "board", "material", "pack", "report"):
            raise HTTPException(
                status_code=404,
                detail="只支持导出 slides、board、material、pack 或 report",
            )
        package = _package(root, course, lecture)
        if group == "pack":
            archive = _pack_archive(package)
            return FileResponse(
                archive,
                media_type="application/zip",
                filename=f"{course}_{lecture}_pack.zip",
                background=BackgroundTask(archive.unlink, missing_ok=True),
            )
        if group == "report":
            handle, temp_name = tempfile.mkstemp(
                prefix=f"{course}_{lecture}_report_", suffix=".md"
            )
            temp_path = Path(temp_name)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    stream.write(_lecture_report(package))
            except BaseException:
                temp_path.unlink(missing_ok=True)
                raise
            return FileResponse(
                temp_path,
                media_type="text/markdown; charset=utf-8",
                filename=f"{course}_{lecture}_report.md",
                background=BackgroundTask(temp_path.unlink, missing_ok=True),
            )
        if group == "material":
            source = package.path("material", "index.html")
            if not source.is_file():
                raise HTTPException(status_code=404, detail="教案 HTML 不存在")
            html = _standalone_material(package, source)
            handle, temp_name = tempfile.mkstemp(
                prefix=f"{course}_{lecture}_material_", suffix=".html"
            )
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    stream.write(html)
            except BaseException:
                Path(temp_name).unlink(missing_ok=True)
                raise
            temp_path = Path(temp_name)
            return FileResponse(
                temp_path,
                media_type="text/html; charset=utf-8",
                filename=f"{course}_{lecture}_material.html",
                background=BackgroundTask(temp_path.unlink, missing_ok=True),
            )
        folder = package.path(group)
        if not folder.is_dir():
            raise HTTPException(status_code=404, detail=f"{group} 目录不存在")
        files = sorted(
            path
            for path in folder.rglob("*")
            if path.is_file() and ".work" not in path.relative_to(folder).parts
        )
        if not files:
            raise HTTPException(status_code=404, detail=f"{group} 没有可导出文件")
        handle, temp_name = tempfile.mkstemp(
            prefix=f"{course}_{lecture}_{group}_", suffix=".zip"
        )
        os.close(handle)
        temp_path = Path(temp_name)
        try:
            with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_STORED) as archive:
                for path in files:
                    archive.write(path, arcname=package.relative(path))
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise
        return FileResponse(
            temp_path,
            media_type="application/zip",
            filename=f"{course}_{lecture}_{group}.zip",
            background=BackgroundTask(temp_path.unlink, missing_ok=True),
        )

    @app.get("/api/lectures/{course}/{lecture}/frame")
    def frame(course: str, lecture: str, stream: str = "teacher", t: float = 0.0) -> FileResponse:
        package = _package(root, course, lecture)
        manifest = load_manifest(package)
        entry = manifest.get(stream) if stream in ("teacher", "ppt") else None
        if entry is None or entry.status != "complete":
            raise HTTPException(status_code=404, detail="该流不可用")
        source = package.path(entry.path)
        cache = root / ".cache" / "frames"
        cache.mkdir(parents=True, exist_ok=True)
        key = f"{course}_{lecture}_{stream}_{t:.2f}.jpg".replace("/", "_")
        target = cache / key
        try:
            if not target.exists():
                media.extract_frame_at(source, t, target)
        except BuaaRecError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return FileResponse(target)

    @app.get("/api/lectures/{course}/{lecture}/roi")
    def get_roi(course: str, lecture: str) -> dict[str, Any]:
        package = _package(root, course, lecture)
        try:
            return {"rois": board.load_rois(package)}
        except board.BoardError:
            return {"rois": []}

    @app.put("/api/lectures/{course}/{lecture}/roi")
    def put_roi(course: str, lecture: str, request: RoiRequest) -> dict[str, Any]:
        package = _package(root, course, lecture)
        if request.box:
            if len(request.box) != 4:
                raise HTTPException(status_code=400, detail="box 需要 4 个数")
            box = tuple(float(value) for value in request.box)
        elif request.polygon and len(request.polygon) >= 2:
            box = visual.polygon_bbox(request.polygon)
        else:
            raise HTTPException(status_code=400, detail="需要 box 或 polygon")
        if box[2] <= box[0] or box[3] <= box[1]:
            raise HTTPException(status_code=400, detail="ROI 面积为零")
        try:
            path = board.add_roi(
                package,
                roi_id=request.id,
                box=box,
                label=request.label,
            )
        except BuaaRecError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "path": str(path)}

    def _make_asr_backend(
        name: str | None, stub_json: str | None = None
    ) -> asr.Backend | None:
        if name == "stub":
            if not stub_json:
                raise ConfigError("stub 后端需要 stub_json")
            return asr.StubBackend(
                json.loads(Path(stub_json).read_text(encoding="utf-8"))
            )
        if name == "faster-whisper" or name is None:
            asr_config = asr.load_asr_config(root)
            return asr.FasterWhisperBackend(
                model=str(asr_config.get("model") or "small"),
                device=str(asr_config.get("device") or "auto"),
                compute_type=asr_config.get("compute_type"),
                model_path=asr_config.get("model_path"),
                hotwords=asr_config.get("hotwords"),
                prompt=asr_config.get("prompt"),
                beam_size=int(asr_config.get("beam_size") or 5),
                condition_on_previous_text=bool(
                    asr_config.get("condition_on_previous_text", True)
                ),
                hallucination_silence_threshold=asr_config.get(
                    "hallucination_silence_threshold"
                ),
                chunk_seconds=float(
                    asr_config.get("chunk_seconds", 30.0)
                ),
                chunk_vad=bool(asr_config.get("chunk_vad", True)),
                filter_confidence=bool(
                    asr_config.get("filter_confidence", True)
                ),
                no_speech_threshold=float(
                    asr_config.get("no_speech_threshold", 0.6)
                ),
                log_prob_threshold=float(
                    asr_config.get("log_prob_threshold", -1.0)
                ),
                compression_ratio_threshold=float(
                    asr_config.get("compression_ratio_threshold", 2.4)
                ),
            )
        if name == "funasr":
            return asr.FunAsrBackend()
        if name == "command":
            raise ConfigError("command 后端请使用 CLI")
        return None

    def _run_task(
        task_id: str, package: LecturePackage, request: RunRequest, event: threading.Event
    ) -> None:
        def report(payload: dict[str, Any]) -> None:
            with lock:
                task = tasks.get(task_id)
                if task is not None:
                    task["progress"] = payload
                    if payload.get("stage"):
                        task["stage"] = payload["stage"]

        try:
            backend = _make_asr_backend(
                request.backend, request.stub_json
            )

            config = _load_config(root)
            llm_config = None
            if config.get("api_key"):
                llm_config = LlmConfig(
                    base_url=config.get("base_url", "https://api.deepseek.com"),
                    api_key=config["api_key"],
                    model=config.get("model", "deepseek-flash"),
                )
            options = pipeline.RunOptions(
                asr_backend=backend,
                fps=request.fps,
                segment_seconds=request.segment_seconds,
                llm_config=llm_config,
                max_segments=request.max_segments,
                chapterized=request.chapterized,
                chapter_model=str(
                    config.get("chapter_model") or "deepseek-chat"
                ),
                repair=request.repair,
                repair_model=str(
                    config.get("repair_model") or "deepseek-chat"
                ),
                repair_workers=int(
                    getattr(request, "repair_workers", None)
                    or config.get("repair_workers")
                    or 8
                ),
                should_stop=event.is_set,
                progress=report,
            )
            result = pipeline.run(
                package, options=options, stages=request.stages, force=request.force
            )
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "complete",
                        "result": result,
                        "progress": {
                            "status": "complete",
                            "stage": task.get("stage"),
                            "percent": 100,
                            "detail": "完成",
                        },
                    }
                )
                tasks[task_id] = task
        except Exception as exc:  # noqa: BLE001 - 任务边界必须捕获
            with lock:
                task = tasks.get(task_id, {})
                if task.get("pause_requested"):
                    status = "paused"
                    detail = "已暂停"
                    error = ""
                else:
                    status = "cancelled" if "取消" in str(exc) else "failed"
                    detail = str(exc)
                    error = str(exc)
                task.update(
                    {
                        "status": status,
                        "error": error,
                        "progress": {"status": status, "detail": detail},
                    }
                )
                tasks[task_id] = task

    @app.post("/api/lectures/{course}/{lecture}/run")
    def run_stages(course: str, lecture: str, request: RunRequest) -> dict[str, Any]:
        package = _package(root, course, lecture)
        with lock:
            for task in tasks.values():
                if task.get("package") == str(package.root) and task.get("status") == "running":
                    raise HTTPException(status_code=409, detail="该讲次已有任务在运行")
            task_id = uuid.uuid4().hex
            event = threading.Event()
            tasks[task_id] = {
                "status": "running",
                "package": str(package.root),
                "stages": request.stages,
                "event": event,
                "progress": {"status": "running", "detail": "排队"},
            }
        threading.Thread(
            target=_run_task, args=(task_id, package, request, event), daemon=True
        ).start()
        return {"task_id": task_id}

    @app.delete("/api/tasks/{task_id}")
    def cancel_task(task_id: str) -> dict[str, Any]:
        with lock:
            task = tasks.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        event = task.get("event")
        if isinstance(event, threading.Event):
            event.set()
        return {"ok": True}

    @app.post("/api/tasks/{task_id}/pause")
    def pause_task(task_id: str) -> dict[str, Any]:
        with lock:
            task = tasks.get(task_id)
            if task is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            if task.get("status") not in ("running", "pausing"):
                raise HTTPException(status_code=400, detail="任务当前不可暂停")
            task["pause_requested"] = True
            task["status"] = "pausing"
            task["progress"] = {
                "status": "pausing",
                "detail": "已请求暂停；当前阶段结束后停止",
            }
        event = task.get("event")
        if isinstance(event, threading.Event):
            event.set()
        return {"ok": True}

    @app.get("/api/tasks/{task_id}")
    def task_status(task_id: str) -> dict[str, Any]:
        with lock:
            task = tasks.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {
            key: value
            for key, value in task.items()
            if key not in ("package", "event")
        }

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        config = _load_config(root)
        return {
            "base_url": config.get("base_url", "https://api.deepseek.com"),
            "model": config.get("model", "deepseek-flash"),
            "has_key": bool(config.get("api_key")),
        }

    @app.put("/api/config")
    def put_config(request: ConfigRequest) -> dict[str, Any]:
        config = _load_config(root)
        config["base_url"] = request.base_url
        config["model"] = request.model
        if request.api_key:
            config["api_key"] = request.api_key
        _save_config(root, config)
        return {"ok": True, "has_key": bool(config.get("api_key"))}

    @app.get("/api/storage")
    def get_storage() -> dict[str, Any]:
        return {
            "root": str(root.resolve()),
            "settings_path": str((Path.home() / ".buaa-rec.json").resolve()),
        }

    @app.post("/api/storage")
    def set_storage(request: StorageRequest) -> dict[str, Any]:
        target = Path(request.root).expanduser()
        if not str(target).strip():
            raise HTTPException(status_code=400, detail="存储位置不能为空")
        try:
            target.mkdir(parents=True, exist_ok=True)
            probe = target / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"存储位置不可写：{exc}") from exc
        settings_path = Path.home() / ".buaa-rec.json"
        settings: dict[str, Any] = {}
        if settings_path.exists():
            try:
                loaded = json.loads(settings_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    settings = loaded
            except (OSError, json.JSONDecodeError):
                settings = {}
        settings["storage_root"] = str(target.resolve())
        atomic_write_json(settings_path, settings)
        return {
            "ok": True,
            "root": str(target.resolve()),
            "restart_required": True,
        }

    def _spoc_client() -> tuple[SpocMsaClient, requests.Session]:
        session = load_spoc_session(root)
        if not session.cookies and not session.headers:
            raise HTTPException(status_code=401, detail="未导入 SPOC 会话")
        http = requests.Session()
        return SpocMsaClient(http, session, endpoints=load_endpoints(root)), http

    def _persist_spoc(client: SpocMsaClient) -> None:
        """Token 刷新后写回磁盘，避免每次重启都重新登录。"""
        save_spoc_session(root, client.session)

    @app.get("/api/catalog/courses")
    def catalog_courses(q: str = "", limit: int = 50, offset: int = 0) -> dict[str, Any]:
        try:
            return catalog_store.search_courses(q, limit=limit, offset=offset)
        except catalog.CatalogError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/catalog/courses/{course_id}")
    def catalog_course(course_id: str) -> dict[str, Any]:
        try:
            course = catalog_store.course(course_id)
            if course is None:
                raise HTTPException(status_code=404, detail="课程不存在")
            return {"course": course, "lectures": catalog_store.lectures(course_id)}
        except catalog.CatalogError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/catalog/courses/{course_id}/refresh")
    def catalog_refresh(course_id: str) -> dict[str, Any]:
        try:
            client, _http = _spoc_client()
            raw = client.list_lectures(course_id)
            _persist_spoc(client)
        except HTTPException:
            raise
        except BuaaRecError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        rows = []
        for lec in raw:
            date = ""
            text = str(lec.start_at or "")
            try:
                date = datetime.fromtimestamp(int(text)).date().isoformat()
            except (ValueError, OSError, OverflowError):
                date = text[:10]
            rows.append(
                {
                    "sub_id": lec.sub_id,
                    "title": lec.title,
                    "date": date,
                    "playback": lec.has_recording,
                    "duration": lec.duration,
                    "url": lec.teacher_url or "",
                }
            )
        course = catalog_store.course(course_id)
        stats = catalog_store.merge_refresh(
            course_id,
            str((course or {}).get("course_title") or ""),
            rows,
        )
        return {
            "course_id": course_id,
            "stats": stats,
            "lectures": catalog_store.lectures(course_id),
        }

    @app.get("/api/catalog/frame")
    def catalog_frame(
        course_id: str, sub_id: str, t: float = 0.0, kind: str = "ppt"
    ) -> FileResponse:
        if kind not in ("ppt", "teacher"):
            raise HTTPException(status_code=400, detail="kind 只能是 ppt 或 teacher")
        try:
            lecture = catalog_store.lecture(course_id, sub_id)
        except catalog.CatalogError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if lecture is None:
            raise HTTPException(status_code=404, detail="讲次不存在")
        if kind == "teacher":
            url = str(lecture.get("url") or "")
            if not url:
                raise HTTPException(status_code=404, detail="该讲次没有在线教师流")
        else:
            key = (course_id, sub_id)
            url = catalog_ppt_cache.get(key, "")
            if not url:
                try:
                    client, _http = _spoc_client()
                    streams = client.resolve_streams(course_id, sub_id)
                    _persist_spoc(client)
                except HTTPException:
                    raise
                except BuaaRecError as exc:
                    raise HTTPException(status_code=502, detail=str(exc)) from exc
                url = str(streams.ppt or "")
                if not url:
                    raise HTTPException(status_code=404, detail="该讲次没有 PPT 流")
                catalog_ppt_cache[key] = url
        cache_dir = root / ".cache" / "catalog_frames"
        safe_course = re.sub(r"[^A-Za-z0-9_-]", "_", course_id)
        safe_sub = re.sub(r"[^A-Za-z0-9_-]", "_", sub_id)
        target = cache_dir / f"{safe_course}_{safe_sub}_{kind}_{max(0.0, float(t)):.2f}.jpg"
        if not target.exists():
            try:
                media.extract_remote_frame_at(url, float(t), target)
            except BuaaRecError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        return FileResponse(target, media_type="image/jpeg")

    def _run_catalog_capture(
        task_id: str,
        package: LecturePackage,
        url: str,
        fps: float,
        event: threading.Event,
    ) -> None:
        def report(payload: dict[str, Any]) -> None:
            with lock:
                task = tasks.get(task_id)
                if task is not None:
                    task["progress"] = payload
                    task["stage"] = payload.get("stage", task.get("stage"))

        try:
            with capture_lock:
                slides.capture_online(
                    package,
                    url,
                    fps=fps,
                    progress=lambda detail, percent: report(
                        {
                            "stage": "slides",
                            "status": "running",
                            "percent": percent,
                            "detail": detail,
                        }
                    ),
                )
            if event.is_set():
                raise RuntimeError("任务已取消")
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "complete",
                        "result": {"slides": "complete"},
                        "progress": {
                            "status": "complete",
                            "stage": "slides",
                            "percent": 100,
                            "detail": "PPT 已在线截取并去重",
                        },
                    }
                )
                tasks[task_id] = task
        except Exception as exc:  # noqa: BLE001 - 任务边界必须捕获
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "failed",
                        "error": str(exc),
                        "progress": {"status": "failed", "detail": str(exc)},
                    }
                )
                tasks[task_id] = task

    @app.post("/api/catalog/capture-ppt")
    def catalog_capture_ppt(request: CatalogCaptureRequest) -> dict[str, Any]:
        course_id = request.course_id.strip()
        sub_id = request.sub_id.strip()
        if not course_id or not sub_id:
            raise HTTPException(status_code=400, detail="course_id 与 sub_id 不能为空")
        try:
            lecture = catalog_store.lecture(course_id, sub_id)
        except catalog.CatalogError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if lecture is None:
            raise HTTPException(status_code=404, detail="讲次不存在")
        try:
            client, _http = _spoc_client()
            streams = client.resolve_streams(course_id, sub_id)
            if not streams.ppt:
                raise HTTPException(status_code=404, detail="该讲次没有 PPT 流")
            _persist_spoc(client)
            url = streams.ppt
        except HTTPException:
            raise
        except BuaaRecError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        package = LecturePackage.create(root, course_id, sub_id)
        package.ensure()
        if not package.meta_path.exists():
            save_meta(
                package,
                Meta(
                    course=CourseInfo(
                        course_id,
                        request.course_title or lecture.get("course_title") or course_id,
                    ),
                    lecture=LectureInfo(
                        sub_id,
                        request.title or lecture.get("title") or sub_id,
                        source="spoc",
                    ),
                ),
            )
        if not package.manifest_path.exists():
            save_manifest(package, Manifest(lecture_id=sub_id))
        with lock:
            for task in tasks.values():
                if (
                    task.get("package") == str(package.root)
                    and task.get("status") in ("running", "pausing")
                ):
                    raise HTTPException(status_code=409, detail="该讲次已有任务在运行")
            task_id = uuid.uuid4().hex
            event = threading.Event()
            tasks[task_id] = {
                "status": "running",
                "package": str(package.root),
                "event": event,
                "progress": {
                    "status": "running",
                    "stage": "slides",
                    "detail": "准备在线截取 PPT",
                },
            }
        threading.Thread(
            target=_run_catalog_capture,
            args=(task_id, package, url, max(0.1, min(5.0, request.fps)), event),
            daemon=True,
        ).start()
        return {"task_id": task_id}

    def _catalog_package(
        item: CatalogBatchItem, lecture: dict[str, Any]
    ) -> LecturePackage:
        package = LecturePackage.create(root, item.course_id, item.sub_id)
        package.ensure()
        if not package.meta_path.exists():
            save_meta(
                package,
                Meta(
                    course=CourseInfo(
                        item.course_id,
                        item.course_title
                        or lecture.get("course_title")
                        or item.course_id,
                    ),
                    lecture=LectureInfo(
                        item.sub_id,
                        item.title or lecture.get("title") or item.sub_id,
                        source="spoc",
                    ),
                ),
            )
        if not package.manifest_path.exists():
            save_manifest(package, Manifest(lecture_id=item.sub_id))
        if item.roi and len(item.roi) >= 3:
            board.save_rois(
                package,
                [{"id": "r1", "label": "黑板", "polygon": item.roi}],
            )
        return package

    def _run_catalog_batch(
        task_id: str, request: CatalogBatchRequest, event: threading.Event
    ) -> None:
        results: list[dict[str, Any]] = []
        total = len(request.items)

        def update(current: int, detail: str, status: str = "running") -> None:
            with lock:
                task = tasks.get(task_id, {})
                task["items"] = list(results)
                task["progress"] = {
                    "status": status,
                    "stage": "batch",
                    "current": current,
                    "total": total,
                    "percent": (current / max(1, total) * 100.0) if total else 100.0,
                    "detail": detail,
                }
                tasks[task_id] = task

        try:
            for index, item in enumerate(request.items, start=1):
                if event.is_set():
                    raise RuntimeError("任务已取消")
                update(index - 1, f"正在处理 {index}/{total}：{item.course_id}/{item.sub_id}")
                try:
                    lecture = catalog_store.lecture(item.course_id, item.sub_id)
                    if lecture is None:
                        raise RuntimeError("讲次不存在")
                    package = _catalog_package(item, lecture)
                    if request.mode == "ppt":
                        client, _http = _spoc_client()
                        streams = client.resolve_streams(item.course_id, item.sub_id)
                        if not streams.ppt:
                            raise RuntimeError("该讲次没有 PPT 流")
                        _persist_spoc(client)
                        with capture_lock:
                            slides.capture_online(
                                package,
                                streams.ppt,
                                fps=max(0.1, min(5.0, request.fps)),
                            )
                    else:
                        sub_task = uuid.uuid4().hex
                        sub_event = threading.Event()
                        with lock:
                            tasks[sub_task] = {
                                "status": "running",
                                "package": str(package.root),
                                "event": sub_event,
                                "progress": {
                                    "status": "running",
                                    "stage": "acq",
                                    "detail": "下载并处理",
                                },
                            }
                        sub_request = SpocBuildRequest(
                            course=item.course_id,
                            lecture=item.sub_id,
                            title=item.title,
                            course_title=item.course_title,
                        )
                        _run_spoc_build(
                            sub_task, package, sub_request, sub_event
                        )
                        with lock:
                            sub = tasks.pop(sub_task, {})
                        if sub.get("status") != "complete":
                            raise RuntimeError(
                                str(sub.get("error") or sub.get("status") or "处理失败")
                            )
                    results.append(
                        {
                            "course_id": item.course_id,
                            "sub_id": item.sub_id,
                            "status": "complete",
                            "error": "",
                        }
                    )
                except Exception as exc:  # noqa: BLE001 - 单讲失败不阻塞整批
                    results.append(
                        {
                            "course_id": item.course_id,
                            "sub_id": item.sub_id,
                            "status": "failed",
                            "error": str(exc),
                        }
                    )
                update(index, f"已完成 {index}/{total}")
            failed = sum(1 for item in results if item["status"] != "complete")
            final_status = "partial" if failed else "complete"
            update(
                total,
                f"完成：{total - failed}/{total} 成功",
                final_status,
            )
            with lock:
                task = tasks.get(task_id, {})
                task["status"] = final_status
                task["items"] = list(results)
                tasks[task_id] = task
        except Exception as exc:  # noqa: BLE001 - 任务边界必须捕获
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "failed",
                        "error": str(exc),
                        "items": list(results),
                        "progress": {"status": "failed", "detail": str(exc)},
                    }
                )
                tasks[task_id] = task

    @app.post("/api/catalog/batch")
    def catalog_batch(request: CatalogBatchRequest) -> dict[str, Any]:
        if not request.items:
            raise HTTPException(status_code=400, detail="items 不能为空")
        if request.mode not in ("ppt", "full"):
            raise HTTPException(status_code=400, detail="mode 只能是 ppt 或 full")
        task_id = uuid.uuid4().hex
        event = threading.Event()
        with lock:
            tasks[task_id] = {
                "status": "running",
                "items": [],
                "event": event,
                "progress": {
                    "status": "running",
                    "stage": "batch",
                    "current": 0,
                    "total": len(request.items),
                    "percent": 0,
                    "detail": "排队",
                },
            }
        threading.Thread(
            target=_run_catalog_batch,
            args=(task_id, request, event),
            daemon=True,
        ).start()
        return {"task_id": task_id}

    @app.get("/api/spoc/session")
    def get_spoc_session() -> dict[str, Any]:
        session = load_spoc_session(root)
        has_token = any(
            key.lower() == "token" for key in session.headers
        )
        return {
            "configured": bool(session.cookies or session.headers),
            "cookie_count": len(session.cookies),
            "headers": sorted(session.headers),
            "spoc_token": has_token,
        }

    @app.post("/api/spoc/login")
    def spoc_login(request: SpocLoginRequest) -> dict[str, Any]:
        endpoints = load_sso_endpoints(root)
        http = requests.Session()
        client = SsoClient(
            casapi=endpoints.casapi,
            forward=endpoints.forward,
            tenant_id=endpoints.tenant_id,
            spoc_cas=endpoints.spoc_cas,
        )
        try:
            session = client.login(
                request.username, request.password, http=http
            )
        except SsoCaptchaRequired as exc:
            raise HTTPException(status_code=428, detail=str(exc)) from exc
        except SsoAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SsoError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        warning = ""
        credentials = None
        try:
            credentials = client.login_spoc_credentials(
                request.username, request.password, http=http
            )
        except SsoError as exc:
            # 课堂平台已登录成功；SPOC 失败时保留下载会话并明确告知。
            warning = str(exc)
            logger.warning("SPOC token 获取失败：%s", warning)
        if credentials:
            session.headers["Token"] = f"Inco-{credentials.token}"
            session.headers["RoleCode"] = "01"
            session.refresh_token = credentials.refresh_token
        save_spoc_session(root, session)
        return {
            "ok": True,
            "configured": True,
            "headers": sorted(session.headers),
            "spoc_token": bool(credentials),
            "warning": warning,
        }

    @app.put("/api/spoc/session")
    def put_spoc_session(request: SpocSessionRequest) -> dict[str, Any]:
        cookie_text = request.cookie
        headers = {
            str(key): str(value)
            for key, value in request.headers.items()
            if str(value)
        }
        if request.curl.strip():
            parsed = parse_curl_headers(request.curl)
            if not cookie_text.strip():
                cookie_text = parsed.pop("cookie", "")
            for name in (
                "username",
                "tenant-id",
                "authorization",
                "token",
                "rolecode",
            ):
                if name in parsed and name not in headers:
                    headers[name] = parsed[name]
        normalized: dict[str, str] = {}
        for key, value in headers.items():
            low = key.lower()
            if low == "token":
                normalized["Token"] = (
                    value
                    if value.startswith("Inco-")
                    else f"Inco-{value}"
                )
            elif low == "rolecode":
                normalized["RoleCode"] = value
            else:
                normalized[key] = value
        headers = normalized
        cookies = parse_cookie_string(cookie_text) if cookie_text.strip() else []
        if not cookies and not headers:
            raise HTTPException(status_code=400, detail="至少提供 Cookie 或一个请求头")
        save_spoc_session(root, Session(cookies=cookies, headers=headers))
        return {"ok": True, "configured": True}

    @app.get("/api/spoc/my-courses")
    def spoc_my_courses() -> list[dict[str, Any]]:
        client, _ = _spoc_client()
        try:
            courses = client.list_my_courses()
        except SpocAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SpocError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return [{"id": item.id, "title": item.title} for item in courses]

    @app.get("/api/spoc/semesters")
    def spoc_semesters() -> list[dict[str, Any]]:
        client, _ = _spoc_client()
        try:
            semesters = client.list_semesters()
            _persist_spoc(client)
        except SpocAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SpocError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return [
            {
                "xnxq": item.xnxq,
                "name": item.name,
                "current": item.current,
            }
            for item in semesters
        ]

    @app.get("/api/spoc/courses")
    def spoc_courses(semester: str) -> list[dict[str, Any]]:
        semester = (semester or "").strip()
        if not semester:
            raise HTTPException(status_code=400, detail="semester 不能为空")
        client, _ = _spoc_client()
        try:
            courses = client.list_semester_courses(semester)
            _persist_spoc(client)
        except SpocAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SpocError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        # 不能按课程代码猜 classroom_id：同一门课可能有多个教学班，
        # “我的课程”列表里的 ID 未必是当前 SPOC 班级。点击时用
        # /api/spoc/resolve 按 kcid 解析才是权威结果。
        return [
            {
                "kcid": item.kcid,
                "title": item.title,
                "code": item.code,
                "teacher": item.teacher,
                "semester": item.semester,
            }
            for item in courses
        ]

    @app.get("/api/spoc/resolve")
    def spoc_resolve(kcid: str) -> dict[str, Any]:
        kcid = (kcid or "").strip()
        if not kcid:
            raise HTTPException(status_code=400, detail="kcid 不能为空")
        client, _ = _spoc_client()
        try:
            course_id = client.resolve_classroom_course_id(kcid)
            _persist_spoc(client)
        except SpocAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SpocError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"kcid": kcid, "course_id": course_id}

    @app.get("/api/spoc/lectures")
    def spoc_lectures(course: str) -> list[dict[str, Any]]:
        course = extract_course_id(course)
        if not course:
            raise HTTPException(status_code=400, detail="course 不能为空")
        client, _ = _spoc_client()
        try:
            lectures = client.list_lectures(course)
            _persist_spoc(client)
        except SpocAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SpocError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return [
            {
                "sub_id": item.sub_id,
                "title": item.title,
                "start_at": item.start_at,
                "duration": item.duration,
                "teacher_url": item.teacher_url,
                "thumbnail": item.thumbnail,
                "has_recording": item.has_recording,
                "status": item.status,
            }
            for item in lectures
        ]

    def _run_spoc_import(
        task_id: str,
        package: LecturePackage,
        request: SpocImportRequest,
        event: threading.Event,
    ) -> None:
        def report(payload: dict[str, Any]) -> None:
            with lock:
                task = tasks.get(task_id)
                if task is not None:
                    task["progress"] = payload
                    task["stage"] = payload.get("stage", task.get("stage"))

        state = {"role": "", "written": 0, "time": time.time()}

        def on_progress(role: str, written: int, total: int | None) -> None:
            now = time.time()
            if role != state["role"]:
                state["role"] = role
                state["written"] = 0
                state["time"] = now
            elapsed = max(now - state["time"], 1e-6)
            speed = (written - state["written"]) / elapsed
            if elapsed < 0.5 and (total is None or written < total):
                return
            state["written"] = written
            state["time"] = now
            percent = (written / total * 100.0) if total else None
            mb = 1024 * 1024
            if total:
                detail = (
                    f"下载 {role}：{written / mb:.1f}/{total / mb:.1f} MB，"
                    f"{speed / mb:.1f} MB/s"
                )
            else:
                detail = f"下载 {role}：{written / mb:.1f} MB，{speed / mb:.1f} MB/s"
            report(
                {
                    "stage": "acq",
                    "status": "running",
                    "role": role,
                    "current": written,
                    "total": total,
                    "percent": percent,
                    "speed": speed,
                    "detail": detail,
                }
            )

        try:
            client, http = _spoc_client()
            downloader = Downloader(http, max_attempts=5, backoff=0.5)
            result = import_lecture(
                package,
                client,
                request.course,
                request.lecture,
                downloader,
                title=request.title,
                course_title=request.course_title,
                progress=on_progress,
                should_stop=event.is_set,
            )
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "complete",
                        "result": result,
                        "progress": {
                            "status": "complete",
                            "stage": "acq",
                            "percent": 100,
                            "detail": "完成",
                        },
                    }
                )
                tasks[task_id] = task
        except DownloadCancelled:
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "cancelled",
                        "progress": {"status": "cancelled", "detail": "已取消"},
                    }
                )
                tasks[task_id] = task
        except Exception as exc:  # noqa: BLE001 - 任务边界必须捕获
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "failed",
                        "error": str(exc),
                        "progress": {"status": "failed", "detail": str(exc)},
                    }
                )
                tasks[task_id] = task

    def _run_spoc_build(
        task_id: str,
        package: LecturePackage,
        request: SpocBuildRequest,
        event: threading.Event,
    ) -> None:
        def report(payload: dict[str, Any]) -> None:
            with lock:
                task = tasks.get(task_id)
                if task is not None:
                    task["progress"] = payload
                    if payload.get("stage"):
                        task["stage"] = payload["stage"]

        def on_progress(role: str, written: int, total: int | None) -> None:
            percent = (written / total * 100.0) if total else None
            mb = 1024 * 1024
            if total:
                detail = (
                    f"下载 {role}：{written / mb:.1f}/{total / mb:.1f} MB"
                )
            else:
                detail = f"下载 {role}：{written / mb:.1f} MB"
            report(
                {
                    "stage": "acq",
                    "status": "running",
                    "role": role,
                    "current": written,
                    "total": total,
                    "percent": percent,
                    "detail": detail,
                }
            )

        def paused() -> bool:
            with lock:
                task = tasks.get(task_id) or {}
                return bool(task.get("pause_requested"))

        try:
            client, http = _spoc_client()
            downloader = Downloader(http, max_attempts=5, backoff=0.5)
            import_lecture(
                package,
                client,
                request.course,
                request.lecture,
                downloader,
                title=request.title,
                course_title=request.course_title,
                progress=on_progress,
                should_stop=event.is_set,
            )
            if event.is_set():
                raise DownloadCancelled("任务已暂停")

            manifest = load_manifest(package)
            stages = [
                stage
                for stage in pipeline.STAGES
                if (manifest.stages.get(stage) or {}).get("status") != "complete"
            ]
            if request.skip_board:
                stages = [stage for stage in stages if stage != "board"]

            config = _load_config(root)
            llm_config = None
            if config.get("api_key"):
                llm_config = LlmConfig(
                    base_url=config.get(
                        "base_url", "https://api.deepseek.com"
                    ),
                    api_key=config["api_key"],
                    model=config.get("model", "deepseek-flash"),
                )
            options = pipeline.RunOptions(
                asr_backend=_make_asr_backend(
                    request.backend or "faster-whisper"
                ),
                fps=request.fps,
                segment_seconds=request.segment_seconds,
                llm_config=llm_config,
                chapterized=request.chapterized,
                chapter_model=str(
                    config.get("chapter_model") or "deepseek-chat"
                ),
                repair=request.repair,
                repair_model=str(
                    config.get("repair_model") or "deepseek-chat"
                ),
                repair_workers=int(
                    getattr(request, "repair_workers", None)
                    or config.get("repair_workers")
                    or 8
                ),
                should_stop=event.is_set,
                progress=report,
            )
            result = pipeline.run(
                package, options=options, stages=stages, force=False
            )
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "complete",
                        "result": result,
                        "progress": {
                            "status": "complete",
                            "stage": "render",
                            "percent": 100,
                            "detail": "完成",
                        },
                    }
                )
                tasks[task_id] = task
        except DownloadCancelled:
            with lock:
                task = tasks.get(task_id, {})
                status = "paused" if task.get("pause_requested") else "cancelled"
                task.update(
                    {
                        "status": status,
                        "progress": {
                            "status": status,
                            "detail": "已暂停" if status == "paused" else "已取消",
                        },
                    }
                )
                tasks[task_id] = task
        except BuaaRecError as exc:
            with lock:
                task = tasks.get(task_id, {})
                if task.get("pause_requested") or paused():
                    task.update(
                        {
                            "status": "paused",
                            "progress": {
                                "status": "paused",
                                "detail": "已暂停",
                            },
                        }
                    )
                else:
                    task.update(
                        {
                            "status": "failed",
                            "error": str(exc),
                            "progress": {"status": "failed", "detail": str(exc)},
                        }
                    )
                tasks[task_id] = task
        except Exception as exc:  # noqa: BLE001 - 任务边界必须捕获
            with lock:
                task = tasks.get(task_id, {})
                task.update(
                    {
                        "status": "failed",
                        "error": str(exc),
                        "progress": {"status": "failed", "detail": str(exc)},
                    }
                )
                tasks[task_id] = task

    @app.post("/api/spoc/build")
    def spoc_build(request: SpocBuildRequest) -> dict[str, Any]:
        course = extract_course_id(request.course)
        lecture = request.lecture.strip()
        if not course or not lecture:
            raise HTTPException(status_code=400, detail="course 与 lecture 不能为空")
        client, _ = _spoc_client()
        try:
            catalogue = client.list_lectures(course)
        except SpocAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SpocError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        item = next((entry for entry in catalogue if entry.sub_id == lecture), None)
        if item is not None and not item.has_recording:
            raise HTTPException(
                status_code=400,
                detail="该讲次尚未生成录播；请选择已录播的讲次",
            )

        package = LecturePackage.create(root, course, lecture)
        package.ensure()
        if not package.meta_path.exists():
            save_meta(
                package,
                Meta(
                    course=CourseInfo(course, request.course_title),
                    lecture=LectureInfo(
                        lecture, request.title or lecture, source="spoc"
                    ),
                ),
            )
        if not package.manifest_path.exists():
            save_manifest(package, Manifest(lecture_id=lecture))
        if request.roi is not None:
            roi = {
                "id": request.roi.id,
                "label": request.roi.label or request.roi.id,
            }
            if request.roi.polygon:
                roi["polygon"] = request.roi.polygon
            elif request.roi.box and len(request.roi.box) == 4:
                x0, y0, x1, y1 = request.roi.box
                roi["polygon"] = [
                    [x0, y0],
                    [x1, y0],
                    [x1, y1],
                    [x0, y1],
                ]
            if "polygon" in roi:
                board.save_rois(package, [roi])

        with lock:
            for task in tasks.values():
                if (
                    task.get("package") == str(package.root)
                    and task.get("status") in ("running", "pausing")
                ):
                    raise HTTPException(status_code=409, detail="该讲次已有任务在运行")
            task_id = uuid.uuid4().hex
            event = threading.Event()
            tasks[task_id] = {
                "status": "running",
                "package": str(package.root),
                "event": event,
                "pause_requested": False,
                "progress": {"status": "running", "stage": "acq", "detail": "下载中"},
            }
        threading.Thread(
            target=_run_spoc_build,
            args=(task_id, package, request, event),
            daemon=True,
        ).start()
        return {"task_id": task_id}

    @app.post("/api/spoc/import")
    def spoc_import(request: SpocImportRequest) -> dict[str, Any]:
        course = extract_course_id(request.course)
        lecture = request.lecture.strip()
        if not course or not lecture:
            raise HTTPException(status_code=400, detail="course 与 lecture 不能为空")
        client, _ = _spoc_client()
        try:
            catalogue = client.list_lectures(course)
        except SpocAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except SpocError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        item = next((entry for entry in catalogue if entry.sub_id == lecture), None)
        if item is not None and not item.has_recording:
            raise HTTPException(
                status_code=400,
                detail="该讲次尚未生成录播；请选择已录播的讲次",
            )
        package = LecturePackage.create(root, course, lecture)
        if package.meta_path.exists():
            try:
                existing = load_manifest(package)
            except BuaaRecError:
                existing = None
            if existing is not None and any(
                stream.status == "complete" for stream in existing.streams
            ):
                raise HTTPException(status_code=409, detail="讲次已存在且含已完成资源")
        package.ensure()
        save_meta(
            package,
            Meta(
                course=CourseInfo(course, request.course_title),
                lecture=LectureInfo(lecture, request.title or lecture, source="spoc"),
            ),
        )
        save_manifest(package, Manifest(lecture_id=lecture))
        with lock:
            for task in tasks.values():
                if (
                    task.get("package") == str(package.root)
                    and task.get("status") == "running"
                ):
                    raise HTTPException(status_code=409, detail="该讲次已有任务在运行")
            task_id = uuid.uuid4().hex
            event = threading.Event()
            tasks[task_id] = {
                "status": "running",
                "package": str(package.root),
                "event": event,
                "progress": {"status": "running", "stage": "acq", "detail": "下载中"},
            }
        threading.Thread(
            target=_run_spoc_import,
            args=(task_id, package, request, event),
            daemon=True,
        ).start()
        return {"task_id": task_id}

    dist = Path(__file__).resolve().parents[2] / "web" / "dist"
    if dist.exists():
        assets = dist / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(dist / "index.html")

        @app.get("/{path:path}")
        def spa(path: str) -> FileResponse:
            # 关键：SPA 兜底不能吞掉 /api/*。旧后端缺少新接口时，
            # 这里必须以 JSON 404 报错，而不是返回 index.html 让前端
            # 报 "Unexpected token '<'"。
            if path == "api" or path.startswith("api/"):
                raise HTTPException(
                    status_code=404,
                    detail=(
                        "后端没有这个 API（当前进程可能是旧版本）。"
                        "请关闭旧的 buaa-rec web 进程后重新启动。"
                    ),
                )
            target = dist / path
            if target.is_file():
                return FileResponse(target)
            return FileResponse(dist / "index.html")
    else:

        @app.get("/")
        def missing() -> HTMLResponse:
            return HTMLResponse(
                "<h1>前端未构建</h1><p>运行 <code>cd web && npm install && npm run build</code>。</p>",
                status_code=200,
            )

    return app
