"""Backtest strategii Squabera: dane -> sygnały -> wejścia (Open t+1) -> wyjścia -> portfel.

Użycie:
    from squaber.backtest import load_settings, run
    S = load_settings()
    res = run(['poland'], start_year=2015, settings=S, n_jobs=8)
    res['trades'], res['baseline'], res['pending']
"""
from __future__ import annotations

import heapq
import json
import os
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ladowanie_danych import load_symbol_data_safe  # noqa: E402  (tylko loader CSV)
from squaber.plynnosc import atr_sma, weird_candles      # noqa: E402
from squaber.swingi import dow_structure                  # noqa: E402
from squaber.sygnaly import szczyty_dna_signals, strefy_popytu_signals  # noqa: E402
from squaber.wyjscia import simulate_exit                 # noqa: E402

DATA_ROOT = ROOT / "all_data"
SETTINGS_PATH = Path(__file__).resolve().parent / "settings.json"
STRATEGY_OF_LEG = {"SD_T1": "SD", "SD_T2": "SD", "SD_CONT": "SD", "SP": "SP"}


def load_settings(path: str | Path = SETTINGS_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def list_symbols(market: str) -> list[str]:
    d = DATA_ROOT / f"data_{market}_1d"
    return sorted(p.stem for p in d.glob("*.csv")) if d.exists() else []


def prepare_df(market: str, symbol: str, settings: dict) -> pd.DataFrame | None:
    """OHLCV + ATR14 + dziwne świece + struktura trendu (OPS/OPD)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = load_symbol_data_safe(symbol, str(DATA_ROOT / f"data_{market}_1d"))
    if df is None or len(df) < 100:
        return None
    df = df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    df = df[(df[["Open", "High", "Low", "Close"]] > 0).all(axis=1)]
    g, sd = settings["general"], settings["szczyty_dna"]
    df["ATR14"] = atr_sma(df, g["atr_len"])
    df = df.join(weird_candles(df, g["illiq_window"], g["weird_z"]))
    df = df.join(dow_structure(df, sd["corr_min_bars"], sd["corr_min_retrace"]))
    return df


def _arrays(df: pd.DataFrame) -> dict:
    return dict(O=df["Open"].to_numpy(float), H=df["High"].to_numpy(float), L=df["Low"].to_numpy(float),
                C=df["Close"].to_numpy(float), ATR14=df["ATR14"].to_numpy(float),
                OPD=df["OPD"].to_numpy(float), TREND=df["TREND"].to_numpy(),
                WEIRD=df["WEIRD_CANDLE"].to_numpy())


def _exit_kwargs(cfg: dict) -> dict:
    ex = dict(cfg["exit"])
    return dict(sl_on_close=ex.get("sl_on_close", False), be_after_atr=ex.get("be_after_atr"),
                trail_atr=ex.get("trail_atr"), trail_structural=ex.get("trail_structural", False),
                structural_buffer=ex.get("structural_buffer", 0.0), max_hold=ex.get("max_hold"),
                defer_weird=ex.get("defer_weird", False), tp1_rr=ex.get("tp1_rr"),
                tp1_frac=ex.get("tp1_frac", 0.5))


def compute_signals(df: pd.DataFrame, settings: dict, start_idx: int) -> tuple[list[dict], dict]:
    sd, sp = settings["szczyty_dna"], settings["strefy_popytu"]
    sigs = [s for s in szczyty_dna_signals(df, df, sd, start_idx) if s["leg"] in sd["legs"]]
    sp_sigs, extras = strefy_popytu_signals(df, sp, start_idx)
    return sigs + sp_sigs, extras


def process_symbol(task: tuple) -> dict:
    """Worker: (market, symbol, start_ts, settings, seed) -> trades / baseline / pending."""
    market, symbol, start_ts, settings, seed = task
    try:
        df = prepare_df(market, symbol, settings)
    except Exception as ex:  # pragma: no cover - złe dane
        return dict(trades=[], baseline=[], pending=[], error=f"{symbol}: {type(ex).__name__}: {ex}")
    if df is None:
        return dict(trades=[], baseline=[], pending=[], error=None)
    start_idx = int(df.index.searchsorted(pd.Timestamp(start_ts)))
    if start_idx >= len(df) - 1:
        return dict(trades=[], baseline=[], pending=[], error=None)

    sigs, _ = compute_signals(df, settings, start_idx)
    arr = _arrays(df)
    n = len(df)
    rng = np.random.default_rng(seed)
    exit_cfg = {"SD": _exit_kwargs(settings["szczyty_dna"]), "SP": _exit_kwargs(settings["strefy_popytu"])}
    trades, baseline, pending = [], [], []
    idx = df.index

    for s in sigs:
        t, leg = s["idx"], s["leg"]
        strat = STRATEGY_OF_LEG[leg]
        base = dict(market=market, symbol=symbol, strategy=strat, leg=leg, signal_time=idx[t],
                    signal_close=s["ref"], sl_price=s["sl"], tp_price=s["tp"],
                    zone_lo=s.get("zone_lo", np.nan), zone_hi=s.get("zone_hi", np.nan),
                    rr_signal=s.get("rr", np.nan), trend_amp_ratio=df["AMP_RATIO"].iat[t],
                    illiq_z=df["ILLIQ_Z"].iat[t])
        if t + 1 >= n:                              # sygnał na najnowszej świecy - wejście jutro
            pending.append(base)
            continue
        e = t + 1
        entry = arr["O"][e]
        if entry <= s["sl"] or (np.isfinite(s["tp"]) and entry >= s["tp"]):
            continue                                 # luka przekreśliła setup
        r = simulate_exit(arr, e, entry, s["sl"], s["tp"], **exit_cfg[strat])
        trades.append({**base, "entry_time": idx[e], "entry_price": entry,
                       "risk_pct": (1 - s["sl"] / entry) * 100,
                       "tp_pct": (s["tp"] / entry - 1) * 100 if np.isfinite(s["tp"]) else np.nan,
                       "exit_time": idx[r["exit_idx"]], "exit_price": r["exit_price"],
                       "exit_reason": r["exit_reason"], "return_pct": r["return_pct"],
                       "hold_bars": r["hold_bars"], "final_stop": r["final_stop"]})

        # baseline: losowe wejście na tej samej spółce (Open), trzymane tyle samo sesji, wyjście na Close.
        # Mierzy, czy sygnał+wyjście dają więcej niż „bycie w rynku” przez ten sam czas.
        hb = r["hold_bars"]
        lo_i = max(start_idx, 1)
        if r["exit_reason"] != "OPEN" and lo_i < n - hb:
            eb = int(rng.integers(lo_i, n - hb + 1))
            xb = eb + hb - 1
            ent_b = arr["O"][eb]
            baseline.append(dict(market=market, symbol=symbol, strategy=strat, leg=leg,
                                 entry_time=idx[eb], entry_price=ent_b, exit_time=idx[xb],
                                 exit_reason="RANDOM", return_pct=(arr["C"][xb] / ent_b - 1) * 100,
                                 hold_bars=hb))
    return dict(trades=trades, baseline=baseline, pending=pending, error=None)


def run(markets: list[str], start_year: int = 2015, settings: dict | None = None,
        n_jobs: int | None = None, symbols: dict | None = None, progress: bool = True, seed: int = 42) -> dict:
    """Backtest na wybranych rynkach. symbols: opcjonalnie {market: [symbole]} zamiast wszystkich."""
    settings = settings or load_settings()
    start_ts = pd.Timestamp(start_year, 1, 1)
    tasks = []
    for m in markets:
        syms = (symbols or {}).get(m) or list_symbols(m)
        tasks += [(m, s, start_ts, settings, seed + i) for i, s in enumerate(syms)]
    n_jobs = n_jobs if n_jobs is not None else max(1, (os.cpu_count() or 2) - 1)

    if progress:
        try:
            from tqdm.auto import tqdm
        except ImportError:  # pragma: no cover
            def tqdm(x, **k):
                return x
    else:
        def tqdm(x, **k):
            return x

    if n_jobs <= 1:
        results = [process_symbol(t) for t in tqdm(tasks, desc="squaber")]
    else:
        with ProcessPoolExecutor(max_workers=n_jobs) as ex:
            results = list(tqdm(ex.map(process_symbol, tasks, chunksize=4), total=len(tasks), desc="squaber"))

    def cat(key):
        rows = [r for res in results for r in res[key]]
        return pd.DataFrame(rows)

    trades = cat("trades")
    if not trades.empty:
        trades = trades.sort_values("entry_time").reset_index(drop=True)
        trades["r_multiple"] = trades["return_pct"] / trades["risk_pct"]
    return dict(trades=trades, baseline=cat("baseline"), pending=cat("pending"),
                errors=[r["error"] for r in results if r.get("error")], settings=settings)


# ─────────────────────────────── statystyki ───────────────────────────────

def trade_stats(ret: pd.Series, hold: pd.Series | None = None, risk: pd.Series | None = None) -> dict:
    ret = ret.dropna()
    if ret.empty:
        return {"trades": 0}
    wins, losses = ret[ret > 0], ret[ret <= 0]
    pf = wins.sum() / -losses.sum() if losses.sum() < 0 else np.inf
    d = {"trades": len(ret), "win %": (ret > 0).mean() * 100, "avg %": ret.mean(), "median %": ret.median(),
         "avg win %": wins.mean() if len(wins) else np.nan,
         "avg loss %": losses.mean() if len(losses) else np.nan, "PF": pf}
    if hold is not None:
        d["avg hold (sesje)"] = hold.mean()
    if risk is not None:
        d["avg SL %"] = risk.mean()
        d["avg R"] = (ret / risk).mean()
    return d


def scorecard(trades: pd.DataFrame, baseline: pd.DataFrame, cost_pct: float) -> pd.DataFrame:
    rows = {}
    closed = trades[trades["exit_reason"] != "OPEN"]
    base = baseline[baseline["exit_reason"] != "OPEN"] if not baseline.empty else baseline
    for key, grp in [*closed.groupby("leg"), *closed.groupby("strategy")]:
        g = grp
        st = trade_stats(g["return_pct"] - cost_pct, g["hold_bars"], g["risk_pct"])
        st["avg TP %"] = g["tp_pct"].mean()
        st["symbols"] = g["symbol"].nunique()
        b = base[(base["leg"] == key) | (base["strategy"] == key)] if not base.empty else base
        st["random avg %"] = (b["return_pct"] - cost_pct).mean() if len(b) else np.nan
        st["edge %"] = st["avg %"] - st["random avg %"]
        rows[key] = st
    return pd.DataFrame(rows).T


# ─────────────────────────────── portfel ───────────────────────────────

def simulate_portfolio(trades: pd.DataFrame, cfg: dict, cost_pct: float) -> pd.DataFrame:
    """Prosty portfel bez kapitalizacji: P&L w % kapitału początkowego, księgowany przy wyjściu.

    cfg: {"sizing": "risk"|"fixed", "risk_pct", "max_position_pct", "position_pct", "max_open"}
    Transakcja jest brana, gdy jest wolne miejsce (max_open) i wolny kapitał (suma pozycji <= 100%).
    Zwraca trades z kolumnami taken, size_pct, pnl_pct.
    """
    t = trades[trades["exit_reason"] != "OPEN"].copy()
    if t.empty:
        return t.assign(taken=[], size_pct=[], pnl_pct=[])
    if cfg["sizing"] == "risk":
        size = (cfg["risk_pct"] / t["risk_pct"] * 100).clip(upper=cfg["max_position_pct"])
    else:
        size = pd.Series(cfg["position_pct"], index=t.index)
    t["size_pct"] = size
    t = t.sort_values(["entry_time", "signal_time"])
    open_heap: list[tuple] = []   # (exit_time, size)
    alloc, taken = 0.0, []
    for i, row in t.iterrows():
        while open_heap and open_heap[0][0] < row["entry_time"]:
            _, sz = heapq.heappop(open_heap)
            alloc -= sz
        ok = len(open_heap) < cfg["max_open"] and alloc + row["size_pct"] <= 100.0 + 1e-9
        taken.append(ok)
        if ok:
            heapq.heappush(open_heap, (row["exit_time"], row["size_pct"]))
            alloc += row["size_pct"]
    t["taken"] = taken
    t["pnl_pct"] = (t["return_pct"] - cost_pct) * t["size_pct"] / 100
    return t


def equity_curve(port: pd.DataFrame) -> pd.DataFrame:
    a = port[port["taken"]]
    if a.empty:
        return pd.DataFrame(columns=["equity", "drawdown"])
    daily = a.groupby(pd.to_datetime(a["exit_time"]).dt.normalize())["pnl_pct"].sum()
    days = pd.bdate_range(daily.index.min(), daily.index.max())
    eq = 100 + daily.reindex(days, fill_value=0).cumsum()
    dd = eq - eq.cummax()
    return pd.DataFrame({"equity": eq, "drawdown": dd})
