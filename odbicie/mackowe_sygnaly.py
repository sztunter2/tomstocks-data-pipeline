import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from tqdm import tqdm

from core.ladowanie_danych import add_indicators
from core.dodanie_formacji import add_candle_patterns


def mackowe_sygnaly(
    dfs: dict,
    settings: dict,
    require_vol_confirmation: bool = True,
    require_cmo_confirmation: bool = True,
    interval: str = '1w',
    entry_offset: int = 0,
    pattern_cols: list = None,
    debug: bool = True,
    precomputed: bool = False,
) -> pd.DataFrame:
    if pattern_cols is None:
        pattern_cols = ['hammer', 'inverted_hammer', 'engulfing_bull', 'piercing_line']

    entry_offset = max(entry_offset, 0)
    signals = []
    debug_counts = {"no_pattern_found": 0, "vol_reject": 0, "cmo_reject": 0, "entry_oob": 0}

    for symbol, df in tqdm(dfs.items(), desc=f"Scanning {interval} signals", disable=precomputed):
        if df is None or df.empty:
            continue

        # precomputed=True: frames already carry indicators + patterns for these same settings
        # (find_data.py), so they are used as-is instead of being recomputed
        if not precomputed:
            df = add_indicators(df, settings)
            df = add_candle_patterns(df, settings)

        for col in pattern_cols:
            if col not in df.columns:
                continue

            series = pd.to_numeric(df[col], errors="coerce")
            hits   = series[series > 0]

            for ts, val in hits.items():
                sig_row = df.loc[ts]

                if require_vol_confirmation:
                    v = sig_row.get("VOL_SIGNIFICANT", 0)
                    if isinstance(v, pd.Series): v = v.iloc[-1]
                    if v != 1:
                        debug_counts["vol_reject"] += 1
                        continue

                if require_cmo_confirmation:
                    c = sig_row.get("DOWNTREND_SHORT", 0)
                    if isinstance(c, pd.Series): c = c.iloc[-1]
                    if c != 1:
                        debug_counts["cmo_reject"] += 1
                        continue

                try:
                    ts_idx    = df.index.get_loc(ts)
                    entry_loc = ts_idx + entry_offset
                    if entry_loc >= len(df):
                        debug_counts["entry_oob"] += 1
                        continue
                    signals.append({
                        "symbol":       symbol,
                        "signal_time":  ts,
                        "entry_time":   df.index[entry_loc],
                        "pattern":      col,
                        "signal_close": df.iloc[ts_idx]['Close'],
                    })
                except Exception:
                    pass

    signals_df = pd.DataFrame(signals)

    if debug:
        if signals_df.empty:
            print("No signals found. Debug summary:")
        else:
            print(f"Found {len(signals_df)} signals. Debug summary:")
        for k, v in debug_counts.items():
            print(f"  {k}: {v}")

    return signals_df
