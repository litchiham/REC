from __future__ import annotations

import json
import socket
import threading
import time

import requests

from buaa_rec import webapi
from buaa_rec.acq.session import Session
from buaa_rec.spoc_msa import save_spoc_session


def _serve(app):
    import uvicorn

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if requests.get(f"{base}/api/health", timeout=0.5).ok:
                break
        except requests.RequestException:
            time.sleep(0.05)
    return server, thread, base


def test_spoc_session_from_curl(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    app = webapi.create_app(root)
    server, thread, base = _serve(app)
    try:
        curl = (
            "curl 'https://classroom.example.test/x' "
            "-H 'cookie: sid=abc; token=xyz' "
            "-H 'username: student' "
            "-H 'tenant-id: tenant'"
        )
        response = requests.put(
            f"{base}/api/spoc/session", json={"curl": curl}, timeout=5
        )
        assert response.status_code == 200
        session = requests.get(f"{base}/api/spoc/session", timeout=5).json()
        assert session["configured"] is True
        assert session["cookie_count"] == 2
        assert session["headers"] == ["tenant-id", "username"]
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_spoc_password_login(tmp_path, cas_server, spoc_server):
    root = tmp_path / "data"
    root.mkdir()
    (root / "spoc.config.json").write_text(
        json.dumps(
            {
                "catalogue": f"{spoc_server}/courseapi/v2/course/catalogue",
                "sub_info": (
                    f"{spoc_server}/courseapi/v3/portal-home-setting/get-sub-info"
                ),
                "origin": "https://classroom.example.test",
                "casapi": f"{cas_server}/casapi/index.php",
                "login_forward": f"{cas_server}/classroom/",
                "tenant_id": "21",
                "spoc_cas": f"{cas_server}/spocnewht/cas",
                "spoc_semesters": (
                    f"{spoc_server}/spocnewht/component/queryXnxq"
                ),
                "spoc_courses": (
                    f"{spoc_server}/spocnewht/inco/ht/queryListByPage"
                ),
                "my_courses": (
                    f"{spoc_server}/vlabpassportapi/v1/account-profile/study"
                ),
                "spoc_origin": "https://spoc.example.test",
            }
        ),
        encoding="utf-8",
    )
    app = webapi.create_app(root)
    server, thread, base = _serve(app)
    try:
        response = requests.post(
            f"{base}/api/spoc/login",
            json={"username": "student", "password": "secret"},
            timeout=10,
        )
        assert response.status_code == 200
        session = requests.get(f"{base}/api/spoc/session", timeout=5).json()
        assert session["configured"] is True
        assert session["spoc_token"] is True
        assert "Token" in session["headers"]
        assert "student" not in json.dumps(session)

        bad = requests.post(
            f"{base}/api/spoc/login",
            json={"username": "student", "password": "wrong"},
            timeout=10,
        )
        assert bad.status_code == 401
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_spoc_import_rejects_unrecorded(tmp_path, spoc_server):
    root = tmp_path / "data"
    root.mkdir()
    (root / "spoc.config.json").write_text(
        json.dumps(
            {
                "catalogue": f"{spoc_server}/courseapi/v2/course/catalogue",
                "sub_info": (
                    f"{spoc_server}/courseapi/v3/portal-home-setting/get-sub-info"
                ),
                "origin": "https://classroom.example.test",
            }
        ),
        encoding="utf-8",
    )
    save_spoc_session(
        root, Session(headers={"username": "student", "tenant-id": "tenant"})
    )
    app = webapi.create_app(root)
    server, thread, base = _serve(app)
    try:
        response = requests.post(
            f"{base}/api/spoc/import",
            json={"course": "154794", "lecture": "1003"},
            timeout=10,
        )
        assert response.status_code == 400
        assert not (root / "154794" / "1003").exists()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_spoc_session_list_and_import(tmp_path, spoc_server):
    root = tmp_path / "data"
    root.mkdir()
    (root / "spoc.config.json").write_text(
        json.dumps(
            {
                "catalogue": f"{spoc_server}/courseapi/v2/course/catalogue",
                "sub_info": (
                    f"{spoc_server}/courseapi/v3/portal-home-setting/get-sub-info"
                ),
                "origin": "https://classroom.example.test",
            }
        ),
        encoding="utf-8",
    )
    save_spoc_session(
        root, Session(headers={"username": "student", "tenant-id": "tenant"})
    )

    app = webapi.create_app(root)
    server, thread, base = _serve(app)
    try:
        session = requests.get(f"{base}/api/spoc/session", timeout=5).json()
        assert session["configured"] is True

        lectures = requests.get(
            f"{base}/api/spoc/lectures",
            params={
                "course": (
                    "https://classroom.example.test/livingroom"
                    "?course_id=154794&sub_id=1001"
                )
            },
            timeout=10,
        ).json()
        assert [item["sub_id"] for item in lectures] == ["1001", "1002", "1003"]
        assert lectures[0]["has_recording"] is True
        assert lectures[2]["has_recording"] is False

        started = requests.post(
            f"{base}/api/spoc/import",
            json={"course": "154794", "lecture": "1001", "title": "第一讲 绪论"},
            timeout=10,
        )
        assert started.status_code == 200
        task_id = started.json()["task_id"]

        status = {"status": "running"}
        for _ in range(200):
            status = requests.get(f"{base}/api/tasks/{task_id}", timeout=5).json()
            if status["status"] != "running":
                break
            time.sleep(0.05)
        assert status["status"] == "complete", status

        detail = requests.get(f"{base}/api/lectures/154794/1001", timeout=5).json()
        roles = {
            item["role"]: item["status"] for item in detail["manifest"]["streams"]
        }
        assert roles == {"teacher": "complete", "ppt": "complete"}
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_spoc_session_from_curl_keeps_token(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    app = webapi.create_app(root)
    server, thread, base = _serve(app)
    try:
        curl = (
            "curl 'https://spoc.example.test/x' "
            "-H 'Token: Inco-abc' "
            "-H 'RoleCode: 01'"
        )
        response = requests.put(
            f"{base}/api/spoc/session", json={"curl": curl}, timeout=5
        )
        assert response.status_code == 200
        session = requests.get(f"{base}/api/spoc/session", timeout=5).json()
        assert session["spoc_token"] is True
        assert "Token" in session["headers"]
        assert "RoleCode" in session["headers"]
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_spoc_semesters_and_courses(tmp_path, spoc_server):
    root = tmp_path / "data"
    root.mkdir()
    (root / "spoc.config.json").write_text(
        json.dumps(
            {
                "spoc_semesters": (
                    f"{spoc_server}/spocnewht/component/queryXnxq"
                ),
                "spoc_courses": (
                    f"{spoc_server}/spocnewht/inco/ht/queryListByPage"
                ),
                "my_courses": (
                    f"{spoc_server}/vlabpassportapi/v1/account-profile/study"
                ),
                "spoc_origin": "https://spoc.example.test",
            }
        ),
        encoding="utf-8",
    )
    save_spoc_session(
        root,
        Session(headers={"Token": "Inco-abc", "RoleCode": "01"}),
    )
    app = webapi.create_app(root)
    server, thread, base = _serve(app)
    try:
        semesters = requests.get(
            f"{base}/api/spoc/semesters", timeout=5
        ).json()
        assert [item["xnxq"] for item in semesters] == [
            "2026-20271",
            "2025-20262",
        ]
        assert semesters[0]["current"] is True
        assert semesters[0]["name"] == "2026秋季"

        courses = requests.get(
            f"{base}/api/spoc/courses",
            params={"semester": "2026-20271"},
            timeout=5,
        ).json()
        assert [item["title"] for item in courses] == [
            "复变函数与积分变换",
            "数据结构",
            "理论力学A（1）",
        ]
        assert all("classroom_id" not in item for item in courses)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
