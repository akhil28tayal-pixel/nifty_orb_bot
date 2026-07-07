"""
Option pricing utilities.

Two modes:
1. SYNTHETIC mode -- Black-Scholes premiums generated from the simulated
   (or real) underlying path, with time-to-expiry shrinking bar by bar so
   intraday theta decay is captured. Used for sanity-check runs before
   you buy real options-chain data.
2. REAL mode -- when a historical options-chain CSV is supplied, the
   engine reads actual premiums instead (see data.py loaders).

Black-Scholes is a rough approximation for weekly index options
(no smile, European-style is fine for Nifty which is European), but it
is good enough to shake out the STRATEGY logic and cost sensitivity.
Final validation must use real chain data.
"""

import math
from scipy.stats import norm


def bs_price(spot: float, strike: float, t_years: float, iv: float,
             r: float, opt_type: str) -> float:
    """Black-Scholes European option price. opt_type: 'CE' or 'PE'."""
    if t_years <= 0:
        intrinsic = (spot - strike) if opt_type == "CE" else (strike - spot)
        return max(intrinsic, 0.0)
    sq = iv * math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (r + 0.5 * iv * iv) * t_years) / sq
    d2 = d1 - sq
    if opt_type == "CE":
        return spot * norm.cdf(d1) - strike * math.exp(-r * t_years) * norm.cdf(d2)
    return strike * math.exp(-r * t_years) * norm.cdf(-d2) - spot * norm.cdf(-d1)


def nearest_strike(spot: float, step: int, offset_steps: int, opt_type: str) -> float:
    """
    ATM strike rounded to `step`, pushed `offset_steps` OTM.
    OTM for a call = higher strike; for a put = lower strike.
    """
    atm = round(spot / step) * step
    if opt_type == "CE":
        return atm + offset_steps * step
    return atm - offset_steps * step


def time_to_expiry_years(bars_left_today: int, days_to_expiry: int,
                         bars_per_day: int) -> float:
    """
    Crude trading-time clock: expiry measured in trading days,
    intra-day fraction from remaining bars. 252 trading days/year.
    """
    frac_today = bars_left_today / bars_per_day
    return max((days_to_expiry + frac_today) / 252.0, 1e-6)
