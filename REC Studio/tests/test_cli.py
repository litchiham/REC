from __future__ import annotations

import argparse
import json

import pytest

from buaa_rec.acq.session import Session
from buaa_rec.cli import _ensure_port_free, _web_root, main
from buaa_rec.core.errors import ConfigError
from buaa_rec.spoc_msa import save_spoc_session

from support import Server


@pytest.fixture
def server():
    created: list[Server] = []

    def make(data: bytes) -> Server:
        srv = Server(data)
        created.append(srv)
        return srv

    yield make
    for srv in created:
        srv.close()


def test_cli_end_to_end(tmp_path, server, capsys):
    data = b"lecture-bytes" * 500
    srv = server(data)
    root = tmp_path / "data"
    url = srv.base + "/teacher.mp4"

    assert (
        main(
            [
                "--root",
                str(root),
                "new",
                "--course",
                "cs101",
                "--lecture",
                "l01",
                "--teacher",
                url,
            ]
        )
        == 0
    )
    package = root / "cs101" / "l01"
    assert main(["--root", str(root), "fetch", str(package), "--backoff", "0.01"]) == 0
    assert (package / "raw" / "teacher.mp4").read_bytes() == data
    assert main(["--root", str(root), "verify", str(package)]) == 0

    out = capsys.readouterr().out
    assert "[ok] teacher" in out
    assert "OK" in out


def test_cli_skips_completed(tmp_path, server, capsys):
    data = b"x" * 2048
    srv = server(data)
    root = tmp_path / "data"
    url = srv.base + "/teacher.mp4"
    main(["--root", str(root), "new", "--course", "c", "--lecture", "l", "--teacher", url])
    package = root / "c" / "l"
    assert main(["--root", str(root), "fetch", str(package), "--backoff", "0.01"]) == 0
    capsys.readouterr()

    assert main(["--root", str(root), "fetch", str(package), "--backoff", "0.01"]) == 0
    assert "[skip] teacher" in capsys.readouterr().out
    assert srv.state.requests == 1


def test_cli_rejects_hls(tmp_path, server, capsys):
    srv = server(b"")
    root = tmp_path / "data"
    url = srv.base + "/play.m3u8"
    main(["--root", str(root), "new", "--course", "c", "--lecture", "l", "--teacher", url])
    package = root / "c" / "l"

    assert main(["--root", str(root), "fetch", str(package), "--backoff", "0.01"]) == 1
    assert "HLS" in capsys.readouterr().out


def test_cli_missing_root_errors(tmp_path, capsys):
    code = main(["ls"])
    assert code == 2
    assert "未指定数据目录" in capsys.readouterr().err


def test_web_root_defaults_to_cwd_data(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BUAA_REC_ROOT", raising=False)
    assert _web_root(argparse.Namespace(root=None)) == tmp_path / "data"


def test_cli_spoc_list_and_import(tmp_path, spoc_server, capsys):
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

    assert main(["--root", str(root), "spoc", "list", "--course", "154794"]) == 0
    assert "1001" in capsys.readouterr().out

    assert (
        main(
            [
                "--root",
                str(root),
                "spoc",
                "import",
                "--course",
                "154794",
                "--lecture",
                "1001",
                "--title",
                "第一讲 绪论",
            ]
        )
        == 0
    )
    package = root / "154794" / "1001"
    assert (package / "raw" / "teacher.mp4").exists()
    assert (package / "raw" / "ppt.mp4").exists()


def test_ensure_port_free_rejects_busy_port():
    import socket

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        with pytest.raises(ConfigError):
            _ensure_port_free(port)
    finally:
        listener.close()
