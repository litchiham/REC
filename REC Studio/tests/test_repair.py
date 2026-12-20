from __future__ import annotations

import json
import os
import re
from pathlib import Path

from PIL import Image

from buaa_rec import llm as llm_mod
from buaa_rec import pipeline, repair, timeline, transcript
from buaa_rec.core.atomic import atomic_write_json
from buaa_rec.core.layout import LecturePackage
from buaa_rec.core.manifest import load_manifest, save_manifest, save_meta
from buaa_rec.core.models import CourseInfo, LectureInfo, Manifest, Meta
from buaa_rec.llm import LlmConfig, LlmError


class FakeClient:
    def __init__(
        self,
        *,
        repair_text="函数 $f(z)$ 在圆环域内解析，展开成洛朗级数。",
        fail=False,
        uncertain=False,
    ):
        self.config = LlmConfig(
            base_url="http://127.0.0.1:1", api_key="test", model="fake-model"
        )
        self.repair_text = repair_text
        self.fail = fail
        self.uncertain = uncertain
        self.calls: list[str] = []
        self.last_usage = {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
        }

    def chat(self, messages, *, max_tokens=8192):
        content = messages[-1].get("content")
        if isinstance(content, str):
            text = content
        else:
            text = "\n".join(
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        self.calls.append(text)
        if self.fail:
            raise LlmError("fake failure")
        if "逐字转录" in text:
            return json.dumps(
                {"text": "定理 设 $f(z)$ 在圆环域内解析，可展开成洛朗级数。"},
                ensure_ascii=False,
            )
        if "以投影原文为主" in text:
            indices = [int(value) for value in re.findall(r"^\[(\d+)\]", text, re.M)]
            rows = [
                {
                    "index": index,
                    "text": self.repair_text,
                    "source": "board",
                    "uncertain": self.uncertain,
                }
                for index in indices
            ]
            return json.dumps(rows, ensure_ascii=False)
        raise AssertionError(f"unexpected prompt: {text[:80]}")


def _package(tmp_path: Path) -> LecturePackage:
    package = LecturePackage.create(tmp_path / "data", "cs101", "l01").ensure()
    save_meta(
        package,
        Meta(
            course=CourseInfo("cs101", "复变函数"),
            lecture=LectureInfo("l01", "第一讲"),
        ),
    )
    save_manifest(package, Manifest(lecture_id="l01"))
    image = package.path("board", "br1_0001.png")
    image.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (80, 40), "white").save(image)
    atomic_write_json(
        package.path("board", "board.json"),
        {
            "schema_version": 1,
            "crops": [
                {
                    "id": "br1_0001",
                    "path": package.relative(image),
                    "start": 0.0,
                    "end": 800.0,
                }
            ],
        },
    )
    return package


def _write_transcript(package: LecturePackage, texts: list[str]) -> None:
    atomic_write_json(
        package.path("transcript", "transcript.json"),
        {
            "schema_version": 1,
            "model": "stub",
            "segments": [
                {"start": index * 2.0, "end": index * 2.0 + 2.0, "text": text}
                for index, text in enumerate(texts)
            ],
        },
    )


def _run_with_fake(package, fake, *, workers=1, apply_uncertain=True):
    old = llm_mod.LlmClient
    llm_mod.LlmClient = lambda config: fake
    try:
        return repair.run(
            package,
            fake,
            workers=workers,
            apply_uncertain=apply_uncertain,
        )
    finally:
        llm_mod.LlmClient = old


def test_repair_writes_derived_transcript_and_keeps_source(tmp_path):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數的展開。", "這是洛朗系數的定義。"])
    fake = FakeClient()

    output = _run_with_fake(package, fake)

    assert output == package.path("transcript", "transcript.repaired.json")
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["source_sha256"]
    assert data["segments"][0]["text"] == "函数 $f(z)$ 在圆环域内解析，展开成洛朗级数。"
    assert data["stats"]["changed"] == 2
    assert data["stats"]["board_source"] == 2
    assert load_manifest(package).stages["repair"]["status"] == "complete"
    original = json.loads(
        transcript.source_path(package).read_text(encoding="utf-8")
    )
    assert original["segments"][0]["text"] == "這是諾朗級數的展開。"


def test_repair_parses_latex_backslashes(tmp_path):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數的展開，請看下面的公式。"])
    fake = FakeClient(repair_text=r"$c_n=\frac{1}{2\pi i}\oint_C f(\zeta)d\zeta$")

    output = _run_with_fake(package, fake)

    data = json.loads(output.read_text(encoding="utf-8"))
    assert r"\frac" in data["segments"][0]["text"]
    assert data["stats"]["failed_batches"] == 0


def test_repair_can_keep_uncertain_original(tmp_path):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數。"])
    fake = FakeClient(uncertain=True)

    output = _run_with_fake(package, fake, apply_uncertain=False)

    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["stats"]["changed"] == 0
    assert data["segments"][0]["text"] == "这是诺朗级数。"


def test_repair_is_idempotent(tmp_path):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數。"])
    fake = FakeClient()
    _run_with_fake(package, fake)
    calls = len(fake.calls)
    _run_with_fake(package, fake)
    assert len(fake.calls) == calls


def test_stale_repaired_transcript_is_ignored(tmp_path):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數。"])
    _run_with_fake(package, FakeClient())
    _write_transcript(package, ["新的原始转录。"])
    assert transcript.load(package)["segments"][0]["text"] == "新的原始转录。"
    assert transcript.active_relative(package) == transcript.SOURCE


def test_timeline_prefers_repaired_transcript(tmp_path):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數。"])
    _run_with_fake(package, FakeClient())

    timeline.run(package, segment_seconds=10.0)

    data = json.loads(package.path("timeline.json").read_text(encoding="utf-8"))
    text = "".join(
        item["text"]
        for segment in data["segments"]
        for item in segment["transcript"]
    )
    assert "洛朗级数" in text
    assert "諾朗級數" not in text


def test_choose_crop_prefers_nearest_non_blank(tmp_path):
    package = _package(tmp_path)
    blank = package.path("board", "br1_0001.png")
    content = package.path("board", "br1_0010.png")
    blank.write_bytes(os.urandom(70_000))
    content.write_bytes(os.urandom(70_000))
    crops = [
        {"id": "blank", "path": package.relative(blank), "start": 359, "end": 365},
        {"id": "content", "path": package.relative(content), "start": 366, "end": 407},
    ]
    chosen = repair._choose_crop(package, crops, 365.6)
    assert chosen["id"] == "content"


def test_pipeline_repair_stage_completes(tmp_path):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數。"])
    fake = FakeClient()
    old = llm_mod.LlmClient
    llm_mod.LlmClient = lambda config: fake
    try:
        results = pipeline.run(
            package,
            options=pipeline.RunOptions(
                llm_config=fake.config,
                asr_backend=None,
                repair_workers=1,
            ),
            stages=["repair"],
        )
    finally:
        llm_mod.LlmClient = old
    assert results["repair"] == "complete"
    assert load_manifest(package).stages["repair"]["status"] == "complete"


def test_pipeline_repair_failure_skips_without_blocking(tmp_path, monkeypatch):
    package = _package(tmp_path)
    _write_transcript(package, ["這是諾朗級數。"])

    def fail(*args, **kwargs):
        raise repair.RepairError("fake failure")

    monkeypatch.setattr(repair, "run", fail)
    results = pipeline.run(
        package,
        options=pipeline.RunOptions(
            llm_config=LlmConfig(
                base_url="http://127.0.0.1:1", api_key="test", model="fake-model"
            ),
            asr_backend=None,
        ),
        stages=["repair"],
    )
    assert results["repair"].startswith("skipped:")
    assert load_manifest(package).stages["repair"]["status"] == "skipped"
