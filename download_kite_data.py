"""
Download Nifty 50 (and India VIX) minute data from Kite Connect
and save it in the CSV format the ORB backtester expects.

PREREQUISITES
-------------
1. A PAID Kite Connect app (Rs 500/month) -- the free Personal API
   has no market data. Get api_key + api_secret from
   https://developers.kite.trade -> My Apps.
2. pip install kiteconnect pandas

AUTH (once per day -- access tokens expire daily ~7:30 AM)
----------------------------------------------------------
Step 1: run  python download_kite_data.py --login
        -> opens/prints a Zerodha login URL. Log in; you land on your
           redirect URL with ?request_token=XXXX in the address bar.
Step 2: run  python download_kite_data.py --request-token XXXX
        -> exchanges it for an access token, cached in .kite_token
Step 3: run  python download_kite_data.py --download
        -> pulls minute data in 60-day chunks, rate-limited to
           ~3 requests/sec, into data/nifty_1min.csv

Then backtest:
    python run_backtest.py --spot data/nifty_1min.csv

SECURITY: keep api_secret and .kite_token private. Never commit them.
"""

import argparse
import json
import os
import time as _time
from datetime import datetime, timedelta

import pandas as pd
from kiteconnect import KiteConnect

# ---------------------------------------------------------------
# CONFIG -- fill these two in (or set env vars KITE_API_KEY/SECRET)
API_KEY = os.environ.get("KITE_API_KEY", "your_api_key_here")
API_SECRET = os.environ.get("KITE_API_SECRET", "your_api_secret_here")

TOKEN_FILE = ".kite_token"
OUT_DIR = "data"

# Instrument tokens (verify via instruments dump if API rejects them):
#   NSE:NIFTY 50 index      -> 256265
#   NSE:INDIA VIX           -> 264969
NIFTY_TOKEN = 256265
VIX_TOKEN = 264969

INTERVAL = "minute"          # 1-min; engine resamples to 5-min anyway
CHUNK_DAYS = 55              # minute data limit is 60 days/request; stay under
START_DATE = datetime(2017, 1, 1)   # Kite minute data extends back to ~2015
REQ_SLEEP = 0.4              # ~2.5 req/sec, under the 3/sec limit
# ---------------------------------------------------------------


def login_url():
    kite = KiteConnect(api_key=API_KEY)
    print("\nOpen this URL, log in to Zerodha, then copy the request_token")
    print("from the redirect URL in your browser's address bar:\n")
    print(kite.login_url())


def create_session(request_token: str):
    kite = KiteConnect(api_key=API_KEY)
    data = kite.generate_session(request_token, api_secret=API_SECRET)
    with open(TOKEN_FILE, "w") as f:
        json.dump({"access_token": data["access_token"],
                   "date": str(datetime.now().date())}, f)
    print("Access token saved to", TOKEN_FILE, "(valid until ~7:30 AM tomorrow)")


def get_kite() -> KiteConnect:
    kite = KiteConnect(api_key=API_KEY)
    with open(TOKEN_FILE) as f:
        tok = json.load(f)
    if tok["date"] != str(datetime.now().date()):
        print("WARNING: cached token is from", tok["date"],
              "-- Kite tokens expire daily; re-run --login if requests fail.")
    kite.set_access_token(tok["access_token"])
    return kite


def fetch_history(kite: KiteConnect, token: int, start: datetime,
                  end: datetime, interval: str) -> pd.DataFrame:
    """Chunked, rate-limited, resumable fetch."""
    frames = []
    cur = start
    while cur < end:
        chunk_end = min(cur + timedelta(days=CHUNK_DAYS), end)
        for attempt in range(4):
            try:
                candles = kite.historical_data(token, cur, chunk_end, interval)
                break
            except Exception as e:
                wait = 2 ** attempt
                print(f"  retry in {wait}s ({e})")
                _time.sleep(wait)
        else:
            raise RuntimeError(f"Failed permanently at chunk {cur:%Y-%m-%d}")
        if candles:
            frames.append(pd.DataFrame(candles))
        print(f"  {cur:%Y-%m-%d} -> {chunk_end:%Y-%m-%d}: "
              f"{len(candles):>6} bars")
        cur = chunk_end
        _time.sleep(REQ_SLEEP)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df = df.rename(columns={"date": "datetime"})
    df["datetime"] = pd.to_datetime(df["datetime"]).dt.tz_localize(None)
    return df.drop_duplicates("datetime").sort_values("datetime")


def download():
    os.makedirs(OUT_DIR, exist_ok=True)
    kite = get_kite()
    end = datetime.now()

    print("\n[1/2] Nifty 50 index, minute bars", START_DATE.date(), "->", end.date())
    nifty = fetch_history(kite, NIFTY_TOKEN, START_DATE, end, INTERVAL)
    nifty = nifty[["datetime", "open", "high", "low", "close"]]

    print("\n[2/2] India VIX, day bars (for the iv column)")
    vix = fetch_history(kite, VIX_TOKEN, START_DATE, end, "day")

    if not vix.empty:
        vix_daily = vix.set_index(vix["datetime"].dt.normalize())["close"] / 100.0
        nifty["iv"] = nifty["datetime"].dt.normalize().map(vix_daily)
        nifty["iv"] = nifty["iv"].ffill().fillna(0.14)
    else:
        nifty["iv"] = 0.14

    out = os.path.join(OUT_DIR, "nifty_1min.csv")
    nifty.to_csv(out, index=False)
    print(f"\nSaved {len(nifty):,} rows -> {out}")
    print("Next: python run_backtest.py --spot", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true", help="print login URL")
    ap.add_argument("--request-token", help="exchange request token for session")
    ap.add_argument("--download", action="store_true", help="download data")
    a = ap.parse_args()

    if a.login:
        login_url()
    elif a.request_token:
        create_session(a.request_token)
    elif a.download:
        download()
    else:
        print(__doc__)
