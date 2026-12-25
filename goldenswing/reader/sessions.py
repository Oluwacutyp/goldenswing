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

import numpy as np
import pandas as pd


def _exact_tzlib(tz) -> bool:
    """Genuine pytz/dateutil zone, not a lying subclass.

    isinstance alone trusted a pytz subclass overriding
    utcoffset (23:00 UTC read as a NY killzone).  dateutil
    zones must be the exact classes; pytz zones are dynamic
    subclasses of Dst/StaticTzInfo (or exact UTC) that must
    not override the offset methods."""
    try:
        from dateutil import tz as _dtz

        if type(tz) in (_dtz.tzfile, _dtz.tzutc, _dtz.tzoffset,
                        _dtz.tzrange, _dtz.tzstr):
            return True
    except Exception:  # noqa: BLE001, S110
        pass
    try:
        import pytz
        import pytz.tzinfo

        if type(tz) is pytz.UTC:
            return True
        bases = (pytz.tzinfo.DstTzInfo, pytz.tzinfo.StaticTzInfo)
        if type(tz).__bases__ not in ((bases[0],), (bases[1],)):
            return False
        return all(
            getattr(type(tz), name) is getattr(
                pytz.tzinfo.BaseTzInfo, name, None)
            or getattr(type(tz), name) is getattr(
                pytz.tzinfo.DstTzInfo, name, None)
            for name in ("utcoffset", "dst", "tzname", "fromutc"))
    except Exception:  # noqa: BLE001
        return False



def _real_tzlib(tz, _exact=_exact_tzlib) -> bool:
    return _exact(tz)

def session_of(ts: pd.Timestamp, _pd=pd, _np=np,
               _real=_real_tzlib) -> tuple[str, bool]:
    """Return (session_name, in_killzone) for a UTC timestamp.

    Degenerate input (None / NaT / non-datetime) is absent —
    ("off", False), never a crash and never a guessed session.
    A tz-aware timestamp is converted to UTC first (the buckets
    are UTC hours); naive is treated as UTC, the reader
    convention."""
    try:
        if ts is None or ts is _pd.NaT:
            return "off", False
        if isinstance(ts, _np.datetime64):
            if _np.isnat(ts):
                return "off", False
            ts = _pd.Timestamp(ts)
        if isinstance(ts, _pd.Timestamp):
            if _pd.isna(ts):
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
                          g("microsecond"), tzinfo=g("tzinfo"),
                          fold=g("fold"))
        if ts.tzinfo is not None:
            from zoneinfo import ZoneInfo

            tz = ts.tzinfo
            if not (type(tz) is timezone or type(tz) is ZoneInfo
                    or _real(tz)):
                # Forged tzinfo lying about its offset minted a
                # killzone at 23:00 UTC — absent, never guessed.
                # A spoofed __module__ = "pytz.evil" is not proof:
                # only real pytz/dateutil classes are trusted.
                return "off", False
            # A DST-gap wall stamp never occurred (zoneinfo
            # silently assigns the pre-transition offset and it
            # landed in a killzone); a pytz zone attached
            # directly carries the LMT offset.  Both absent.
            back = ts.astimezone(timezone.utc).astimezone(tz)
            if any(getattr(back, f) != getattr(ts, f) for f in
                   ("year", "month", "day", "hour", "minute",
                    "second", "microsecond")):
                return "off", False
            zone = getattr(tz, "zone", None)
            if isinstance(zone, str) and "/" in zone and \
                    ts.utcoffset() not in (
                        ts.replace(tzinfo=ZoneInfo(zone), fold=0)
                        .utcoffset(),
                        ts.replace(tzinfo=ZoneInfo(zone), fold=1)
                        .utcoffset()):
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


def tag_sessions(index: pd.DatetimeIndex, _pd=pd, _np=np,
                 _session_of=session_of,
                 _real=_real_tzlib) -> tuple[list[str], list[bool]]:
    names: list[str] = []
    kzs: list[bool] = []
    if index is None or isinstance(
            index, (str, bytes, bytearray, memoryview, dict, set,
                    frozenset, _pd.DataFrame)):
        # A DataFrame iterated as column names / a bytearray
        # as byte ints fabricated absent rows per column/byte.
        return names, kzs
    if isinstance(index, _pd.DatetimeIndex):
        if type(index) is not _pd.DatetimeIndex:
            # Stored stamps win over lying hour/tz accessors.
            try:
                index = _pd.DatetimeIndex(index)
            except Exception:  # noqa: BLE001
                return names, kzs
        # Vectorised hour buckets (perf3): session_of's exact
        # UTC-hour partition; NaT is absent ("off", False).
        idx = index
        from datetime import timezone as _tz
        from zoneinfo import ZoneInfo as _ZI

        if idx.tz is not None and not (
                type(idx.tz) is _tz or type(idx.tz) is _ZI
                or _real(idx.tz)):
            # Forged zone: vector conversion trusted its lying
            # offset (23:00 read as asia); scalar absent.
            return [_session_of(ts)[0] for ts in index], \
                [_session_of(ts)[1] for ts in index]
        if idx.tz is not None:
            from datetime import timezone

            try:
                idx = idx.tz_convert(timezone.utc)
            except Exception:  # noqa: BLE001
                return [_session_of(ts)[0] for ts in index], \
                    [_session_of(ts)[1] for ts in index]
        hours = _np.asarray(idx.hour, dtype=float)
        nat = _np.asarray(idx.isna())
        names_arr = _np.full(len(idx), "off", dtype=object)
        names_arr[hours < 7] = "asia"
        names_arr[(hours >= 7) & (hours < 12)] = "london"
        names_arr[(hours >= 12) & (hours < 16)] = "overlap"
        names_arr[(hours >= 16) & (hours < 21)] = "newyork"
        names_arr[nat] = "off"
        kz = ((hours >= 7) & (hours < 10)) \
            | ((hours >= 12) & (hours < 15))
        kz = kz & ~nat
        return names_arr.tolist(), kz.tolist()
    stored_items = None
    if isinstance(index, _pd.Series):
        # Stored stamps win over a lying subclass __iter__.
        try:
            if type(index) is not _pd.Series:
                mgr = object.__getattribute__(index, "_mgr")
                index = _pd.Series._from_mgr(mgr, axes=mgr.axes)
            stored_items = _pd.Series.tolist(index) \
                if len(index) <= 1_000_000 else []
        except Exception:  # noqa: BLE001
            stored_items = []
    elif isinstance(index, _pd.Index):
        stored_items = _pd.Index.tolist(index) \
            if len(index) <= 1_000_000 else []
    elif isinstance(index, _np.ndarray):
        if index.ndim != 1 or len(index) > 1_000_000:
            stored_items = []
        elif isinstance(index, _np.ma.MaskedArray):
            stored_items = _np.ma.MaskedArray.tolist(index)
        else:
            stored_items = _np.ndarray.tolist(index)
    if stored_items is not None:
        iterator = iter(stored_items)
    elif isinstance(index, (list, tuple)):
        seq = list.__iter__(index) if isinstance(index, list) \
            else tuple.__iter__(index)
        iterator = iter(seq)
    else:
        try:
            iterator = iter(index)
        except Exception:  # noqa: BLE001
            return names, kzs
    # Cap: an infinite/huge generator must not hang the reader;
    # past the cap the tail is absent, never guessed.  A
    # generator raising mid-stream keeps the honest prefix;
    # the tail is absent, never a crash.
    try:
        for _n, ts in enumerate(iterator):
            if _n >= 1_000_000:
                break
            n, k = _session_of(ts)
            names.append(n)
            kzs.append(k)
    except Exception:  # noqa: BLE001, S110
        pass
    return names, kzs
