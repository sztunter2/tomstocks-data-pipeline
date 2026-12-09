"""Struktura trendu wg Szczytów i Den (Teoria Dowa) - OPS / OPD bez patrzenia w przyszłość.

Wszystko liczone świeca po świecy; wartość w wierszu t jest znana na zamknięciu świecy t.

Reguły z ebooka Squabera (str. 11-23):
  * OPD (trend wzrostowy) - dołek B między szczytami A i C, gdzie C > A.
  * OPS (trend spadkowy)  - szczyt B między dołkami A i C, gdzie C < A.
  * Korekta jest ważna, gdy trwa >= 3 świece (świeca z nowym ekstremum liczy się jako 1.)
    lub znosi >= 30% poprzedniego impulsu (mierzonego od knotów, łącznie ze świecą ekstremum).
  * Przesunięcie OPS/OPD oraz wybicie (zmiana trendu) wymaga ZAMKNIĘCIA świecy - knot nie wystarcza.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def dow_structure(
    df: pd.DataFrame,
    corr_min_bars: int = 3,
    corr_min_retrace: float = 0.30,
    warmup: int = 20,
    amp_lookback: int = 4,
) -> pd.DataFrame:
    """Zwraca DataFrame (ten sam indeks co df) z kolumnami:

    TREND      +1 wzrostowy / -1 spadkowy / 0 rozgrzewka
    OPD        Ostatnie Potwierdzone Dno (tylko w trendzie wzrostowym)
    OPS        Ostatni Potwierdzony Szczyt (tylko w trendzie spadkowym)
    PREV_TOP   szczyt A, którego wybicie zamknięciem potwierdziło bieżące OPD (strefa kontynuacji [OPD, PREV_TOP])
    FLIP       +1 na świecy odwrócenia spadkowy->wzrostowy (zamknięcie nad OPS), -1 odwrotnie
    OPD_NEW    1 na świecy, w której potwierdzono nowe OPD
    SWING_AMP  amplituda (w %) ostatniego potwierdzonego swingu
    AMP_RATIO  SWING_AMP / mediana z poprzednich `amp_lookback` swingów (do filtra trendu bocznego)
    """
    o = df["Open"].to_numpy(float)
    h = df["High"].to_numpy(float)
    l = df["Low"].to_numpy(float)
    c = df["Close"].to_numpy(float)
    n = len(c)

    trend = np.zeros(n, np.int8)
    opd_o = np.full(n, np.nan)
    ops_o = np.full(n, np.nan)
    prev_top_o = np.full(n, np.nan)
    flip = np.zeros(n, np.int8)
    opd_new = np.zeros(n, np.int8)
    amp_o = np.full(n, np.nan)
    ratio_o = np.full(n, np.nan)

    out_cols = dict(TREND=trend, OPD=opd_o, OPS=ops_o, PREV_TOP=prev_top_o, FLIP=flip,
                    OPD_NEW=opd_new, SWING_AMP=amp_o, AMP_RATIO=ratio_o)
    if n < warmup + 2:
        return pd.DataFrame(out_cols, index=df.index)

    amps: list[float] = []

    def push_amp(top: float, bot: float):
        if bot > 0 and np.isfinite(top) and np.isfinite(bot):
            amps.append((top / bot - 1.0) * 100.0)

    # ── inicjalizacja z okna rozgrzewki ──
    w = warmup
    if c[w - 1] >= c[0]:
        tr = 1
        level = float(l[:w].min())          # OPD
        run_idx = int(np.argmax(h[:w]))
        run_ext = float(h[run_idx])         # najwyższy szczyt impulsu
        pb_ext = float(l[run_idx:w].min())  # najniższy dołek po szczycie (łącznie ze świecą szczytu)
    else:
        tr = -1
        level = float(h[:w].max())          # OPS
        run_idx = int(np.argmin(l[:w]))
        run_ext = float(l[run_idx])
        pb_ext = float(h[run_idx:w].max())
    imp_start = level
    cand_ext = np.nan      # kandydat na szczyt (up) / dołek (down) z ważną korektą
    cand_pb = np.nan       # dno (up) / szczyt (down) tej korekty
    prev_top = np.nan
    last_amp = np.nan
    last_ratio = np.nan

    for t in range(w, n):
        if tr == 1:
            # 1) załamanie trendu - zamknięcie pod OPD
            if c[t] < level:
                top = run_ext if np.isnan(cand_ext) else max(run_ext, cand_ext)
                push_amp(top, level)
                tr = -1
                flip[t] = -1
                level = top                    # nowy OPS = szczyt nieudanego ruchu
                imp_start = level
                run_ext, run_idx, pb_ext = l[t], t, h[t]
                cand_ext = cand_pb = np.nan
                prev_top = np.nan
            # 2) potwierdzenie nowego OPD - zamknięcie nad szczytem z ważną korektą
            elif not np.isnan(cand_ext) and c[t] > cand_ext:
                push_amp(cand_ext, level)
                prev_top = cand_ext
                level = cand_pb
                imp_start = level
                opd_new[t] = 1
                run_ext, run_idx, pb_ext = h[t], t, l[t]
                cand_ext = cand_pb = np.nan
            else:
                if h[t] > run_ext:
                    run_ext, run_idx, pb_ext = h[t], t, l[t]
                else:
                    pb_ext = min(pb_ext, l[t])
                if not np.isnan(cand_pb):
                    cand_pb = min(cand_pb, l[t])
                bars = t - run_idx + 1
                rng = run_ext - imp_start
                retr_ok = rng > 0 and (run_ext - pb_ext) >= corr_min_retrace * rng
                if bars >= corr_min_bars or retr_ok:
                    cand_ext = run_ext if np.isnan(cand_ext) else max(cand_ext, run_ext)
                    cand_pb = pb_ext if np.isnan(cand_pb) else min(cand_pb, pb_ext)
        else:
            # 1) odwrócenie - zamknięcie nad OPS
            if c[t] > level:
                bot = run_ext if np.isnan(cand_ext) else min(run_ext, cand_ext)
                bot = min(bot, l[t])
                push_amp(level, bot)
                tr = 1
                flip[t] = 1
                level = bot                    # OPD = punkt C (najniższy dołek przed wybiciem)
                imp_start = level
                run_ext, run_idx, pb_ext = h[t], t, l[t]
                cand_ext = cand_pb = np.nan
                prev_top = np.nan
            # 2) potwierdzenie nowego OPS - zamknięcie pod dołkiem z ważnym odbiciem
            elif not np.isnan(cand_ext) and c[t] < cand_ext:
                push_amp(level, cand_ext)
                level = cand_pb
                imp_start = level
                run_ext, run_idx, pb_ext = l[t], t, h[t]
                cand_ext = cand_pb = np.nan
            else:
                if l[t] < run_ext:
                    run_ext, run_idx, pb_ext = l[t], t, h[t]
                else:
                    pb_ext = max(pb_ext, h[t])
                if not np.isnan(cand_pb):
                    cand_pb = max(cand_pb, h[t])
                bars = t - run_idx + 1
                rng = imp_start - run_ext
                retr_ok = rng > 0 and (pb_ext - run_ext) >= corr_min_retrace * rng
                if bars >= corr_min_bars or retr_ok:
                    cand_ext = run_ext if np.isnan(cand_ext) else min(cand_ext, run_ext)
                    cand_pb = pb_ext if np.isnan(cand_pb) else max(cand_pb, pb_ext)

        if amps:
            last_amp = amps[-1]
            prev = amps[-1 - amp_lookback:-1]
            last_ratio = last_amp / np.median(prev) if len(prev) >= 2 and np.median(prev) > 0 else np.nan

        trend[t] = tr
        if tr == 1:
            opd_o[t] = level
            prev_top_o[t] = prev_top
        else:
            ops_o[t] = level
        amp_o[t] = last_amp
        ratio_o[t] = last_ratio

    return pd.DataFrame(out_cols, index=df.index)


def confirmed_pivot_highs(high: np.ndarray, n: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """Lokalne maksima (fraktal n świec z każdej strony).

    Zwraca (idx_pivota, idx_potwierdzenia = idx + n). Pivot wolno użyć dopiero od świecy potwierdzenia.
    """
    m = len(high)
    if m < 2 * n + 1:
        return np.array([], int), np.array([], int)
    win = np.lib.stride_tricks.sliding_window_view(high, 2 * n + 1)
    centre = win[:, n]
    is_piv = (centre == win.max(axis=1)) & (centre > win[:, :n].max(axis=1))
    idx = np.flatnonzero(is_piv) + n
    return idx, idx + n
