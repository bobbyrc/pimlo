"""Tracks dollars spent on remote models per UTC day and per run, in one small JSON file under the data dir.

The bot adds each turn's cost here and pauses the run when today's total reaches the daily cap.
"""
import json
import math
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_CAP_USD = 10.0
MAX_CAP_USD = 10000.0


def _number(value) -> float | None:
    """The value as a float when it is a finite int or float (bools excluded), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except OverflowError:  # a huge JSON integer
        return None
    return f if math.isfinite(f) else None


def _valid_cap(value) -> float | None:
    n = _number(value)
    return n if n is not None and 0 <= n <= MAX_CAP_USD else None


def _totals(value) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    totals: dict[str, float] = {}
    for key, raw in value.items():
        n = _number(raw)
        if isinstance(key, str) and n is not None:
            totals[key] = n
    return totals


class Spend:
    def __init__(self, path: Path, run_id: str, now: Callable[[], float] = time.time):
        self.path = Path(path)
        self.run_id = run_id
        self._now = now
        self._lock = threading.Lock()
        self._cap = DEFAULT_CAP_USD
        self._days: dict[str, float] = {}
        self._runs: dict[str, float] = {}
        self._load()

    def _load(self) -> None:
        """Read the file once; a missing, unreadable or malformed file leaves the defaults in place."""
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        cap = _valid_cap(data.get("cap_usd"))
        if cap is not None:
            self._cap = cap
        self._days = _totals(data.get("days"))
        self._runs = _totals(data.get("runs"))

    def _day(self) -> str:
        return datetime.fromtimestamp(self._now(), timezone.utc).date().isoformat()

    def _save(self) -> None:
        """Write the whole state atomically; the caller holds the lock."""
        state = {"cap_usd": self._cap, "days": self._days, "runs": self._runs}
        tmp = Path(str(self.path) + ".tmp")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(state))
        os.replace(tmp, self.path)

    def add(self, usd: float) -> str | None:
        """Add a cost to today and to this run. Returns an error string if the file cannot be written."""
        amount = _number(usd)
        if amount is None or amount <= 0:
            return None
        with self._lock:
            day = self._day()
            self._days[day] = self._days.get(day, 0.0) + amount
            self._runs[self.run_id] = self._runs.get(self.run_id, 0.0) + amount
            try:
                self._save()
            except OSError as e:
                return f"{type(e).__name__}: {e}"
        return None

    def today(self) -> float:
        with self._lock:
            return self._days.get(self._day(), 0.0)

    def run_total(self) -> float:
        with self._lock:
            return self._runs.get(self.run_id, 0.0)

    def cap(self) -> float:
        with self._lock:
            return self._cap

    def set_cap(self, usd) -> None:
        cap = _valid_cap(usd)
        if cap is None:
            raise ValueError(f"daily cap must be a number from 0 to {MAX_CAP_USD:g} USD, not {usd!r}")
        with self._lock:
            old = self._cap
            self._cap = cap
            try:
                self._save()
            except OSError:
                self._cap = old
                raise

    def over_cap(self) -> bool:
        return self.today() >= self.cap()

    def snapshot(self) -> dict:
        with self._lock:
            day = self._day()
            return {"day": day,
                    "today_usd": round(self._days.get(day, 0.0), 6),
                    "run_usd": round(self._runs.get(self.run_id, 0.0), 6),
                    "cap_usd": round(self._cap, 6)}
