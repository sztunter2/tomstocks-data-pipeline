"""The one definition of TomStocks' bullish signals, the short-downtrend filter and the signal strength.

Used by scripts/find_data.py (what the apps show on the chart, in the Signals list and in notifications),
notebooks/stats_refined.ipynb and notebooks/signal_game2.ipynb, and mirrored in the desktop Signal Game
(apps/desktopApp/.../game/GameSignals.kt; scripts/make_game_expected.py writes the parity fixtures its tests use).

Rules (values from config/settings.json; change them there and nowhere else):
  candle patterns   hammer, inverted_hammer, engulfing_bull, piercing_line (TA-Lib with config/candle_settings.json:
                    block "1d" for daily bars, "1week" for weekly and monthly bars)
  pattern filter    VOL_SIGNIFICANT  volume >= vol_ratio_threshold x its vol_ratio_window-bar average (incl. the bar)
                    DOWNTREND_SHORT  "the stock just fell", measured by "downtrend_method" (see apply_downtrend):
                                     cmo (default)  CMO(cmo_len) < cmo_thres  or  the previous bar's CMO < cmo_thres_prev
                                     drop_atr       5-bar change <= downtrend_drop_atr x ATR
                                     rsi2           RSI(2) < downtrend_rsi2
                                     xs_rank        5-day return in the bottom downtrend_xs_rank of the market that day
                                                    (21 days on monthly bars)
                                     excess         5-day return minus the market index <= downtrend_excess_pct
                                                    (21 days and twice the threshold on monthly bars)
                                     none           every bar
  RSI_OVERSOLD      RSI(14) crosses below rsi_oversold_threshold on a VOL_SIGNIFICANT bar (no CMO filter)
  strength 1-5      "strength" block, dziennik/sygnaly ulepszenia/18 (signal_strength)
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "settings.json"
MARKET_DIR = ROOT / "market"

PATTERNS = ["hammer", "inverted_hammer", "engulfing_bull", "piercing_line"]

# Interval -> block of config/candle_settings.json (there is no monthly block; monthly uses the weekly one)
CANDLE_BLOCK = {"1d": "1d", "1w": "1week", "1wk": "1week", "1W": "1week", "1week": "1week",
                "1M": "1week", "1mo": "1week"}

RULE_KEYS = ("cmo_len", "cmo_thres", "cmo_thres_prev", "vol_ratio_window", "vol_ratio_threshold",
             "rsi_oversold_threshold", "downtrend_method")

DOWNTREND_METHODS = ("cmo", "drop_atr", "rsi2", "xs_rank", "excess", "none")


def _config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def signal_settings(interval: str = "1d", market: str | None = None) -> dict:
    """Settings for add_indicators / add_candle_patterns on bars of `interval`, from config/settings.json."""
    data = _config()["data"]
    s = {**data, "interval": CANDLE_BLOCK.get(interval, interval)}
    if market:
        s["market"] = market
    return s


def strength_settings() -> dict:
    return _config().get("strength", {})


def rules_text(settings: dict | None = None) -> str:
    s = settings or signal_settings()
    method = s.get("downtrend_method", "cmo")
    down = {
        "cmo": f"CMO({s['cmo_len']}) < {s['cmo_thres']} (or previous < {s['cmo_thres_prev']})",
        "drop_atr": f"a 5-bar drop of at least {abs(s.get('downtrend_drop_atr', -2.0))} ATR",
        "rsi2": f"RSI(2) < {s.get('downtrend_rsi2', 10)}",
        "xs_rank": f"a 5-day return in the bottom {s.get('downtrend_xs_rank', 0.1):.0%} of the market",
        "excess": f"a 5-day return at least {abs(s.get('downtrend_excess_pct', -5.0))}% under the market index",
        "none": "no downtrend filter",
    }.get(method, method)
    return (f"patterns on bars with volume >= {s['vol_ratio_threshold']}x its {s['vol_ratio_window']}-bar average and "
            f"{down}; RSI_OVERSOLD = RSI(14) crossing below {s['rsi_oversold_threshold']} on that volume")


def pattern_filter(df) -> np.ndarray:
    """Bars on which a candle pattern counts as a signal (needs add_indicators columns)."""
    return ((df["VOL_SIGNIFICANT"] == 1) & (df["DOWNTREND_SHORT"] == 1)).to_numpy()


# --- Market context (scripts/market_breadth.py -> market/context_<area>_<name>.parquet) ---

_CONTEXT: dict = {}


def context_series(area: str | None, name: str, symbol: str | None) -> pd.Series | None:
    """One ticker's daily series from the market context (cached per process); None when it isn't there."""
    if not area or not symbol:
        return None
    key = (area, name)
    if key not in _CONTEXT:
        p = MARKET_DIR / f"context_{area}_{name}.parquet"
        try:
            _CONTEXT[key] = pd.read_parquet(p) if p.exists() else None
        except Exception:
            _CONTEXT[key] = None
    frame = _CONTEXT[key]
    if frame is None or symbol not in frame.columns:
        return None
    return frame[symbol].dropna()


def bar_ends(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """The last calendar day each bar covers: the day before the next bar (works for bars labelled by their first
    or last day); the newest bar runs to today."""
    idx = pd.DatetimeIndex(index)
    if len(idx) == 0:
        return idx
    nxt = idx[1:] - pd.Timedelta(days=1)
    return nxt.append(pd.DatetimeIndex([max(idx[-1], pd.Timestamp.today().normalize())]))


def asof_values(series: pd.Series | None, when: pd.DatetimeIndex) -> np.ndarray:
    """series' value on or before each date of `when` (NaN before it starts / without a series)."""
    if series is None or series.empty:
        return np.full(len(when), np.nan)
    s = series.sort_index()
    i = s.index.searchsorted(pd.DatetimeIndex(when), side="right") - 1
    vals = s.to_numpy(dtype=float)
    return np.where(i >= 0, vals[np.clip(i, 0, len(vals) - 1)], np.nan)


# --- Short downtrend ---

def apply_downtrend(df: pd.DataFrame, settings: dict, symbol: str | None = None, area: str | None = None,
                    interval: str = "1d") -> pd.DataFrame:
    """Sets df["DOWNTREND_SHORT"] by settings["downtrend_method"] (in place; returns df). "cmo" keeps the column
    add_indicators made. The market methods (xs_rank, excess) need the market context; without it (an area without
    one, or a ticker missing from it) the bar falls back to CMO."""
    method = settings.get("downtrend_method", "cmo")
    if method == "cmo" or df is None or df.empty:
        return df
    c = df["Close"].astype(float)
    if method == "none":
        dt = pd.Series(True, index=df.index)
    elif method == "drop_atr":
        atr = df["ATR"].where(df["ATR"] > 0) if "ATR" in df else np.nan
        dt = (c - c.shift(5)) / atr <= float(settings.get("downtrend_drop_atr", -2.0))
    elif method == "rsi2":
        delta = c.diff()
        up = delta.clip(lower=0).ewm(alpha=1 / 2, adjust=False, min_periods=2).mean()
        dn = (-delta.clip(upper=0)).ewm(alpha=1 / 2, adjust=False, min_periods=2).mean()
        rsi2 = 100 - 100 / (1 + up / dn.replace(0, np.nan))
        rsi2 = rsi2.where(dn > 0, 100.0)
        dt = rsi2 < float(settings.get("downtrend_rsi2", 10))
    elif method in ("xs_rank", "excess"):
        n = 21 if interval in ("1M", "1mo") else 5
        name = f"ret{n}_rank" if method == "xs_rank" else f"excess{n}"
        series = context_series(area, name, symbol)
        if series is None:
            return df   # no context: CMO as computed
        vals = pd.Series(asof_values(series, bar_ends(df.index)), index=df.index)
        if method == "xs_rank":
            hit = vals <= float(settings.get("downtrend_xs_rank", 0.10))
        else:
            thr = float(settings.get("downtrend_excess_pct", -5.0)) * (2 if n == 21 else 1)
            hit = vals <= thr
        # Bars before the context starts keep CMO
        dt = hit.where(vals.notna(), df["DOWNTREND_SHORT"] == 1)
    else:
        raise ValueError(f"unknown downtrend_method {method!r}; one of {DOWNTREND_METHODS}")
    df["DOWNTREND_SHORT"] = dt.fillna(False).astype(int)
    return df


# --- Signal strength 1-5 (dziennik note 18) ---

STRENGTH_NAMES = {1: "Risky", 2: "Weak", 3: "Medium", 4: "Good", 5: "Strong"}


def report_reactions(symbol: str, area: str) -> tuple[list, bool]:
    """Days the market first reacts to each earnings report of `symbol` (past and scheduled; a report after noon
    New York time moves the next day), and whether the ticker has earnings dates at all."""
    p = ROOT / "fundamentals" / area / f"{symbol}.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return [], False
    out = []
    for r in d.get("earnings_dates") or []:
        s = str(r.get("date") or "")
        try:
            day = pd.Timestamp(s[:10])
        except Exception:
            continue
        if s[11:13].isdigit() and int(s[11:13]) >= 12:
            day += pd.Timedelta(days=1)
        out.append(day)
    out = sorted(set(out))
    return out, bool(out)


def signal_strength(types: list[str], *, area: str, interval: str, mom_rank: float | None,
                    days_to_report: float | None, has_reports: bool, liquid: bool | None, partial: bool,
                    cfg: dict | None = None) -> tuple[int, str]:
    """Strength 1-5 of a bar's signals and why (dziennik/sygnaly ulepszenia/18, v1); (0, "") without signals.

    5 leader + report > safe days + RSI oversold · 4 leader + report > safe days + candle pattern · 3 leader +
    report in (risky, safe] days · 2 not a leader · 1 report within risky days. Then: weekly / monthly at most 4,
    no earnings dates at most 3, a rebound alone at most 3, illiquid at most 2, a forming candle one lower.
    """
    if not types:
        return 0, ""
    c = cfg if cfg is not None else strength_settings()
    top = float(c.get("leader_top", 0.20))
    safe = float(c.get("report_safe_days", 30))
    risky = float(c.get("report_risky_days", 7))
    ranked = area in c.get("ranked_areas", ["sp500", "europe", "poland"])
    why = []
    leader = ranked and mom_rank is not None and np.isfinite(mom_rank) and mom_rank >= 1 - top
    if days_to_report is not None and np.isfinite(days_to_report) and days_to_report <= risky:
        s = 1
        why.append(f"report in {int(days_to_report)} day{'s' if int(days_to_report) != 1 else ''}")
    elif not ranked:
        s = 2
        why.append("no leader ranking for this market")
    elif not leader:
        s = 2
        why.append(f"not a leader (momentum top {max(1, round((1 - mom_rank) * 100))}%)" if mom_rank is not None and np.isfinite(mom_rank)
                   else "no momentum rank yet")
    else:
        why.append(f"leader (momentum top {max(1, round((1 - mom_rank) * 100))}%)")
        if days_to_report is None or not np.isfinite(days_to_report):
            s = 5 if "RSI_OVERSOLD" in types else 4
            if not has_reports:
                why.append("no earnings dates")
            else:
                why.append("next report not known")
            s = min(s, 3)
        elif days_to_report > safe:
            s = 5 if "RSI_OVERSOLD" in types else 4
            why.append(f"report in {int(days_to_report)} days")
        else:
            s = 3
            why.append(f"report in {int(days_to_report)} days (inside {int(safe)})")
    if s >= 2 and set(types) == {"rebound"} and s > 3:
        s = 3
    if interval in ("1w", "1M", "1wk", "1mo") and s > int(c.get("max_weekly_monthly", 4)):
        s = int(c.get("max_weekly_monthly", 4))
        why.append("weekly / monthly: at most 4")
    if liquid is False and s > 2:
        s = 2
        why.append("low liquidity")
    if partial and s > 1:
        s -= 1
        why.append("candle still forming")
    if "RSI_OVERSOLD" in types:
        why.append("RSI oversold")
    elif any(t != "rebound" for t in types):
        why.append("candle pattern")
    else:
        why.append("rebound")
    return s, " · ".join(why)


def strength_column(df: pd.DataFrame, signals: list, *, symbol: str, area: str, interval: str,
                    daily: pd.DataFrame | None, partial_last: bool, cfg: dict | None = None) -> tuple[list, list]:
    """Strength and reasons for each bar of `df` given its list of signal names (empty list = no signal)."""
    c = cfg if cfg is not None else strength_settings()
    n = len(df)
    strengths, whys = [0] * n, [""] * n
    rows = [i for i in range(n) if signals[i]]
    if not rows:
        return strengths, whys
    ends = bar_ends(df.index)
    mom = asof_values(context_series(area, "mom_rank", symbol), ends)
    reactions, has_reports = report_reactions(symbol, area)
    react = pd.DatetimeIndex(reactions)
    min_dv = (c.get("min_dv20") or {}).get(area)
    dv = None
    if min_dv and daily is not None and len(daily):
        dv = asof_values((daily["Close"] * daily["Volume"]).rolling(20, min_periods=10).median(), ends)
    for i in rows:
        e = ends[i]
        days = np.nan
        if len(react):
            k = react.searchsorted(e, side="right")
            if k < len(react):
                days = (react[k] - e).days
        liquid = None if dv is None or not np.isfinite(dv[i]) else bool(dv[i] >= min_dv)
        s, w = signal_strength(list(signals[i]), area=area, interval=interval, mom_rank=float(mom[i]),
                               days_to_report=days, has_reports=has_reports, liquid=liquid,
                               partial=partial_last and i == n - 1, cfg=c)
        strengths[i], whys[i] = s, w
    return strengths, whys
