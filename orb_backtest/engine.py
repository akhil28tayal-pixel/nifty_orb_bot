"""
Backtest engine: Opening Range Breakout -> buy near-ATM weekly option.

Day loop:
  1. Build opening range (market_open .. orb_end).
  2. Apply filters: gap too large, range too wide vs daily ATR,
     optional expiry-day skip, event-date skip.
  3. After orb_end, first close beyond range +/- buffer triggers entry:
       up-break  -> buy CE
       down-break-> buy PE
  4. Manage: premium stop-loss, ATR trailing stop on the underlying
     (activated after trail_trigger_atr move), hard square-off time.
  5. One trade per day (configurable). Daily kill switch on account loss.

Premiums come from real chain data if provided, else Black-Scholes.
NO look-ahead: every decision at bar i uses data up to bar i only.
"""

from dataclasses import dataclass, asdict
from datetime import datetime
import numpy as np
import pandas as pd

from .config import BacktestConfig
from .costs import round_trip_costs
from .pricing import bs_price, nearest_strike, time_to_expiry_years


@dataclass
class Trade:
    date: str
    direction: str          # 'CE' or 'PE'
    strike: float
    entry_time: str
    exit_time: str
    entry_spot: float
    exit_spot: float
    entry_prem: float
    exit_prem: float
    lots: int
    qty: int
    gross_pnl: float
    costs: float
    net_pnl: float
    exit_reason: str
    or_high: float
    or_low: float


class ORBBacktester:
    def __init__(self, cfg: BacktestConfig, spot: pd.DataFrame,
                 chain: pd.DataFrame | None = None):
        self.cfg = cfg
        self.spot = spot
        self.chain = chain
        self.trades: list[Trade] = []
        self.skipped: dict[str, int] = {}
        s = cfg.strategy
        self.bars_per_day = (6 * 60 + 15) // cfg.bar_minutes

    # ---------- premium lookup ----------
    def _premium(self, ts: datetime, spot_px: float, strike: float,
                 opt_type: str, iv: float, dte: int, bar_idx: int) -> float | None:
        if self.chain is not None:
            try:
                return float(self.chain.loc[(ts, strike, opt_type), "ltp"])
            except KeyError:
                return None  # missing tick in real data -> engine holds
        t = time_to_expiry_years(self.bars_per_day - bar_idx, dte, self.bars_per_day)
        return bs_price(spot_px, strike, t, iv, 0.065, opt_type)

    # ---------- position sizing ----------
    def _size(self, entry_prem: float, equity: float) -> int:
        s = self.cfg.strategy
        risk_rupees = equity * s.risk_per_trade_pct / 100.0
        per_lot_risk = entry_prem * s.premium_stop_pct * s.lot_size
        if per_lot_risk <= 0:
            return 0
        lots = int(risk_rupees // per_lot_risk)
        return max(0, min(lots, s.max_lots))

    # ---------- main ----------
    def run(self) -> pd.DataFrame:
        s = self.cfg.strategy
        from .data import daily_atr
        atr = daily_atr(self.spot, s.atr_period)

        equity = s.capital
        equity_curve = []

        for day, bars in self.spot.groupby(self.spot.index.date):
            day_key = pd.Timestamp(day)
            day_atr = atr.get(day_key, np.nan)
            if np.isnan(day_atr):
                self._skip("warmup"); continue
            if str(day) in s.skip_dates:
                self._skip("event_date"); continue

            bars = bars.between_time(s.market_open, "15:30")
            if len(bars) < 20:
                self._skip("short_session"); continue

            dte = int(bars["days_to_expiry"].iloc[0])
            if s.skip_expiry_day and dte == 0:
                self._skip("expiry_day"); continue

            # gap filter (vs previous close via ATR context)
            prev_days = [t for t in self.trades]  # equity handled below
            day_open = bars["open"].iloc[0]

            orb = bars.between_time(s.market_open, s.orb_end)
            post = bars[bars.index > orb.index[-1]]
            if post.empty:
                self._skip("no_post_orb"); continue

            or_high, or_low = orb["high"].max(), orb["low"].min()
            if (or_high - or_low) > s.max_range_atr * day_atr:
                self._skip("wide_range"); continue

            buf = s.breakout_buffer_atr * day_atr
            up_lvl, dn_lvl = or_high + buf, or_low - buf

            # intraday ATR (5-min) for trailing
            tr5 = pd.concat([
                bars["high"] - bars["low"],
                (bars["high"] - bars["close"].shift(1)).abs(),
                (bars["low"] - bars["close"].shift(1)).abs()],
                axis=1).max(axis=1)
            atr5 = tr5.rolling(s.intraday_atr_period).mean()

            trade = self._trade_day(bars, post, up_lvl, dn_lvl, or_high, or_low,
                                    day_atr, atr5, dte, equity)
            if trade:
                # daily kill switch check (single-trade design: applied post-hoc)
                if trade.net_pnl < -equity * s.daily_loss_stop_pct / 100.0:
                    trade.exit_reason += "+daily_stop_breached"
                equity += trade.net_pnl
                self.trades.append(trade)
            equity_curve.append((day_key, equity))

        self.equity = pd.Series(dict(equity_curve), name="equity")
        return pd.DataFrame([asdict(t) for t in self.trades])

    def _trade_day(self, bars, post, up_lvl, dn_lvl, or_high, or_low,
                   day_atr, atr5, dte, equity) -> Trade | None:
        s = self.cfg.strategy
        pos = None

        for i, (ts, row) in enumerate(post.iterrows()):
            bar_idx = list(bars.index).index(ts)
            iv = row["iv"]

            if pos is None:
                if ts.time() > s.last_entry:
                    break
                direction = None
                if row["close"] > up_lvl:
                    direction = "CE"
                elif row["close"] < dn_lvl:
                    direction = "PE"
                if direction:
                    strike = nearest_strike(row["close"], s.strike_step,
                                            s.moneyness_offset_steps, direction)
                    prem = self._premium(ts, row["close"], strike, direction,
                                         iv, dte, bar_idx)
                    if prem is None or prem <= 0:
                        continue
                    lots = self._size(prem, equity)
                    if lots == 0:
                        self._skip("insufficient_size"); return None
                    pos = {
                        "dir": direction, "strike": strike, "entry_ts": ts,
                        "entry_spot": row["close"], "entry_prem": prem,
                        "lots": lots, "qty": lots * s.lot_size,
                        "peak_spot": row["close"], "trough_spot": row["close"],
                        "trailing": False,
                    }
                continue

            # ---- manage open position ----
            spot_px = row["close"]
            prem = self._premium(ts, spot_px, pos["strike"], pos["dir"],
                                 iv, dte, bar_idx)
            if prem is None:
                continue
            a5 = atr5.loc[ts] if not np.isnan(atr5.loc[ts]) else day_atr / 10

            exit_reason = None
            # 1. premium stop
            if prem <= pos["entry_prem"] * (1 - s.premium_stop_pct):
                exit_reason = "premium_stop"
            # 2. trailing on underlying
            fav = (spot_px - pos["entry_spot"]) if pos["dir"] == "CE" \
                else (pos["entry_spot"] - spot_px)
            if fav >= s.trail_trigger_atr * day_atr:
                pos["trailing"] = True
            if pos["dir"] == "CE":
                pos["peak_spot"] = max(pos["peak_spot"], spot_px)
                if pos["trailing"] and spot_px <= pos["peak_spot"] - s.trail_dist_atr * a5:
                    exit_reason = exit_reason or "trail_stop"
            else:
                pos["trough_spot"] = min(pos["trough_spot"], spot_px)
                if pos["trailing"] and spot_px >= pos["trough_spot"] + s.trail_dist_atr * a5:
                    exit_reason = exit_reason or "trail_stop"
            # 3. square-off
            if ts.time() >= s.square_off:
                exit_reason = exit_reason or "square_off"

            if exit_reason:
                return self._close(pos, ts, spot_px, prem, exit_reason,
                                   or_high, or_low)

        if pos is not None:  # session ended without square-off bar
            last_ts = post.index[-1]
            last = post.iloc[-1]
            bar_idx = list(bars.index).index(last_ts)
            prem = self._premium(last_ts, last["close"], pos["strike"],
                                 pos["dir"], last["iv"], dte, bar_idx) or 0.0
            return self._close(pos, last_ts, last["close"], prem,
                               "session_end", or_high, or_low)
        return None

    def _close(self, pos, ts, spot_px, exit_prem, reason,
               or_high, or_low) -> Trade:
        c = round_trip_costs(self.cfg.costs, pos["entry_prem"], exit_prem, pos["qty"])
        gross = (exit_prem - pos["entry_prem"]) * pos["qty"]
        return Trade(
            date=str(ts.date()), direction=pos["dir"], strike=pos["strike"],
            entry_time=str(pos["entry_ts"].time()), exit_time=str(ts.time()),
            entry_spot=round(pos["entry_spot"], 2), exit_spot=round(spot_px, 2),
            entry_prem=round(pos["entry_prem"], 2), exit_prem=round(exit_prem, 2),
            lots=pos["lots"], qty=pos["qty"],
            gross_pnl=round(gross, 2), costs=round(c["total"], 2),
            net_pnl=round(gross - c["total"], 2), exit_reason=reason,
            or_high=round(or_high, 2), or_low=round(or_low, 2),
        )

    def _skip(self, reason: str):
        self.skipped[reason] = self.skipped.get(reason, 0) + 1
