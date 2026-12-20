from __future__ import annotations

from buaa_rec.core.layout import LecturePackage
from buaa_rec.core.models import CourseInfo, LectureInfo, Meta
from buaa_rec.llm import (
    _latex_balanced,
    _parse_json,
    _render_markdown,
    _strip_math_wrapper,
)
from buaa_rec.render import _wrap_refs


def test_latex_balanced_accepts_valid():
    assert _latex_balanced(r"f(z)=\sum_{n=-\infty}^{\infty} c_n(z-z_0)^n")
    assert _latex_balanced(r"\left(\frac{1}{2}\right)")
    assert _latex_balanced(r"\begin{matrix}a & b\\ c & d\end{matrix}")


def test_latex_balanced_rejects_unbalanced():
    assert not _latex_balanced(r"f(z)=\left(\cdots")
    assert not _latex_balanced(r"\frac{1}{2")
    assert not _latex_balanced("")


def test_render_markdown_uses_icon_refs_without_uncertain(tmp_path):
    package = LecturePackage.create(tmp_path, "c", "l").ensure()
    (package.path("board", "b0001.png")).write_bytes(b"x")
    meta = Meta(course=CourseInfo("c"), lecture=LectureInfo("l"))
    data = {
        "sections": [
            {
                "heading": "小节",
                "points": [{"text": "正文", "refs": ["board:b0001"]}],
            }
        ]
    }

    markdown = _render_markdown(package, meta, [({"start": 0, "end": 180}, data)])

    assert "[🔗](../board/b0001.png" in markdown
    assert "参考：" not in markdown
    assert "不确定" not in markdown
    assert "## 小节" in markdown


def test_wrap_refs_creates_popup():
    html = '<a href="../board/b.png" title="board:b">🔗</a>'
    wrapped = _wrap_refs(html)
    assert 'class="ref"' in wrapped
    assert 'class="ref-pop"' in wrapped
    assert 'class="ref-btn"' in wrapped
    assert "target=" not in wrapped


def test_wrap_video_links_creates_overlay_button():
    from buaa_rec.render import _wrap_video_links

    html = '<a href="../raw/teacher.mp4#t=180">▶ 00:03:00</a>'
    wrapped = _wrap_video_links(html)
    assert 'class="video-btn"' in wrapped
    assert 'data-t="180"' in wrapped
    assert "target=" not in wrapped


def test_strip_formula_delimiters():
    assert _strip_math_wrapper("$x^2$") == "x^2"
    assert _strip_math_wrapper("$$x^2$$") == "x^2"
    assert _strip_math_wrapper(r"\[x^2\]") == "x^2"
    assert _strip_math_wrapper(r"\(x^2\)") == "x^2"


def test_render_markdown_strips_formula_wrapper(tmp_path):
    package = LecturePackage.create(tmp_path, "c", "l").ensure()
    meta = Meta(course=CourseInfo("c"), lecture=LectureInfo("l"))
    data = {
        "sections": [
            {
                "heading": "小节",
                "points": [
                    {
                        "text": "正文",
                        "formula": "$x^2+1$",
                        "refs": [],
                    }
                ],
            }
        ]
    }

    markdown = _render_markdown(package, meta, [({"start": 0, "end": 1}, data)])

    assert "$$\nx^2+1\n$$" in markdown
    assert "$$x^2+1$$" not in markdown


def test_parse_json_repairs_latex_backslashes():
    raw = (
        r'{"formula": "\frac{1}{2}", '
        r'"text": "见 \sqrt{5} 与 \theta", "refs": []}'
    )
    data = _parse_json(raw)
    assert data["formula"] == r"\frac{1}{2}"
    assert r"\sqrt{5}" in data["text"]
    assert r"\theta" in data["text"]


def test_parse_json_keeps_valid_json_escapes():
    raw = r'{"formula": "\\frac{1}{2}", "text": "第一行\n第二行"}'
    data = _parse_json(raw)
    assert data["formula"] == r"\frac{1}{2}"
    assert "\n" in data["text"]
