"""Add candle pattern columns to a DataFrame using TA-Lib and candle_settings.json.

Function: add_candle_patterns(df, settings, settings_dir=None)

Looks for candle_settings.json in the data-pipeline root (one level above this file).
"""

import json
import os
from typing import Dict, Optional

import numpy as np
import pandas as pd
import talib

from talib._ta_lib import (
    _ta_set_candle_settings as set_candle_settings,
    _ta_restore_candle_default_settings as restore_candle_default_settings,
    CandleSettingType as CST,
    RangeType as RT,
)


# Interval names used by callers -> keys in candle_settings.json
# (no monthly block in the json: monthly bars use the weekly one, as find_data.py always did; see core/sygnaly.py)
INTERVAL_ALIASES = {"1w": "1week", "1wk": "1week", "1W": "1week", "1M": "1week", "1mo": "1week"}


def add_candle_patterns(df: pd.DataFrame, settings: Dict, settings_dir: Optional[str] = None,
                        all_patterns: bool = True) -> pd.DataFrame:
    """all_patterns=False skips the generic loop over every other talib CDL* function
    (~45 extra columns) and keeps only the explicitly configured patterns below."""
    if settings_dir is None:
        settings_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "config"))

    interval      = settings.get("interval", "1d")
    interval      = INTERVAL_ALIASES.get(interval, interval)
    settings_path = os.path.join(settings_dir, "candle_settings.json")

    params = {}
    if os.path.exists(settings_path):
        try:
            with open(settings_path, "r") as f:
                all_settings = json.load(f)
            if interval in all_settings:
                params = all_settings[interval]
            elif any(k.startswith("HAMMER") for k in all_settings):
                params = all_settings
        except Exception:
            params = {}

    def get_param(key, default=None):
        return params.get(key, default)

    def apply_setting(setting_type, range_type, lb_key, val_key):
        lb  = get_param(lb_key)
        val = get_param(val_key)
        if lb is None and val is None:
            return
        set_candle_settings(setting_type, range_type, int(lb) if lb is not None else 0, float(val) if val is not None else 0.0)

    o = df["Open"].values
    h = df["High"].values
    l = df["Low"].values
    c = df["Close"].values

    patterns = pd.DataFrame(index=df.index)

    apply_setting(CST.BodyShort, RT.RealBody, "HAMMER_BODY_SHORT_LB", "HAMMER_BODY_SHORT")
    apply_setting(CST.ShadowLong, RT.RealBody, "HAMMER_SHADOW_LONG_LB", "HAMMER_SHADOW_LONG")
    apply_setting(CST.ShadowVeryShort, RT.HighLow, "HAMMER_SHADOW_VERY_SHORT_LB", "HAMMER_SHADOW_VERY_SHORT")
    apply_setting(CST.Near, RT.HighLow, "HAMMER_NEAR_LB", "HAMMER_NEAR")
    patterns["hammer"] = talib.CDLHAMMER(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyShort, RT.RealBody, "INVERTED_HAMMER_BODY_SHORT_LB", "INVERTED_HAMMER_BODY_SHORT")
    apply_setting(CST.ShadowLong, RT.RealBody, "INVERTED_HAMMER_SHADOW_LONG_LB", "INVERTED_HAMMER_SHADOW_LONG")
    apply_setting(CST.ShadowVeryShort, RT.HighLow, "INVERTED_HAMMER_SHADOW_VERY_SHORT_LB", "INVERTED_HAMMER_SHADOW_VERY_SHORT")
    patterns["inverted_hammer"] = talib.CDLINVERTEDHAMMER(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyShort, RT.RealBody, "SHOOTING_STAR_BODY_SHORT_LB", "SHOOTING_STAR_BODY_SHORT")
    apply_setting(CST.ShadowLong, RT.RealBody, "SHOOTING_STAR_SHADOW_LONG_LB", "SHOOTING_STAR_SHADOW_LONG")
    apply_setting(CST.ShadowVeryShort, RT.HighLow, "SHOOTING_STAR_SHADOW_VERY_SHORT_LB", "SHOOTING_STAR_SHADOW_VERY_SHORT")
    patterns["shooting_star"] = talib.CDLSHOOTINGSTAR(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyShort, RT.RealBody, "HANGING_MAN_BODY_SHORT_LB", "HANGING_MAN_BODY_SHORT")
    apply_setting(CST.ShadowLong, RT.RealBody, "HANGING_MAN_SHADOW_LONG_LB", "HANGING_MAN_SHADOW_LONG")
    apply_setting(CST.ShadowVeryShort, RT.HighLow, "HANGING_MAN_SHADOW_VERY_SHORT_LB", "HANGING_MAN_SHADOW_VERY_SHORT")
    apply_setting(CST.Near, RT.HighLow, "HANGING_MAN_NEAR_LB", "HANGING_MAN_NEAR")
    patterns["hanging_man"] = talib.CDLHANGINGMAN(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyDoji, RT.HighLow, "DOJI_BODY_LB", "DOJI_BODY")
    patterns["doji"] = talib.CDLDOJI(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyDoji, RT.HighLow, "DOJI_BODY_LB", "DOJI_BODY")
    apply_setting(CST.ShadowLong, RT.RealBody, "LONG_LEGGED_DOJI_SHADOW_LONG_LB", "LONG_LEGGED_DOJI_SHADOW_LONG")
    patterns["long_legged_doji"] = talib.CDLLONGLINE(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyDoji, RT.HighLow, "DOJI_BODY_LB", "DOJI_BODY")
    apply_setting(CST.ShadowLong, RT.RealBody, "DRAGONFLY_DOJI_SHADOW_LONG_LB", "DRAGONFLY_DOJI_SHADOW_LONG")
    apply_setting(CST.ShadowVeryShort, RT.HighLow, "DRAGONFLY_DOJI_SHADOW_VERY_SHORT_LB", "DRAGONFLY_DOJI_SHADOW_VERY_SHORT")
    patterns["dragonfly_doji"] = talib.CDLDRAGONFLYDOJI(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyDoji, RT.HighLow, "DOJI_BODY_LB", "DOJI_BODY")
    apply_setting(CST.ShadowLong, RT.RealBody, "GRAVESTONE_DOJI_SHADOW_LONG_LB", "GRAVESTONE_DOJI_SHADOW_LONG")
    apply_setting(CST.ShadowVeryShort, RT.HighLow, "GRAVESTONE_DOJI_SHADOW_VERY_SHORT_LB", "GRAVESTONE_DOJI_SHADOW_VERY_SHORT")
    patterns["gravestone_doji"] = talib.CDLGRAVESTONEDOJI(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyShort, RT.RealBody, "SPINNING_TOP_BODY_SHORT_LB", "SPINNING_TOP_BODY_SHORT")
    patterns["spinning_top"] = talib.CDLSPINNINGTOP(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "MARUBOZU_BODY_LONG_LB", "MARUBOZU_BODY_LONG")
    apply_setting(CST.ShadowVeryShort, RT.HighLow, "MARUBOZU_SHADOW_VERY_SHORT_LB", "MARUBOZU_SHADOW_VERY_SHORT")
    patterns["marubozu"] = talib.CDLMARUBOZU(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    engulfing = talib.CDLENGULFING(o, h, l, c)
    patterns["engulfing"]      = engulfing
    patterns["engulfing_bull"] = (engulfing > 0).astype(float)
    patterns["engulfing_bear"] = (engulfing < 0).astype(float)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "PIERCING_BODY_LONG_LB", "PIERCING_BODY_LONG")
    patterns["piercing_line"] = talib.CDLPIERCING(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "DARK_CLOUD_BODY_LONG_LB", "DARK_CLOUD_BODY_LONG")
    patterns["dark_cloud_cover"] = talib.CDLDARKCLOUDCOVER(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "ABANDONED_BABY_BODY_LONG_LB", "ABANDONED_BABY_BODY_LONG")
    apply_setting(CST.BodyDoji, RT.HighLow, "ABANDONED_BABY_DOJI_LB", "ABANDONED_BABY_DOJI")
    patterns["abandoned_baby"] = talib.CDLABANDONEDBABY(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "MORNING_STAR_BODY_LONG_LB", "MORNING_STAR_BODY_LONG")
    apply_setting(CST.BodyShort, RT.RealBody, "MORNING_STAR_BODY_SHORT_LB", "MORNING_STAR_BODY_SHORT")
    patterns["morning_star"] = talib.CDLMORNINGSTAR(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "MORNING_DOJI_STAR_BODY_LONG_LB", "MORNING_DOJI_STAR_BODY_LONG")
    apply_setting(CST.BodyDoji, RT.HighLow, "MORNING_DOJI_STAR_DOJI_LB", "MORNING_DOJI_STAR_DOJI")
    patterns["morning_doji_star"] = talib.CDLMORNINGDOJISTAR(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "EVENING_STAR_BODY_LONG_LB", "EVENING_STAR_BODY_LONG")
    apply_setting(CST.BodyShort, RT.RealBody, "EVENING_STAR_BODY_SHORT_LB", "EVENING_STAR_BODY_SHORT")
    patterns["evening_star"] = talib.CDLEVENINGSTAR(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "EVENING_DOJI_STAR_BODY_LONG_LB", "EVENING_DOJI_STAR_BODY_LONG")
    apply_setting(CST.BodyDoji, RT.HighLow, "EVENING_DOJI_STAR_DOJI_LB", "EVENING_DOJI_STAR_DOJI")
    patterns["evening_doji_star"] = talib.CDLEVENINGDOJISTAR(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "THREE_WHITE_SOLDIERS_BODY_LONG_LB", "THREE_WHITE_SOLDIERS_BODY_LONG")
    patterns["three_white_soldiers"] = talib.CDL3WHITESOLDIERS(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    apply_setting(CST.BodyLong, RT.RealBody, "THREE_BLACK_CROWS_BODY_LONG_LB", "THREE_BLACK_CROWS_BODY_LONG")
    patterns["three_black_crows"] = talib.CDL3BLACKCROWS(o, h, l, c)
    restore_candle_default_settings(CST.AllCandleSettings)

    try:
        engulf_bull = patterns["engulfing_bull"] > 0
        body_low    = np.minimum(df["Open"], df["Close"])
        body_high   = np.maximum(df["Open"], df["Close"])
        body_range  = body_high - body_low
        pullback_ok = (
            (df["Low"].shift(-1) <= body_high - body_range * 0.25) &
            (df["Low"].shift(-1) >= body_high - body_range * 0.80)
        )
        patterns["objecie_i_cofniecie"] = (engulf_bull & pullback_ok).shift(1, fill_value=False).astype(float)
    except Exception:
        patterns["objecie_i_cofniecie"] = 0.0

    if all_patterns:
        import inspect
        existing = set(patterns.columns)
        for name, func in inspect.getmembers(talib, inspect.isfunction):
            if not name.startswith("CDL"):
                continue
            col = name.lower().replace("cdl", "")
            if col in existing:
                continue
            try:
                patterns[col] = func(o, h, l, c)
            except Exception:
                patterns[col] = 0.0

    for key in ["hammer", "inverted_hammer", "engulfing", "engulfing_bull",
                "engulfing_bear", "piercing_line", "evening_star",
                "evening_doji_star", "objecie_i_cofniecie"]:
        if key not in patterns.columns:
            patterns[key] = 0.0

    patterns = patterns.astype(float)
    out = df.copy()
    # columns already in df are overwritten in place, new ones appended in one concat
    # (inserting ~60 columns one by one fragments the frame and is slow)
    for col in [c for c in patterns.columns if c in out.columns]:
        out[col] = patterns[col]
    new_cols = [c for c in patterns.columns if c not in out.columns]
    return pd.concat([out, patterns[new_cols]], axis=1) if new_cols else out
