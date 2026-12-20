from __future__ import annotations

from buaa_rec.acq.session import load_session, parse_cookie_string, parse_netscape


def test_parse_netscape_and_httponly():
    text = "\n".join(
        [
            "# Netscape HTTP Cookie File",
            ".example.test\tTRUE\t/\tFALSE\t0\tsid\tabc",
            "#HttpOnly_.example.test\tTRUE\t/\tTRUE\t0\ttoken\txyz",
        ]
    )
    records = parse_netscape(text)
    assert [(r.name, r.value, r.domain) for r in records] == [
        ("sid", "abc", ".example.test"),
        ("token", "xyz", ".example.test"),
    ]


def test_parse_cookie_string():
    records = parse_cookie_string("Cookie: a=1; b=2")
    assert [r.name for r in records] == ["a", "b"]
    assert [r.value for r in records] == ["1", "2"]


def test_load_session_from_json(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text('{"cookies": {"sid": "abc"}}', encoding="utf-8")
    session = load_session(cookie_file=path)
    assert session.cookies[0].name == "sid"
    assert "abc" not in repr(session)


def test_load_session_from_netscape_file(tmp_path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        ".example.test\tTRUE\t/\tFALSE\t0\tsid\tabc\n",
        encoding="utf-8",
    )
    session = load_session(cookie_file=path)
    assert session.cookies[0].domain == ".example.test"


def test_empty_session_is_allowed():
    session = load_session()
    assert session.cookies == []
    assert session.headers == {}
