"""Panels that need the per-symbol pipeline code: pattern signals, earnings state, market breadth.

All are aligned to a Features panel (same dates x tickers) and cached in lab/cache next to the price panel; a cache
is rebuilt when the price panel is newer.
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from . import panel as P

ROOT = P.LAB.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.dodanie_formacji import add_candle_patterns  # noqa: E402
from core.ladowanie_danych import add_indicators, load_symbol_data_safe  # noqa: E402
from core.sygnaly import PATTERNS, pattern_filter, signal_settings  # noqa: E402
from core.wyniki import asof_earnings, earnings_events  # noqa: E402


def _fresh(cache: Path, market: str) -> bool:
    pan = P.CACHE / f"panel_{market}.npz"
    return cache.exists() and pan.exists() and cache.stat().st_mtime >= pan.stat().st_mtime


def _align(F, ticker_values: dict, dtype, fill) -> np.ndarray:
    out = np.full((F.T, F.N), fill, dtype=dtype)
    col = {t: j for j, t in enumerate(F.tickers)}
    for t, s in ticker_values.items():
        j = col.get(t)
        if j is None or s is None or len(s) == 0:
            continue
        s = s[~s.index.duplicated(keep="last")].reindex(F.dates)
        out[:, j] = np.where(s.notna(), s.to_numpy(), fill).astype(dtype)
    return out


def pattern_panel(F, rebuild: bool = False) -> dict:
    """Daily bullish signals by the shared rules (core/sygnaly.py) for every ticker of the panel.

    Returns {'any': bool T x N (any pattern on a filtered bar), '<pattern>': bool, 'RSI_OVERSOLD': bool,
    'raw_any': bool (any pattern, filter ignored)}.
    """
    path = P.CACHE / f"patterns_{F.market}.npz"
    if not rebuild and _fresh(path, F.market):
        z = np.load(path)
        return {k: z[k] for k in z.files}
    s = signal_settings("1d", F.market)
    data_dir = str(P.DATA / f"data_{F.market}_1d")
    per = {k: {} for k in PATTERNS + ["RSI_OVERSOLD", "any", "raw_any"]}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for t in F.tickers:
            df = load_symbol_data_safe(str(t), data_dir)
            if df is None or len(df) < 30:
                continue
            try:
                df = add_candle_patterns(add_indicators(df, settings=s), s, all_patterns=False)
            except Exception:
                continue
            filt = pattern_filter(df)
            raw = np.zeros(len(df), bool)
            anyf = np.zeros(len(df), bool)
            for p in PATTERNS:
                hit = pd.to_numeric(df[p], errors="coerce").to_numpy() > 0
                per[p][t] = pd.Series(hit & filt, index=df.index)
                raw |= hit
                anyf |= hit & filt
            per["RSI_OVERSOLD"][t] = pd.Series(df["RSI_OVERSOLD"].to_numpy() == 1, index=df.index)
            per["any"][t] = pd.Series(anyf, index=df.index)
            per["raw_any"][t] = pd.Series(raw, index=df.index)
    out = {k: _align(F, v, bool, False) for k, v in per.items()}
    np.savez_compressed(path, **out)
    return out


def earnings_panel(F, rebuild: bool = False) -> dict:
    """Earnings state per (date, ticker), from fundamentals/<market>/<ticker>.json (core/wyniki.py).

    Keys: days_since, days_to_next (calendar days), sue, surprise, ear1 (1-day reaction over the market index),
    above_react (close above the reaction day's close), react (True on a first reaction session).
    """
    path = P.CACHE / f"earnings_{F.market}.npz"
    if not rebuild and _fresh(path, F.market):
        z = np.load(path)
        return {k: z[k] for k in z.files}
    idx_area, idx_sym = {"sp500": ("indexes", "^GSPC"), "europe": ("indexes", "^STOXX50E"),
                         "poland": ("poland", "WIG.WA")}.get(F.market, ("indexes", "^GSPC"))
    mk = load_symbol_data_safe(idx_sym, str(P.DATA / f"data_{idx_area}_1d"))
    mkt_close = mk["Close"] if mk is not None else None
    names = ["days_since", "days_to_next", "sue", "surprise", "ear1", "above_react"]
    per = {k: {} for k in names + ["react"]}
    data_dir = str(P.DATA / f"data_{F.market}_1d")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for t in F.tickers:
            px = load_symbol_data_safe(str(t), data_dir)
            if px is None or len(px) < 30:
                continue
            ev = earnings_events(str(t), F.market, px, mkt_close)
            if ev is None or ev.empty:
                continue
            a = asof_earnings(px.index, ev, px["Close"])
            for src, dst in (("days_since_earnings", "days_since"), ("days_to_next_earnings", "days_to_next"),
                             ("last_sue", "sue"), ("last_surprise", "surprise"), ("last_ear", "ear1"),
                             ("above_react_close", "above_react")):
                per[dst][t] = a[src]
            # 1-day reaction for the event itself (last_ear above is the 3-day one; keep the 1-day for PEAD rules)
            r1 = pd.Series(np.nan, index=px.index)
            r1.loc[pd.DatetimeIndex(ev["react_day"])] = ev["ear_1d"].to_numpy()
            per["ear1"][t] = r1.ffill().where(a["days_since_earnings"].notna())
            per["react"][t] = pd.Series(px.index.isin(pd.DatetimeIndex(ev["react_day"])), index=px.index)
    out = {k: _align(F, per[k], np.float32, np.nan) for k in names}
    out["react"] = _align(F, per["react"], bool, False)
    np.savez_compressed(path, **out)
    return out


def breadth(F) -> pd.DataFrame:
    """market/breadth_<market>.csv (scripts/market_breadth.py) aligned to the panel dates (forward-filled)."""
    p = ROOT / "market" / f"breadth_{F.market}.csv"
    if not p.exists():
        raise FileNotFoundError(f"{p} missing: run scripts/market_breadth.py {F.market}")
    b = pd.read_csv(p, index_col="Date", parse_dates=True)
    return b.reindex(F.dates).ffill()
