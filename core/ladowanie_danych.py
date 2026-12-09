import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import pandas_ta as ta
from tqdm import tqdm

# All data lives inside data-pipeline/all_data/
_DATA_ROOT = Path(__file__).parent.parent / "all_data"

MARKETS = ["sp500", "europe", "crypto", "poland", "currencies", "indexes"]

market_symbols: Dict[str, List[str]] = {}
for _mkt in MARKETS:
    _d = _DATA_ROOT / f"data_{_mkt}_1d"
    market_symbols[_mkt] = [f.stem for f in _d.glob("*.csv")] if _d.exists() else []


def add_indicators(
    df,
    settings,
    ema_periods=(20, 50, 80, 200),
    sma_periods=(10, 50, 100),
    tema_periods=(10, 20, 50),
    aroon_len=14,
    rsi_len=14,
    hma_len=55,
    supertrend_period=10,
    supertrend_mult=3,
    wr_len=14,
    bb_len=20,
    bb_k=2,
    atr_len=14,
    cmo_len=None,
    vol_forecast_n=5,
):
    if cmo_len is None:
        cmo_len = settings.get("cmo_len", 5)

    df = df.copy()
    df = df.loc[:, ~df.columns.duplicated(keep="first")]

    def safe_series(result):
        if result is None:
            return pd.Series(0.0, index=df.index)
        if isinstance(result, pd.Series):
            return result.reindex(df.index).fillna(0.0)
        return pd.Series(result, index=df.index).fillna(0.0)

    def safe_df_col(result, like):
        try:
            if result is None or result.empty:
                return pd.Series(0.0, index=df.index)
            col = result.filter(like=like)
            if col.shape[1] == 0:
                return pd.Series(0.0, index=df.index)
            return col.iloc[:, 0].reindex(df.index).fillna(0.0)
        except:
            return pd.Series(0.0, index=df.index)

    for p in ema_periods:
        try:
            df[f"EMA_{p}"] = safe_series(ta.ema(df["Close"], length=p))
        except:
            df[f"EMA_{p}"] = 0.0

    for p in tema_periods:
        try:
            df[f"TEMA_{p}"] = safe_series(ta.tema(df["Close"], length=p))
        except:
            df[f"TEMA_{p}"] = 0.0
        df[f"TEMA_SLOPE_{p}"] = df[f"TEMA_{p}"].diff(5).fillna(0)
        df[f"CLOSE_GT_TEMA_{p}"] = (df["Close"] > df[f"TEMA_{p}"]).astype(int)

    for p in sma_periods:
        try:
            df[f"SMA_{p}"] = safe_series(ta.sma(df["Close"], length=p))
        except:
            df[f"SMA_{p}"] = 0.0

    if "EMA_20" in df:
        df["EMA_DERIV"] = df["EMA_20"].diff().fillna(0)
        df["EMA_DERIV_PCT"] = (df["EMA_DERIV"] / df["Close"]).replace([np.inf, -np.inf], 0).fillna(0)

    try:
        aroon_result = ta.aroon(df["High"], df["Low"], length=aroon_len)
        if aroon_result is not None and not aroon_result.empty:
            df["AROON"] = aroon_result.iloc[:, -1].reindex(df.index).fillna(0)
        else:
            df["AROON"] = 0.0
    except:
        df["AROON"] = 0.0

    df["RSI"]   = safe_series(ta.rsi(df["Close"], length=rsi_len))
    df["CMO"]   = safe_series(ta.cmo(df["Close"], length=cmo_len))
    df["HMA"]   = safe_series(ta.hma(df["Close"], length=hma_len))
    df["WILLR"] = safe_series(ta.willr(df["High"], df["Low"], df["Close"], length=wr_len))

    try:
        bb = ta.bbands(df["Close"], length=bb_len, std=bb_k)
        df["BB_LOWER"] = safe_df_col(bb, "BBL")
        df["BB_MID"]   = safe_df_col(bb, "BBM")
        df["BB_UPPER"] = safe_df_col(bb, "BBU")
    except:
        df["BB_LOWER"] = df["BB_MID"] = df["BB_UPPER"] = 0.0

    df["BB_PCT"]   = ((df["Close"] - df["BB_LOWER"]) / (df["BB_UPPER"] - df["BB_LOWER"])).replace([np.inf, -np.inf], 0).fillna(0)
    df["BB_WIDTH"] = ((df["BB_UPPER"] - df["BB_LOWER"]) / df["BB_MID"]).replace([np.inf, -np.inf], 0).fillna(0)

    df["ATR"]     = safe_series(ta.atr(df["High"], df["Low"], df["Close"], length=atr_len))
    df["ATR_PCT"] = (df["ATR"] / df["Close"]).replace([np.inf, -np.inf], 0).fillna(0)

    vol_ratio_window    = settings.get("vol_ratio_window", 20)
    vol_ratio_threshold = settings.get("vol_ratio_threshold", 1.2)
    df["vol_sma20"]       = safe_series(ta.sma(df["Volume"].astype(float), length=vol_ratio_window))
    df["vol_ratio"]       = (df["Volume"] / df["vol_sma20"]).replace([np.inf, -np.inf], 0).fillna(0)
    df["VOL_SIGNIFICANT"] = (df["vol_ratio"] >= vol_ratio_threshold).astype(int)
    # No volume data in the window (FX pairs, ^VIX, some indexes report 0) —
    # treat the volume filter as passed instead of blocking every signal.
    no_volume = df["vol_sma20"] <= 0
    df.loc[no_volume, "vol_ratio"]       = vol_ratio_threshold
    df.loc[no_volume, "VOL_SIGNIFICANT"] = 1

    rsi_oversold_threshold = settings.get("rsi_oversold_threshold", 30)
    rsi_cross = (
        (df["RSI"] < rsi_oversold_threshold) &
        (df["RSI"].shift(1) >= rsi_oversold_threshold) &
        (df["RSI"] > 0)
    )
    df["RSI_OVERSOLD"] = (rsi_cross & (df["VOL_SIGNIFICANT"] == 1)).astype(int)

    if "EMA_20" in df and "EMA_50" in df:
        df["EMA20_SLOPE_N"] = df["EMA_20"].diff(10).fillna(0)
        cmo_thres      = settings.get('cmo_thres', -35)
        cmo_thres_prev = settings.get('cmo_thres_prev', -50)
        df["DOWNTREND_SHORT"] = (
            (df["CMO"].shift(0) < cmo_thres) |
            (df["CMO"].shift(1) < cmo_thres_prev)
        ).astype(int)

    add_trend_measures(df, supertrend_period, supertrend_mult)

    df["VOL_EST_NEXT"]  = df["ATR_PCT"] * (vol_forecast_n ** 0.5)
    df["VOL_EST_Z"]     = (
        (df["VOL_EST_NEXT"] - df["VOL_EST_NEXT"].rolling(100).mean()) /
        df["VOL_EST_NEXT"].rolling(100).std()
    ).replace([np.inf, -np.inf], 0).fillna(0)
    df["VOL_EST_PRICE"] = df["Close"] * df["ATR_PCT"] * np.sqrt(vol_forecast_n)

    return df



def _bars_per_year(index) -> int:
    """252 for daily bars, 52 for weekly, 12 for monthly (from the median spacing of the index)."""
    if len(index) < 3:
        return 252
    days = pd.Series(index).diff().dt.days.median()
    return 252 if days <= 3 else 52 if days <= 10 else 12


def _supertrend_loop(h, l, c, atr, mult):
    n = len(c)
    out = np.zeros(n)
    fub = np.nan
    flb = np.nan
    d = 0
    for i in range(1, n):
        a = atr[i]
        if a != a:                      # NaN: still warming up
            continue
        hl2 = (h[i] + l[i]) / 2
        ub = hl2 + mult * a
        lb = hl2 - mult * a
        if fub != fub or ub < fub or c[i - 1] > fub:
            fub = ub
        if flb != flb or lb > flb or c[i - 1] < flb:
            flb = lb
        if d >= 0:
            d = -1 if c[i] < flb else 1
        else:
            d = 1 if c[i] > fub else -1
        out[i] = d
    return out


try:                                    # numba makes the loop ~50x faster; plain Python works too
    from numba import njit
    _supertrend_loop = njit(cache=True)(_supertrend_loop)
except Exception:
    pass


def _supertrend_dir(high, low, close, period=10, mult=3.0) -> np.ndarray:
    """Supertrend direction: +1 up / -1 down / 0 warm-up (Wilder ATR, standard band-locking rules)."""
    h, l, c = (np.asarray(x, dtype=np.float64) for x in (high, low, close))
    if len(c) < period + 1:
        return np.zeros(len(c))
    pc = np.r_[np.nan, c[:-1]]
    tr = np.fmax(h - l, np.fmax(np.abs(h - pc), np.abs(l - pc)))
    atr = pd.Series(tr).ewm(alpha=1 / period, adjust=False, min_periods=period).mean().to_numpy()
    return _supertrend_loop(h, l, c, atr, float(mult))


def add_trend_measures(df, supertrend_period=10, supertrend_mult=3):
    """Trend columns (in place). See dziennik/sygnaly ulepszenia/12 Jak określić trend.md.

    ER_50            Kaufman efficiency ratio over 50 bars: 1 = straight line, 0 = chop
    ADX_14/DMP_14/DMN_14  ADX trend strength and +DI / -DI
    LINREG_SLOPE_90  slope of log(Close) over 90 bars, % per bar;  SLOPE_R2_90 = slope x R^2 (smooth trends)
    DONCH_POS_55     position in the 55-bar high-low channel (0 = at the low, 1 = at the high)
    DIST_52W_HIGH    Close / highest High of the last year - 1 (one year in bars of this interval)
    ST_DIR           Supertrend direction +1 / -1 (0 = warm-up)
    DIST_EMA200_ATR  (Close - EMA200) / ATR
    DROP_ATR_5/20    Close change over 5 / 20 bars in ATR (negative = drop)
    TREND_SCORE      -3..+3: Close>EMA200, EMA50>EMA200, sign of the half-year return
    """
    c, h, l = df["Close"], df["High"], df["Low"]
    bpy = _bars_per_year(df.index)
    clean = lambda x: x.replace([np.inf, -np.inf], np.nan)

    df["ER_50"] = clean((c - c.shift(50)).abs() / c.diff().abs().rolling(50).sum()).fillna(0)

    try:
        adx = ta.adx(h, l, c, length=14)
        for col, like in (("ADX_14", "ADX_"), ("DMP_14", "DMP_"), ("DMN_14", "DMN_")):
            df[col] = adx.filter(like=like).iloc[:, 0].reindex(df.index).fillna(0) if adx is not None else 0.0
    except Exception:
        df["ADX_14"] = df["DMP_14"] = df["DMN_14"] = 0.0

    logc = np.log(c.where(c > 0))
    t = pd.Series(np.arange(len(df), dtype=float), index=df.index)
    roll = logc.rolling(90, min_periods=60)
    slope = clean(roll.cov(t) / t.rolling(90, min_periods=60).var()) * 100
    df["LINREG_SLOPE_90"] = slope.fillna(0)
    df["SLOPE_R2_90"] = (slope * roll.corr(t) ** 2).fillna(0)

    hh, ll = h.rolling(55, min_periods=20).max(), l.rolling(55, min_periods=20).min()
    df["DONCH_POS_55"] = clean((c - ll) / (hh - ll)).fillna(0.5)
    df["DIST_52W_HIGH"] = clean(c / h.rolling(bpy, min_periods=max(10, bpy // 4)).max() - 1).fillna(0)
    df["ST_DIR"] = _supertrend_dir(h, l, c, supertrend_period, supertrend_mult)

    atr = df["ATR"].where(df["ATR"] > 0) if "ATR" in df else np.nan
    ema200 = df["EMA_200"].where(df["EMA_200"] > 0) if "EMA_200" in df else pd.Series(np.nan, index=df.index)
    ema50 = df["EMA_50"].where(df["EMA_50"] > 0) if "EMA_50" in df else pd.Series(np.nan, index=df.index)
    df["DIST_EMA200_ATR"] = clean((c - ema200) / atr).fillna(0)
    df["DROP_ATR_5"] = clean((c - c.shift(5)) / atr).fillna(0)
    df["DROP_ATR_20"] = clean((c - c.shift(20)) / atr).fillna(0)

    def vote(cond, known):
        return np.where(known, np.where(cond, 1, -1), 0)
    half = max(2, bpy // 2)
    ret_half = c / c.shift(half) - 1
    df["TREND_SCORE"] = (vote(c > ema200, ema200.notna()) + vote(ema50 > ema200, ema200.notna() & ema50.notna())
                         + vote(ret_half > 0, ret_half.notna())).astype(int)
    return df


def daily_to_weekly(df, week_start="MON"):
    WEEKDAYS = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}
    if week_start not in WEEKDAYS:
        raise ValueError("week_start must be one of MON..SUN")

    shift_days = WEEKDAYS[week_start]
    shifted = df.copy()
    shifted.index = shifted.index - pd.Timedelta(days=shift_days)

    weekly = shifted.resample("W").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum",
    })
    weekly.index = weekly.index + pd.Timedelta(days=shift_days)
    weekly.dropna(inplace=True)
    return weekly


def daily_to_monthly(df):
    # Calendar-month candles labelled with the month's LAST day, so that daily bars
    # with index > label all belong to later months (same convention as the weekly
    # bars, which are labelled with the week's Sunday). A month-start label ("MS")
    # would put daily exits inside the signal month — look-ahead in the backtest.
    monthly = df.resample("ME").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum",
    })
    monthly.dropna(subset=["Open", "High", "Low", "Close"], inplace=True)
    return monthly


def drop_no_trade_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Without Yahoo's no-trade placeholders: open = high = low = close (the last close) and volume 0, a day nothing
    traded (a suspended or illiquid stock) or a day the feed lost (every Warsaw stock on 2026-10-05 and 10-06). They
    are not candles: on a chart they show as a dash at the old price, and they dilute indicators and averages. Kept
    when no row has volume (currencies, indexes), where volume 0 is normal. The apps drop them from live Yahoo
    candles too (withoutNoTradeBars)."""
    vol = pd.to_numeric(df["Volume"], errors="coerce").fillna(0)
    if not (vol > 0).any():
        return df
    o, h, l, c = (pd.to_numeric(df[k], errors="coerce") for k in ("Open", "High", "Low", "Close"))
    return df[~((vol == 0) & (o == h) & (h == l) & (l == c))]


def load_symbol_data_safe(symbol: str, data_dir: str, window: Optional[int] = None) -> Optional[pd.DataFrame]:
    import warnings
    path = os.path.join(data_dir, f"{symbol}.csv")
    if not os.path.isfile(path):
        warnings.warn(f"CSV file not found: {path}")
        return None

    try:
        df = pd.read_csv(path, header=0)
        second_row = df.iloc[0]
        if all(str(val).strip() == col for col, val in zip(df.columns, second_row)):
            df = df[1:]
    except Exception as e:
        warnings.warn(f"Error reading CSV for '{symbol}': {e}")
        return None

    if "Datetime" in df.columns and "Date" not in df.columns:
        df.rename(columns={"Datetime": "Date"}, inplace=True)

    REQUIRED = ["Date", "Open", "High", "Low", "Close", "Volume"]
    if not all(col in df.columns for col in REQUIRED):
        warnings.warn(f"Missing required columns in '{symbol}': {df.columns.tolist()}")
        return None

    for col in ["Open", "High", "Low", "Close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # Prices stay as Yahoo's "Close" (split-adjusted, NOT dividend-adjusted): the same basis the app's live
    # Yahoo candles use, so the last candles it rewrites join the history without a step. Scaling by the
    # stored "Adj Close" mixed bases: each row kept the dividend adjustment of the day it was downloaded, and
    # every dividend inside the re-download window left a false gap (MCD 2026-11-13 -> 11-16: -0.7 %).
    # Splits are handled when downloading (update_all.py re-downloads a ticker whose stored prices moved).
    df = df[REQUIRED].copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df.set_index("Date", inplace=True)
    df.sort_index(inplace=True)
    df["Weekday"] = df.index.day_name()
    df["Volume"] = pd.to_numeric(df["Volume"], errors="coerce").fillna(0)
    df.dropna(subset=["Open", "High", "Low", "Close"], inplace=True)
    df = drop_no_trade_bars(df)

    if window is not None:
        df = df.tail(window)
    return df


def create_stock_dfs(
    settings: Dict,
    market_symbols: Dict[str, List[str]] = market_symbols,
    window: Optional[int] = None,
) -> Tuple[Dict[str, pd.DataFrame], Dict[str, pd.DataFrame]]:
    import warnings

    dfs_1d: Dict[str, pd.DataFrame] = {}
    dfs_1w: Dict[str, pd.DataFrame] = {}

    ALL_DATA_DIR = str(Path(__file__).parent.parent / "all_data")

    market = settings.get("market", "sp500")
    markets_to_load = MARKETS if market == "all" else [market]

    for mkt in markets_to_load:
        data_dir  = os.path.join(ALL_DATA_DIR, f"data_{mkt}_1d")
        # Always scan the directory so newly-downloaded markets are picked up
        # even if the module was imported before the data existed.
        data_path = Path(data_dir)
        symbols   = ([f.stem for f in data_path.glob("*.csv")]
                     if data_path.exists() else
                     market_symbols.get(mkt, [])).copy()

        for symbol in tqdm(symbols, desc=f"Loading {mkt}"):
            df_daily = load_symbol_data_safe(symbol, data_dir, window=window)
            if df_daily is None:
                warnings.warn(f"Skipping '{symbol}': missing or invalid CSV.")
                continue

            try:
                df_daily = add_indicators(df_daily.copy(), settings=settings)
                # The short-downtrend method from config/settings.json (core/sygnaly.py), as the pipeline uses it
                from core.sygnaly import apply_downtrend
                apply_downtrend(df_daily, settings, symbol, mkt, "1d")
            except Exception as e:
                warnings.warn(f"Error adding indicators for '{symbol}': {e}")
                continue

            dfs_1d[symbol] = df_daily

            week_start = settings.get("week_start", "BASE")
            try:
                if week_start != "BASE":
                    df_week = daily_to_weekly(df_daily, week_start=week_start)
                else:
                    df_week = df_daily.resample("W").agg({
                        "Open": "first", "High": "max", "Low": "min",
                        "Close": "last", "Volume": "sum",
                    }).dropna()
                df_week = add_indicators(df_week.copy(), settings=settings)
                from core.sygnaly import apply_downtrend
                apply_downtrend(df_week, settings, symbol, mkt, "1w")
                dfs_1w[symbol] = df_week
            except Exception as e:
                warnings.warn(f"Error creating weekly DataFrame for '{symbol}': {e}")
                continue

    return dfs_1d, dfs_1w
