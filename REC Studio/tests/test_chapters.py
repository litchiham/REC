from __future__ import annotations

import json

from buaa_rec.chapters import (
    Chapter,
    _render_markdown,
    _wrap_bare_latex,
    parse_outline,
    quote_status,
    run_chapterized,
)
from buaa_rec.core.layout import LecturePackage
from buaa_rec.core.manifest import save_manifest, save_meta
from buaa_rec.core.models import CourseInfo, LectureInfo, Manifest, Meta


class FakeClient:
    def __init__(self, responses: list[dict]) -> None:
        self.responses = [json.dumps(x, ensure_ascii=False) for x in responses]
        self.calls = 0

    def chat(self, messages, *, max_tokens: int = 8192) -> str:
        raw = self.responses[self.calls]
        self.calls += 1
        return raw


def _chapter_json(quote: str) -> dict:
    return {
        "intro": "本章导语。",
        "sections": [
            {
                "heading": "小节",
                "points": [
                    {
                        "text": "老师强调，先看中心",
                        "formula": "x^2+1",
                        "refs": [],
                        "source": "teacher",
                        "teacher_quote": quote,
                        "emphasis": "key",
                        "ai_supplement": False,
                    },
                    {
                        "text": "老师说，这是普通解释",
                        "formula": "",
                        "refs": [],
                        "source": "board",
                        "teacher_quote": "",
                        "emphasis": "normal",
                        "ai_supplement": False,
                    },
                    {
                        "text": "AI 解释",
                        "formula": "",
                        "refs": [],
                        "source": "ai",
                        "teacher_quote": "",
                        "emphasis": "normal",
                        "ai_supplement": True,
                    },
                ],
            }
        ],
        "summary": "小结。",
    }


def test_quote_status_exact_approx_missing():
    transcript = "这是重点内容，大家注意。"
    assert quote_status("这是重点内容", transcript) == "exact"
    assert quote_status("这是重点内容呀", transcript) == "approx"
    assert quote_status("完全不存在的一句话", transcript) == "missing"


def test_parse_outline_fixes_gaps_and_duration():
    chapters = parse_outline(
        {
            "chapters": [
                {"title": "A", "start": 10, "end": 60},
                {"title": "B", "start": 70, "end": 120},
                {"title": "C", "start": 130, "end": 180},
            ]
        },
        200,
    )
    assert [c.title for c in chapters] == ["A", "B", "C"]
    assert chapters[0].start == 0.0
    assert chapters[1].start == 60.0
    assert chapters[-1].end == 200.0


def test_run_chapterized_writes_material_and_provenance(tmp_path):
    package = LecturePackage.create(tmp_path, "c", "l").ensure()
    save_meta(
        package,
        Meta(
            course=CourseInfo("c", "课程"),
            lecture=LectureInfo("l", "讲次"),
        ),
    )
    save_manifest(package, Manifest(lecture_id="l"))
    transcript = {
        "segments": [
            {"start": 0, "end": 60, "text": "这是第一段内容"},
            {"start": 60, "end": 120, "text": "这是第二段内容"},
            {"start": 120, "end": 180, "text": "这是第三段内容"},
        ]
    }
    (package.path("transcript")).mkdir(parents=True, exist_ok=True)
    package.path("transcript", "transcript.json").write_text(
        json.dumps(transcript, ensure_ascii=False), encoding="utf-8"
    )
    package.path("timeline.json").write_text(
        json.dumps({"schema_version": 1, "events": [], "segments": []}),
        encoding="utf-8",
    )

    outline = {
        "chapters": [
            {"title": "第一章", "start": 0, "end": 60, "goal": "目标一"},
            {"title": "第二章", "start": 60, "end": 120, "goal": "目标二"},
            {"title": "第三章", "start": 120, "end": 180, "goal": "目标三"},
        ]
    }
    client = FakeClient(
        [
            outline,
            _chapter_json("这是第一段内容"),
            _chapter_json("这是第二段内容"),
            _chapter_json("这是第三段内容"),
        ]
    )

    material, stats = run_chapterized(package, client, force=True)

    assert material.exists()
    text = material.read_text(encoding="utf-8")
    assert "## 1. 第一章" in text
    assert 'class="src' not in text
    # 重点保留“老师强调”，普通讲解去掉“老师说”并自然融入
    assert "老师强调，先看中心" in text
    assert "老师说，这是普通解释" not in text
    assert "这是普通解释" in text
    assert "本章导语。" in text
    assert "小结。" in text
    # 不再机械输出固定小标题
    assert "本节思路" not in text
    assert "本章小结" not in text
    assert "易错点" not in text
    assert stats["chapters"] == 3
    assert stats["teacher"] == 3
    assert stats["ai"] == 3
    assert stats["image"] == 3
    assert stats["verified_quotes"] == 3
    provenance = json.loads(
        package.path("material", "provenance.json").read_text(
            encoding="utf-8"
        )
    )
    assert provenance["stats"]["teacher"] == 3


def test_wrap_bare_latex_is_conservative():
    raw = r"因此 \frac{1}{z-3}=\sum_{n=0}^{\infty}(z-2)^n 成立"
    wrapped = _wrap_bare_latex(raw)
    assert r"\(\frac{1}{z-3}=\sum_{n=0}^{\infty}(z-2)^n\)" in wrapped

    existing = r"已有 \(x_1\) 和 $y_1$"
    assert _wrap_bare_latex(existing) == existing

    plain = "这是普通文字，没有公式。"
    assert _wrap_bare_latex(plain) == plain


def test_render_markdown_uses_slides_directory_for_slide_refs():
    meta = Meta(
        course=CourseInfo("c1", "课程"),
        lecture=LectureInfo("l1", "讲次"),
    )
    chapter = Chapter(title="第一章", start=0.0, end=10.0)
    data = {
        "intro": "导语",
        "sections": [
            {
                "heading": "小节",
                "points": [
                    {
                        "text": "内容",
                        "refs": ["slide:s0001", "board:b0001"],
                        "source": "slide",
                        "emphasis": "normal",
                    }
                ],
            }
        ],
    }
    markdown = _render_markdown(meta, [(chapter, data)])
    assert "../slides/s0001.png" in markdown
    assert "../board/b0001.png" in markdown
    assert "../slide/s0001.png" not in markdown


def test_render_markdown_includes_video_timestamp_link():
    meta = Meta(course=CourseInfo("c1", "课程"), lecture=LectureInfo("l1", "讲次"))
    chapter = Chapter(title="第一章", start=125.0, end=200.0)
    data = {"intro": "导语", "sections": []}
    markdown = _render_markdown(meta, [(chapter, data)], "../raw/teacher.mp4")
    assert "[▶ 00:02:05](../raw/teacher.mp4#t=125)" in markdown
