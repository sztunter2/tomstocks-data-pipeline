"""Symbol groups for the notebooks (signal_game2, stats_refined).

group_symbols(group) -> set of symbols, or None for no restriction:
  None                                     -> every symbol
  'best_of_the_best' / 'watchlist' / ...   -> tickers/<name>.txt
  'sector:Information Technology' / 'industry:Semiconductors' / 'index:sp600_small'
                                           -> matching rows of tickers/sp_companies.csv
  ['AAPL', 'MSFT', 'NVDA']                 -> explicit list
"""

from pathlib import Path

import pandas as pd

TICKERS_DIR = Path(__file__).resolve().parent.parent / "tickers"


def group_symbols(group):
    if group is None:
        return None
    if not isinstance(group, str):
        return {s.strip().upper() for s in group}
    if ":" in group:
        col, val = group.split(":", 1)
        comp = pd.read_csv(TICKERS_DIR / "sp_companies.csv", dtype=str, keep_default_na=False)
        if col not in comp.columns:
            raise ValueError(f"GROUP column '{col}' not in sp_companies.csv {list(comp.columns)}")
        hit = comp[comp[col].str.lower() == val.strip().lower()]
        if hit.empty:
            raise ValueError(f"No symbols with {col} = '{val}'. Options: {sorted(comp[col].unique())}")
        return set(hit["symbol"])
    f = TICKERS_DIR / f'{group.removesuffix(".txt")}.txt'
    if not f.exists():
        raise ValueError(f"GROUP list {f} not found. Options: {sorted(p.stem for p in TICKERS_DIR.glob('*.txt'))}")
    return {l.strip() for l in f.read_text().splitlines() if l.strip()}


def group_name(group, syms):
    if group is None:
        return "all symbols"
    return group if isinstance(group, str) else f"{len(syms)} custom symbols"
