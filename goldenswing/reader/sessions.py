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
        if type(ts) is not datetime:
            # A lying datetime subclass overrode .hour and read
            # a killzone at 23:00 — canonicalize to plain fields.
            g = lambda name: getattr(
                datetime, name).__get__(ts)
            ts = datetime(g("year"), g("month"), g("day"),
                          g("hour"), g("minute"), g("second"),
                          g("microsecond"), tzinfo=g("tzinfo"))
        if ts.tzinfo is not None:
            from zoneinfo import ZoneInfo

            tz = ts.tzinfo
            module = type(tz).__module__ or ""
            if not (type(tz) is timezone or type(tz) is ZoneInfo
                    or module.startswith(("pytz", "dateutil"))):
                # Forged tzinfo lying about its offset minted a
                # killzone at 23:00 UTC — absent, never guessed.
                return "off", False
            ts = ts.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001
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
    if index is None or isinstance(index, (str, bytes, dict, set,
                                           frozenset)):
        return names, kzs
    if isinstance(index, pd.DatetimeIndex):
        # Vectorised hour buckets (perf3): session_of's exact
        # UTC-hour partition; NaT is absent ("off", False).
        import numpy as np

        idx = index
        if idx.tz is not None:
            from datetime import timezone

            try:
                idx = idx.tz_convert(timezone.utc)
            except Exception:  # noqa: BLE001
                return [session_of(ts)[0] for ts in index], \
                    [session_of(ts)[1] for ts in index]
        hours = np.asarray(idx.hour, dtype=float)
        nat = np.asarray(idx.isna())
        names_arr = np.full(len(idx), "off", dtype=object)
        names_arr[hours < 7] = "asia"
        names_arr[(hours >= 7) & (hours < 12)] = "london"
        names_arr[(hours >= 12) & (hours < 16)] = "overlap"
        names_arr[(hours >= 16) & (hours < 21)] = "newyork"
        names_arr[nat] = "off"
        kz = ((hours >= 7) & (hours < 10)) \
            | ((hours >= 12) & (hours < 15))
        kz = kz & ~nat
        return names_arr.tolist(), kz.tolist()
    try:
        iterator = iter(index)
    except TypeError:
        return names, kzs
    for ts in iterator:
        n, k = session_of(ts)
        names.append(n)
        kzs.append(k)
    return names, kzs
