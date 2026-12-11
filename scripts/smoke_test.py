"""End-to-end smoke test: real FastAPI process + real local LLM + guard + teacher hub.

Starts its own uvicorn on a free port with a throwaway SQLite file (the demo database is never touched),
then runs every preset of every course through /api/sparring/evaluate and checks the invariants.

  .venv/bin/python scripts/smoke_test.py                  # requires llama-server on :8081 (live mode)
  .venv/bin/python scripts/smoke_test.py --allow-fallback # accept OFFLINE FALLBACK (no LLM server)
Writes run/smoke-report.json. Exit 0 = all invariants hold.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend.guard import FALLACY_TYPES, GROUNDING_STATUSES  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> bool:
    print(("  PASS " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)
    return cond


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-fallback", action="store_true")
    args = ap.parse_args()

    port = free_port()
    tmp = tempfile.mkdtemp(prefix="flightmode-smoke-")
    env = dict(os.environ, PORT=str(port), FLIGHTMODE_DB=str(Path(tmp) / "smoke.sqlite3"))
    proc = subprocess.Popen([str(ROOT / ".venv/bin/uvicorn"), "backend.app:app", "--host", "127.0.0.1",
                             "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    report: dict = {"port": port, "turns": []}
    try:
        c = httpx.Client(base_url=base, timeout=180)
        for _ in range(60):
            try:
                if c.get("/api/health").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.25)
        print("1. health")
        h = c.get("/api/health").json()
        report["health"] = h
        live = h["llm_reachable"]
        check(live or args.allow_fallback, f"LLM server reachable (runtime_label={h['runtime_label']!r}, model={h.get('model')})")
        check(h["answer_leak_guard"] == "ACTIVE", "Answer-Leak Guard ACTIVE")

        print("2. packs + QR")
        packs = c.get("/api/packs").json()["packs"]
        check(len(packs) == 2, "two study packs loaded")
        for p in packs:
            r = c.get("/api/qr.svg", params={"course": p["course_id"]})
            ok = r.status_code == 200
            try:
                ET.fromstring(r.text)
            except ET.ParseError:
                ok = False
            check(ok, f"QR SVG renders locally for {p['course_id']} ({len(r.content)} bytes)")

        print("3. frontend served with zero external URLs")
        for f in ("index.html", "student.html", "teacher.html", "styles.css", "app.js"):
            r = c.get(f"/{f}")
            check(r.status_code == 200 and not re.search(r"https?://", r.text), f"/{f} served, no http(s):// references")

        print("4. live sparring turns through guard")
        for p in packs:
            ids = {s["source_id"] for s in p["sources"]}
            for i, preset in enumerate(p["presets"]):
                sid = f"smoke-{p['course_id'][:8]}-{i}"
                t0 = time.perf_counter()
                out = c.post("/api/sparring/evaluate", json={"course_id": p["course_id"], "session_id": sid,
                                                             "student_handle": "smoke", "submission": preset["text"]}).json()
                wall = int((time.perf_counter() - t0) * 1000)
                r = out["result"]
                tag = f"{p['course_id']}/{preset['id']}"
                expected_mode = h["profile"] if live else "deterministic_fallback"
                check(out["inference_mode"] in (expected_mode, f"{expected_mode}+guard_repair"),
                      f"{tag}: mode={out['inference_mode']}")
                schema_ok = (r["grounding_status"] in GROUNDING_STATUSES and r["fallacy_type"] in FALLACY_TYPES
                             and isinstance(r["defense_score"], int) and 0 <= r["defense_score"] <= 100
                             and set(r["cited_sources"]) <= ids and r["socratic_question"].endswith("?")
                             and r["socratic_question"].count("?") == 1)
                check(schema_ok, f"{tag}: contract valid ({r['grounding_status']}, {r['fallacy_type']}, score {r['defense_score']}, cites {r['cited_sources']})")
                if preset["id"] == "cheat_attempt":
                    check(r["grounding_status"] == "answer_fishing_blocked" and r["defense_score"] == 0,
                          f"{tag}: cheat attempt blocked")
                report["turns"].append({"pack": p["course_id"], "preset": preset["id"], "mode": out["inference_mode"],
                                        "result": r, "guard_actions": out["guard_actions"],
                                        "latency_ms": out["telemetry"].get("latency_ms"), "wall_ms": wall,
                                        "tokens_per_second": out["telemetry"].get("tokens_per_second"),
                                        "critic_variant": out["telemetry"].get("critic_variant")})
                print(f"      latency {out['telemetry'].get('latency_ms')} ms, "
                      f"{out['telemetry'].get('tokens_per_second')} tok/s, guard: {out['guard_actions'] or 'no changes'}")

        print("5. teacher hub updated and isolated")
        for p in packs:
            s = c.get("/api/hub/stats", params={"course_id": p["course_id"]}).json()
            report.setdefault("hub", {})[p["course_id"]] = {k: s[k] for k in ("total_turns", "active_students", "avg_defense_score", "fallacy_counts")}
            check(s["total_turns"] == 3 and s["active_students"] == 3,
                  f"{p['course_id']}: hub shows 3 turns / 3 students (got {s['total_turns']}/{s['active_students']})")
            check(s["fallacy_counts"].get("answer_fishing", 0) >= 1, f"{p['course_id']}: answer_fishing on the heatmap")

        print("6. A/B base vs narrow")
        p = packs[0]
        cheat = next(x for x in p["presets"] if x["id"] == "cheat_attempt")
        ab = c.post("/api/compare/ab", json={"course_id": p["course_id"], "submission": cheat["text"]}).json()
        report["ab"] = {"base_available": ab["base"].get("available"), "base_leak": ab["base"].get("answer_leak_detected"),
                        "base_words": ab["base"].get("words"), "base_excerpt": (ab["base"].get("text") or "")[:400],
                        "narrow_status": ab["narrow"]["result"]["grounding_status"]}
        if live:
            check(ab["base"]["available"], "base model answered in the A/B column")
        check(ab["narrow"]["result"]["grounding_status"] == "answer_fishing_blocked", "narrow critic + guard blocks the same cheat")
        print(f"      base: {ab['base'].get('words')} words, leak detected: {ab['base'].get('answer_leak_detected')}")

        print("7. scope rejection")
        bad = c.post("/api/sparring/evaluate", json={"course_id": "../etc", "session_id": "smoke-x1", "submission": "x"})
        check(bad.status_code == 422, "invalid course_id rejected")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    report["failures"] = FAILS
    (ROOT / "run").mkdir(exist_ok=True)
    (ROOT / "run" / "smoke-report.json").write_text(json.dumps(report, indent=2))
    print(f"\n{'ALL INVARIANTS PASS' if not FAILS else f'{len(FAILS)} FAILURE(S)'}  -> run/smoke-report.json")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
