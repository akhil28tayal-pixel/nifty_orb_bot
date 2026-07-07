# Nifty ORB Options Bot -- End-to-End Project

Research -> backtest -> paper trade -> live execution for the strategy:
**Opening Range Breakout on Nifty, expressed by buying a near-ATM weekly
option.** One config file drives all stages, so what you backtest is
exactly what trades.

```
                ┌─────────────────────────────────────────────┐
                │        orb_backtest/config.py               │
                │   (single source of truth for all rules)    │
                └──────┬───────────────────────────┬──────────┘
   RESEARCH            │                LIVE       │
┌──────────────────────▼───────┐  ┌────────────────▼────────────────┐
│ download_kite_data.py        │  │ run_live.py --mode paper|live   │
│   Kite -> nifty_1min.csv     │  │   live/engine.py  (ORB rules)   │
│ run_backtest.py              │  │   live/broker.py  (Kite/Mock)   │
│   orb_backtest/engine.py     │  │   live/risk.py    (sizing/kill) │
│   costs, metrics, plots      │  │   run_state.json  (crash-safe)  │
└──────────────────────────────┘  └────────────────┬────────────────┘
                                   ┌───────────────▼────────────────┐
                                   │ live/watchdog.py (separate     │
                                   │ process: stale heartbeat +     │
                                   │ open position -> force exit)   │
                                   └────────────────────────────────┘
```

## Stage 0 -- verify machinery (no data, no API)
```bash
python run_backtest.py        # synthetic backtest sanity check
python test_live_engine.py    # live engine smoke tests via MockBroker
```

## Stage 1 -- research on real data
```bash
python download_kite_data.py --login
python download_kite_data.py --request-token XXXX
python download_kite_data.py --download
python run_backtest.py --spot data/nifty_1min.csv
```
Go/no-go gates (see report output):
- profitable at 3-4 ticks slippage per leg (cost sensitivity table)
- costs < ~25-30% of gross wins
- walk-forward: tune on older years, validate untouched recent years
- (final) re-run with real chain data from a vendor: `--chain chain.csv`

## Stage 2 -- paper trade (minimum 4 weeks)
```bash
export KITE_API_KEY=...
python run_live.py --mode paper
```
Real quotes, simulated fills, full logs in `bot.log` + `live_trades.csv`.
Compare paper results against backtest expectations before continuing.

## Stage 3 -- live
```bash
# terminal 1 (watchdog first, always):
KITE_API_KEY=... python -m live.watchdog
# terminal 2:
export KITE_API_KEY=... ORB_LIVE_CONFIRM=YES
python run_live.py --mode live
```
Interlocks: live orders refuse to fire without ORB_LIVE_CONFIRM=YES;
order-rate guard caps 2 orders/sec; `touch HALT` stops new entries and
the watchdog force-exits if the bot's heartbeat goes stale with an
open position. Positions use product MIS (intraday) with market
protection, and the engine hard-squares-off at 15:15.

## Daily operations checklist
1. Before 09:00: fresh access token (Kite tokens expire daily ~7:30 AM).
2. Start watchdog, then bot, before 09:15 IST.
3. The bot exits itself after square-off; check live_trades.csv & bot.log.
4. Weekly: reconcile fills/costs against the broker contract note --
   real costs feed back into config.py cost assumptions.

## Compliance notes (India, verify with your broker)
- Static IP registered with Zerodha is mandatory for API ORDER placement
  (data APIs are exempt). Deploy on a cloud VM with a fixed IP.
- Personal-use algos under 10 orders/sec generally avoid exchange
  registration; this bot places ~2-4 orders/DAY. Confirm current rules
  and any Algo-ID requirements with Zerodha before going live.
- OAuth + daily token + 2FA are inherent to the Kite Connect flow.

## Honest limitations
- Backtest premiums are Black-Scholes unless you supply real chain data;
  IV spikes/crush and real spreads are not captured until then. Kite's
  historical API does NOT provide expired-option intraday data -- buy
  chain history from a vendor (GlobalDataFeeds, TrueData) for Stage 1's
  final gate.
- Paper fills at LTP are optimistic vs real fills; expect live slippage.
- Synthetic-mode profits are meaningless; the generator contains trends.
- Nothing here is financial advice; simulated results do not predict
  live results. Risk only capital you can afford to lose.
