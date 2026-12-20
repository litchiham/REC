"""Studio 全课程目录：读取已导出的 2026 秋季课程/讲次表。"""

from __future__ import annotations

import csv
import json
import threading
from pathlib import Path
from typing import Any

from .core.atomic import atomic_write_json

_COURSES_FILE = "autumn2026_courses.csv"
_LECTURES_FILE = "autumn2026_lectures.csv"
_OVERLAY_FILE = "refresh_overlay.json"


class CatalogError(RuntimeError):
    pass


class Catalog:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.directory = self.root / "catalog"
        self._lock = threading.Lock()
        self._signature: tuple[float, float] | None = None
        self._courses: list[dict[str, Any]] = []
        self._lectures: dict[str, list[dict[str, Any]]] = {}
        self._lecture_index: dict[tuple[str, str], dict[str, Any]] = {}

    def _files(self) -> tuple[Path, Path]:
        return self.directory / _COURSES_FILE, self.directory / _LECTURES_FILE

    def _ensure(self) -> None:
        courses_path, lectures_path = self._files()
        if not courses_path.exists() or not lectures_path.exists():
            raise CatalogError(
                f"课程目录不存在：{self.directory}（需要 {_COURSES_FILE} 和 {_LECTURES_FILE}）"
            )
        signature = (courses_path.stat().st_mtime, lectures_path.stat().st_mtime)
        if self._signature == signature:
            return
        with self._lock:
            if self._signature == signature:
                return
            courses: list[dict[str, Any]] = []
            with courses_path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    course_id = (row.get("course_id") or "").strip()
                    if not course_id:
                        continue
                    courses.append(
                        {
                            "course_id": course_id,
                            "course_title": (row.get("course_title") or "").strip(),
                            "lecturers": (row.get("lecturers") or "").strip(),
                            "n": _int(row.get("n")),
                            "autumn_n": _int(row.get("autumn_n")),
                            "playback_count": _int(row.get("playback_count")),
                            "autumn_playback_count": _int(
                                row.get("autumn_playback_count")
                            ),
                            "first_autumn_date": (row.get("first_autumn_date") or "").strip(),
                            "last_autumn_date": (row.get("last_autumn_date") or "").strip(),
                            "autumn_duration_hours": _float(
                                row.get("autumn_duration_hours")
                            ),
                        }
                    )
            lectures: dict[str, list[dict[str, Any]]] = {}
            index: dict[tuple[str, str], dict[str, Any]] = {}
            with lectures_path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    course_id = (row.get("course_id") or "").strip()
                    sub_id = (row.get("sub_id") or "").strip()
                    if not course_id or not sub_id:
                        continue
                    item = {
                        "course_id": course_id,
                        "course_title": (row.get("course_title") or "").strip(),
                        "sub_id": sub_id,
                        "title": (row.get("title") or "").strip(),
                        "date": (row.get("date") or "").strip(),
                        "is_autumn": (row.get("is_autumn") or "0").strip() == "1",
                        "playback": (row.get("playback") or "0").strip() == "1",
                        "duration": _float(row.get("duration")),
                        "url": (row.get("url") or "").strip(),
                    }
                    lectures.setdefault(course_id, []).append(item)
                    index[(course_id, sub_id)] = item
            for items in lectures.values():
                items.sort(key=lambda item: (item["date"], item["title"], item["sub_id"]))
            overlay_path = self.directory / _OVERLAY_FILE
            if overlay_path.exists():
                try:
                    overlay = json.loads(
                        overlay_path.read_text(encoding="utf-8-sig")
                    )
                except (OSError, json.JSONDecodeError):
                    overlay = {}
                if isinstance(overlay, dict):
                    base_signature = overlay.get("_base_signature")
                    if base_signature is not None and tuple(base_signature) != signature:
                        overlay = {}
                    for course_id, payload in overlay.items():
                        if course_id.startswith("_") or not isinstance(payload, dict):
                            continue
                        items = lectures.setdefault(str(course_id), [])
                        by_sub = {item["sub_id"]: item for item in items}
                        for row in payload.get("lectures") or []:
                            if not isinstance(row, dict):
                                continue
                            sub_id = str(row.get("sub_id") or "").strip()
                            if not sub_id:
                                continue
                            item = by_sub.get(sub_id)
                            if item is None:
                                item = {
                                    "course_id": str(course_id),
                                    "course_title": str(row.get("course_title") or ""),
                                    "sub_id": sub_id,
                                    "title": str(row.get("title") or ""),
                                    "date": str(row.get("date") or ""),
                                    "is_autumn": True,
                                    "playback": bool(row.get("playback")),
                                    "duration": _float(row.get("duration")),
                                    "url": str(row.get("url") or ""),
                                }
                                items.append(item)
                            else:
                                for key in ("title", "date", "duration", "url"):
                                    if row.get(key) not in (None, ""):
                                        item[key] = row[key]
                                if "playback" in row:
                                    item["playback"] = bool(row.get("playback"))
                            by_sub[sub_id] = item
                            index[(str(course_id), sub_id)] = item
                        lectures[str(course_id)] = sorted(
                            items,
                            key=lambda value: (
                                value["date"],
                                value["title"],
                                value["sub_id"],
                            ),
                        )
            self._courses = courses
            self._lectures = lectures
            self._lecture_index = index
            self._signature = signature

    def search_courses(
        self, query: str = "", *, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        self._ensure()
        terms = [term for term in query.casefold().split() if term]
        matched = []
        for course in self._courses:
            haystack = " ".join(
                (
                    course["course_title"],
                    course["lecturers"],
                    course["course_id"],
                )
            ).casefold()
            if terms and not all(term in haystack for term in terms):
                continue
            matched.append(course)
        matched.sort(
            key=lambda item: (
                -item["autumn_playback_count"],
                -item["n"],
                item["course_title"],
                item["course_id"],
            )
        )
        total = len(matched)
        limit = max(1, min(200, int(limit)))
        offset = max(0, int(offset))
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": matched[offset : offset + limit],
        }

    def course(self, course_id: str) -> dict[str, Any] | None:
        self._ensure()
        for course in self._courses:
            if course["course_id"] == course_id:
                return course
        return None

    def lectures(self, course_id: str) -> list[dict[str, Any]]:
        self._ensure()
        return list(self._lectures.get(course_id, []))

    def lecture(self, course_id: str, sub_id: str) -> dict[str, Any] | None:
        self._ensure()
        return self._lecture_index.get((course_id, sub_id))

    def merge_refresh(
        self, course_id: str, course_title: str, lectures: list[dict[str, Any]]
    ) -> dict[str, int]:
        """合并课堂实时返回的讲次，并持久化到 overlay，不改写原 CSV。"""
        self._ensure()
        overlay_path = self.directory / _OVERLAY_FILE
        overlay: dict[str, Any] = {}
        if overlay_path.exists():
            try:
                overlay = json.loads(overlay_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                overlay = {}
        if not isinstance(overlay, dict):
            overlay = {}
        existing = {
            item["sub_id"]: item for item in self._lectures.get(course_id, [])
        }
        added = 0
        updated = 0
        rows = []
        for row in lectures:
            sub_id = str(row.get("sub_id") or "").strip()
            if not sub_id:
                continue
            item = existing.get(sub_id)
            if item is None:
                added += 1
            else:
                updated += 1
            rows.append(
                {
                    "sub_id": sub_id,
                    "title": str(row.get("title") or ""),
                    "date": str(row.get("date") or ""),
                    "playback": bool(row.get("playback")),
                    "duration": row.get("duration"),
                    "url": str(row.get("url") or ""),
                    "course_title": course_title,
                }
            )
        overlay.setdefault(course_id, {})
        overlay[course_id]["course_title"] = course_title
        overlay[course_id]["lectures"] = rows
        if self._signature is not None:
            overlay["_base_signature"] = list(self._signature)
        atomic_write_json(overlay_path, overlay)
        self._signature = None
        self._ensure()
        return {"added": added, "updated": updated}


def _int(value: Any) -> int:
    try:
        return int(float(str(value).strip() or 0))
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None
