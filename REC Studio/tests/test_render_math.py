from __future__ import annotations

from buaa_rec.render import _markdown_to_html, _strip_math_wrapper


def test_strip_math_wrapper_accepts_all_delimiters():
    assert _strip_math_wrapper("$x_1$") == "x_1"
    assert _strip_math_wrapper("$$x_1$$") == "x_1"
    assert _strip_math_wrapper(r"\[x_1\]") == "x_1"
    assert _strip_math_wrapper(r"\(x_1\)") == "x_1"
    assert _strip_math_wrapper("x_1") == "x_1"


def test_inline_parenthesized_math_survives_markdown():
    html, _ = _markdown_to_html(
        r"设 \(x_1 < x_2\)，且 \(a*b\) 为真。"
    )
    assert "$x_1 &lt; x_2$" in html
    assert "$a*b$" in html
    assert "<em>" not in html


def test_dollar_inline_math_is_stashed_before_markdown():
    html, _ = _markdown_to_html("设 $x_1 + y_1$ 为真。")
    assert "$x_1 + y_1$" in html
    assert "<em>" not in html


def test_nested_display_math_is_unwrapped():
    html, _ = _markdown_to_html("$$\n$f(z)=x_1$\n$$")
    assert "$$f(z)=x_1$$" in html
    # 内层 $ 必须被去掉：只剩 display 定界符的 4 个 $
    assert html.count("$") == 4
