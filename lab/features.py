"""Vectorised features on a (dates x tickers) panel, computed once and cached.

Every feature at row t uses only data up to and including the close of day t.
Trades are entered at the NEXT day's open, so there is no look-ahead.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import panel as P

F32 = np.float32


def _shift(a: np.ndarray, n: int) -> np.ndarray:
    """Row shift: _shift(a, 1)[t] == a[t-1]; negative n looks forward."""
    out = np.full_like(a, np.nan, dtype=F32)
    if n > 0:
        out[n:] = a[:-n]
    elif n < 0:
        out[:n] = a[-n:]
    else:
        out[:] = a
    return out


class Features:
    def __init__(self, market: str, rebuild: bool = False):
        p = P.load(market, rebuild)
        self.market = market
        self.dates: pd.DatetimeIndex = p["dates"]
        self.tickers: np.ndarray = p["tickers"]
        self.O, self.H, self.L, self.C = p["O"], p["H"], p["L"], p["C"]
        self.V, self.DV = p["V"], p["DV"]
        self.real: np.ndarray = p["real"]
        self.T, self.N = self.C.shape
        self.ann = P.DAYS_PER_YEAR.get(market, 252)
        self._c: dict = {}

    # ---------- helpers ----------
    def _df(self, a):
        return pd.DataFrame(a)

    def cache(self, key, fn):
        if key not in self._c:
            self._c[key] = fn()
        return self._c[key]

    def shift(self, a, n=1):
        return _shift(a, n)

    # ---------- universe ----------
    @property
    def elig(self) -> np.ndarray:
        """Tradeable at the close of t AND has a real bar at t+1 to enter on."""
        def f():
            hist = np.cumsum(self.real, axis=0) >= 200
            ok = self.real & hist & np.isfinite(self.C)
            nxt = np.zeros_like(ok)
            nxt[:-1] = self.real[1:]
            ok &= nxt
            cc = self.C / _shift(self.C, 1)
            ok &= ~((cc > 5) | (cc < 0.2))  # broken data, unadjusted splits
            if self.market in P.LIQUID_FILTER:
                dv = self._df(np.where(self.real, self.DV, np.nan)).rolling(20, min_periods=10).median().to_numpy(F32)
                dv = np.where(ok, dv, np.nan)
                q = np.nanpercentile(np.where(np.isfinite(dv), dv, np.nan), 20, axis=1, keepdims=True) \
                    if np.isfinite(dv).any() else 0
                ok &= np.nan_to_num(dv) > np.nan_to_num(q)
                ok &= np.nan_to_num(dv) > 0
            if self.market == "sp500":
                ok &= self.C > 3
            return ok
        return self.cache("elig", f)

    # ---------- returns ----------
    @property
    def cc(self):  # close-to-close return of day t
        return self.cache("cc", lambda: (self.C / _shift(self.C, 1) - 1).astype(F32))

    @property
    def oc(self):  # open-to-close return of day t
        return self.cache("oc", lambda: (self.C / self.O - 1).astype(F32))

    def ret(self, n):
        return self.cache(("ret", n), lambda: (self.C / _shift(self.C, n) - 1).astype(F32))

    def fwd(self, h):
        """Return of a trade entered at open t+1 and exited at close t+h."""
        return self.cache(("fwd", h), lambda: (_shift(self.C, -h) / _shift(self.O, -1) - 1).astype(F32))

    def fwd_mkt(self, h):
        """Equal-weight average of fwd(h) over the eligible universe, per date."""
        def f():
            a = np.where(self.elig, self.fwd(h), np.nan)
            with np.errstate(all="ignore"):
                return np.nanmean(np.clip(a, -0.95, 5), axis=1).astype(F32)
        return self.cache(("fwd_mkt", h), f)

    @property
    def mkt_cc(self):
        """Equal-weight daily return of the universe (used as the benchmark)."""
        def f():
            hist = np.cumsum(self.real, axis=0) >= 200
            a = np.where(hist & self.real & _shift(self.real, 1).astype(bool), self.cc, np.nan)
            with np.errstate(all="ignore"):
                m = np.nanmean(np.clip(a, -0.9, 3), axis=1)
            return np.nan_to_num(m).astype(F32)
        return self.cache("mkt_cc", f)

    @property
    def mkt_index(self):
        return self.cache("mkt_index", lambda: np.cumprod(1 + self.mkt_cc).astype(F32))

    # ---------- indicators ----------
    def sma(self, n, x=None):
        if x is None:
            return self.cache(("sma", n), lambda: self._df(self.C).rolling(n, min_periods=n).mean().to_numpy(F32))
        return self._df(x).rolling(n, min_periods=n).mean().to_numpy(F32)

    def ema(self, n):
        return self.cache(("ema", n), lambda: self._df(self.C).ewm(span=n, adjust=False, min_periods=n).mean().to_numpy(F32))

    def rsi(self, n):
        def f():
            d = self._df(self.C).diff()
            up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
            dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
            return (100 - 100 / (1 + up / dn.replace(0, np.nan))).to_numpy(F32)
        return self.cache(("rsi", n), f)

    @property
    def tr(self):
        def f():
            pc = _shift(self.C, 1)
            return np.fmax(self.H - self.L, np.fmax(np.abs(self.H - pc), np.abs(self.L - pc))).astype(F32)
        return self.cache("tr", f)

    def atr(self, n):
        return self.cache(("atr", n), lambda: self._df(self.tr).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().to_numpy(F32))

    def atr_pct(self, n=14):
        return self.cache(("atr_pct", n), lambda: (self.atr(n) / self.C).astype(F32))

    def hh(self, n):  # highest high of last n bars incl. today
        return self.cache(("hh", n), lambda: self._df(self.H).rolling(n, min_periods=n).max().to_numpy(F32))

    def ll(self, n):
        return self.cache(("ll", n), lambda: self._df(self.L).rolling(n, min_periods=n).min().to_numpy(F32))

    def hc(self, n):  # highest close
        return self.cache(("hc", n), lambda: self._df(self.C).rolling(n, min_periods=n).max().to_numpy(F32))

    def lc(self, n):
        return self.cache(("lc", n), lambda: self._df(self.C).rolling(n, min_periods=n).min().to_numpy(F32))

    def vol(self, n):  # stdev of daily returns
        return self.cache(("vol", n), lambda: self._df(self.cc).rolling(n, min_periods=n).std().to_numpy(F32))

    def vavg(self, n):
        return self.cache(("vavg", n), lambda: self._df(np.where(self.real, self.V, np.nan)).rolling(n, min_periods=max(5, n // 2)).mean().to_numpy(F32))

    def vratio(self, n=20):
        """Today's volume vs. the average of the previous n days."""
        def f():
            with np.errstate(all="ignore"):
                return (self.V / _shift(self.vavg(n), 1)).astype(F32)
        return self.cache(("vratio", n), f)

    @property
    def ibs(self):  # internal bar strength: where the close sits in the day's range
        def f():
            with np.errstate(all="ignore"):
                rng = self.H - self.L
                return np.where(rng > 0, (self.C - self.L) / rng, np.nan).astype(F32)
        return self.cache("ibs", f)

    @property
    def gap(self):
        return self.cache("gap", lambda: (self.O / _shift(self.C, 1) - 1).astype(F32))

    def streak(self):
        """Consecutive up (+) / down (-) closes ending today."""
        def f():
            s = np.sign(np.nan_to_num(self.cc)).astype(np.int16)
            out = np.zeros_like(s)
            for t in range(1, self.T):
                prev = out[t - 1]
                cur = s[t]
                out[t] = np.where(cur == 0, 0, np.where(np.sign(prev) == cur, prev + cur, cur))
            return out
        return self.cache("streak", f)

    def bb_pos(self, n=20, k=2.0):
        def f():
            m = self.sma(n)
            sd = self._df(self.C).rolling(n, min_periods=n).std().to_numpy(F32)
            with np.errstate(all="ignore"):
                return ((self.C - (m - k * sd)) / (2 * k * sd)).astype(F32)
        return self.cache(("bbpos", n, k), f)

    def bb_width(self, n=20):
        def f():
            sd = self._df(self.C).rolling(n, min_periods=n).std().to_numpy(F32)
            return (4 * sd / self.sma(n)).astype(F32)
        return self.cache(("bbw", n), f)

    def maxret(self, n=20):
        return self.cache(("maxret", n), lambda: self._df(self.cc).rolling(n, min_periods=n).max().to_numpy(F32))

    def pct_in_window(self, x, n):
        """Percentile of today's value within its own last n values (time-series rank)."""
        return self._df(x).rolling(n, min_periods=n).rank(pct=True).to_numpy(F32)

    def xrank(self, x, key=None):
        """Cross-sectional percentile rank (0..1) among the eligible universe on each date."""
        def f():
            a = np.where(self.elig, x, np.nan)
            return self._df(a).rank(axis=1, pct=True).to_numpy(F32)
        return f() if key is None else self.cache(("xrank", key), f)

    # ---------- market regime (one value per date, broadcast to all tickers) ----------
    def regime(self, kind):
        def f():
            idx = pd.Series(self.mkt_index)
            if kind == "mkt_up":
                r = idx > idx.rolling(200, min_periods=200).mean()
            elif kind == "mkt_down":
                r = idx < idx.rolling(200, min_periods=200).mean()
            elif kind == "mkt_hivol":
                v = pd.Series(self.mkt_cc).rolling(20).std()
                r = v > v.rolling(250, min_periods=120).median()
            elif kind == "mkt_lovol":
                v = pd.Series(self.mkt_cc).rolling(20).std()
                r = v < v.rolling(250, min_periods=120).median()
            elif kind == "mkt_dip":
                r = idx / idx.rolling(5).max() - 1 < -0.03
            elif kind == "mkt_crash":
                r = idx / idx.rolling(60).max() - 1 < -0.10
            else:
                raise KeyError(kind)
            return np.repeat(r.to_numpy(bool)[:, None], self.N, axis=1)
        return self.cache(("regime", kind), f)

    def calendar(self, kind):
        def f():
            d = self.dates
            if kind.startswith("dow"):
                r = d.dayofweek == int(kind[3:])
            elif kind == "month_end":  # last 2 trading days of the month
                m = pd.Series(d.month, index=d)
                nxt2 = m.shift(-2)
                r = (m != nxt2).to_numpy() & (np.arange(len(d)) < len(d) - 2)
            elif kind == "month_start":  # first 3 trading days
                m = pd.Series(d.month)
                first = (m != m.shift(1)).to_numpy()
                r = first | np.roll(first, 1) | np.roll(first, 2)
            elif kind.startswith("mon"):
                r = d.month == int(kind[3:])
            else:
                raise KeyError(kind)
            return np.repeat(np.asarray(r, bool)[:, None], self.N, axis=1)
        return self.cache(("cal", kind), f)

    # ---------- TA-Lib candle patterns ----------
    def cdl(self, name):
        """+1 bullish / -1 bearish / 0 none for a TA-Lib CDL* pattern (all computed at once, disk-cached)."""
        def all_patterns():
            path = P.CACHE / f"cdl_{self.market}.npz"
            pan = P.CACHE / f"panel_{self.market}.npz"
            if path.exists() and path.stat().st_mtime >= pan.stat().st_mtime:
                z = np.load(path)
                return {k: z[k] for k in z.files}
            import talib
            names = [n for n in talib.get_function_groups()["Pattern Recognition"]]
            res = {n: np.zeros((self.T, self.N), np.int8) for n in names}
            for j in range(self.N):
                live = np.flatnonzero(np.isfinite(self.C[:, j]))
                if len(live) < 30:
                    continue
                a, b = live[0], live[-1] + 1
                o, h, l, c = (x[a:b, j].astype(float) for x in (self.O, self.H, self.L, self.C))
                for n in names:
                    res[n][a:b, j] = np.sign(getattr(talib, n)(o, h, l, c)).astype(np.int8)
            np.savez_compressed(path, **res)
            return res
        return self.cache("cdl_all", all_patterns)[name]

    def cdl_names(self):
        import talib
        return list(talib.get_function_groups()["Pattern Recognition"])
