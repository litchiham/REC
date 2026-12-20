"""测试用本地 HTTP 服务：支持 Range、断连、403、忽略 Range。"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ServerState:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.range_support = True
        self.drop_after: int | None = None
        self.drop_requests = 0
        self.deny_requests = 0
        self.requests = 0
        self.ranges: list[str | None] = []
        self.lock = threading.Lock()


def _serve(state: ServerState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # 静默
            pass

        def do_GET(self):
            with state.lock:
                state.requests += 1
                index = state.requests
                state.ranges.append(self.headers.get("Range"))

            if index <= state.deny_requests:
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            total = len(state.data)
            range_header = self.headers.get("Range")
            start = 0
            if range_header and state.range_support:
                try:
                    start = int(range_header.split("=")[1].split("-")[0])
                except (IndexError, ValueError):
                    start = 0
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
            else:
                self.send_response(200)

            body = state.data[start:]
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()

            if state.drop_after is not None and index <= state.drop_requests:
                self.wfile.write(body[: state.drop_after])
                self.wfile.flush()
                self.close_connection = True
                return

            self.wfile.write(body)
            self.wfile.flush()

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


class Server:
    def __init__(self, data: bytes) -> None:
        self.state = ServerState(data)
        self.httpd = _serve(self.state)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base = f"http://{host}:{port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
