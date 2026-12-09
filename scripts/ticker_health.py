"""Quarantine for tickers Yahoo no longer has prices for (delisted, renamed, merged).

update_all.py records every night which tickers returned no daily bars. A ticker is quarantined when it
failed on QUARANTINE_AFTER_DAYS days in a row, or failed while its last stored bar is already STALE_DAYS
old. Quarantined tickers are no longer requested (update_all, download_interval, fetch_fundamentals), are
tried again every RECHECK_DAYS, and are restored automatically the first time Yahoo returns bars again.
Nothing is deleted: the stored history stays in all_data and so in the apps.

A night when a large share of an area fails is treated as a Yahoo / network outage and not counted.

State: tickers/quarantine.json, {"<area>/<symbol>": {fail_days, first_fail, last_fail, last_check,
quarantined}}. Delete an entry (or the file) to put a ticker back at once; remove the ticker from
tickers/<area>.txt to drop it for good.
"""
import json
from datetime import date
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "tickers" / "quarantine.json"

QUARANTINE_AFTER_DAYS = 5     # failed on this many run days in a row
STALE_DAYS            = 30    # ...or failed with the last stored bar this old
RECHECK_DAYS          = 14    # a quarantined ticker is requested again this often
OUTAGE_SHARE          = 0.2   # more than this share of an area failing (and more than OUTAGE_MIN tickers)
OUTAGE_MIN            = 10    # = outage, nothing is counted


def load():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save(state):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(FILE)


def _days_since(iso, today):
    try:
        return (today - date.fromisoformat(iso)).days
    except (TypeError, ValueError):
        return 10 ** 6


def quarantined(state, area):
    """Symbols of area currently in quarantine."""
    prefix = area + "/"
    return {k[len(prefix):] for k, e in state.items() if k.startswith(prefix) and e.get("quarantined")}


def due(state, area, symbols, today=None):
    """(symbols to request tonight, quarantined symbols skipped). Forgets tickers no longer listed."""
    today = today or date.today()
    listed, prefix = set(symbols), area + "/"
    for k in [k for k in state if k.startswith(prefix) and k[len(prefix):] not in listed]:
        del state[k]
    skip = {s for s in quarantined(state, area)
            if _days_since(state[f"{area}/{s}"].get("last_check"), today) < RECHECK_DAYS}
    return [s for s in symbols if s not in skip], sorted(skip)


def record(state, area, attempted, failed, last_bars=None, today=None):
    """Counts tonight's result. last_bars: {symbol: date of its last stored bar or None}.
    Returns {"outage": bool, "new": [...], "restored": [...]} (symbols quarantined / restored now)."""
    today = today or date.today()
    failed, last_bars = set(failed), last_bars or {}
    if len(failed) > max(OUTAGE_MIN, OUTAGE_SHARE * len(attempted)):
        return {"outage": True, "new": [], "restored": []}
    new, restored = [], []
    for s in attempted:
        key = f"{area}/{s}"
        if s not in failed:
            if state.pop(key, {}).get("quarantined"):
                restored.append(s)
            continue
        e = state.setdefault(key, {"fail_days": 0, "first_fail": today.isoformat(), "quarantined": None})
        if e.get("last_fail") != today.isoformat():      # several runs on one day count once
            e["fail_days"] += 1
        e["last_fail"] = e["last_check"] = today.isoformat()
        if not e["quarantined"]:
            last = last_bars.get(s)
            stale = last is not None and (today - last).days >= STALE_DAYS
            if e["fail_days"] >= QUARANTINE_AFTER_DAYS or stale:
                e["quarantined"] = today.isoformat()
                new.append(s)
    return {"outage": False, "new": new, "restored": restored}
