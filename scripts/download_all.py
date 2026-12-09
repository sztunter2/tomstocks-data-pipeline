"""
Downloads the last N_CANDLES daily candles for all tickers in data-pipeline/tickers/*.txt
Run once on a new device to populate all_data/ from scratch.
Optional args limit the run to given areas, e.g.:  python download_all.py currencies indexes
"""

import sys
import time
import yfinance as yf
import pandas as pd
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, List, Dict
from tqdm import tqdm

# ──────────────────────────────────────────
# CONFIG
# ──────────────────────────────────────────
N_CANDLES     = 2500   # candles to keep per ticker
BATCH_SIZE    = 50     # tickers per yfinance request
REQUEST_DELAY = 1.5    # seconds between batch requests (rate-limit buffer)
RETRY_DELAY   = 5      # seconds before retrying a failed batch
RETRIES       = 2      # retries per batch on network error
OVERWRITE     = False # set True to re-download existing CSVs

START_DATE = (datetime.today() - timedelta(days=int(N_CANDLES * 1.5))).strftime("%Y-%m-%d")

ROOT   = Path(__file__).parent.parent
DATA_DIR = ROOT / "all_data"
TICK_DIR = ROOT / "tickers"
LOG_FILE = Path(__file__).parent / "download_failed.log"
MARKETS  = ["sp500", "europe", "crypto", "poland", "currencies", "indexes"]
if len(sys.argv) > 1:
    MARKETS = [m for m in sys.argv[1:] if m in MARKETS]


# ──────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────

def read_tickers(area: str) -> List[str]:
    path = TICK_DIR / f"{area}.txt"
    if not path.exists():
        print(f"  [WARN] {path} not found — skipping {area}")
        return []
    return [t.strip() for t in path.read_text(encoding="utf-8").splitlines() if t.strip()]


def _normalize_date(df: pd.DataFrame) -> None:
    if "Datetime" in df.columns and "Date" not in df.columns:
        df.rename(columns={"Datetime": "Date"}, inplace=True)


def download_batch(symbols: List[str], start: str) -> Dict[str, pd.DataFrame]:
    """Download a batch of symbols in one request. Returns {symbol: DataFrame}."""
    raw = yf.download(
        symbols,
        start=start,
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
            if sym not in available:
                continue
            df = raw[sym].dropna(how="all").copy()
            if df.empty:
                continue
            df.reset_index(inplace=True)
            _normalize_date(df)
            results[sym] = df
    else:
        # Single-ticker fallback — yfinance returns flat columns
        if len(symbols) == 1:
            df = raw.dropna(how="all").copy()
            if not df.empty:
                df.reset_index(inplace=True)
                _normalize_date(df)
                results[symbols[0]] = df

    return results


def save(df: pd.DataFrame, path: Path) -> None:
    df.sort_values("Date", inplace=True)
    df.drop_duplicates(subset=["Date"], keep="last", inplace=True)
    df.tail(N_CANDLES).to_csv(path, index=False)


# ──────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────

failed: List[str] = []
total_ok   = 0
total_skip = 0

print(f"\n{'='*54}")
print(f"  TomStocks data: download  —  last {N_CANDLES} candles")
print(f"  From {START_DATE}  |  batch size: {BATCH_SIZE}")
print(f"{'='*54}\n")

for area in MARKETS:
    tickers  = read_tickers(area)
    area_dir = DATA_DIR / f"data_{area}_1d"
    area_dir.mkdir(parents=True, exist_ok=True)

    to_download = [t for t in tickers if OVERWRITE or not (area_dir / f"{t}.csv").exists()]
    skipped     = len(tickers) - len(to_download)
    total_skip += skipped

    print(f"[{area}]  {len(to_download)} to download  ({skipped} already exist)")

    batches = [to_download[i:i + BATCH_SIZE] for i in range(0, len(to_download), BATCH_SIZE)]

    for batch in tqdm(batches, desc=f"  {area}", unit="batch"):
        batch_results: Dict[str, pd.DataFrame] = {}

        for attempt in range(1, RETRIES + 1):
            try:
                batch_results = download_batch(batch, START_DATE)
                break
            except Exception as e:
                tqdm.write(f"  [WARN] attempt {attempt}/{RETRIES} failed: {e}")
                if attempt < RETRIES:
                    time.sleep(RETRY_DELAY)

        for sym in batch:
            if sym not in batch_results:
                failed.append(f"{area}/{sym}")
                continue
            save(batch_results[sym], area_dir / f"{sym}.csv")
            total_ok += 1

        time.sleep(REQUEST_DELAY)

print(f"\n{'='*54}")
print(f"  Downloaded : {total_ok}")
print(f"  Skipped    : {total_skip}  (already exist, OVERWRITE=False)")
print(f"  Failed     : {len(failed)}")
print(f"{'='*54}")

if failed:
    LOG_FILE.write_text("\n".join(failed), encoding="utf-8")
    print(f"\n  Failed tickers logged to: {LOG_FILE.name}")
    print("  Re-run with OVERWRITE=True or check those symbols manually.")
else:
    print("\n  All tickers downloaded successfully.")
