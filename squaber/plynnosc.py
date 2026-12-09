"""Wskaźniki pomocnicze: ATR(14) jak w Squaberze oraz „dziwne świece” (ebook str. 39-41)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def atr_sma(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """ATR jako prosta średnia z True Range (tak liczy Squaber, nie RMA/Wilder)."""
    prev_close = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - prev_close).abs(),
        (df["Low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(period, min_periods=period).mean()


def weird_candles(df: pd.DataFrame, window: int = 60, z_thresh: float = 3.0) -> pd.DataFrame:
    """ILLIQ = ((High - Low) / Close[t-1]) / Volume  - im wyżej, tym mniej akcji przesunęło kurs o 1 p.p.

    Standaryzacja log(ILLIQ) względem poprzednich `window` sesji (bez bieżącej).
    WEIRD_CANDLE = 1 gdy z-score > z_thresh. Sesje bez wolumenu -> NaN / 0.
    """
    rng_pct = (df["High"] - df["Low"]) / df["Close"].shift(1)
    vol = df["Volume"].where(df["Volume"] > 0)
    illiq = np.log((rng_pct / vol).where(rng_pct > 0))
    base = illiq.shift(1).rolling(window, min_periods=window // 3)
    z = (illiq - base.mean()) / base.std()
    return pd.DataFrame({
        "ILLIQ_Z": z,
        "WEIRD_CANDLE": (z > z_thresh).astype(np.int8),
    }, index=df.index)
