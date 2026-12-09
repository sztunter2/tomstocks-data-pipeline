"""
Weekly / monthly bars with full history for all tickers in data-pipeline/tickers/*.txt:
  python download_interval.py 1w   -> all_data/data_<area>_1wk/   (weeks per config "week_start", Sunday-style labels)
  python download_interval.py 1M   -> all_data/data_<area>_1mo/   (month-start labels)
find_data.py builds the *_1w.csv / *_1M.csv files from these (falls back to resampling daily data when missing).

  - ticker without a CSV : downloads the full daily history (period="max") once and folds it
  - ticker with a CSV    : downloads only the daily bars since the start of the bar before its last
                           stored bar, re-folds them and replaces/appends those bars

Daily bars are folded here instead of using Yahoo's interval="1wk"/"1mo", which are truncated for some
tickers (e.g. KO monthly starts 1985 vs 1962 daily). Yahoo rescales past prices after every split /
dividend; prices here are split-adjusted only (Yahoo's "Close"), so a split moves the overlapping bar and
each update rescales the stored history by that ratio to keep it consistent.
After switching from dividend-adjusted prices, run once with --full to rebuild the stored bars.
Pass --full to rebuild every file from scratch. Optional area args limit the run, e.g.:
  python download_interval.py 1M sp500 crypto --full
"""

import sys
import json
import time
import numpy as np
import yfinance as yf
import pandas as pd
from pathlib import Path
from typing import List, Dict, Optional
from tqdm import tqdm

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from core.ladowanie_danych import daily_to_weekly, drop_no_trade_bars
import ticker_health

# ──────────────────────────────────────────
# CONFIG
# ──────────────────────────────────────────
BATCH_SIZE      = 50     # tickers per yfinance request
UPDATE_BATCH    = 200    # tickers per request for incremental updates (short date range)
REQUEST_DELAY   = 1.5    # seconds between batch requests (rate-limit buffer)
RETRY_DELAY     = 5      # seconds before retrying a failed batch
RETRIES         = 2      # retries per batch on network error
SPLIT_LOG_RATIO = 0.1    # |log(rescale factor)| above this is treated as a split -> volume rescaled too

args            = [a for a in sys.argv[1:] if not a.startswith("--")]
FULL_REDOWNLOAD = "--full" in sys.argv   # ignore existing CSVs, download full history again
if not args or args[0] not in ("1w", "1M"):
    sys.exit("usage: python download_interval.py {1w|1M} [areas...] [--full]")
INTERVAL = args[0]
SUFFIX   = {"1w": "1wk", "1M": "1mo"}[INTERVAL]

with open(ROOT / "config" / "settings.json", encoding="utf-8") as f:
    WEEK_START = json.load(f)["data"].get("week_start", "MON")

DATA_DIR = ROOT / "all_data"
TICK_DIR = ROOT / "tickers"
LOG_FILE = Path(__file__).parent / f"download_{SUFFIX}_failed.log"
MARKETS  = ["sp500", "europe", "crypto", "poland", "currencies", "indexes"]
if len(args) > 1:
    MARKETS = [m for m in args[1:] if m in MARKETS]

COLS = ["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]


# ──────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────

def read_tickers(area: str) -> List[str]:
    path = TICK_DIR / f"{area}.txt"
    if not path.exists():
        print(f"  [WARN] {path} not found — skipping {area}")
        return []
    return [t.strip() for t in path.read_text(encoding="utf-8").splitlines() if t.strip()]


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    """Daily bars -> weekly/monthly bars, on Yahoo's "Close" basis (split-adjusted, not dividend-adjusted),
    as the daily data and the app's live Yahoo candles. Adj Close == Close in the output."""
    df = drop_no_trade_bars(df.dropna(subset=["Open", "High", "Low", "Close"]))
    df.index = pd.to_datetime(df.index).tz_localize(None)
    ohlcv = df[["Open", "High", "Low", "Close", "Volume"]]
    if INTERVAL == "1w":
        m = daily_to_weekly(ohlcv, week_start=WEEK_START)
    else:
        m = ohlcv.resample("MS").agg({
            "Open": "first", "High": "max", "Low": "min",
            "Close": "last", "Volume": "sum",
        }).dropna(subset=["Close"])
    m["Adj Close"] = m["Close"]
    m.index.name = "Date"
    return m.reset_index()[COLS]


def download_batch(symbols: List[str], start: Optional[str]) -> Dict[str, pd.DataFrame]:
    """Download daily bars (full history when start is None) for a batch and fold them.
    Returns {symbol: DataFrame}."""
    raw = yf.download(
        symbols,
        **({"period": "max"} if start is None else {"start": start}),
        interval="1d",
        auto_adjust=False,
        group_by="ticker",
        progress=False,
        threads=True,
    )

    if raw is None or raw.empty:
        return {}

    results: Dict[str, pd.DataFrame] = {}

    if isinstance(raw.columns, pd.MultiIndex):
        available = set(raw.columns.get_level_values(0))
        for sym in symbols:
            if sym in available and not raw[sym].dropna(how="all").empty:
                results[sym] = _clean(raw[sym].copy())
    elif len(symbols) == 1:
        results[symbols[0]] = _clean(raw.copy())

    return results


def update_start(path: Path) -> Optional[str]:
    """First day of the bar before the last stored bar (so the first re-downloaded bar is complete
    and overlaps the stored data), or None when the file is missing/unreadable -> full download.
    A weekly bar labelled X covers X-6 .. X, so the previous one starts at X-13."""
    if FULL_REDOWNLOAD or not path.exists():
        return None
    try:
        last = pd.to_datetime(pd.read_csv(path, usecols=["Date"])["Date"]).max()
    except Exception:
        return None
    if pd.isna(last):
        return None
    if INTERVAL == "1w":
        return (last - pd.Timedelta(days=13)).strftime("%Y-%m-%d")
    return (last - pd.DateOffset(months=1)).strftime("%Y-%m-01")


def merge(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Rescale old history to the new adjustment basis (via the first, complete, overlapping bar)
    and replace/append the bars covered by new."""
    old["Date"] = pd.to_datetime(old["Date"])
    first = new["Date"].iloc[0]
    hit = old[old["Date"] == first]
    if not hit.empty and hit["Close"].iloc[0] > 0:
        factor = new["Close"].iloc[0] / hit["Close"].iloc[0]
        if np.isfinite(factor) and abs(factor - 1) > 1e-6:
            for col in ["Open", "High", "Low", "Close", "Adj Close"]:
                old[col] = old[col] * factor
            if abs(np.log(factor)) > SPLIT_LOG_RATIO:
                old["Volume"] = old["Volume"] / factor
    return pd.concat([old[old["Date"] < first], new], ignore_index=True)[COLS]


# ──────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────

if __name__ == "__main__":
    failed: List[str] = []
    total_full = total_upd = 0

    print(f"\n{'='*54}")
    print(f"  TomStocks data: {INTERVAL} download  —  {'full re-download' if FULL_REDOWNLOAD else 'full once, then update'}")
    print(f"{'='*54}\n")

    health = ticker_health.load()   # written by update_all.py, which runs first

    for area in MARKETS:
        in_quarantine = ticker_health.quarantined(health, area)
        tickers  = [t for t in read_tickers(area) if t not in in_quarantine]
        area_dir = DATA_DIR / f"data_{area}_{SUFFIX}"
        area_dir.mkdir(parents=True, exist_ok=True)

        # group tickers by start date so every batch is a single request (None = full history)
        groups: Dict[Optional[str], List[str]] = {}
        for t in tickers:
            groups.setdefault(update_start(area_dir / f"{t}.csv"), []).append(t)
        n_full = len(groups.get(None, []))
        print(f"[{area}]  {n_full} full download  |  {len(tickers) - n_full} update"
              + (f"  |  {len(in_quarantine)} in quarantine skipped" if in_quarantine else ""))

        batches = [(start, syms[i:i + size])
                   for start, syms in groups.items()
                   for size in [BATCH_SIZE if start is None else UPDATE_BATCH]
                   for i in range(0, len(syms), size)]

        for start, batch in tqdm(batches, desc=f"  {area}", unit="batch"):
            batch_results: Dict[str, pd.DataFrame] = {}

            for attempt in range(1, RETRIES + 1):
                try:
                    batch_results = download_batch(batch, start)
                    break
                except Exception as e:
                    tqdm.write(f"  [WARN] attempt {attempt}/{RETRIES} failed: {e}")
                    if attempt < RETRIES:
                        time.sleep(RETRY_DELAY)

            for sym in batch:
                if sym not in batch_results:
                    failed.append(f"{area}/{sym}")
                    continue
                path = area_dir / f"{sym}.csv"
                if start is None:
                    batch_results[sym].to_csv(path, index=False)
                    total_full += 1
                else:
                    merge(pd.read_csv(path), batch_results[sym]).to_csv(path, index=False)
                    total_upd += 1

            time.sleep(REQUEST_DELAY)

    print(f"\n{'='*54}")
    print(f"  Full history : {total_full}")
    print(f"  Updated      : {total_upd}")
    print(f"  Failed       : {len(failed)}")
    print(f"{'='*54}")

    LOG_FILE.write_text("\n".join(failed), encoding="utf-8")   # empty = no failures last run
    if failed:
        print(f"\n  Failed tickers logged to: {LOG_FILE.name}")
    else:
        print("\n  All tickers downloaded successfully.")
