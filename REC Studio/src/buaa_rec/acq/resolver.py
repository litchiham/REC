"""媒体地址解析。

下载器不直接持有 URL，而持有 Resolver，因为签名 URL 可能短期有效。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Mapping, Protocol

from ..core.errors import ResolverError


@dataclass(frozen=True)
class SourceRef:
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    label: str = ""
    expires_at: float | None = None


class Resolver(Protocol):
    def resolve(self, *, force_refresh: bool = False) -> SourceRef:
        ...


@dataclass
class StaticResolver:
    """直链：地址不变。"""

    ref: SourceRef

    def resolve(self, *, force_refresh: bool = False) -> SourceRef:
        return self.ref


@dataclass
class CallableResolver:
    """每次调用工厂重新解析；带缓存与提前量。"""

    factory: Callable[[], SourceRef]
    margin: float = 30.0
    _cached: SourceRef | None = None
    _fetched_at: float | None = None

    def resolve(self, *, force_refresh: bool = False) -> SourceRef:
        now = time.time()
        if not force_refresh and self._cached is not None:
            expires_at = self._cached.expires_at
            if expires_at is None or expires_at - self.margin > now:
                return self._cached
        ref = self.factory()
        if not ref.url:
            raise ResolverError("解析结果为空地址")
        self._cached = ref
        self._fetched_at = now
        return ref
