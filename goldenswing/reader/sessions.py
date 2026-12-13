"""Session tagging in UTC (DST ignored — documented approximation).

LEGACY — NOT the live session authority.  Live decisions, eval
records and charts use ``reader.session_timeframes`` (DST-aware
wall clocks).  This module remains ONLY for backtest/experiment
reproducibility (tests pin it; backtest comparability depends on
it) — do not wire new live paths to it.

ICT killzones (converted from EST): London 07:00-10:00 UTC,
New York 12:00-15:00 UTC.
"""
from __future__ import annotations

import pandas as pd


def session_of(ts: pd.Timestamp) -> tuple[str, bool]:
    """Return (session_name, in_killzone) for a UTC timestamp.

    Degenerate input (None / NaT / non-datetime) is absent —
    ("off", False), never a crash and never a guessed session.
    A tz-aware timestamp is converted to UTC first (the buckets
    are UTC hours); naive is treated as UTC, the reader
    convention."""
    try:
        if ts is None or ts is pd.NaT:
            return "off", False
        if isinstance(ts, pd.Timestamp):
            if pd.isna(ts):
                return "off", False
            ts = ts.to_pydatetime()
        from datetime import datetime, timezone

        if not isinstance(ts, datetime):
            return "off", False
        if ts.tzinfo is not None:
            ts = ts.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 — degenerate clock is absent
        return "off", False
    h = ts.hour
    if 7 <= h < 10 or 12 <= h < 15:
        kz = True
    else:
        kz = False
    if h < 7:
        name = "asia"
    elif h < 12:
        name = "london"
    elif h < 16:
        name = "overlap"      # London still open + New York open
    elif h < 21:
        name = "newyork"
    else:
        name = "off"
    return name, kz


def tag_sessions(index: pd.DatetimeIndex) -> tuple[list[str], list[bool]]:
    names: list[str] = []
    kzs: list[bool] = []
    if index is None:
        return names, kzs
    for ts in index:
        n, k = session_of(ts)
        names.append(n)
        kzs.append(k)
    return names, kzs
