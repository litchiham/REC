"""BUAA CAS 账号密码登录。

密码只用于本次 POST，不落盘、不写日志。
CAS 要求验证码或二次验证时抛 SsoCaptchaRequired，本模块不做绕过。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import requests

from .acq.session import CookieRecord, Session
from .core.errors import BuaaRecError

CASAPI_DEFAULT = "https://yjapi.msa.buaa.edu.cn/casapi/index.php"
FORWARD_DEFAULT = "https://classroom.msa.buaa.edu.cn/"
TENANT_ID_DEFAULT = "21"
SPOC_CAS_DEFAULT = "https://spoc.buaa.edu.cn/spocnewht/cas"


class SsoError(BuaaRecError):
    pass


class SsoAuthError(SsoError):
    pass


class SsoCaptchaRequired(SsoError):
    pass


@dataclass(frozen=True)
class SsoEndpoints:
    casapi: str = CASAPI_DEFAULT
    forward: str = FORWARD_DEFAULT
    tenant_id: str = TENANT_ID_DEFAULT
    spoc_cas: str = SPOC_CAS_DEFAULT


def load_sso_endpoints(root: Path) -> SsoEndpoints:
    path = Path(root) / "spoc.config.json"
    if not path.exists():
        return SsoEndpoints()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return SsoEndpoints()
    if not isinstance(data, dict):
        return SsoEndpoints()
    return SsoEndpoints(
        casapi=str(data.get("casapi") or CASAPI_DEFAULT),
        forward=str(data.get("login_forward") or FORWARD_DEFAULT),
        tenant_id=str(data.get("tenant_id") or TENANT_ID_DEFAULT),
        spoc_cas=str(data.get("spoc_cas") or SPOC_CAS_DEFAULT),
    )


def build_login_url(endpoints: SsoEndpoints) -> str:
    return (
        f"{endpoints.casapi}?r=auth/login&auType=cmc"
        f"&tenant_code={endpoints.tenant_id}"
        f"&forward={quote(endpoints.forward, safe='')}"
    )


def _input_value(html: str, name: str) -> str | None:
    for tag in re.findall(r"<input[^>]*>", html, re.I):
        if re.search(rf"name=[\"']{name}[\"']", tag, re.I):
            match = re.search(r"value=[\"']([^\"']*)[\"']", tag, re.I)
            if match:
                return match.group(1)
    return None


def _has_login_form(html: str) -> bool:
    return "loginForm" in html or bool(
        re.search(r"name=[\"']password[\"']", html, re.I)
    )


def _has_captcha(html: str) -> bool:
    return bool(re.search(r"name=[\"']captcha[\"']", html, re.I)) or ("验证码" in html)


@dataclass(frozen=True)
class SpocToken:
    token: str
    refresh_token: str = ""


def _credentials_from_url(url: str) -> SpocToken | None:
    query = parse_qs(urlsplit(url).query)
    token = (query.get("token") or [""])[0].strip()
    if not token:
        return None
    refresh = (query.get("refreshToken") or [""])[0].strip()
    return SpocToken(token=token, refresh_token=refresh)


def _credentials_from_result(
    result: requests.Response,
) -> SpocToken | None:
    for hop in (result, *result.history):
        credentials = _credentials_from_url(hop.url)
        if credentials:
            return credentials
    return None


class SsoClient:
    def __init__(
        self,
        *,
        casapi: str = CASAPI_DEFAULT,
        forward: str = FORWARD_DEFAULT,
        tenant_id: str = TENANT_ID_DEFAULT,
        spoc_cas: str = SPOC_CAS_DEFAULT,
        timeout: tuple[float, float] = (10.0, 30.0),
    ) -> None:
        self.endpoints = SsoEndpoints(
            casapi=casapi,
            forward=forward,
            tenant_id=tenant_id,
            spoc_cas=spoc_cas,
        )
        self.timeout = timeout

    def login(
        self,
        username: str,
        password: str,
        *,
        http: requests.Session | None = None,
    ) -> Session:
        username = username.strip()
        if not username or not password:
            raise SsoAuthError("用户名或密码不能为空")
        http = http or requests.Session()

        page = http.get(
            build_login_url(self.endpoints),
            timeout=self.timeout,
            allow_redirects=True,
        )
        if page.status_code >= 400:
            raise SsoError(f"无法打开登录页：HTTP {page.status_code}")
        execution = _input_value(page.text, "execution")
        if not execution:
            raise SsoError("登录页缺少 execution 字段，页面结构可能已变化")

        action = urljoin(page.url, "login")
        query = urlsplit(page.url).query
        if query:
            action = f"{action}?{query}"

        payload = {
            "username": username,
            "password": password,
            "type": "username_password",
            "execution": execution,
            "_eventId": "submit",
            "submit": "LOGIN",
        }
        try:
            result = http.post(
                action,
                data=payload,
                timeout=self.timeout,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            raise SsoError(f"提交登录失败：{exc}") from exc

        if _has_login_form(result.text):
            if _has_captcha(result.text):
                raise SsoCaptchaRequired(
                    "登录需要验证码；请改用浏览器登录后粘贴 cURL"
                )
            if "用户名或密码错误" in result.text or "密码" in result.text:
                raise SsoAuthError("登录失败：用户名或密码错误，或需要二次验证")
            raise SsoAuthError("登录失败：仍停留在登录页")

        cookies = [
            CookieRecord(
                name=cookie.name,
                value=cookie.value,
                domain=cookie.domain or "",
                path=cookie.path or "/",
            )
            for cookie in http.cookies
        ]
        headers = {"username": username, "tenant-id": self.endpoints.tenant_id}
        query = parse_qs(urlsplit(result.url).query)
        for key in ("token", "access_token", "accessToken"):
            values = query.get(key)
            if values:
                headers["Authorization"] = f"Bearer {values[0]}"
                break
        return Session(cookies=cookies, headers=headers)

    def login_spoc_credentials(
        self,
        username: str,
        password: str,
        *,
        http: requests.Session | None = None,
    ) -> SpocToken:
        """走 SPOC 的 CAS 入口，返回 Token 与 refreshToken。

        与课堂平台共用同一个 `http` 会话时，CAS 已建立会话，通常会直接回跳；
        否则退化为在 SSO 登录页提交账号密码。
        """
        username = username.strip()
        if not username or not password:
            raise SsoAuthError("用户名或密码不能为空")
        http = http or requests.Session()

        page = http.get(
            self.endpoints.spoc_cas,
            timeout=self.timeout,
            allow_redirects=True,
        )
        credentials = _credentials_from_result(page)
        if credentials:
            return credentials
        if page.status_code >= 400 and not _has_login_form(page.text):
            raise SsoError(f"无法打开 SPOC 登录页：HTTP {page.status_code}")

        execution = _input_value(page.text, "execution")
        if not execution:
            raise SsoError("SPOC 登录页缺少 execution 字段，页面结构可能已变化")
        action = urljoin(page.url, "login")
        query = urlsplit(page.url).query
        if query:
            action = f"{action}?{query}"
        payload = {
            "username": username,
            "password": password,
            "type": "username_password",
            "execution": execution,
            "_eventId": "submit",
            "submit": "LOGIN",
        }
        try:
            result = http.post(
                action,
                data=payload,
                timeout=self.timeout,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            raise SsoError(f"提交 SPOC 登录失败：{exc}") from exc

        credentials = _credentials_from_result(result)
        if credentials:
            return credentials
        if _has_login_form(result.text):
            if _has_captcha(result.text):
                raise SsoCaptchaRequired(
                    "登录需要验证码；请改用浏览器登录后粘贴 cURL"
                )
            raise SsoAuthError(
                "SPOC 登录失败：用户名或密码错误，或需要二次验证"
            )
        raise SsoError("SPOC 登录未返回 Token")

    def login_spoc(
        self,
        username: str,
        password: str,
        *,
        http: requests.Session | None = None,
    ) -> str:
        """兼容入口：只返回裸 JWT。"""
        return self.login_spoc_credentials(
            username, password, http=http
        ).token

    def login_with_spoc(
        self,
        username: str,
        password: str,
        *,
        http: requests.Session | None = None,
    ) -> Session:
        """一次登录同时建立课堂平台 Cookie 与 SPOC Token。"""
        http = http or requests.Session()
        session = self.login(username, password, http=http)
        credentials = self.login_spoc_credentials(
            username, password, http=http
        )
        session.headers["Token"] = f"Inco-{credentials.token}"
        session.headers["RoleCode"] = "01"
        session.refresh_token = credentials.refresh_token
        return session
