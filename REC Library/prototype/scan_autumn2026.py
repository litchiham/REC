"""Autumn-2026 full scan of public classroom catalogue (no credentials).

Scope: course_id = 4k+2 in [142002, 164598]. The 2026 autumn block starts
around 144-145k; the lower margin 142002 is included so no early-created
autumn course is missed. Only the public catalogue endpoint is used: no
cookies, no signature, no account headers.

Output: one JSONL line per course_id, with sub_id / lecture title / date /
lecturer / playback info. Resumable: existing course_ids are skipped.
Stops on repeated 429/403 to avoid hammering the platform.
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

BASE = "https://yjapi.msa.buaa.edu.cn/courseapi/v2/course/catalogue?course_id="
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://classroom.msa.buaa.edu.cn",
    "Referer": "https://classroom.msa.buaa.edu.cn/",
    "User-Agent": "Mozilla/5.0",
}

START_ID = 142002
END_ID = 164598
STEP = 4
DELAY = 0.35          # base delay; plus 0-0.15s jitter
HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "autumn2026_scan.jsonl")
STOP = os.path.join(HERE, "autumn2026_scan.STOP")
AUTUMN_LO = 1785542400   # 2026-08-01 00:00:00 UTC+8, coarse
AUTUMN_HI = 1801440000   # 2027-02-28 00:00:00 UTC+8, coarse


def course_ids():
    for cid in range(START_ID, END_ID + 1, STEP):
        yield cid


def load_done(path: str) -> set[int]:
    done: set[int] = set()
    if not os.path.exists(path):
        return done
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
                done.add(int(rec["course_id"]))
            except Exception:
                continue
    return done


def parse(payload: dict) -> dict:
    arr = ((payload.get("result") or {}).get("data") or [])
    lecturers = []
    lectures = []
    autumn = False
    for item in arr:
        lecturer = item.get("lecturer_name")
        if lecturer and lecturer not in lecturers:
            lecturers.append(str(lecturer))
        raw_start = str(item.get("start_at") or "")
        start_at = int(raw_start) if raw_start.isdigit() else None
        date = (
            datetime.fromtimestamp(start_at).strftime("%Y-%m-%d")
            if start_at else ""
        )
        if start_at and AUTUMN_LO <= start_at <= AUTUMN_HI:
            autumn = True
        playback = False
        duration = None
        url = ""
        try:
            content = json.loads(item.get("content") or "{}")
        except json.JSONDecodeError:
            content = {}
        save = content.get("save_playback") or {}
        if save.get("contents"):
            playback = True
            url = str(save["contents"])
        playback2 = content.get("playback") or {}
        if not url and playback2.get("url"):
            playback = True
            url = str(playback2["url"])
        value = save.get("contents_duration")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            duration = float(value)
        lectures.append({
            "sub_id": str(item.get("sub_id") or ""),
            "title": str(item.get("title") or ""),
            "start_at": start_at,
            "date": date,
            "playback": playback,
            "duration": duration,
            "url": url,
        })
    return {
        "course_id": None,
        "n": len(arr),
        "autumn": autumn,
        "lecturers": lecturers,
        "lectures": lectures,
    }


def probe(cid: int) -> dict:
    last_err = ""
    for attempt in (1, 2, 3):
        try:
            req = urllib.request.Request(BASE + str(cid), headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
            rec = parse(payload)
            rec["course_id"] = cid
            return rec
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}"
            if exc.code in (429, 403):
                return {"course_id": cid, "n": 0, "autumn": False,
                        "lecturers": [], "lectures": [], "error": last_err}
            if exc.code in (500, 502, 503, 504) and attempt < 3:
                time.sleep(3.0 * attempt)
                continue
            break
        except Exception as exc:  # noqa: BLE001 - recorded, not swallowed
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt < 3:
                time.sleep(1.5 * attempt)
                continue
            break
    return {"course_id": cid, "n": 0, "autumn": False,
            "lecturers": [], "lectures": [], "error": last_err}


def main() -> int:
    limit = None
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        limit = int(sys.argv[1])
    done = load_done(OUT)
    todo = [cid for cid in course_ids() if cid not in done]
    if limit is not None:
        todo = todo[:limit]
    print(f"total={sum(1 for _ in course_ids())} done={len(done)} todo={len(todo)}", flush=True)
    started = time.time()
    bad = 0
    with open(OUT, "a", encoding="utf-8") as fh:
        for i, cid in enumerate(todo, 1):
            rec = probe(cid)
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
            if rec.get("error"):
                if rec["error"].startswith(("HTTP 429", "HTTP 403")):
                    bad += 1
                    if bad >= 2:
                        open(STOP, "w").write(time.strftime("%Y-%m-%d %H:%M:%S"))
                        print(f"STOP at {cid}: {rec['error']}", flush=True)
                        break
                else:
                    bad = 0
            else:
                bad = 0
            if i % 100 == 0:
                rate = i / (time.time() - started)
                print(f"[{i}/{len(todo)}] cid={cid} n={rec['n']} "
                      f"autumn={rec['autumn']} rate={rate:.2f}/s", flush=True)
            time.sleep(DELAY + random.random() * 0.15)
    print("__DONE__", round(time.time() - started, 1), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
