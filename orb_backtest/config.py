"""
Central configuration for the Nifty ORB long-options backtest.

Every tunable lives here so strategy logic stays clean and every
assumption is explicit and auditable. All costs/charges are
PARAMETERS, not facts -- verify current rates with your broker
before trusting net-PnL numbers.
"""

from dataclasses import dataclass, field
from datetime import time


@dataclass
class StrategyConfig:
    # --- Opening range definition ---
    market_open: time = time(9, 15)          # NSE equity derivatives open (IST)
    orb_end: time = time(9, 45)              # end of opening range (30 min)
    last_entry: time = time(14, 0)           # no fresh entries after this
    square_off: time = time(15, 15)          # hard flat time (close is 15:30)

    # --- Entry rules ---
    breakout_buffer_atr: float = 0.05        # buffer = 0.05 * ATR beyond range edge
    atr_period: int = 14                     # ATR on daily bars
    max_range_atr: float = 1.0               # skip day if OR width > 1.0 * daily ATR
    one_trade_per_day: bool = True

    # --- Option leg selection ---
    strike_step: int = 50                    # Nifty strike interval
    moneyness_offset_steps: int = 0          # 0 = ATM, 1 = one step OTM, etc.

    # --- Exit rules (on option premium / underlying) ---
    premium_stop_pct: float = 0.45           # exit if premium falls 45% from entry
    trail_trigger_atr: float = 1.0           # start trailing after 1.0 ATR move (underlying)
    trail_dist_atr: float = 1.5              # trail stop 1.5 * intraday ATR behind peak
    intraday_atr_period: int = 14            # ATR on 5-min bars for trailing

    # --- Regime filters ---
    skip_expiry_day: bool = False            # toggle: test both ways
    max_gap_pct: float = 1.5                 # skip day if |open gap| > 1.5%
    skip_dates: tuple = ()                   # event dates to exclude (budget, elections...)

    # --- Risk / sizing ---
    capital: float = 500_000.0               # starting capital (INR)
    risk_per_trade_pct: float = 1.0          # % of capital risked per trade
    lot_size: int = 75                       # VERIFY: Nifty lot size changes periodically
    max_lots: int = 10
    daily_loss_stop_pct: float = 2.5         # kill switch: stop trading for the day


@dataclass
class CostConfig:
    """
    Indian option-BUYING cost model (per order / per leg).
    Defaults approximate a discount broker as of early 2026.
    >>> VERIFY every number with your broker before go-live. <<<
    """
    brokerage_per_order: float = 20.0        # flat per executed order
    stt_sell_pct: float = 0.100              # % of premium, SELL side only (options)
    exchange_txn_pct: float = 0.03503        # NSE options, % of premium, both sides
    sebi_fee_pct: float = 0.0001             # ~Rs 10 / crore, % of premium
    gst_pct: float = 18.0                    # on (brokerage + txn + sebi fees)
    stamp_duty_buy_pct: float = 0.003        # % of premium, BUY side only
    slippage_ticks: float = 2.0              # assumed slippage per fill (ticks)
    tick_size: float = 0.05                  # option tick


@dataclass
class SyntheticDataConfig:
    """Parameters for the synthetic-data sanity-check mode."""
    n_days: int = 500
    start_price: float = 22_000.0
    daily_vol: float = 0.011                 # ~17.5% annualised
    trend_prob: float = 0.30                 # fraction of days with intraday drift
    trend_strength: float = 0.008            # drift magnitude on trend days
    iv_base: float = 0.14                    # base implied vol for pricing
    iv_spread: float = 0.05                  # random IV variation
    risk_free: float = 0.065
    seed: int = 42


@dataclass
class BacktestConfig:
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    costs: CostConfig = field(default_factory=CostConfig)
    synth: SyntheticDataConfig = field(default_factory=SyntheticDataConfig)
    bar_minutes: int = 5                     # resolution of the intraday loop
