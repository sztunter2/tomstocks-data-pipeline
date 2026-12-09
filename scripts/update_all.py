import sys
import time
import yfinance as yf
import pandas as pd
from pathlib import Path
from datetime import datetime, timedelta
from typing import List, Dict
from tqdm import tqdm
import pandas_market_calendars as mcal
import pytz

import ticker_health

ROOT   = Path(__file__).parent.parent
DATA_DIR = ROOT / "all_data"

OVERWRITE_DAYS = 5
FULL_BATCH     = 50    # tickers per request when downloading full histories
# Stored and freshly downloaded closes of the same days differing by more than this (median over the overlap)
# mean Yahoo rescaled the past (a split, a correction): the ticker's whole history is downloaded again
RESCALE_TOLERANCE = 0.01
FULL_REDOWNLOAD = "--full" in sys.argv   # one-off: download every ticker's full history again
BATCH_SIZE     = 200   # short date range -> big batches are fine and save round trips
REQUEST_DELAY  = 1.5   # seconds between batch requests
RETRY_DELAY    = 5
RETRIES        = 2
LOG_FILE       = Path(__file__).parent / "update_failed.log"


def read_tickers(area: str) -> List[str]:
    path = ROOT / "tickers" / f"{area}.txt"
    if not path.exists():
        print(f"WARNING: {path} not found — skipping {area}")
        return []
    return [t.strip() for t in path.read_text(encoding="utf-8").splitlines() if t.strip()]


def latest_safe_trading_date(area):
    now = datetime.now(pytz.utc)
    if area.lower() == "sp500":
        cal      = mcal.get_calendar("NYSE")
        today    = pd.Timestamp(now.date())
        schedule = cal.schedule(start_date=today - timedelta(days=7), end_date=today)
        closed   = schedule[schedule["market_close"] < now]
        return closed.index[-1].normalize() if not closed.empty else schedule.index[-2].normalize()
    elif area.lower() == "europe":
        d = pd.Timestamp(now.date())
        while d.weekday() >= 5:
            d -= pd.Timedelta(days=1)
        return d.normalize()
    elif area.lower() == "crypto":
        return pd.Timestamp(now.date()).normalize()
    elif area.lower() in ("poland", "currencies", "indexes"):
        d = pd.Timestamp(now.date())
        while d.weekday() >= 5:
            d -= pd.Timedelta(days=1)
        return d.normalize()
    else:
        raise ValueError(f"Unknown area: {area}")


def _normalize_date(df: pd.DataFrame) -> None:
    if "Datetime" in df.columns and "Date" not in df.columns:
        df.rename(columns={"Datetime": "Date"}, inplace=True)


def download_batch(symbols: List[str], start_str, end_date) -> Dict[str, pd.DataFrame]:
    """Daily bars up to end_date, from start_str (None = the full history)."""
    raw = yf.download(
        symbols,
        **({"period": "max"} if start_str is None else {"start": start_str}),
        end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"),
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
        if len(symbols) == 1:
            df = raw.dropna(how="all").copy()
            if not df.empty:
                df.reset_index(inplace=True)
                _normalize_date(df)
                results[symbols[0]] = df

    return results


def rescaled(df_existing: pd.DataFrame, df_new: pd.DataFrame) -> bool:
    """True when the stored closes of the days both cover differ from the fresh ones (median ratio off by more
    than RESCALE_TOLERANCE): Yahoo rescaled the past (split, correction), so the stored history is stale."""
    old = df_existing.assign(Date=pd.to_datetime(df_existing["Date"]).dt.normalize()).set_index("Date")["Close"]
    new = df_new.assign(Date=pd.to_datetime(df_new["Date"]).dt.normalize()).set_index("Date")["Close"]
    old = pd.to_numeric(old, errors="coerce")
    new = pd.to_numeric(new, errors="coerce")
    both = old.index.intersection(new.index)
    if len(both) == 0:
        return False
    ratio = (new[both].groupby(level=0).last() / old[both].groupby(level=0).last()).replace([float("inf")], float("nan")).dropna()
    return not ratio.empty and abs(ratio.median() - 1) > RESCALE_TOLERANCE


def download_full(symbols: List[str], end_date) -> Dict[str, pd.DataFrame]:
    """Full daily histories, FULL_BATCH tickers a request, with the usual retries."""
    out: Dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), FULL_BATCH):
        part = symbols[i:i + FULL_BATCH]
        for attempt in range(1, RETRIES + 1):
            try:
                out.update(download_batch(part, None, end_date))
                break
            except Exception as e:
                tqdm.write(f"  [WARN] full download attempt {attempt}/{RETRIES} failed: {e}")
                if attempt < RETRIES:
                    time.sleep(RETRY_DELAY)
        time.sleep(REQUEST_DELAY)
    return out


# ──────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────

failed: List[str] = []
health = ticker_health.load()
outages: List[str] = []
areas_run = 0

for area in ['sp500', 'europe', 'crypto', 'poland', 'currencies', 'indexes']:
    # tickers Yahoo has had nothing for (delisted, renamed) sit in quarantine and are skipped, see ticker_health.py
    lista, skipped = ticker_health.due(health, area, read_tickers(area))
    safe_date = latest_safe_trading_date(area)
    area_failed: List[str] = []
    last_bars: Dict[str, object] = {}

    # Common start for the whole batch — covers worst-case overwrite window for any ticker
    common_start = safe_date - timedelta(days=OVERWRITE_DAYS + 14)

    tqdm.write(f"\n[{area}] {len(lista)} tickers — safe date: {safe_date.date()}"
               + (f" ({len(skipped)} in quarantine skipped)" if skipped else ""))

    area_dir = DATA_DIR / f"data_{area}_1d"
    area_dir.mkdir(parents=True, exist_ok=True)

    batches = [] if FULL_REDOWNLOAD else [lista[i:i + BATCH_SIZE] for i in range(0, len(lista), BATCH_SIZE)]
    # tickers whose stored history no longer matches Yahoo (or all, with --full): full history at the end
    stale: List[str] = list(lista) if FULL_REDOWNLOAD else []

    for batch in tqdm(batches, desc=f"[{area}]", unit="batch"):
        batch_data: Dict[str, pd.DataFrame] = {}

        for attempt in range(1, RETRIES + 1):
            try:
                batch_data = download_batch(batch, common_start.strftime("%Y-%m-%d"), safe_date)
                break
            except Exception as e:
                tqdm.write(f"  [WARN] attempt {attempt}/{RETRIES} failed: {e}")
                if attempt < RETRIES:
                    time.sleep(RETRY_DELAY)

        # a few tickers missing from a batch is often a hiccup: ask for those once more before counting them
        missing = [s for s in batch if s not in batch_data]
        if missing and len(missing) < len(batch):
            time.sleep(REQUEST_DELAY)
            try:
                batch_data.update(download_batch(missing, common_start.strftime("%Y-%m-%d"), safe_date))
            except Exception as e:
                tqdm.write(f"  [WARN] retry of {len(missing)} missing tickers failed: {e}")

        for symbol in batch:
            file_path = area_dir / f"{symbol}.csv"

            if file_path.exists():
                df_existing = pd.read_csv(file_path, parse_dates=["Date"])
                df_existing = df_existing.dropna(subset=["Date", "Close"])
            else:
                df_existing = pd.DataFrame(
                    columns=["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]
                )

            last_file_date = (
                df_existing["Date"].max().normalize()
                if not df_existing.empty
                else pd.Timestamp("1990-01-01")
            )

            if symbol not in batch_data:
                area_failed.append(symbol)
                last_bars[symbol] = last_file_date.date() if not df_existing.empty else None
                continue

            df_new = batch_data[symbol]

            if not df_existing.empty and rescaled(df_existing, df_new):
                stale.append(symbol)
                continue

            if df_new["Date"].max().normalize() <= last_file_date:
                continue  # already up to date

            start_cutoff = last_file_date - timedelta(days=OVERWRITE_DAYS)
            df_keep      = df_existing[df_existing["Date"] < start_cutoff]
            df_updated   = pd.concat([df_keep, df_new], ignore_index=True)
            df_updated.drop_duplicates(subset=["Date"], keep="last", inplace=True)
            df_updated.sort_values("Date", inplace=True)
            df_updated.to_csv(file_path, index=False)

        time.sleep(REQUEST_DELAY)

    if stale:
        if not FULL_REDOWNLOAD:
            tqdm.write(f"  stored prices moved (split / correction), downloading full history: {', '.join(stale)}")
        full = download_full(stale, safe_date)
        for symbol in stale:
            if symbol in full:
                full[symbol].to_csv(area_dir / f"{symbol}.csv", index=False)
            elif symbol not in area_failed:
                # keeps the stored file; counts as a failed ticker this run
                area_failed.append(symbol)
                path = area_dir / f"{symbol}.csv"
                last_bars[symbol] = (pd.read_csv(path, usecols=["Date"])["Date"].pipe(pd.to_datetime).max().date()
                                     if path.exists() else None)

    if lista:
        areas_run += 1
        res = ticker_health.record(health, area, lista, area_failed, last_bars)
        ticker_health.save(health)
        if res["outage"]:
            outages.append(area)
            tqdm.write(f"  [WARN] {len(area_failed)} of {len(lista)} tickers failed: Yahoo or network problem, "
                       f"not counted towards quarantine")
        if res["new"]:
            tqdm.write(f"  quarantined (no data from Yahoo): {', '.join(res['new'])}")
        if res["restored"]:
            tqdm.write(f"  back from quarantine: {', '.join(res['restored'])}")
        in_quarantine = ticker_health.quarantined(health, area)
        failed += [f"{area}/{s}" for s in area_failed if s not in in_quarantine]

# always rewritten, so an empty file means last run had no failures (quarantined tickers are not listed)
LOG_FILE.write_text("\n".join(failed), encoding="utf-8")
if failed:
    print(f"\nFailed tickers ({len(failed)}) logged to: {LOG_FILE.name}")
else:
    print("\nAll tickers updated successfully.")
total_q = sum(1 for e in health.values() if e.get("quarantined"))
if total_q:
    print(f"In quarantine: {total_q} tickers ({ticker_health.FILE.name})")
if areas_run and len(outages) == areas_run:
    sys.exit("ERROR: no area could be updated - Yahoo or the network is down.")
