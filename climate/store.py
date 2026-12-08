"""History in one SQLite file: sensor readings, humidifier switches, and the chosen mode."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from . import config, psychro
from .sensors import Reading

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
  sensor INTEGER NOT NULL, at REAL NOT NULL, humidity REAL NOT NULL, temperature REAL NOT NULL,
  battery INTEGER, raw_humidity INTEGER, PRIMARY KEY (sensor, at)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS switches (at REAL PRIMARY KEY, power INTEGER NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# range name: (how far back, seconds per point on the chart)
RANGES = {"24h": (24 * 3600, 900), "7d": (7 * 86400, 3600), "30d": (30 * 86400, 4 * 3600)}


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()   # the API thread reads while the service loop writes
        with self._lock, self._db:
            self._db.executescript(SCHEMA)
            if str(path) != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")   # few, small writes: kind to the SD card

    def add(self, r: Reading) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO readings VALUES (?,?,?,?,?,?)",
                             (r.sensor, r.at, r.humidity, r.temperature, r.battery, r.raw_humidity))

    def latest(self, sensor: int) -> Reading | None:
        with self._lock:
            row = self._db.execute("SELECT sensor, at, humidity, temperature, battery, raw_humidity FROM readings "
                                   "WHERE sensor=? ORDER BY at DESC LIMIT 1", (sensor,)).fetchone()
        return Reading(*row) if row else None

    @staticmethod
    def window(now: float, range_name: str) -> dict:
        """Where a chart range starts and how many seconds each of its points covers."""
        span, step = RANGES[range_name]
        return {"start": (now - span) // step * step + step, "step": step}

    def history(self, sensor: int, now: float, range_name: str) -> dict:
        """Per chart point (None where there are no readings): average humidity and temperature, and the
        absolute humidity and dew point of that average. Also the humidity's low / average / high.
        The derived values are calculated here, on demand: only the measurements are stored."""
        start, step = self.window(now, range_name).values()
        with self._lock:
            rows = self._db.execute(
                # The sensors report tenths of a degree. Summing whole tenths keeps the average exact, so a
                # value like 20.35 rounds the same way on every machine. SQLite's AVG differs in the last bit.
                "SELECT CAST((at - ?) / ? AS INTEGER) AS slot, AVG(humidity), "
                "SUM(CAST(ROUND(temperature * 10) AS INTEGER)), COUNT(*) FROM readings "
                "WHERE sensor=? AND at>=? AND at<=? GROUP BY slot", (start, step, sensor, start, now)).fetchall()
            low, avg, high = self._db.execute(
                "SELECT MIN(humidity), AVG(humidity), MAX(humidity) FROM readings WHERE sensor=? AND at>=? AND at<=?",
                (sensor, start, now)).fetchone()
        count = int((now - start) // step + 1)
        points, temperature, absolute, dew = ([None] * count for _ in range(4))
        for slot, humidity, tenths, readings in rows:
            if 0 <= slot < count:
                degrees = tenths / (readings * 10)
                points[slot], temperature[slot] = round(humidity, 1), round(degrees, 1)
                absolute[slot], dew[slot] = psychro.derived(degrees, humidity)
        stats = None if low is None else {"low": round(low), "avg": round(avg), "high": round(high)}
        return {"start": start, "step": step, "points": points, "stats": stats,
                "temperature": temperature, "absolute_humidity": absolute, "dew_point": dew}

    def add_switch(self, at: float, power: bool, reason: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO switches VALUES (?,?,?)", (at, int(power), reason))

    def switches(self, since: float) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT at, power, reason FROM switches WHERE at>=? ORDER BY at", (since,)).fetchall()
        return [{"at": at, "power": bool(power), "reason": reason} for at, power, reason in rows]

    def last_switch(self) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT at, power, reason FROM switches ORDER BY at DESC LIMIT 1").fetchone()
        return {"at": row[0], "power": bool(row[1]), "reason": row[2]} if row else None

    def get(self, key: str, default: str) -> str:
        with self._lock:
            row = self._db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set(self, key: str, value: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def prune(self, now: float) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM readings WHERE at<?", (now - config.KEEP_DAYS * 86400,))
            self._db.execute("DELETE FROM switches WHERE at<?", (now - config.KEEP_DAYS * 86400,))
