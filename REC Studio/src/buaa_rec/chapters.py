"""章节化教案试点。

与 llm.run 的“3 分钟分段”不同：
1. 先根据完整转录生成全局章节大纲；
2. 再按章节生成有主线、有来源标注的正文。

只写入调用方指定的 LecturePackage，不会自动改动正式产物。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from . import transcript as transcript_mod
from .core.atomic import atomic_write_json, atomic_write_text
from .core.layout import LecturePackage
from .core.manifest import load_manifest, load_meta, save_manifest
from .core.models import now_iso
from .llm import (
    LlmClient,
    LlmError,
    _format_time,
    _image_block,
    _parse_json,
    _strip_math_wrapper,
)

CHAPTER_PROMPT_VERSION = "2"
SOURCE_LABELS = {
    "teacher": "老师",
    "slide": "PPT",
    "board": "板书",
    "mixed": "老师+图",
    "ai": "AI 补充",
    "unverified": "待核实",
}
EMPHASIS_LABELS = {
    "key": "重点",
    "exam": "考试",
    "homework": "作业",
    "normal": "",
}


@dataclass
class Chapter:
    title: str
    start: float
    end: float
    goal: str = ""
    emphasis: list[dict[str, str]] = field(default_factory=list)
    key_points: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    exam_hint: str = ""


OUTLINE_SYSTEM = """你是课程设计专家。你要根据完整课堂转录，把一讲拆成有学习主线的章节。
只使用转录中真实出现的内容；不要虚构老师没讲的知识。
老师明确说“重点/注意/考试/作业/易错/再强调”时，才放入 teacher_emphasis。
teacher_emphasis.quote 必须是转录原文片段（10-40 字，不得改写）。
输出严格 JSON，不要解释、不要代码块。"""

OUTLINE_USER = """课程：{course}
讲次：{lecture}
总时长：{duration}

完整转录（按时间）：
{transcript}

请输出 8-12 个连续章节：
{{"chapters":[{{"title":"章节标题","start":0,"end":600,
"goal":"本章解决什么问题/为什么讲",
"teacher_emphasis":[{{"text":"老师强调的内容","quote":"转录原话"}}],
"key_points":["关键点"],
"examples":["例题/例子"],
"exam_hint":"考试或作业提示，没有则空字符串"}}]}}

要求：
- 章节边界按主题变化，不要按固定时长机械切。
- start/end 用秒，覆盖 0 到总时长，章节之间不留空档。
- 标题要能看出知识脉络，不要用“第一部分”。
- 没有老师原话依据的强调不要写。"""

CHAPTER_SYSTEM = """你是课程讲义作者。你要把一章课堂内容写成有条理的讲解，不是检查清单。
老师语音是主线；PPT/板书原图只用于补全公式、定义、图示和板书细节。
不要照抄 PPT 清单，也不要只罗列公式；用连贯段落讲清“定义是什么、为什么需要它、怎么推、例题怎么用”。

结构要求：
- 每章开头用 2-3 句导语，交代本章要解决什么问题、和上一章是什么关系。
- 小节按知识顺序自然展开，不要机械套“为什么讲这个/易错点/与前后联系/本章小结”。
- 只有当老师明确提醒易错点、重点、考试或作业范围时，才写“老师提醒/老师强调”并设置 emphasis；
  不要为了结构完整而每节都编一个易错点。
- summary 只在确有总结价值时写；没有就留空字符串。

来源标注必须诚实（只用于内部统计，不要写进正文）：
- teacher：内容来自老师原话，必须提供 teacher_quote（转录原文，10-40 字，不得改写）。
- slide：主要来自 PPT 原图。
- board：主要来自板书原图。
- mixed：老师原话 + 图片，仍必须提供 teacher_quote。
- ai：你补充的推理、例子或背景，ai_supplement=true。
找不到老师原话，就不要标 teacher/mixed。
如果只有大意而没有逐字原话，不要加引号，也不要说“老师明确说”；
改用“根据讲解/板书可以理解为”，并标为 board 或 ai。
普通讲解直接采纳老师的意思，用自然教材语言写出来，不要写“老师说/老师强调”。
但老师明确强调的重点、易错提醒、考试/作业范围，要写成“老师提醒/老师强调”。

正文中的行内公式必须用 \\( ... \\) 包裹；不要写裸 LaTeX。
不要输出“不确定”“无法确认”“表述不清”。输出严格 JSON。"""

CHAPTER_USER = """课程：{course}
讲次：{lecture}
章节：{title}（{start} - {end}）
本章目标：{goal}
老师强调（来自大纲，可能有原话）：{emphasis}
关键点：{key_points}
例题：{examples}
考试提示：{exam_hint}

本章转录：
{transcript}

可用原始图片：
{refs}

输出 JSON：
{{"intro":"本章导语，2-3 句，交代要解决什么、和上一章的关系",
"sections":[{{"heading":"小节标题",
"points":[{{"text":"连贯的解释性正文","formula":"完整裸 LaTeX 或空字符串",
"refs":["board:br1_0001"],"source":"teacher|slide|board|mixed|ai",
"teacher_quote":"转录原话或空字符串","emphasis":"normal|key|exam|homework",
"ai_supplement":false}}]}}],
"summary":"可选小结；没有价值就留空字符串"}}

要求：
- 每章 2-4 个小节，每节 2-5 个 point；point 写成连贯段落，不要只写短语。
- 不要机械填写“易错点/与前后联系/本章小结”；这些只在确有内容时自然出现。
- 公式放在 formula 字段，只放裸 LaTeX，不要带 $ 或 $$。
- refs 只能使用上面给出的 ID；没有对应图片就留空。
- 老师原话优先；如果转录太碎，明确用 board/slide/ai 标注，不要假装是老师原话。"""


_LATEX_COMMAND = re.compile(
    r"\\(?:frac|sqrt|sum|int|oint|lim|left|right|cdot|times|pm|infty|"
    r"alpha|beta|gamma|delta|theta|lambda|mu|nu|pi|sigma|phi|omega|"
    r"partial|nabla|text|mathrm|mathbf|mathbb|operatorname|begin|end|"
    r"quad|qquad|to|rightarrow|Rightarrow|le|ge|neq|approx|in|notin|"
    r"subset|cup|cap|overline|bar|vec|hat|dot|ddot|prime|sin|cos|tan|"
    r"log|ln|exp|det|dim|ker|deg|gcd|max|min|sup|inf|arg)\b"
)
_BARE_MATH_RUN = re.compile(
    r"(?<!\\)(\\[A-Za-z]+"
    r"(?:[A-Za-z0-9_{}^+\-*/=<>|().,;:\s]|\\[A-Za-z]+)*)"
)


def _wrap_bare_latex(text: str) -> str:
    """保守地把未定界的 LaTeX 片段包成 \\(...\\)。

    只处理含明确 LaTeX 命令、且以中文/行尾为边界的 ASCII 片段；
    已有的 \\(...\\)、$...$、\\[...\\]、$$...$$ 原样保留。
    """
    stored: list[str] = []

    def stash(match: re.Match) -> str:
        stored.append(match.group(0))
        return f"@@MATHSPAN{len(stored) - 1}@@"

    text = re.sub(
        r"\\\(.+?\\\)|\\\[.+?\\\]|\$\$.+?\$\$|\$[^$\n]+?\$",
        stash,
        text,
        flags=re.S,
    )

    def replace(match: re.Match) -> str:
        value = match.group(1).strip()
        if not value or not _LATEX_COMMAND.search(value):
            return match.group(1)
        return f"\\({value}\\)"

    text = _BARE_MATH_RUN.sub(replace, text)
    for index, value in enumerate(stored):
        text = text.replace(f"@@MATHSPAN{index}@@", value)
    return text


_QUOTE_PATTERN = re.compile(r"[“\"]([^”\"]{6,})[”\"]")
_ATTRIBUTION = re.compile(
    r"(?:正如)?老师(?:明确)?(?:说|指出|强调|提醒|提示|讲到|认为|所说)"
    r"[：:]?\s*"
)


def _strip_attribution(text: str) -> str:
    """删掉“老师说/老师强调”等归因，保留内容，让正文自然融入。"""
    return re.sub(r"^[，,、：:\s]+", "", _ATTRIBUTION.sub("", text or "")).strip()


def _best_inline_quote(text: str, transcript: str) -> tuple[str, str]:
    best: tuple[str, str] = ("missing", "")
    for quote in _QUOTE_PATTERN.findall(text or ""):
        status = quote_status(quote, transcript)
        if status == "exact":
            return "exact", quote
        if status == "approx" and best[0] == "missing":
            best = ("approx", quote)
    return best


def _normalize(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", (text or "").lower(), flags=re.UNICODE)


def quote_status(quote: str, transcript: str) -> str:
    """返回 exact / approx / missing。用于核对老师原话。"""
    q = _normalize(quote)
    t = _normalize(transcript)
    if len(q) < 6:
        return "missing"
    if q in t:
        return "exact"
    match = SequenceMatcher(None, q, t).find_longest_match(0, len(q), 0, len(t))
    return "approx" if match.size / len(q) >= 0.8 else "missing"


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_outline(payload: Any, duration: float) -> list[Chapter]:
    items = payload.get("chapters") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("outline 缺少 chapters")
    chapters: list[Chapter] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or f"第 {index + 1} 章").strip()
        start = max(0.0, _float(item.get("start"), 0.0))
        end = min(duration, _float(item.get("end"), duration))
        if end <= start:
            continue
        emphasis = []
        for entry in item.get("teacher_emphasis") or []:
            if isinstance(entry, str):
                emphasis.append({"text": entry, "quote": ""})
            elif isinstance(entry, dict):
                emphasis.append(
                    {
                        "text": str(entry.get("text") or ""),
                        "quote": str(entry.get("quote") or ""),
                    }
                )
        chapters.append(
            Chapter(
                title=title,
                start=start,
                end=end,
                goal=str(item.get("goal") or ""),
                emphasis=emphasis,
                key_points=[
                    str(x) for x in (item.get("key_points") or []) if str(x)
                ],
                examples=[
                    str(x) for x in (item.get("examples") or []) if str(x)
                ],
                exam_hint=str(item.get("exam_hint") or ""),
            )
        )
    chapters.sort(key=lambda c: c.start)
    if len(chapters) < 3:
        raise ValueError("章节数过少")
    chapters = chapters[:16]
    for index, chapter in enumerate(chapters):
        if index == 0:
            chapter.start = 0.0
        else:
            # 消除空档/重叠：后一章从前一章结束处开始。
            chapter.start = chapters[index - 1].end
        if chapter.end <= chapter.start:
            chapter.end = min(duration, chapter.start + 60.0)
    chapters[-1].end = duration
    return chapters


def _chapter_transcript(
    lines: list[dict], start: float, end: float, pad: float = 20.0
) -> str:
    selected = [
        line
        for line in lines
        if _float(line.get("end")) >= start - pad
        and _float(line.get("start")) <= end + pad
        and str(line.get("text") or "").strip()
    ]
    return "\n".join(
        f"[{_format_time(_float(line.get('start')))}] "
        f"{str(line.get('text')).strip()}"
        for line in selected
    )


def _chapter_refs(
    events: list[dict], start: float, end: float, limit: int = 8
) -> list[dict]:
    candidates = [
        event
        for event in events
        if start <= _float(event.get("t"), -1.0) < end and event.get("ref")
    ]
    if len(candidates) > limit:
        step = len(candidates) / float(limit)
        candidates = [candidates[int(i * step)] for i in range(limit)]
    return candidates


def _ref_path(package: LecturePackage, ref: str) -> Path | None:
    kind, _, ref_id = ref.partition(":")
    if kind == "slide":
        return package.path("slides", f"{ref_id}.png")
    if kind == "board":
        return package.path("board", f"{ref_id}.png")
    return None


def _outline_transcript(lines: list[dict], bucket: float = 90.0) -> str:
    buckets: dict[int, list[str]] = {}
    for line in lines:
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        key = int(_float(line.get("start")) // bucket)
        buckets.setdefault(key, []).append(text)
    return "\n".join(
        f"[{_format_time(key * bucket)}] " + " ".join(parts)
        for key, parts in sorted(buckets.items())
    )


def _build_outline(
    client: LlmClient, meta, lines: list[dict], duration: float
) -> list[Chapter]:
    messages = [
        {"role": "system", "content": OUTLINE_SYSTEM},
        {
            "role": "user",
            "content": OUTLINE_USER.format(
                course=meta.course.title or meta.course.id,
                lecture=meta.lecture.title or meta.lecture.id,
                duration=int(duration),
                transcript=_outline_transcript(lines),
            ),
        },
    ]
    raw = client.chat(messages, max_tokens=8192)
    try:
        return parse_outline(_parse_json(raw), duration)
    except (ValueError, LlmError):
        raw = client.chat(
            messages
            + [
                {
                    "role": "user",
                    "content": "只输出严格 JSON，chapters 至少 8 个，覆盖完整时长。",
                }
            ],
            max_tokens=8192,
        )
        return parse_outline(_parse_json(raw), duration)


def _build_chapter(
    client: LlmClient,
    package: LecturePackage,
    meta,
    chapter: Chapter,
    lines: list[dict],
    events: list[dict],
    index: int,
    total: int,
) -> dict:
    refs = _chapter_refs(events, chapter.start, chapter.end)
    ref_lines = []
    content: list[dict] = []
    for event in refs:
        kind = str(event.get("kind") or "")
        ref_id = str(event.get("ref") or "")
        ref = f"{kind}:{ref_id}"
        path = _ref_path(package, ref)
        if path is None or not path.exists():
            continue
        ref_lines.append(
            f"- {ref}（{_format_time(_float(event.get('t')))}，{kind}）"
        )
        content.append({"type": "text", "text": f"原始图片 {ref}："})
        content.append(_image_block(path))
    emphasis = "；".join(
        item.get("text", "") for item in chapter.emphasis if item.get("text")
    )
    prompt = CHAPTER_USER.format(
        course=meta.course.title or meta.course.id,
        lecture=meta.lecture.title or meta.lecture.id,
        title=chapter.title,
        start=_format_time(chapter.start),
        end=_format_time(chapter.end),
        goal=chapter.goal or "（未给出）",
        emphasis=emphasis or "（无）",
        key_points="；".join(chapter.key_points) or "（无）",
        examples="；".join(chapter.examples) or "（无）",
        exam_hint=chapter.exam_hint or "（无）",
        transcript=_chapter_transcript(lines, chapter.start, chapter.end)
        or "（本章无可用转录）",
        refs="\n".join(ref_lines) or "（无）",
    )
    content.insert(0, {"type": "text", "text": prompt})
    messages = [
        {"role": "system", "content": CHAPTER_SYSTEM},
        {"role": "user", "content": content},
    ]
    raw = client.chat(messages, max_tokens=8192)
    data = _parse_json(raw)
    data["intro"] = _strip_attribution(
        _wrap_bare_latex(str(data.get("intro") or ""))
    )
    data["summary"] = _strip_attribution(
        _wrap_bare_latex(str(data.get("summary") or ""))
    )
    for section in data.get("sections") or []:
        if not isinstance(section, dict):
            continue
        section["heading"] = _wrap_bare_latex(
            str(section.get("heading") or "")
        )
        for point in section.get("points") or []:
            if not isinstance(point, dict):
                continue
            text = _wrap_bare_latex(str(point.get("text") or ""))
            emphasis = str(point.get("emphasis") or "normal")
            if emphasis not in ("key", "exam", "homework"):
                text = _strip_attribution(text)
            point["text"] = text
    transcript_text = _chapter_transcript(
        lines, chapter.start, chapter.end, pad=0.0
    )
    allowed_refs = {
        f"{event.get('kind')}:{event.get('ref')}"
        for event in refs
        if event.get("ref")
    }
    for section in data.get("sections") or []:
        for point in section.get("points") or []:
            quote = str(point.get("teacher_quote") or "")
            point["_quote_ok"] = quote_status(quote, transcript_text)
            if point.get("_quote_ok") == "missing":
                inline_status, inline_quote = _best_inline_quote(
                    str(point.get("text") or ""), transcript_text
                )
                if inline_status in ("exact", "approx"):
                    point["_quote_ok"] = inline_status
                    point["teacher_quote"] = inline_quote
            if point.get("_quote_ok") == "missing":
                point["teacher_quote"] = ""
                # 不允许把核对不到的 ASR 串词伪装成老师原话。
                point["text"] = re.sub(
                    r"(老师(?:明确)?(?:说|指出|强调|提醒|提示)"
                    r"[：:]?\s*)[“\"][^”\"]{4,}[”\"]",
                    r"\1（原话未能核对）",
                    str(point.get("text") or ""),
                )
            point["refs"] = [
                ref for ref in _point_refs(point) if ref in allowed_refs
            ]
    data["_chapter"] = {
        "title": chapter.title,
        "start": chapter.start,
        "end": chapter.end,
        "goal": chapter.goal,
        "emphasis": chapter.emphasis,
        "key_points": chapter.key_points,
        "examples": chapter.examples,
        "exam_hint": chapter.exam_hint,
        "refs": [f"{e.get('kind')}:{e.get('ref')}" for e in refs],
    }
    return data


def _point_refs(point: dict) -> list[str]:
    refs = point.get("refs")
    if not isinstance(refs, list):
        return []
    return [str(ref) for ref in refs if str(ref)]


def _ref_href(ref: str) -> str:
    """ref 的 kind 是 slide/board，但目录是 slides/board。"""
    kind, _, ref_id = ref.partition(":")
    directory = "slides" if kind == "slide" else kind
    return f"../{directory}/{ref_id}.png"


def _badge(point: dict) -> str:
    source = str(point.get("source") or "ai")
    if point.get("ai_supplement"):
        source = "ai"
    if source in ("teacher", "mixed") and point.get("_quote_ok") == "missing":
        source = "unverified"
    label = SOURCE_LABELS.get(source, "AI 补充")
    return f'<span class="src src-{source}">{label}</span>'


def _render_markdown(
    meta,
    results: list[tuple[Chapter, dict]],
    video_href: str | None = None,
) -> str:
    lines = [
        f"# {meta.course.title or meta.course.id} — "
        f"{meta.lecture.title or meta.lecture.id}",
        "",
    ]
    for number, (chapter, data) in enumerate(results, start=1):
        lines.append(f"## {number}. {chapter.title}")
        lines.append("")
        if video_href:
            lines.append(
                f"[▶ {_format_time(chapter.start)}]"
                f"({video_href}#t={int(chapter.start)})"
            )
            lines.append("")
        intro = str(data.get("intro") or chapter.goal or "").strip()
        if intro:
            lines.append(intro)
            lines.append("")
        for section in data.get("sections") or []:
            if not isinstance(section, dict):
                continue
            heading = str(section.get("heading") or "").strip()
            if heading:
                lines.append(f"### {heading}")
                lines.append("")
            for point in section.get("points") or []:
                if not isinstance(point, dict):
                    continue
                text = str(point.get("text") or "").strip()
                if text:
                    lines.append(text)
                    lines.append("")
                    emphasis = str(point.get("emphasis") or "normal")
                    if emphasis == "exam":
                        lines.append("> 📌 **考试范围**")
                        lines.append("")
                    elif emphasis == "homework":
                        lines.append("> 📌 **作业**")
                        lines.append("")
                formula = point.get("formula")
                if formula:
                    cleaned = _strip_math_wrapper(str(formula))
                    if cleaned:
                        lines.append("$$")
                        lines.append(cleaned)
                        lines.append("$$")
                        lines.append("")
                refs = _point_refs(point)
                if refs:
                    links = " ".join(
                        f'[🔗]({_ref_href(ref)} "{ref}")'
                        for ref in refs
                        if ":" in ref
                    )
                    if links:
                        lines.append(links)
                        lines.append("")
        summary = str(data.get("summary") or "").strip()
        if summary:
            lines.append(summary)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _collect_stats(results: list[tuple[Chapter, dict]]) -> dict[str, Any]:
    stats = {
        "chapters": len(results),
        "points": 0,
        "teacher": 0,
        "image": 0,
        "ai": 0,
        "verified_quotes": 0,
        "approx_quotes": 0,
        "unverified": 0,
    }
    for _chapter, data in results:
        for section in data.get("sections") or []:
            for point in section.get("points") or []:
                stats["points"] += 1
                source = str(point.get("source") or "ai")
                if source in ("teacher", "mixed") and point.get(
                    "_quote_ok"
                ) == "missing":
                    stats["unverified"] += 1
                if point.get("_quote_ok") == "exact":
                    stats["verified_quotes"] += 1
                elif point.get("_quote_ok") == "approx":
                    stats["approx_quotes"] += 1
                if point.get("ai_supplement") or source == "ai":
                    stats["ai"] += 1
                elif source in ("teacher", "mixed") and point.get(
                    "_quote_ok"
                ) in ("exact", "approx"):
                    stats["teacher"] += 1
                else:
                    stats["image"] += 1
    return stats


def run_chapterized(
    package: LecturePackage,
    client: LlmClient,
    *,
    force: bool = False,
    max_chapters: int | None = None,
    progress: Callable[[str, float | None], None] | None = None,
) -> tuple[Path, dict[str, Any]]:
    meta = load_meta(package)
    transcript = transcript_mod.load(package)
    lines = transcript.get("segments") or []
    if not lines:
        raise LlmError("没有转录，无法生成章节")
    duration = max(_float(line.get("end")) for line in lines)
    timeline = json.loads(
        package.path("timeline.json").read_text(encoding="utf-8-sig")
    )
    events = timeline.get("events") or []

    outline_path = package.path("material", "outline.json")
    if outline_path.exists() and not force:
        outline = parse_outline(
            json.loads(outline_path.read_text(encoding="utf-8-sig")), duration
        )
    else:
        if progress:
            progress("生成全局大纲", None)
        outline = _build_outline(client, meta, lines, duration)
        atomic_write_json(
            outline_path,
            {
                "schema_version": 1,
                "prompt_version": CHAPTER_PROMPT_VERSION,
                "chapters": [
                    {
                        "title": c.title,
                        "start": c.start,
                        "end": c.end,
                        "goal": c.goal,
                        "emphasis": c.emphasis,
                        "key_points": c.key_points,
                        "examples": c.examples,
                        "exam_hint": c.exam_hint,
                    }
                    for c in outline
                ],
            },
        )

    selected = (
        outline[:max_chapters] if max_chapters is not None else outline
    )
    results: list[tuple[Chapter, dict]] = []
    for index, chapter in enumerate(selected, start=1):
        if progress:
            progress(
                f"生成第 {index}/{len(selected)} 章：{chapter.title}",
                index / len(selected) * 100.0,
            )
        data = _build_chapter(
            client,
            package,
            meta,
            chapter,
            lines,
            events,
            index,
            len(selected),
        )
        results.append((chapter, data))

    stats = _collect_stats(results)
    video_href = (
        "../raw/teacher.mp4"
        if package.path("raw", "teacher.mp4").exists()
        else None
    )
    markdown = _render_markdown(meta, results, video_href)
    material_path = package.path("material", "material.md")
    atomic_write_text(material_path, markdown)
    atomic_write_json(
        package.path("material", "provenance.json"),
        {
            "schema_version": 1,
            "prompt_version": CHAPTER_PROMPT_VERSION,
            "stats": stats,
            "chapters": [
                {
                    "title": chapter.title,
                    "start": chapter.start,
                    "end": chapter.end,
                }
                for chapter in selected
            ],
        },
    )
    manifest = load_manifest(package)
    manifest.stages["material"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "count": len(results),
        "chapterized": True,
    }
    save_manifest(package, manifest)
    if progress:
        progress("章节化完成", 100.0)
    return material_path, stats
