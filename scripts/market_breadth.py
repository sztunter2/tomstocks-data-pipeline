"""Market breadth and cross-sectional context per area from the daily candles in all_data (local, not published).

market/breadth_<area>.csv
Columns per date:
  n                  companies with at least 200 days of history that traded that day
  pct_above_sma200   % of them closing above their own SMA200 (also sma50)
  new_high_low       companies at a new 52-week closing high minus those at a new low
  ew_ret / ew_index  equal-weight daily return of the area (returns clipped to -90%..+300%) and its index
  ew_above_sma200    1 when the equal-weight index is above its own SMA200 (market regime)

market/context_<area>_<name>.parquet   (dates x tickers, float32; read one ticker's column with
                                        pd.read_parquet(path, columns=[ticker]), see core/sygnaly.py)
  mom_rank      percentile (0..1) of the 12-1 month return (close 21 days ago / close 252 days ago) among the
                area's companies that day: the signal strength's "leader" (top 20% = 0.8 and up)
  ret5_rank     percentile of the 5-day return that day (the downtrend method "xs_rank"; low = fell most)
  ret21_rank    the same over 21 days (monthly bars)
  excess5       5-day return minus the area's index over the same days, in % (the downtrend method "excess")
  excess21      the same over 21 days

Usage: python market_breadth.py [area ...]   (default: sp500 europe poland crypto)
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "market"
AREAS = ["sp500", "europe", "poland", "crypto"]
# The index each area's returns are compared with (all_data area, symbol)
INDEX = {"sp500": ("indexes", "^GSPC"), "europe": ("indexes", "^STOXX50E"), "poland": ("poland", "WIG.WA"),
         "crypto": ("crypto", "BTC-USD")}


def load_closes(area: str) -> pd.DataFrame:
    cols = {}
    for f in sorted((ROOT / "all_data" / f"data_{area}_1d").glob("*.csv")):
        try:
            d = pd.read_csv(f, usecols=["Date", "Close", "Adj Close"])
        except Exception:
            continue
        d.index = pd.to_datetime(d["Date"].astype(str).str[:10], errors="coerce")
        d = d[~d.index.isna() & (d["Close"] > 0)]
        d = d[~d.index.duplicated(keep="last")]
        if len(d) >= 30:
            cols[f.stem] = d["Adj Close"].where(d["Adj Close"] > 0, d["Close"])
    return pd.concat(cols, axis=1).sort_index() if cols else pd.DataFrame()


def breadth(close: pd.DataFrame) -> pd.DataFrame:
    real = close.notna()
    c = close.ffill().where(real.cummax())          # fill local holidays inside each company's life
    hist = real.cumsum() >= 200
    live = real & hist
    ret = (c / c.shift(1) - 1).where(live & real.shift(1, fill_value=False))
    ret = ret[(ret > -0.9) & (ret < 3)]
    sma200 = c.rolling(200, min_periods=200).mean()
    sma50 = c.rolling(50, min_periods=50).mean()
    hi = c.rolling(252, min_periods=200).max()
    lo = c.rolling(252, min_periods=200).min()
    n = live.sum(axis=1)
    out = pd.DataFrame({
        "n": n,
        "pct_above_sma200": ((c > sma200) & live).sum(axis=1) / n.where(n > 0) * 100,
        "pct_above_sma50": ((c > sma50) & live).sum(axis=1) / n.where(n > 0) * 100,
        "new_high_low": ((c >= hi) & live).sum(axis=1) - ((c <= lo) & live).sum(axis=1),
        "ew_ret": ret.mean(axis=1).fillna(0),
    })
    out["ew_index"] = (1 + out["ew_ret"]).cumprod()
    out["ew_above_sma200"] = (out["ew_index"] > out["ew_index"].rolling(200, min_periods=200).mean()).astype(int)
    out = out[out["n"] >= 20]
    out.index.name = "Date"
    return out.round(4)


def index_close(area: str) -> pd.Series | None:
    src, sym = INDEX.get(area, ("indexes", "^GSPC"))
    p = ROOT / "all_data" / f"data_{src}_1d" / f"{sym}.csv"
    if not p.exists():
        return None
    d = pd.read_csv(p, usecols=["Date", "Close", "Adj Close"])
    d.index = pd.to_datetime(d["Date"].astype(str).str[:10], errors="coerce")
    d = d[~d.index.isna() & (d["Close"] > 0)]
    return d["Adj Close"].where(d["Adj Close"] > 0, d["Close"])[~d.index.duplicated(keep="last")].sort_index()


def context(close: pd.DataFrame, idx: pd.Series | None) -> dict:
    """Cross-sectional context (see the module docstring), each a dates x tickers float32 frame."""
    real = close.notna()
    c = close.ffill().where(real.cummax())
    live = real & (real.cumsum() >= 30)
    out = {}
    mom = (c.shift(21) / c.shift(252) - 1).where(live)
    out["mom_rank"] = mom.rank(axis=1, pct=True)
    for n in (5, 21):
        ret = (c / c.shift(n) - 1).where(live)
        ret = ret.where((ret > -0.95) & (ret < 10))
        out[f"ret{n}_rank"] = ret.rank(axis=1, pct=True)
        if idx is not None:
            ix = idx.reindex(c.index).ffill()
            out[f"excess{n}"] = (ret.sub(ix / ix.shift(n) - 1, axis=0)) * 100
    return {k: v.astype("float32") for k, v in out.items()}


def main(areas):
    OUT.mkdir(exist_ok=True)
    for area in areas:
        close = load_closes(area)
        if close.empty:
            print(f"[{area}] no data, skipped")
            continue
        b = breadth(close)
        b.to_csv(OUT / f"breadth_{area}.csv")
        for name, frame in context(close, index_close(area)).items():
            frame.index.name = "Date"
            frame.to_parquet(OUT / f"context_{area}_{name}.parquet", compression="zstd")
        last = b.iloc[-1] if len(b) else None
        print(f"[{area}] {close.shape[1]} companies, {len(b)} days"
              + (f"; {b.index[-1].date()}: {last['pct_above_sma200']:.0f}% above SMA200, "
                 f"new highs-lows {last['new_high_low']:+.0f}" if last is not None else ""))


if __name__ == "__main__":
    main(sys.argv[1:] or AREAS)
