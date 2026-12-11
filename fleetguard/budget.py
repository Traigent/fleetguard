"""Hard cap on ESTIMATED spend (D7): daily USD cap + share of fleet spend. Out of budget: skip the LLM, keep
prefilters, report backlog. Reservations are serialised across processes with an flock; actual usage reconciles
when the backend reports it."""
from __future__ import annotations

import fcntl
from contextlib import contextmanager
from datetime import date


class Budget:
    def __init__(self, cfg, state, cursors):
        self.cfg, self.state, self.cursors = cfg, state, cursors
        self.data = state.load("budget.json", {})
        self.roll()

    def roll(self):
        """New day (also while `run` keeps going): reset spend, coverage-alert state and backlog."""
        if self.data.get("day") != date.today().isoformat():
            self.data = {"day": date.today().isoformat(), "spent": 0.0, "coverage_alerted": False, "backlog": {}}

    @contextmanager
    def _lock(self):
        with open(self.state.path("budget.lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                self.roll()
                disk = self.state.load("budget.json", {})
                if disk.get("day") == self.data["day"]:
                    self.data["spent"] = disk.get("spent", 0.0)
                    self.data["coverage_alerted"] = self.data["coverage_alerted"] or disk.get("coverage_alerted", False)
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def fleet_today(self) -> float:
        fs = self.cursors.get("fleet_spend", {})
        return fs.get("usd", 0.0) if fs.get("day") == self.data["day"] else 0.0

    def cap(self) -> float:
        b = self.cfg["budget"]
        cap, fleet = b["max_usd_per_day"], self.fleet_today()
        if fleet > 0 and b.get("share_of_fleet"):  # floor: a small fleet's first turn must not starve the sidecars
            return min(cap, max(b["share_of_fleet"] * fleet, 0.1 * cap))
        return cap

    def reserve(self, usd: float) -> bool:
        with self._lock():
            if self.data["spent"] + usd > self.cap():
                return False
            self.data["spent"] += usd
            self._write()
            return True

    def refund(self, estimated: float):
        """Give back a reservation whose model call failed."""
        with self._lock():
            self.data["spent"] = max(0.0, self.data["spent"] - estimated)
            self._write()

    def reconcile(self, estimated: float, actual):
        """Replace an estimate by the backend's reported usage, when there is one."""
        if actual is None:
            return
        with self._lock():
            self.data["spent"] = max(0.0, self.data["spent"] + actual - estimated)
            self._write()

    def _write(self):
        self.data["cap"] = round(self.cap(), 6)
        self.data["fleet_usd_today"] = round(self.fleet_today(), 4)
        self.state.save("budget.json", self.data)

    def save(self):
        with self._lock():
            self._write()
