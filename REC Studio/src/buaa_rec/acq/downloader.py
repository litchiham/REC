"""断点续传下载器。

行为见 .claude/ARCHITECTURE.md §8。
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from ..core.errors import DownloadCancelled, DownloadError
from .resolver import Resolver, SourceRef

log = logging.getLogger(__name__)


class _Retryable(Exception):
    """可重试的传输错误。"""


class _RefreshNeeded(Exception):
    """地址可能过期，需要重新解析。"""


class _Cancelled(Exception):
    """用户取消。"""


@dataclass
class DownloadResult:
    path: Path
    size: int
    sha256: str
    resumed_from: int
    attempts: int
    url: str = ""


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _content_range_start(value: str | None) -> int | None:
    if not value or not value.startswith("bytes "):
        return None
    try:
        span = value[len("bytes ") :].split("/")[0]
        return int(span.split("-")[0])
    except (ValueError, IndexError):
        return None


def _content_range_total(value: str | None) -> int | None:
    if not value or "/" not in value:
        return None
    try:
        return int(value.rsplit("/", 1)[1])
    except ValueError:
        return None


class Downloader:
    def __init__(
        self,
        http: requests.Session,
        *,
        chunk_size: int = 1 << 20,
        max_attempts: int = 5,
        backoff: float = 1.0,
        timeout: tuple[float, float] = (10.0, 60.0),
    ) -> None:
        self.http = http
        self.chunk_size = chunk_size
        self.max_attempts = max_attempts
        self.backoff = backoff
        self.timeout = timeout

    def download(
        self,
        resolver: Resolver,
        dest: Path,
        *,
        expected_size: int | None = None,
        expected_sha256: str | None = None,
        progress: Callable[[int, int | None], None] | None = None,
        force: bool = False,
        should_stop: Callable[[], bool] | None = None,
    ) -> DownloadResult:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")

        if force and part.exists():
            part.unlink()
        if (
            dest.exists()
            and expected_sha256
            and sha256_file(dest).lower() == expected_sha256.lower()
        ):
            return DownloadResult(
                path=dest,
                size=dest.stat().st_size,
                sha256=expected_sha256.lower(),
                resumed_from=0,
                attempts=0,
            )

        resumed_from = part.stat().st_size if part.exists() else 0
        ref = resolver.resolve()
        attempts = 0

        while True:
            attempts += 1
            offset = part.stat().st_size if part.exists() else 0
            if expected_size is not None and offset > expected_size:
                part.unlink()
                offset = 0
            if expected_size is not None and offset == expected_size:
                break

            try:
                self._stream(ref, part, offset, expected_size, progress, should_stop)
            except _Cancelled as exc:
                raise DownloadCancelled("下载已取消") from exc
            except _RefreshNeeded as exc:
                if attempts >= self.max_attempts:
                    raise DownloadError(f"无法刷新下载地址：{exc}") from exc
                log.warning("刷新下载地址（第 %d 次）：%s", attempts, exc)
                ref = resolver.resolve(force_refresh=True)
                self._sleep(attempts)
                continue
            except _Retryable as exc:
                if attempts >= self.max_attempts:
                    raise DownloadError(f"下载失败，已重试 {attempts} 次：{exc}") from exc
                log.warning("下载中断（第 %d 次）：%s", attempts, exc)
                self._sleep(attempts)
                continue

            size = part.stat().st_size if part.exists() else 0
            if expected_size is None or size == expected_size:
                break
            if attempts >= self.max_attempts:
                raise DownloadError(f"下载不完整：{size}/{expected_size}")
            log.warning("下载不完整（%d/%d），继续", size, expected_size)

        return self._finalize(part, dest, expected_size, expected_sha256, resumed_from, attempts, ref)

    def _stream(
        self,
        ref: SourceRef,
        part: Path,
        offset: int,
        expected_size: int | None,
        progress: Callable[[int, int | None], None] | None,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        headers = dict(ref.headers)
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            with self.http.get(
                ref.url,
                headers=headers,
                stream=True,
                timeout=self.timeout,
                allow_redirects=True,
            ) as response:
                status = response.status_code
                if status in (401, 403, 410):
                    raise _RefreshNeeded(f"HTTP {status}")
                if status == 416:
                    total = _content_range_total(response.headers.get("Content-Range"))
                    if total is not None and offset == total:
                        return
                    if part.exists():
                        part.unlink()
                    raise _Retryable("服务端拒绝 Range，已重置")
                if status == 200:
                    mode = "wb"
                    write_offset = 0
                elif status == 206:
                    start = _content_range_start(response.headers.get("Content-Range"))
                    if start is not None and start != offset:
                        raise _Retryable(f"Range 起点不一致：{start} != {offset}")
                    mode = "ab" if offset else "wb"
                    write_offset = offset
                else:
                    raise _Retryable(f"HTTP {status}")

                length = response.headers.get("Content-Length")
                total = expected_size
                if length is not None:
                    try:
                        total = write_offset + int(length)
                    except ValueError:
                        total = expected_size

                written = write_offset
                if progress is not None:
                    progress(written, total)
                with part.open(mode) as handle:
                    for chunk in response.iter_content(chunk_size=self.chunk_size):
                        if not chunk:
                            continue
                        if should_stop is not None and should_stop():
                            raise _Cancelled()
                        handle.write(chunk)
                        written += len(chunk)
                        if progress is not None:
                            progress(written, total)
                    handle.flush()
                    os.fsync(handle.fileno())
                if total is not None and written < total:
                    raise _Retryable(f"连接提前结束：{written}/{total}")
        except requests.exceptions.RequestException as exc:
            raise _Retryable(str(exc)) from exc

    def _finalize(
        self,
        part: Path,
        dest: Path,
        expected_size: int | None,
        expected_sha256: str | None,
        resumed_from: int,
        attempts: int,
        ref: SourceRef,
    ) -> DownloadResult:
        if not part.exists():
            raise DownloadError("没有生成下载文件")
        size = part.stat().st_size
        if expected_size is not None and size != expected_size:
            raise DownloadError(f"大小不符：{size} != {expected_size}")
        digest = sha256_file(part)
        if expected_sha256 and digest.lower() != expected_sha256.lower():
            part.unlink(missing_ok=True)
            raise DownloadError("sha256 校验失败")
        try:
            os.replace(part, dest)
        except OSError as exc:
            raise DownloadError(f"无法写入目标文件：{dest}: {exc}") from exc
        return DownloadResult(
            path=dest,
            size=size,
            sha256=digest,
            resumed_from=resumed_from,
            attempts=attempts,
            url=ref.url,
        )

    def _sleep(self, attempt: int) -> None:
        delay = min(60.0, self.backoff * (2 ** (attempt - 1)))
        if delay > 0:
            time.sleep(delay)
