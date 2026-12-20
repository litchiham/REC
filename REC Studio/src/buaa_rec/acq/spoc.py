"""SPOC 适配器（端点可配置）。

未配置端点时抛 NotConfigured，不做猜测性请求。
配置见 .claude/spoc-adapter-notes.md §4。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from ..core.errors import ConfigError, NotConfigured, ResolverError
from .resolver import CallableResolver, SourceRef

DEFAULT_STREAM_MAP = {"teacher": "teacherUrl", "ppt": "pptUrl", "audio": "audioUrl"}


def get_json_path(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if not part:
            continue
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if current is None:
            return None
    return current


@dataclass
class SpocConfig:
    base_url: str
    endpoints: dict[str, dict[str, Any]] = field(default_factory=dict)
    stream_map: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_STREAM_MAP))
    auth_header: str = "Cookie"

    def __post_init__(self) -> None:
        if not self.base_url:
            raise ConfigError("SPOC 配置缺少 base_url")
        self.base_url = self.base_url.rstrip("/")

    @classmethod
    def load(cls, path: Path) -> "SpocConfig":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise ConfigError(f"无法读取 SPOC 配置：{path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ConfigError(f"SPOC 配置不是合法 JSON：{path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError("SPOC 配置必须是 JSON 对象")
        endpoints = data.get("endpoints") or {}
        if not isinstance(endpoints, dict):
            raise ConfigError("SPOC 配置 endpoints 必须是对象")
        stream_map = data.get("stream_map") or dict(DEFAULT_STREAM_MAP)
        if not isinstance(stream_map, dict):
            raise ConfigError("SPOC 配置 stream_map 必须是对象")
        auth = data.get("auth") or {}
        if not isinstance(auth, dict):
            raise ConfigError("SPOC 配置 auth 必须是对象")
        return cls(
            base_url=str(data.get("base_url", "")),
            endpoints=endpoints,
            stream_map={str(k): str(v) for k, v in stream_map.items()},
            auth_header=str(auth.get("header", "Cookie")),
        )

    def endpoint(self, name: str) -> dict[str, Any]:
        endpoint = self.endpoints.get(name)
        if not isinstance(endpoint, dict) or not endpoint.get("path"):
            raise NotConfigured(
                f"SPOC 端点 {name!r} 未配置；请按 .claude/spoc-adapter-notes.md §4 填写 spoc.config.json"
            )
        return endpoint


class SpocClient:
    def __init__(
        self,
        http: requests.Session,
        config: SpocConfig,
        *,
        timeout: tuple[float, float] = (10.0, 60.0),
    ) -> None:
        self.http = http
        self.config = config
        self.timeout = timeout

    def _request(self, name: str, **params: str) -> Any:
        endpoint = self.config.endpoint(name)
        try:
            path = str(endpoint["path"]).format(**params)
        except KeyError as exc:
            raise ConfigError(f"SPOC 端点 {name!r} 的 path 使用了未知占位符 {exc}") from exc
        url = self.config.base_url + path
        query: dict[str, str] = {}
        for key, template in (endpoint.get("params") or {}).items():
            if isinstance(template, str):
                try:
                    query[key] = template.format(**params)
                except KeyError as exc:
                    raise ConfigError(
                        f"SPOC 端点 {name!r} 的参数 {key!r} 使用了未知占位符 {exc}"
                    ) from exc
            else:
                query[key] = str(template)
        method = str(endpoint.get("method", "GET")).upper()
        try:
            response = self.http.request(
                method, url, params=query or None, timeout=self.timeout
            )
            response.raise_for_status()
            payload = response.json()
        except requests.exceptions.RequestException as exc:
            raise ResolverError(f"请求 SPOC 端点 {name!r} 失败：{exc}") from exc
        except ValueError as exc:
            raise ResolverError(f"SPOC 端点 {name!r} 返回非 JSON") from exc
        items_path = endpoint.get("items_path")
        if items_path:
            payload = get_json_path(payload, str(items_path))
        return payload

    def list_courses(self) -> Any:
        return self._request("courses")

    def list_lectures(self, course_id: str) -> Any:
        return self._request("lectures", course_id=course_id)

    def resolve_streams(self, lecture_id: str) -> dict[str, SourceRef]:
        payload = self._request("streams", lecture_id=lecture_id)
        refs: dict[str, SourceRef] = {}
        for role, field_name in self.config.stream_map.items():
            if isinstance(payload, dict):
                url = payload.get(field_name)
            else:
                url = get_json_path(payload, field_name)
            if isinstance(url, str) and url:
                refs[role] = SourceRef(url=url, label=role)
        if not refs:
            raise ResolverError(f"讲次 {lecture_id} 未返回可用媒体地址")
        return refs

    def resolver_for(self, lecture_id: str, role: str) -> CallableResolver:
        def factory() -> SourceRef:
            refs = self.resolve_streams(lecture_id)
            if role not in refs:
                raise ResolverError(f"讲次 {lecture_id} 没有 {role} 流")
            return refs[role]

        return CallableResolver(factory)
