"""
Watchdog -- run as a SEPARATE process from the bot:

    python -m live.watchdog

Every 30s it checks the bot's heartbeat file. If the heartbeat is
stale (> 120s) AND the persisted state says a position is open, it
connects to Kite independently and squares off at market, then writes
a HALT file so a zombie bot that comes back does not re-enter.

This is the "hands-off insurance" for a long-options bot: worst case
was already capped at premium paid, but the watchdog stops a dead bot
from riding a winner into a loser all afternoon.
"""

import json
import logging
import os
import sys
import time

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s watchdog %(levelname)s %(message)s")
log = logging.getLogger("watchdog")

HEARTBEAT = "heartbeat.txt"
STATE = "run_state.json"
STALE_SECONDS = 120
CHECK_EVERY = 30


def state():
    if not os.path.exists(STATE):
        return None
    with open(STATE) as f:
        return json.load(f)


def heartbeat_age() -> float:
    if not os.path.exists(HEARTBEAT):
        return float("inf")
    with open(HEARTBEAT) as f:
        return time.time() - float(f.read().strip())


def square_off(st: dict, api_key: str):
    from live.broker import KiteBroker
    b = KiteBroker(api_key)
    qty = b.positions_qty(st["symbol"])
    if qty > 0:
        log.error("Force-exiting %s x%d", st["symbol"], qty)
        b.place_order(st["symbol"], "sell", qty)
    else:
        log.info("Broker shows no open qty for %s; nothing to do.", st["symbol"])
    with open("HALT", "w") as f:
        f.write("watchdog square-off at %s" % time.ctime())


def main():
    api_key = os.environ.get("KITE_API_KEY")
    if not api_key:
        sys.exit("Set KITE_API_KEY env var for the watchdog.")
    log.info("Watchdog armed (stale threshold %ds).", STALE_SECONDS)
    while True:
        st = state()
        age = heartbeat_age()
        if st and st.get("in_position") and age > STALE_SECONDS:
            log.error("Heartbeat stale %.0fs with open position!", age)
            try:
                square_off(st, api_key)
            except Exception as e:
                log.exception("Square-off failed: %s -- will retry.", e)
        time.sleep(CHECK_EVERY)


if __name__ == "__main__":
    main()
