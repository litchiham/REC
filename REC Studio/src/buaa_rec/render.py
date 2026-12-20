"""教案渲染：Markdown -> 离线 HTML。"""

from __future__ import annotations

import re
import shutil
from html import escape as html_escape
from pathlib import Path

from .acq.downloader import sha256_file
from .core.atomic import atomic_write_text
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import load_manifest, load_meta, save_manifest
from .core.models import now_iso


class RenderError(BuaaRecError):
    pass


def _katex_source() -> Path | None:
    root = Path(__file__).resolve().parents[2]
    candidate = root / "web" / "node_modules" / "katex" / "dist"
    if candidate.exists():
        return candidate
    packaged = root / "web" / "dist" / "katex"
    if packaged.exists():
        return packaged
    return None


def _copy_katex(package: LecturePackage) -> bool:
    source = _katex_source()
    if source is None:
        return False
    target = package.path("material", "assets", "katex")
    target.mkdir(parents=True, exist_ok=True)
    for name in ("katex.min.css", "katex.min.js"):
        src = source / name
        if src.exists():
            shutil.copy2(src, target / name)
    auto_render = source / "contrib" / "auto-render.min.js"
    if auto_render.exists():
        shutil.copy2(auto_render, target / "auto-render.min.js")
    fonts_src = source / "fonts"
    if fonts_src.exists():
        shutil.copytree(fonts_src, target / "fonts", dirs_exist_ok=True)
    atomic_write_text(
        target / "init.js",
        r"document.addEventListener('DOMContentLoaded',function(){"
        r"renderMathInElement(document.body,{throwOnError:false,delimiters:["
        r"{left:'$$',right:'$$',display:true},"
        r"{left:'$',right:'$',display:false},"
        r"{left:'\\[',right:'\\]',display:true},"
        r"{left:'\\(',right:'\\)',display:false}]});});",
    )
    return True


_REF_PATTERN = re.compile(r'<a href="([^"]+)" title="([^"]*)">🔗</a>')


def _wrap_refs(html: str) -> str:
    def replace(match: re.Match) -> str:
        href = match.group(1)
        title = match.group(2)
        return (
            f'<span class="ref"><button type="button" class="ref-btn" '
            f'data-src="{href}" title="{title}">🔗</button>'
            f'<span class="ref-pop"><img src="{href}" alt="{title}" '
            f'loading="lazy"></span></span>'
        )

    return _REF_PATTERN.sub(replace, html)


_VIDEO_PATTERN = re.compile(r'<a href="([^"]+\.mp4)#t=(\d+)">([^<]+)</a>')


def _wrap_video_links(html: str) -> str:
    def replace(match: re.Match) -> str:
        src = match.group(1)
        second = match.group(2)
        label = match.group(3)
        return (
            f'<button type="button" class="video-btn" '
            f'data-src="{src}" data-t="{second}">{label}</button>'
        )

    return _VIDEO_PATTERN.sub(replace, html)


_MATH_WRAPPERS = (
    ("$$", "$$"),
    ("\\[", "\\]"),
    ("\\(", "\\)"),
    ("$", "$"),
)


def _strip_math_wrapper(value: str) -> str:
    """去掉公式自带的一层定界符，避免 `$$...$...$...$$` 嵌套。"""
    text = value.strip()
    for left, right in _MATH_WRAPPERS:
        if (
            text.startswith(left)
            and text.endswith(right)
            and len(text) > len(left) + len(right)
        ):
            return text[len(left) : -len(right)].strip()
    return text


def _markdown_to_html(text: str) -> tuple[str, str]:
    math_spans: list[str] = []

    def stash(match: re.Match, display: bool) -> str:
        # 先去掉公式自带定界符，再做 HTML 转义，避免 < 被当成标签。
        value = html_escape(
            _strip_math_wrapper(match.group(1)), quote=False
        )
        if display:
            math_spans.append(f"$${value}$$")
        else:
            math_spans.append(f"${value}$")
        return f"@@MATH{len(math_spans) - 1}@@"

    # 先处理 $$...$$，再处理 $...$，最后处理 LaTeX 风格定界符。
    text = re.sub(
        r"\$\$(.+?)\$\$", lambda m: stash(m, True), text, flags=re.DOTALL
    )
    text = re.sub(
        r"(?<!\\)\$(?!\$)([^$\n]+?)(?<!\\)\$",
        lambda m: stash(m, False),
        text,
    )
    text = re.sub(
        r"\\\[(.*?)\\\]", lambda m: stash(m, True), text, flags=re.DOTALL
    )
    text = re.sub(
        r"\\\((.*?)\\\)", lambda m: stash(m, False), text, flags=re.DOTALL
    )
    # 只转义 & 与 <：足以阻止注入 HTML 标签，同时保留 Markdown 的 > 引用语法。
    escaped = text.replace("&", "&amp;").replace("<", "&lt;")
    toc = ""
    try:
        import markdown

        md = markdown.Markdown(extensions=["tables", "fenced_code", "toc"])
        html = md.convert(escaped)
        toc = getattr(md, "toc", "") or ""
    except ImportError:
        paragraphs = [p for p in escaped.split("\n\n") if p.strip()]
        html = "\n".join(f"<p>{p}</p>" for p in paragraphs)
    html = re.sub(r'href="\s*javascript:[^"]*"', 'href="#"', html, flags=re.IGNORECASE)
    for index, span in enumerate(math_spans):
        html = html.replace(f"@@MATH{index}@@", span)
    html = _wrap_video_links(html)
    html = _wrap_refs(html)
    return html, toc


TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta http-equiv="Content-Security-Policy"
      content="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'">
<link rel="stylesheet" href="assets/katex/katex.min.css">
<style>
body{{max-width:900px;margin:2rem auto;padding:0 1rem;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.75;color:#1f2328;background:#fff}}
img{{max-width:100%;height:auto;border:1px solid #d0d7de;border-radius:6px}}
pre{{background:#f6f8fa;padding:1rem;overflow:auto;border-radius:6px}}
code{{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.92em}}
.src{{display:inline-block;font-size:.72em;line-height:1.5;padding:0 .4em;border-radius:4px;margin-right:.35em;vertical-align:middle}}
.src-teacher{{background:#e8f5e9;color:#1b5e20}}
.src-slide{{background:#e3f2fd;color:#0d47a1}}
.src-board{{background:#fff3e0;color:#e65100}}
.src-mixed{{background:#e0f7fa;color:#006064}}
.src-ai{{background:#f3e5f5;color:#6a1b9a}}
.src-unverified{{background:#eceff1;color:#455a64}}
.src-key{{background:#fff8e1;color:#8d6e63}}
.src-exam{{background:#ffebee;color:#b71c1c}}
.src-homework{{background:#e8eaf6;color:#283593}}
blockquote{{margin:1rem 0;padding:.5rem 1rem;border-left:4px solid #d0d7de;color:#57606a;background:#f6f8fa}}
table{{border-collapse:collapse}}th,td{{border:1px solid #d0d7de;padding:.4rem .6rem}}
nav.toc{{border:1px solid #d0d7de;border-radius:6px;padding:.75rem 1rem;margin-bottom:1.5rem;background:#f6f8fa;max-height:45vh;overflow:auto}}
nav.toc summary{{cursor:pointer;font-weight:600;margin-bottom:.4rem}}
.ref{{position:relative;display:inline-block;margin-left:.15rem}}
.ref>a{{text-decoration:none;color:#57606a;font-size:.9em}}
.ref-pop{{display:none;position:absolute;z-index:20;left:0;top:1.4em;background:#fff;border:1px solid #d0d7de;border-radius:6px;padding:4px;box-shadow:0 8px 24px rgba(140,149,159,.25)}}
.ref-pop img{{display:block;max-width:360px;max-height:280px;width:auto;height:auto;border:0}}
.ref:hover .ref-pop,.ref:focus-within .ref-pop,.ref.open .ref-pop{{display:block}}
.ref-btn{{border:0;background:none;padding:0;margin:0;cursor:pointer;color:#57606a;font-size:.9em}}
.video-btn{{border:0;background:none;padding:0;margin:0;cursor:pointer;color:#0969da;font:inherit;text-decoration:underline}}
.media-overlay{{position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.88);display:flex;align-items:center;justify-content:center;padding:2vmin}}
.media-overlay[hidden]{{display:none}}
.media-overlay img{{max-width:96vw;max-height:92vh;border-radius:6px;background:#000}}
.media-overlay video{{width:96vw;max-height:92vh;background:#000;border-radius:6px}}
.overlay-close{{position:fixed;top:12px;right:16px;font-size:2rem;line-height:1;color:#fff;background:transparent;border:0;cursor:pointer}}
nav.toc ul{{margin:0;padding-left:1.2rem}}
</style>
{scripts}
</head>
<body>
<nav class="toc"><details open><summary>目录</summary>{toc}</details></nav>
{body}
<div id="media-overlay" class="media-overlay" hidden>
  <button class="overlay-close" type="button" aria-label="关闭">×</button>
  <img id="overlay-image" alt="" hidden>
  <video id="overlay-video" controls playsinline hidden></video>
</div>
</body>
</html>
"""


def run(
    package: LecturePackage,
    *,
    force: bool = False,
    progress=None,
) -> Path:
    material = package.path("material", "material.md")
    if not material.exists():
        raise RenderError("缺少 material/material.md；先运行 material")
    meta = load_meta(package)
    manifest = load_manifest(package)

    if progress is not None:
        progress("渲染 HTML", None)
    text = material.read_text(encoding="utf-8")
    body, toc = _markdown_to_html(text)
    has_katex = _copy_katex(package)
    refs_js = package.path("material", "assets", "refs.js")
    atomic_write_text(
        refs_js,
        """
(function () {
  function closeOverlay() {
    var overlay = document.getElementById('media-overlay');
    if (!overlay) return;
    overlay.hidden = true;
    var video = document.getElementById('overlay-video');
    if (video) { video.pause(); video.removeAttribute('src'); video.load(); }
    var image = document.getElementById('overlay-image');
    if (image) image.removeAttribute('src');
    document.querySelectorAll('.ref.open').forEach(function (el) { el.classList.remove('open'); });
  }
  document.addEventListener('click', function (event) {
    var overlay = document.getElementById('media-overlay');
    if (!overlay) return;
    if (event.target.closest('.overlay-close') || event.target === overlay) {
      closeOverlay();
      return;
    }
    var ref = event.target.closest('.ref-btn');
    if (ref) {
      var image = document.getElementById('overlay-image');
      var video = document.getElementById('overlay-video');
      if (video) { video.pause(); video.hidden = true; }
      image.src = ref.getAttribute('data-src');
      image.hidden = false;
      overlay.hidden = false;
      return;
    }
    var play = event.target.closest('.video-btn');
    if (play) {
      var image2 = document.getElementById('overlay-image');
      var video2 = document.getElementById('overlay-video');
      image2.hidden = true;
      video2.hidden = false;
      video2.src = play.getAttribute('data-src');
      var target = parseFloat(play.getAttribute('data-t') || '0');
      video2.addEventListener('loadedmetadata', function once() {
        video2.removeEventListener('loadedmetadata', once);
        try { video2.currentTime = target; } catch (e) {}
      });
      overlay.hidden = false;
      video2.play().catch(function () {});
    }
  });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') closeOverlay();
  });
})();
""",
    )
    scripts = '<script src="assets/refs.js"></script>'
    if has_katex:
        scripts = (
            '<script src="assets/katex/katex.min.js"></script>\n'
            '<script src="assets/katex/auto-render.min.js"></script>\n'
            '<script src="assets/katex/init.js"></script>\n'
            + scripts
        )
    title = f"{meta.course.title or meta.course.id} — {meta.lecture.title or meta.lecture.id}"
    html = TEMPLATE.format(title=title, scripts=scripts, toc=toc, body=body)

    output = package.path("material", "index.html")
    atomic_write_text(output, html)
    if progress is not None:
        progress("渲染完成", 100.0)
    manifest.stages["render"] = {
        "status": "complete",
        "updated_at": now_iso(),
        "input_hash": sha256_file(material),
        "katex": has_katex,
    }
    save_manifest(package, manifest)
    return output
