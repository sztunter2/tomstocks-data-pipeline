"""Shared measurement code for notebooks/market_timing.ipynb and notebooks/selection.ipynb.

Conventions (same as stats_refined): a signal on the close of day t is traded at the open of t+1 and held to the close
of t+h. "Excess" = return minus the equal-weight average of the eligible universe entered the same day and held the
same way (the same-day edge). t-stats never treat overlapping holdings or same-day signals as independent.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

SPLIT_DATE = "2022-01-01"   # tune before, test from (data starts in late 2016)


def clustered(x, dates):
    """Mean of x with a standard error clustered by date. Returns (mean, t, n_dates)."""
    d = pd.DataFrame({"x": pd.to_numeric(pd.Series(np.asarray(x)), errors="coerce"),
                      "d": np.asarray(dates)}).dropna()
    n, g = len(d), d["d"].nunique()
    if n == 0:
        return np.nan, np.nan, 0
    m = d["x"].mean()
    if g < 2:
        return m, np.nan, g
    s = (d["x"] - m).groupby(d["d"]).sum()
    se = np.sqrt((s ** 2).sum()) / n * np.sqrt(g / (g - 1))
    return m, (m / se if se > 0 else np.nan), g


def nonoverlap_t(series: pd.Series, h: int):
    """Mean and t of a per-date series of h-day holdings, using every h-th date only (no overlap)."""
    s = series.dropna()
    if len(s) < 3:
        return (s.mean() if len(s) else np.nan), np.nan, len(s)
    best = None
    for off in range(min(h, len(s))):        # average over the h possible starting offsets
        sub = s.iloc[off::h]
        if len(sub) >= 3:
            t = sub.mean() / (sub.std(ddof=1) / np.sqrt(len(sub))) if sub.std(ddof=1) > 0 else np.nan
            best = (best or []) + [(sub.mean(), t, len(sub))]
    if not best:
        return s.mean(), np.nan, len(s)
    arr = np.array(best, float)
    return float(np.nanmean(arr[:, 0])), float(np.nanmean(arr[:, 1])), int(arr[:, 2].mean())


def split_mask(dates, split: str = SPLIT_DATE):
    d = pd.DatetimeIndex(dates)
    return d < pd.Timestamp(split), d >= pd.Timestamp(split)


def excess(F, h: int) -> np.ndarray:
    """Per (date, ticker): h-day return from the next open minus the universe average for that date (in %)."""
    fwd = np.clip(F.fwd(h), -0.95, 5.0)
    return (fwd - F.fwd_mkt(h)[:, None]) * 100


def excess_by_group(F, h: int, groups: dict) -> np.ndarray:
    """Like excess(), but each stock is compared with the average of its own group (e.g. company size) on that date.
    `groups` = {name: bool array over tickers}; tickers in no group are compared with the whole universe."""
    fwd = np.clip(F.fwd(h), -0.95, 5.0)
    out = (fwd - F.fwd_mkt(h)[:, None]) * 100
    for m in groups.values():
        cols = np.flatnonzero(m)
        if len(cols) == 0:
            continue
        sub = np.where(F.elig[:, cols], fwd[:, cols], np.nan)
        with np.errstate(all="ignore"):
            gmean = np.nanmean(sub, axis=1)
        out[:, cols] = (fwd[:, cols] - gmean[:, None]) * 100
    return out


def event_table(F, events: np.ndarray, h: int, cost_pct: float = 0.0, ex: np.ndarray | None = None) -> pd.DataFrame:
    """One row per (date, ticker) event that is eligible: date, ticker, excess %, raw %.
    `ex` = a precomputed excess matrix (default: vs the whole universe, see excess / excess_by_group)."""
    ev = events & F.elig
    ex = excess(F, h) if ex is None else ex
    raw = np.clip(F.fwd(h), -0.95, 5.0) * 100
    ii, jj = np.nonzero(ev & np.isfinite(ex))
    return pd.DataFrame({"date": F.dates[ii], "ticker": F.tickers[jj], "excess": ex[ii, jj] - cost_pct,
                         "raw": raw[ii, jj] - cost_pct, "i": ii, "j": jj})


def summarize_events(t: pd.DataFrame, col: str = "excess", split: str = SPLIT_DATE) -> dict:
    out = {}
    if t.empty:
        return {"n": 0}
    tune, test = split_mask(t["date"], split)
    for lab, m in (("all", np.ones(len(t), bool)), ("tune", tune), ("test", test)):
        mm, tt, g = clustered(t.loc[m, col], t.loc[m, "date"])
        out[f"{lab} n"], out[f"{lab} edge %"], out[f"{lab} t"], out[f"{lab} dates"] = int(m.sum()), mm, tt, g
    return out


def quintile_series(F, score: np.ndarray, h: int, rows: np.ndarray, universe: np.ndarray | None = None,
                    cost_pct: float = 0.0, q: float = 0.2) -> pd.DataFrame:
    """For each rebalance row: mean excess of the top / bottom `q` of `score` among eligible names (in %)."""
    elig = F.elig if universe is None else (F.elig & universe)
    ex = excess(F, h)
    out = []
    for i in rows:
        m = elig[i] & np.isfinite(score[i]) & np.isfinite(ex[i])
        if m.sum() < 50:
            continue
        r = pd.Series(score[i, m]).rank(pct=True).to_numpy()
        e = ex[i, m]
        out.append({"date": F.dates[i], "top": e[r >= 1 - q].mean() - cost_pct, "bottom": e[r <= q].mean() - cost_pct,
                    "n": int(m.sum())})
    df = pd.DataFrame(out).set_index("date")
    df["spread"] = df["top"] - df["bottom"]
    return df


def summarize_series(s: pd.Series, h: int, split: str = SPLIT_DATE) -> dict:
    tune, test = split_mask(s.index, split)
    out = {}
    for lab, m in (("all", np.ones(len(s), bool)), ("tune", tune), ("test", test)):
        mm, tt, n = nonoverlap_t(s[m], h)
        out[f"{lab} edge %"], out[f"{lab} t"] = mm, tt
    out["% periods > 0"] = (s.iloc[::h] > 0).mean() * 100
    return out


def verdict(row, key="edge %"):
    tt, te = row.get(f"tune t"), row.get(f"test {key}")
    if pd.isna(tt):
        return "—"
    if tt >= 2:
        return "passes ✓" if pd.notna(te) and te > 0 else "fails in test ✗"
    if tt <= -2:
        return "negative ✗ (avoid)" if pd.notna(te) and te < 0 else "negative in tune only"
    return "no edge in tune"
