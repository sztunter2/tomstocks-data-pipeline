"""Sets the strength v2 thresholds (config/settings.json "strength_v2") so that S&P 500 daily gets the number of
signals per day dziennik/sygnaly ulepszenia/19 asks for: ★5 TARGET[5], ★4 TARGET[4], ★3 TARGET[3] (Z4), and weekly /
monthly the same share of their signals as daily gets (their own thresholds, "by_interval").

Runs the find_data pipeline for every sp500 symbol into a temporary folder, collects each signal's score and gates
over the last DAYS bars of every interval, and picks the lowest thresholds that keep each level at or under its target,
as a ladder t5 >= t4 >= t3 (a higher score never gives a lower level) with at least as many ★3 as ★4.
    python scripts/calibrate_strength.py            # print the thresholds
    python scripts/calibrate_strength.py --write    # also save them to config/settings.json
"""
import json
import re
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TARGET = {5: 1.0, 4: 2.0, 3: 5.0}
DAYS = 500


def _one(args):
    symbol, out = args
    import find_data as F
    found = []
    real = getattr(F, "_real_strength_v2", None) or F.strength_v2   # workers are reused: wrap the original once
    F._real_strength_v2 = real

    def spy(df, bull, bear, *, interval, **kw):
        col = []
        res = real(df, bull, bear, interval=interval, collect=col, **kw)
        start = max(0, len(df) - DAYS)
        found.extend((interval, side, str(df.index[i].date()), sc, g5, g4)
                     for side, i, sc, g5, g4 in col if i >= start)
        return res

    F.strength_v2 = spy
    try:
        F.process_symbol(("sp500", symbol, Path(out)))
    except Exception:
        pass
    return found


def pick(rows: pd.DataFrame, target: dict) -> dict:
    """Thresholds for one side and interval: each the lowest that keeps its level at or under target[level] signals,
    ★4 from what ★5 left and ★3 from what both left. A ladder: t5 >= t4 (a ★5 has at least a ★4 score) and t3 <= t4,
    so a signal with a ★4 / ★5 score that misses their gates is ★3; t3 drops further while there are fewer ★3 than ★4."""
    sc, g5, g4 = rows["score"].to_numpy(), rows["g5"].to_numpy(), rows["g4"].to_numpy()
    top = int(sc.max()) + 1 if len(sc) else 20

    def first(ok, hi=top):
        return next((t for t in range(0, hi + 1) if ok(t)), hi)

    t5 = first(lambda t: ((sc >= t) & g5).sum() <= target[5])
    for _ in range(top + 2):
        is5 = (sc >= t5) & g5
        t4 = first(lambda t: ((sc >= t) & g4 & ~is5).sum() <= target[4])
        if t4 <= t5:
            break
        t5 = t4
    is5 = (sc >= t5) & g5
    is4 = (sc >= t4) & g4 & ~is5
    t3 = first(lambda t: ((sc >= t) & ~is5 & ~is4).sum() <= target[3], hi=t4)
    while t3 > 1 and ((sc >= t3) & ~is5 & ~is4).sum() < is4.sum():
        t3 -= 1
    return {"t5": int(t5), "t4": int(t4), "t3": int(t3), "t2": 1}


def main():
    import find_data as F
    cache = Path(tempfile.gettempdir()) / "tomstocks_strength_scores.pkl"
    if "--reuse" in sys.argv and cache.exists():
        df = pd.read_pickle(cache)
        return report(df, F)
    syms = sorted(p.stem for p in (F.ROOT / "all_data" / "data_sp500_1d").glob("*.csv"))
    free = F._free_commit_bytes()
    workers = max(1, min(6, int(free // 1.1e9))) if free else 2
    print(f"{len(syms)} symbols, {workers} workers")
    found = []
    with tempfile.TemporaryDirectory() as out, ProcessPoolExecutor(workers) as ex:
        for i, rows in enumerate(ex.map(_one, [(s, out) for s in syms], chunksize=8)):
            found.extend(rows)
            if i % 200 == 0:
                print(f"  {i}/{len(syms)}", flush=True)
    df = pd.DataFrame(found, columns=["interval", "side", "date", "score", "g5", "g4"])
    df.to_pickle(cache)
    report(df, F)


def report(df, F):
    daily = df[df["interval"] == "1d"]
    per_day = {side: len(g) / g["date"].nunique() for side, g in daily.groupby("side")}
    res = {}
    for (iv, side), g in df.groupby(["interval", "side"]):
        if side not in per_day:
            continue
        days = g["date"].nunique()
        # daily: TARGET per day; weekly / monthly: the share of their signals daily's targets are of daily's signals
        target = {k: v * days if iv == "1d" else v / per_day[side] * len(g) for k, v in TARGET.items()}
        t = pick(g, target)
        res.setdefault(iv, {})[side] = t
        sc = g["score"].to_numpy()
        lv = np.where((sc >= t["t5"]) & g["g5"], 5, np.where((sc >= t["t4"]) & g["g4"], 4,
                      np.where(sc >= t["t3"], 3, np.where(sc >= t["t2"], 2, 1))))
        counts = {k: int((lv == k).sum()) for k in (5, 4, 3, 2, 1)}
        print(f"{iv} {side}: {len(g)} signals over {days} bars · thresholds {t} · signals by level {counts}")
    if "--write" in sys.argv:
        p = F.ROOT / "config" / "settings.json"
        cfg = json.loads(p.read_text(encoding="utf-8"))
        v2 = cfg["strength_v2"]
        for side in ("bull", "bear"):
            if side in res.get("1d", {}):
                v2[side] = res["1d"][side]
        v2["by_interval"] = {iv: sides for iv, sides in res.items() if iv != "1d"}
        # rewrite only the strength_v2 block, one key per line, keeping the rest of the file as it is
        text = p.read_text(encoding="utf-8")
        lines = ",\n".join(f"        {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in v2.items())
        text, n = re.subn(r'"strength_v2": \{.*?\n    \}', lambda _: '"strength_v2": {\n' + lines + "\n    }",
                          text, count=1, flags=re.S)
        assert n == 1 and json.loads(text)["strength_v2"] == v2
        p.write_text(text, encoding="utf-8")
        print("saved to config/settings.json")


if __name__ == "__main__":
    main()
