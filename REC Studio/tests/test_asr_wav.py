from __future__ import annotations

import types
import wave

import numpy as np
import pytest

from buaa_rec.asr import FasterWhisperBackend, _read_wav, load_asr_config
from buaa_rec.core.errors import BuaaRecError


def _write_wav(path, samples: np.ndarray, channels: int = 1, rate: int = 16000):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.astype(np.int16).tobytes())


def test_read_wav_mono(tmp_path):
    path = tmp_path / "a.wav"
    _write_wav(path, np.array([0, 16384, -16384]))
    data = _read_wav(path)
    assert data.shape == (3,)
    assert abs(float(data[0])) < 1e-6
    assert abs(float(data[1]) - 0.5) < 1e-3


def test_read_wav_stereo_averages(tmp_path):
    path = tmp_path / "b.wav"
    _write_wav(path, np.array([16384, -16384, 16384, -16384]), channels=2)
    data = _read_wav(path)
    assert data.shape == (2,)
    assert abs(float(data[0])) < 1e-6


def test_load_asr_config(tmp_path):
    (tmp_path / "asr.config.json").write_text(
        '{"backend": "faster-whisper", "model_path": "D:\\\\models\\\\small"}',
        encoding="utf-8",
    )
    config = load_asr_config(tmp_path)
    assert config["backend"] == "faster-whisper"
    assert config["model_path"].endswith("small")


def test_read_wav_rejects_wrong_rate(tmp_path):
    path = tmp_path / "c.wav"
    _write_wav(path, np.zeros(10), rate=22050)
    with pytest.raises(BuaaRecError):
        _read_wav(path)


def test_faster_whisper_falls_back_to_cpu(tmp_path, monkeypatch):
    faster_whisper = pytest.importorskip("faster_whisper")

    class FakeModel:
        def __init__(self, source, device, compute_type, **kwargs):
            self.device = device

        def transcribe(self, audio, **kwargs):
            if self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found")
            return iter([types.SimpleNamespace(start=0.0, end=1.0, text="回退成功")]), None

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    path = tmp_path / "d.wav"
    _write_wav(path, np.zeros(16000))

    backend = FasterWhisperBackend(device="auto", model_path="fake-model")
    segments = backend.transcribe(path)

    assert segments[0].text == "回退成功"
    assert backend.actual_device == "cpu"


def test_chunked_transcription_offsets_and_filters():
    class FakeModel:
        def transcribe(self, part, **kwargs):
            return (
                [
                    types.SimpleNamespace(
                        start=1.0,
                        end=2.0,
                        text="保留",
                        no_speech_prob=0.1,
                        avg_logprob=-0.2,
                        compression_ratio=1.1,
                    ),
                    types.SimpleNamespace(
                        start=3.0,
                        end=4.0,
                        text="噪声",
                        no_speech_prob=0.9,
                        avg_logprob=-0.2,
                        compression_ratio=1.1,
                    ),
                ],
                None,
            )

    backend = FasterWhisperBackend(model_path="fake", chunk_seconds=30)
    audio = np.zeros(16000 * 65, dtype=np.float32)
    segments = backend._transcribe_chunked(
        FakeModel(), audio, "zh", None, 65.0, None
    )

    assert [item.text for item in segments] == ["保留", "保留", "保留"]
    assert segments[0].start == 1.0
    assert segments[1].start == 31.0
    assert segments[2].start == 61.0


def test_chunked_strips_prompt_leak():
    class FakeModel:
        def transcribe(self, part, **kwargs):
            return (
                [
                    types.SimpleNamespace(
                        start=0.0,
                        end=1.0,
                        text="请使用简体中文。保留",
                        no_speech_prob=0.1,
                        avg_logprob=-0.2,
                        compression_ratio=1.1,
                    )
                ],
                None,
            )

    backend = FasterWhisperBackend(model_path="fake", chunk_seconds=30)
    segments = backend._transcribe_chunked(
        FakeModel(),
        np.zeros(16000 * 5, dtype=np.float32),
        "zh",
        "以下是课堂普通话讲解，请使用简体中文。",
        5.0,
        None,
    )

    assert [item.text for item in segments] == ["保留"]
