"""
Data layer.

SYNTHETIC MODE (default)
    generate_synthetic_days() builds a realistic-ish Nifty 5-min series:
    a mix of trending and mean-reverting days, overnight gaps, U-shaped
    intraday volatility, and a daily IV level for option pricing.
    Purpose: verify the machinery end-to-end. Synthetic results say
    NOTHING about real edge -- they exist to prove the code works and
    to expose cost sensitivity.

REAL MODE
    load_spot_csv() reads real Nifty intraday bars.
    Expected columns: datetime, open, high, low, close  (volume optional)
    Any bar interval works; the engine resamples to cfg.bar_minutes.

    load_chain_csv() (optional) reads a historical options chain:
    Expected columns: datetime, expiry, strike, opt_type, ltp
    If supplied, real premiums replace Black-Scholes.

Vendors for real data: GlobalDataFeeds, TrueData, iCharts, or your
broker's historical API (Kite Connect historical, etc.).
"""

from datetime import datetime, timedelta, time as dtime
import numpy as np
import pandas as pd

from .config import SyntheticDataConfig

SESSION_START = dtime(9, 15)
SESSION_END = dtime(15, 30)


def _session_bars(bar_minutes: int) -> int:
    return (6 * 60 + 15) // bar_minutes  # 375 trading minutes


def generate_synthetic_days(cfg: SyntheticDataConfig, bar_minutes: int = 5) -> pd.DataFrame:
    """
    Returns a DataFrame indexed by datetime with columns
    [open, high, low, close, iv, days_to_expiry].
    Weekly expiry approximated: days_to_expiry cycles 4..0.
    """
    rng = np.random.default_rng(cfg.seed)
    bars = _session_bars(bar_minutes)
    rows = []
    price = cfg.start_price
    day = datetime(2024, 1, 1)

    for d in range(cfg.n_days):
        # advance to next weekday
        day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)

        # overnight gap
        gap = rng.normal(0, cfg.daily_vol * 0.45)
        price *= (1 + gap)

        trending = rng.random() < cfg.trend_prob
        drift_dir = rng.choice([-1, 1])
        bar_vol = cfg.daily_vol / np.sqrt(bars)

        # U-shaped intraday volatility profile
        x = np.linspace(0, 1, bars)
        vol_profile = 0.7 + 0.9 * (np.abs(x - 0.5) * 2) ** 1.5

        iv_today = cfg.iv_base + rng.uniform(-1, 1) * cfg.iv_spread
        dte = 4 - (d % 5)  # crude weekly-expiry cycle

        ts = datetime.combine(day.date(), SESSION_START)
        for b in range(bars):
            drift = (drift_dir * cfg.trend_strength / bars) if trending else 0.0
            # mild mean reversion on non-trend days
            rev = -0.05 * bar_vol if (not trending and rng.random() < 0.5) else 0.0
            ret = drift + rng.normal(rev, bar_vol * vol_profile[b])
            o = price
            c = o * (1 + ret)
            hi = max(o, c) * (1 + abs(rng.normal(0, bar_vol * 0.4)))
            lo = min(o, c) * (1 - abs(rng.normal(0, bar_vol * 0.4)))
            rows.append((ts, o, hi, lo, c, iv_today, dte))
            price = c
            ts += timedelta(minutes=bar_minutes)

    df = pd.DataFrame(rows, columns=["datetime", "open", "high", "low",
                                     "close", "iv", "days_to_expiry"])
    return df.set_index("datetime")


def load_spot_csv(path: str, bar_minutes: int = 5,
                  iv_default: float = 0.14) -> pd.DataFrame:
    """
    Load real Nifty intraday bars and resample to bar_minutes.
    Adds placeholder iv / days_to_expiry columns if absent
    (override iv with real India VIX data for better synthesis,
    or supply a chain CSV to skip synthesis entirely).
    """
    df = pd.read_csv(path, parse_dates=["datetime"]).set_index("datetime").sort_index()
    df = df.between_time(SESSION_START, SESSION_END)
    o = df.resample(f"{bar_minutes}min").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    if "iv" not in o.columns:
        o["iv"] = iv_default
    if "days_to_expiry" not in o.columns:
        # weekly cycle: Thursday expiry approximation -- REPLACE with real calendar
        o["days_to_expiry"] = [(3 - ts.weekday()) % 7 for ts in o.index]
        o.loc[o["days_to_expiry"] > 4, "days_to_expiry"] = 4
    return o


def load_chain_csv(path: str) -> pd.DataFrame:
    """Optional real options-chain premiums."""
    ch = pd.read_csv(path, parse_dates=["datetime", "expiry"])
    ch["opt_type"] = ch["opt_type"].str.upper()
    return ch.set_index(["datetime", "strike", "opt_type"]).sort_index()


def daily_atr(intraday: pd.DataFrame, period: int) -> pd.Series:
    """Daily ATR computed from intraday bars, shifted so day D uses data through D-1."""
    daily = intraday.resample("1D").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    prev_close = daily["close"].shift(1)
    tr = pd.concat([
        daily["high"] - daily["low"],
        (daily["high"] - prev_close).abs(),
        (daily["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean().shift(1)  # no look-ahead
