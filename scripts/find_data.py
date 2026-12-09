"""
Builds data-pipeline/data_<area>/<symbol>_{1d,1w,1M}.csv (OHLCV + signal / bull_patterns / bear_patterns)
and signals.csv from all_data/. Symbols are processed in parallel worker processes.
Optional args:  python find_data.py [areas...] [--workers N] [--out DIR]
"""
import os
import glob
import sys
import json
import numpy as np
import pandas as pd
from tqdm import tqdm
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from concurrent.futures import ProcessPoolExecutor

from core.ladowanie_danych import add_indicators, load_symbol_data_safe, daily_to_weekly
from core.dodanie_formacji import add_candle_patterns
from core.fundamenty import load_fundamentals, fundamental_columns
from core.sygnaly import CANDLE_BLOCK, apply_downtrend, pattern_filter, strength_column, strength_settings, rules_text
from core.sila_v2 import strength_v2, thresholds, settings as v2_settings
from odbicie.mackowe_sygnaly import mackowe_sygnaly
from odbicie.odbicie_atr import generate_odbicie_atr_entries

# ── Load config ────────────────────────────────────────────────────────────────
with open(ROOT / "config" / "settings.json", encoding="utf-8") as f:
    cfg = json.load(f)

data_cfg   = cfg["data"]
signal_cfg = cfg["signals"]
entry_cfg  = cfg["entries"]
strength_cfg = cfg.get("strength", {})
v2_cfg       = cfg.get("strength_v2", {})
V2           = bool(v2_cfg.get("enabled"))
if V2:
    from core.sila_v2 import settings as _v2_settings
    v2_cfg = _v2_settings()
tail_rows  = cfg["output"]["tail_rows"]

output_dir = ROOT
AREAS      = ["sp500", "crypto", "europe", "poland", "currencies", "indexes"]


# ── Last signals summary ───────────────────────────────────────────────────────
def _index_pos(index, label):
    loc = index.get_loc(label)
    if isinstance(loc, slice):
        return loc.stop - 1
    if isinstance(loc, np.ndarray):
        positions = np.flatnonzero(loc) if loc.dtype == bool else loc
        return int(positions.max()) if positions.size else -1
    return int(loc)


def last_signals_record(symbol, interval, df, signal_col="bull_patterns"):
    """Row of signals.csv: the last 5 signal candles of one symbol/interval."""
    signals_list, candles_list, strength_list = [], [], []
    if df is not None and len(df) > 0:
        df_sig = df[df[signal_col].apply(
            lambda x: len(x) > 0 if isinstance(x, list) else False
        )]
        for idx, row in df_sig.tail(5).iterrows():
            pos = _index_pos(df.index, idx)
            if pos >= 0:
                candles_list.append(len(df) - pos)
                s = row[signal_col]
                signals_list.append(", ".join(s) if isinstance(s, list) else str(s))
                strength_list.append(int(row["strength"]) if "strength" in row.index else 0)
    return {
        "ticker": symbol, "interval": interval,
        "signal": signals_list or None,
        "candles_from_last": candles_list or None,
        # Strength 1-5 of each listed candle's signals (core/sygnaly.py; added Nov 2026, older files lack it)
        "strength": strength_list or None,
    }


# ── Column sets ────────────────────────────────────────────────────────────────
signal_cols  = ["hammer", "inverted_hammer", "engulfing", "piercing_line"]
# Bearish signals (red arrows above the candle): these patterns (engulfing < 0 = bearish engulfing) on a bar with
# VOL_SIGNIFICANT, like the bullish ones, after a rise (RSI(14) >= bear_rsi_min: a reversal pattern needs something
# to reverse), plus RSI_OVERBOUGHT (RSI(14) crossing above rsi_overbought_threshold on that volume). No CMO filter
# (Nov 2026: was CMO > 35 with any volume).
bear_cols    = ["shooting_star", "hanging_man", "dark_cloud_cover", "evening_star", "engulfing"]
ohlcv_cols   = ["Open", "High", "Low", "Close", "Volume"]


def daily_to_monthly(df_daily):
    return df_daily[ohlcv_cols].resample("MS").agg({
        "Open": "first", "High": "max", "Low": "min",
        "Close": "last", "Volume": "sum",
    }).dropna()


def load_full_history(symbol, area, suffix):
    """Full-history weekly/monthly OHLCV bars from all_data/data_<area>_<suffix> (download_interval.py),
    or None when missing (callers fall back to resampling the 2500-candle daily data)."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = load_symbol_data_safe(symbol, str(ROOT / "all_data" / f"data_{area}_{suffix}"))
    if df is None or df.empty:
        return None
    return df[ohlcv_cols].copy()

def daily_to_weekly_bars(df_daily, settings):
    """Fallback weekly OHLCV bars from the daily data (same rules as create_stock_dfs)."""
    week_start = settings.get("week_start", "BASE")
    if week_start != "BASE":
        return daily_to_weekly(df_daily[ohlcv_cols], week_start=week_start)
    return df_daily[ohlcv_cols].resample("W").agg({
        "Open": "first", "High": "max", "Low": "min",
        "Close": "last", "Volume": "sum",
    }).dropna()


def partial_fraction(label, last_day, interval, area):
    """Share of the last bar's trading days already present in the daily data (1.0 = complete).
    Weekly bars are labelled with the week's last day (covers label-6 .. label), monthly bars
    with the month's first day. Crypto counts calendar days, other markets Mon-Fri
    (exchange holidays are not taken into account)."""
    label, last_day = pd.Timestamp(label).normalize(), pd.Timestamp(last_day).normalize()
    if interval == "1w":
        start, end = label - pd.Timedelta(days=6), label
    elif interval == "1M":
        start = label.replace(day=1)
        end   = start + pd.offsets.MonthEnd(0)
    else:
        return 1.0
    if not (start <= last_day < end):
        return 1.0
    one = pd.Timedelta(days=1)
    if area == "crypto":
        done, total = (last_day - start).days + 1, (end - start).days + 1
    else:
        done  = int(np.busday_count(start.date(), (last_day + one).date()))
        total = int(np.busday_count(start.date(), (end + one).date()))
    return done / total if total > 0 and done < total else 1.0


def add_indicators_partial(df, settings, frac):
    """add_indicators, but an incomplete last bar (frac < 1) gets its volume projected to the full
    period (Volume / frac) for the indicators (vol_ratio, VOL_SIGNIFICANT, RSI_OVERSOLD).
    The stored Volume column keeps the real, partial value."""
    if frac >= 1.0 or frac <= 0:
        return add_indicators(df.copy(), settings=settings)
    df  = df.copy()
    vol = df["Volume"].copy()
    df["Volume"] = df["Volume"].astype(float)
    df.iloc[-1, df.columns.get_loc("Volume")] = vol.iloc[-1] / frac
    df = add_indicators(df, settings=settings)
    df["Volume"] = vol
    return df


def pattern_lists(n, names, flags, cond, extras):
    """Per-row lists of the names whose flag is set (only where cond holds), followed by the
    extra names whose own boolean array is set. Same output as a per-row list comprehension,
    but Python only touches the few rows that have something."""
    active = flags & cond[:, None]
    any_row = active.any(axis=1)
    for _, arr in extras:
        any_row = any_row | arr
    out = [[] for _ in range(n)]
    for i in np.flatnonzero(any_row):
        out[i] = [names[j] for j in np.flatnonzero(active[i])] + [nm for nm, arr in extras if arr[i]]
    return out


def write_interval(df, symbol, interval, entry_times, dir_dir, fund=None, area=None, daily=None, partial=False):
    """Adds signal / bull_patterns / bear_patterns / strength / strength_why to an indicator+pattern frame, writes
    the CSV and returns the signals.csv record."""
    n = len(df)
    rebound = np.asarray(df.index.isin(entry_times))
    rsi_hit = ((df["RSI_OVERSOLD"].fillna(0).astype(int) == 1).to_numpy() if "RSI_OVERSOLD" in df.columns
               else np.zeros(n, dtype=bool))
    extras  = [("RSI_OVERSOLD", rsi_hit), ("rebound", rebound)]
    sig_v   = df[signal_cols].to_numpy()
    bear_v  = df[bear_cols].to_numpy()
    vol_ok  = (df["VOL_SIGNIFICANT"] == 1).to_numpy()
    rsi     = df["RSI"]
    ob      = float(data_cfg.get("rsi_overbought_threshold", 70))
    rsi_ob  = ((rsi > ob) & (rsi.shift(1) <= ob) & (rsi > 0)).to_numpy() & vol_ok
    bear_ok = vol_ok & (rsi >= float(data_cfg.get("bear_rsi_min", 0))).to_numpy()
    full    = df

    # One rule (core/sygnaly.py) for the chart (`signal`) and the Signals list / notifications (`bull_patterns`
    # -> signals.csv), so both always show the same signals
    bull_mask = pattern_filter(df)

    fund_cols = fundamental_columns(df.index, fund) if fund else {}
    df = df[ohlcv_cols].copy()
    df["signal"]        = pattern_lists(n, signal_cols, sig_v > 0, bull_mask, extras)
    df["bull_patterns"] = pattern_lists(n, signal_cols, sig_v > 0, bull_mask, extras)
    df["bear_patterns"] = pattern_lists(n, bear_cols, bear_v < 0, bear_ok, [("RSI_OVERBOUGHT", rsi_ob)])
    # Strength 1-5 and its reasons on every signal candle (0 / "" elsewhere); v2 also grades the bearish ones
    if V2:
        (df["strength"], df["strength_why"], df["bear_strength"], df["bear_strength_why"]) = strength_v2(
            full, list(df["signal"]), list(df["bear_patterns"]), symbol=symbol, area=area, interval=interval,
            daily=daily, cfg=v2_cfg)
    else:
        df["strength"], df["strength_why"] = strength_column(
            df, list(df["signal"]), symbol=symbol, area=area, interval=interval, daily=daily, partial_last=partial,
            cfg=strength_cfg)
        df["bear_strength"], df["bear_strength_why"] = 0, ""

    cols = ["Date"] + ohlcv_cols + ["signal", "bull_patterns", "bear_patterns", "strength", "strength_why",
                                    "bear_strength", "bear_strength_why"]
    for col, values in fund_cols.items():   # per-share fundamentals (equities): eps_ttm, dps_ttm, sps, bps
        df[col] = values
        cols.append(col)
    # monthly keeps its whole history; 1d/1w are capped at tail_rows
    out_df = df.reset_index()[cols]
    (out_df if interval == "1M" else out_df.tail(tail_rows)).to_csv(
        dir_dir / f"{symbol}_{interval}.csv", index=False
    )
    return last_signals_record(symbol, interval, df, "bull_patterns")


def process_symbol(task):
    """Everything for one symbol: load 1d/1w/1M, signals, ATR entries, CSVs.
    Returns {interval: signals.csv record}, or None when the daily data is unusable."""
    import warnings
    warnings.filterwarnings("ignore")
    area, symbol, dir_dir = task
    settings = {**data_cfg, "market": area}
    fund = load_fundamentals(symbol, area)

    df_daily = load_symbol_data_safe(symbol, str(ROOT / "all_data" / f"data_{area}_1d"))
    if df_daily is None:
        return None
    try:
        df_1d = add_indicators(df_daily.copy(), settings=settings)
        apply_downtrend(df_1d, settings, symbol, area, "1d")
    except Exception:
        return None

    # share of the last bar already traded per interval (1.0 = complete); the last weekly/monthly
    # bar is usually still forming, so its signals are provisional
    last_day = df_daily.index[-1]
    fracs = {"1d": 1.0, "1w": 1.0, "1M": 1.0}

    def with_indicators(bars, iv):
        fracs[iv] = partial_fraction(bars.index[-1], last_day, iv, area)
        return apply_downtrend(add_indicators_partial(bars, settings, fracs[iv]), settings, symbol, area, iv)

    try:
        df_1w = load_full_history(symbol, area, "1wk")
        if df_1w is None:
            df_1w = daily_to_weekly_bars(df_daily, settings)
        df_1w = with_indicators(df_1w, "1w")
    except Exception:
        df_1w = None
    try:
        df_1m = load_full_history(symbol, area, "1mo")
        if df_1m is None:
            df_1m = daily_to_monthly(df_daily)
        df_1m = with_indicators(df_1m, "1M")
    except Exception as e:
        print(f"  WARNING: monthly load failed for {symbol}: {e}")
        df_1m = None

    # indicators + candle patterns computed once per interval and reused everywhere below
    # each interval gets its own candle_settings.json block ("1d" daily, "1week" weekly and monthly; core/sygnaly.py)
    frames = {iv: (add_candle_patterns(d, {**settings, "interval": CANDLE_BLOCK[iv]}, all_patterns=False)
                   if d is not None else None)
              for iv, d in (("1d", df_1d), ("1w", df_1w), ("1M", df_1m))}

    sig_kw = dict(settings=settings, entry_offset=signal_cfg["entry_offset"], debug=False, precomputed=True)
    signals_1w = rsi_1w = pd.DataFrame()
    if frames["1w"] is not None:
        signals_1w = mackowe_sygnaly(
            dfs={symbol: frames["1w"]}, interval="1w",
            require_vol_confirmation=signal_cfg["require_vol_confirmation"],
            require_cmo_confirmation=signal_cfg["require_cmo_confirmation"],
            pattern_cols=signal_cfg["pattern_cols"], **sig_kw)
        rsi_1w = mackowe_sygnaly(
            dfs={symbol: frames["1w"]}, interval="1w",
            require_vol_confirmation=False, require_cmo_confirmation=False,
            pattern_cols=["RSI_OVERSOLD"], **sig_kw)
    rsi_1d = mackowe_sygnaly(
        dfs={symbol: frames["1d"]}, interval="1d",
        require_vol_confirmation=False, require_cmo_confirmation=False,
        pattern_cols=["RSI_OVERSOLD"], **sig_kw)

    entry_kw = dict(
        market_data_daily={symbol: df_1d},
        atr_period=entry_cfg["atr_period"],
        atr_factor=entry_cfg["atr_factor"],
        max_setup_hold_bars=entry_cfg["max_setup_hold_bars"],
        buy_on_close=entry_cfg["buy_on_close"],
    )
    entries_df = pd.concat([
        generate_odbicie_atr_entries(signals_df=signals_1w, **entry_kw),
        generate_odbicie_atr_entries(signals_df=pd.concat([rsi_1w, rsi_1d], ignore_index=True), **entry_kw),
    ], ignore_index=True)
    entry_times = (pd.to_datetime(entries_df["entry_time"]) if "entry_time" in entries_df.columns
                   else pd.DatetimeIndex([]))

    records = {}
    for iv, df in frames.items():
        rec = (write_interval(df, symbol, iv, entry_times, dir_dir, fund, area=area, daily=df_daily,
                              partial=fracs[iv] < 1.0) if df is not None
               else last_signals_record(symbol, iv, None))
        # partial=True: the last candle (candles_from_last == 1) is not closed yet, so a signal on
        # it can still appear/disappear; partial_frac = share of its trading days already in
        rec["partial"]      = df is not None and fracs[iv] < 1.0
        rec["partial_frac"] = round(fracs[iv], 2) if df is not None else None
        records[iv] = rec
    return records


def write_rules(out_dir):
    """signal_rules.json: the rules behind signal / strength, for the apps' "how strength works" and for anyone
    reading the data repo."""
    import datetime
    rules = {
        "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "signal_rules": rules_text(data_cfg),
        "bearish_rules": "bear_patterns: shooting star, hanging man, dark cloud cover, evening star or bearish engulfing on "
                         "a bar with volume >= %sx its %s-bar average and RSI(14) >= %s; RSI_OVERBOUGHT = RSI(14) crossing above %s on that volume"
                         % (data_cfg["vol_ratio_threshold"], data_cfg["vol_ratio_window"], data_cfg.get("bear_rsi_min", 0),
                            data_cfg.get("rsi_overbought_threshold", 70)),
        "downtrend_method": data_cfg.get("downtrend_method", "cmo"),
        "strength_version": strength_cfg.get("version", "v1"),
        "strength": {
            "5": "Strong: momentum leader (top %d%% of its market, 12-1 month return), no earnings report for over %d days, RSI oversold"
                 % (round(strength_cfg.get("leader_top", 0.2) * 100), strength_cfg.get("report_safe_days", 30)),
            "4": "Good: leader, no report for over %d days, candle pattern" % strength_cfg.get("report_safe_days", 30),
            "3": "Medium: leader with a report in %d-%d days (or no earnings dates)"
                 % (strength_cfg.get("report_risky_days", 7) + 1, strength_cfg.get("report_safe_days", 30)),
            "2": "Weak: not a leader (no proven edge)",
            "1": "Risky: an earnings report within %d days" % strength_cfg.get("report_risky_days", 7),
        },
        "strength_limits": "weekly / monthly at most %d; illiquid at most 2; a forming candle one lower"
                           % strength_cfg.get("max_weekly_monthly", 4),
    }
    if V2:
        v2s = v2_settings()
        b, s = thresholds(v2s, "bull", "1d"), thresholds(v2s, "bear", "1d")
        rules["strength_version"] = v2_cfg.get("version", "v2")
        rules["strength"] = {
            "5": "Strong: score >= %d, RSI oversold or bullish engulfing, liquid, price >= 3, not after a 20-bar drop of 25%%, "
                 "not below EMA200, last report not a miss" % b["t5"],
            "4": "Good: score >= %d, a candle pattern (or RSI oversold on weekly / monthly), liquid" % b["t4"],
            "3": "Medium: score >= %d" % b["t3"],
            "2": "Weak: score >= %d" % b["t2"],
            "1": "Risky: score under %d" % b["t2"],
        }
        rules["strength_score"] = ("1 point each: drop 5 bars >= 2 ATR, drop 20 bars >= 3 ATR, RSI(2) < 15 / < 10 / < 5, "
                                   "volume >= 1.2x / 1.5x / 2x, volume <= 1x, ADX >= 20 with +DI > -DI, EPS growing y/y, "
                                   "pattern + RSI oversold, no red arrow in 3 bars, S&P 500 member, low within 1 ATR of "
                                   "EMA50 / EMA200, low 20% of the 55-bar channel, trend score 3, RSI(14) <= 35, last report beat")
        rules["bear_strength"] = {
            "5": "score >= %d, RSI overbought or bearish engulfing, liquid, not after a 20-bar rise of 25%%, below EMA200, "
                 "last report not a beat" % s["t5"],
            "4": "score >= %d, a bearish candle pattern, liquid" % s["t4"],
            "3": "score >= %d" % s["t3"], "2": "score >= %d" % s["t2"], "1": "score under %d" % s["t2"],
        }
        rules["bear_strength_score"] = "the mirror of strength_score (rise, RSI(2) > 85 / 90 / 95, -DI > +DI, EPS falling, ...)"
        rules["strength_limits"] = ("thresholds above are daily; weekly / monthly have their own (strength_thresholds). "
                                    "A ladder t5 >= t4 >= t3: a higher score never gives a lower level, a signal that "
                                    "misses the 4 / 5 conditions is 3")
        rules["strength_thresholds"] = {iv: {side: thresholds(v2s, side, iv) for side in ("bull", "bear")}
                                        for iv in ("1d", "1w", "1M")}
    (out_dir / "signal_rules.json").write_text(json.dumps(rules, indent=2), encoding="utf-8")
    print("Saved signal_rules.json")


def _free_commit_bytes():
    """Memory that can still be committed (RAM + page file) on Windows; elsewhere the available RAM; None if unknown."""
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullAvailPageFile)
            return None
        import psutil
        return int(psutil.virtual_memory().available)
    except Exception:
        return None


# ── Main ───────────────────────────────────────────────────────────────────────
def main():
    argv    = sys.argv[1:]
    workers = max(1, (os.cpu_count() or 2) - 1)
    out_dir = output_dir
    areas   = []
    i = 0
    while i < len(argv):
        if argv[i] == "--workers":
            workers = int(argv[i + 1]); i += 2
        elif argv[i] == "--out":
            out_dir = Path(argv[i + 1]); i += 2
        else:
            areas.append(argv[i]); i += 1
    areas = [a for a in areas if a in AREAS] or AREAS
    # Each worker commits ~0.9 GB (RAM + page file) at its peak; with little left (a browser full of tabs, a big
    # notebook) 11 of them run Windows out of memory and the whole run fails, so use fewer instead
    free = _free_commit_bytes()
    if free is not None:
        fit = max(1, int(free / (1.0 * 2 ** 30)))
        if fit < workers:
            print(f"Free memory (commit) {free / 2 ** 30:.1f} GB: {fit} workers instead of {workers}")
            workers = fit

    all_area_signals = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for area in areas:
            dir_dir = out_dir / f"data_{area}"
            dir_dir.mkdir(parents=True, exist_ok=True)

            data_path = ROOT / "all_data" / f"data_{area}_1d"
            symbols   = [f.stem for f in data_path.glob("*.csv")] if data_path.exists() else []
            print(f"\n[{area}] {len(symbols)} symbols  ({workers} workers)")
            if not symbols:
                print(f"  WARNING: no data for {area} — run download_all.py first. Skipping.")
                continue

            for interval in ("1d", "1w", "1M"):
                for f in glob.glob(str(dir_dir / f"*_{interval}.csv")):
                    os.remove(f)

            tasks   = [(area, s, dir_dir) for s in symbols]
            results = list(tqdm(pool.map(process_symbol, tasks, chunksize=8),
                                total=len(tasks), desc=f"[{area}]"))

            # same row order as before: interval-major, symbols in directory order
            area_records = [res[iv] for iv in ("1d", "1w", "1M") for res in results if res is not None]
            area_sig = pd.DataFrame(area_records)
            if not area_sig.empty:
                area_sig.insert(0, "area", area)
                all_area_signals.append(area_sig)

    if all_area_signals:
        out = pd.concat(all_area_signals, ignore_index=True)
        out.to_csv(out_dir / "signals.csv", index=False)
        print(f"\nSaved signals.csv ({len(out)} rows)")
        write_rules(out_dir)


if __name__ == "__main__":
    main()
