"""Stratified random scan of classroom.msa course_id validity.

Background: every valid course_id observed so far is congruent to 2 mod 4,
so only 1/4 of the integer ID space can ever be valid. This script samples
the 4k+2 lattice instead of every integer, then estimates the valid share
with a Wilson interval.

The catalogue endpoint is public; no cookie or signature is used.
Requests are deliberately slow and bounded. Re-runs are deterministic
(fixed seed) so the same IDs are probed.
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

BASE = "https://yjapi.msa.buaa.edu.cn/courseapi/v2/course/catalogue?course_id="
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://classroom.msa.buaa.edu.cn",
    "Referer": "https://classroom.msa.buaa.edu.cn/",
    "User-Agent": "Mozilla/5.0",
}

# Support inferred by boundary probes on 2026-12-08:
#   2 valid (2022-09), 164502 valid, 164602 invalid, 165002 invalid.
LOW_K = 0
HIGH_K = 41149            # course_id = 4*k + 2, so max sampled id = 164598
STRATA = 8
PER_STRATUM = 15
SEED = 20261208
DELAY = 0.45
OUT = os.path.join(os.path.dirname(__file__), "course_scan_sample_2026-12-08.json")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def probe(course_id: int) -> dict:
    url = BASE + str(course_id)
    last_err = ""
    for attempt in (1, 2, 3):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read()
            payload = json.loads(raw.decode("utf-8", "replace"))
            arr = ((payload.get("result") or {}).get("data") or [])
            dates = []
            for item in arr:
                value = str(item.get("start_at") or "")
                if value.isdigit():
                    dates.append(int(value))
            playback = False
            for item in arr:
                try:
                    content = json.loads(item.get("content") or "{}")
                except json.JSONDecodeError:
                    continue
                if (content.get("save_playback") or {}).get("contents"):
                    playback = True
                    break
            return {
                "course_id": course_id,
                "success": payload.get("success"),
                "n_lectures": len(arr),
                "playback": playback,
                "first_start": (
                    datetime.fromtimestamp(min(dates), timezone.utc).strftime("%Y-%m-%d")
                    if dates else ""
                ),
                "last_start": (
                    datetime.fromtimestamp(max(dates), timezone.utc).strftime("%Y-%m-%d")
                    if dates else ""
                ),
                "error": "",
            }
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}"
            if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(3.0 * attempt)
                continue
            break
        except Exception as exc:  # noqa: BLE001 - recorded, not swallowed
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt < 3:
                time.sleep(1.5 * attempt)
                continue
            break
    return {
        "course_id": course_id,
        "success": None,
        "n_lectures": 0,
        "playback": False,
        "first_start": "",
        "last_start": "",
        "error": last_err,
    }


def build_plan() -> list[dict]:
    rng = random.Random(SEED)
    bounds = [round(i * (HIGH_K - LOW_K + 1) / STRATA) + LOW_K for i in range(STRATA + 1)]
    plan: list[dict] = []
    for si in range(STRATA):
        start, end = bounds[si], bounds[si + 1]
        width = end - start
        step = max(1, width // PER_STRATUM)
        offset = rng.randrange(step)
        seen = set()
        for j in range(PER_STRATUM):
            k = start + offset + j * step
            if k >= end:
                k = end - 1
            if k in seen:
                continue
            seen.add(k)
            plan.append({"stratum": si, "k": k, "course_id": 4 * k + 2})
    return plan


def atomic_write(path: str, data: object) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def main() -> int:
    plan = build_plan()
    results: list[dict] = []
    started = time.time()
    for i, item in enumerate(plan, 1):
        result = probe(item["course_id"])
        result["stratum"] = item["stratum"]
        result["k"] = item["k"]
        results.append(result)
        atomic_write(OUT, {"meta": {"seed": SEED, "strata": STRATA,
                                    "per_stratum": PER_STRATUM,
                                    "low_k": LOW_K, "high_k": HIGH_K,
                                    "lattice": "course_id ≡ 2 (mod 4)"},
                           "results": results})
        if i % 20 == 0 or i == len(plan):
            print(f"[{i}/{len(plan)}] last={result['course_id']} "
                  f"n={result['n_lectures']} playback={result['playback']}", flush=True)
        if i < len(plan):
            time.sleep(DELAY)

    ok = [r for r in results if not r["error"]]
    exists = [r for r in ok if r["n_lectures"] > 0]
    rec = [r for r in ok if r["playback"]]
    n = len(ok)
    print("\n=== summary ===", flush=True)
    print(f"probes={len(results)} ok={n} errors={len(results)-n}", flush=True)
    for label, subset in (("exists", exists), ("recorded", rec)):
        k = len(subset)
        lo, hi = wilson(k, n)
        print(f"{label}: {k}/{n} = {k/n:.4f}  Wilson95=[{lo:.4f},{hi:.4f}]  "
              f"over_all_integers={k/n/4:.4f} (CI/4=[{lo/4:.4f},{hi/4:.4f}])", flush=True)
    for si in range(STRATA):
        band = [r for r in ok if r["stratum"] == si]
        k = sum(1 for r in band if r["n_lectures"] > 0)
        if band:
            lo, hi = wilson(k, len(band))
            print(f"stratum {si}: k=[{band[0]['k']},{band[-1]['k']}] "
                  f"exists={k}/{len(band)}={k/len(band):.3f} CI=[{lo:.3f},{hi:.3f}]", flush=True)
    elapsed = time.time() - started
    print(f"output={OUT}", flush=True)
    print("__DONE__", round(elapsed, 1), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
