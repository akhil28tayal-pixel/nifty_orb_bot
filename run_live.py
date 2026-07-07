"""
Run the ORB bot.

    python run_live.py --mode paper        # default: real quotes, fake fills
    python run_live.py --mode live         # real orders -- see interlock below

LIVE-MODE INTERLOCK: real orders are refused unless the environment
variable ORB_LIVE_CONFIRM=YES is also set. This prevents an accidental
--mode live from ever trading.

Run the watchdog in a separate terminal/process whenever live:
    KITE_API_KEY=... python -m live.watchdog

Daily routine:
  1. Fresh Kite access token (download_kite_data.py --login / --request-token)
  2. Start watchdog (live mode only)
  3. Start this script before 09:15 IST
It exits on its own after square-off / session end.
"""

import argparse
import logging
import os
import sys

from orb_backtest.config import StrategyConfig
from live.broker import KiteBroker
from live.engine import LiveEngine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    handlers=[logging.StreamHandler(),
              logging.FileHandler("bot.log")],
)
log = logging.getLogger("main")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["paper", "live"], default="paper")
    ap.add_argument("--poll", type=float, default=5.0, help="seconds between quotes")
    args = ap.parse_args()

    paper = args.mode == "paper"
    if not paper and os.environ.get("ORB_LIVE_CONFIRM") != "YES":
        sys.exit("Refusing live mode: set ORB_LIVE_CONFIRM=YES to confirm "
                 "you intend to place REAL orders.")

    api_key = os.environ.get("KITE_API_KEY")
    if not api_key:
        sys.exit("Set KITE_API_KEY (and ensure .kite_token exists via "
                 "download_kite_data.py --login flow).")

    cfg = StrategyConfig()
    broker = KiteBroker(api_key)
    log.info("Starting ORB bot | mode=%s | capital=%.0f | lot=%d",
             args.mode.upper(), cfg.capital, cfg.lot_size)

    engine = LiveEngine(broker, cfg, paper=paper, poll_seconds=args.poll)
    engine.run_day()


if __name__ == "__main__":
    main()
