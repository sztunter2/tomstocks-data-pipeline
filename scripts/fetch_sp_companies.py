"""Save S&P 500 / 400 / 600 constituents from Wikipedia:
tickers/sp500_large.txt, sp400_mid.txt, sp600_small.txt (one ticker per line)
and tickers/sp_companies.csv (symbol, name, sector, industry, index) used by notebooks/searcher.ipynb.
Tickers use yfinance style (BRK.B -> BRK-B)."""
import io
from pathlib import Path

import pandas as pd
import requests

TICK_DIR = Path(__file__).resolve().parent.parent / "tickers"
PAGES = {
    "sp500_large": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
    "sp400_mid":   "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies",
    "sp600_small": "https://en.wikipedia.org/wiki/List_of_S%26P_600_companies",
}


def _col(df, *names):
    return next((c for c in df.columns if str(c).strip().lower() in names), None)


rows = []
for index, url in PAGES.items():
    html = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30).text
    t = next(t for t in pd.read_html(io.StringIO(html)) if _col(t, "symbol", "ticker symbol", "ticker"))
    sym  = _col(t, "symbol", "ticker symbol", "ticker")
    name = _col(t, "security", "company")
    sec  = _col(t, "gics sector", "sector")
    ind  = _col(t, "gics sub-industry", "sub-industry", "industry")
    d = pd.DataFrame({
        "symbol":   t[sym].astype(str).str.strip().str.replace(".", "-", regex=False),
        "name":     t[name] if name else "",
        "sector":   t[sec] if sec else "",
        "industry": t[ind] if ind else "",
        "index":    index,
    }).drop_duplicates("symbol")
    (TICK_DIR / f"{index}.txt").write_text("".join(f"{s}\n" for s in sorted(d["symbol"])))
    rows.append(d)
    print(f"{index}: {len(d)} tickers")

pd.concat(rows).sort_values("symbol").to_csv(TICK_DIR / "sp_companies.csv", index=False)
print(f"saved {TICK_DIR / 'sp_companies.csv'}")
