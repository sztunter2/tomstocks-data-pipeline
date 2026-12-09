"""Strefy popytu/podaży - przybliżenie algorytmu Squabera profilem wolumenu (ebook str. 32-35).

Squaber buduje wygładzony histogram (wolumen + liczba transakcji) po poziomach cen z danych
transakcyjnych. Mamy tylko świece dzienne, więc:
  * wolumen każdej świecy rozkładamy równomiernie na przedział [Low, High] (siatka logarytmiczna),
  * profil liczony z okna `vp_window` sesji KOŃCZĄCEGO SIĘ NA t-1 (bez look-ahead),
  * przeliczany co `vp_recalc_every` sesji,
  * strefa = otoczenie piku histogramu, gdzie profil >= `vp_zone_frac` * wysokość piku.

Aktywacja strefy popytu (sygnał):
  1. kurs był NAD strefą (zamknięcie > górna krawędź) - świeca k,
  2. potem cena zeszła co najmniej do ŚRODKA strefy,
  3. ale nie niżej niż `neg_buffer` (~1%) pod dolną krawędzią,
  4. i zamknęła się z powrotem NAD strefą (świeca t) -> aktywacja.
Strefa podaży - lustrzanie (używana tylko jako filtr).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks


@dataclass
class Zone:
    lo: float
    hi: float

    @property
    def mid(self) -> float:
        return (self.lo + self.hi) / 2


def volume_profile_zones(
    h: np.ndarray, l: np.ndarray, v: np.ndarray,
    bins: int = 100, smooth_sigma: float = 2.0, zone_frac: float = 0.6,
    min_prominence: float = 0.10, max_zone_width: float = 0.08,
) -> list[Zone]:
    """Strefy z profilu wolumenu dla podanego okna świec."""
    ok = (v > 0) & (h > 0) & (l > 0) & (h >= l)
    if ok.sum() < 20:
        return []
    h, l, v = h[ok], l[ok], v[ok]
    p_lo, p_hi = l.min(), h.max()
    if p_hi <= p_lo * 1.001:
        return []
    edges = np.geomspace(p_lo, p_hi, bins + 1)
    i0 = np.clip(np.searchsorted(edges, l, side="right") - 1, 0, bins - 1)
    i1 = np.clip(np.searchsorted(edges, h, side="right") - 1, 0, bins - 1)
    per_bin = v / (i1 - i0 + 1)
    diff = np.zeros(bins + 1)
    np.add.at(diff, i0, per_bin)
    np.add.at(diff, i1 + 1, -per_bin)
    prof = np.cumsum(diff[:-1])
    prof = gaussian_filter1d(prof, smooth_sigma, mode="nearest")
    top = prof.max()
    if top <= 0:
        return []
    peaks, _ = find_peaks(prof, prominence=min_prominence * top)
    zones = []
    for p in peaks:
        thr = zone_frac * prof[p]
        a = p
        while a > 0 and prof[a - 1] >= thr:
            a -= 1
        b = p
        while b < bins - 1 and prof[b + 1] >= thr:
            b += 1
        lo, hi = edges[a], edges[b + 1]
        if hi / lo - 1 > max_zone_width:          # zbyt szeroka - zawężamy wokół piku
            centre = np.sqrt(edges[p] * edges[p + 1])
            half = np.sqrt(1 + max_zone_width)
            lo, hi = centre / half, centre * half
        zones.append(Zone(float(lo), float(hi)))
    return zones


def _activation(c, l, h, t, z: Zone, neg_buffer, max_dip_bars, kind):
    """Czy na świecy t aktywowała się strefa z (kind='demand' lub 'supply')."""
    if kind == "demand":
        if not (c[t] > z.hi and c[t - 1] <= z.hi):
            return False
        k = t - 1
        while k >= 0 and c[k] <= z.hi and t - k <= max_dip_bars + 1:
            k -= 1
        if k < 0 or c[k] <= z.hi:          # kurs nie był nad strefą w rozsądnym czasie
            return False
        dip = l[k + 1:t + 1].min()
        return dip <= z.mid and dip >= z.lo * (1 - neg_buffer)
    else:
        if not (c[t] < z.lo and c[t - 1] >= z.lo):
            return False
        k = t - 1
        while k >= 0 and c[k] >= z.lo and t - k <= max_dip_bars + 1:
            k -= 1
        if k < 0 or c[k] >= z.lo:
            return False
        pop = h[k + 1:t + 1].max()
        return pop >= z.mid and pop <= z.hi * (1 + neg_buffer)


def zone_activations(
    df: pd.DataFrame,
    vp_window: int = 250,
    vp_bins: int = 100,
    vp_smooth_sigma: float = 2.0,
    vp_zone_frac: float = 0.6,
    vp_min_prominence: float = 0.10,
    vp_max_zone_width: float = 0.08,
    vp_recalc_every: int = 5,
    neg_buffer: float = 0.01,
    max_dip_bars: int = 30,
    supply_active_bars: int = 60,
    start_idx: int = 0,
) -> tuple[list[dict], list[dict], list[Zone]]:
    """Przechodzi po świecach i zwraca:

    demand  - lista aktywacji stref popytu: {idx, lo, hi}
    supply  - lista aktywnych stref podaży: {start, end, lo, hi} (end = negacja lub limit czasu)
    last_zones - strefy z ostatniego przeliczenia (do wykresu)
    """
    h = df["High"].to_numpy(float)
    l = df["Low"].to_numpy(float)
    c = df["Close"].to_numpy(float)
    v = df["Volume"].to_numpy(float)
    n = len(c)
    demand, supply = [], []
    zones: list[Zone] = []
    first = max(vp_window, start_idx, 1)
    for t in range(first, n):
        if (t - first) % vp_recalc_every == 0:
            s = t - vp_window
            zones = volume_profile_zones(h[s:t], l[s:t], v[s:t], vp_bins, vp_smooth_sigma,
                                         vp_zone_frac, vp_min_prominence, vp_max_zone_width)
        if not zones:
            continue
        best = None
        for z in zones:
            if _activation(c, l, h, t, z, neg_buffer, max_dip_bars, "demand"):
                if best is None or z.hi > best.hi:          # najbliższa cenie
                    best = z
            if _activation(c, l, h, t, z, neg_buffer, max_dip_bars, "supply"):
                end = t + 1
                lim = min(n, t + 1 + supply_active_bars)
                while end < lim and c[end] <= z.hi * (1 + neg_buffer):
                    end += 1
                supply.append(dict(start=t, end=end, lo=z.lo, hi=z.hi))
        if best is not None:
            demand.append(dict(idx=t, lo=best.lo, hi=best.hi))
    return demand, supply, zones
