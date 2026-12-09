"""Keep a history of analyst estimates, which Yahoo only gives as "today's" values.

fetch_fundamentals.py overwrites fundamentals/<area>/<symbol>.json on every fetch, so EPS trend, EPS revisions,
price targets and recommendations from earlier days are lost. This script appends one row per symbol and fetch
(`updated` of the JSON) to fundamentals_history/estimates.csv, so in a few months they can be backtested
(trend group 14, #113-115 in dziennik/sygnaly ulepszenia/12 Jak określić trend.md). Runs after the
fundamentals step; a symbol whose JSON did not change since the last run adds nothing.

Usage: python snapshot_estimates.py
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "fundamentals"
OUT = ROOT / "fundamentals_history" / "estimates.csv"

FIELDS = ["updated", "symbol", "area",
          "eps_0q", "eps_0q_7d", "eps_0q_30d", "eps_0q_60d", "eps_0q_90d",
          "eps_0y", "eps_0y_30d", "eps_0y_90d",
          "rev_up_7d_0q", "rev_up_30d_0q", "rev_down_7d_0q", "rev_down_30d_0q",
          "rev_up_30d_0y", "rev_down_30d_0y",
          "target_mean", "target_median", "target_high", "target_low", "price",
          "recommendation_mean", "analysts"]


def _period(rows, period):
    return next((r for r in rows or [] if r.get("period") == period), {}) or {}


def row_for(d):
    info = d.get("info") or {}
    tr0, tr1 = _period(d.get("eps_trend"), "0q"), _period(d.get("eps_trend"), "0y")
    rv0, rv1 = _period(d.get("eps_revisions"), "0q"), _period(d.get("eps_revisions"), "0y")
    pt = d.get("price_targets") or {}
    return {
        "updated": d.get("updated"), "symbol": d.get("symbol"), "area": d.get("area"),
        "eps_0q": tr0.get("current"), "eps_0q_7d": tr0.get("7daysago"), "eps_0q_30d": tr0.get("30daysago"),
        "eps_0q_60d": tr0.get("60daysago"), "eps_0q_90d": tr0.get("90daysago"),
        "eps_0y": tr1.get("current"), "eps_0y_30d": tr1.get("30daysago"), "eps_0y_90d": tr1.get("90daysago"),
        "rev_up_7d_0q": rv0.get("uplast7days"), "rev_up_30d_0q": rv0.get("uplast30days"),
        "rev_down_7d_0q": rv0.get("downlast7days"), "rev_down_30d_0q": rv0.get("downlast30days"),
        "rev_up_30d_0y": rv1.get("uplast30days"), "rev_down_30d_0y": rv1.get("downlast30days"),
        "target_mean": pt.get("mean"), "target_median": pt.get("median"), "target_high": pt.get("high"),
        "target_low": pt.get("low"), "price": pt.get("current"),
        "recommendation_mean": info.get("recommendationMean"), "analysts": info.get("numberOfAnalystOpinions"),
    }


def main():
    seen = set()
    if OUT.exists():
        with OUT.open(encoding="utf-8", newline="") as f:
            seen = {(r["symbol"], r["updated"]) for r in csv.DictReader(f)}
    OUT.parent.mkdir(exist_ok=True)
    new = []
    for p in sorted(SRC.glob("*/*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not d.get("updated") or (d.get("symbol"), d.get("updated")) in seen:
            continue
        r = row_for(d)
        if any(r[k] is not None for k in FIELDS[3:]):
            new.append(r)
    write_header = not OUT.exists()
    with OUT.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if write_header:
            w.writeheader()
        w.writerows(new)
    print(f"estimates history: +{len(new)} row(s) -> {OUT.relative_to(ROOT)} ({len(seen) + len(new)} total)")


if __name__ == "__main__":
    main()
