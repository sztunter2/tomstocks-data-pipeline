"""Fetch fundamental data from yfinance for all equities (sp500, poland, europe).

Outputs
  fundamentals/<area>/<symbol>.json  everything yfinance has for the ticker:
      info (~180 fields), annual + quarterly income / balance / cash-flow statements (~5y / ~6q),
      earnings dates with EPS estimate / reported / surprise (~12y), earnings history,
      dividends + splits (full history), analyst recommendations, upgrades/downgrades,
      price targets, earnings / revenue estimates, EPS trend + revisions, growth estimates,
      holders, insider transactions, calendar, and `snapshots` - one row of the key
      forward-looking numbers per refresh, kept across refreshes so their history builds up.
  fundamentals.csv  one summary row per ticker, rebuilt from the JSON files every run.

Each JSON carries its own `updated` time. A run refreshes, for at most TIME_BUDGET_MIN minutes:
first companies never fetched, then those that published earnings since their last fetch, then any
older than MAX_AGE_DAYS, oldest first; the rest continues next run, so the daily pipeline stays fast.
Tickers Yahoo has nothing for are not retried for MAX_AGE_DAYS; tickers in the price quarantine
(ticker_health.py) are skipped. A failed fetch keeps the previous JSON, and a single dataset Yahoo
failed to return (it answers 401 "Invalid Crumb" now and then) keeps its previous value.
yfinance's own error lines are counted and summarised at the end instead of printed one by one.

Usage:
    python fetch_fundamentals.py              # refresh stale tickers for up to TIME_BUDGET_MIN minutes
    python fetch_fundamentals.py --minutes 20 # same with another time limit
    python fetch_fundamentals.py --all        # refresh everything, no age or time limit
    python fetch_fundamentals.py AAPL PKN.WA  # refresh only these symbols
    python fetch_fundamentals.py --csv-only   # just rebuild fundamentals.csv
"""
import collections
import json
import logging
import math
import re
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.fundamenty import eps_ttm_points, pe_series  # noqa: E402
import ticker_health  # noqa: E402

ROOT     = Path(__file__).resolve().parent.parent
DETAIL_DIR = ROOT / "fundamentals"
OUT_FILE   = ROOT / "fundamentals.csv"
LOG_FILE   = Path(__file__).parent / "fundamentals_failed.log"
AREAS      = ("sp500", "poland", "europe")   # first wins for symbols listed twice

MAX_AGE_DAYS    = 7
TIME_BUDGET_MIN = 8      # per run; a ticker takes ~3-5 s, so ~150-250 tickers per run
WORKERS         = 4
NO_DATA_FILE    = Path(__file__).parent / "fundamentals_no_data.json"   # {symbol: last failed fetch}
RETRIES      = 2
MAX_ROWS     = {"upgrades_downgrades": 200, "insider_transactions": 100}

# fundamentals.csv column -> yfinance .info key
CSV_INFO = {
    "name":               "shortName",
    "sector":             "sector",
    "industry":           "industry",
    "country":            "country",
    "employees":          "fullTimeEmployees",
    "currency":           "currency",
    "financial_currency": "financialCurrency",
    "price":              "currentPrice",
    "market_cap":         "marketCap",
    "enterprise_value":   "enterpriseValue",
    "pe":                 "trailingPE",
    "forward_pe":         "forwardPE",
    "peg":                "trailingPegRatio",
    "pb":                 "priceToBook",
    "ps":                 "priceToSalesTrailing12Months",
    "ev_ebitda":          "enterpriseToEbitda",
    "ev_revenue":         "enterpriseToRevenue",
    "eps":                "trailingEps",
    "forward_eps":        "forwardEps",
    "book_value":         "bookValue",
    "div_yield":          "dividendYield",       # percent
    "div_rate":           "dividendRate",
    "payout_ratio":       "payoutRatio",         # fraction
    "gross_margin":       "grossMargins",        # fractions from here...
    "operating_margin":   "operatingMargins",
    "profit_margin":      "profitMargins",
    "roe":                "returnOnEquity",
    "roa":                "returnOnAssets",
    "revenue_growth":     "revenueGrowth",
    "earnings_growth":    "earningsGrowth",      # ...to here
    "revenue":            "totalRevenue",
    "ebitda":             "ebitda",
    "free_cashflow":      "freeCashflow",
    "operating_cashflow": "operatingCashflow",
    "total_cash":         "totalCash",
    "total_debt":         "totalDebt",
    "debt_to_equity":     "debtToEquity",        # percent
    "current_ratio":      "currentRatio",
    "quick_ratio":        "quickRatio",
    "shares_outstanding": "sharesOutstanding",
    "float_shares":       "floatShares",
    "insiders_pct":       "heldPercentInsiders",     # fraction
    "institutions_pct":   "heldPercentInstitutions", # fraction
    "short_pct_float":    "shortPercentOfFloat",     # fraction
    "short_ratio":        "shortRatio",
    "beta":               "beta",
    "high_52w":           "fiftyTwoWeekHigh",
    "low_52w":            "fiftyTwoWeekLow",
    "change_52w":         "52WeekChange",        # fraction
    "avg_50d":            "fiftyDayAverage",
    "avg_200d":           "twoHundredDayAverage",
    "recommendation":     "recommendationKey",
    "recommendation_mean": "recommendationMean", # 1 strong buy .. 5 sell
    "analysts":           "numberOfAnalystOpinions",
    "target_price":       "targetMeanPrice",
    "target_high":        "targetHighPrice",
    "target_low":         "targetLowPrice",
}
CSV_DERIVED = ["upside_pct", "last_earnings", "last_eps_surprise_pct", "next_earnings", "next_earnings_time",
               "next_eps_estimate", "beats", "reports", "avg_surprise_pct", "avg_move_pct",
               "ex_dividend", "pe_hist_median", "updated"]
TRACK_REPORTS = 8   # beats / avg surprise / avg move over the last N reports
CSV_COLUMNS = ["symbol", "area", *CSV_INFO, *CSV_DERIVED]
INT_COLUMNS = ["beats", "reports", "employees", "market_cap", "enterprise_value", "revenue", "ebitda", "free_cashflow",
               "operating_cashflow", "total_cash", "total_debt", "shares_outstanding",
               "float_shares", "analysts"]
SNAPSHOT_KEYS = {
    "price": "currentPrice", "pe": "trailingPE", "forward_pe": "forwardPE", "peg": "trailingPegRatio",
    "eps": "trailingEps", "forward_eps": "forwardEps", "target_price": "targetMeanPrice",
    "target_high": "targetHighPrice", "target_low": "targetLowPrice", "analysts": "numberOfAnalystOpinions",
    "recommendation_mean": "recommendationMean", "short_pct_float": "shortPercentOfFloat",
    "institutions_pct": "heldPercentInstitutions", "market_cap": "marketCap",
}


# ── JSON-safe conversion ───────────────────────────────────────────────────────
def _num(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str):
        return None if v.lower() in ("infinity", "-infinity", "nan") else v
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()[:10] if v == v else None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if math.isnan(f) or math.isinf(f):
        return None
    if f.is_integer() and abs(f) < 2**53:
        return int(f)
    return float(f"{f:.6g}")


def _key(k):
    if isinstance(k, (pd.Timestamp, datetime)):
        return k.isoformat()[:10]
    return str(k)


def _jsonable(v):
    if isinstance(v, dict):
        return {_key(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if hasattr(v, "isoformat") and not isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()                      # datetime.date
    return _num(v)


def statement(df):
    """Financial statement -> {dates: [...newest first], rows: {line item: [values]}}."""
    if df is None or df.empty:
        return None
    df = df.dropna(how="all")
    return {"dates": [_key(c) for c in df.columns],
            "rows": {str(k): [_num(v) for v in r] for k, r in df.iterrows()}}


def records(df, limit=None, index_name="date"):
    """DataFrame -> list of row dicts (index included as `index_name`), snake_case columns."""
    if df is None or getattr(df, "empty", True):
        return None
    if isinstance(df, pd.Series):
        df = df.to_frame(df.name or "value")
    if limit:
        df = df.head(limit)
    df = df.reset_index()
    df.columns = [index_name if i == 0 else
                  str(c).strip().lower().replace(" ", "_").replace("(%)", "_pct").replace("%", "pct")
                  for i, c in enumerate(df.columns)]
    return [{k: _num(v) for k, v in row.items()} for row in df.to_dict("records")]


def series(s):
    """Dividends / splits -> [[date, value], ...] oldest first."""
    if s is None or s.empty:
        return None
    return [[_key(i), _num(v)] for i, v in s.items()]


# ── Yahoo error messages ───────────────────────────────────────────────────────
class YahooLog(logging.Handler):
    """Counts what yfinance logs (it swallows HTTP errors and returns nothing) instead of printing each line,
    and remembers per thread whether a temporary error (401 crumb, 429 rate limit, 5xx) was among them."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.counts = collections.Counter()
        self.samples = []
        self._local = threading.local()
        self._lock = threading.Lock()

    def emit(self, record):
        msg = record.getMessage()
        m = re.search(r"HTTP Error (\d{3})", msg)
        code = m.group(1) if m else None
        temporary = code in ("401", "429") or (code or "")[:1] == "5" or "Too Many Requests" in msg
        if temporary:
            self._local.temporary = True
        if code == "404" or "may be delisted" in msg:
            kind = "no data for the ticker"
        elif code:
            kind = f"HTTP {code}" + (" (temporary)" if temporary else "")
        else:
            kind = "other"
        with self._lock:
            self.counts[kind] += 1
            if kind == "other" and len(self.samples) < 5:
                self.samples.append(msg[:200])

    def mark(self):
        self._local.temporary = False

    def temporary_since_mark(self):
        return getattr(self._local, "temporary", False)

    def summary(self):
        return ", ".join(f"{n} x {k}" for k, n in self.counts.most_common())


YLOG = YahooLog()
_yf_logger = logging.getLogger("yfinance")
_yf_logger.addHandler(YLOG)
_yf_logger.propagate = False
kept_datasets = 0     # datasets Yahoo didn't return this time, kept from the previous fetch


def _has_figures(info):
    return any(info.get(k) is not None for k in ("marketCap", "trailingPE", "forwardPE", "priceToBook"))


# ── Fetch ──────────────────────────────────────────────────────────────────────
def _try(fn):
    try:
        return fn()
    except Exception:
        return None


def fetch_one(symbol):
    """All datasets of symbol; {} when Yahoo answers but has no company figures (ETF, delisted, ...);
    None when it couldn't be reached (rate limit, network) - then it's simply retried next run."""
    info = None
    for attempt in range(RETRIES + 1):
        YLOG.mark()
        try:
            t = yf.Ticker(symbol)
            info = t.info or {}
            # no figures after a 401 / 429 means Yahoo refused, not that the company has none: try again
            if _has_figures(info) or not YLOG.temporary_since_mark():
                break
            info = None
        except Exception:
            info = None
        if attempt < RETRIES:
            time.sleep(5 * (attempt + 1))
    if info is None:
        return None
    if not info or info.get("quoteType") not in (None, "EQUITY"):
        return {}
    if not _has_figures(info):
        return {}

    ed = _try(lambda: t.get_earnings_dates(limit=100))
    if ed is not None and not ed.empty:
        ed = ed.sort_index(ascending=False)
        ed.index = ed.index.strftime("%Y-%m-%d %H:%M")
        ed.columns = ["eps_estimate", "reported_eps", "surprise_pct"][:len(ed.columns)]

    return {
        "symbol": symbol,
        "info": _jsonable(info),
        "income_annual":     _try(lambda: statement(t.income_stmt)),
        "income_quarterly":  _try(lambda: statement(t.quarterly_income_stmt)),
        "balance_annual":    _try(lambda: statement(t.balance_sheet)),
        "balance_quarterly": _try(lambda: statement(t.quarterly_balance_sheet)),
        "cashflow_annual":   _try(lambda: statement(t.cashflow)),
        "cashflow_quarterly": _try(lambda: statement(t.quarterly_cashflow)),
        "earnings_dates":    _try(lambda: records(ed)),
        "earnings_history":  _try(lambda: records(t.earnings_history, index_name="quarter")),
        "dividends":         _try(lambda: series(t.dividends)),
        "splits":            _try(lambda: series(t.splits)),
        "recommendations":   _try(lambda: records(t.recommendations, index_name="row")),
        "upgrades_downgrades": _try(lambda: records(t.upgrades_downgrades, MAX_ROWS["upgrades_downgrades"])),
        "price_targets":     _try(lambda: _jsonable(t.analyst_price_targets)),
        "earnings_estimate": _try(lambda: records(t.earnings_estimate, index_name="period")),
        "revenue_estimate":  _try(lambda: records(t.revenue_estimate, index_name="period")),
        "eps_trend":         _try(lambda: records(t.eps_trend, index_name="period")),
        "eps_revisions":     _try(lambda: records(t.eps_revisions, index_name="period")),
        "growth_estimates":  _try(lambda: records(t.growth_estimates, index_name="period")),
        "major_holders":     _try(lambda: records(t.major_holders, index_name="key")),
        "institutional_holders": _try(lambda: records(t.institutional_holders, index_name="row")),
        "mutualfund_holders": _try(lambda: records(t.mutualfund_holders, index_name="row")),
        "insider_transactions": _try(lambda: records(t.insider_transactions,
                                                     MAX_ROWS["insider_transactions"], index_name="row")),
        "calendar":          _try(lambda: _jsonable(t.calendar)),
    }


# ── Files ──────────────────────────────────────────────────────────────────────
def symbols_by_area():
    out = {}
    for area in AREAS:
        d = ROOT / "all_data" / f"data_{area}_1d"
        for f in (sorted(d.glob("*.csv")) if d.exists() else []):
            out.setdefault(f.stem, area)
    return out


def detail_path(symbol, area):
    return DETAIL_DIR / area / f"{symbol}.json"


def load_detail(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_detail(symbol, area, data, now):
    path = detail_path(symbol, area)
    path.parent.mkdir(parents=True, exist_ok=True)
    old = load_detail(path) or {}
    global kept_datasets
    for k, v in old.items():      # a dataset Yahoo returned before but not now: most often a refused request
        if v is not None and k in data and data[k] is None:
            data[k] = v
            kept_datasets += 1
    today = now[:10]
    snap = {"date": today, **{k: _num(data["info"].get(v)) for k, v in SNAPSHOT_KEYS.items()},
            "recommendation": data["info"].get("recommendationKey")}
    snaps = [s for s in old.get("snapshots") or [] if s.get("date") != today] + [snap]
    data = {"symbol": symbol, "area": area, "updated": now, **data, "snapshots": snaps}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# ── Summary CSV ────────────────────────────────────────────────────────────────
def _earnings_summary(d):
    rows = d.get("earnings_dates") or []
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    past = [r for r in rows if r.get("reported_eps") is not None and r["date"][:10] <= today]
    future = sorted((r for r in rows if r["date"][:10] > today), key=lambda r: r["date"])
    last = max(past, key=lambda r: r["date"]) if past else None
    return {
        "last_earnings":         last["date"][:10] if last else None,
        "last_eps_surprise_pct": last.get("surprise_pct") if last else None,
        "next_earnings":         future[0]["date"][:10] if future else None,
        # New York time as Yahoo lists it ("16:00" = after the close); empty when unknown
        "next_earnings_time":    (future[0]["date"][11:16] or None) if future else None,
        "next_eps_estimate":     future[0].get("eps_estimate") if future else None,
    }


def daily_prices(symbol, area):
    """Daily Close by date (naive DatetimeIndex) from all_data, or None."""
    p = ROOT / "all_data" / f"data_{area}_1d" / f"{symbol}.csv"
    try:
        px = pd.read_csv(p, usecols=["Date", "Close"])
    except Exception:
        return None
    px.index = pd.DatetimeIndex(pd.to_datetime(px.pop("Date"), utc=True, errors="coerce")).tz_localize(None).normalize()
    px = px[~px.index.isna()].sort_index()
    return px if len(px) else None


def pe_hist_median(d, px):
    if px is None:
        return None
    pe = pe_series(px.index, px["Close"], eps_ttm_points(d)).dropna()
    return _num(round(float(pe.median()), 2)) if len(pe) > 60 else None


def earnings_track(d, px):
    """Over the last TRACK_REPORTS reports: how many beat the estimate, the average surprise and the average
    size of the first session's move (a report after noon New York time moves the next session)."""
    reps = sorted((r for r in d.get("earnings_dates") or [] if r.get("reported_eps") is not None),
                  key=lambda r: r["date"])[-TRACK_REPORTS:]
    surprises = [r["surprise_pct"] for r in reps if r.get("surprise_pct") is not None]
    moves = []
    if px is not None:
        dates = px.index
        for r in reps:
            day = pd.Timestamp(r["date"][:10])
            after_noon = r["date"][11:13].isdigit() and int(r["date"][11:13]) >= 12
            i = dates.searchsorted(day, side="right" if after_noon else "left")
            if 0 < i < len(dates):
                moves.append(abs(px["Close"].iloc[i] / px["Close"].iloc[i - 1] - 1) * 100)
    return {
        "beats":            sum(1 for x in surprises if x > 0) if surprises else None,
        "reports":          len(surprises) or None,
        "avg_surprise_pct": round(sum(surprises) / len(surprises), 2) if surprises else None,
        "avg_move_pct":     round(sum(moves) / len(moves), 2) if moves else None,
    }


def build_csv(universe):
    rows = []
    for sym, area in universe.items():
        d = load_detail(detail_path(sym, area))
        if not d:
            continue
        info = d.get("info") or {}
        row = {"symbol": sym, "area": area, **{c: info.get(k) for c, k in CSV_INFO.items()}}
        if row["peg"] is None:
            row["peg"] = info.get("pegRatio")
        # shortName is a placeholder for many Warsaw stocks ("PKO C.XWAR PLN"); longName is the real one
        row["name"] = info.get("longName") or info.get("shortName")
        price, target = row["price"], row["target_price"]
        row["upside_pct"] = (round((target / price - 1) * 100, 2)
                             if isinstance(price, (int, float)) and isinstance(target, (int, float)) and price
                             else None)
        row.update(_earnings_summary(d))
        exd = info.get("exDividendDate")
        row["ex_dividend"] = (datetime.fromtimestamp(exd, tz=timezone.utc).strftime("%Y-%m-%d")
                              if isinstance(exd, (int, float)) else None)
        px = daily_prices(sym, area)
        row["pe_hist_median"] = pe_hist_median(d, px)
        row.update(earnings_track(d, px))
        row["updated"] = d.get("updated")
        rows.append({k: _num(v) if not isinstance(v, str) else v for k, v in row.items()})
    out = pd.DataFrame(rows, columns=CSV_COLUMNS).sort_values(["area", "symbol"])
    for col in INT_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").round().astype("Int64")
    out.to_csv(OUT_FILE, index=False, float_format="%.6g")
    return len(out)


def remove_orphans(universe):
    for p in DETAIL_DIR.glob("*/*.json"):
        if universe.get(p.stem) != p.parent.name:
            p.unlink()


# ── Main ───────────────────────────────────────────────────────────────────────
def fetch_until(todo, deadline):
    """Fetches todo in order on WORKERS threads until done or past deadline (time.monotonic);
    yields (symbol, data or None) as they finish."""
    it, lock, out = iter(todo), threading.Lock(), []
    done = threading.Condition()

    def worker():
        while deadline is None or time.monotonic() < deadline:
            with lock:
                sym = next(it, None)
            if sym is None:
                break
            data = fetch_one(sym)
            with done:
                out.append((sym, data))
                done.notify()

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(WORKERS)]
    for t in threads:
        t.start()
    while True:
        with done:
            while not out and any(t.is_alive() for t in threads):
                done.wait(1)
            batch, out[:] = list(out), []
        yield from batch
        if not batch and not any(t.is_alive() for t in threads):
            break


def main():
    args     = sys.argv[1:]
    full     = "--all" in args
    csv_only = "--csv-only" in args
    minutes  = TIME_BUDGET_MIN
    if "--minutes" in args:
        i = args.index("--minutes")
        minutes = float(args[i + 1])
        args = args[:i] + args[i + 2:]
    explicit = [a for a in args if not a.startswith("--")]

    universe = symbols_by_area()
    DETAIL_DIR.mkdir(exist_ok=True)
    remove_orphans(universe)
    try:
        no_data = json.loads(NO_DATA_FILE.read_text(encoding="utf-8"))
    except Exception:
        no_data = {}
    now = pd.Timestamp.now(tz="UTC")

    if csv_only:
        todo = []
    elif explicit:
        todo = [s for s in explicit if s in universe]
    else:
        today = now.strftime("%Y-%m-%d")

        def age(s):
            """Days since the last fetch; a company that reported since then counts as 'very old' (just after
            the ones never fetched), so new EPS reaches the charts within a day or two of a report."""
            d = load_detail(detail_path(s, universe[s]))
            t = pd.to_datetime((d or {}).get("updated") or no_data.get(s), utc=True, errors="coerce")
            if t is None or pd.isna(t):
                return float("inf")
            fetched = t.strftime("%Y-%m-%d")
            if any(fetched < (e.get("date") or "")[:10] < today for e in (d or {}).get("earnings_dates") or []):
                return 1e6
            return (now - t).total_seconds() / 86400

        ages = {s: age(s) for s in universe}
        health = ticker_health.load()
        dead = {s for s, a in universe.items() if s in ticker_health.quarantined(health, a)}
        todo = sorted((s for s in universe if s not in dead and (full or ages[s] >= MAX_AGE_DAYS)),
                      key=ages.get, reverse=True)

    deadline = None if (full or explicit or not todo) else time.monotonic() + minutes * 60
    print(f"fundamentals: {len(universe)} equities, {len(todo)} to refresh"
          + (f" (up to {minutes:g} min, the rest next run)" if deadline else ""))
    ok, failed = 0, []
    stamp = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if todo:
        for sym, data in tqdm(fetch_until(todo, deadline), total=len(todo), desc="fundamentals"):
            if data:
                try:      # e.g. CON.DE -> reserved file name on Windows
                    save_detail(sym, universe[sym], data, stamp())
                    ok += 1
                    no_data.pop(sym, None)
                    continue
                except OSError as e:
                    print(f"  cannot save {sym}: {e}")
            failed.append(sym)
            if data is not None:      # Yahoo answered without figures: don't ask again for a while
                no_data[sym] = stamp()
        LOG_FILE.write_text("".join(f"{s}\n" for s in failed), encoding="utf-8")
        NO_DATA_FILE.write_text(json.dumps({s: t for s, t in no_data.items() if s in universe}, indent=0),
                                encoding="utf-8")

    n = build_csv(universe)
    left = len(todo) - ok - len(failed)
    print(f"saved {OUT_FILE} ({n} rows); {ok} refreshed, {len(failed)} without data"
          + (f", {left} left for the next run" if left > 0 else ""))
    if kept_datasets:
        print(f"{kept_datasets} datasets Yahoo did not return were kept from the previous fetch")
    if YLOG.counts:
        print(f"Yahoo messages: {YLOG.summary()}")
        for s in YLOG.samples:
            print(f"  {s}")


if __name__ == "__main__":
    main()
