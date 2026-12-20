from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from buaa_rec.spoc_crypto import aes_decrypt

FIXTURES = Path(__file__).parent / "fixtures"

SEMESTERS_PAYLOAD = {
    "code": 200,
    "content": [
        {
            "xn": "2026-2027",
            "xq": "1",
            "xnxq": "2026-20271",
            "xnxqmc": "2026秋季",
            "sfdqxq": "1",
        },
        {
            "xn": "2025-2026",
            "xq": "2",
            "xnxq": "2025-20262",
            "xnxqmc": "2026春季",
            "sfdqxq": "0",
        },
    ],
}

COURSES_PAYLOAD = {
    "code": 200,
    "content": {
        "total": 3,
        "pages": 1,
        "list": [
            {
                "kcid": "2026-2027-1-B090011020-104231",
                "kcmc": "复变函数与积分变换",
                "jw_kcdm": "B090011020",
                "skjs": "江寅",
                "xnxq": "2026-20271",
            },
            {
                "kcid": "2026-2027-1-B150012002-100001",
                "kcmc": "数据结构",
                "jw_kcdm": "B150012002",
                "skjs": "谢凤英",
                "xnxq": "2026-20271",
            },
            {
                "kcid": "2026-2027-1-B050012012-070521",
                "kcmc": "理论力学A（1）",
                "jw_kcdm": "B050012012",
                "skjs": "郭易圆",
                "xnxq": "2026-20271",
            },
        ],
    },
}

MY_COURSES_PAYLOAD = {
    "params": {
        "result": {
            "total": 2,
            "models": [
                {
                    "id": "154794",
                    "title": "复变函数与积分变换",
                    "course_code": "202620271B090011020011",
                },
                {
                    "id": "155014",
                    "title": "数据结构",
                    "course_code": "202620271B150012002003",
                },
            ],
        }
    }
}


class SpocHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    catalogue = b"{}"
    sub_info = b"{}"
    semesters = b"{}"
    courses = b"{}"
    my_courses = b"{}"
    media = b"0123456789" * 100
    base_url = ""
    charset = "utf-8"
    reject_old_token = False
    requests_seen: list[dict] = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).requests_seen.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
            }
        )
        if self.path.startswith("/courseapi/v2/course/catalogue"):
            self._json(type(self).catalogue)
        elif self.path.startswith("/courseapi/v3/portal-home-setting/get-sub-info"):
            self._json(type(self).sub_info)
        elif self.path.startswith(
            "/vlabpassportapi/v1/account-profile/study"
        ):
            self._json(type(self).my_courses)
        elif self.path.startswith("/spocnewht/lbsp/queryRwhList"):
            self._json(
                json.dumps(
                    {"code": 200, "content": [{"RWH": "RWH1"}]},
                    ensure_ascii=False,
                ).encode()
            )
        elif self.path.startswith(
            "/spocnewht/yun/getHxyTimestampAndSignature2"
        ):
            signature = {
                "code": 200,
                "content": {
                    "bind_id": "RWH1",
                    "ktsl_url": f"{type(self).base_url}/ktsl?",
                    "username": "student",
                    "realname": "student",
                    "tenant_code": "21",
                    "timestamp": "1",
                    "signature": "sig",
                    "allow_live": "true",
                },
            }
            self._json(
                json.dumps(signature, ensure_ascii=False).encode()
            )
        elif self.path.startswith("/ktsl"):
            self.send_response(302)
            self.send_header(
                "Location", "/coursedetail?course_id=152246"
            )
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path.startswith("/coursedetail"):
            self._html("<html>course</html>")
        elif self.path.startswith(("/media/", "/play/", "/teacher", "/ppt")):
            self._file()
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        record = {
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": raw,
        }
        if self.path.startswith("/spocnewht/inco/ht/queryListByPage"):
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
                query = json.loads(aes_decrypt(payload.get("param", "")))
            except Exception:
                self.send_response(400)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            record["query"] = query
            type(self).requests_seen.append(record)
            self._json(type(self).courses)
            return
        type(self).requests_seen.append(record)
        if self.path.startswith("/spocnewht/component/queryXnxq"):
            if (
                type(self).reject_old_token
                and self.headers.get("Token") == "Inco-old"
            ):
                self._json(b'{"code":403,"msg":"expired"}')
            else:
                self._json(type(self).semesters)
            return
        if self.path.startswith("/spocnewht/sys/refreshToken"):
            self._json(
                json.dumps(
                    {
                        "code": 200,
                        "content": {
                            "token": "NEWTOKEN",
                            "refreshToken": "NEWREFRESH",
                        },
                    },
                    ensure_ascii=False,
                ).encode()
            )
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _json(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", f"application/json; charset={type(self).charset}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self) -> None:
        data = type(self).media
        start = 0
        match = self.headers.get("Range")
        if match and match.startswith("bytes="):
            start = int(match[6:].split("-")[0])
            self.send_response(206)
            self.send_header(
                "Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}"
            )
        else:
            self.send_response(200)
        body = data[start:]
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def spoc_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), SpocHandler)
    host, port = server.server_address[:2]
    base = f"http://{host}:{port}"
    SpocHandler.base_url = base
    SpocHandler.catalogue = (
        (FIXTURES / "spoc_catalogue.json")
        .read_text(encoding="utf-8")
        .replace("https://resource.example.test", base)
        .encode()
    )
    SpocHandler.sub_info = (
        (FIXTURES / "spoc_sub_info.json")
        .read_text(encoding="utf-8")
        .replace("https://resource.example.test", base)
        .encode()
    )
    SpocHandler.semesters = json.dumps(
        SEMESTERS_PAYLOAD, ensure_ascii=False
    ).encode()
    SpocHandler.courses = json.dumps(
        COURSES_PAYLOAD, ensure_ascii=False
    ).encode()
    SpocHandler.my_courses = json.dumps(
        MY_COURSES_PAYLOAD, ensure_ascii=False
    ).encode()
    SpocHandler.requests_seen = []
    SpocHandler.reject_old_token = False
    SpocHandler.charset = "utf-8"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield base
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.fixture
def spoc_server_gbk():
    server = ThreadingHTTPServer(("127.0.0.1", 0), SpocHandler)
    host, port = server.server_address[:2]
    base = f"http://{host}:{port}"
    SpocHandler.base_url = base
    SpocHandler.catalogue = (
        (FIXTURES / "spoc_catalogue.json")
        .read_text(encoding="utf-8")
        .replace("https://resource.example.test", base)
        .encode()
    )
    SpocHandler.sub_info = (
        (FIXTURES / "spoc_sub_info.json")
        .read_text(encoding="utf-8")
        .replace("https://resource.example.test", base)
        .encode()
    )
    SpocHandler.semesters = json.dumps(
        SEMESTERS_PAYLOAD, ensure_ascii=False
    ).encode()
    SpocHandler.courses = json.dumps(
        COURSES_PAYLOAD, ensure_ascii=False
    ).encode()
    SpocHandler.my_courses = json.dumps(
        MY_COURSES_PAYLOAD, ensure_ascii=False
    ).encode()
    SpocHandler.requests_seen = []
    SpocHandler.reject_old_token = False
    SpocHandler.charset = "gbk"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield base
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    SpocHandler.charset = "utf-8"


CAS_LOGIN_HTML = """<html><body>
<form method="post" id="loginForm" action="login">
<input type="text" name="username">
<input type="password" name="password">
<input name="type" value="username_password"/>
<input name="execution" value="EXEC123"/>
<input name="_eventId" value="submit"/>
</form>
</body></html>"""


class CasHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/spocnewht/cas"):
            self.send_response(302)
            self.send_header(
                "Location",
                "/spocnew/cas?token=TESTTOKEN&refreshToken=TESTREFRESH",
            )
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path.startswith("/spocnew/cas"):
            self._html("<html>spoc</html>")
        elif self.path.startswith("/casapi/index.php"):
            if "ticket=" in self.path:
                self.send_response(302)
                self.send_header("Location", "/classroom/")
                self.send_header("Set-Cookie", "CASTGC=abc; Path=/")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_response(302)
                self.send_header("Location", "/cas/login?service=test")
                self.send_header("Content-Length", "0")
                self.end_headers()
        elif self.path.startswith("/cas/login"):
            self._html(CAS_LOGIN_HTML)
        elif self.path.startswith("/classroom/"):
            self._html("<html>classroom</html>")
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        data = dict(parse_qsl(self.rfile.read(length).decode()))
        if data.get("username") == "student" and data.get("password") == "secret":
            self.send_response(302)
            self.send_header("Location", "/casapi/index.php?ticket=ST-1")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif data.get("username") == "captcha":
            self._html(
                CAS_LOGIN_HTML.replace("</form>", '<input name="captcha"></form>')
            )
        else:
            self._html(
                CAS_LOGIN_HTML.replace("</form>", "<div>用户名或密码错误</div></form>")
            )

    def _html(self, body: str) -> None:
        raw = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def cas_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), CasHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
