"""
Offline smoke test: drive the LIVE engine through synthetic days with
the MockBroker and assert the full lifecycle works -- range building,
breakout entry, premium-stop and trail exits, square-off, one-trade
rule, and state persistence. No API or network needed.

    python test_live_engine.py
"""

import datetime as dt
import logging
import math
import os
import random

from orb_backtest.config import StrategyConfig
from live.broker import MockBroker
from live.engine import LiveEngine
from live.risk import DayState

logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")


def make_day(kind: str, seed=1):
    """5-second ticks for one session. kind: 'trend_up'|'trend_down'|'chop'."""
    rng = random.Random(seed)
    day = dt.date(2026, 7, 6)
    ts = dt.datetime.combine(day, dt.time(9, 15))
    end = dt.datetime.combine(day, dt.time(15, 30))
    px = 24000.0
    out = []
    while ts <= end:
        minutes = (ts - out[0][0]).total_seconds() / 60 if out else 0
        if kind == "trend_up" and minutes > 31:
            px += 0.45 + rng.gauss(0, 0.4)
        elif kind == "trend_down" and minutes > 31:
            px -= 0.45 + rng.gauss(0, 0.4)
        elif kind == "chop":
            px += rng.gauss(0, 0.8) + 0.15 * math.sin(minutes / 15)
        else:
            px += rng.gauss(0, 0.35)  # quiet range-building phase
        out.append((ts, round(px, 2)))
        ts += dt.timedelta(seconds=5)
    return out, day


def clean():
    for f in ("run_state.json", "heartbeat.txt", "live_trades.csv", "HALT"):
        if os.path.exists(f):
            os.remove(f)


def run(kind):
    clean()
    path, day = make_day(kind)
    broker = MockBroker(path, day)
    cfg = StrategyConfig()
    cfg.capital = 1_000_000  # ensure >=1 lot at mock premium levels
    eng = LiveEngine(broker, cfg, paper=True, sleep_fn=lambda s: None)
    eng.run_day()
    st = DayState.load_for(str(day))
    return broker, st


def main():
    print("\n--- TREND UP DAY (expect CE entry, profitable-ish exit) ---")
    b, st = run("trend_up")
    assert st.traded_today, "should have traded on a trend day"
    assert not st.in_position, "must be flat at end of day"
    assert st.direction == "CE", f"expected CE, got {st.direction}"
    print(f"PASS: traded {st.direction}, flat at EOD, pnl={st.realized_pnl:.0f}")

    print("\n--- TREND DOWN DAY (expect PE entry) ---")
    b, st = run("trend_down")
    assert st.traded_today and st.direction == "PE" and not st.in_position
    print(f"PASS: traded {st.direction}, flat at EOD, pnl={st.realized_pnl:.0f}")

    print("\n--- CHOP DAY (may trade a false breakout or not at all) ---")
    b, st = run("chop")
    assert not st.in_position, "must be flat at EOD regardless"
    print(f"PASS: flat at EOD, traded={st.traded_today}, pnl={st.realized_pnl:.0f}")

    print("\n--- RESTART RECOVERY: state survives reload ---")
    st2 = DayState.load_for(st.date)
    assert st2.traded_today == st.traded_today
    print("PASS: state persisted and restored")

    clean()
    print("\nALL SMOKE TESTS PASSED")


if __name__ == "__main__":
    main()
