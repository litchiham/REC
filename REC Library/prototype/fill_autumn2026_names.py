"""Fill course_title for the autumn-2026 scan using the user's classroom session.

Reads autumn2026_scan.jsonl (public scan, no credentials), then for each
autumn course calls get-sub-info with the .msa.buaa.edu.cn cookies from
spoc_session.json. No password, no token values printed or written.

Resumable; stops on 401/403 (expired session). Use --limit N for a pilot.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import random
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
SCAN = HERE / "autumn2026_scan.jsonl"
OUT = HERE / "autumn2026_names.jsonl"
SESSION = Path(r"d:\Project\Buaa_Class_REC\REC Studio\data\classroom_session.json")
if not SESSION.exists():
    SESSION = Path(r"d:\Project\Buaa_Class_REC\REC Studio\data\spoc_session.json")
URL = "https://classroom.msa.buaa.edu.cn/courseapi/v3/portal-home-setting/get-sub-info"
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://classroom.msa.buaa.edu.cn",
    "Referer": "https://classroom.msa.buaa.edu.cn/",
    "User-Agent": "Mozilla/5.0",
}


def load_cookies(path: Path) -> dict[str, str]:
    """Only cookies for the msa.buaa.edu.cn family; no SPOC token headers."""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    out: dict[str, str] = {}
    for item in data.get("cookies", []):
        domain = str(item.get("domain") or "")
        if "msa.buaa.edu.cn" in domain:
            out[str(item.get("name"))] = str(item.get("value"))
    return out


def load_scan(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("autumn") and rec.get("n", 0) > 0:
                rows.append(rec)
    rows.sort(key=lambda r: int(r["course_id"]))
    return rows


def load_done(path: Path) -> set[int]:
    done: set[int] = set()
    if not path.exists():
        return done
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
                # Only a non-empty title is final; empty rows are retried
                # after the user refreshes the classroom session.
                if rec.get("course_title"):
                    done.add(int(rec["course_id"]))
            except Exception:
                continue
    return done


def sub_ids(rec: dict) -> list[str]:
    lecs = rec.get("lectures") or []
    ordered = [l for l in lecs if l.get("playback")] + [l for l in lecs if not l.get("playback")]
    out: list[str] = []
    for lec in ordered:
        sub = str(lec.get("sub_id") or "")
        if sub and sub not in out:
            out.append(sub)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    cookies = load_cookies(SESSION)
    print(f"cookies={len(cookies)}", flush=True)
    if not cookies:
        print("NO CLASSROOM COOKIES", flush=True)
        return 2

    http = requests.Session()
    for name, value in cookies.items():
        http.cookies.set(name, value, domain=".msa.buaa.edu.cn")

    rows = load_scan(SCAN)
    done = load_done(OUT)
    todo = [r for r in rows if int(r["course_id"]) not in done]
    if args.limit is not None:
        todo = todo[: args.limit]
    print(f"autumn_courses={len(rows)} done={len(done)} todo={len(todo)}", flush=True)

    started = time.time()
    with OUT.open("a", encoding="utf-8") as fh:
        for i, rec in enumerate(todo, 1):
            cid = int(rec["course_id"])
            title = ""
            used_sub = ""
            err = ""
            for sub in sub_ids(rec)[:3]:
                try:
                    resp = http.get(
                        URL,
                        params={"course_id": str(cid), "sub_id": sub},
                        headers=HEADERS,
                        timeout=20,
                    )
                except requests.RequestException as exc:
                    err = f"{type(exc).__name__}: {exc}"
                    continue
                if resp.status_code in (401, 403):
                    err = f"HTTP {resp.status_code}: session expired"
                    break
                if resp.status_code >= 400:
                    err = f"HTTP {resp.status_code}"
                    continue
                try:
                    payload = resp.json()
                except ValueError:
                    err = "non-json"
                    continue
                data = payload.get("data") or {}
                candidate = data.get("course_title")
                if candidate:
                    title = str(candidate)
                    used_sub = sub
                    err = ""
                    break
                used_sub = sub
            fh.write(json.dumps({
                "course_id": cid,
                "course_title": title,
                "sub_id": used_sub,
                "lecturers": rec.get("lecturers") or [],
                "n": rec.get("n"),
                "error": err,
            }, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
            if err.startswith("HTTP 401") or err.startswith("HTTP 403"):
                print(f"STOP at {cid}: {err}", flush=True)
                break
            if i % 50 == 0:
                rate = i / (time.time() - started)
                print(f"[{i}/{len(todo)}] cid={cid} title={'Y' if title else '-'} "
                      f"rate={rate:.2f}/s", flush=True)
            time.sleep(0.35 + random.random() * 0.15)

    print("__DONE__", round(time.time() - started, 1), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
