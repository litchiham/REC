from __future__ import annotations

import os

from buaa_rec.core.atomic import atomic_write_bytes


def test_atomic_write_retries_permission_error(tmp_path, monkeypatch):
    calls = {"n": 0}
    real_replace = os.replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("locked")
        return real_replace(src, dst)

    monkeypatch.setattr("buaa_rec.core.atomic.os.replace", flaky)
    target = tmp_path / "a.txt"
    atomic_write_bytes(target, b"hi")
    assert target.read_bytes() == b"hi"
    assert calls["n"] == 2
