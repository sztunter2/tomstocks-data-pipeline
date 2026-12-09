"""Load all daily CSVs of one market into aligned (dates x tickers) arrays, cached as .npz.

Prices are split/dividend adjusted with Adj Close / Close. Cells where a ticker has no bar
(local holiday, before listing) are forward-filled inside the ticker's lifetime so rolling
windows don't break, and flagged in `real` so nobody trades on them.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

LAB = Path(__file__).resolve().parent
DATA = LAB.parent / "all_data"
CACHE = LAB / "cache"

MARKETS = ["sp500", "europe", "poland", "crypto", "indexes", "currencies"]
# Markets where volume is meaningful and liquidity filtering makes sense
LIQUID_FILTER = {"sp500", "europe", "poland", "crypto"}
DAYS_PER_YEAR = {"crypto": 365}


def _read(path: Path) -> pd.DataFrame | None:
    try:
        df = pd.read_csv(path)
    except Exception:
        return None
    if df.empty or "Close" not in df:
        return None
    df.index = pd.to_datetime(df["Date"].astype(str).str[:10], errors="coerce")
    df = df[~df.index.isna()]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[df["Close"] > 0]
    if len(df) < 30:
        return None
    adj = (df["Adj Close"] / df["Close"]) if "Adj Close" in df else 1.0
    adj = pd.Series(adj, index=df.index).replace([np.inf, -np.inf], np.nan).fillna(1.0)
    out = pd.DataFrame({
        "O": df["Open"] * adj, "H": df["High"] * adj, "L": df["Low"] * adj,
        "C": df["Close"] * adj, "V": df["Volume"].fillna(0),
        "DV": df["Close"] * df["Volume"].fillna(0),  # traded value, unadjusted price
    })
    # Repair broken OHLC rows (open 0 etc.)
    for k in ("O", "H", "L"):
        bad = ~(out[k] > 0)
        out.loc[bad, k] = out.loc[bad, "C"]
    out["H"] = out[["O", "H", "L", "C"]].max(axis=1)
    out["L"] = out[["O", "H", "L", "C"]].min(axis=1)
    return out


def build(market: str) -> Path:
    files = sorted((DATA / f"data_{market}_1d").glob("*.csv"))
    per = {}
    for f in files:
        d = _read(f)
        if d is not None:
            per[f.stem] = d
    tickers = sorted(per)
    fields = {}
    for k in ("O", "H", "L", "C", "V", "DV"):
        fields[k] = pd.concat({t: per[t][k] for t in tickers}, axis=1).sort_index()
    dates = fields["C"].index
    real = fields["C"].notna()
    # lifetime = between first and last real bar
    alive = real.cummax() & real[::-1].cummax()[::-1]
    C = fields["C"].ffill().where(alive)
    out = {"C": C}
    for k in ("O", "H", "L"):
        out[k] = fields[k].where(real, C)
    out["V"] = fields["V"].where(real, 0.0)
    out["DV"] = fields["DV"].where(real, 0.0)
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"panel_{market}.npz"
    np.savez_compressed(
        path,
        dates=dates.values.astype("datetime64[D]"),
        tickers=np.array(tickers),
        real=real.values,
        **{k: v.values.astype(np.float32) for k, v in out.items()},
    )
    return path


def _stale(market: str, path: Path) -> bool:
    if not path.exists():
        return True
    src = DATA / f"data_{market}_1d"
    newest = max((f.stat().st_mtime for f in src.glob("*.csv")), default=0)
    return newest > path.stat().st_mtime


def load(market: str, rebuild: bool = False) -> dict:
    path = CACHE / f"panel_{market}.npz"
    if rebuild or _stale(market, path):
        build(market)
    z = np.load(path, allow_pickle=False)
    p = {k: z[k] for k in z.files}
    p["dates"] = pd.DatetimeIndex(p["dates"])
    p["market"] = market
    return p
