"""Silnik wyjść z poziomami cenowymi (SL/TP z wykresu) - wspólny dla SiD i Stref Popytu.

Kolejność w świecy (konserwatywnie):
  1. zaległe wyjście z poprzedniego zamknięcia -> Open,
  2. SL intraday (luka pod SL -> fill po Open),
  3. TP intraday (luka nad TP -> fill po Open),
  4. SL na zamknięciu (SiD) -> wyjście na Open następnej świecy (jak w ebooku: „następnego dnia sprzedane”),
  5. dopiero potem aktualizacja BE / trailingu (świeca nie podciąga SL, który sama wybija).
„Dziwna świeca” (WEIRD_CANDLE) przy decyzji o STRACIE -> odroczenie o 1 sesję; jeśli kolejna
sesja zamknie się pod SL - wyjście, jeśli nie - kontynuujemy. Realizacja zysku nigdy nie jest odraczana.
"""
from __future__ import annotations

import numpy as np


def simulate_exit(
    arr: dict,
    e: int,
    entry: float,
    sl: float,
    tp: float = np.nan,
    sl_on_close: bool = False,
    be_after_atr: float | None = None,
    trail_atr: float | None = None,
    trail_structural: bool = False,
    structural_buffer: float = 0.0,
    max_hold: int | None = None,
    defer_weird: bool = False,
    tp1_rr: float | None = None,
    tp1_frac: float = 0.5,
    record: bool = False,
) -> dict:
    """arr: słownik tablic numpy O, H, L, C, ATR14, OPD, TREND, WEIRD. e - indeks świecy wejścia (fill po Open[e])."""
    O, H, L, C = arr["O"], arr["H"], arr["L"], arr["C"]
    atr, opd, trend, weird = arr["ATR14"], arr["OPD"], arr["TREND"], arr["WEIRD"]
    n = len(C)
    last = n - 1 if max_hold is None else min(n - 1, e + max_hold - 1)

    stop, stop_kind = sl, "SL"
    risk = entry - sl
    tp1 = entry + tp1_rr * risk if tp1_rr else np.nan
    pos, realized, tp1_done = 1.0, 0.0, False
    be_on = False
    pending_exit = None       # (reason) - wyjście na Open kolejnej świecy
    deferred = False          # SL odroczony przez dziwną świecę
    exit_px = exit_idx = None
    reason = None

    stop_path: list[tuple] = []   # (idx, stop obowiązujący NA tej świecy, rodzaj) - tylko gdy record=True
    for j in range(e, last + 1):
        if record:
            stop_path.append((j, stop, stop_kind))
        o, hi, lo, c = O[j], H[j], L[j], C[j]
        if pending_exit is not None:
            exit_px, exit_idx, reason = o, j, pending_exit
            break

        if not sl_on_close:
            if deferred:
                deferred = False
                if c < stop:
                    exit_px, exit_idx, reason = c, j, stop_kind + "_DEFER"
                    break
            elif lo <= stop:
                if defer_weird and weird[j] and stop_kind == "SL":
                    deferred = True
                else:
                    exit_px, exit_idx, reason = (min(o, stop) if j > e else stop), j, stop_kind
                    break

        if np.isfinite(tp) and hi >= tp:
            exit_px, exit_idx, reason = (max(o, tp) if j > e else tp), j, "TP"
            break

        if not tp1_done and np.isfinite(tp1) and hi >= tp1:
            px = max(o, tp1) if j > e else tp1
            realized += tp1_frac * (px / entry - 1)
            pos -= tp1_frac
            tp1_done = True

        if sl_on_close:
            if c < stop:
                if defer_weird and weird[j] and not deferred:
                    deferred = True            # decyzja odroczona - patrzymy na kolejne zamknięcie
                else:
                    pending_exit = stop_kind
            else:
                deferred = False

        # aktualizacja SL po sprawdzeniu barier
        a = atr[j]
        if be_after_atr is not None and np.isfinite(a) and c - entry > be_after_atr * a and stop < entry:
            stop, stop_kind, be_on = entry, "BE", True
        if trail_atr is not None and be_on and np.isfinite(a) and c - trail_atr * a > stop:
            stop, stop_kind = c - trail_atr * a, "TRAIL_ATR"
        if trail_structural and trend[j] == 1 and np.isfinite(opd[j]):
            s = opd[j] * (1 - structural_buffer)
            if s > stop:
                stop, stop_kind = s, "TREND_BREAK"

    if exit_px is None:
        exit_idx = last
        exit_px = C[last]
        if pending_exit is not None:
            reason = "OPEN"                    # sygnał wyjścia na ostatniej świecy - wyjście jutro
        elif max_hold is not None and last == e + max_hold - 1:
            reason = "TIME_EXIT"
        else:
            reason = "OPEN"

    ret = realized + pos * (exit_px / entry - 1)
    return dict(exit_idx=exit_idx, exit_price=exit_px, exit_reason=reason, return_pct=ret * 100,
                hold_bars=exit_idx - e + 1, final_stop=stop, tp1_hit=tp1_done, stop_path=stop_path)
