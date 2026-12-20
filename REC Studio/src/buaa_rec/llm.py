"""教案生成：分段结构化抽取 + 确定性合并。"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from .acq.downloader import sha256_file
from .core.atomic import atomic_write_json, atomic_write_text
from .core.errors import BuaaRecError, ConfigError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, load_meta, save_manifest
from .core.models import now_iso

log = logging.getLogger(__name__)

PROMPT_VERSION = "3"
SYSTEM_PROMPT = """你是课程教案整理助手。你的任务是把课堂语音、PPT 和板书整理成连贯、完整的教案。
只整理给定片段中真实出现的内容；不得虚构教师未讲授的新知识。
当语音转写有缺字、错字，或板书文字不完整时，请结合提供的板书/PPT 原始图片、
上下文和学科知识补全公式与表述，输出完整、闭合的 LaTeX。
不要输出“不确定”“无法确认”“表述不清”之类的占位表述。
唯一需要标记的是教师明确提到的作业或考试范围，使用 notice 字段：homework 或 exam。

输出严格 JSON，结构：
{"sections":[{"heading":"小标题","points":[
  {"text":"正文","formula":"完整 LaTeX 或空字符串","refs":["slide:s0001","board:b0001"],
   "notice":null,"ai_supplement":false}
]}]}

要求：
- 保持与上文的衔接，延续同一知识脉络；不要重复上一段已经讲过的内容。
- 保留定义、定理、公式、证明、推导、例题、易错点、考试提示。
- 公式必须完整闭合（\\left/\\right、花括号）；不要留残缺公式。
- 正文中的行内公式必须用 \\( ... \\) 包裹；formula 字段只放裸 LaTeX，
  不要带 $ 或 $$ 定界符。
- refs 只能使用提供的资源 ID。
- 你自己的补充必须 ai_supplement=true。"""


class LlmError(BuaaRecError):
    pass


@dataclass
class LlmConfig:
    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    model: str = "deepseek-flash"
    timeout: float = 120.0
    max_retries: int = 3
    backoff: float = 1.0

    def __post_init__(self) -> None:
        if not self.base_url:
            raise ConfigError("LLM base_url 不能为空")
        if not self.api_key:
            raise ConfigError("缺少 API Key；用 --api-key 或 BUAA_REC_API_KEY")
        self.base_url = self.base_url.rstrip("/")


class LlmClient:
    def __init__(self, config: LlmConfig, http: requests.Session | None = None) -> None:
        self.config = config
        self.http = http or requests.Session()
        self.last_usage: dict | None = None

    def chat(self, messages: list[dict], *, max_tokens: int = 8192) -> str:
        url = f"{self.config.base_url}/chat/completions"
        body = {
            "model": self.config.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.2,
        }
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        last_error = ""
        for attempt in range(1, self.config.max_retries + 1):
            try:
                response = self.http.post(
                    url, json=body, headers=headers, timeout=self.config.timeout
                )
                response.raise_for_status()
                payload = response.json()
                usage = payload.get("usage")
                self.last_usage = usage if isinstance(usage, dict) else None
                return str(payload["choices"][0]["message"]["content"])
            except (requests.RequestException, KeyError, ValueError) as exc:
                last_error = str(exc)
                if attempt >= self.config.max_retries:
                    break
                time.sleep(min(30.0, self.config.backoff * (2 ** (attempt - 1))))
        raise LlmError(f"LLM 调用失败：{last_error}")


def image_block(path: Path) -> dict:
    suffix = path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{mime};base64,{data}"},
    }


def _image_block(path: Path) -> dict:
    return image_block(path)


def _escape_latex_backslashes(text: str) -> str:
    """把 JSON 字符串里未转义的 LaTeX 反斜杠补成合法转义。

    模型经常输出 `"\frac{1}{2}"` 而不是 `"\\frac{1}{2}"`。
    对 `\b\f\n\r\t`，如果后面跟字母或 `{`，按 LaTeX 命令处理；
    否则保留为 JSON 换行/制表等转义。
    """
    output: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char != "\\":
            output.append(char)
            index += 1
            continue
        nxt = text[index + 1] if index + 1 < length else ""
        if nxt in ("\\", '"', "/"):
            output.append(char)
            output.append(nxt)
            index += 2
            continue
        if (
            nxt == "u"
            and index + 6 <= length
            and all(
                c in "0123456789abcdefABCDEF"
                for c in text[index + 2 : index + 6]
            )
        ):
            output.append(text[index : index + 6])
            index += 6
            continue
        if nxt in ("b", "f", "n", "r", "t"):
            after = text[index + 2] if index + 2 < length else ""
            if after.isalpha() or after == "{":
                output.append("\\\\")
                output.append(nxt)
                index += 2
                continue
            output.append(char)
            output.append(nxt)
            index += 2
            continue
        # \{、\ 、\alpha 等非法 JSON 转义：补一个反斜杠。
        output.append("\\\\")
        index += 1
    return "".join(output)


def _parse_json(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object")
    raw = cleaned[start : end + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return json.loads(_escape_latex_backslashes(raw))


def _ref_path(package: LecturePackage, ref: str) -> Path | None:
    kind, _, ref_id = ref.partition(":")
    if kind == "slide":
        return package.path("slides", f"{ref_id}.png")
    if kind == "board":
        return package.path("board", f"{ref_id}.png")
    return None


def _build_messages(
    package: LecturePackage,
    segment: dict,
    meta,
    previous_context: str = "",
) -> list[dict]:
    lines = [
        f"课程：{meta.course.title}（{meta.course.id}）",
        f"讲次：{meta.lecture.title}（{meta.lecture.id}）",
        f"时间：{segment['start']:.1f}s - {segment['end']:.1f}s",
    ]
    if previous_context:
        lines.append("上文结尾（用于衔接，不要重复）：")
        lines.append(previous_context)
    lines.append("语音转录：")
    text = "\n".join(item["text"] for item in segment.get("transcript", []))
    lines.append(text if text.strip() else "（无语音）")
    lines.append("可用资源 ID：" + (", ".join(segment.get("refs", [])) or "（无）"))
    lines.append("以下是本段相关的原始图片，请以此核对并补全公式与文字。")
    content: list[dict] = [{"type": "text", "text": "\n".join(lines)}]
    for ref in segment.get("refs", []):
        path = _ref_path(package, ref)
        if path and path.exists():
            content.append({"type": "text", "text": f"资源 {ref}："})
            content.append(_image_block(path))
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]


def _context_tail(data: dict) -> str:
    sections = data.get("sections") or []
    if not sections:
        return ""
    last = sections[-1]
    heading = str(last.get("heading") or "").strip()
    texts = [
        str(point.get("text") or "").strip()
        for point in (last.get("points") or [])
        if str(point.get("text") or "").strip()
    ]
    return "\n".join([heading] + texts[-2:])[:600]


def _repair_formula(client: LlmClient, formula: str) -> str | None:
    try:
        raw = client.chat(
            [
                {
                    "role": "system",
                    "content": "你是 LaTeX 修复器。只输出修正后的完整 LaTeX，不要解释，不要代码块标记。",
                },
                {
                    "role": "user",
                    "content": f"以下公式不完整或括号不匹配，请补全并保持数学含义：\n{formula}",
                },
            ],
            max_tokens=1024,
        )
    except LlmError:
        return None
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rstrip("`").strip()
    cleaned = _strip_math_wrapper(cleaned)
    return cleaned if _latex_balanced(cleaned) else None


def _cache_key(segment: dict, model: str) -> str:
    payload = json.dumps(
        {"segment": segment, "model": model, "prompt": PROMPT_VERSION},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


_MATH_WRAPPERS = (
    ("$$", "$$"),
    ("\\[", "\\]"),
    ("\\(", "\\)"),
    ("$", "$"),
)


def _strip_math_wrapper(value: str) -> str:
    """去掉模型可能自带的数学定界符，交给 render 统一包裹。"""
    text = value.strip()
    for left, right in _MATH_WRAPPERS:
        if (
            text.startswith(left)
            and text.endswith(right)
            and len(text) > len(left) + len(right)
        ):
            return text[len(left) : -len(right)].strip()
    return text


def _latex_balanced(formula: str) -> bool:
    text = _strip_math_wrapper(formula)
    if not text:
        return False
    if text.count(r"\left") != text.count(r"\right"):
        return False
    depth = 0
    escaped = False
    for char in text:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _format_time(seconds: float) -> str:
    total = int(max(0.0, seconds))
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def _render_markdown(
    package: LecturePackage, meta, results: list[tuple[dict, dict]]
) -> str:
    lines = [
        f"# {meta.course.title or meta.course.id} — {meta.lecture.title or meta.lecture.id}",
        "",
        f"> 由 BUAA-spec-REC 生成。课程 `{meta.course.id}`，讲次 `{meta.lecture.id}`。",
        "> 引用以 🔗 图标标注，点击或悬停查看原图；作业/考试范围单独标记。",
        "",
    ]
    for segment, data in results:
        timestamp = _format_time(segment["start"])
        if package.path("raw", "teacher.mp4").exists():
            lines.append(f"[▶ {timestamp}](../raw/teacher.mp4#t={int(segment['start'])})")
        else:
            lines.append(timestamp)
        lines.append("")
        sections = data.get("sections") or []
        if not sections:
            lines.append("_（本段无内容）_")
            lines.append("")
            continue
        last_refs_key: tuple[str, ...] | None = None
        for section in sections:
            heading = str(section.get("heading") or "").strip()
            if heading:
                lines.append(f"## {heading}")
                lines.append("")
            for point in section.get("points") or []:
                text = str(point.get("text") or "").strip()
                refs = []
                for ref in point.get("refs") or []:
                    path = _ref_path(package, ref)
                    if path and path.exists():
                        label = ref.replace('"', "'")
                        refs.append(
                            f'[🔗](../{package.relative(path)} "{label}")'
                        )
                ref_suffix = ""
                if refs:
                    refs_key = tuple(refs)
                    if refs_key != last_refs_key:
                        ref_suffix = " " + " ".join(refs)
                        last_refs_key = refs_key
                else:
                    last_refs_key = None
                if text:
                    marker = "**[AI 补充]** " if point.get("ai_supplement") else ""
                    lines.append(marker + text + ref_suffix)
                    lines.append("")
                elif ref_suffix:
                    lines.append(ref_suffix.strip())
                    lines.append("")
                formula = point.get("formula")
                if formula:
                    cleaned = _strip_math_wrapper(str(formula))
                    lines.append("$$")
                    lines.append(cleaned)
                    lines.append("$$")
                    lines.append("")
                notice = point.get("notice")
                if notice in ("homework", "exam"):
                    label = "作业" if notice == "homework" else "考试范围"
                    lines.append(f"> 📌 **{label}**")
                    lines.append("")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run(
    package: LecturePackage,
    client: LlmClient,
    *,
    force: bool = False,
    max_segments: int | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> Path:
    timeline_path = package.path("timeline.json")
    if not timeline_path.exists():
        raise LlmError("缺少 timeline.json；先运行 timeline")
    timeline = json.loads(timeline_path.read_text(encoding="utf-8-sig"))
    meta = load_meta(package)
    manifest = load_manifest(package)

    cache_dir = package.path("material", ".segments")
    cache_dir.mkdir(parents=True, exist_ok=True)

    results: list[tuple[dict, dict]] = []
    usage_totals: dict[str, float] = {}
    all_segments = timeline.get("segments", [])
    total = len(all_segments)
    if max_segments is not None:
        total = min(total, max_segments)
    previous_context = ""
    for index, segment in enumerate(all_segments):
        if max_segments is not None and index >= max_segments:
            break
        key = _cache_key(segment, client.config.model)
        cache_path = cache_dir / f"{segment['id']}.json"
        if cache_path.exists() and not force:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            data = cached.get("data") or {}
            if cached.get("key") == key and not data.get("failed"):
                results.append((segment, data))
                previous_context = _context_tail(data)
                continue

        messages = _build_messages(package, segment, meta, previous_context)
        data = None
        for attempt in range(2):
            try:
                raw = client.chat(messages)
                data = _parse_json(raw)
                break
            except (LlmError, ValueError) as exc:
                log.warning(
                    "segment %s 第 %d 次生成失败：%s",
                    segment["id"],
                    attempt + 1,
                    exc,
                )
                if attempt == 0:
                    messages = messages + [
                        {
                            "role": "user",
                            "content": "请只输出严格 JSON，不要任何解释或代码块标记。",
                        }
                    ]
        if data is None:
            transcript_text = "\n".join(
                item.get("text", "") for item in segment.get("transcript", [])
            )
            data = {
                "sections": [
                    {
                        "heading": "",
                        "points": [
                            {"text": transcript_text or "（本段无可用转录）"}
                        ],
                    }
                ],
                "failed": True,
            }

        for section in data.get("sections") or []:
            for point in section.get("points") or []:
                formula = point.get("formula")
                if formula and not _latex_balanced(str(formula)):
                    fixed = _repair_formula(client, str(formula))
                    if fixed:
                        point["formula"] = fixed

        if client.last_usage:
            for name, value in client.last_usage.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    usage_totals[name] = usage_totals.get(name, 0) + float(value)
            client.last_usage = None
        atomic_write_json(cache_path, {"key": key, "data": data})
        results.append((segment, data))
        previous_context = _context_tail(data)
        if progress is not None:
            progress(index + 1, total, segment["id"])

    output = package.path("material", "material.md")
    atomic_write_text(output, _render_markdown(package, meta, results))
    manifest.stages["material"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "input_hash": sha256_file(output),
        "model": client.config.model,
        "prompt_version": PROMPT_VERSION,
        "segments": len(results),
        "usage": usage_totals,
    }
    save_manifest(package, manifest)
    return output
