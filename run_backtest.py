"""
Run the Nifty ORB long-options backtest.

USAGE
-----
Synthetic sanity check (no data needed):
    python run_backtest.py

Real spot data (options premiums synthesized via Black-Scholes):
    python run_backtest.py --spot data/nifty_1min.csv

Real spot + real options chain (final validation mode):
    python run_backtest.py --spot data/nifty_1min.csv --chain data/nifty_chain.csv

CSV formats are documented in orb_backtest/data.py.
"""

import argparse
import copy
import json

from orb_backtest.config import BacktestConfig
from orb_backtest.data import generate_synthetic_days, load_spot_csv, load_chain_csv
from orb_backtest.engine import ORBBacktester
from orb_backtest.report import summarize, cost_sensitivity, plot_results


def build_and_run(cfg: BacktestConfig, spot, chain=None):
    bt = ORBBacktester(cfg, spot, chain)
    trades = bt.run()
    return trades, bt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spot", help="path to real intraday spot CSV")
    ap.add_argument("--chain", help="path to real options chain CSV")
    ap.add_argument("--plot", default="results/backtest_report.png")
    args = ap.parse_args()

    cfg = BacktestConfig()

    if args.spot:
        spot = load_spot_csv(args.spot, cfg.bar_minutes)
        mode = "REAL SPOT" + (" + REAL CHAIN" if args.chain else " (BS premiums)")
    else:
        spot = generate_synthetic_days(cfg.synth, cfg.bar_minutes)
        mode = "SYNTHETIC (sanity check only -- results are NOT evidence of edge)"
    chain = load_chain_csv(args.chain) if args.chain else None

    print(f"Mode: {mode}")
    print(f"Bars: {len(spot):,}  |  Days: {spot.index.normalize().nunique()}")

    trades, bt = build_and_run(cfg, spot, chain)
    stats = summarize(trades, bt.equity, cfg.strategy.capital)

    print("\n=== SUMMARY " + "=" * 46)
    for k, v in stats.items():
        print(f"{k:>28}: {v}")
    print(f"{'skipped days':>28}: {bt.skipped}")

    # cost sensitivity sweep
    def rerun(slippage_ticks):
        c2 = copy.deepcopy(cfg)
        c2.costs.slippage_ticks = slippage_ticks
        t, b = build_and_run(c2, spot, chain)
        return t, b
    print("\n=== COST SENSITIVITY (slippage ticks -> net PnL) " + "=" * 9)
    sens = cost_sensitivity(rerun)
    print(sens.to_string(index=False))

    if not trades.empty:
        trades.to_csv("results/trades.csv", index=False)
        plot_results(trades, bt.equity, args.plot)
        with open("results/summary.json", "w") as f:
            json.dump({"stats": stats,
                       "cost_sensitivity": sens.to_dict("records"),
                       "skipped": bt.skipped}, f, indent=2, default=str)
        print(f"\nSaved: results/trades.csv, results/summary.json, {args.plot}")


if __name__ == "__main__":
    main()
