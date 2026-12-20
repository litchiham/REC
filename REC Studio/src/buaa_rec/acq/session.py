"""会话导入。

只接受用户提供的 Cookie/Token，不接收、不存储密码。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..core.errors import SessionError


@dataclass(frozen=True)
class CookieRecord:
    name: str
    value: str
    domain: str = ""
    path: str = "/"


@dataclass
class Session:
    cookies: list[CookieRecord] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    # 仅 SPOC 使用；用于 Token 过期后刷新，不放进请求头。
    refresh_token: str = ""

    def apply(self, http, url: str | None = None) -> None:
        """把会话写入 requests.Session。

        `url` 用于给没有 domain 的 cookie 指定目标主机。
        """
        host = urlsplit(url).hostname if url else ""
        for cookie in self.cookies:
            domain = cookie.domain or host
            if not domain:
                continue
            http.cookies.set(cookie.name, cookie.value, domain=domain, path=cookie.path or "/")
        if self.headers:
            http.headers.update(self.headers)

    def __repr__(self) -> str:  # 不打印 cookie 值
        return f"Session(cookies={len(self.cookies)}, headers={sorted(self.headers)})"


def parse_netscape(text: str) -> list[CookieRecord]:
    records: list[CookieRecord] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, _secure, _expiry, name, value = parts[:7]
        records.append(CookieRecord(name=name, value=value, domain=domain, path=path))
    return records


def parse_cookie_string(text: str) -> list[CookieRecord]:
    text = text.strip()
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:") :]
    records: list[CookieRecord] = []
    for part in text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        records.append(CookieRecord(name=name.strip(), value=value.strip()))
    return records


def _load_cookie_file(path: Path) -> list[CookieRecord]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SessionError(f"无法读取会话文件：{path}: {exc}") from exc
    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SessionError(f"会话文件不是合法 JSON：{path}: {exc}") from exc
        cookies = data.get("cookies", data) if isinstance(data, dict) else {}
        if not isinstance(cookies, dict):
            raise SessionError("会话 JSON 中 cookies 必须是对象")
        return [CookieRecord(name=str(k), value=str(v)) for k, v in cookies.items()]
    return parse_netscape(text)


def _load_header_file(path: Path) -> dict[str, str]:
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise SessionError(f"无法读取 header 文件：{path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SessionError(f"header 文件不是合法 JSON：{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SessionError("header JSON 必须是对象")
    return {str(k): str(v) for k, v in data.items()}


def load_session(
    cookie_file: str | Path | None = None,
    cookie_string: str | None = None,
    header_file: str | Path | None = None,
) -> Session:
    """从用户提供的会话来源构造 Session。全部为空时返回空会话（可用于直链）。"""
    cookies: list[CookieRecord] = []
    if cookie_file:
        cookies.extend(_load_cookie_file(Path(cookie_file)))
    if cookie_string:
        cookies.extend(parse_cookie_string(cookie_string))
    headers: dict[str, str] = {}
    if header_file:
        headers.update(_load_header_file(Path(header_file)))
    return Session(cookies=cookies, headers=headers)
