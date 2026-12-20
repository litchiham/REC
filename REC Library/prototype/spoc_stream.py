"""从本地课程包定位在线视频，并生成任意时间点的播放 URL。

本地包只存 manifest/meta；视频本体不上传、不代理，浏览器直接向在线源
发 Range 请求。这里是 Library 客户端的最小验证脚本。
"""

from __future__ import annotations

import argparse
import json
import re
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

DEFAULT_DATA_ROOT = Path(__file__).resolve().parents[2] / "REC Studio" / "data"
_ID = re.compile(r"^[A-Za-z0-9_-]+$")


class StreamLookupError(RuntimeError):
    pass


def package_dir(data_root: Path, course: str, lecture: str) -> Path:
    if not _ID.match(course) or not _ID.match(lecture):
        raise StreamLookupError("课程/讲次 ID 只能是字母、数字、下划线或短横线")
    package = Path(data_root) / course / lecture
    if not (package / "manifest.json").exists():
        raise StreamLookupError(f"本地包不存在：{package}")
    return package


def online_stream(data_root: Path, course: str, lecture: str) -> dict:
    package = package_dir(data_root, course, lecture)
    manifest = json.loads(
        (package / "manifest.json").read_text(encoding="utf-8-sig")
    )
    streams = manifest.get("streams") or []
    preferred = next(
        (item for item in streams if item.get("role") == "teacher"), None
    )
    if preferred is None:
        preferred = next((item for item in streams if item), None)
    if not preferred:
        raise StreamLookupError("本地包没有可用的在线流")
    url = preferred.get("resolved_url") or preferred.get("page_url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise StreamLookupError("本地包没有 HTTP(S) 在线视频地址")
    meta = {}
    meta_path = package / "meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    return {
        "course": course,
        "lecture": lecture,
        "title": str((meta.get("lecture") or {}).get("title") or ""),
        "course_title": str((meta.get("course") or {}).get("title") or ""),
        "url": url,
        "duration": preferred.get("duration"),
    }


def timestamp_url(url: str, seconds: float | None = None) -> str:
    """使用 HTML media fragment；浏览器会从该秒开始请求 Range。"""
    parts = urlsplit(url)
    fragment = ""
    if seconds is not None:
        value = max(0.0, float(seconds))
        text = f"{value:.3f}".rstrip("0").rstrip(".")
        fragment = f"t={text}"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, fragment))


def main() -> int:
    parser = argparse.ArgumentParser(description="定位本地课程对应的在线视频")
    parser.add_argument("--course", required=True)
    parser.add_argument("--lecture", required=True)
    parser.add_argument("--time", type=float, default=None, help="跳转秒数")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--open", action="store_true", help="在浏览器打开")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    info = online_stream(args.data_root, args.course, args.lecture)
    info["timestamp_url"] = timestamp_url(info["url"], args.time)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=1))
    else:
        print(f"课程：{info['course_title']} ({info['course']})")
        print(f"讲次：{info['title']} ({info['lecture']})")
        print(f"在线视频：{info['url']}")
        print(f"定位 URL：{info['timestamp_url']}")
    if args.open:
        webbrowser.open(info["timestamp_url"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
