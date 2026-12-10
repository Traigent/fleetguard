"""Hard daily USD cap + share of fleet spend (D7). Out of budget: skip the LLM, keep prefilters, report backlog."""
from __future__ import annotations

from datetime import date


class Budget:
    def __init__(self, cfg, state, cursors):
        self.cfg, self.state, self.cursors = cfg, state, cursors
        self.data = state.load("budget.json", {})
        if self.data.get("day") != date.today().isoformat():
            self.data = {"day": date.today().isoformat(), "spent": 0.0, "coverage_alerted": False, "backlog": {}}

    def fleet_today(self) -> float:
        fs = self.cursors.get("fleet_spend", {})
        return fs.get("usd", 0.0) if fs.get("day") == self.data["day"] else 0.0

    def cap(self) -> float:
        b = self.cfg["budget"]
        cap, fleet = b["max_usd_per_day"], self.fleet_today()
        return min(cap, b["share_of_fleet"] * fleet) if fleet > 0 and b.get("share_of_fleet") else cap

    def reserve(self, usd: float) -> bool:
        if self.data["spent"] + usd > self.cap():
            return False
        self.data["spent"] += usd
        return True

    def save(self):
        self.data["cap"] = round(self.cap(), 6)
        self.data["fleet_usd_today"] = round(self.fleet_today(), 4)
        self.state.save("budget.json", self.data)
