"""REC Library 流式播放原型：本地读包，浏览器直连在线视频。"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from spoc_stream import DEFAULT_DATA_ROOT, StreamLookupError, online_stream

HERE = Path(__file__).resolve().parent
PLAYER = HERE / "player.html"


class Handler(BaseHTTPRequestHandler):
    data_root: Path = DEFAULT_DATA_ROOT

    def log_message(self, *args) -> None:
        pass

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(
            status,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/stream":
            query = parse_qs(parsed.query)
            course = (query.get("course") or [""])[0]
            lecture = (query.get("lecture") or [""])[0]
            try:
                info = online_stream(self.data_root, course, lecture)
            except StreamLookupError as exc:
                self._json(404, {"error": str(exc)})
                return
            self._json(200, info)
            return
        if parsed.path in ("/", "/player.html"):
            self._send(200, PLAYER.read_bytes(), "text/html; charset=utf-8")
            return
        if parsed.path == "/health":
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "not found"})


def main() -> int:
    parser = argparse.ArgumentParser(description="REC Library 在线视频原型")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()

    Handler.data_root = args.data_root
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(
        f"REC Library prototype: http://{args.host}:{args.port}/"
        f"?course=154794&lecture=6025938&t=3600",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
