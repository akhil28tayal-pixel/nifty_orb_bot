"""
Broker layer. Two implementations of one interface:

  KiteBroker -- real Zerodha Kite Connect (quotes, instrument lookup,
                orders with market protection). Used for paper mode
                (real quotes, simulated fills) and live mode.
  MockBroker -- offline simulator replaying a synthetic day, so the
                live engine's logic can be tested without any API.

The live engine only ever talks to this interface, which keeps
paper -> live promotion a one-flag change rather than a rewrite.
"""

from __future__ import annotations
import datetime as dt
import json
import logging
import os

log = logging.getLogger("broker")


class BrokerBase:
    def now(self) -> dt.datetime: ...
    def spot_ltp(self) -> float: ...
    def option_ltp(self, tradingsymbol: str) -> float: ...
    def weekly_option_symbol(self, strike: float, opt_type: str) -> str: ...
    def daily_candles(self, days: int) -> list[dict]: ...
    def place_order(self, tradingsymbol: str, side: str, qty: int) -> str: ...
    def positions_qty(self, tradingsymbol: str) -> int: ...


# ----------------------------------------------------------------------
class KiteBroker(BrokerBase):
    NIFTY_TOKEN = 256265

    def __init__(self, api_key: str, token_file: str = ".kite_token"):
        from kiteconnect import KiteConnect
        self.kite = KiteConnect(api_key=api_key)
        with open(token_file) as f:
            self.kite.set_access_token(json.load(f)["access_token"])
        self._nfo = None  # lazy instruments cache

    def now(self) -> dt.datetime:
        return dt.datetime.now()

    def spot_ltp(self) -> float:
        return self.kite.ltp("NSE:NIFTY 50")["NSE:NIFTY 50"]["last_price"]

    def option_ltp(self, tradingsymbol: str) -> float:
        key = f"NFO:{tradingsymbol}"
        return self.kite.ltp(key)[key]["last_price"]

    def _instruments(self):
        if self._nfo is None:
            self._nfo = [i for i in self.kite.instruments("NFO")
                         if i["name"] == "NIFTY" and i["instrument_type"] in ("CE", "PE")]
        return self._nfo

    def weekly_option_symbol(self, strike: float, opt_type: str) -> str:
        """Nearest-expiry NIFTY option at the given strike."""
        today = self.now().date()
        cands = [i for i in self._instruments()
                 if i["strike"] == strike and i["instrument_type"] == opt_type
                 and i["expiry"] >= today]
        if not cands:
            raise RuntimeError(f"No NIFTY {strike} {opt_type} found")
        return min(cands, key=lambda i: i["expiry"])["tradingsymbol"]

    def daily_candles(self, days: int) -> list[dict]:
        end = self.now()
        start = end - dt.timedelta(days=days * 2)
        return self.kite.historical_data(self.NIFTY_TOKEN, start, end, "day")

    def place_order(self, tradingsymbol: str, side: str, qty: int) -> str:
        """Market order with protection, as required on NFO."""
        oid = self.kite.place_order(
            variety=self.kite.VARIETY_REGULAR,
            exchange="NFO",
            tradingsymbol=tradingsymbol,
            transaction_type=(self.kite.TRANSACTION_TYPE_BUY if side == "buy"
                              else self.kite.TRANSACTION_TYPE_SELL),
            quantity=qty,
            product=self.kite.PRODUCT_MIS,          # intraday
            order_type=self.kite.ORDER_TYPE_MARKET,
            market_protection=5,                     # 5% protection band
        )
        log.info("ORDER %s %s x%d -> id %s", side.upper(), tradingsymbol, qty, oid)
        return str(oid)

    def positions_qty(self, tradingsymbol: str) -> int:
        for p in self.kite.positions()["day"]:
            if p["tradingsymbol"] == tradingsymbol:
                return p["quantity"]
        return 0


# ----------------------------------------------------------------------
class MockBroker(BrokerBase):
    """
    Replays one synthetic trading day for offline engine tests.
    Clock advances only when tick() is called by the test harness.
    Option premium approximated with Black-Scholes off the mock spot.
    """

    def __init__(self, path_prices, day: dt.date, iv: float = 0.14,
                 atr_history: float = 180.0):
        self.prices = path_prices                  # list[(datetime, spot)]
        self.i = 0
        self.iv = iv
        self.atr_hist = atr_history
        self.orders: list[dict] = []
        self._positions: dict[str, int] = {}
        self.day = day

    def tick(self) -> bool:
        self.i += 1
        return self.i < len(self.prices)

    def now(self) -> dt.datetime:
        return self.prices[self.i][0]

    def spot_ltp(self) -> float:
        return self.prices[self.i][1]

    def weekly_option_symbol(self, strike: float, opt_type: str) -> str:
        return f"NIFTYMOCK{int(strike)}{opt_type}"

    def option_ltp(self, tradingsymbol: str) -> float:
        from orb_backtest.pricing import bs_price
        strike = float(tradingsymbol.replace("NIFTYMOCK", "")[:-2])
        opt_type = tradingsymbol[-2:]
        elapsed = self.i / max(len(self.prices) - 1, 1)
        t = max((2 + (1 - elapsed)) / 252.0, 1e-6)   # ~2 days to expiry
        return round(bs_price(self.spot_ltp(), strike, t, self.iv, 0.065,
                              opt_type), 2)

    def daily_candles(self, days: int) -> list[dict]:
        base = self.prices[0][1]
        out = []
        for d in range(days + 5):
            day = self.day - dt.timedelta(days=days + 5 - d)
            out.append({"date": day, "open": base, "high": base + self.atr_hist / 2,
                        "low": base - self.atr_hist / 2, "close": base})
        return out

    def place_order(self, tradingsymbol: str, side: str, qty: int) -> str:
        px = self.option_ltp(tradingsymbol)
        self.orders.append({"ts": self.now(), "symbol": tradingsymbol,
                            "side": side, "qty": qty, "price": px})
        delta = qty if side == "buy" else -qty
        self._positions[tradingsymbol] = self._positions.get(tradingsymbol, 0) + delta
        return f"MOCK{len(self.orders)}"

    def positions_qty(self, tradingsymbol: str) -> int:
        return self._positions.get(tradingsymbol, 0)
