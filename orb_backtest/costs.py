"""
Transaction cost model for long index options in India.

Charges modelled per leg (one buy order + one sell order per round trip):
  - flat brokerage per order
  - STT on sell-side premium
  - exchange transaction charges (both sides, % of premium)
  - SEBI turnover fee
  - GST on (brokerage + txn + SEBI)
  - stamp duty on buy-side premium
  - slippage in ticks on every fill

All rates come from CostConfig -- verify with your broker.
"""

from .config import CostConfig


def slippage_amount(cfg: CostConfig, qty: int) -> float:
    """Rupee slippage for one fill of `qty` units."""
    return cfg.slippage_ticks * cfg.tick_size * qty


def order_charges(cfg: CostConfig, premium: float, qty: int, side: str) -> float:
    """
    Statutory + broker charges for a single order.
    premium : option price per unit at execution
    qty     : total units (lots * lot_size)
    side    : 'buy' or 'sell'
    """
    turnover = premium * qty
    brokerage = cfg.brokerage_per_order
    txn = turnover * cfg.exchange_txn_pct / 100.0
    sebi = turnover * cfg.sebi_fee_pct / 100.0
    gst = (brokerage + txn + sebi) * cfg.gst_pct / 100.0

    stt = turnover * cfg.stt_sell_pct / 100.0 if side == "sell" else 0.0
    stamp = turnover * cfg.stamp_duty_buy_pct / 100.0 if side == "buy" else 0.0

    return brokerage + txn + sebi + gst + stt + stamp


def round_trip_costs(cfg: CostConfig, entry_prem: float, exit_prem: float,
                     qty: int) -> dict:
    """Full cost breakdown for one long-option round trip."""
    buy = order_charges(cfg, entry_prem, qty, "buy")
    sell = order_charges(cfg, exit_prem, qty, "sell")
    slip = 2 * slippage_amount(cfg, qty)   # slippage on both fills
    return {
        "charges_buy": buy,
        "charges_sell": sell,
        "slippage": slip,
        "total": buy + sell + slip,
    }
