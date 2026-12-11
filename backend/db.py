"""Live Classroom Radar store. DSGVO privacy by design: the only table holds anonymous counters.

There is deliberately NO column for names, student text or IP addresses. A student device sends only
{worksheet_id, task_id, level, anon_device_id}; the row keeps the highest Nudge Ladder level reached.
Simulated demo students use anon_device_id values starting with "sim-".
"""
from __future__ import annotations

import os
import random
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = Path(os.environ.get("NUDGE_DB", ROOT / "data" / "nudgeai.sqlite3"))
DEVICE_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
WORKSHEET_RE = re.compile(r"^[a-z0-9_-]{2,64}$")
TASK_RE = re.compile(r"^task-[0-9]{1,3}$")
SCHEMA = """
CREATE TABLE IF NOT EXISTS radar_events (
  worksheet_id TEXT NOT NULL,
  task_id TEXT NOT NULL,
  anon_device_id TEXT NOT NULL,
  max_level INTEGER NOT NULL CHECK(max_level IN (1, 2, 3)),
  updated_at TEXT NOT NULL,
  PRIMARY KEY (worksheet_id, task_id, anon_device_id)
)"""
RADAR_COLUMNS = ("worksheet_id", "task_id", "anon_device_id", "max_level", "updated_at")
ALERT_SHARE = 0.4


class RadarError(ValueError):
    pass


class RadarStore:
    def __init__(self, path: Path | str = DEFAULT_DB) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute(SCHEMA)
        self._conn.commit()

    def columns(self) -> list[str]:
        return [r[1] for r in self._conn.execute("PRAGMA table_info(radar_events)")]

    def tables(self) -> list[str]:
        return [r[0] for r in self._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]

    @staticmethod
    def _check(worksheet_id: str, task_id: str, level: int, device: str) -> None:
        if not WORKSHEET_RE.fullmatch(worksheet_id or ""):
            raise RadarError("invalid worksheet_id")
        if not TASK_RE.fullmatch(task_id or ""):
            raise RadarError("invalid task_id")
        if level not in (1, 2, 3) or isinstance(level, bool):
            raise RadarError("level must be 1, 2 or 3")
        if not DEVICE_RE.fullmatch(device or ""):
            raise RadarError("invalid anon_device_id")

    def ping(self, worksheet_id: str, task_id: str, level: int, anon_device_id: str) -> None:
        self._check(worksheet_id, task_id, level, anon_device_id)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT INTO radar_events VALUES (?,?,?,?,?) ON CONFLICT(worksheet_id, task_id, anon_device_id) "
                "DO UPDATE SET max_level = MAX(max_level, excluded.max_level), updated_at = excluded.updated_at",
                (worksheet_id, task_id, anon_device_id, level, now))
            self._conn.commit()

    def reset(self, worksheet_id: str) -> int:
        if not WORKSHEET_RE.fullmatch(worksheet_id or ""):
            raise RadarError("invalid worksheet_id")
        with self._lock:
            n = self._conn.execute("DELETE FROM radar_events WHERE worksheet_id = ?", (worksheet_id,)).rowcount
            self._conn.commit()
        return n

    def simulate(self, worksheet_id: str, task_ids: list[str], class_size: int = 28, seed: int = 7) -> int:
        """Seed a believable class: the third task is the hard one (about half the class stuck)."""
        rng = random.Random(seed)
        shares = [0.25, 0.32, 0.5, 0.36] + [0.3] * 40
        n = 0
        for idx, tid in enumerate(task_ids):
            k = round(class_size * shares[idx])
            for s in rng.sample(range(1, class_size + 1), k):
                lvl = rng.choices([1, 2, 3], weights=[5, 3, 2] if idx != 2 else [3, 4, 4])[0]
                self.ping(worksheet_id, tid, lvl, f"sim-{s:04d}-device")
                n += 1
        return n

    def stats(self, worksheet_id: str, task_ids: list[str], class_size: int = 28) -> dict:
        if not WORKSHEET_RE.fullmatch(worksheet_id or ""):
            raise RadarError("invalid worksheet_id")
        rows = self._conn.execute(
            "SELECT task_id, anon_device_id, max_level FROM radar_events WHERE worksheet_id = ?", (worksheet_id,)).fetchall()
        devices = {r[1] for r in rows}
        simulated = any(d.startswith("sim-") for d in devices)
        size = max(class_size, len(devices))
        tasks = []
        for tid in task_ids:
            mine = [r for r in rows if r[0] == tid]
            lv = {1: 0, 2: 0, 3: 0}
            for r in mine:
                lv[r[2]] += 1
            tasks.append({"task_id": tid, "stuck": len(mine), "l1": lv[1], "l2": lv[2], "l3": lv[3],
                          "share": round(len(mine) / size, 3) if size else 0.0})
        worst = max(tasks, key=lambda t: (t["stuck"], t["l3"]), default=None)
        alert = None
        if worst and size and worst["stuck"] / size >= ALERT_SHARE:
            alert = {"task_id": worst["task_id"], "stuck": worst["stuck"], "class_size": size}
        return {"worksheet_id": worksheet_id, "class_size": size, "active_devices": len(devices),
                "live_devices": len([d for d in devices if not d.startswith("sim-")]),
                "simulated": simulated, "tasks": tasks, "alert": alert}
