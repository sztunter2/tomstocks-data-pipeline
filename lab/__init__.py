"""Research lab: all symbols of a market as aligned (dates x tickers) arrays, for cross-sectional tests.

panel.py     load / cache the price panel (lab/cache/panel_<market>.npz)
features.py  vectorised features on the panel (returns, averages, RSI, ATR, ranks, regimes)
extras.py    daily pattern signals (core/sygnaly.py rules), earnings state and market breadth on the panel
Used by notebooks/market_timing.ipynb and notebooks/selection.ipynb.
"""
