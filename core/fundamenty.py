"""Fundamentals helpers shared by scripts/fetch_fundamentals.py and scripts/find_data.py."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent


def load_fundamentals(symbol, area):
    """Per-ticker JSON written by fetch_fundamentals.py, or None."""
    p = ROOT / "fundamentals" / area / f"{symbol}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def eps_ttm_points(d):
    """[(effective date, trailing-12-month EPS in the price currency)] from reported quarterly EPS.
    Only 4 consecutive roughly-quarterly reports count; anything else (half-year reporters, gaps)
    yields None for that point. Empty when price and report currencies can't be reconciled."""
    info = d.get("info") or {}
    cur, fin = info.get("currency"), info.get("financialCurrency") or info.get("currency")
    factor = {("GBp", "GBP"): 100.0, ("ILA", "ILS"): 100.0, ("ZAc", "ZAR"): 100.0}.get((cur, fin))
    if factor is None:
        if cur != fin:
            return []
        factor = 1.0
    rep = sorted((pd.Timestamp(r["date"][:10]), r["reported_eps"])
                 for r in d.get("earnings_dates") or [] if r.get("reported_eps") is not None)
    out = []
    for i in range(3, len(rep)):
        win = rep[i - 3:i + 1]
        gaps = [(win[k + 1][0] - win[k][0]).days for k in range(3)]
        ok = all(45 <= g <= 135 for g in gaps)
        # reports usually come out after the close -> usable from the next day
        out.append((rep[i][0] + pd.Timedelta(days=1), sum(e for _, e in win) * factor if ok else None))
    return out


def pe_series(index, close, points):
    """Trailing P/E aligned to a price index (DatetimeIndex): close / last known TTM EPS.
    NaN when EPS is unknown, older than ~5 months, not positive, or the P/E is absurd (>1000)."""
    out = pd.Series(np.nan, index=index, dtype=float)
    pts = [(t, e) for t, e in points if e is not None]
    if not pts or len(index) == 0:
        return out
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    px = pd.DataFrame({"Date": idx.normalize(), "Close": np.asarray(close, dtype=float),
                       "pos": np.arange(len(idx))}).sort_values("Date")
    eps = pd.DataFrame(points, columns=["Date", "eps"]).astype({"eps": float}).sort_values("Date")
    m = pd.merge_asof(px, eps, on="Date", tolerance=pd.Timedelta(days=150))
    pe = (m["Close"] / m["eps"]).where((m["eps"] > 0))
    pe = pe.where((pe > 0) & (pe < 1000))
    out.iloc[m["pos"].to_numpy()] = pe.round(2).to_numpy()
    return out


# ── Per-share series for the price CSVs (the apps divide the close by them: P/E, P/S, P/B, yield) ──
REPORT_LAG = {"annual": 75, "quarterly": 45}   # days from period end until the numbers are public


def _currency_factor(d):
    """Multiplier from the reporting currency to the price currency, or None when they differ."""
    info = d.get("info") or {}
    cur, fin = info.get("currency"), info.get("financialCurrency") or info.get("currency")
    factor = {("GBp", "GBP"): 100.0, ("ILA", "ILS"): 100.0, ("ZAc", "ZAR"): 100.0}.get((cur, fin))
    if factor is None and cur == fin:
        factor = 1.0
    return factor


def _row(stmt, *names):
    if not stmt:
        return None
    for n in names:
        if n in stmt["rows"]:
            return stmt["rows"][n]
    return None


def _ratio_points(stmt, num_names, den_names, lag):
    """[(public date, numerator / denominator)] for every period of a statement."""
    num, den = _row(stmt, *num_names), _row(stmt, *den_names)
    if not num or not den:
        return []
    out = []
    for date, n, s in zip(stmt["dates"], num, den):
        if n is not None and s:
            out.append((pd.Timestamp(date) + pd.Timedelta(days=lag), n / s))
    return out


def _ttm_points(stmt, num_names, den_names, lag):
    """Trailing-12-month sums of a quarterly statement line per share (4 consecutive quarters)."""
    num, den = _row(stmt, *num_names), _row(stmt, *den_names)
    if not num or not den:
        return []
    q = sorted((pd.Timestamp(dt), n, s) for dt, n, s in zip(stmt["dates"], num, den))
    out = []
    for i in range(3, len(q)):
        win = q[i - 3:i + 1]
        gaps = [(win[k + 1][0] - win[k][0]).days for k in range(3)]
        if all(n is not None for _, n, _ in win) and win[-1][2] and all(60 <= g <= 120 for g in gaps):
            out.append((win[-1][0] + pd.Timedelta(days=lag), sum(n for _, n, _ in win) / win[-1][2]))
    return out


def _asof(idx, points, tolerance_days):
    """Values of [(date, value)] carried forward onto a sorted DatetimeIndex (NaN when older than tolerance)."""
    out = np.full(len(idx), np.nan)
    if not points:
        return out
    pts = pd.DataFrame(points, columns=["Date", "v"]).astype({"v": float}).sort_values("Date")
    pts = pts.drop_duplicates("Date", keep="last")
    px = pd.DataFrame({"Date": idx, "pos": np.arange(len(idx))}).sort_values("Date")
    m = pd.merge_asof(px, pts, on="Date", tolerance=pd.Timedelta(days=tolerance_days))
    out[m["pos"].to_numpy()] = m["v"].to_numpy()
    return out


def fundamental_columns(index, d):
    """{column: values aligned to index} of per-share fundamentals in the price currency:
    eps_ttm (reported quarterly EPS, 4 quarters), dps_ttm (dividends with ex-date in the last 365 days),
    sps (revenue per share, TTM where 4 quarters exist, else last fiscal year), bps (book value per share).
    Columns with no value at all are left out."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    idx = idx.normalize()
    cols = {}
    factor = _currency_factor(d)

    eps = eps_ttm_points(d)
    if eps:
        cols["eps_ttm"] = _asof(idx, eps, 150)

    divs = d.get("dividends") or []
    if divs:
        dv = pd.Series([v for _, v in divs], index=pd.to_datetime([t for t, _ in divs])).sort_index()
        csum = np.concatenate([[0.0], dv.cumsum().to_numpy()])
        dates = dv.index.to_numpy()
        hi = np.searchsorted(dates, idx.to_numpy(), side="right")
        lo = np.searchsorted(dates, (idx - pd.Timedelta(days=365)).to_numpy(), side="right")
        vals = csum[hi] - csum[lo]
        vals[idx < dv.index[0] - pd.Timedelta(days=365)] = np.nan   # before the known history
        cols["dps_ttm"] = vals

    if factor is not None:
        rev, shares = ["Total Revenue", "Operating Revenue"], ["Diluted Average Shares", "Basic Average Shares"]
        sps = sorted(_ratio_points(d.get("income_annual"), rev, shares, REPORT_LAG["annual"])
                     + _ttm_points(d.get("income_quarterly"), rev, shares, REPORT_LAG["quarterly"]))
        if sps:
            cols["sps"] = _asof(idx, [(t, v * factor) for t, v in sps], 450)
        eq, sh = ["Common Stock Equity", "Stockholders Equity"], ["Ordinary Shares Number", "Share Issued"]
        bps = sorted(_ratio_points(d.get("balance_annual"), eq, sh, REPORT_LAG["annual"])
                     + _ratio_points(d.get("balance_quarterly"), eq, sh, REPORT_LAG["quarterly"]))
        if bps:
            cols["bps"] = _asof(idx, [(t, v * factor) for t, v in bps], 450)

    return {k: np.round(v, 6) for k, v in cols.items() if np.isfinite(v).any()}
