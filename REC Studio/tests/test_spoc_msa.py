from __future__ import annotations

import json
from pathlib import Path

import requests

from conftest import SpocHandler
from buaa_rec.acq.downloader import Downloader
from buaa_rec.acq.session import CookieRecord, Session
from buaa_rec.core.layout import LecturePackage
from buaa_rec.core.manifest import load_manifest
from buaa_rec.spoc_msa import (
    SpocCourse,
    SpocMsaClient,
    SpocMsaEndpoints,
    build_media_headers,
    extract_course_id,
    import_lecture,
    is_live_payload,
    load_spoc_session,
    parse_catalogue,
    parse_curl_headers,
    parse_semester_courses,
    parse_semesters,
    parse_sub_info,
    save_spoc_session,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_catalogue_handles_json_content():
    payload = json.loads((FIXTURES / "spoc_catalogue.json").read_text(encoding="utf-8"))
    lectures = parse_catalogue(payload)
    assert [item.sub_id for item in lectures] == ["1001", "1002", "1003"]
    assert lectures[0].title == "第一讲 绪论"
    assert lectures[0].teacher_url.endswith("AAA_1920_1080.mp4")
    assert lectures[0].duration == 5400
    assert lectures[2].teacher_url is None


def test_parse_catalogue_tolerates_missing_payload():
    assert parse_catalogue({}) == []


def test_parse_sub_info_accepts_dict_shapes():
    payload = {
        "success": True,
        "data": {
            "segment_video_list": {
                "0": {
                    "teacher_list": {
                        "preview_url": "https://x.example/teacher.mp4",
                        "thumb": "https://x.example/t.jpg",
                    },
                    "ppt_list": {"preview_url": "https://x.example/ppt.mp4"},
                }
            },
            "video_list": {
                "0": {"preview_url": "https://x.example/ppt.mp4"},
                "1": {"preview_url": "https://x.example/teacher.mp4"},
            },
            "playurl": {"0": "https://x.example/teacher.mp4"},
        },
    }
    streams = parse_sub_info(payload)
    assert streams.teacher.endswith("teacher.mp4")
    assert streams.ppt.endswith("ppt.mp4")
    assert streams.thumbnail.endswith("t.jpg")


def test_catalogue_marks_recording():
    payload = json.loads((FIXTURES / "spoc_catalogue.json").read_text(encoding="utf-8"))
    lectures = parse_catalogue(payload)
    assert lectures[0].has_recording is True
    assert lectures[2].has_recording is False


def test_is_live_payload():
    assert is_live_payload({"data": {"live_url": {"output": {"m3u8": "x"}}}}) is True
    assert (
        is_live_payload({"data": {"live_url": None, "segment_video_list": {"0": {}}}})
        is False
    )


def test_client_decodes_utf8_even_with_wrong_charset(spoc_server_gbk):
    http = requests.Session()
    client = SpocMsaClient(
        http,
        Session(),
        endpoints=SpocMsaEndpoints(
            catalogue=f"{spoc_server_gbk}/courseapi/v2/course/catalogue",
            sub_info=(
                f"{spoc_server_gbk}/courseapi/v3/portal-home-setting/get-sub-info"
            ),
            origin="https://classroom.example.test",
        ),
    )
    lectures = client.list_lectures("154794")
    assert lectures[0].title == "第一讲 绪论"


def test_parse_sub_info_prefers_teacher_and_ppt():
    payload = json.loads((FIXTURES / "spoc_sub_info.json").read_text(encoding="utf-8"))
    streams = parse_sub_info(payload)
    assert streams.teacher.endswith("teacher.mp4")
    assert streams.ppt.endswith("ppt.mp4")
    assert streams.thumbnail.endswith("teacher.jpg")
    assert streams.course_title == "测试课程"


def test_extract_course_id_accepts_id_or_url():
    assert extract_course_id("154794") == "154794"
    assert (
        extract_course_id(
            "https://classroom.msa.buaa.edu.cn/livingroom?course_id=154794&sub_id=6067482"
        )
        == "154794"
    )
    assert (
        extract_course_id("classroom.msa.buaa.edu.cn/livingroom?course_id=154794")
        == "154794"
    )
    assert extract_course_id("") == ""


def test_parse_curl_headers_handles_bash_and_cmd():
    bash = """curl 'https://classroom.example.test/x' \\
-H 'cookie: sid=abc; token=xyz' \\
-H 'username: student' \\
-H 'tenant-id: tenant' \\
-H 'user-agent: Chrome'"""
    headers = parse_curl_headers(bash)
    assert headers["cookie"] == "sid=abc; token=xyz"
    assert headers["username"] == "student"
    assert headers["tenant-id"] == "tenant"

    cmd = 'curl "https://classroom.example.test/x" -H "cookie: a=1" -H "tenant-id: t"'
    headers = parse_curl_headers(cmd)
    assert headers["cookie"] == "a=1"
    assert headers["tenant-id"] == "t"


def test_parse_curl_headers_tolerates_garbage():
    assert parse_curl_headers("") == {}
    assert parse_curl_headers("not a curl command") == {}


def test_media_headers_include_referer_and_origin():
    headers = build_media_headers("https://classroom.example.test/")
    assert headers["Referer"] == "https://classroom.example.test/livingroom"
    assert headers["Origin"] == "https://classroom.example.test"


def test_spoc_session_store_roundtrip(tmp_path):
    session = Session(
        cookies=[CookieRecord(name="sid", value="abc", domain=".example.test", path="/")],
        headers={"username": "student", "tenant-id": "tenant"},
        refresh_token="refresh-1",
    )
    save_spoc_session(tmp_path, session)
    loaded = load_spoc_session(tmp_path)
    assert loaded.headers["username"] == "student"
    assert loaded.cookies[0].name == "sid"
    assert loaded.cookies[0].value == "abc"
    assert loaded.refresh_token == "refresh-1"


def test_import_lecture_downloads_both_streams(tmp_path, spoc_server):
    http = requests.Session()
    session = Session(headers={"username": "student", "tenant-id": "tenant"})
    endpoints = SpocMsaEndpoints(
        catalogue=f"{spoc_server}/courseapi/v2/course/catalogue",
        sub_info=f"{spoc_server}/courseapi/v3/portal-home-setting/get-sub-info",
        origin="https://classroom.example.test",
    )
    client = SpocMsaClient(http, session, endpoints=endpoints)
    package = LecturePackage.create(tmp_path / "data", "154794", "1001").ensure()
    downloader = Downloader(http, max_attempts=2, backoff=0.01, timeout=(2.0, 5.0))

    result = import_lecture(
        package,
        client,
        "154794",
        "1001",
        downloader,
        title="第一讲 绪论",
    )

    assert result == {"teacher": "complete", "ppt": "complete"}
    assert package.path("raw", "teacher.mp4").exists()
    assert package.path("raw", "ppt.mp4").exists()
    manifest = load_manifest(package)
    assert manifest.get("teacher").status == "complete"
    assert manifest.get("ppt").status == "complete"


def test_client_lists_lectures_and_resolves_streams(spoc_server):
    http = requests.Session()
    session = Session(headers={"username": "student", "tenant-id": "tenant"})
    endpoints = SpocMsaEndpoints(
        catalogue=f"{spoc_server}/courseapi/v2/course/catalogue",
        sub_info=f"{spoc_server}/courseapi/v3/portal-home-setting/get-sub-info",
        origin="https://classroom.example.test",
    )
    client = SpocMsaClient(http, session, endpoints=endpoints)

    lectures = client.list_lectures("154794")
    assert lectures[0].sub_id == "1001"

    streams = client.resolve_streams("154794", "1001")
    assert streams.teacher.endswith("teacher.mp4")
    assert streams.ppt.endswith("ppt.mp4")

    paths = [item["path"] for item in SpocHandler.requests_seen]
    assert any("course_id=154794" in path for path in paths)
    assert any("sub_id=1001" in path for path in paths)
    first = SpocHandler.requests_seen[0]["headers"]
    assert first["username"] == "student"
    assert first["tenant-id"] == "tenant"
    assert first["referer"] == "https://classroom.example.test/livingroom"


def test_parse_semesters_marks_current():
    semesters = parse_semesters(
        {
            "code": 200,
            "content": [
                {
                    "xnxq": "2026-20271",
                    "xnxqmc": "2026秋季",
                    "sfdqxq": "1",
                },
                {
                    "xnxq": "2025-20262",
                    "xnxqmc": "2026春季",
                    "sfdqxq": "0",
                },
            ],
        }
    )
    assert [item.xnxq for item in semesters] == ["2026-20271", "2025-20262"]
    assert semesters[0].current is True
    assert semesters[1].current is False


def test_parse_semester_courses_reads_teaching_fields():
    courses = parse_semester_courses(
        {
            "code": 200,
            "content": {
                "total": 1,
                "list": [
                    {
                        "kcid": "2026-2027-1-B090011020-104231",
                        "kcmc": "复变函数与积分变换",
                        "jw_kcdm": "B090011020",
                        "skjs": "江寅",
                        "xnxq": "2026-20271",
                    }
                ],
            },
        }
    )
    assert courses == [
        SpocCourse(
            kcid="2026-2027-1-B090011020-104231",
            title="复变函数与积分变换",
            code="B090011020",
            teacher="江寅",
            semester="2026-20271",
        )
    ]


def test_client_lists_semesters_and_semester_courses(spoc_server):
    http = requests.Session()
    session = Session(
        headers={
            "Token": "Inco-abc",
            "RoleCode": "01",
            "username": "student",
            "tenant-id": "tenant",
        }
    )
    endpoints = SpocMsaEndpoints(
        catalogue=f"{spoc_server}/courseapi/v2/course/catalogue",
        sub_info=f"{spoc_server}/courseapi/v3/portal-home-setting/get-sub-info",
        my_courses=(
            f"{spoc_server}/vlabpassportapi/v1/account-profile/study"
        ),
        origin="https://classroom.example.test",
        spoc_origin="https://spoc.example.test",
        spoc_semesters=f"{spoc_server}/spocnewht/component/queryXnxq",
        spoc_courses=f"{spoc_server}/spocnewht/inco/ht/queryListByPage",
    )
    client = SpocMsaClient(http, session, endpoints=endpoints)

    semesters = client.list_semesters()
    assert [item.xnxq for item in semesters] == [
        "2026-20271",
        "2025-20262",
    ]
    assert semesters[0].current is True

    courses = client.list_semester_courses("2026-20271")
    assert [item.title for item in courses] == [
        "复变函数与积分变换",
        "数据结构",
        "理论力学A（1）",
    ]

    posted = [
        item
        for item in SpocHandler.requests_seen
        if item["path"].startswith("/spocnewht/inco/ht/queryListByPage")
    ]
    assert posted
    assert posted[-1]["query"]["xnxq"] == "2026-20271"
    assert posted[-1]["query"]["pageSize"] == 100
    assert posted[-1]["headers"]["token"] == "Inco-abc"
    assert posted[-1]["headers"]["rolecode"] == "01"


def test_resolve_classroom_course_id_via_spoc(spoc_server):
    http = requests.Session()
    session = Session(headers={"Token": "Inco-abc", "RoleCode": "01"})
    client = SpocMsaClient(
        http,
        session,
        endpoints=SpocMsaEndpoints(
            catalogue=f"{spoc_server}/courseapi/v2/course/catalogue",
            sub_info=(
                f"{spoc_server}/courseapi/v3/portal-home-setting/get-sub-info"
            ),
            origin="https://classroom.example.test",
            spoc_origin=spoc_server,
        ),
    )
    course_id = client.resolve_classroom_course_id(
        "2026-2027-1-B050012012-070521"
    )
    assert course_id == "152246"
    paths = [item["path"] for item in SpocHandler.requests_seen]
    assert any(path.startswith("/spocnewht/lbsp/queryRwhList") for path in paths)
    assert any(
        path.startswith("/spocnewht/yun/getHxyTimestampAndSignature2")
        for path in paths
    )
    assert any(path.startswith("/ktsl") for path in paths)


def test_client_refreshes_expired_token(spoc_server):
    SpocHandler.reject_old_token = True
    try:
        http = requests.Session()
        session = Session(
            headers={"Token": "Inco-old", "RoleCode": "01"},
            refresh_token="old-refresh",
        )
        client = SpocMsaClient(
            http,
            session,
            endpoints=SpocMsaEndpoints(
                spoc_origin=spoc_server,
                spoc_semesters=(
                    f"{spoc_server}/spocnewht/component/queryXnxq"
                ),
            ),
        )
        semesters = client.list_semesters()
        assert [item.xnxq for item in semesters] == [
            "2026-20271",
            "2025-20262",
        ]
        assert session.headers["Token"] == "Inco-NEWTOKEN"
        assert session.refresh_token == "NEWREFRESH"
        paths = [item["path"] for item in SpocHandler.requests_seen]
        assert any("/spocnewht/sys/refreshToken" in path for path in paths)
    finally:
        SpocHandler.reject_old_token = False
