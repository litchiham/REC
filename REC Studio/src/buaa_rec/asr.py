"""语音识别阶段。本地执行，不向第三方上传音频。"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from . import media
from .acq.downloader import sha256_file
from .core.atomic import atomic_write_json
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, save_manifest
from .core.models import now_iso


log = logging.getLogger(__name__)
_DLL_HANDLES: list = []


def _ensure_cuda_dlls() -> None:
    """复用 torch 自带的 cuBLAS/cuDNN，避免额外安装 CUDA 运行时。"""
    if os.name != "nt":
        return
    try:
        import torch
    except ImportError:
        return
    lib = Path(torch.__file__).resolve().parent / "lib"
    if not lib.is_dir():
        return
    try:
        _DLL_HANDLES.append(os.add_dll_directory(str(lib)))
    except OSError:
        pass


class AsrError(BuaaRecError):
    pass


@dataclass
class Segment:
    start: float
    end: float
    text: str
    confidence: float | None = None

    def to_dict(self) -> dict:
        return {
            "start": round(float(self.start), 3),
            "end": round(float(self.end), 3),
            "text": str(self.text),
            "confidence": self.confidence,
        }


ProgressFn = Callable[[int, float, float], None]


class Backend(Protocol):
    name: str

    def transcribe(
        self,
        audio: Path,
        *,
        language: str = "zh",
        progress: ProgressFn | None = None,
    ) -> list[Segment]:
        ...


class StubBackend:
    """测试用：直接返回给定片段。"""

    name = "stub"

    def __init__(self, segments: list[dict]) -> None:
        self._segments = segments

    def transcribe(
        self,
        audio: Path,
        *,
        language: str = "zh",
        progress: ProgressFn | None = None,
    ) -> list[Segment]:
        return [Segment(**item) for item in self._segments]


def _read_wav(path: Path):
    """读取 16kHz PCM WAV 为 float32，避免依赖 PyAV 解码。"""
    import numpy as np

    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    if rate != 16000:
        raise AsrError(f"期望 16kHz WAV，实际 {rate}Hz")
    if width == 2:
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 4:
        data = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise AsrError(f"不支持的 WAV 位深：{width}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data


def load_asr_config(root: Path) -> dict:
    path = Path(root) / "asr.config.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _load_audio_16k(audio: Path):
    """任何格式/采样率 -> 16kHz 单声道 float32；使用 ffmpeg，避免 PyAV 兼容问题。"""
    if audio.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio), "rb") as handle:
                if handle.getframerate() == 16000:
                    return _read_wav(audio)
        except (OSError, wave.Error) as exc:
            raise AsrError(f"无法读取 WAV：{audio}: {exc}") from exc
    with tempfile.TemporaryDirectory() as tmpdir:
        target = Path(tmpdir) / "audio16k.wav"
        media.extract_audio(audio, target, sample_rate=16000, channels=1)
        return _read_wav(target)


class FasterWhisperBackend:
    name = "faster-whisper"

    def __init__(
        self,
        model: str = "small",
        device: str = "auto",
        compute_type: str | None = None,
        model_path: str | None = None,
        download_root: str | None = None,
        hotwords: str | None = None,
        prompt: str | None = None,
        beam_size: int = 5,
        condition_on_previous_text: bool = True,
        hallucination_silence_threshold: float | None = None,
        chunk_seconds: float = 30.0,
        chunk_vad: bool = True,
        filter_confidence: bool = True,
        no_speech_threshold: float = 0.6,
        log_prob_threshold: float = -1.0,
        compression_ratio_threshold: float = 2.4,
    ) -> None:
        self.model = model
        self.device = device
        self.compute_type = compute_type
        self.model_path = model_path or os.environ.get("BUAA_REC_ASR_MODEL_PATH")
        self.download_root = download_root or os.environ.get(
            "BUAA_REC_ASR_DOWNLOAD_ROOT"
        )
        self.hotwords = hotwords or None
        self.prompt = prompt or None
        self.beam_size = max(1, int(beam_size))
        self.condition_on_previous_text = bool(condition_on_previous_text)
        self.hallucination_silence_threshold = hallucination_silence_threshold
        self.chunk_seconds = max(0.0, float(chunk_seconds))
        self.chunk_vad = bool(chunk_vad)
        self.filter_confidence = bool(filter_confidence)
        self.no_speech_threshold = float(no_speech_threshold)
        self.log_prob_threshold = float(log_prob_threshold)
        self.compression_ratio_threshold = float(compression_ratio_threshold)
        self.actual_device: str | None = None

    def _keep_segment(self, segment) -> bool:
        if not self.filter_confidence:
            return True
        no_speech = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
        logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
        ratio = float(getattr(segment, "compression_ratio", 0.0) or 0.0)
        return not (
            no_speech > self.no_speech_threshold
            or logprob < self.log_prob_threshold
            or ratio > self.compression_ratio_threshold
        )

    def _transcribe_chunked(
        self,
        model,
        audio_input,
        language: str,
        prompt: str | None,
        total_seconds: float,
        progress: ProgressFn | None,
    ) -> list[Segment]:
        """按固定时长切块，避免 VAD 把长段语音并成一段后漏识别。"""
        rate = 16000
        step = max(1, int(self.chunk_seconds * rate))
        collected: list[Segment] = []
        for offset in range(0, len(audio_input), step):
            part = audio_input[offset : offset + step]
            kwargs = {
                "language": language,
                "vad_filter": self.chunk_vad,
                "word_timestamps": False,
                "beam_size": self.beam_size,
                "condition_on_previous_text": False,
                "temperature": 0.0,
            }
            if offset == 0 and prompt:
                kwargs["initial_prompt"] = prompt
            if self.hotwords:
                kwargs["hotwords"] = self.hotwords
            segments, _info = model.transcribe(part, **kwargs)
            for segment in segments:
                text = segment.text.strip()
                if prompt:
                    for prefix in (
                        prompt,
                        "请使用简体中文。",
                        "以下是课堂普通话讲解，请使用简体中文。",
                    ):
                        if text.startswith(prefix):
                            text = text[len(prefix) :].lstrip("。,.， ")
                            break
                    if not text or text in prompt:
                        continue
                if not text or not self._keep_segment(segment):
                    continue
                start = offset / rate + float(segment.start)
                end = offset / rate + float(segment.end)
                collected.append(
                    Segment(
                        start=start,
                        end=end,
                        text=text,
                        confidence=float(
                            getattr(segment, "avg_logprob", 0.0) or 0.0
                        ),
                    )
                )
            processed = min(total_seconds, (offset + step) / rate)
            if progress is not None:
                progress(len(collected), processed, total_seconds)
        return collected

    def transcribe(
        self,
        audio: Path,
        *,
        language: str = "zh",
        progress: ProgressFn | None = None,
    ) -> list[Segment]:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise AsrError("未安装 faster-whisper；pip install faster-whisper") from exc
        source = self.model_path or self.model
        extra = {}
        if self.download_root:
            extra["download_root"] = self.download_root

        def load(device: str, compute_type: str):
            return WhisperModel(source, device=device, compute_type=compute_type, **extra)

        _ensure_cuda_dlls()
        try:
            if self.device == "auto":
                try:
                    model = load("cuda", self.compute_type or "float16")
                    self.actual_device = "cuda"
                    log.info("ASR 使用 GPU（%s）", self.compute_type or "float16")
                except Exception as exc:
                    log.warning("CUDA 不可用，回退 CPU：%s", exc)
                    model = load("cpu", "int8")
                    self.actual_device = "cpu"
            else:
                default_type = "float16" if self.device == "cuda" else "int8"
                model = load(self.device, self.compute_type or default_type)
                self.actual_device = self.device
        except Exception as exc:  # 下载/加载失败时给出可操作提示
            raise AsrError(
                f"加载 ASR 模型失败：{exc}。"
                "可将模型下载到本地并设置 BUAA_REC_ASR_MODEL_PATH"
            ) from exc
        audio_input = _load_audio_16k(audio)
        prompt = self.prompt or (
            "以下是普通话的句子，请使用简体中文。" if language == "zh" else None
        )
        kwargs = {
            "language": language,
            "vad_filter": True,
            "word_timestamps": False,
            "initial_prompt": prompt,
            "beam_size": self.beam_size,
            "condition_on_previous_text": self.condition_on_previous_text,
        }
        if self.hotwords:
            kwargs["hotwords"] = self.hotwords
        if self.hallucination_silence_threshold is not None:
            kwargs["hallucination_silence_threshold"] = (
                self.hallucination_silence_threshold
            )

        total_seconds = len(audio_input) / 16000.0

        def run_full(current) -> list:
            segments, _info = current.transcribe(audio_input, **kwargs)
            collected = []
            for index, segment in enumerate(segments, 1):
                collected.append(segment)
                if index % 25 == 0:
                    log.info(
                        "ASR 进度：%d 段，约 %.0f 秒", index, float(segment.end)
                    )
                if progress is not None and index % 25 == 0:
                    progress(index, float(segment.end), total_seconds)
            if progress is not None:
                progress(len(collected), total_seconds, total_seconds)
            return collected

        def run(current) -> list:
            if self.chunk_seconds > 0:
                return self._transcribe_chunked(
                    current,
                    audio_input,
                    language,
                    prompt,
                    total_seconds,
                    progress,
                )
            return run_full(current)

        try:
            raw = run(model)
            if self.chunk_seconds > 0 and not raw:
                log.warning("分块 ASR 无结果，回退整段识别")
                raw = run_full(model)
        except RuntimeError as exc:
            message = str(exc).lower()
            cuda_failure = any(
                key in message for key in ("cublas", "cudnn", "cuda")
            )
            if self.device == "auto" and cuda_failure:
                log.warning("GPU 推理失败，回退 CPU：%s", exc)
                model = load("cpu", "int8")
                self.actual_device = "cpu"
                raw = run(model)
            else:
                raise AsrError(f"ASR 推理失败：{exc}") from exc
        return [
            Segment(start=float(s.start), end=float(s.end), text=s.text.strip())
            for s in raw
            if s.text.strip()
        ]


class FunAsrBackend:
    name = "funasr"

    def __init__(self, model: str = "paraformer-zh") -> None:
        self.model = model

    def transcribe(
        self,
        audio: Path,
        *,
        language: str = "zh",
        progress: ProgressFn | None = None,
    ) -> list[Segment]:
        try:
            from funasr import AutoModel
        except ImportError as exc:
            raise AsrError("未安装 funasr；pip install funasr") from exc
        model = AutoModel(model=self.model, vad_model="fsmn-vad", punc_model="ct-punc")
        result = model.generate(input=str(audio), sentence_timestamp=True)
        segments: list[Segment] = []
        for item in result or []:
            for sentence in item.get("sentence_info", []) or []:
                text = str(sentence.get("text", "")).strip()
                if not text:
                    continue
                segments.append(
                    Segment(
                        start=float(sentence.get("start", 0)) / 1000.0,
                        end=float(sentence.get("end", 0)) / 1000.0,
                        text=text,
                    )
                )
        return segments


class CommandBackend:
    """调用外部命令，输出 JSON 数组或 JSON Lines：{start,end,text,confidence?}。"""

    name = "command"

    def __init__(self, template: str) -> None:
        self.template = template

    def transcribe(
        self,
        audio: Path,
        *,
        language: str = "zh",
        progress: ProgressFn | None = None,
    ) -> list[Segment]:
        command = self.template.format(audio=str(audio), language=language)
        proc = subprocess.run(command, shell=True, capture_output=True, text=True)
        if proc.returncode != 0:
            raise AsrError(f"ASR 命令失败：{proc.stderr[-800:]}")
        raw = proc.stdout.strip()
        if not raw:
            return []
        try:
            if raw.startswith("["):
                items = json.loads(raw)
            else:
                items = [json.loads(line) for line in raw.splitlines() if line.strip()]
        except json.JSONDecodeError as exc:
            raise AsrError("ASR 命令输出不是合法 JSON") from exc
        return [Segment(**item) for item in items]


def _pick_audio(package: LecturePackage) -> tuple[Path, float]:
    manifest = load_manifest(package)
    for role in ("audio", "teacher", "ppt"):
        entry = manifest.get(role)
        if entry is None or entry.status != "complete":
            continue
        path = package.path(entry.path)
        if not path.exists():
            continue
        if media.has_video(path) and not media.has_audio(path):
            continue
        return path, float(entry.offset or 0.0)
    raise AsrError("没有可用音轨；先 fetch 音频或视频流")


def run(
    package: LecturePackage,
    backend: Backend,
    *,
    language: str = "zh",
    force: bool = False,
    progress: ProgressFn | None = None,
) -> Path:
    manifest = load_manifest(package)
    source, _offset = _pick_audio(package)
    audio = package.path("transcript", "audio.wav")
    if force or not audio.exists():
        media.extract_audio(source, audio)

    segments = sorted(
        backend.transcribe(audio, language=language, progress=progress),
        key=lambda s: s.start,
    )
    previous = -1.0
    for segment in segments:
        if segment.start < previous - 1e-6:
            raise AsrError("ASR 输出时间戳不是单调递增")
        if segment.end < segment.start:
            raise AsrError("ASR 片段 end 小于 start")
        previous = segment.start

    output = package.path("transcript", "transcript.json")
    atomic_write_json(
        output,
        {
            "schema_version": 1,
            "model": backend.name,
            "language": language,
            "audio": {"path": package.relative(audio), "sha256": sha256_file(audio)},
            "segments": [segment.to_dict() for segment in segments],
        },
    )
    manifest.stages["asr"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "input_hash": sha256_file(source),
        "backend": backend.name,
        "segments": len(segments),
    }
    save_manifest(package, manifest)
    return output
