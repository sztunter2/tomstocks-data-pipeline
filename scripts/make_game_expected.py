"""Write the desktop Signal Game's parity fixtures from the shared signal rules (core/sygnaly.py).

apps/desktopApp/src/test/resources/game/ holds candle files (<ticker>_1d.csv, <ticker>_1w.csv) and
expected.csv / expected_1w.csv: every signal Python finds in them (file,date,pattern,cmo,rsi,vol,atr).
GameTest checks that GameSignals.kt finds exactly the same ones. Run this after changing the signal rules in
config/settings.json or config/candle_settings.json, then update GameSignals.kt until GameTest passes.

Usage: python make_game_expected.py [fixtures_dir]
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.dodanie_formacji import add_candle_patterns  # noqa: E402
from core.ladowanie_danych import add_indicators  # noqa: E402
from core.sygnaly import PATTERNS, pattern_filter, signal_settings  # noqa: E402

FIXTURES = ROOT.parent / "apps" / "desktopApp" / "src" / "test" / "resources" / "game"
LOOKBACK, FUTURE = 60, 20   # GameSignals.LOOKBACK; the tests call findCases(future = 20)


def read_fixture(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.index = pd.to_datetime(df["Date"].astype(str).str[:10])
    df = df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    df["Volume"] = df["Volume"].astype("int64")      # the app reads volume as a Long
    return df


def expected_rows(path: Path, interval: str, settings: dict | None = None, filt=pattern_filter) -> list[str]:
    s = settings or signal_settings(interval)
    df = add_candle_patterns(add_indicators(read_fixture(path), settings=s), s, all_patterns=False)
    n = len(df)
    ok = np.zeros(n, bool)
    ok[LOOKBACK: max(0, n - FUTURE - 1)] = True        # = GameSignals: LOOKBACK..(n - future - 2)
    ok &= (df["ATR"] > 0).to_numpy()
    pat_ok = ok & filt(df)
    rows = []
    for name in PATTERNS + ["RSI_OVERSOLD"]:
        hits = (pd.to_numeric(df[name], errors="coerce").to_numpy() > 0) & (ok if name == "RSI_OVERSOLD" else pat_ok)
        for i in np.flatnonzero(hits):
            r = df.iloc[i]
            rows.append(f"{path.name},{df.index[i].date()},{name},{round(r['CMO'], 3)},{round(r['RSI'], 3)},"
                        f"{round(r['vol_ratio'], 4)},{round(r['ATR'], 4)}")
    return rows


def candle_files(fixtures: Path, interval: str) -> list[Path]:
    return [f for f in sorted(fixtures.glob(f"*_{interval}.csv")) if not f.name.startswith("expected")]


def main(fixtures: Path):
    for interval, out in (("1d", "expected.csv"), ("1w", "expected_1w.csv")):
        rows = []
        files = candle_files(fixtures, interval)
        for f in files:
            rows += expected_rows(f, interval)
        (fixtures / out).write_text("file,date,pattern,cmo,rsi,vol,atr\n" + "\n".join(rows) + "\n", encoding="utf-8")
        print(f"{out}: {len(rows)} signals from {len(files)} files")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURES)
