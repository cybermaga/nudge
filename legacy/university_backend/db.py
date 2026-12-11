"""SQLite storage for sparring turns, strictly scoped by course_id and scope_key = course_id:session_id.

Every read and write goes through a function that validates course_id and session_id first and
filters by them in SQL with bound parameters; no function accepts free-form SQL. The raw student
submission is never stored: only its length and a SHA-256 prefix, so the teacher feed stays anonymous.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

from .pack_loader import validate_course_id

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "flightmode.sqlite3"
ACTIVE_WINDOW_S = 15 * 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id        TEXT NOT NULL,
    session_id       TEXT NOT NULL,
    scope_key        TEXT NOT NULL,
    created_at       REAL NOT NULL,
    submission_len   INTEGER NOT NULL,
    submission_sha   TEXT NOT NULL,
    grounding_status TEXT NOT NULL,
    fallacy_type     TEXT NOT NULL,
    defense_score    INTEGER NOT NULL,
    cited_sources    TEXT NOT NULL,
    guard_actions    TEXT NOT NULL,
    inference_mode   TEXT NOT NULL,
    latency_ms       INTEGER NOT NULL,
    CHECK (scope_key = course_id || ':' || session_id)
);
CREATE INDEX IF NOT EXISTS idx_turns_course ON turns(course_id, created_at);
CREATE INDEX IF NOT EXISTS idx_turns_scope ON turns(scope_key, created_at);
"""


class ScopeError(ValueError):
    pass


def validate_session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id):
        raise ScopeError("invalid session_id: must match ^[A-Za-z0-9_-]{6,64}$")
    return session_id


def scope_key(course_id: str, session_id: str) -> str:
    try:
        validate_course_id(course_id)
    except ValueError as exc:
        raise ScopeError(str(exc)) from None
    validate_session_id(session_id)
    return f"{course_id}:{session_id}"


def anon_label(course_id: str, session_id: str) -> str:
    digest = hashlib.sha256(scope_key(course_id, session_id).encode()).hexdigest()[:4]
    return f"Student {digest.upper()}"


class TurnStore:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path or os.environ.get("FLIGHTMODE_DB") or DEFAULT_DB)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def record_turn(self, course_id: str, session_id: str, submission: str, result: dict,
                    guard_actions: list[str], inference_mode: str, latency_ms: int,
                    now: float | None = None) -> int:
        key = scope_key(course_id, session_id)
        sha = hashlib.sha256((submission or "").encode()).hexdigest()[:16]
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO turns (course_id, session_id, scope_key, created_at, submission_len,"
                " submission_sha, grounding_status, fallacy_type, defense_score, cited_sources,"
                " guard_actions, inference_mode, latency_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (course_id, session_id, key, now if now is not None else time.time(), len(submission or ""),
                 sha, result["grounding_status"], result["fallacy_type"], int(result["defense_score"]),
                 json.dumps(result["cited_sources"]), json.dumps(guard_actions), inference_mode,
                 int(latency_ms)),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def session_history(self, course_id: str, session_id: str, limit: int = 20) -> list[dict]:
        key = scope_key(course_id, session_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT created_at, grounding_status, fallacy_type, defense_score, cited_sources"
                " FROM turns WHERE course_id = ? AND scope_key = ? ORDER BY id DESC LIMIT ?",
                (course_id, key, max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r, cited_sources=json.loads(r["cited_sources"])) for r in rows]

    def class_stats(self, course_id: str, now: float | None = None) -> dict:
        try:
            validate_course_id(course_id)
        except ValueError as exc:
            raise ScopeError(str(exc)) from None
        now = now if now is not None else time.time()
        with self._lock:
            agg = self._conn.execute(
                "SELECT COUNT(*) AS turns, AVG(defense_score) AS avg_score,"
                " COUNT(DISTINCT CASE WHEN created_at >= ? THEN session_id END) AS active"
                " FROM turns WHERE course_id = ?",
                (now - ACTIVE_WINDOW_S, course_id),
            ).fetchone()
            fallacies = self._conn.execute(
                "SELECT fallacy_type, COUNT(*) AS n FROM turns WHERE course_id = ?"
                " GROUP BY fallacy_type ORDER BY n DESC",
                (course_id,),
            ).fetchall()
            statuses = self._conn.execute(
                "SELECT grounding_status, COUNT(*) AS n FROM turns WHERE course_id = ?"
                " GROUP BY grounding_status",
                (course_id,),
            ).fetchall()
            recent = self._conn.execute(
                "SELECT session_id, created_at, grounding_status, fallacy_type, defense_score,"
                " inference_mode, latency_ms FROM turns WHERE course_id = ? ORDER BY id DESC LIMIT 12",
                (course_id,),
            ).fetchall()
        return {
            "course_id": course_id,
            "total_turns": int(agg["turns"] or 0),
            "active_students": int(agg["active"] or 0),
            "avg_defense_score": round(float(agg["avg_score"]), 1) if agg["avg_score"] is not None else None,
            "fallacy_counts": {r["fallacy_type"]: int(r["n"]) for r in fallacies},
            "status_counts": {r["grounding_status"]: int(r["n"]) for r in statuses},
            "recent": [
                {
                    "student": anon_label(course_id, r["session_id"]),
                    "created_at": r["created_at"],
                    "grounding_status": r["grounding_status"],
                    "fallacy_type": r["fallacy_type"],
                    "defense_score": r["defense_score"],
                    "inference_mode": r["inference_mode"],
                    "latency_ms": r["latency_ms"],
                }
                for r in recent
            ],
        }
