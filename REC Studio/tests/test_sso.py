from __future__ import annotations

import pytest

from buaa_rec.sso import SsoAuthError, SsoCaptchaRequired, SsoClient


def _client(base: str) -> SsoClient:
    return SsoClient(
        casapi=f"{base}/casapi/index.php",
        forward=f"{base}/classroom/",
        tenant_id="21",
        spoc_cas=f"{base}/spocnewht/cas",
    )


def test_sso_login_returns_session(cas_server):
    session = _client(cas_server).login("student", "secret")
    assert session.headers["username"] == "student"
    assert session.headers["tenant-id"] == "21"
    assert any(cookie.name == "CASTGC" for cookie in session.cookies)


def test_sso_wrong_password_raises(cas_server):
    with pytest.raises(SsoAuthError):
        _client(cas_server).login("student", "wrong")


def test_sso_captcha_raises(cas_server):
    with pytest.raises(SsoCaptchaRequired):
        _client(cas_server).login("captcha", "x")


def test_sso_login_with_spoc_adds_token(cas_server):
    session = _client(cas_server).login_with_spoc("student", "secret")
    assert session.headers["username"] == "student"
    assert session.headers["Token"] == "Inco-TESTTOKEN"
    assert session.headers["RoleCode"] == "01"
    assert session.refresh_token == "TESTREFRESH"
    assert any(cookie.name == "CASTGC" for cookie in session.cookies)
