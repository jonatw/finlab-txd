"""Trading-session date guards for raw market CSVs.

TWSE never trades on Sunday. Saturday sessions in this repo are historical
make-up days only, last seen 2018-12-22; later Saturday/Sunday bars are bad
ticks (Yahoo has returned a Sunday 2026-09-20 row). MOVE is a US series and
never has weekend bars.
"""
from __future__ import annotations

import pandas as pd

# Last Saturday make-up session present in the frozen seed / raw history.
TW_SATURDAY_MAKEUP_LAST = pd.Timestamp("2018-12-22")


def _weekday(index):
    return pd.DatetimeIndex(index).day_of_week


def invalid_tw_session_mask(index) -> pd.Series:
    """True for dates that cannot be TW cash-market sessions."""
    idx = pd.DatetimeIndex(index)
    wd = idx.day_of_week
    sunday = wd == 6
    saturday_after_makeup = (wd == 5) & (idx > TW_SATURDAY_MAKEUP_LAST)
    return pd.Series(sunday | saturday_after_makeup, index=idx)


def drop_invalid_tw_sessions(df):
    """Drop Sunday bars and post-2018 Saturday bars from a date-indexed frame/series."""
    if df is None or len(df) == 0:
        return df
    mask = invalid_tw_session_mask(df.index)
    if not bool(mask.any()):
        return df
    return df.loc[~mask.to_numpy()]


def drop_weekend_sessions(df):
    """Drop Saturday/Sunday bars (US MOVE and other weekend-free series)."""
    if df is None or len(df) == 0:
        return df
    wd = _weekday(df.index)
    if not bool((wd >= 5).any()):
        return df
    return df.loc[wd < 5]
