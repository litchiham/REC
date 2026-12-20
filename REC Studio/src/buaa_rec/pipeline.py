"""阶段编排与断点续跑。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import asr, board, chapters, llm, render, repair, slides, timeline
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, save_manifest
from .core.models import now_iso

STAGES = ("asr", "slides", "board", "repair", "timeline", "material", "render")
log = logging.getLogger(__name__)


@dataclass
class RunOptions:
    asr_backend: asr.Backend | None = None
    language: str = "zh"
    fps: float = 1.0
    segment_seconds: float = 180.0
    llm_config: llm.LlmConfig | None = None
    max_segments: int | None = None
    chapterized: bool = False
    chapter_model: str = "deepseek-chat"
    repair: bool = True
    repair_model: str = "deepseek-chat"
    repair_workers: int = 8
    repair_apply_uncertain: bool = True
    should_stop: Callable[[], bool] | None = None
    progress: Callable[[dict], None] | None = None
    extra: dict = field(default_factory=dict)


def _report(options: RunOptions, payload: dict) -> None:
    if options.progress is None:
        return
    try:
        options.progress(payload)
    except Exception:  # 进度上报不得影响主流程
        pass


def _mark(package: LecturePackage, stage: str, status: str, **extra) -> None:
    manifest = load_manifest(package)
    record = {"status": status, "updated_at": now_iso()}
    record.update(extra)
    manifest.stages[stage] = record
    save_manifest(package, manifest)


def run(
    package: LecturePackage,
    *,
    options: RunOptions | None = None,
    stages: list[str] | None = None,
    force: bool = False,
) -> dict[str, str]:
    options = options or RunOptions()
    selected = stages or list(STAGES)
    unknown = [name for name in selected if name not in STAGES]
    if unknown:
        raise BuaaRecError(f"未知阶段：{', '.join(unknown)}")

    results: dict[str, str] = {}
    for stage in selected:
        if options.should_stop is not None and options.should_stop():
            _mark(package, stage, "cancelled")
            raise BuaaRecError("任务已取消")
        _report(
            options,
            {"stage": stage, "status": "running", "percent": 0, "detail": "开始"},
        )
        try:
            result = _run_stage(package, stage, options, force)
        except BuaaRecError as exc:
            _report(
                options,
                {"stage": stage, "status": "failed", "detail": str(exc)},
            )
            _mark(package, stage, "failed", error=str(exc))
            raise
        results[stage] = result
        _report(
            options,
            {"stage": stage, "status": "complete", "percent": 100, "detail": result},
        )
    return results


def _run_stage(
    package: LecturePackage, stage: str, options: RunOptions, force: bool
) -> str:
    if stage == "asr":
        if options.asr_backend is None:
            return "skipped: 未指定 ASR 后端"
        _mark(package, "asr", "running")

        def asr_progress(index: int, processed: float, total: float) -> None:
            percent = (processed / total * 100.0) if total else None
            _report(
                options,
                {
                    "stage": "asr",
                    "status": "running",
                    "current": index,
                    "processed": round(processed, 1),
                    "total": round(total, 1),
                    "percent": percent,
                    "detail": f"已识别 {index} 段，约 {int(processed)} 秒",
                },
            )

        asr.run(
            package,
            options.asr_backend,
            language=options.language,
            force=force,
            progress=asr_progress,
        )
        return "complete"

    if stage == "slides":
        manifest = load_manifest(package)
        entry = manifest.get("ppt")
        if entry is None or entry.status != "complete":
            return "skipped: 没有 PPT 流"
        _mark(package, "slides", "running")

        def slides_progress(detail: str, percent: float | None) -> None:
            _report(
                options,
                {
                    "stage": "slides",
                    "status": "running",
                    "percent": percent,
                    "detail": detail,
                },
            )

        slides.run(package, fps=options.fps, force=force, progress=slides_progress)
        return "complete"

    if stage == "board":
        manifest = load_manifest(package)
        entry = manifest.get("teacher")
        if entry is None or entry.status != "complete":
            _mark(package, "board", "skipped", error="没有教师流")
            return "skipped: 没有教师流"
        try:
            board.load_rois(package)
        except board.BoardError:
            _mark(
                package,
                "board",
                "skipped",
                error="未配置黑板 ROI；请先在板书节点框选黑板区域",
            )
            return "skipped: 未配置黑板 ROI"
        _mark(package, "board", "running")

        def board_progress(detail: str, percent: float | None) -> None:
            _report(
                options,
                {
                    "stage": "board",
                    "status": "running",
                    "percent": percent,
                    "detail": detail,
                },
            )

        board.run(package, fps=options.fps, force=force, progress=board_progress)
        return "complete"

    if stage == "repair":
        if not options.repair:
            _mark(package, "repair", "skipped", error="已关闭多模态修复")
            return "skipped: 已关闭"
        if options.llm_config is None:
            _mark(package, "repair", "skipped", error="未配置 LLM")
            return "skipped: 未配置 LLM"
        if not package.path("transcript", "transcript.json").exists():
            _mark(package, "repair", "skipped", error="缺少转录")
            return "skipped: 缺少转录"
        if not package.path("board", "board.json").exists():
            _mark(package, "repair", "skipped", error="缺少板书")
            return "skipped: 缺少板书"
        _mark(package, "repair", "running")

        def repair_progress(detail: str, percent: float | None) -> None:
            _report(
                options,
                {
                    "stage": "repair",
                    "status": "running",
                    "percent": percent,
                    "detail": detail,
                },
            )

        config = replace(
            options.llm_config,
            model=options.repair_model or options.llm_config.model,
        )
        try:
            repair.run(
                package,
                llm.LlmClient(config),
                force=force,
                workers=options.repair_workers,
                apply_uncertain=options.repair_apply_uncertain,
                progress=repair_progress,
            )
        except repair.RepairError as exc:
            # 多模态修复是可选增强；失败时保留原始转录，但必须记录原因。
            log.warning("多模态修复跳过：%s", exc)
            _mark(package, "repair", "skipped", error=str(exc))
            return f"skipped: {exc}"
        record = load_manifest(package).stages.get("repair") or {}
        if record.get("status") == "partial":
            return f"partial: 失败批次 {record.get('failed_batches', 0)}"
        return "complete"

    if stage == "timeline":
        _mark(package, "timeline", "running")

        def timeline_progress(detail: str, percent: float | None) -> None:
            _report(
                options,
                {
                    "stage": "timeline",
                    "status": "running",
                    "percent": percent,
                    "detail": detail,
                },
            )

        timeline.run(
            package,
            segment_seconds=options.segment_seconds,
            force=force,
            progress=timeline_progress,
        )
        return "complete"

    if stage == "material":
        if options.llm_config is None:
            return "skipped: 未配置 LLM"
        _mark(package, "material", "running")
        if options.chapterized:
            config = replace(
                options.llm_config,
                model=options.chapter_model or "deepseek-chat",
            )

            def chapter_progress(
                detail: str, percent: float | None
            ) -> None:
                _report(
                    options,
                    {
                        "stage": "material",
                        "status": "running",
                        "percent": percent,
                        "detail": detail,
                    },
                )

            chapters.run_chapterized(
                package,
                llm.LlmClient(config),
                force=force,
                progress=chapter_progress,
            )
            return "complete"

        client = llm.LlmClient(options.llm_config)

        def llm_progress(index: int, total: int, segment_id: str) -> None:
            percent = (index / total * 100.0) if total else None
            _report(
                options,
                {
                    "stage": "material",
                    "status": "running",
                    "current": index,
                    "total": total,
                    "percent": percent,
                    "detail": f"生成 {index}/{total} 段（{segment_id}）",
                },
            )

        llm.run(
            package,
            client,
            force=force,
            max_segments=options.max_segments,
            progress=llm_progress,
        )
        return "complete"

    if stage == "render":
        if not package.path("material", "material.md").exists():
            return "skipped: 缺少 material.md"
        _mark(package, "render", "running")

        def render_progress(detail: str, percent: float | None) -> None:
            _report(
                options,
                {
                    "stage": "render",
                    "status": "running",
                    "percent": percent,
                    "detail": detail,
                },
            )

        render.run(package, force=force, progress=render_progress)
        return "complete"

    raise BuaaRecError(f"未实现的阶段：{stage}")
