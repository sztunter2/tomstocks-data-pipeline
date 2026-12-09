import pandas as pd
import numpy as np
from typing import Dict


def compute_long_atr(df: pd.DataFrame, period: int = 20) -> pd.Series:
    high       = df['High']
    low        = df['Low']
    prev_close = df['Close'].shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low  - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(window=period, min_periods=period).mean()


def generate_odbicie_atr_entries(
    signals_df: pd.DataFrame,
    market_data_daily: Dict[str, pd.DataFrame],
    atr_period: int = 20,
    atr_factor: float = 3.0,
    max_setup_hold_bars: int = 15,
    buy_on_close: bool = False,
) -> pd.DataFrame:
    entries = []

    if signals_df is None or signals_df.empty:
        return pd.DataFrame()

    atr_cache: Dict[str, pd.Series] = {}

    for _, sig in signals_df.iterrows():
        symbol      = sig['symbol']
        signal_time = sig['signal_time']

        if 'signal_close' in sig:
            signal_close = sig['signal_close']
        else:
            if symbol in market_data_daily and signal_time in market_data_daily[symbol].index:
                signal_close = market_data_daily[symbol].loc[signal_time]['Close']
            else:
                continue

        if pd.isna(signal_close) or signal_close == 0:
            continue
        if symbol not in market_data_daily:
            continue

        df = market_data_daily[symbol]

        if symbol not in atr_cache:
            atr_cache[symbol] = compute_long_atr(df, period=atr_period)

        atr_series    = atr_cache[symbol]
        atr_at_signal = atr_series.loc[:signal_time]
        if atr_at_signal.empty or pd.isna(atr_at_signal.iloc[-1]):
            continue

        long_atr          = atr_at_signal.iloc[-1]
        pullback_distance = long_atr * atr_factor
        target_entry_price = signal_close - pullback_distance

        if target_entry_price <= 0:
            continue

        future_df = df.loc[df.index > signal_time].head(max_setup_hold_bars)
        if future_df.empty:
            continue

        if buy_on_close:
            ts  = future_df.index[0]
            row = future_df.iloc[0]
            entries.append({
                'symbol':            symbol,
                'signal_time':       signal_time,
                'pattern':           sig['pattern'],
                'entry_time':        ts,
                'entry_price':       row['Close'],
                'signal_close':      signal_close,
                'atr_period':        atr_period,
                'atr_factor':        atr_factor,
                'signal_atr':        long_atr,
                'pullback_distance': pullback_distance,
                'pullback_pct':      pullback_distance / signal_close * 100,
                'entry_atr':         atr_series.loc[ts] if ts in atr_series.index else long_atr,
                'setup_bars':        1,
            })
        else:
            for i, (ts, row) in enumerate(future_df.iterrows()):
                if row['Low'] <= target_entry_price:
                    entries.append({
                        'symbol':            symbol,
                        'signal_time':       signal_time,
                        'pattern':           sig['pattern'],
                        'entry_time':        ts,
                        'entry_price':       min(row['Open'], target_entry_price),
                        'signal_close':      signal_close,
                        'atr_period':        atr_period,
                        'atr_factor':        atr_factor,
                        'signal_atr':        long_atr,
                        'pullback_distance': pullback_distance,
                        'pullback_pct':      pullback_distance / signal_close * 100,
                        'entry_atr':         atr_series.loc[ts] if ts in atr_series.index else long_atr,
                        'setup_bars':        i + 1,
                    })
                    break

    return pd.DataFrame(entries)
