"""
Risk management + crash-safe state.

RiskManager enforces, independently of strategy logic:
  - position sizing from risk % and premium stop distance
  - max lots cap
  - one trade per day
  - daily loss kill switch
  - order-rate guard (hard ceiling well below SEBI's 10 orders/sec)
  - manual halt: create a file named HALT in the run directory and the
    bot squares off and stops entering.

DayState persists to JSON after every mutation, so a crashed-and-
restarted bot knows it already has a position / already traded today.
"""

from __future__ import annotations
import dataclasses
import json
import os
import time
import logging

log = logging.getLogger("risk")


@dataclasses.dataclass
class DayState:
    date: str = ""
    traded_today: bool = False
    in_position: bool = False
    symbol: str = ""
    direction: str = ""
    qty: int = 0
    entry_prem: float = 0.0
    entry_spot: float = 0.0
    peak_spot: float = 0.0
    trough_spot: float = 0.0
    trailing: bool = False
    realized_pnl: float = 0.0
    halted: bool = False

    PATH = "run_state.json"

    def save(self):
        with open(self.PATH, "w") as f:
            json.dump(dataclasses.asdict(self), f, indent=2)

    @classmethod
    def load_for(cls, date_str: str) -> "DayState":
        if os.path.exists(cls.PATH):
            with open(cls.PATH) as f:
                d = json.load(f)
            if d.get("date") == date_str:
                log.info("Restored state for %s: %s", date_str, d)
                st = cls(**d)
                return st
        st = cls(date=date_str)
        st.save()
        return st


class RiskManager:
    def __init__(self, cfg, capital: float):
        self.s = cfg
        self.capital = capital
        self._order_times: list[float] = []

    def lots(self, entry_prem: float) -> int:
        risk_rupees = self.capital * self.s.risk_per_trade_pct / 100.0
        per_lot = entry_prem * self.s.premium_stop_pct * self.s.lot_size
        if per_lot <= 0:
            return 0
        return max(0, min(int(risk_rupees // per_lot), self.s.max_lots))

    def daily_loss_breached(self, state: DayState) -> bool:
        limit = -self.capital * self.s.daily_loss_stop_pct / 100.0
        return state.realized_pnl <= limit

    def manual_halt(self) -> bool:
        return os.path.exists("HALT")

    def allow_order(self) -> bool:
        """Hard rate guard: max 2 orders in any rolling second."""
        now = time.time()
        self._order_times = [t for t in self._order_times if now - t < 1.0]
        if len(self._order_times) >= 2:
            log.error("Order rate guard tripped -- refusing order")
            return False
        self._order_times.append(now)
        return True
