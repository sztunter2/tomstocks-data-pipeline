"""Finds European-listed companies on Yahoo's screener and saves them as candidates for tickers/europe.txt.

    python fetch_europe_universe.py [min_cap_usd]      (default 100_000_000)
    python fetch_europe_universe.py --select 500       (keep the N biggest home-listed European companies, by USD cap)

Writes tickers/europe_candidates.csv (symbol, name, exchange, currency, market_cap_usd) with every company above the
market-cap floor on the exchanges below that isn't already in europe.txt, poland.txt or the S&P lists. It does NOT edit
europe.txt: review the CSV, then run  python fetch_europe_universe.py --apply  to append the candidates.
Warsaw (WSE) is left out: Poland has its own list.
"""
import csv
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yfinance as yf
from yfinance import EquityQuery as Q

TICK_DIR = Path(__file__).resolve().parent.parent / "tickers"

# Yahoo exchange code -> symbol suffix it uses. GER = Xetra; FRA, BER, MUN, STU, DUS, HAM are the same companies again.
EXCHANGES = {
    "LSE": ".L", "IOB": ".IL", "GER": ".DE", "PAR": ".PA", "AMS": ".AS", "MIL": ".MI", "MCE": ".MC", "STO": ".ST",
    "CPH": ".CO", "HEL": ".HE", "OSL": ".OL", "BRU": ".BR", "LIS": ".LS", "EBS": ".SW", "VIE": ".VI", "ISE": ".IR",
    "ATH": ".AT", "PRA": ".PR", "BUD": ".BD", "TAL": ".TL", "RIS": ".RG", "LIT": ".VS", "ICE": ".IC", "IST": ".IS",
    "BVB": ".RO",
}
PAGE = 250


def known() -> set[str]:
    out = set()
    for f in ("europe.txt", "poland.txt", "sp500_large.txt", "sp400_mid.txt", "sp600_small.txt"):
        p = TICK_DIR / f
        if p.exists():
            out |= {t.strip().upper() for t in p.read_text(encoding="utf-8").splitlines() if t.strip()}
    return out


def screen(exchange: str, min_cap: float) -> list[dict]:
    rows, offset = [], 0
    query = Q("and", [Q("eq", ["exchange", exchange]), Q("gt", ["intradaymarketcap", min_cap])])
    while True:
        for attempt in range(3):
            try:
                r = yf.screen(query, size=PAGE, offset=offset, sortField="intradaymarketcap", sortAsc=False)
                break
            except Exception as e:  # rate limit / network: wait and retry
                print(f"    {exchange} offset {offset}: {e}; retry")
                time.sleep(5 * (attempt + 1))
        else:
            break
        quotes = r.get("quotes", [])
        rows += quotes
        offset += PAGE
        if not quotes or offset >= r.get("total", 0):
            break
        time.sleep(1.0)
    return rows


# Rough USD per unit of the market cap Yahoo's screener returns (a GBp-quoted London cap comes in pounds).
USD = {"EUR": 1.08, "GBp": 1.27, "GBP": 1.27, "CHF": 1.13, "SEK": 0.095, "DKK": 0.145, "NOK": 0.093, "USD": 1.0,
       "CZK": 0.043, "RON": 0.22, "ISK": 0.0072, "HUF": 0.0027, "TRY": 0.029, "KZT": 0.002}

# Company home country (Yahoo's "country") -> exchanges where that country's own listing sits. Cross-listings of
# foreign companies (Apple on Vienna, Toyota on London) have another country and drop out.
HOME = {
    "United Kingdom": {"LSE"}, "Germany": {"GER"}, "France": {"PAR"}, "Netherlands": {"AMS"}, "Italy": {"MIL"},
    "Spain": {"MCE"}, "Sweden": {"STO"}, "Denmark": {"CPH"}, "Finland": {"HEL"}, "Norway": {"OSL"}, "Belgium": {"BRU"},
    "Portugal": {"LIS"}, "Switzerland": {"EBS"}, "Austria": {"VIE"}, "Ireland": {"ISE", "LSE"}, "Greece": {"ATH"},
    "Czech Republic": {"PRA"}, "Hungary": {"BUD"}, "Estonia": {"TAL"}, "Latvia": {"RIS"}, "Lithuania": {"LIT"},
    "Iceland": {"ICE"}, "Romania": {"BVB"}, "Turkey": {"IST"}, "Luxembourg": {"PAR", "GER", "LSE", "AMS"},
    "Kazakhstan": {"IOB", "LSE"}, "Jersey": {"LSE"}, "Guernsey": {"LSE"}, "Isle of Man": {"LSE"}, "Cyprus": {"LSE", "ATH"},
}


# Quote currency a home listing has on each exchange (a Toyota line on London in yen is a cross-listing)
CCY = {"LSE": {"GBp", "GBP"}, "GER": {"EUR"}, "PAR": {"EUR"}, "AMS": {"EUR"}, "MIL": {"EUR"}, "MCE": {"EUR"}, "STO": {"SEK"},
       "CPH": {"DKK"}, "HEL": {"EUR"}, "OSL": {"NOK"}, "BRU": {"EUR"}, "LIS": {"EUR"}, "EBS": {"CHF"}, "ISE": {"EUR"},
       "ATH": {"EUR"}, "PRA": {"CZK"}, "BUD": {"HUF"}, "TAL": {"EUR"}, "RIS": {"EUR"}, "LIT": {"EUR"}, "ICE": {"ISK"},
       "IST": {"TRY"}, "BVB": {"RON"}}
# Companies asked for by name whose listing doesn't fit the rules (Kazakhstan, on London's International Order Book)
FORCE = {"KAP.IL"}


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())[:14]


def country(sym: str) -> str:
    for attempt in range(3):
        try:
            return yf.Ticker(sym).info.get("country") or ""
        except Exception:
            time.sleep(2 * (attempt + 1))
    return ""


# More than any European company is worth (the biggest are well under $1T)
MAX_CAP_USD = 2e12


def select(n: int) -> None:
    cand = list(csv.DictReader((TICK_DIR / "europe_candidates.csv").open(encoding="utf-8")))
    sp = {norm(r["name"]) for r in csv.DictReader((TICK_DIR / "sp_companies.csv").open(encoding="utf-8"))}
    for r in cand:
        r["cap"] = float(r["market_cap_usd"] or 0) * USD.get(r["currency"], 0)
    # Biggest first; far more than n are looked up, because many are cross-listings that drop out
    # A cap over MAX_CAP_USD is Yahoo's mistake, not a company: a thinly traded share class priced in the hundreds of
    # thousands times the whole company's share count (ISBTR.IS, an Is Bankasi founder share: "$283T"). Dropped, so
    # it neither tops the list nor takes the real listing's name (ISCTR.IS was skipped as its "duplicate").
    pool = [r for r in cand if 0 < r["cap"] <= MAX_CAP_USD and r["currency"] in CCY.get(r["exchange"], ()) and norm(r["name"]) not in sp]
    forced = [r for r in cand if r["symbol"] in FORCE]
    pool.sort(key=lambda r: -r["cap"])
    pool = (forced + [r for r in pool if r["symbol"] not in FORCE])[: n * 5]
    print(f"looking up the home country of {len(pool)} candidates...")
    with ThreadPoolExecutor(8) as ex:
        for r, c in zip(pool, ex.map(lambda r: country(r["symbol"]), pool)):
            r["country"] = c
    have_names = set()
    ful = TICK_DIR.parent / "fundamentals.csv"
    if ful.exists():
        have_names = {norm(r["name"]) for r in csv.DictReader(ful.open(encoding="utf-8")) if r.get("name")}
    chosen, names = [], set()
    for r in pool:
        if r["symbol"] not in FORCE and (r["exchange"] not in HOME.get(r["country"], ()) or norm(r["name"]) in names | have_names):
            continue
        names.add(norm(r["name"]))
        chosen.append(r)
        if len(chosen) == n:
            break
    with (TICK_DIR / "europe_candidates.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["symbol", "name", "exchange", "currency", "market_cap_usd", "cap", "country"], extrasaction="ignore")
        w.writeheader()
        w.writerows(chosen)
    print(f"selected {len(chosen)} -> europe_candidates.csv (smallest cap ${chosen[-1]['cap'] / 1e9:.2f}B)")


def main() -> None:
    if "--select" in sys.argv:
        select(int(sys.argv[sys.argv.index("--select") + 1]))
        return
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    cand_path = TICK_DIR / "europe_candidates.csv"
    if "--apply" in sys.argv:
        have = known()
        new = [r["symbol"] for r in csv.DictReader(cand_path.open(encoding="utf-8")) if r["symbol"].upper() not in have]
        europe = TICK_DIR / "europe.txt"
        europe.write_text("".join(f"{s}\n" for s in sorted(set(europe.read_text(encoding="utf-8").split()) | set(new))), encoding="utf-8")
        print(f"added {len(new)} tickers to europe.txt")
        return
    min_cap = float(args[0]) if args else 100_000_000
    have = known()
    seen, out = set(), []
    for exchange, suffix in EXCHANGES.items():
        rows = screen(exchange, min_cap)
        kept = 0
        for q in rows:
            sym = q.get("symbol", "")
            # Only plain equities whose symbol carries the exchange's suffix; each company once
            if q.get("quoteType") != "EQUITY" or not sym.upper().endswith(suffix) or sym.upper() in have or sym in seen:
                continue
            seen.add(sym)
            kept += 1
            out.append({
                "symbol": sym, "name": q.get("longName") or q.get("shortName") or "", "exchange": exchange,
                "currency": q.get("currency", ""), "market_cap_usd": q.get("marketCap", ""),
            })
        print(f"{exchange}: {len(rows)} on Yahoo above the floor, {kept} new")
    with cand_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["symbol", "name", "exchange", "currency", "market_cap_usd"])
        w.writeheader()
        w.writerows(out)
    print(f"{len(out)} candidates -> {cand_path}")


if __name__ == "__main__":
    main()
