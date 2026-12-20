"""多模态转录修复：投影帧文字 + 原 ASR + 上下文，逐段复原。"""

from __future__ import annotations

import json
import logging
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import llm, transcript
from .acq.downloader import sha256_file
from .core.atomic import atomic_write_json
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, save_manifest
from .core.models import now_iso
from .llm import _escape_latex_backslashes

log = logging.getLogger(__name__)

PROMPT_VERSION = "3"
DEFAULT_WORKERS = 8
BATCH_SEGMENTS = 6
MIN_FRAME_BYTES = 60_000
MAX_RATIO = 6.0
MIN_RATIO = 0.25
BOARD_CACHE = "transcript/board_text.json"
REPAIRED = "transcript/transcript.repaired.json"

ProgressFn = Callable[[str, float | None], None]


class RepairError(BuaaRecError):
    pass


@dataclass
class RepairStats:
    segments: int = 0
    frames: int = 0
    batches: int = 0
    changed: int = 0
    board_source: int = 0
    inferred_source: int = 0
    uncertain: int = 0
    confident: int = 0
    failed_batches: int = 0
    rejected_length: int = 0
    board_failed: int = 0
    usage: dict | None = None


def _parse_json(text: str, *, expect: str | None = None):
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    pairs = (("{", "}"), ("[", "]"))
    if expect == "array":
        pairs = (("[", "]"), ("{", "}"))
    for opener, closer in pairs:
        left = cleaned.find(opener)
        right = cleaned.rfind(closer)
        if left >= 0 and right > left:
            raw = cleaned[left : right + 1]
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                try:
                    value = json.loads(_escape_latex_backslashes(raw))
                except json.JSONDecodeError:
                    continue
            if expect == "object" and not isinstance(value, dict):
                continue
            if expect == "array" and not isinstance(value, list):
                continue
            return value
    raise RepairError("LLM 输出不是合法 JSON")


def _image_path(package: LecturePackage, crop: dict) -> Path:
    return package.path(str(crop.get("path") or ""))


def _board_crops(package: LecturePackage) -> list[dict]:
    path = package.path("board", "board.json")
    if not path.exists():
        raise RepairError("缺少板书索引；先运行 board")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RepairError(f"无法读取板书索引 {path}: {exc}") from exc
    crops = data.get("crops") or []
    if not isinstance(crops, list) or not crops:
        raise RepairError("板书索引没有可用帧")
    return [item for item in crops if isinstance(item, dict)]


def _interval_distance(start: float, crop: dict) -> float:
    begin = float(crop.get("start", 0) or 0)
    end = float(crop.get("end", 0) or 0)
    if begin <= start <= end:
        return 0.0
    return min(abs(start - begin), abs(start - end))


def _choose_crop(
    package: LecturePackage, crops: list[dict], start: float
) -> dict:
    usable = [
        crop
        for crop in crops
        if _image_path(package, crop).exists()
        and _image_path(package, crop).stat().st_size >= MIN_FRAME_BYTES
    ]
    if not usable:
        usable = [crop for crop in crops if _image_path(package, crop).exists()]
    if not usable:
        raise RepairError("板书帧文件不存在")
    containing = [
        crop
        for crop in usable
        if float(crop.get("start", 0) or 0) <= start <= float(crop.get("end", 0) or 0)
    ]
    if containing:
        return max(containing, key=lambda crop: float(crop.get("start", 0) or 0))
    return min(
        usable,
        key=lambda crop: (
            _interval_distance(start, crop),
            float(crop.get("start", 0) or 0),
        ),
    )


def _load_board_cache(package: LecturePackage) -> dict:
    path = package.path(BOARD_CACHE)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    frames = data.get("frames") if isinstance(data, dict) else None
    return frames if isinstance(frames, dict) else {}


def _save_board_cache(package: LecturePackage, frames: dict) -> None:
    atomic_write_json(
        package.path(BOARD_CACHE),
        {"schema_version": 1, "frames": frames},
    )


class _Clients:
    def __init__(self, config: llm.LlmConfig) -> None:
        self.config = config
        self.local = threading.local()

    def get(self) -> llm.LlmClient:
        client = getattr(self.local, "client", None)
        if client is None:
            client = llm.LlmClient(self.config)
            self.local.client = client
        return client


def _board_text(
    package: LecturePackage,
    client: llm.LlmClient,
    crop: dict,
) -> tuple[str, bool]:
    image = _image_path(package, crop)
    content = [
        {
            "type": "text",
            "text": (
                "请逐字转录这张投影/板书图片中的中文字、公式和符号；"
                "公式用 LaTeX；保留编号和项目符号。只输出 JSON："
                '{"text":"..."}'
            ),
        },
        llm.image_block(image),
    ]
    for attempt in range(2):
        try:
            raw = client.chat(
                [
                    {
                        "role": "system",
                        "content": "你是板书转录助手，只输出 JSON。",
                    },
                    {"role": "user", "content": content},
                ],
                max_tokens=2000,
            )
            data = _parse_json(raw, expect="object")
            if not isinstance(data, dict):
                raise RepairError("板书输出不是对象")
            text = str(data.get("text", "") or "").strip()
            return text, bool(text)
        except (llm.LlmError, RepairError, ValueError, TypeError, OSError):
            if attempt == 0:
                content.append(
                    {
                        "type": "text",
                        "text": "只输出严格 JSON 对象，不要解释，不要代码块。",
                    }
                )
    return "", False


def _repair_batch(
    package: LecturePackage,
    client: llm.LlmClient,
    batch: list[dict],
) -> tuple[list[tuple[int, dict]], bool]:
    lines = "\n".join(
        f'[{item["index"]}] {item["start"]:.1f}s {item["base"]}' for item in batch
    )
    board = batch[0].get("board_text", "").strip() or "（本帧没有可读投影文字）"
    prompt = f"""这是复变函数课堂。ASR 可能严重损坏；请以投影原文为主复原教师原话。
规则：
1. 如果本段在讲投影中的某一句/某个公式，直接采用投影中的完整句子或公式，不要保留 ASR 乱码。
2. 如果投影只给出证明开头，允许用标准数学推理补全教师正在说的证明步骤，但不要编造投影之外的新定理。
3. 不要合并或拆分段落；每个 index 只输出一次。
4. 不确定时 uncertain=true；source 填 board/asr/inferred。
只输出 JSON 数组，每项：{{"index":整数,"text":"...","source":"board|asr|inferred","uncertain":true/false}}

对应投影原文：
{board}

ASR：
{lines}"""
    content = [
        {"type": "text", "text": prompt},
        llm.image_block(_image_path(package, batch[0]["crop"])),
    ]
    for attempt in range(2):
        try:
            raw = client.chat(
                [
                    {
                        "role": "system",
                        "content": "你是复变函数课堂转录复原助手，只输出 JSON。",
                    },
                    {"role": "user", "content": content},
                ],
                max_tokens=4096,
            )
            parsed = _parse_json(raw, expect="array")
            if not isinstance(parsed, list):
                raise RepairError("复核输出不是数组")
            rows = []
            for row in parsed:
                if not isinstance(row, dict):
                    continue
                try:
                    rows.append((int(row.get("index")), row))
                except (TypeError, ValueError):
                    continue
            return rows, True
        except (llm.LlmError, RepairError, ValueError, TypeError, OSError):
            if attempt == 0:
                content.append(
                    {
                        "type": "text",
                        "text": "只输出严格 JSON 数组，不要解释，不要代码块。",
                    }
                )
    return [], False


def _apply(
    items: list[dict],
    rows_by_index: dict[int, dict],
    *,
    apply_uncertain: bool,
) -> None:
    for item in items:
        row = rows_by_index.get(item["index"])
        repaired = item["base"]
        source = "asr"
        uncertain = True
        if row is not None:
            candidate = str(row.get("text", "") or "").strip()
            if candidate:
                repaired = candidate
            source = str(row.get("source", "inferred")).lower()
            if source not in ("board", "asr", "inferred"):
                source = "inferred"
            uncertain = bool(row.get("uncertain", True))
        if uncertain and not apply_uncertain:
            repaired = item["base"]
            source = "asr"
        ratio = len(repaired) / max(1, len(item["base"]))
        if ratio > MAX_RATIO or ratio < MIN_RATIO:
            repaired = item["base"]
            source = "asr"
            uncertain = True
            item["status"] = "rejected_length"
        else:
            item["status"] = "changed" if repaired != item["base"] else "unchanged"
        item["repaired"] = repaired
        item["source"] = source
        item["uncertain"] = uncertain
        item["changed"] = repaired != item["base"]


def run(
    package: LecturePackage,
    client: llm.LlmClient,
    *,
    force: bool = False,
    workers: int = DEFAULT_WORKERS,
    apply_uncertain: bool = True,
    progress: ProgressFn | None = None,
) -> Path:
    source = transcript.source_path(package)
    if not source.exists():
        raise RepairError(f"缺少原始转录：{source}")
    crops = _board_crops(package)
    board_path = package.path("board", "board.json")
    board_sha = sha256_file(board_path)
    source_sha = sha256_file(source)
    try:
        source_data = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RepairError(f"无法读取原始转录 {source}: {exc}") from exc
    segments = source_data.get("segments") or []
    if not segments:
        raise RepairError("原始转录没有片段")

    output = package.path(REPAIRED)
    if output.exists() and not force:
        try:
            cached = json.loads(output.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            cached = {}
        if (
            cached.get("source_sha256") == source_sha
            and cached.get("board_sha256") == board_sha
            and cached.get("prompt_version") == PROMPT_VERSION
            and cached.get("model") == client.config.model
            and cached.get("apply_uncertain", True) == apply_uncertain
        ):
            manifest = load_manifest(package)
            record = manifest.stages.get("repair") or {}
            failed = int((cached.get("stats") or {}).get("failed_batches", 0) or 0)
            status = "partial" if failed else "complete"
            manifest.stages.pop("termfix", None)
            if record.get("status") != status:
                manifest.stages["repair"] = {
                    "status": status,
                    "updated_at": now_iso(),
                    "input_hash": source_sha,
                    "output_hash": sha256_file(output),
                    "model": client.config.model,
                    "prompt_version": PROMPT_VERSION,
                    "board_sha256": board_sha,
                    "failed_batches": failed,
                }
            save_manifest(package, manifest)
            if progress is not None:
                progress("已有有效修复，跳过", 100.0)
            return output

    if progress is not None:
        progress("配对投影帧", 2.0)
    from opencc import OpenCC

    cc = OpenCC("t2s")
    items: list[dict] = []
    for index, segment in enumerate(segments):
        start = float(segment.get("start", 0) or 0)
        crop = _choose_crop(package, crops, start)
        raw = str(segment.get("text", "") or "")
        items.append(
            {
                "index": index,
                "start": start,
                "end": float(segment.get("end", 0) or 0),
                "original": raw,
                "base": cc.convert(raw),
                "crop": crop,
                "image": str(crop.get("path") or ""),
                "board_text": "",
                "repaired": "",
                "changed": False,
                "uncertain": True,
                "source": "asr",
                "status": "pending",
            }
        )

    unique_crops: dict[str, dict] = {}
    for item in items:
        unique_crops.setdefault(item["image"], item["crop"])
    board_cache = _load_board_cache(package)
    cached_frames: dict[str, str] = {}
    todo: list[tuple[str, dict]] = []
    for image, crop in unique_crops.items():
        entry = board_cache.get(str(crop.get("id") or image)) or {}
        frame_sha = sha256_file(_image_path(package, crop))
        if (
            isinstance(entry, dict)
            and entry.get("sha256") == frame_sha
            and str(entry.get("text") or "").strip()
        ):
            cached_frames[image] = str(entry["text"]).strip()
        else:
            todo.append((image, crop))

    if progress is not None:
        progress(f"提取投影文字：{len(todo)} 帧", 5.0)
    clients = _Clients(client.config)
    usage = Counter()
    usage_lock = threading.Lock()
    board_failed = 0
    board_texts = dict(cached_frames)
    workers = max(1, min(16, int(workers)))

    def board_task(image: str, crop: dict) -> tuple[str, str, bool]:
        worker_client = clients.get()
        text, ok = _board_text(package, worker_client, crop)
        if worker_client.last_usage:
            with usage_lock:
                for key, value in worker_client.last_usage.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        usage[key] += int(value)
            worker_client.last_usage = None
        return image, text, ok

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(board_task, image, crop) for image, crop in todo]
        for number, future in enumerate(as_completed(futures), start=1):
            image, text, ok = future.result()
            board_texts[image] = text
            if not ok:
                board_failed += 1
            if progress is not None:
                progress(
                    f"投影文字 {number}/{len(todo)}",
                    5.0 + 35.0 * number / max(1, len(todo)),
                )

    for item in items:
        item["board_text"] = board_texts.get(item["image"], "")
    new_cache = {}
    for item in items:
        crop = item["crop"]
        frame_id = str(crop.get("id") or item["image"])
        new_cache[frame_id] = {
            "path": item["image"],
            "sha256": sha256_file(_image_path(package, crop)),
            "text": item["board_text"],
        }
    _save_board_cache(package, new_cache)

    batches: list[list[dict]] = []
    current: list[dict] = []
    for item in items:
        if current and (
            len(current) >= BATCH_SEGMENTS
            or item["image"] != current[-1]["image"]
        ):
            batches.append(current)
            current = []
        current.append(item)
    if current:
        batches.append(current)

    if progress is not None:
        progress(f"逐段修复：{len(batches)} 批", 40.0)
    rows_by_index: dict[int, dict] = {}
    failed_batches = 0
    done_batches = 0
    lock = threading.Lock()

    def repair_task(batch: list[dict]) -> tuple[list[tuple[int, dict]], bool]:
        worker_client = clients.get()
        rows, ok = _repair_batch(package, worker_client, batch)
        if worker_client.last_usage:
            with usage_lock:
                for key, value in worker_client.last_usage.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        usage[key] += int(value)
            worker_client.last_usage = None
        return rows, ok

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(repair_task, batch): batch for batch in batches}
        for future in as_completed(futures):
            rows, ok = future.result()
            with lock:
                done_batches += 1
                if not ok:
                    failed_batches += 1
                for index, row in rows:
                    rows_by_index[index] = row
                if progress is not None:
                    progress(
                        f"逐段修复 {done_batches}/{len(batches)}",
                        40.0 + 55.0 * done_batches / max(1, len(batches)),
                    )

    _apply(items, rows_by_index, apply_uncertain=apply_uncertain)
    repaired_segments = []
    for index, segment in enumerate(segments):
        record = dict(segment)
        record["text"] = items[index]["repaired"]
        repaired_segments.append(record)

    stats = RepairStats(
        segments=len(items),
        frames=len(unique_crops),
        batches=len(batches),
        changed=sum(1 for item in items if item["changed"]),
        board_source=sum(1 for item in items if item["source"] == "board"),
        inferred_source=sum(1 for item in items if item["source"] == "inferred"),
        uncertain=sum(1 for item in items if item["uncertain"]),
        confident=sum(1 for item in items if not item["uncertain"]),
        failed_batches=failed_batches,
        rejected_length=sum(1 for item in items if item["status"] == "rejected_length"),
        board_failed=board_failed,
        usage=dict(usage),
    )
    payload = {
        "schema_version": 1,
        "source": transcript.SOURCE,
        "source_sha256": source_sha,
        "board_sha256": board_sha,
        "model": client.config.model,
        "prompt_version": PROMPT_VERSION,
        "workers": workers,
        "apply_uncertain": apply_uncertain,
        "stats": stats.__dict__,
        "items": [{k: v for k, v in item.items() if k != "crop"} for item in items],
        "segments": repaired_segments,
    }
    atomic_write_json(output, payload)
    manifest = load_manifest(package)
    manifest.stages.pop("termfix", None)
    status = "partial" if failed_batches else "complete"
    manifest.stages["repair"] = {
        "status": status,
        "updated_at": now_iso(),
        "input_hash": source_sha,
        "output_hash": sha256_file(output),
        "model": client.config.model,
        "prompt_version": PROMPT_VERSION,
        "board_sha256": board_sha,
        "segments": stats.segments,
        "changed": stats.changed,
        "board_source": stats.board_source,
        "inferred_source": stats.inferred_source,
        "uncertain": stats.uncertain,
        "failed_batches": stats.failed_batches,
        "board_failed": stats.board_failed,
    }
    save_manifest(package, manifest)
    if progress is not None:
        progress(f"完成：改动 {stats.changed} 段", 100.0)
    return output
