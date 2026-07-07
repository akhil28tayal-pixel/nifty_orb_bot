"""
Performance reporting: the numbers that actually decide go / no-go.

Includes a cost-sensitivity sweep -- the single most important test for
an intraday strategy. If net PnL flips negative at 2x assumed slippage,
the edge is not real enough to trade.
"""

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def summarize(trades: pd.DataFrame, equity: pd.Series, capital: float) -> dict:
    if trades.empty:
        return {"error": "no trades generated"}
    wins = trades[trades.net_pnl > 0]
    losses = trades[trades.net_pnl <= 0]

    eq = equity.ffill()
    peak = eq.cummax()
    dd = (eq - peak)
    dd_pct = (dd / peak * 100).min()

    # longest losing streak
    streak = best = 0
    for p in trades.net_pnl:
        streak = streak + 1 if p <= 0 else 0
        best = max(best, streak)

    gross_win = wins.net_pnl.sum()
    gross_loss = abs(losses.net_pnl.sum())

    return {
        "trades": len(trades),
        "win_rate_pct": round(100 * len(wins) / len(trades), 1),
        "avg_win": round(wins.net_pnl.mean(), 0) if len(wins) else 0,
        "avg_loss": round(losses.net_pnl.mean(), 0) if len(losses) else 0,
        "payoff_ratio": round(abs(wins.net_pnl.mean() / losses.net_pnl.mean()), 2)
                        if len(wins) and len(losses) else np.nan,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else np.inf,
        "net_pnl": round(trades.net_pnl.sum(), 0),
        "total_costs": round(trades.costs.sum(), 0),
        "costs_pct_of_gross_wins": round(100 * trades.costs.sum() / gross_win, 1)
                                   if gross_win else np.nan,
        "return_on_capital_pct": round(100 * trades.net_pnl.sum() / capital, 1),
        "max_drawdown_pct": round(dd_pct, 1),
        "max_losing_streak": best,
        "exit_reasons": trades.exit_reason.value_counts().to_dict(),
    }


def cost_sensitivity(run_fn, slippage_ticks_list=(0, 1, 2, 3, 4, 6)) -> pd.DataFrame:
    """Re-run the backtest across slippage assumptions."""
    rows = []
    for ticks in slippage_ticks_list:
        trades, _ = run_fn(slippage_ticks=ticks)
        rows.append({
            "slippage_ticks": ticks,
            "net_pnl": round(trades.net_pnl.sum(), 0) if not trades.empty else 0,
            "trades": len(trades),
        })
    return pd.DataFrame(rows)


def plot_results(trades: pd.DataFrame, equity: pd.Series, path: str):
    fig, axes = plt.subplots(2, 2, figsize=(13, 8))
    eq = equity.ffill()

    axes[0, 0].plot(eq.index, eq.values, lw=1.2)
    axes[0, 0].set_title("Equity curve")
    axes[0, 0].grid(alpha=0.3)

    dd = eq - eq.cummax()
    axes[0, 1].fill_between(dd.index, dd.values, 0, color="crimson", alpha=0.5)
    axes[0, 1].set_title("Drawdown (INR)")
    axes[0, 1].grid(alpha=0.3)

    axes[1, 0].hist(trades.net_pnl, bins=40, color="steelblue", edgecolor="k")
    axes[1, 0].axvline(0, color="k", lw=1)
    axes[1, 0].set_title("Per-trade net PnL distribution")

    reasons = trades.exit_reason.value_counts()
    axes[1, 1].bar(reasons.index, reasons.values, color="darkseagreen", edgecolor="k")
    axes[1, 1].set_title("Exit reasons")
    axes[1, 1].tick_params(axis="x", rotation=20)

    plt.tight_layout()
    plt.savefig(path, dpi=110)
    plt.close(fig)
