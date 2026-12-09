"""Signal strength v2: points from the criteria picked in dziennik/sygnaly ulepszenia/19 (Nov 2026).

Every bullish signal (green arrow) and bearish signal (red arrow) gets a score = the number of its confirmations
that hold, then a level from the score with each level's gates (what a level requires and excludes):

  bullish                                     bearish (mirror)
  ★5  score >= t5, type RSI oversold or       score >= t5, type RSI overbought or bearish engulfing,
      bullish engulfing, liquid, price >= 3,  liquid, price >= 3, not after a 20-day rise >= 25%, not above
      not after a 20-day drop >= 25%, not     EMA200, last report not a beat
      below EMA200, last report not a miss
  ★4  score >= t4, a candle pattern (or RSI   score >= t4, a candle pattern (or RSI overbought on weekly /
      oversold on weekly / monthly), liquid   monthly), liquid
  ★3  score >= t3                             score >= t3
  ★2  score >= t2                             score >= t2
  ★1  the rest                                the rest

The thresholds (config/settings.json "strength_v2") are set by scripts/calibrate_strength.py so that S&P 500 daily
gets the number of signals per day the note asks for (★5 1, ★4 2, ★3 5), and weekly / monthly the same share of their
signals ("by_interval" holds their own thresholds: their scores and gates differ from daily's). Each confirmation
counts 1 point.

The levels form a ladder, t5 >= t4 >= t3 >= t2 (thresholds() enforces it): a higher score never gives a lower level,
and a gate only caps the level, so a signal with a ★4 / ★5 score that misses their gates is ★3, never ★2. That keeps
★3 more common than ★4 and ★4 more common than ★5.
"""
from __future__ import annotations

import json
from functools import lru_cache

import numpy as np
import pandas as pd

from core.sygnaly import ROOT, asof_values, bar_ends

CANDLES_BULL = {"hammer", "inverted_hammer", "engulfing", "engulfing_bull", "piercing_line"}
CANDLES_BEAR = {"shooting_star", "hanging_man", "dark_cloud_cover", "evening_star", "engulfing"}

DEFAULTS = {
    "version": "v2",
    "bull": {"t5": 9, "t4": 7, "t3": 5, "t2": 1},
    "bear": {"t5": 9, "t4": 7, "t3": 5, "t2": 1},
    "min_price": {"sp500": 3.0},
    "min_dv20": {"sp500": 2000000, "poland": 500000, "crypto": 1000000},
}


def settings() -> dict:
    cfg = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8")).get("strength_v2", {})
    out = {**DEFAULTS, **cfg}
    for side in ("bull", "bear"):
        out[side] = {**DEFAULTS[side], **cfg.get(side, {})}
    return out


def thresholds(c: dict, side: str, interval: str) -> dict:
    """The side's thresholds for an interval ("by_interval" over the base ones), made a ladder t5 >= t4 >= t3 >= t2."""
    t = {**c[side], **(((c.get("by_interval") or {}).get(interval) or {}).get(side) or {})}
    t5 = int(t["t5"])
    t4 = min(int(t["t4"]), t5)
    t3 = min(int(t["t3"]), t4)
    return {"t5": t5, "t4": t4, "t3": t3, "t2": min(int(t["t2"]), t3)}


@lru_cache(maxsize=1)
def sp500_members() -> frozenset:
    p = ROOT / "tickers" / "sp_companies.csv"
    try:
        d = pd.read_csv(p)
        return frozenset(d.loc[d["index"] == "sp500_large", "symbol"].astype(str))
    except Exception:
        return frozenset()


def rsi(close: pd.Series, n: int) -> pd.Series:
    """Wilder's RSI (as TA-Lib)."""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _earnings(symbol: str, area: str, daily: pd.DataFrame | None, ends: pd.DatetimeIndex) -> pd.DataFrame:
    """last_surprise and last_eps_yoy as of each bar end (NaN without reports)."""
    try:
        from core.wyniki import asof_earnings, earnings_events
        ev = earnings_events(symbol, area, daily) if daily is not None and len(daily) else None
        return asof_earnings(ends, ev).reset_index(drop=True)
    except Exception:
        return pd.DataFrame({"last_surprise": np.full(len(ends), np.nan), "last_eps_yoy": np.full(len(ends), np.nan)})


def _col(df: pd.DataFrame, name: str, fill=np.nan) -> np.ndarray:
    return df[name].to_numpy(dtype=float) if name in df.columns else np.full(len(df), fill, dtype=float)


def strength_v2(df: pd.DataFrame, bull: list, bear: list, *, symbol: str, area: str, interval: str,
                daily: pd.DataFrame | None, cfg: dict | None = None, collect: list | None = None):
    """Strength 1-5 and the reasons for each bar's bullish (`bull`) and bearish (`bear`) signal lists.

    `df` has add_indicators columns (Close, High, Low, EMA_50, EMA_200, ATR, RSI, vol_ratio, ADX_14, DMP_14, DMN_14,
    DONCH_POS_55, TREND_SCORE, DROP_ATR_5, DROP_ATR_20). Returns (bull_strength, bull_why, bear_strength, bear_why),
    lists aligned to df (0 / "" where a bar has no signal of that side). `collect` (calibration) gets
    (side, bar index, score, passes ★5 gates, passes ★4 gates) for every signal.
    """
    c = cfg or settings()
    tb, ts = thresholds(c, "bull", interval), thresholds(c, "bear", interval)
    n = len(df)
    out = [[0] * n, [""] * n, [0] * n, [""] * n]
    rows_b = [i for i in range(n) if bull[i]]
    rows_s = [i for i in range(n) if bear[i]]
    if not rows_b and not rows_s:
        return tuple(out)

    close, high, low = _col(df, "Close"), _col(df, "High"), _col(df, "Low")
    ema50, ema200, atr = _col(df, "EMA_50"), _col(df, "EMA_200"), _col(df, "ATR")
    rsi14, vr = _col(df, "RSI"), _col(df, "vol_ratio")
    adx, dmp, dmn = _col(df, "ADX_14"), _col(df, "DMP_14"), _col(df, "DMN_14")
    donch, trend = _col(df, "DONCH_POS_55"), _col(df, "TREND_SCORE")
    d5, d20 = _col(df, "DROP_ATR_5"), _col(df, "DROP_ATR_20")
    rsi2 = rsi(df["Close"].astype(float), 2).to_numpy(dtype=float)
    ret20 = (df["Close"] / df["Close"].shift(20) - 1).to_numpy(dtype=float) * 100
    ends = bar_ends(df.index)
    earn = _earnings(symbol, area, daily, ends)
    surprise = earn["last_surprise"].to_numpy(dtype=float)
    eps_yoy = earn["last_eps_yoy"].to_numpy(dtype=float)
    min_dv = (c.get("min_dv20") or {}).get(area)
    liquid = np.ones(n, dtype=bool)
    if min_dv and daily is not None and len(daily):
        dv = asof_values((daily["Close"] * daily["Volume"]).rolling(20, min_periods=10).median(), ends)
        liquid = ~(np.isfinite(dv) & (dv < min_dv))
    price_ok = close >= float((c.get("min_price") or {}).get(area, 0))
    member = symbol in sp500_members()
    weekly = interval in ("1w", "1M", "1wk", "1mo")
    near = lambda x, i: np.isfinite(atr[i]) and atr[i] > 0 and any(
        np.isfinite(e[i]) and abs(x[i] - e[i]) <= atr[i] for e in (ema50, ema200))
    has = lambda lists, i: bool(lists[i]) if 0 <= i < n else False

    def level(score, t, g5, g4):
        if score >= t["t5"] and g5:
            return 5
        if score >= t["t4"] and g4:
            return 4
        if score >= t["t3"]:
            return 3
        return 2 if score >= t["t2"] else 1

    def finish(i, s, points, notes, side):
        why = f"score {len(points)}" + (": " + " · ".join(points) if points else "")
        if notes:
            why += " | " + " · ".join(notes)
        out[side][i], out[side + 1][i] = s, why

    for i in rows_b:
        t = set(bull[i])
        candle = bool(t & CANDLES_BULL)
        rsi_sig = "RSI_OVERSOLD" in t
        p = []
        if d5[i] <= -2: p.append("drop 5 bars ≥ 2 ATR")
        if d20[i] <= -3: p.append("drop 20 bars ≥ 3 ATR")
        if rsi2[i] < 15: p.append("RSI(2) < 15")
        if rsi2[i] < 10: p.append("RSI(2) < 10")
        if rsi2[i] < 5: p.append("RSI(2) < 5")
        if vr[i] >= 1.2: p.append("volume ≥ 1.2×")
        if vr[i] >= 1.5: p.append("volume ≥ 1.5×")
        if vr[i] >= 2.0: p.append("volume ≥ 2×")
        if vr[i] <= 1.0: p.append("volume ≤ 1× (no panic)")
        if adx[i] >= 20 and dmp[i] > dmn[i]: p.append("ADX ≥ 20, +DI > −DI")
        if eps_yoy[i] > 0: p.append("EPS growing y/y")
        prev = set(bull[i - 1]) if i > 0 else set()
        if (rsi_sig and candle) or (rsi_sig and prev & CANDLES_BULL) or (candle and "RSI_OVERSOLD" in prev):
            p.append("pattern + RSI oversold")
        if not any(has(bear, k) for k in (i - 2, i - 1, i)): p.append("no red arrow in 3 bars")
        if member: p.append("S&P 500 member")
        if near(low, i): p.append("low at EMA50 / EMA200")
        if donch[i] <= 0.2: p.append("low of 55-bar channel")
        if trend[i] >= 3: p.append("trend score 3")
        if rsi14[i] <= 35: p.append("RSI(14) ≤ 35")
        if surprise[i] > 0: p.append("last report beat")
        notes = []
        g5 = bool(rsi_sig or ({"engulfing", "engulfing_bull"} & t))
        if not g5: notes.append("not ★5: no RSI oversold / engulfing")
        for bad, txt in ((not liquid[i], "low liquidity"), (not price_ok[i], "price under the minimum"),
                         (ret20[i] <= -25, "fell ≥ 25% in 20 bars"), (close[i] < ema200[i], "below EMA200"),
                         (surprise[i] < 0, "last report missed")):
            if bad:
                g5 = False
                notes.append(f"not ★5: {txt}")
        g4 = bool(candle or (rsi_sig and weekly)) and bool(liquid[i])
        if collect is not None: collect.append(("bull", i, len(p), g5, g4))
        finish(i, level(len(p), tb, g5, g4), p, notes, 0)

    for i in rows_s:
        t = set(bear[i])
        candle = bool(t & CANDLES_BEAR)
        rsi_sig = "RSI_OVERBOUGHT" in t
        p = []
        if d5[i] >= 2: p.append("rise 5 bars ≥ 2 ATR")
        if d20[i] >= 3: p.append("rise 20 bars ≥ 3 ATR")
        if rsi2[i] > 85: p.append("RSI(2) > 85")
        if rsi2[i] > 90: p.append("RSI(2) > 90")
        if rsi2[i] > 95: p.append("RSI(2) > 95")
        if vr[i] >= 1.2: p.append("volume ≥ 1.2×")
        if vr[i] >= 1.5: p.append("volume ≥ 1.5×")
        if vr[i] >= 2.0: p.append("volume ≥ 2×")
        if vr[i] <= 1.0: p.append("volume ≤ 1×")
        if adx[i] >= 20 and dmn[i] > dmp[i]: p.append("ADX ≥ 20, −DI > +DI")
        if eps_yoy[i] < 0: p.append("EPS falling y/y")
        prev = set(bear[i - 1]) if i > 0 else set()
        both_now = rsi_sig and candle
        if both_now or (rsi_sig and prev & CANDLES_BEAR) or (candle and "RSI_OVERBOUGHT" in prev):
            p.append("pattern + RSI overbought")
        if not any(has(bull, k) for k in (i - 2, i - 1, i)): p.append("no green arrow in 3 bars")
        if member: p.append("S&P 500 member")
        if near(high, i): p.append("high at EMA50 / EMA200")
        if donch[i] >= 0.8: p.append("top of 55-bar channel")
        if trend[i] <= -3: p.append("trend score −3")
        if rsi14[i] >= 65: p.append("RSI(14) ≥ 65")
        if surprise[i] < 0: p.append("last report missed")
        notes = []
        g5 = bool(rsi_sig or "engulfing" in t)
        if not g5: notes.append("not ★5: no RSI overbought / bearish engulfing")
        for bad, txt in ((not liquid[i], "low liquidity"), (not price_ok[i], "price under the minimum"),
                         (ret20[i] >= 25, "rose ≥ 25% in 20 bars"), (close[i] > ema200[i], "above EMA200"),
                         (surprise[i] > 0, "last report beat")):
            if bad:
                g5 = False
                notes.append(f"not ★5: {txt}")
        g4 = bool(candle or (rsi_sig and weekly)) and bool(liquid[i])
        if collect is not None: collect.append(("bear", i, len(p), g5, g4))
        finish(i, level(len(p), ts, g5, g4), p, notes, 2)
    return tuple(out)


BEAR_COLS = ["shooting_star", "hanging_man", "dark_cloud_cover", "evening_star", "engulfing"]


def bear_signal_lists(df: pd.DataFrame, data_cfg: dict) -> list:
    """The red arrows of a frame with add_indicators + add_candle_patterns columns, by find_data's rule: a bearish
    pattern (engulfing < 0) on a VOL_SIGNIFICANT bar with RSI(14) >= bear_rsi_min, or RSI_OVERBOUGHT."""
    n = len(df)
    vol_ok = (df["VOL_SIGNIFICANT"] == 1).to_numpy() if "VOL_SIGNIFICANT" in df else np.ones(n, bool)
    r = df["RSI"]
    ok = vol_ok & (r >= float(data_cfg.get("bear_rsi_min", 0))).to_numpy()
    lim = float(data_cfg.get("rsi_overbought_threshold", 70))
    ob = ((r > lim) & (r.shift(1) <= lim) & (r > 0)).to_numpy() & vol_ok
    out = [[] for _ in range(n)]
    for col in BEAR_COLS:
        if col in df:
            hit = (pd.to_numeric(df[col], errors="coerce").fillna(0).to_numpy() < 0) & ok
            for i in np.flatnonzero(hit):
                out[i].append(col)
    for i in np.flatnonzero(ob):
        out[i].append("RSI_OVERBOUGHT")
    return out
