"""
Live/paper trading engine -- the real-time mirror of the backtest rules.

Identical rule set to orb_backtest/engine.py:
  opening range 09:15-09:45 -> breakout +/- buffer(ATR) -> buy ATM CE/PE
  premium stop | ATR trail on underlying | square-off 15:15
  one trade/day, wide-range filter, daily kill switch

Differences from backtest, by necessity:
  - builds 5-min bars from polled LTPs
  - daily ATR fetched from broker's daily candles at startup
  - fills are real (live) or recorded at LTP (paper)
  - writes a heartbeat file every loop for the watchdog
  - persists state so a restart mid-day resumes safely

PAPER MODE is the default everywhere. Live mode requires both
--mode live AND environment variable ORB_LIVE_CONFIRM=YES.
"""

from __future__ import annotations
import csv
import datetime as dt
import logging
import os
import time

from orb_backtest.config import StrategyConfig
from orb_backtest.pricing import nearest_strike
from .broker import BrokerBase
from .risk import RiskManager, DayState

log = logging.getLogger("engine")
HEARTBEAT = "heartbeat.txt"
TRADES_LOG = "live_trades.csv"


class Bar:
    __slots__ = ("o", "h", "l", "c")

    def __init__(self, px: float):
        self.o = self.h = self.l = self.c = px

    def update(self, px: float):
        self.h = max(self.h, px)
        self.l = min(self.l, px)
        self.c = px


class LiveEngine:
    def __init__(self, broker: BrokerBase, cfg: StrategyConfig,
                 paper: bool = True, poll_seconds: float = 5.0,
                 sleep_fn=time.sleep):
        self.b = broker
        self.s = cfg
        self.paper = paper
        self.poll = poll_seconds
        self.sleep = sleep_fn
        self.risk = RiskManager(cfg, cfg.capital)
        self.bars: list[Bar] = []
        self.cur_bar: Bar | None = None
        self.cur_bar_start: dt.datetime | None = None
        self.or_high = self.or_low = None
        self.day_atr = None
        self.paper_pos_prem = 0.0

    # ------------- helpers -------------
    def _heartbeat(self):
        with open(HEARTBEAT, "w") as f:
            f.write(str(time.time()))

    def _daily_atr(self) -> float:
        candles = self.b.daily_candles(self.s.atr_period * 2)
        trs = []
        prev_close = None
        for c in candles:
            hi, lo, cl = c["high"], c["low"], c["close"]
            tr = hi - lo if prev_close is None else max(
                hi - lo, abs(hi - prev_close), abs(lo - prev_close))
            trs.append(tr)
            prev_close = cl
        trs = trs[:-1]  # exclude today if present
        recent = trs[-self.s.atr_period:]
        return sum(recent) / len(recent)

    def _bar_atr(self, period: int) -> float:
        if len(self.bars) < 2:
            return (self.day_atr or 100) / 10
        trs = []
        for i in range(1, len(self.bars)):
            b, p = self.bars[i], self.bars[i - 1]
            trs.append(max(b.h - b.l, abs(b.h - p.c), abs(b.l - p.c)))
        recent = trs[-period:]
        return sum(recent) / len(recent)

    def _log_trade(self, row: dict):
        new = not os.path.exists(TRADES_LOG)
        with open(TRADES_LOG, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=row.keys())
            if new:
                w.writeheader()
            w.writerow(row)

    # ------------- order wrappers -------------
    def _buy(self, symbol: str, qty: int) -> float:
        prem = self.b.option_ltp(symbol)
        if not self.risk.allow_order():
            return 0.0
        if self.paper:
            log.info("[PAPER] BUY %s x%d @ %.2f", symbol, qty, prem)
        else:
            self.b.place_order(symbol, "buy", qty)
        return prem

    def _sell(self, symbol: str, qty: int) -> float:
        prem = self.b.option_ltp(symbol)
        if not self.risk.allow_order():
            return prem
        if self.paper:
            log.info("[PAPER] SELL %s x%d @ %.2f", symbol, qty, prem)
        else:
            self.b.place_order(symbol, "sell", qty)
        return prem

    # ------------- main loop -------------
    def run_day(self):
        st = DayState.load_for(str(self.b.now().date()))
        self.day_atr = self._daily_atr()
        log.info("Daily ATR: %.1f | mode: %s", self.day_atr,
                 "PAPER" if self.paper else "LIVE")
        buf = self.s.breakout_buffer_atr * self.day_atr

        while True:
            self._heartbeat()
            now = self.b.now()
            t = now.time()

            if t >= dt.time(15, 30):
                break

            spot = self.b.spot_ltp()
            self._update_bars(now, spot)

            # ----- build opening range -----
            if t <= self.s.orb_end:
                self.or_high = spot if self.or_high is None else max(self.or_high, spot)
                self.or_low = spot if self.or_low is None else min(self.or_low, spot)
                if not self._tick():
                    break
                continue

            if self.or_high is None:  # started mid-day with no range: no trading
                log.warning("No opening range captured; standing down today.")
                break

            wide = (self.or_high - self.or_low) > self.s.max_range_atr * self.day_atr

            # ----- manage open position -----
            if st.in_position:
                self._manage(st, now, spot)
            # ----- look for entry -----
            elif (not st.traded_today and not wide and not st.halted
                  and t <= self.s.last_entry
                  and not self.risk.manual_halt()):
                self._maybe_enter(st, now, spot, buf)

            # ----- square-off time -----
            if t >= self.s.square_off and st.in_position:
                self._exit(st, now, spot, "square_off")

            if st.halted and not st.in_position:
                log.info("Halted for the day.")
                break
            if not self._tick():
                break

        # session end safety: never carry a position
        if st.in_position:
            self._exit(st, self.b.now(), self.b.spot_ltp(), "session_end")
        log.info("Day done. Realized PnL: %.0f", st.realized_pnl)

    def _tick(self) -> bool:
        """Advance clock: sleep in real mode, broker.tick() in mock mode."""
        if hasattr(self.b, "tick"):
            return self.b.tick()
        self.sleep(self.poll)
        return True

    def _update_bars(self, now: dt.datetime, spot: float):
        bar_len = dt.timedelta(minutes=5)
        if self.cur_bar_start is None or now - self.cur_bar_start >= bar_len:
            if self.cur_bar:
                self.bars.append(self.cur_bar)
            self.cur_bar = Bar(spot)
            self.cur_bar_start = now
        else:
            self.cur_bar.update(spot)

    def _maybe_enter(self, st: DayState, now, spot, buf):
        direction = None
        if spot > self.or_high + buf:
            direction = "CE"
        elif spot < self.or_low - buf:
            direction = "PE"
        if not direction:
            return
        strike = nearest_strike(spot, self.s.strike_step,
                                self.s.moneyness_offset_steps, direction)
        symbol = self.b.weekly_option_symbol(strike, direction)
        prem = self.b.option_ltp(symbol)
        lots = self.risk.lots(prem)
        if lots == 0:
            log.warning("Sizing gave 0 lots (premium %.2f); skipping.", prem)
            st.traded_today = True
            st.save()
            return
        qty = lots * self.s.lot_size
        fill = self._buy(symbol, qty)
        if fill <= 0:
            return
        st.in_position = True
        st.traded_today = True
        st.symbol, st.direction, st.qty = symbol, direction, qty
        st.entry_prem, st.entry_spot = fill, spot
        st.peak_spot = st.trough_spot = spot
        st.trailing = False
        st.save()
        log.info("ENTER %s %s x%d prem=%.2f spot=%.1f (OR %.1f-%.1f)",
                 direction, symbol, qty, fill, spot, self.or_low, self.or_high)

    def _manage(self, st: DayState, now, spot):
        prem = self.b.option_ltp(st.symbol)
        a5 = self._bar_atr(self.s.intraday_atr_period)

        if prem <= st.entry_prem * (1 - self.s.premium_stop_pct):
            return self._exit(st, now, spot, "premium_stop")

        fav = (spot - st.entry_spot) if st.direction == "CE" \
            else (st.entry_spot - spot)
        if fav >= self.s.trail_trigger_atr * self.day_atr:
            st.trailing = True
        if st.direction == "CE":
            st.peak_spot = max(st.peak_spot, spot)
            if st.trailing and spot <= st.peak_spot - self.s.trail_dist_atr * a5:
                return self._exit(st, now, spot, "trail_stop")
        else:
            st.trough_spot = min(st.trough_spot, spot)
            if st.trailing and spot >= st.trough_spot + self.s.trail_dist_atr * a5:
                return self._exit(st, now, spot, "trail_stop")
        st.save()

    def _exit(self, st: DayState, now, spot, reason: str):
        fill = self._sell(st.symbol, st.qty)
        pnl = (fill - st.entry_prem) * st.qty
        st.realized_pnl += pnl
        self._log_trade({
            "date": str(now.date()), "time": str(now.time())[:8],
            "mode": "paper" if self.paper else "live",
            "symbol": st.symbol, "direction": st.direction, "qty": st.qty,
            "entry_prem": st.entry_prem, "exit_prem": fill,
            "entry_spot": st.entry_spot, "exit_spot": spot,
            "gross_pnl": round(pnl, 2), "reason": reason,
        })
        log.info("EXIT %s @ %.2f (%s) pnl=%.0f", st.symbol, fill, reason, pnl)
        st.in_position = False
        st.symbol, st.qty = "", 0
        if self.risk.daily_loss_breached(st):
            st.halted = True
            log.error("DAILY KILL SWITCH: realized %.0f -- halting.", st.realized_pnl)
        st.save()
