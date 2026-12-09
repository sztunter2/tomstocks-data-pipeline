"""Sygnały obu strategii Squabera. Każdy sygnał jest znany na zamknięciu świecy `idx`,
wejście następuje na Open świecy idx + 1 (robi to backtest).

Szczyty i Dna (SiD):
  SD_T1   - odwrócenie trendu spadkowego: zamknięcie nad OPS.          SL pod punktem C (= nowe OPD).
  SD_T2   - korekta po wybiciu OPS (>= t2_min_retrace impulsu) + świeca odwrotu. SL pod bieżącym OPD.
  SD_CONT - kontynuacja: korekta do strefy [OPD, PREV_TOP] w trendzie wzrostowym + świeca odwrotu.
            SL pod OPD (lub pod knotem, od którego cena realnie zawróciła, jeśli niżej).

Strefy Popytu (SP):
  SP      - aktywacja strefy popytu, brak aktywnej podaży w promieniu 5% nad strefą, RR > rr_min.
            SL = dół strefy - 1%, TP = ostatnie lokalne maksimum powyżej ceny.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from squaber.swingi import confirmed_pivot_highs
from squaber.strefy import zone_activations


def _reversal_bar(o, h, c, t) -> bool:
    """Świeca odwrotu: wzrostowa i zamknięta nad maksimum poprzedniej."""
    return c[t] > o[t] and c[t] > h[t - 1]


def szczyty_dna_signals(df: pd.DataFrame, st: pd.DataFrame, cfg: dict, start_idx: int = 0) -> list[dict]:
    """df - OHLCV, st - wynik dow_structure(df)."""
    o, h, l, c = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    trend = st["TREND"].to_numpy()
    opd = st["OPD"].to_numpy(float)
    prev_top = st["PREV_TOP"].to_numpy(float)
    flip = st["FLIP"].to_numpy()
    ratio = st["AMP_RATIO"].to_numpy(float)
    n = len(c)

    buf = cfg["sl_buffer"]
    amb_lo, amb_hi = cfg["amp_min_ratio"], cfg["amp_max_ratio"]
    skip_amb = cfg["skip_ambiguous"]
    max_sl = cfg["max_sl_pct"]

    def ambiguous(t):
        r = ratio[t]
        return skip_amb and np.isfinite(r) and (r < amb_lo or r > amb_hi)

    out = []

    def emit(t, leg, sl):
        if t < start_idx:
            return
        risk = 1 - sl / c[t]
        if not (0 < risk <= max_sl) or ambiguous(t):
            return
        out.append(dict(idx=t, leg=leg, sl=sl, tp=np.nan, ref=c[t]))

    t1_bar = -1            # świeca ostatniego T1 (czekamy na T2)
    t2_done = True
    cont_done_for = np.nan  # OPD, dla którego już był sygnał kontynuacji
    opd_start = 0           # świeca, od której obowiązuje bieżące OPD
    for t in range(1, n):
        if trend[t] == 1 and (trend[t - 1] != 1 or opd[t] != opd[t - 1]):
            opd_start = t
        if trend[t] != 1:
            t1_bar, t2_done = -1, True
            continue
        if flip[t] == 1:
            emit(t, "SD_T1", opd[t] * (1 - buf))
            t1_bar, t2_done = t, False
            continue

        fired = False
        # T2: korekta po wybiciu OPS
        if not t2_done and t1_bar >= 0:
            if t - t1_bar > cfg["t2_max_wait"]:
                t2_done = True
            elif t - t1_bar >= 2:
                # korekta musi wydarzyć się PRZED świecą odwrotu: szczyt po wybiciu, potem spadek
                seg_h = h[t1_bar:t - 1]
                pk = t1_bar + int(np.argmax(seg_h))
                peak = h[pk]
                low_after = l[pk + 1:t + 1].min()
                imp = peak - opd[t]
                if imp > 0 and (peak - low_after) >= cfg["t2_min_retrace"] * imp and _reversal_bar(o, h, c, t):
                    emit(t, "SD_T2", min(opd[t], low_after) * (1 - buf))
                    t2_done, fired = True, True

        # Kontynuacja: korekta do [OPD, PREV_TOP]
        if not fired and np.isfinite(prev_top[t]) and opd[t] != cont_done_for and t > opd_start:
            # korekta do strefy musi nastąpić PO świecy potwierdzającej OPD (ta świeca sama przecina A od dołu)
            seg_low = l[opd_start + 1:t + 1].min()
            if seg_low <= prev_top[t] and c[t] > opd[t] and _reversal_bar(o, h, c, t):
                emit(t, "SD_CONT", min(opd[t], seg_low) * (1 - buf))
                cont_done_for = opd[t]
    return out


def strefy_popytu_signals(df: pd.DataFrame, cfg: dict, start_idx: int = 0) -> tuple[list[dict], dict]:
    """Zwraca (sygnały, extras) - extras zawiera strefy do wykresu."""
    if (df["Volume"] > 0).mean() < 0.9:          # FX / indeksy bez wolumenu - strategia bez sensu
        return [], dict(supply=[], zones=[], activations=[])
    h = df["High"].to_numpy(float)
    c = df["Close"].to_numpy(float)
    n = len(c)
    demand, supply, zones = zone_activations(
        df, vp_window=cfg["vp_window"], vp_bins=cfg["vp_bins"], vp_smooth_sigma=cfg["vp_smooth_sigma"],
        vp_zone_frac=cfg["vp_zone_frac"], vp_min_prominence=cfg["vp_min_prominence"],
        vp_max_zone_width=cfg["vp_max_zone_width"], vp_recalc_every=cfg["vp_recalc_every"],
        neg_buffer=cfg["neg_buffer"], max_dip_bars=cfg["max_dip_bars"],
        supply_active_bars=cfg["supply_active_bars"], start_idx=max(start_idx - cfg["max_dip_bars"], 0),
    )
    piv_idx, piv_conf = confirmed_pivot_highs(h, cfg["tp_pivot_n"])
    piv_val = h[piv_idx] if len(piv_idx) else np.array([])

    out = []
    for a in demand:
        t = a["idx"]
        if t < start_idx:
            continue
        ref = c[t]
        sl = a["lo"] * (1 - cfg["neg_buffer"])
        # filtr: aktywna strefa podaży w [hi, hi * (1 + supply_clear_pct)]
        band_hi = a["hi"] * (1 + cfg["supply_clear_pct"])
        if cfg["supply_filter"] and any(s["start"] <= t < s["end"] and s["lo"] <= band_hi and s["hi"] >= a["hi"]
                                        for s in supply):
            continue
        # TP = ostatnie potwierdzone lokalne maksimum powyżej ceny
        tp = np.nan
        usable = np.flatnonzero((piv_conf <= t) & (piv_idx >= t - cfg["tp_lookback"]))
        for k in usable[::-1]:
            if piv_val[k] > ref * (1 + cfg["min_tp_pct"]):
                tp = piv_val[k]
                break
        if not np.isfinite(tp) or ref <= sl:
            continue
        rr = (tp - ref) / (ref - sl)
        if rr <= cfg["rr_min"]:
            continue
        out.append(dict(idx=t, leg="SP", sl=sl, tp=tp, ref=ref, zone_lo=a["lo"], zone_hi=a["hi"], rr=rr))
    return out, dict(supply=supply, zones=zones, activations=demand)
