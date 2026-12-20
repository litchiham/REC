from __future__ import annotations

import hashlib

import pytest
import requests

from buaa_rec.acq.downloader import Downloader, sha256_file
from buaa_rec.acq.resolver import CallableResolver, SourceRef, StaticResolver
from buaa_rec.core.errors import DownloadCancelled, DownloadError

from support import Server


@pytest.fixture
def server_factory():
    servers: list[Server] = []

    def make(data: bytes) -> Server:
        srv = Server(data)
        servers.append(srv)
        return srv

    yield make
    for srv in servers:
        srv.close()


def _downloader(**overrides) -> Downloader:
    params = dict(chunk_size=1024, max_attempts=4, backoff=0.01, timeout=(2.0, 5.0))
    params.update(overrides)
    return Downloader(requests.Session(), **params)


def test_fresh_download(server_factory, tmp_path):
    data = b"payload-" * 700
    srv = server_factory(data)
    dest = tmp_path / "out" / "teacher.mp4"

    result = _downloader().download(StaticResolver(SourceRef(url=srv.base + "/f")), dest)

    assert dest.read_bytes() == data
    assert result.size == len(data)
    assert result.sha256 == hashlib.sha256(data).hexdigest()
    assert sha256_file(dest) == result.sha256
    assert not dest.with_name(dest.name + ".part").exists()


def test_resume_after_connection_drop(server_factory, tmp_path):
    data = b"0123456789" * 500
    srv = server_factory(data)
    srv.state.drop_after = 1000
    srv.state.drop_requests = 1
    dest = tmp_path / "f.bin"

    _downloader().download(StaticResolver(SourceRef(url=srv.base + "/f")), dest)

    assert dest.read_bytes() == data
    assert srv.state.ranges[0] is None
    retry_range = srv.state.ranges[1]
    assert retry_range is not None and retry_range.startswith("bytes=")
    resumed = int(retry_range[6:].split("-")[0])
    assert 0 < resumed <= 1000


def test_server_ignoring_range_restarts(server_factory, tmp_path):
    data = b"abcdefghij" * 300
    srv = server_factory(data)
    srv.state.range_support = False
    dest = tmp_path / "f.bin"
    dest.with_name("f.bin.part").write_bytes(b"stale" * 100)

    _downloader().download(StaticResolver(SourceRef(url=srv.base + "/f")), dest)

    assert dest.read_bytes() == data
    assert srv.state.ranges[0] == "bytes=500-"


def test_refresh_on_forbidden(server_factory, tmp_path):
    data = b"z" * 4096
    srv = server_factory(data)
    srv.state.deny_requests = 1
    calls = {"n": 0}

    def factory() -> SourceRef:
        calls["n"] += 1
        return SourceRef(url=f"{srv.base}/f?token={calls['n']}")

    dest = tmp_path / "f.bin"
    _downloader().download(CallableResolver(factory), dest)

    assert dest.read_bytes() == data
    assert calls["n"] == 2


def test_sha_mismatch_removes_partial(server_factory, tmp_path):
    srv = server_factory(b"m" * 100)
    dest = tmp_path / "f.bin"

    with pytest.raises(DownloadError):
        _downloader().download(
            StaticResolver(SourceRef(url=srv.base + "/f")),
            dest,
            expected_sha256="0" * 64,
        )

    assert not dest.exists()
    assert not dest.with_name("f.bin.part").exists()


def test_cancel_stops_download(server_factory, tmp_path):
    data = b"x" * (2 << 20)
    srv = server_factory(data)
    dest = tmp_path / "f.bin"
    calls = {"n": 0}

    def should_stop() -> bool:
        calls["n"] += 1
        return calls["n"] > 1

    with pytest.raises(DownloadCancelled):
        _downloader().download(
            StaticResolver(SourceRef(url=srv.base + "/f")),
            dest,
            should_stop=should_stop,
        )

    assert dest.with_name("f.bin.part").exists()


def test_size_mismatch_retries_then_fails(server_factory, tmp_path):
    srv = server_factory(b"q" * 100)
    dest = tmp_path / "f.bin"

    with pytest.raises(DownloadError):
        _downloader(max_attempts=2).download(
            StaticResolver(SourceRef(url=srv.base + "/f")),
            dest,
            expected_size=200,
        )

    assert not dest.exists()
