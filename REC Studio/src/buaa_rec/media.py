"""ffmpeg / ffprobe 封装。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .core.errors import BuaaRecError


class MediaError(BuaaRecError):
    pass


def _tool(name: str) -> str:
    configured = os.environ.get(name.upper())
    if configured:
        return configured
    found = shutil.which(name)
    if not found:
        raise MediaError(f"找不到 {name}；请安装 ffmpeg 或设置 {name.upper()} 环境变量")
    return found


def _run(args: list[str], *, timeout: float | None = 3600.0) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"命令超时：{' '.join(args[:3])} …") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-800:]
        raise MediaError(f"ffmpeg 失败（{proc.returncode}）：{tail}")
    return proc


def probe(path: Path) -> dict:
    proc = _run(
        [
            _tool("ffprobe"),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    try:
        return json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError(f"无法解析 ffprobe 输出：{path}") from exc


def duration(path: Path) -> float:
    data = probe(path)
    try:
        return float(data["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return 0.0


def streams(path: Path, kind: str) -> list[dict]:
    return [s for s in probe(path).get("streams", []) if s.get("codec_type") == kind]


def has_audio(path: Path) -> bool:
    return bool(streams(path, "audio"))


def has_video(path: Path) -> bool:
    return bool(streams(path, "video"))


def extract_audio(
    src: Path,
    dest: Path,
    *,
    sample_rate: int = 16000,
    channels: int = 1,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.stem}.part{dest.suffix}")
    _run(
        [
            _tool("ffmpeg"),
            "-y",
            "-i",
            str(src),
            "-vn",
            "-ac",
            str(channels),
            "-ar",
            str(sample_rate),
            "-c:a",
            "pcm_s16le",
            str(tmp),
        ]
    )
    os.replace(tmp, dest)
    return dest


def extract_frames(
    src: Path,
    out_dir: Path,
    *,
    fps: float = 1.0,
    scale_width: int | None = 320,
    prefix: str = "f",
    quality: int = 4,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    filters = [f"fps={fps}"]
    if scale_width:
        filters.append(f"scale={scale_width}:-2")
    pattern = out_dir / f"{prefix}_%06d.jpg"
    _run(
        [
            _tool("ffmpeg"),
            "-y",
            "-i",
            str(src),
            "-vf",
            ",".join(filters),
            "-q:v",
            str(quality),
            str(pattern),
        ]
    )
    return sorted(out_dir.glob(f"{prefix}_*.jpg"))


def extract_frame_at(src: Path, t: float, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part" + dest.suffix)
    _run(
        [
            _tool("ffmpeg"),
            "-y",
            "-ss",
            f"{max(0.0, t):.3f}",
            "-i",
            str(src),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(tmp),
        ]
    )
    os.replace(tmp, dest)
    return dest


def extract_remote_frames(
    url: str,
    out_dir: Path,
    *,
    fps: float = 1.0,
    scale_width: int | None = 320,
    prefix: str = "f",
    quality: int = 4,
    timeout: float = 3600.0,
) -> list[Path]:
    """从远程流按 fps 抽采样帧到临时目录，不保存原视频。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    filters = [f"fps={fps}"]
    if scale_width:
        filters.append(f"scale={scale_width}:-2")
    pattern = out_dir / f"{prefix}_%06d.jpg"
    _run(
        [
            _tool("ffmpeg"),
            "-y",
            "-i",
            url,
            "-vf",
            ",".join(filters),
            "-q:v",
            str(quality),
            str(pattern),
        ],
        timeout=timeout,
    )
    return sorted(out_dir.glob(f"{prefix}_*.jpg"))


def extract_remote_frame_at(
    url: str, t: float, dest: Path, *, timeout: float = 120.0
) -> Path:
    """从远程 MP4 的指定时间截一帧，不下载完整文件。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part" + dest.suffix)
    _run(
        [
            _tool("ffmpeg"),
            "-y",
            "-ss",
            f"{max(0.0, t):.3f}",
            "-i",
            url,
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(tmp),
        ],
        timeout=timeout,
    )
    os.replace(tmp, dest)
    return dest
