"""Quarterly earnings as point-in-time features (see dziennik/sygnaly ulepszenia/12 Jak określić trend.md, group 14).

Source: fundamentals/<area>/<symbol>.json -> earnings_dates (Yahoo): report date + New York time, the consensus EPS
estimate made before the report, reported EPS and surprise %. A report at/after 12:00 New York time first moves the
NEXT session; an earlier one moves the same session. Every feature for day t uses only reports whose first
reaction session is on or before t, so nothing looks ahead.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

FUND_DIR = Path(__file__).resolve().parent.parent / "fundamentals"


@lru_cache(maxsize=None)
def _reports(symbol: str, area: str) -> tuple:
    p = FUND_DIR / area / f"{symbol}.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return ()
    rows = [r for r in d.get("earnings_dates") or [] if r.get("reported_eps") is not None and r.get("date")]
    rows = sorted(rows, key=lambda r: r["date"])
    return tuple((r["date"], r.get("eps_estimate"), r["reported_eps"], r.get("surprise_pct")) for r in rows)


def earnings_events(symbol: str, area: str, px: pd.DataFrame, mkt_close: pd.Series | None = None) -> pd.DataFrame:
    """One row per reported quarter with its first reaction session in the daily bars `px` (Open/High/Low/Close).

    Columns: react_day, surprise_pct, sue (surprise / stdev of the previous 8 surprises, >= 4 needed),
    eps, est, eps_yoy (vs the report 4 quarters earlier), gap (open vs previous close), ear_1d / ear_3d
    (close before -> close 1 / 3 sessions after, minus the market when `mkt_close` is given),
    react_low, react_close, react_ibs (where the reaction day closed in its range).
    """
    reps = _reports(symbol, area)
    cols = ["react_day", "surprise_pct", "sue", "eps", "est", "eps_yoy", "gap", "ear_1d", "ear_3d",
            "react_low", "react_close", "react_ibs"]
    if not reps or px is None or len(px) < 5:
        return pd.DataFrame(columns=cols)
    idx = px.index
    o, h, l, c = (px[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    mk = mkt_close.reindex(idx).ffill().to_numpy(float) if mkt_close is not None else None
    out = []
    for date, est, eps, surp in reps:
        day = pd.Timestamp(date[:10])
        after_noon = date[11:13].isdigit() and int(date[11:13]) >= 12
        i = idx.searchsorted(day, side="right" if after_noon else "left")
        if not 0 < i < len(idx):
            continue
        j = min(i + 2, len(idx) - 1)
        ear1, ear3 = c[i] / c[i - 1] - 1, c[j] / c[i - 1] - 1
        if mk is not None and np.isfinite(mk[i - 1]):
            ear1 -= mk[i] / mk[i - 1] - 1
            ear3 -= mk[j] / mk[i - 1] - 1
        rng = h[i] - l[i]
        out.append({"react_day": idx[i], "surprise_pct": surp, "eps": eps, "est": est,
                    "gap": o[i] / c[i - 1] - 1, "ear_1d": ear1, "ear_3d": ear3,
                    "react_low": l[i], "react_close": c[i],
                    "react_ibs": (c[i] - l[i]) / rng if rng > 0 else np.nan})
    ev = pd.DataFrame(out, columns=[c_ for c_ in cols if c_ not in ("sue", "eps_yoy")] + ["sue", "eps_yoy"])
    if ev.empty:
        return ev[cols]
    ev = ev.sort_values("react_day").drop_duplicates("react_day", keep="last").reset_index(drop=True)
    diff = pd.to_numeric(ev["eps"], errors="coerce") - pd.to_numeric(ev["est"], errors="coerce")
    sd = diff.shift(1).rolling(8, min_periods=4).std()
    ev["sue"] = (diff / sd.where(sd > 0)).replace([np.inf, -np.inf], np.nan)
    eps = pd.to_numeric(ev["eps"], errors="coerce")
    prev = eps.shift(4)
    ev["eps_yoy"] = ((eps - prev) / prev.abs().where(prev.abs() > 0)).replace([np.inf, -np.inf], np.nan)
    return ev[cols]


def asof_earnings(dates, ev: pd.DataFrame, close: pd.Series | None = None) -> pd.DataFrame:
    """Earnings state on each date in `dates`: last report already reacted to, and days until the next one.

    days_to_next_earnings uses the real next report date, which in history was known only ~2-6 weeks ahead:
    fine as a risk filter (it can only make us avoid more), don't use it as a predictive feature far ahead.
    """
    dates = pd.DatetimeIndex(pd.to_datetime(dates))
    res = pd.DataFrame(index=range(len(dates)))
    res["date"] = dates
    names = ["days_since_earnings", "days_to_next_earnings", "last_surprise", "last_sue", "last_ear",
             "last_eps_yoy", "above_react_close"]
    if ev is None or ev.empty:
        for n in names:
            res[n] = np.nan
        return res.set_index("date")[names]
    rd = pd.DatetimeIndex(ev["react_day"])
    k = rd.searchsorted(dates, side="right") - 1          # last report with react_day <= date
    has = k >= 0
    kk = np.clip(k, 0, len(ev) - 1)
    res["days_since_earnings"] = np.where(has, (dates - rd[kk]).days, np.nan)
    nxt = k + 1
    has_n = nxt < len(ev)
    res["days_to_next_earnings"] = np.where(has_n, (rd[np.clip(nxt, 0, len(ev) - 1)] - dates).days, np.nan)
    for src, dst in (("surprise_pct", "last_surprise"), ("sue", "last_sue"), ("ear_3d", "last_ear"),
                     ("eps_yoy", "last_eps_yoy")):
        res[dst] = np.where(has, pd.to_numeric(ev[src], errors="coerce").to_numpy()[kk], np.nan)
    if close is not None:
        cl = pd.Series(close).reindex(dates, method="ffill").to_numpy(float)
        rc = ev["react_close"].to_numpy(float)[kk]
        res["above_react_close"] = np.where(has, (cl > rc).astype(float), np.nan)
    else:
        res["above_react_close"] = np.nan
    return res.set_index("date")[names]


def earnings_between(ev: pd.DataFrame, start, end) -> np.ndarray:
    """True where a report's first reaction session falls in (start, end] (e.g. during a trade)."""
    start = pd.DatetimeIndex(pd.to_datetime(start))
    end = pd.DatetimeIndex(pd.to_datetime(end))
    if ev is None or ev.empty:
        return np.zeros(len(start), bool)
    rd = pd.DatetimeIndex(ev["react_day"])
    a = rd.searchsorted(start, side="right")
    b = rd.searchsorted(end, side="right")
    return (b > a) & ~end.isna()
