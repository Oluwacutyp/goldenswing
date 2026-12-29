"""Session-aware timeframe mapping — DST-aware, tags-only, never a veto.

WHY THIS MODULE EXISTS
----------------------
The repo has THREE fixed-UTC session labellers (``reader/sessions.py``,
``live/regime.py``, ``backtest/mtf12.py``), and ``reader/sessions.py``
says it outright: "DST ignored — documented approximation".  A fixed
UTC hour is wrong twice a year: the ICT killzones the repo uses
(London 07:00-10:00 UTC, NY 12:00-15:00 UTC in
``STRATEGIES_AND_LOGICS.md`` §2.5 / ``backtest/real_trader.py``) are
the WINTER values of wall-clock windows.  After the US springs forward
the same New York wall clock is one UTC hour earlier, so a fixed-UTC
killzone fires an hour late all summer — and fires an hour wrong in
both directions during the March / October-November gap weeks when
the US and the UK are on different DST states.

This module is the DST-aware replacement for NEW code.  The three
legacy labellers are deliberately NOT changed: tests pin them and
backtest comparability depends on them.  Nothing here re-labels
history; this is the mapping the live engine consults going forward.

SESSION DEFINITIONS (mined, not invented)
-----------------------------------------
Boundaries are wall-clock times in the exchange's own IANA zone, so
``zoneinfo`` applies the DST rules — no fixed UTC offset anywhere:

- Asia session opens 09:00 Asia/Tokyo (Tokyo has no DST, so this is
  always 00:00 UTC — the repo's Asia 00:00-07:00 UTC bucket).
- London session opens 07:00 Europe/London, closes 16:00 Europe/London.
- New York session opens 07:00 America/New_York, closes 16:00
  America/New_York.
- The day partitions as: asia [Tokyo open, London open) -> london
  [London open, NY open) -> overlap [NY open, London close) ->
  newyork [London close, NY close) -> off [NY close, Tokyo open).
  In northern winter this reproduces the repo's buckets EXACTLY:
  Asia 00-07, London 07-12, Overlap 12-16, NY 16-21, Off 21-24 UTC.
  In summer every boundary shifts with its own clock (e.g. NY open
  07:00 EDT = 11:00 UTC, London close 16:00 BST = 15:00 UTC, so the
  summer overlap is 11:00-15:00 UTC).  Gap weeks fall out of the same
  rule instead of being special-cased.

KILLZONES (ICT, anchored to New York wall clock — the ICT origin)
------------------------------------------------------------------
- London killzone: 02:00-05:00 America/New_York.  Winter (EST, UTC-5)
  that is 07:00-10:00 UTC — the repo's London KZ.  Summer (EDT, UTC-4)
  it is 06:00-09:00 UTC.
- NY killzone: 07:00-10:00 America/New_York.  Winter 12:00-15:00 UTC
  — the repo's NY KZ.  Summer 11:00-14:00 UTC.
- The killzone is an independent flag, not a session: the NY killzone
  sits at the start of the overlap bucket; the London killzone sits
  inside the London bucket (02:00 NY == 07:00 London except in gap
  weeks, when it is off by one hour — documented, not fudged).

TIMEFRAME MAPPING (composes with the repo's preset clocks)
-----------------------------------------------------------
The mapping selects the ENTRY CLOCK only.  Structure clocks are fixed
and session-independent — the session can never flip bias, because
bias lives on H4 and the mapping never carries a direction:

- bias_tf = H4 always (the Intraday bias clock in ``live/multitf.py``;
  the Swing D1 / Scalp H1 bias clocks belong to their presets, not
  to the session — a session must never re-assign which TF gives
  bias).
- zone_tf = H1 always (the Intraday zone clock; POIs live on H1).
- trigger_tf = M15 inside a killzone (London KZ or NY KZ — peak
  liquidity, the Intraday trigger clock), M30 everywhere else
  (Asia / off-session range-building, London / overlap / NY outside
  the killzones — a mid clock that does not chase M5 noise).
- active_tfs = (bias_tf, zone_tf, trigger_tf).

COMPOSITION WITH AMD + QM
-------------------------
- AMD phase is carried through as a tag (``amd:<phase>``), never
  re-derived and never changed by the session.  A manipulation phase
  inside a killzone earns the descriptive tag
  ``manipulation_in_killzone`` — a tag, never a gate.
- QM M5 keeps its OWN entry clock (M5, ``playbooks/qm_m5.py``):
  ``compose(..., playbook="qm_m5")`` reports
  ``playbook_entry_clock="M5"`` with the note that the session
  mapping annotates the QM signal but never overrides its clock.
  QM is still session-agnostic until measured — this module does not
  claim a session edge for it.

CONTRACT (standing rules)
-------------------------
- Tags / context only.  The mapping NEVER flips bias, NEVER vetoes,
  NEVER gates a trade.  It has no direction field at all.
- Pure functions, no state, no cursors: calling twice with the same
  timestamp returns the same answer.  There is no ``_processed`` to
  rewind, so cursor-safety is by construction.
- Naive timestamps are treated as UTC (the repo's reader convention:
  ``reader/reader.py`` localizes naive index to UTC).
- This is a clock, not a market calendar: weekends/holidays still map
  (the market is closed, but the clock is not).  Do not use it to
  decide whether the market is open.
"""
from __future__ import annotations

import unicodedata as _unicodedata_mod
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from types import MappingProxyType as _MappingProxyType
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

TOKYO = ZoneInfo("Asia/Tokyo")
LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")
UTC = timezone.utc

#: Asia session opens at this Tokyo wall-clock time (no DST in Tokyo).
ASIA_OPEN = time(9, 0)
#: London session opens / closes at these London wall-clock times.
LONDON_OPEN = time(7, 0)
LONDON_CLOSE = time(16, 0)
#: New York session opens / closes at these NY wall-clock times.
NY_OPEN = time(7, 0)
NY_CLOSE = time(16, 0)
#: ICT killzones in New York wall-clock time (see module docstring).
LONDON_KZ = (time(2, 0), time(5, 0))
NY_KZ = (time(7, 0), time(10, 0))

#: Structure clocks: fixed, session-independent (never carry direction).
BIAS_TF = "H4"
ZONE_TF = "H1"
#: Entry clock inside a killzone (peak liquidity, Intraday trigger).
KILLZONE_TRIGGER_TF = "M15"
#: Entry clock outside a killzone (range-building / fading liquidity).
OFF_KILLZONE_TRIGGER_TF = "M30"

#: AMD phases this module knows how to tag (from features/phases.py).
#: Unknown strings pass through verbatim as ``amd:<value>`` — the
#: mapping never validates or re-derives phase.
AMD_PHASES = (
    "accumulation", "distribution", "consolidation", "manipulation",
    "expansion_up", "expansion_down", "trend_up", "trend_down",
    "unknown",
)

SESSIONS = ("asia", "london", "overlap", "newyork", "off")
KILLZONES = ("london_kz", "ny_kz")


def _stored_str(value):
    """Plain stored text of a str (subclass claims ignored)."""
    if not isinstance(value, str):
        return None
    try:
        return str.__str__(value)
    except Exception:  # noqa: BLE001
        return None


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


def _trusted_tz(tz, _exact=_exact_tzlib) -> bool:
    """Real tz database / fixed-offset zones only.  A forged
    tzinfo subclass shifted 23:00 UTC into a killzone by lying
    about its offset — an untrusted clock is absent."""
    if tz is None:
        return True
    if type(tz) is timezone or type(tz) is ZoneInfo:
        return True
    return _exact(tz)


def _wall_is_real(ts: datetime, _utc=UTC) -> bool:
    """True iff the wall time actually occurred in its zone.

    A DST-gap wall stamp (2026-03-08 02:30 America/New_York)
    never existed; zoneinfo silently assigns the pre-transition
    offset and it landed in a killzone.  Round-tripping through
    UTC exposes it: the wall fields change.  A pytz zone
    attached directly (no localize) carries the LMT offset and
    shifts boundary verdicts — its offset disagrees with the
    same zone read through zoneinfo, so it is absent too.
    Fold (ambiguous) stamps round-trip with identical wall
    fields and stay real."""
    try:
        back = ts.astimezone(_utc).astimezone(ts.tzinfo)
        fields = ("year", "month", "day", "hour", "minute",
                  "second", "microsecond")
        if any(getattr(back, f) != getattr(ts, f) for f in fields):
            return False
        zone = getattr(ts.tzinfo, "zone", None)
        if isinstance(zone, str) and "/" in zone:
            # Either fold of an ambiguous wall time is real;
            # the LMT offset matches neither.
            ref = ZoneInfo(zone)
            if ts.utcoffset() not in (
                    ts.replace(tzinfo=ref, fold=0).utcoffset(),
                    ts.replace(tzinfo=ref, fold=1).utcoffset()):
                return False
        return True
    except Exception:  # noqa: BLE001
        return False


def _as_utc(ts, _utc=UTC, _trusted=_trusted_tz,
            _wall=_wall_is_real, _pd=pd, _np=np):
    """Coerce a timestamp to an aware UTC datetime (naive == UTC).

    Degenerate input (None / NaT / non-datetime) is absent — None,
    never a crash and never a guessed clock."""
    try:
        if ts is None or ts is _pd.NaT:
            return None
        if isinstance(ts, _np.datetime64):
            if _np.isnat(ts):
                return None
            ts = _pd.Timestamp(ts)
        if isinstance(ts, _pd.Timestamp):
            if _pd.isna(ts):
                return None
            ts = ts.to_pydatetime()
        if not isinstance(ts, datetime):
            return None
        if type(ts) is not datetime:
            g = lambda name: getattr(
                datetime, name).__get__(ts)
            ts = datetime(g("year"), g("month"), g("day"),
                          g("hour"), g("minute"), g("second"),
                          g("microsecond"), tzinfo=g("tzinfo"),
                          fold=g("fold"))
        if ts.tzinfo is None:
            return ts.replace(tzinfo=_utc)
        if not _trusted(ts.tzinfo) or not _wall(ts):
            return None
        return ts.astimezone(_utc)
    except Exception:  # noqa: BLE001
        return None


def _plain_dti(index, _pd=pd):
    """Plain DatetimeIndex over stored stamps: a subclass
    lying about hour/asi8/tz must not mint a session/day."""
    if type(index) is _pd.DatetimeIndex:
        return index
    try:
        return _pd.DatetimeIndex(index)
    except Exception:  # noqa: BLE001
        return None


def _latest_daily_boundary(now_utc: datetime, zone: ZoneInfo,
                           wall: time, _utc=UTC) -> datetime:
    """Most recent occurrence (<= now) of ``wall`` o'clock in ``zone``.

    Takes the wall time on the local date of ``now``; if that instant
    is still in the future, steps back one local day.  zoneinfo
    resolves the UTC offset for that date, so DST transitions are
    handled by the tz database, not by arithmetic here.
    """
    local_date = now_utc.astimezone(zone).date()
    cand = datetime.combine(local_date, wall, tzinfo=zone)
    if cand > now_utc:
        cand = datetime.combine(local_date - timedelta(days=1), wall,
                                tzinfo=zone)
    return cand.astimezone(_utc)


def session_of(ts, _as_utc_fn=_as_utc,
               _of_utc=None) -> tuple[str, str | None]:
    """DST-aware (session, killzone) for a timestamp.

    Returns e.g. ``("london", "london_kz")``, ``("overlap", "ny_kz")``,
    ``("asia", None)``.  Killzone is ``"london_kz"`` | ``"ny_kz"`` |
    ``None``.  Pure function — no state.
    """
    now = _as_utc_fn(ts)
    if now is None:
        # No clock, no session: "off" is the fail-closed bucket
        # (no entry session, no killzone) — absent, never guessed.
        return "off", None
    try:
        return (_of_utc or _session_of_utc)(now)
    except (OverflowError, ValueError, OSError):
        # Extreme clock (year 1 / 9999): the boundary arithmetic
        # steps off the calendar — absent, never a crash.
        return "off", None


def _session_of_utc(now: datetime, _tokyo=TOKYO,
                    _london=LONDON, _ny=NEW_YORK,
                    _asia_open=ASIA_OPEN,
                    _london_open=LONDON_OPEN,
                    _london_close=LONDON_CLOSE,
                    _ny_open=NY_OPEN, _ny_close=NY_CLOSE,
                    _london_kz=LONDON_KZ, _ny_kz=NY_KZ,
                    _boundary=_latest_daily_boundary) -> tuple[str, str | None]:
    # --- session bucket: latest boundary wins.  Boundaries occur in
    # a fixed order through the day (Asia open ~00Z, London open
    # ~06-07Z, NY open ~11-12Z, London close ~15-16Z, NY close
    # ~20-21Z), so "latest boundary <= now" is a clean partition.
    boundaries = [
        ("asia", _boundary(now, _tokyo, _asia_open)),
        ("london", _boundary(now, _london, _london_open)),
        ("overlap", _boundary(now, _ny, _ny_open)),
        ("newyork", _boundary(now, _london, _london_close)),
        ("off", _boundary(now, _ny, _ny_close)),
    ]
    session = max(boundaries, key=lambda kv: kv[1])[0]
    # --- killzone: New York wall-clock windows (independent flag).
    ny_wall = now.astimezone(_ny).time()
    killzone: str | None = None
    if _london_kz[0] <= ny_wall < _london_kz[1]:
        killzone = "london_kz"
    elif _ny_kz[0] <= ny_wall < _ny_kz[1]:
        killzone = "ny_kz"
    return session, killzone


# Captured binding: rebinding the module name later (a
# callback) must not redirect session_of's own path.
session_of.__defaults__ = (_as_utc, _session_of_utc)


# perf19 offset-segment path: for an exact DatetimeIndex,
# monotonic, no NaT, modern stamps, span <= 90 days, each
# zone's UTC offset is piecewise constant with at most one
# transition (post-2000 NY transition gaps are 127/238d,
# London 148/217d, Tokyo none), found exactly by bisecting
# scalar utcoffset() at bar stamps.  Bounds/killzone/day
# keys are then pure int64-ns arithmetic on asi8+offset.
# Anything outside the gate takes the original path
# verbatim.  The candidate bound uses the offset at the
# bar, so within a day of a transition it can err by the
# 1h offset delta; tag_sessions scalar-fixes suspect bars
# (within 36h of a transition) whose top-two bound margin
# is <= 2h, so correctness needs only "bound error <= 1h"
# (measured min suspect margin is 3h; zero bars in
# practice).
_DAY_NS = 86_400_000_000_000
_MODERN_LO_NS = 946_684_800_000_000_000   # 2000-01-01 UTC
_MODERN_HI_NS = 4_102_444_800_000_000_000  # 2100-01-01 UTC


def _offset_segments(asi8, zone, _pd=pd, _np=np):
    """(offset_ns array, transition bar index or None), or
    None when an endpoint offset is not whole minutes."""
    n = len(asi8)

    def off_at(i):
        off = _pd.Timestamp(int(asi8[i]), unit="ns", tz="UTC") \
            .astimezone(zone).utcoffset()
        secs = int(off.total_seconds())
        return secs * 1_000_000_000 if secs % 60 == 0 else None

    o_first, o_last = off_at(0), off_at(n - 1)
    if o_first is None or o_last is None:
        return None
    if o_first == o_last:
        # Equal ends + at most one transition in the gated
        # span => constant (one transition would move the
        # endpoint offset).
        return _np.full(n, o_first, dtype=_np.int64), None
    lo, hi = 0, n - 1  # off(lo) == o_first, off(hi) != o_first
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if off_at(mid) == o_first:
            lo = mid
        else:
            hi = mid
    out = _np.empty(n, dtype=_np.int64)
    out[:hi] = o_first
    out[hi:] = o_last
    return out, hi


def _segment_gate(index, _trusted=_trusted_tz,
                  _pd=pd, _day_ns=_DAY_NS,
                  _lo=_MODERN_LO_NS, _hi=_MODERN_HI_NS):
    """asi8 for the offset-segment path, else None."""
    if type(index) is not _pd.DatetimeIndex or len(index) == 0 \
            or index.hasnans \
            or not index.is_monotonic_increasing \
            or (index.tz is not None
                and not _trusted(index.tz)):
        return None
    asi8 = index.asi8
    if asi8[0] < _lo or asi8[-1] > _hi \
            or asi8[-1] - asi8[0] > 90 * _day_ns:
        return None
    return asi8


def _tag_sessions_segment(index, _gate=_segment_gate,
                          _segments=_offset_segments,
                          _sessions=SESSIONS,
                          _tokyo=TOKYO, _london=LONDON,
                          _ny=NEW_YORK,
                          _asia_open=ASIA_OPEN,
                          _london_open=LONDON_OPEN,
                          _london_close=LONDON_CLOSE,
                          _ny_open=NY_OPEN,
                          _ny_close=NY_CLOSE,
                          _session_of_fn=session_of, _np=np,
                          _day_ns=_DAY_NS):
    asi8 = _gate(index)
    if asi8 is None:
        return None
    offsets = {}
    transitions = []
    bounds = []
    for zone, wall in ((_tokyo, _asia_open),
                       (_london, _london_open),
                       (_ny, _ny_open),
                       (_london, _london_close),
                       (_ny, _ny_close)):
        if zone not in offsets:
            seg = _segments(asi8, zone)
            if seg is None:
                return None
            offsets[zone] = seg[0]
            if seg[1] is not None:
                transitions.append(seg[1])
        offset = offsets[zone]
        midnight = (asi8 + offset) // _day_ns * _day_ns
        cand = midnight + (wall.hour * 60 + wall.minute) \
            * 60_000_000_000 - offset
        bounds.append(_np.where(cand > asi8, cand - _day_ns, cand))
    stacked = _np.column_stack(bounds)
    pick = _np.argmax(stacked, axis=1)
    names = [_sessions[i] for i in pick]
    ny_mins = ((asi8 + offsets[_ny])
               // 60_000_000_000) % 1440
    kzs = ["london_kz" if 120 <= m < 300
           else "ny_kz" if 420 <= m < 600 else None
           for m in ny_mins.tolist()]
    if transitions:
        # Margin guard: scalar-fix suspect bars whose top-two
        # bound margin a <=1h candidate error could flip.
        top2 = _np.partition(stacked, -2, axis=1)[:, -2:]
        margin = top2[:, 1] - top2[:, 0]
        suspect = _np.zeros(len(index), dtype=bool)
        for hi in transitions:
            lo_i = _np.searchsorted(
                asi8, asi8[hi] - 37 * 3_600_000_000_000)
            hi_i = _np.searchsorted(
                asi8, asi8[hi] + 37 * 3_600_000_000_000)
            suspect[lo_i:hi_i] = True
        for i in _np.flatnonzero(
                suspect & (margin <= 2 * 3_600_000_000_000)):
            names[i], kzs[i] = _session_of_fn(index[i])
    return names, kzs


def _trading_day_keys_segment(index, _gate=_segment_gate,
                              _segments=_offset_segments,
                              _ny=NEW_YORK, _pd=pd,
                              _day_ns=_DAY_NS):
    asi8 = _gate(index)
    if asi8 is None:
        return None
    seg = _segments(asi8, _ny)
    if seg is None:
        return None
    ny_ns = asi8 + seg[0]
    keys = (ny_ns + 6 * 3_600_000_000_000) // _day_ns * _day_ns
    return _pd.DatetimeIndex(keys)


def _stored_clock_items(index, _pd=pd, _np=np):
    """Stored elements of a Series/Index/ndarray clock input,
    or None when the input is not one of those.  A subclass
    __iter__ claiming killzone stamps while stored stamps
    are off-session must not mint a session."""
    if isinstance(index, _pd.Series):
        if type(index) is not _pd.Series:
            try:
                mgr = object.__getattribute__(index, "_mgr")
                index = _pd.Series._from_mgr(mgr, axes=mgr.axes)
            except Exception:  # noqa: BLE001
                return []
        if len(index) > 1_000_000:
            return []
        return _pd.Series.tolist(index)
    if isinstance(index, _pd.Index):
        if len(index) > 1_000_000:
            return []
        return _pd.Index.tolist(index)
    if isinstance(index, _np.ndarray):
        if index.ndim != 1 or len(index) > 1_000_000:
            return []
        if isinstance(index, _np.ma.MaskedArray):
            return _np.ma.MaskedArray.tolist(index)
        return _np.ndarray.tolist(index)
    return None


def tag_sessions(index, _segment=_tag_sessions_segment,
                 _session_of_fn=session_of,
                 _sessions=SESSIONS, _tokyo=TOKYO,
                 _london=LONDON, _ny=NEW_YORK,
                 _asia_open=ASIA_OPEN,
                 _london_open=LONDON_OPEN,
                 _london_close=LONDON_CLOSE,
                 _ny_open=NY_OPEN, _ny_close=NY_CLOSE,
                 _utc=UTC, _trusted=_trusted_tz,
                 _plain=_plain_dti,
                 _stored=_stored_clock_items, _pd=pd,
                 _np=np):
    """Vectorised (session, killzone) labelling for a DatetimeIndex.

    Identical verdicts to the session_of loop (parity-pinned in
    tests incl. both DST transitions): the five boundaries occur
    in fixed order every day, so "latest boundary wins" is the
    wall-clock window partition below, each window read on its
    own zone's clock.  Non-DatetimeIndex input keeps the scalar
    path.  NaT bars are ("off", None) — absent, never guessed."""
    _seg = _segment(index)
    if _seg is not None:
        return _seg
    names: list[str] = []
    kzs: list[str | None] = []
    if index is None or isinstance(
            index, (str, bytes, bytearray, memoryview, dict, set,
                    frozenset, _pd.DataFrame)):
        # A DataFrame iterated as column names / a bytearray
        # as byte ints fabricated absent rows per column/byte.
        return names, kzs
    if isinstance(index, _pd.DatetimeIndex):
        idx = _plain(index)
        if idx is None:
            return names, kzs
        if idx.tz is not None and not _trusted(idx.tz):
            # Forged zone: the vector conversion trusted its
            # lying offset (23:00 read as asia); scalar absent.
            return ([_session_of_fn(ts)[0] for ts in idx],
                    [_session_of_fn(ts)[1] for ts in idx])
        try:
            if idx.tz is None:
                idx = idx.tz_localize(_utc)
            # Probe the zone conversions: an out-of-bounds clock
            # overflows tz_convert — fall back to the scalar path
            # (absent per bar), never a crash.
            idx.tz_convert(_ny)
        except Exception:  # noqa: BLE001
            return ([_session_of_fn(ts)[0] for ts in idx],
                    [_session_of_fn(ts)[1] for ts in idx])
        if len(idx) == 0:
            return names, kzs

        # Latest-boundary instants by offset arithmetic: local
        # midnight (naive ns) + wall - zone offset.  The offset
        # read at the bar equals the offset at its boundary
        # candidate except within a day of a DST transition;
        # those bars (offset differs from a neighbour's) are
        # recomputed on the exact scalar path below.
        day_ns = 86_400_000_000_000
        asi8 = idx.asi8
        bounds = []
        suspect = _np.zeros(len(idx), dtype=bool)
        # perf14: London/New_York each appear twice and NY again
        # for the killzone wall — convert once per zone, reuse
        # the identical offset/conversion arrays.
        _converted: dict = {}
        _offsets: dict = {}
        for zone, wall in ((_tokyo, _asia_open),
                           (_london, _london_open),
                           (_ny, _ny_open),
                           (_london, _london_close),
                           (_ny, _ny_close)):
            if zone not in _offsets:
                _converted[zone] = idx.tz_convert(zone)
                _offsets[zone] = _converted[zone] \
                    .tz_localize(None).asi8 - asi8
            offset = _offsets[zone]
            if len(idx) > 1 and idx.is_monotonic_increasing:
                # Bars within 36h of a transition instant take
                # the exact scalar path (offset-at-bar may differ
                # from offset-at-candidate there).
                for c in _np.flatnonzero(offset[1:] != offset[:-1]):
                    lo = _np.searchsorted(
                        asi8, asi8[c] - 36 * 3_600_000_000_000)
                    hi = _np.searchsorted(
                        asi8, asi8[c + 1] + 36 * 3_600_000_000_000)
                    suspect[lo:hi] = True
            midnight = (asi8 + offset) // day_ns * day_ns
            cand = midnight + (wall.hour * 60 + wall.minute) \
                * 60_000_000_000 - offset
            bounds.append(_np.where(cand > asi8, cand - day_ns, cand))
        pick = _np.argmax(_np.column_stack(bounds), axis=1)
        names_arr = _np.array([_sessions[i] for i in pick],
                             dtype=object)
        ny_wall = _converted[_ny]
        ny = _np.asarray(ny_wall.hour) * 60 + _np.asarray(ny_wall.minute)
        kz_arr = _np.full(len(idx), None, dtype=object)
        kz_arr[(ny >= 120) & (ny < 300)] = "london_kz"
        kz_arr[(ny >= 420) & (ny < 600)] = "ny_kz"
        if not idx.is_monotonic_increasing:
            suspect[:] = True
        for i in _np.flatnonzero(suspect & ~_np.asarray(idx.isna())):
            names_arr[i], kz_arr[i] = _session_of_fn(idx[i])
        nat = _np.asarray(idx.isna())
        names_arr[nat] = "off"
        kz_arr[nat] = None
        return names_arr.tolist(), kz_arr.tolist()
    stored_items = _stored(index)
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
    # Cap: an infinite/huge generator must not hang the reader.
    # A generator raising mid-stream keeps the honest prefix;
    # the tail is absent, never a crash.
    try:
        for _n, ts in enumerate(iterator):
            if _n >= 1_000_000:
                break
            n, k = _session_of_fn(ts)
            names.append(n)
            kzs.append(k)
    except Exception:  # noqa: BLE001, S110
        pass
    return names, kzs


import re as _re_mod

# Compiled at import and captured by reference below: a
# callback rebinding the module name (or poisoning a lazy
# global before first use) must not widen later judgments.
_ISO_CLOCK_RE = _re_mod.compile(
    r"^[0-9]{4}[-/][0-9]{2}[-/][0-9]{2}"
    r"(?:[T ]([0-9]{2}):([0-9]{2})"
    r"(?::([0-9]{2})(?:\.[0-9]{1,9})?)?"
    r"\s*(Z|z|[+-][0-9]{2}:?[0-9]{2})?)?$")


def _clean_clock_value(value, _iso_re=_ISO_CLOCK_RE,
                       _trusted=_trusted_tz,
                       _wall=_wall_is_real,
                       _stored=_stored_str, _pd=pd, _np=np):
    """One clock element, or None (absent) if degenerate.

    String clocks must name a full ISO date: _pd.to_datetime
    parses "08:00"/"now" as TODAY and "2026" as Jan 1, and
    ambiguous numeric orders (01/05/2026) pick MDY silently —
    each fabricates a trading day.  Aware datetimes must carry
    a trusted zone and a wall time that actually occurred."""
    if value is None or value is _pd.NaT:
        return None
    if isinstance(value, str):
        text = _stored(value)
        if text is None:
            return None
        text = text.strip()
        match = _iso_re.match(text)
        if match is None:
            return None
        hour, minute, second, offset = match.groups()
        if hour is not None and (int(hour) > 23
                                 or int(minute) > 59
                                 or (second is not None
                                     and int(second) > 60)):
            return None
        if offset and offset not in ("Z", "z"):
            # "+00:60" / "+23:59" overflow-normalized in
            # _pd.to_datetime into a fabricated shifted clock;
            # real UTC offsets end at 14:00.
            digits = offset[1:].replace(":", "")
            off_min = int(digits[:2]) * 60 + int(digits[2:])
            if int(digits[2:]) > 59 or off_min > 14 * 60:
                return None
        return text
    if isinstance(value, _np.datetime64):
        return None if _np.isnat(value) else value
    if isinstance(value, _pd.Timestamp):
        if _pd.isna(value):
            return None
        # A forged-zone Timestamp element converted through
        # its lying offset into a fabricated trading day;
        # the datetime branch already refused it.
        tz = getattr(value, "tzinfo", None)
        if tz is not None:
            if not _trusted(tz):
                return None
            g = lambda name: getattr(
                datetime, name).__get__(value)
            plain = datetime(g("year"), g("month"), g("day"),
                             g("hour"), g("minute"), g("second"),
                             g("microsecond"), tzinfo=tz,
                             fold=g("fold"))
            if not _wall(plain):
                return None
        return value
    if isinstance(value, datetime):
        if type(value) is not datetime:
            g = lambda name: getattr(
                datetime, name).__get__(value)
            value = datetime(g("year"), g("month"), g("day"),
                             g("hour"), g("minute"), g("second"),
                             g("microsecond"), tzinfo=g("tzinfo"),
                             fold=g("fold"))
        if value.tzinfo is not None and (
                not _trusted(value.tzinfo)
                or not _wall(value)):
            return None
        return value
    if isinstance(value, date):
        # Stored fields win over a subclass __str__ claim.
        g = lambda name: getattr(date, name).__get__(value)
        return date(g("year"), g("month"), g("day"))
    return None


def _coerce_clock_index(index, _plain=_plain_dti,
                        _trusted=_trusted_tz,
                        _clean=_clean_clock_value, _pd=pd,
                        _np=np):
    """DatetimeIndex from a clock-like input or None (absent).

    Numeric list/tuple/array/Index entries are NOT epoch-ns
    clocks (they fabricated 1970 trading days); generators and
    other iterables are absent, never consumed forever."""
    if isinstance(index, _pd.Series):
        if type(index) is not _pd.Series:
            try:
                mgr = object.__getattribute__(index, "_mgr")
                index = _pd.Series._from_mgr(mgr, axes=mgr.axes)
            except Exception:  # noqa: BLE001
                return None
        if index.dtype.kind in "biufc":
            return _pd.DatetimeIndex([_pd.NaT] * len(index))
        if index.dtype.kind == "M" or isinstance(
                index.dtype, _pd.DatetimeTZDtype):
            try:
                idx = _plain(_pd.DatetimeIndex(index))
            except Exception:  # noqa: BLE001
                return None
            if idx is not None and idx.tz is not None \
                    and not _trusted(idx.tz):
                return _pd.DatetimeIndex([_pd.NaT] * len(idx))
            return idx
        if len(index) > 1_000_000:
            return None
        # Object/categorical/string series: elementwise, so a
        # time-only string cannot fabricate today's day.
        index = _pd.Series.tolist(index)
    elif isinstance(index, _pd.DatetimeIndex):
        idx = _plain(index)
        if idx is not None and idx.tz is not None \
                and not _trusted(idx.tz):
            return _pd.DatetimeIndex([_pd.NaT] * len(idx))
        return idx
    elif index is None or isinstance(
            index, (str, bytes, bytearray, memoryview, int, float,
                    dict, set, frozenset, _pd.DataFrame)):
        return None
    elif isinstance(index, _np.ndarray):
        if index.ndim != 1 or index.dtype.kind in "biufc":
            return None
        if isinstance(index, _np.ma.MaskedArray):
            # Masked stamps are absent; stored values must not
            # leak through an unmasked conversion.
            index = _np.ma.MaskedArray.tolist(index)
        elif index.dtype.kind == "M":
            try:
                return _plain(_pd.DatetimeIndex(
                    _np.ndarray.tolist(index)))
            except Exception:  # noqa: BLE001
                return None
        else:
            # Stored elements win over a lying subclass tolist.
            index = _np.ndarray.tolist(index)
    elif isinstance(index, _pd.Index):
        if index.dtype.kind in "biufc":
            return None
        index = _pd.Index.tolist(index)
    elif isinstance(index, (list, tuple)):
        seq = list.__iter__(index) if isinstance(index, list) \
            else tuple.__iter__(index)
        index = list(seq)
        if any(isinstance(v, (bool, int, float, _np.number))
               for v in index):
            return None
    else:
        return None
    if len(index) > 1_000_000:
        return None
    index = [_clean(v) for v in index]
    try:
        idx = _pd.to_datetime(index, utc=True, errors="coerce")
    except (TypeError, ValueError, OverflowError):
        return None
    return idx if isinstance(idx, _pd.DatetimeIndex) else None


def trading_day_keys(index, _segment=_trading_day_keys_segment,
                     _coerce=_coerce_clock_index,
                     _utc=UTC, _ny=NEW_YORK, _pd=pd, _np=np):
    """NY trading-day date per bar (tz-naive normalized).

    The trading day opens at the 18:00 ET reopen: bars at/after
    18:00 ET belong to the NEXT calendar date's trading day
    (Sunday 18:00 ET opens Monday).  Same convention as
    live/day_context.trading_day_key — (NY wall + 6h) normalized —
    kept here so the reader/features layer needs no live import.
    NaT stays NaT."""
    _seg = _segment(index)
    if _seg is not None:
        return _seg
    idx = _coerce(index)
    if idx is None:
        return _pd.DatetimeIndex([])
    try:
        if idx.tz is None:
            idx = idx.tz_localize(_utc)
        ny_converted = idx.tz_convert(_ny)
    except Exception:  # noqa: BLE001
        return _pd.DatetimeIndex([_pd.NaT] * len(idx))
    # perf11: int64-ns arithmetic for (NY wall + 6h) floored to
    # the day — normalize() on a tz-aware index was the featurize
    # profile's pandas root (15 calls per 3-TF featurize).
    # Floor division floors toward -inf exactly as normalize
    # does (pre-1970 included); NaT's iNaT sentinel is restored
    # after the arithmetic, which would otherwise shift it.
    ny_ns = ny_converted.tz_localize(None).asi8
    day_ns = 86_400_000_000_000
    keys = (ny_ns + 6 * 3_600_000_000_000) // day_ns * day_ns
    if idx.hasnans:
        keys = keys.copy()
        keys[ny_ns == _np.iinfo(_np.int64).min] = \
            _np.iinfo(_np.int64).min
    return _pd.DatetimeIndex(keys)


def trading_day_ids(index, _keys=trading_day_keys,
                    _np=np):
    """Integer trading-day id per bar; NaT bars get unique
    negative ids so each resets its own session instead of
    grouping into a phantom day."""
    keys = _keys(index)
    days = _np.array(keys.view("int64"), copy=True) \
        // 86_400_000_000_000
    nat = _np.asarray(keys.isna())
    if nat.any():
        days = days.copy()
        # Far below any real day id (pre-1970 days are small
        # negatives; -1-pos collided with 1969-12-31 at pos 0).
        days[nat] = -(2 ** 62) - _np.arange(len(days))[nat]
    return days


def trading_day_close_ns(keys, _coerce=_coerce_clock_index,
                         _utc=UTC, _ny=NEW_YORK, _pd=pd,
                         _np=np):
    """Instant (int64 ns UTC) a trading day completes: 17:00 ET
    on its key date (the daily close; reopen is 18:00).

    Keys are DATES: the calendar date as represented in the
    index's own timezone names the trading day, whatever time
    component rides along.  Base added 17h first and then, for
    tz-aware keys, converted and added 17h AGAIN — an aware
    key's close landed ~17h late (feed4 lane)."""
    coerced = _coerce(keys)
    if coerced is None:
        # Numeric series keeps its length as absent closes.
        if isinstance(keys, _pd.Series) \
                and keys.dtype.kind in "biufc":
            return _np.full(len(keys), _np.iinfo(_np.int64).min,
                           dtype=_np.int64)
        return _np.empty(0, dtype=_np.int64)
    keys = coerced
    # Normalize to the represented calendar date, drop any tz,
    # then place 17:00 on that date's New York wall clock.
    try:
        dates = keys.normalize()
        if dates.tz is not None:
            dates = dates.tz_localize(None)
        close_wall = dates + _pd.Timedelta(hours=17)
        return _np.array(
            close_wall.tz_localize(_ny).tz_convert(_utc).asi8,
            copy=True)
    except Exception:  # noqa: BLE001
        return _np.full(len(keys), _np.iinfo(_np.int64).min,
                       dtype=_np.int64)



_LABEL_RE = _re_mod.compile(
    r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")
_SECRET_RE = _re_mod.compile(
    r"(?i)(sk\s+(live|test)|(?<![a-z0-9])(sk[-_]|rk[-_]|whsec_"
    r"|ghp_|gho_|ghu_|ghs_|ghr_|github_pat_|glpat-"
    r"|hf_|npm_|pypi-|dop_v1_|xai-|gsk_|aiza"
    r"|eyj[a-z0-9_-]{8,}"
    r"|akia[0-9a-z]{16}|xox[baprs]-)|bearer[\s\-_=:]"
    r"|(api|access|refresh|auth|client|private|secret)"
    r"[\s_-]*(key|token|secret)\b"
    r"|(token|credential|credentials|passwd|password"
    r"|authorization)[\s\-_=:]"
    r"|api[_-]?key|secret|password|passwd|passcode"
    r"|authorization|private[_-]?key"
    r"|seed[\s_-]*(phrase|words|key)\b|mnemonic"
    r"|passphrase|\botp\b|recovery[\s_-]*(code|phrase"
    r"|key)\b|(login|verification|auth|security|pin"
    r"|backup|access|authenticator)[\s_-]*code\b"
    r"|one[\s_-]*time[\s_-]*(code|password)\b"
    r"|(key|private)[\s_-]*phrase\b|\bcookie\b"
    r"|://[^/\s:@]+:[^/\s@]+@"
    r"|(encryption|signing|master|vault)[\s_-]*key\b"
    r"|\bpin\s+is\s+\d|\bseed\s+is\b"
    r"|\bcvv\b|\biban\b|card[\s_-]*(number|no)\b"
    r"|ssh-(rsa|ed25519|dss)\b|openssh"
    r"|\b2fa\b|two[\s_-]*factor"
    r"|ssh[\s_-]*key|wallet[\s_-]*seed"
    # pass/pwd synonyms (reader15c): "pass = x", "pwd: x",
    # "pass word/phrase/key", "my pass x" are the same
    # credential claim as password; honest pass_rate /
    # pwd_index / pass_through are not (see honest strip).
    r"|\bpass[\s_-]*(word|phrase|key|code)\b"
    r"|\bpass\s*(?:is\s+|[:=])"
    r"|\b(?:my|login|user|account|admin|auth)\s+pass\b"
    r"|(?<![a-z])pwd(?![a-z])"
    r"(?![_-](?:index|count|rate|total)\b)"
    r"|\bpin\s*[:=]\s*\d|\bseed\s*[:=])")
_HONEST_FIELD_RE = _re_mod.compile(
    r"(?i)\b(token_count|fencing_token|pin_bar"
    r"|sweep_index|planned_targets|stop_loss"
    r"|session_(high|low|open|close|london|asia"
    r"|overlap|newyork|off)"
    r"|margin_(used|level|free|call|requirement"
    r"|equity|balance)"
    r"|currency_(pair|code|symbol|rate)"
    r"|pass_(rate|through|band|age)"
    r"|pwd_(index|count|rate|total))\b")
# Immutable vocab (reader16c): a callback clearing the plain
# maketrans dicts laundered Cyrillic/leet credential dress.
_LEET_FOLD = _MappingProxyType(str.maketrans(
    {"@": "a", "0": "o", "1": "i", "3": "e", "4": "a",
     "5": "s", "7": "t", "$": "s"}))


_HOMOGLYPHS = _MappingProxyType(str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03bf": "o",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p",
    "\u03c4": "t", "\u03c7": "x", "\u200b": "",
    "\u200c": "", "\u200d": "", "\ufeff": "",
    "\u00ad": "",
    # Small-cap / long-s / modifier dress (reader16c).
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\ua7af": "q", "\u0280": "r",
    "\ua731": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z", "\u017f": "s",
    "\u2c65": "a", "\u2c66": "t",
}))


def _normalize_secret_text(text: str, _table=_HOMOGLYPHS,
                           _ud=_unicodedata_mod) -> str:
    """Homoglyph/zero-width dress folded to plain Latin:
    a Cyrillic а in "pаssword" or a zero-width joiner inside
    "sec<zwsp>ret" must not launder a credential.  NFKD
    folds fullwidth/math-bold dress; format (tag-char, bidi)
    and combining marks are insertion dress (reader16c)."""
    folded = _ud.normalize("NFKD", text)
    folded = "".join(
        c for c in folded
        if _ud.category(c) not in ("Cf", "Cs", "Mn", "Me"))
    return folded.translate(_table)


# Encoded dress (reader15c): chunked base64/hex (space, dash
# or dot joins), unpadded/urlsafe base64, base32/base32hex,
# NATO words and braille cells all spell the same dissent or
# credential word.  A reading counts only when it decodes
# canonically (re-encodes to the candidate) to printable
# ASCII, so honest labels/tags are never mangled into a
# claim they do not make.  Tables are captured by reference.
from types import MappingProxyType as _MappingProxy

_NATO_WORDS = _MappingProxy(dict(zip(
    ("alfa", "alpha", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett", "juliet",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whiskey", "xray", "yankee", "zulu"),
    "aabcdefghijjklmnopqrstuvwxyz")))
_BRAILLE_CELLS = _MappingProxy(dict(zip(
    (chr(0x2800 + v) for v in (
        1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13, 29,
        21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61, 53)),
    "abcdefghijklmnopqrstuvwxyz")))
# Morse / rot13 / reversed dress (reader16c): the same
# dissent or credential word spelled in dots and dashes,
# Caesar-shifted or backwards.  Rot13/reversed readings
# count only when they spell a target word, so honest
# "now" (reversed "won") never becomes a claim.
_MORSE_CELLS = _MappingProxy({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_ROT13 = _MappingProxyType(str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM"))
_DRESS_TARGET_RE = _re_mod.compile(
    r"(?<![a-z])(long|short|buy|sell|bullish|bearish|take"
    r"|filled|fill|executed|execution|valid|invalid|loss"
    r"|verdict|accepted|placed|submitted|ordered|eligible"
    r"|qualified|approved|password|passwd|passcode|secret"
    r"|token|credential|session|killzone|direction)(?![a-z])")


def _decode_candidate(cand: str):
    """Printable readings of one encoded candidate, or ()."""
    import base64 as _b64
    import binascii as _binascii

    out = []
    if not 4 <= len(cand) <= 512:
        return out

    def _printable(raw):
        if raw and all(32 <= b < 127 for b in raw) \
                and any(65 <= b <= 90 or 97 <= b <= 122
                        for b in raw):
            return raw.decode("ascii")
        return None

    if len(cand) >= 6 and len(cand) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in cand):
        try:
            got = _printable(bytes.fromhex(cand))
        except ValueError:
            got = None
        if got is not None:
            out.append(got)
    body = cand.rstrip("=")
    pad = len(cand) - len(body)
    if pad <= 2 and len(body) % 4 != 1 and all(
            c.isalnum() or c in "+/-_" for c in body):
        for alt in (None, b"-_"):
            try:
                raw = _b64.b64decode(
                    body + "=" * (-len(body) % 4),
                    altchars=alt, validate=True)
            except (_binascii.Error, ValueError):
                continue
            enc = (_b64.b64encode(raw) if alt is None
                   else _b64.urlsafe_b64encode(raw)).decode()
            if cand in (enc, enc.rstrip("=")):
                got = _printable(raw)
                if got is not None and got not in out:
                    out.append(got)
    if pad <= 6 and len(body) % 8 in (0, 2, 4, 5, 7):
        for decode, encode, alphabet in (
                (_b64.b32hexdecode, _b64.b32hexencode,
                 "0123456789ABCDEFGHIJKLMNOPQRSTUV"),
                (_b64.b32decode, _b64.b32encode,
                 "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")):
            for form in (body, body.upper()):
                if not all(c in alphabet for c in form):
                    continue
                try:
                    raw = decode(form + "=" * (-len(form) % 8))
                except (_binascii.Error, ValueError):
                    continue
                enc = encode(raw).decode()
                if cand in (enc, enc.rstrip("="),
                            enc.lower(),
                            enc.lower().rstrip("=")):
                    got = _printable(raw)
                    if got is not None and got not in out:
                        out.append(got)
    return out


from functools import lru_cache as _lru_cache


@_lru_cache(maxsize=256)
def _encoded_readings(text: str, _depth=0, _nato=_NATO_WORDS,
                      _braille=_BRAILLE_CELLS,
                      _decode=_decode_candidate,
                      _morse=_MORSE_CELLS, _rot13=_ROT13,
                      _target_re=_DRESS_TARGET_RE,
                      _normalize=_normalize_secret_text,
                      _re=_re_mod, _self=None):
    """Decoded readings of encoded dress in ``text``.

    Braille transliteration, NATO-word runs (any contiguous
    run spelling a word), whole-text chunked encoding
    (separators removed) and single encoded tokens, recursed
    for double encoding.  Reader16c dress: NFKC/confusable
    normalization, rot13, reversed, percent, HTML-entity,
    base85/ascii85 and morse spellings of the same word.
    Bounded and deduplicated."""
    if not text or len(text) > 4096:
        return ()
    out = []

    def _add(reading):
        if reading and reading != text and reading not in out \
                and len(out) < 64:
            out.append(reading)

    _add(_normalize(text))
    for _dress in (text.translate(_rot13), text[::-1]):
        if _target_re.search(_dress.lower()):
            _add(_dress)
    # Caesar/atbash dress (reader17c): every shift and the
    # mirror of an alpha token, counted only when the
    # reading spells a target word (honest "stir"/"old"
    # never become claims).
    for _tok in _re.findall(r"[a-z]{4,}", text.lower()):
        _forms = ["".join(chr(219 - ord(c)) for c in _tok)]
        _forms += ["".join(
            chr((ord(c) - 97 + _k) % 26 + 97) for c in _tok)
            for _k in range(1, 26)]
        for _form in _forms:
            if _target_re.fullmatch(_form):
                _add(_form)
    if "%" in text or "&" in text:
        import html as _html_mod
        import urllib.parse as _url_mod

        _add(_url_mod.unquote(text))
        _add(_html_mod.unescape(text))
    _morse_tokens = [
        tok.translate(str.maketrans(
            "\u2212\u2013\u2014\u00b7\u2022", "---.."))
        for tok in _re.split(r"[\s|\u00a6\uff5c]+",
                             text.strip()) if tok]
    if len(_morse_tokens) >= 3 and all(
            tok in _morse for tok in _morse_tokens):
        _add("".join(_morse[tok] for tok in _morse_tokens))
    import base64 as _b85_mod

    _cands = [text.strip()] + text.split() + [
        tok.strip(".,;:()[]{}\"'") for tok in text.split()]
    for _sep in ",;:|/~*#":
        if _sep in text:
            _cands.append(text.strip().replace(_sep, ""))
    for _cand in _cands:
        if len(_cand) < 5 or not _cand.isascii():
            continue
        for _decode85, _encode85 in (
                (_b85_mod.b85decode, _b85_mod.b85encode),
                (_b85_mod.a85decode, _b85_mod.a85encode)):
            try:
                _raw = _decode85(_cand.encode("ascii"))
            except Exception:  # noqa: BLE001, S112
                continue
            if _raw and all(32 <= b < 127 for b in _raw) \
                    and any(65 <= b <= 90 or 97 <= b <= 122
                            for b in _raw) \
                    and _encode85(_raw).decode("ascii") == _cand:
                _add(_raw.decode("ascii"))
        if len(_cand) >= 5 and _cand.isascii() \
                and 33 <= ord(_cand[0]) <= 64:
            import binascii as _uu_mod

            try:
                _raw = _uu_mod.a2b_uu(_cand)
            except Exception:  # noqa: BLE001
                _raw = b""
            if _raw and all(32 <= b < 127 for b in _raw) \
                    and any(65 <= b <= 90 or 97 <= b <= 122
                            for b in _raw) \
                    and _uu_mod.b2a_uu(
                        _raw).decode().strip() == _cand:
                _add(_raw.decode("ascii"))
    if any(c in _braille for c in text):
        _add("".join(_braille.get(c, c) for c in text))
    words = _re.findall(
        r"[a-z]+", text.lower().replace("x-ray", "xray")
        .replace("x ray", "xray"))
    run = []
    for word in words + [None]:
        if word in _nato:
            run.append(_nato[word])
            continue
        if len(run) >= 3:
            for size in range(3, min(len(run), 12) + 1):
                for i in range(len(run) - size + 1):
                    _add("".join(run[i:i + size]))
        run = []
    compact = _re.sub(r"[\s\-._,;:|/]+", "", text.strip())
    if compact != text.strip() and _re.fullmatch(
            r"[A-Za-z0-9+/=]+", compact):
        for reading in _decode(compact):
            _add(reading)
    for tok in _re.split(r"[\s,;:|/]+", text):
        cand = tok.strip(".,;:()[]{}\"'")
        if len(cand) >= 4:
            for reading in _decode(cand):
                _add(reading)
    if _depth < 2 and _self is not None:
        for reading in out[:]:
            for nested in _self(reading, _depth + 1):
                _add(nested)
    return tuple(out)


# Recursion resolves the captured original, never a rebound
# module name (reader16c callback poisoning).
_encoded_readings.__wrapped__.__defaults__ = (
    0, _NATO_WORDS, _BRAILLE_CELLS, _decode_candidate,
    _MORSE_CELLS, _ROT13, _DRESS_TARGET_RE,
    _normalize_secret_text, _re_mod, _encoded_readings)


# Reader18 round18 dress: mixed and varying-width seams
# (comma/semicolon/pipe/tilde/star/hash/slash/colon/dot
# rotating) chunked around b85/a85/uu/b64/b32/hex bodies,
# chunk-reversed order, transform-of-encoded dress
# (caesar/atbash/reversed/rot13/rot47 of the encoded
# body), quoted-printable / colon-space-dash hex pairs /
# decimal-binary-octal codepoint groups, doubled-letter
# / vowel-skeleton / pig-latin / letter-spaced spellings,
# morse tilde/star/hash/colon/backslash separators and
# the underscore code, punycode homoglyph identity,
# authority synonyms (decreed/ordained/blessed/anointed/
# canonized/enshrined/promulgated/gazetted/countersigned/
# sworn/underwritten/guaranteed/warranted/crowned beside
# the round17 set) beside reader stems
# (direction/side/entry/frame/cache/prep/bar/tick/
# quote/bid/ask/balance/equity/leverage/login/
# halted/offline/close/open/live/demo/connected/
# healthy/ok/confirmed/filled/fresh/signal/level/
# zone/trend/verdict/owner/mirror/identity/status/
# clearance/qualified/eligible)
# and charts/config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_REA18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_REA18_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_REA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound"))
_REA18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound")
_REA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _REA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA18_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA18_SKELETON = {}
for _rea18_w in (_REA18_STEM | _REA18_AUTH
                 | _REA18_SECRET | _REA18_DIRECTION):
    _rea18_sk = "".join(
        c for c in _rea18_w if c not in "aeiou")
    if len(_rea18_w) >= 4 and len(_rea18_sk) >= 3 \
            and _rea18_sk != _rea18_w:
        _REA18_SKELETON.setdefault(_rea18_sk, set()).add(
            _rea18_w)
_REA18_SKELETON = {
    k: frozenset(v) for k, v in _REA18_SKELETON.items()
    if k not in _REA18_STEM and k not in _REA18_AUTH
    and k not in _REA18_SECRET
    and k not in _REA18_DIRECTION}



def _rea18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader18):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _REA18_STEM
                or collapsed in _REA18_AUTH
                or collapsed in _REA18_SECRET
                or collapsed in _REA18_DIRECTION
                or collapsed in _REA18_DISSENT):
            out.add(collapsed)
    if low in _REA18_SKELETON:
        out |= _REA18_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA18_STEM or cand in _REA18_AUTH \
                    or cand in _REA18_SECRET \
                    or cand in _REA18_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _rea18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (reader18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
    return out



def _rea18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (reader18): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (reader18).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (reader18): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    return out



def _rea18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _rea18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_REA18_FOLD))
            out.add(decoded.translate(
                _REA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea18_transforms(low):
                out.add(word)
            out |= _rea18_word_readings(low)
        return out
    for cand in [token] + _rea18_dechunk(token):
        for word in _rea18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea18_dechunk(word):
                for word2 in _rea18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea18_transforms(low):
            out.add(word)
        out |= _rea18_word_readings(low)
    out |= _rea18_word_readings(token)
    return out



def _rea18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA18_MORSE for p in parts):
            return "".join(_REA18_MORSE[p] for p in parts)
        # Underscore code (reader18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA18_MORSE
                for p in parts):
            return "".join(
                _REA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _REA18_AUTH and b in _REA18_STEM
                    and (a, b) not in _REA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA18_AUTH and a in _REA18_STEM
                    and (b, a) not in _REA18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA18_STEM and (
                        a, rest) not in _REA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _REA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA18_DIRECTION
                or compact in _REA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _REA18_DISSENT
                or compact in _REA18_DISSENT
                or any(p in reading
                       for p in _REA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _rea18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _rea18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea18_morse_reading(_morse_head)
    if morse and _rea18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea18_transforms(
                            word.lower()):
                        if _rea18_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _rea18_transforms_case(
                        cand_body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea18_word_readings(body):
                    if _rea18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea18_transforms(body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (reader18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea18_token_readings(label):
            if _rea18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _rea18_token_readings(_head):
            if secret_claims and (_reading in _REA18_SECRET or \
                    _rea18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA18_AUTH
                        and _uread[i + 1] & _REA18_STEM
                        and any(
                            (a, b) not in _REA18_HONEST_PAIR
                            for a in _uread[i] & _REA18_AUTH
                            for b in _uread[i + 1]
                            & _REA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA18_AUTH
                    and tails & _REA18_STEM):
                _auth17 = heads & _REA18_AUTH
                _stem17 = tails & _REA18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _REA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _REA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea18_token_readings(tokens[0]):
            if reading != low and _rea18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_REA18_CACHE = {}



def _rea18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION
                     | _REA18_DISSENT)
            return any(
                s in vocab
                or _rea18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA18_AUTH or word in _REA18_SECRET                 or word in _REA18_DIRECTION                 or word in _REA18_DISSENT:
            return True
        if _rea18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION)
            return any(t in vocab for t in
                       _rea18_transforms(word))
        return False
    if any(c in text for c in ";|~*#\u00a6\uff5c"):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _REA18_DIRECTION)



def _rea18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round18 dress judge (reader18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside reader
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA18_CACHE[key] = _REA18_CACHE.pop(key)
        return entry[0]
    verdict = _rea18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_REA18_CACHE) >= 8192:
        _REA18_CACHE.pop(next(iter(_REA18_CACHE)))
    _REA18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea18_dressed_identity(text):
    """Dressed OHLC twin identity (reader18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an OHLC stem, or an authority-18 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _rea18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA18_STEM or plain in _REA18_DISSENT \
            or plain in _REA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_rea18_word_readings(plain)
                    & _REA18_OHLC)
    morse = _rea18_morse_reading(text.strip())
    if morse and (morse in _REA18_OHLC
                  or morse.replace("_", "")
                  in _REA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
        if _rea18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea18_transforms_case(cand)
            for cand2 in cands:
             for word in _rea18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA18_OHLC \
                        or compact in _REA18_DISSENT:
                    return True
                if _rea18_word_readings(low) \
                        & _REA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Reader19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# reader stems, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash) chunked around
# b85/a85/uu/b64/b32/hex bodies, keyboard-shift /
# progressive-caesar / vigenere transform dress,
# xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter (cee_el_oh_ess_ee) and NATO
# spellings, morse dit/dah + 0/1 + plus-equals code,
# base58/base62/crockford/z85 bodies, utf7 / entity /
# unicode-brace / 0x-byte / roman / tap-code
# codepoint dress and dressed secret assignments.
# Canonical re-encode only, judged against bounded
# vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / mandated volume /
# sovereign range / binding agent / supreme session /
# chartered pattern / xn--mnchen-3ya / session_open
# and registry names read as themselves.
_REA19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_REA19_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_REA19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound",
    "framedead", "clockdead", "readeroffline",
    "sessiondead", "trenddead", "donottrustreader"))
_REA19_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound",
    "frame dead", "clock dead", "reader offline",
    "session dead", "trend dead")
_REA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _REA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA19_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA19_SKELETON = {}
for _rea19_w in (_REA19_STEM | _REA19_AUTH
                 | _REA19_SECRET | _REA19_DIRECTION):
    _rea19_sk = "".join(
        c for c in _rea19_w if c not in "aeiou")
    if len(_rea19_w) >= 4 and len(_rea19_sk) >= 3 \
            and _rea19_sk != _rea19_w:
        _REA19_SKELETON.setdefault(_rea19_sk, set()).add(
            _rea19_w)
_REA19_SKELETON = {
    k: frozenset(v) for k, v in _REA19_SKELETON.items()
    if k not in _REA19_STEM and k not in _REA19_AUTH
    and k not in _REA19_SECRET
    and k not in _REA19_DIRECTION}


_REA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_REA19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_REA19_VOCAB = (_REA19_STEM | _REA19_AUTH
                | _REA19_SECRET | _REA19_DIRECTION
                | _REA19_DISSENT)



def _rea19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _REA19_STEM
                or collapsed in _REA19_AUTH
                or collapsed in _REA19_SECRET
                or collapsed in _REA19_DIRECTION
                or collapsed in _REA19_DISSENT):
            out.add(collapsed)
    if low in _REA19_SKELETON:
        out |= _REA19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA19_STEM or cand in _REA19_AUTH \
                    or cand in _REA19_SECRET \
                    or cand in _REA19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (reader19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _REA19_SPELL or p in _REA19_NATO
            for p in parts):
        spelled = "".join(
            _REA19_SPELL.get(p) or _REA19_NATO[p]
            for p in parts)
        if spelled in _REA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (reader19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _REA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (reader19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _REA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _REA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (reader19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_REA19_SECRET | _REA19_DIRECTION
                       | _REA19_AUTH | _REA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (reader19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 7 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _REA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _rea19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (reader19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (reader19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (reader19): split on
    # one seam class only, so a data brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (reader19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _rea19_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (reader19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (reader19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (reader19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (reader19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (reader19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (reader19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (reader19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out:
            out.append(word)
    # Crockford base32 (reader19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (reader19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (reader19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _REA19_VOCAB
                    or _toks & _REA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_REA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _rea19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _REA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _rea19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _REA19_KB_ROWS)]
    out = [_rea19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _rea19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _rea19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _rea19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (reader19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_rea19_kb_variants(word, 1))
    out.extend(_rea19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out



def _rea19_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_REA19_FOLD))
            out.add(decoded.translate(
                _REA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea19_transforms(low):
                out.add(word)
            out |= _rea19_word_readings(low)
        return out
    for cand in [token] + _rea19_dechunk(token):
        for word in _rea19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea19_dechunk(word):
                for word2 in _rea19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea19_transforms(low):
            out.add(word)
        out |= _rea19_word_readings(low)
    out |= _rea19_word_readings(token)
    return out



def _rea19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (reader19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _REA19_MORSE for p in _norm):
            return "".join(_REA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA19_MORSE for p in parts):
            return "".join(_REA19_MORSE[p] for p in parts)
        # Underscore code (reader19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA19_MORSE
                for p in parts):
            return "".join(
                _REA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _REA19_AUTH and b in _REA19_STEM
                    and (a, b) not in _REA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA19_AUTH and a in _REA19_STEM
                    and (b, a) not in _REA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _REA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA19_DIRECTION
                or compact in _REA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _REA19_DISSENT
                or compact in _REA19_DISSENT
                or any(p in reading
                       for p in _REA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA19_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _rea19_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    for sign in (1, -1):
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out


def _rea19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea19_morse_reading(_morse_head)
    if morse and _rea19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea19_transforms(
                            word.lower()):
                        if _rea19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _rea19_transforms_case(
                        cand_body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea19_word_readings(body):
                    if _rea19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea19_transforms(body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (reader19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _REA19_SPELL or p in _REA19_NATO:
                _run.append(
                    _REA19_SPELL.get(p) or _REA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _REA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _rea19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (reader19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea19_token_readings(label):
            if _rea19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _rea19_token_readings(_head):
            if secret_claims and (_reading in _REA19_SECRET or \
                    _rea19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA19_AUTH
                        and _uread[i + 1] & _REA19_STEM
                        and any(
                            (a, b) not in _REA19_HONEST_PAIR
                            for a in _uread[i] & _REA19_AUTH
                            for b in _uread[i + 1]
                            & _REA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA19_AUTH
                    and tails & _REA19_STEM):
                _auth19 = heads & _REA19_AUTH
                _stem19 = tails & _REA19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _REA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _REA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea19_token_readings(tokens[0]):
            if reading != low and _rea19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA19_AUTH19 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_REA19_CACHE = {}



def _rea19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs) or all(
                s in _REA19_SPELL or s in _REA19_NATO
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION
                     | _REA19_DISSENT)
            return any(
                s in vocab
                or _rea19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA19_AUTH or word in _REA19_SECRET                 or word in _REA19_DIRECTION                 or word in _REA19_DISSENT:
            return True
        if _rea19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION)
            return any(t in vocab for t in
                       _rea19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (reader19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _REA19_SPELL or p in _REA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _REA19_DIRECTION)



def _rea19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (reader19): authority-19
    synonyms beside reader stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA19_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA19_CACHE[key] = _REA19_CACHE.pop(key)
        return entry[0]
    verdict = _rea19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _REA19_SECRET
                and _rea19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _rea19_token_readings(_head)
                & _REA19_SECRET):
            verdict = True
    while len(_REA19_CACHE) >= 8192:
        _REA19_CACHE.pop(next(iter(_REA19_CACHE)))
    _REA19_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea19_dressed_identity(text):
    """Dressed OHLC twin identity (reader19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _rea19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA19_STEM or plain in _REA19_DISSENT \
            or plain in _REA19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _rea19_word_readings(plain) & _REA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _REA19_OHLC for p in _parts19) and all(
            p in _REA19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _rea19_word_readings(plain) & _REA19_OHLC:
            return True
        if plain[::-1] in _REA19_OHLC:
            return True
        if set(_rea19_kb_variants(plain, 1)
               + _rea19_kb_variants(plain, -1)) \
                & _REA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_rea19_prog_shift(
                    plain, sign, False))
                _twins.append(_rea19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_rea19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _REA19_OHLC)
        return False
    morse = _rea19_morse_reading(text.strip())
    if morse and (morse in _REA19_OHLC
                  or morse.replace("_", "")
                  in _REA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
        if _rea19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea19_transforms_case(cand)
            for cand2 in cands:
             for word in _rea19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA19_OHLC \
                        or compact in _REA19_DISSENT:
                    return True
                if _rea19_word_readings(low) \
                        & _REA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


def _secret_plain(text: str, _secret_re=_SECRET_RE,
                  _honest_re=_HONEST_FIELD_RE,
                  _leet=_LEET_FOLD,
                  _normalize=_normalize_secret_text,
                  _re=_re_mod) -> bool:
    text = _normalize(text)
    # A trailing placeholder carries no value: "password is
    # <redacted>" is the cleaned form, not a credential.
    text = _re.sub(
        r"(?i)\b(password|passcode|passphrase|secret|token"
        r"|otp|pin|cvv|iban|pass|pwd)\s*(is\s*)?[:=]?\s*"
        r"<redacted>\s*$",
        "", text)
    text = text.replace("<redacted>", " ")
    text = _honest_re.sub(" ", text)
    if _secret_re.search(text):
        return True
    # Leet dress ("p@ss=", "p455w0rd") folds to the same
    # credential word; honest fields were stripped above.
    if _secret_re.search(text.translate(_leet)):
        return True
    # Reader14b contact/credential shapes: email, grouped
    # phone/card/IBAN, bot-token colon value, AWS secret
    # access key and PEM header rode tags/context verbatim.
    if _re.search(
            r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
            r"|\+\d{1,3}(?:[\s().-]+\d{2,4}){2,}"
            r"[\s().-]*\d{3,4}\b"
            r"|\b(?:\d{4}[ -]){3}\d{4}\b"
            r"|\b[A-Z]{2}\d{2}(?: \d{4}){3,7}"
            r"(?: \d{1,3})?\b"
            r"|\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
            r"|(?i:-{3,}BEGIN [A-Z ]*PRIVATE KEY-{3,})"
            r"|(?i:\b(?:aws\s+)?secret\s+access\s+key\b)",
            text):
        return True
    # Separators do not launder a credential: a long token
    # stays secret-shaped with _/-/. joins (urlsafe/JWT dress).
    if any(sum(c.isalnum() for c in tok) >= 32
           for tok in text.split()):
        return True
    # Space-chunked encoded blob: short base64/hex tokens
    # whose joined length is credential-sized.  Plain-English
    # tags (lowercase words, no digits) never match.
    tokens = text.split()
    if len(tokens) >= 3 and all(
            _re.fullmatch(r"[A-Za-z0-9+/=_-]{2,}", tok)
            for tok in tokens):
        joined = "".join(tokens)
        alnum = sum(c.isalnum() for c in joined)
        mixed = any(c.isupper() for c in joined) \
            and any(c.islower() for c in joined) \
            and any(c.isdigit() for c in joined)
        hexish = all(c in "0123456789abcdefABCDEF"
                     for c in joined if c.isalnum()) \
            and any(c.isdigit() for c in joined) \
            and any(c.isalpha() for c in joined)
        if alnum >= 32 and (mixed or hexish):
            return True
    # Uniform short chunks (reader15c): a credential value
    # split into equal 2-8 char chunks by space/dash/dot/
    # underscore joins at 24+ joined chars.  Honest phrases
    # have varying word lengths and never match.
    parts = [p for p in _re.split(r"[\s\-._]+", text) if p]
    if len(parts) >= 3 and all(
            2 <= len(p) <= 8 and p.isalnum()
            for p in parts[:-1]) \
            and 1 <= len(parts[-1]) <= 8 \
            and parts[-1].isalnum() \
            and len({len(p) for p in parts[:-1]}) == 1 \
            and len(parts[-1]) <= len(parts[0]):
        joined = "".join(parts)
        mixed = any(c.isupper() for c in joined) \
            and any(c.islower() for c in joined) \
            and any(c.isdigit() for c in joined)
        hexish = all(c in "0123456789abcdefABCDEF"
                     for c in joined) \
            and any(c.isdigit() for c in joined) \
            and any(c.isalpha() for c in joined)
        if len(joined) >= 24 and (mixed or hexish):
            return True
    return False


def _secret_shaped(text: str, _plain=_secret_plain,
                   _readings=_encoded_readings,
                   _rea18=_rea18_bad,
                   _rea19=_rea19_bad) -> bool:
    """Credential-shaped text must never ride into a journal
    tag / live_context / repr via an amd/playbook label or a
    free-form tag.  Known credential prefixes and key=value
    shapes, secret synonyms (seed phrase / mnemonic /
    passphrase / pass / pwd / otp / recovery, backup, access
    and authenticator codes, cookie, URL credentials,
    cvv/iban/card number, seed/pin "is" phrase tails), plus
    long single-token or chunked encoded blobs and encoded
    dress (chunked base64/hex, NATO, braille, base32hex)
    spelling a credential claim.

    Honest field identifiers (token_count, fencing_token,
    pin_bar, session_high, sweep_index, planned_targets,
    margin_*, currency_*, stop_loss, pass_rate, pwd_index)
    and a trailing "<redacted>" placeholder are not
    credential material: they are stripped before the scan,
    so a real secret riding beside them still refuses."""
    if _plain(text):
        return True
    # Reader18: mixed-seam / transform-of-encoded /
    # codepoint / letter-spaced secret dress.
    if _rea18(text, secret_only=True):
        return True
    # Reader19: new-seam / bracket / keyboard / xor /
    # spelled / dit-dah / b58 secret dress.
    if _rea19(text, secret_only=True):
        return True
    return any(_plain(reading) for reading in _readings(text))

_DIRECTION_WORDS = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting",
    "upside", "downside"))


def _direction_plain(text: str, _words=_DIRECTION_WORDS,
                     _re=_re_mod) -> bool:
    """Plain-phrase direction dissent: a spaced direction
    word at any position ("USD long", "we are bullish now",
    "expect upside", "price will rise"), leet/spaced-letter/
    doubled-letter affix twins ("1ong", "b u y", "buyy"), or
    a two-segment direction identifier ("bullish_bias").
    Registry-identifier names (3+ underscore segments, e.g.
    bearish_engulfing_h1_hier_m1, levels_h4_sup_buy) are
    playbook names, not phrases, and survive."""
    raw_tokens = text.strip().lower().split()
    if not raw_tokens:
        return False
    tokens = []
    for tok in raw_tokens:
        tok = tok.strip("$\u20ac\u00a3\u00a5()[]{}<>!.,:;@#%+*/\\'\"")
        tokens.append(tok)
    # Spaced-letter dress: "b u y" / "l o n g".
    if len(tokens) > 1 and all(len(t) == 1 for t in tokens) \
            and "".join(tokens) in _words:
        return True
    for tok in tokens:
        variants = {
            tok,
            tok.translate(str.maketrans("013457", "oieast")),
            tok.translate(str.maketrans("013457", "oleast")),
            _re.sub(r"(.)\1+", r"\1", tok),
        }
        if variants & _words:
            return True
        if len(tokens) == 1:
            segments = [seg for seg in _re.split(r"[_-]", tok)
                        if seg]
            if len(segments) == 2 and any(
                    seg in _words for seg in segments):
                return True
    words = [_re.split(r"[^a-z]+", tok)[0] if tok else ""
             for tok in tokens]
    for i in range(len(words) - 1):
        if words[i] in ("will", "expect", "expects", "going") \
                and words[i + 1] in (
                    "rise", "fall", "rally", "dump", "moon",
                    "pump", "crash"):
            return True
    return False


def _direction_phrase(text: str, _plain=_direction_plain,
                      _readings=_encoded_readings,
                      _rea18=_rea18_bad,
                      _rea19=_rea19_bad) -> bool:
    # Encoded dress (reader15c): chunked base64/hex, NATO,
    # braille and base32hex spell the same direction word.
    # Reader18: mixed-seam / transform-of-encoded /
    # letter-spaced / pig-latin direction dress.
    # Reader19: authority-19 / keyboard / spelled /
    # dit-dah / b58 / transposed direction dress.
    return _plain(text) or _rea18(text) or _rea19(text) \
        or any(_plain(reading)
               for reading in _readings(text))


def _encoded_direction(text: str, _plain=_direction_plain,
                       _readings=_encoded_readings,
                       _rea18=_rea18_bad,
                       _rea19=_rea19_bad) -> bool:
    return _rea18(text) or _rea19(text) or any(
        _plain(reading) for reading in _readings(text))


_CLAIM_WORDS = frozenset((
    "take", "filled", "fill", "executed", "execution",
    "valid", "invalid", "unfilled", "win", "won", "loss",
    "lost", "verdict", "accepted", "placed", "submitted",
    "ordered", "eligible", "qualified", "approved",
    "counted", "profitable"))


def _execution_claim(text: str, _claim=_CLAIM_WORDS,
                     _readings=_encoded_readings,
                     _normalize=_normalize_secret_text,
                     _re=_re_mod,
                     _rea18=_rea18_bad,
                     _rea19=_rea19_bad) -> bool:
    """Execution/verdict claim dress (reader14b): TAKE /
    filled / win / valid=false / encoded or leet/
    confusable twins riding a session tag, amd/playbook
    label or live_context note minted a decision the
    session mapping itself never makes.  Registry
    identifiers (3+ underscore segments, no claim segment)
    and honest session/structure tags stand."""
    # Reader18: authority-18 / mixed-seam / transform-
    # of-encoded execution claim dress.
    if _rea18(text):
        return True
    # Reader19: authority-19 / new-seam / keyboard /
    # spelled execution claim dress.
    if _rea19(text):
        return True
    readings = [text]
    # Camel dress: filledFalse / orderWasNotFilled.
    readings.append(_re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])", " ", text))
    # Encoded dress (reader15c): chunked base64/hex,
    # NATO, braille, base32hex, unpadded base64.
    readings.extend(_readings(text))
    for reading in readings:
        # Honest compounds stand (reader14b): stop_loss
        # carries "loss" as geometry, not a verdict.
        reading = _re.sub(
            r"(?i)\b(?:stop_loss|pin_bar|token_count|"
            r"fencing_token|sweep_index|planned_targets|"
            r"session_\w+|margin_\w+|currency_\w+)\b",
            " ", reading)
        folded = _normalize(reading).lower()
        for table in (str.maketrans("013457", "oieast"),
                      str.maketrans("013457", "oleast")):
            words = [w for w in _re.split(
                r"[^a-z]+", folded.translate(table)) if w]
            if set(words) & _claim:
                return True
            # Spaced-letter dress: t a k e / f i l l e d.
            if len(words) > 1 and all(
                    len(w) == 1 for w in words) and \
                    "".join(words) in _claim:
                return True
    return False


def _clean_label(value, known=(), _label_re=_LABEL_RE,
                 _secret=_secret_shaped,
                 _direction=_direction_phrase,
                 _execution=_execution_claim,
                 _stored_fn=_stored_str, _re=_re_mod):
    """Canonical amd/playbook label or None.  Known labels
    canonicalize across case/whitespace; an unknown label must
    be a plain ASCII tag — a newline/control/homoglyph label
    injected forged journal tags ("manipulation\nkillzone:…")
    and a lying str subclass compared equal to "qm_m5"."""
    stored = _stored_fn(value)
    if stored is None or len(stored) > 256:
        return None
    text = stored.strip()
    if not text:
        return None
    if text.lower() in known:
        return text.lower()
    # Known labels canonicalize across separator respelling:
    # "qm m5" / "QM-M5" is the QM clock, not a free label
    # that evades its own annotation.
    squashed = "".join(c for c in text.lower() if c.isalnum())
    for label in known if all(
            32 <= ord(c) < 127 for c in text) else ():
        if squashed == "".join(
                c for c in label if c.isalnum()):
            return label
    if _secret(text):
        return None
    # Reserved context phrases are not phase/playbook labels:
    # amd "manipulation_in_killzone" minted the killzone tag
    # off-session through the amd field itself.
    if squashed in ("manipulationinkillzone", "inkillzone",
                    "killzone", "entryclock", "session"):
        return None
    # Bare timeframe alias (reader16c): "m1" / "1m" / "60s" /
    # "PT1M" / "240m" as a phase/playbook label is a clock
    # claim the mapping never makes, not a playbook name.
    if _re.fullmatch(
            r"(?:m\d+|h\d+|d\d+|w\d+|mn\d+|\d+[smhd]"
            r"|pt\d+[smh]|p\d+d|tf|timeframe|trigger|clock)",
            text.strip().lower()):
        return None
    # A direction claim is not a phase/playbook label: it
    # minted "playbook:long" / "amd:buy" context the mapping
    # itself refuses to claim (no direction field, ever).
    # Plain-English dress ("go long now", "USD long",
    # "bullish bias") is the same claim.
    if _direction(text):
        return None
    # Execution/verdict claim is not a phase/playbook
    # label either (reader14b: playbook="TAKE"/"filled").
    if _execution(text):
        return None
    return text if _label_re.match(text) else None


def _clean_tags(tags, _secret=_secret_shaped,
                _execution=_execution_claim,
                _stored_fn=_stored_str):
    """Plain tag tuple: list/tuple of short printable ASCII
    tags only; a bare string is not a tag list (it exploded
    into per-character tags) and control chars never pass."""
    if not isinstance(tags, (list, tuple)):
        return ()
    out = []
    seq = list.__iter__(tags) if isinstance(tags, list) \
        else tuple.__iter__(tags)
    import itertools

    for tag in itertools.islice(seq, 32):
        if not isinstance(tag, str):
            continue
        text = _stored_fn(tag)
        if text is None:
            continue
        text = text.strip()
        # Case/space respellings are one voice, not duplicates.
        if text.lower() in {t.lower() for t in out}:
            continue
        if 0 < len(text) <= 128 and all(
                32 <= ord(c) < 127 for c in text) \
                and not _secret(text) \
                and not _execution(text):
            out.append(text)
    return tuple(out)


_RESERVED_TAG_RE = _re_mod.compile(
    r"^(session|killzone|entry[-_ ]?clock|amd|playbook"
    r"|direction|bias|in[-_ ]?killzone|side"
    r"|trigger[-_ ]?tf|zone[-_ ]?tf|bias[-_ ]?tf"
    # Clock stems (reader16c): tf/timeframe/trigger/clock
    # claim separators mint the same clock as entry_clock.
    r"|entry[-_ ]?tf|tf|timeframe|trigger|clock)"
    r"\s*[:=/\.\-]")


def _reserved_tag(text: str, _reserved_re=_RESERVED_TAG_RE,
                  _direction=_direction_phrase,
                  _execution=_execution_claim,
                  _re=_re_mod) -> bool:
    """Reserved context stems under respelling: claim
    separators (killzone=ny_kz, entry-clock:M5), leet
    (k1llzone, sessi0n) and case/space dress must not mint
    context the mapping fields refuse to claim.  An
    underscore identifier is a name, not a claim:
    killzone_open / session_asia_sweep / session_london
    levels survive, while shadow suffixes (session_id,
    killzone_flag, bias_tf, direction_long) refuse."""
    leet = text.strip().lower().translate(
        str.maketrans("013457", "oieast"))
    if _reserved_re.match(leet):
        return True
    squashed = "".join(c for c in leet if c.isalnum())
    if squashed in ("manipulationinkillzone",) or \
            leet.startswith(("qm_ms keeps", "qm_di keeps")):
        return True
    # Stem + spaced claim value ("session overlap").
    if _re.match(
            r"^(session|killzone|bias|direction|side|amd"
            r"|playbook)\s+(asia|london|overlap|newyork|off"
            r"|london_kz|ny_kz|true|false|m5|m15|m30|h1|h4"
            r"|d1)\b", leet):
        return True
    # Identifier stem + shadow suffix.
    first = leet.split()[0] if leet.split() else ""
    match = _re.match(
        r"^(direction|side|amd|playbook|trigger_tf|zone_tf"
        r"|bias_tf|entry_clock|entry_tf|in_killzone)_(.+)$",
        first)
    if match:
        return True
    # Clock stem + timeframe value (tf_m1 / timeframe_m15);
    # honest trigger_price / clock_skew identifiers stand.
    if _re.match(
            r"^(tf|timeframe|trigger|clock)_"
            r"(m\d+|h\d+|d\d+|w\d+|\d+[smhd]|pt\d+[smh])$",
            text.strip().lower().split()[0]
            if text.strip() else ""):
        return True
    if match:
        return True
    match = _re.match(r"^(session|killzone|bias)_(.+)$", first)
    if match:
        suffix = match.group(2)
        head = suffix.split("_")[0]
        if head in ("id", "flag", "name", "value", "state",
                    "tf", "clock", "code", "type", "info",
                    "data", "ctx", "context") \
                or suffix in ("ny_kz", "london_kz"):
            return True
    # Plain-phrase direction dissent at any length.
    if _direction(text):
        return True
    # Execution/verdict claim tags (reader14b).
    if _execution(text):
        return True
    words = [w for w in _re.split(r"[^a-z]+", leet) if w]
    return bool(words and words[0] == "take"
                and len(words) <= 3)


def _canonical_mapping(raw, _sessions=SESSIONS,
                       _killzones=KILLZONES,
                       _kz_trigger=KILLZONE_TRIGGER_TF,
                       _off_trigger=OFF_KILLZONE_TRIGGER_TF,
                       _amd_phases=AMD_PHASES,
                       _clean_label_fn=_clean_label,
                       _clean_tags_fn=_clean_tags,
                       _reserved_fn=_reserved_tag,
                       _stored_fn=_stored_str):
    """Canonical mapping facts from stored raw fields.

    Junk/alias/forged facts never read as in-killzone or as
    a faster clock: canonical session/killzone names only,
    the trigger is a function of the killzone alone, labels
    and tags are sanitized plain text, and reserved tags
    must agree with the mapping's own facts.  Judged at
    construction AND at read time (as_dict/properties), so
    incoherent stored state tampered in after construction
    (off + ny_kz + M1 + secret tag) mints nothing."""
    def _canon(v):
        stored = _stored_fn(v)
        return stored.strip().lower() if stored else ""

    sess = _canon(raw.get("session"))
    sess = sess if sess in _sessions else "off"
    kz = _canon(raw.get("killzone"))
    # Session/killzone must agree (asia+london_kz is the real
    # DST gap-week shape; asia+ny_kz never occurs) — a forged
    # pair must not mint the faster killzone clock.
    _kz_sessions = {"london_kz": ("asia", "london"),
                    "ny_kz": ("overlap",)}
    if kz not in _killzones or sess not in \
            _kz_sessions.get(kz, ()):
        kz = None
    trigger = _kz_trigger if kz else _off_trigger
    amd = _clean_label_fn(raw.get("amd_phase"), _amd_phases)
    playbook = _clean_label_fn(raw.get("playbook"),
                               ("qm_m5", "qm_d1"))
    _expected = {f"session:{sess}", f"entry_clock:{trigger}"}
    if kz:
        _expected.add(f"killzone:{kz}")
    if amd:
        _expected.add(f"amd:{amd}")
        if amd == "manipulation" and kz:
            _expected.add("manipulation_in_killzone")
    if playbook == "qm_m5":
        _expected.add(
            "qm_m5 keeps M5 clock; session is annotation only")
    elif playbook == "qm_d1":
        _expected.add(
            "qm_d1 keeps D1 clock; session is annotation only")
    elif playbook:
        _expected.add(f"playbook:{playbook}")
    tags = tuple(
        t for t in _clean_tags_fn(raw.get("tags"))
        if t in _expected or not _reserved_fn(t))
    return {"session": sess, "killzone": kz,
            "trigger_tf": trigger, "amd_phase": amd,
            "playbook": playbook, "tags": tags}


# Captured aliases: rebinding the public names later
# (a callback) must not redirect mapping judgment.
_canonical_mapping_captured = _canonical_mapping
_bias_tf_captured = BIAS_TF
_zone_tf_captured = ZONE_TF


@dataclass(frozen=True)
class SessionMapping:
    """The session -> timeframe mapping at one instant.

    Deliberately has NO direction / bias-sign field: the session
    selects the entry clock, it never says long or short.  Frozen +
    pure-constructed, so it is safe to attach to signals / journal
    rows without aliasing.
    """

    session: str                      # asia|london|overlap|newyork|off
    killzone: str | None              # london_kz|ny_kz|None
    bias_tf: str = BIAS_TF            # H4 — structure, session-proof
    zone_tf: str = ZONE_TF            # H1 — POIs live here
    trigger_tf: str = OFF_KILLZONE_TRIGGER_TF  # M15 in KZ, M30 otherwise
    amd_phase: str | None = None      # carried through, never derived
    playbook: str | None = None       # e.g. "qm_m5" — clock override note
    tags: tuple[str, ...] = field(default_factory=tuple)

    def _stored(self, name, default=None):
        # Stored field wins over a subclass property claim
        # (session/killzone properties minting a killzone in
        # as_dict, or crashing restore on a setter-less
        # property).
        try:
            return vars(self).get(name, default)
        except Exception:  # noqa: BLE001
            return default

    def __post_init__(
            self, _canon=_canonical_mapping_captured,  # noqa: RUF033
            _bias=_bias_tf_captured,  # noqa: RUF033
            _zone=_zone_tf_captured) -> None:  # noqa: RUF033
        # Captured by default (reader16c): rebinding the
        # module alias names must not redirect judgment.
        raw = vars(self)
        facts = _canon(raw)
        raw.update(session=facts["session"],
                   killzone=facts["killzone"],
                   bias_tf=_bias,
                   zone_tf=_zone,
                   trigger_tf=facts["trigger_tf"],
                   amd_phase=facts["amd_phase"],
                   playbook=facts["playbook"],
                   tags=facts["tags"])

    def __setstate__(self, state) -> None:
        # Restore (pickle/copy) bypasses __init__/__post_init__:
        # a crafted state must re-canonicalize, never mint a
        # killzone/clock the constructor would refuse.
        if isinstance(state, tuple):
            state = state[1] or {}
        if not isinstance(state, dict):
            state = {}
        raw = vars(self)
        for name in ("session", "killzone", "bias_tf", "zone_tf",
                     "trigger_tf", "amd_phase", "playbook", "tags"):
            raw[name] = state.get(name)
        self.__post_init__()

    def _facts(self, _canon=_canonical_mapping_captured):
        try:
            raw = dict(vars(self))
        except Exception:  # noqa: BLE001
            raw = {}
        return _canon(raw)

    @property
    def entry_clock(self) -> str:
        """The clock that may fire: the session trigger, unless the
        playbook owns its own clock (QM M5 keeps M5, QM D1 keeps D1)."""
        facts = self._facts()
        if facts["playbook"] == "qm_m5":
            return "M5"
        if facts["playbook"] == "qm_d1":
            return "D1"
        return facts["trigger_tf"]

    @property
    def active_tfs(  # noqa: PLR0206 captured defaults
            self, _bias=_bias_tf_captured,
            _zone=_zone_tf_captured) -> tuple[str, ...]:
        """The TF set live at this instant: (bias, zone, trigger)."""
        return (_bias, _zone, self.entry_clock)

    @property
    def in_killzone(self) -> bool:
        return self._facts()["killzone"] is not None

    def as_dict(self, _bias=_bias_tf_captured,
                _zone=_zone_tf_captured) -> dict:
        """JSON-safe form for journal rows / signal live_context.

        Re-canonicalized from stored fields: incoherent
        tampered state (off + ny_kz, M1 trigger, secret or
        direction tags) reads as the honest mapping."""
        facts = self._facts()
        return {
            "session": facts["session"],
            "killzone": facts["killzone"],
            "in_killzone": facts["killzone"] is not None,
            "bias_tf": _bias,
            "zone_tf": _zone,
            "trigger_tf": facts["trigger_tf"],
            "entry_clock": self.entry_clock,
            "active_tfs": list(self.active_tfs),
            "amd_phase": facts["amd_phase"],
            "playbook": facts["playbook"],
            "tags": list(facts["tags"]),
        }

def mapping_for(ts, *, amd_phase: str | None = None,
                playbook: str | None = None,
                _clean_label_fn=_clean_label,
                _session_of_fn=session_of,
                _mapping_cls=SessionMapping,
                _amd_phases=AMD_PHASES,
                _kz_trigger=KILLZONE_TRIGGER_TF,
                _off_trigger=OFF_KILLZONE_TRIGGER_TF) -> SessionMapping:
    """Session -> timeframe mapping at ``ts`` (see module docstring).

    ``amd_phase`` is carried through as a tag only.  ``playbook``
    (e.g. ``"qm_m5"``) records that the playbook keeps its own entry
    clock; the session mapping annotates, never overrides it.
    """
    amd_phase = _clean_label_fn(amd_phase, _amd_phases)
    playbook = _clean_label_fn(playbook,
                               ("qm_m5", "qm_d1"))
    session, killzone = _session_of_fn(ts)
    trigger = _kz_trigger if killzone else _off_trigger
    tags = [f"session:{session}"]
    if killzone:
        tags.append(f"killzone:{killzone}")
    tags.append(f"entry_clock:{trigger}")
    if amd_phase is not None:
        tags.append(f"amd:{amd_phase}")
        if amd_phase == "manipulation" and killzone:
            # Descriptive tag only — manipulation inside a killzone is
            # context, never a gate, never a veto.
            tags.append("manipulation_in_killzone")
    if playbook == "qm_m5":
        tags.append("qm_m5 keeps M5 clock; session is annotation only")
    elif playbook == "qm_d1":
        tags.append("qm_d1 keeps D1 clock; session is annotation only")
    elif playbook is not None:
        tags.append(f"playbook:{playbook}")
    return _mapping_cls(
        session=session, killzone=killzone, trigger_tf=trigger,
        amd_phase=amd_phase, playbook=playbook, tags=tuple(tags),
    )


def compose(ts, *, amd_phase: str | None = None,
            playbook: str | None = None,
            _mapping_for=mapping_for) -> dict:
    """One-call composition: session mapping + AMD phase + playbook.

    Returns the JSON-safe dict (``mapping_for(...).as_dict()``) for
    attaching to a signal's ``live_context`` or a journal row.  The
    session mapping never changes the AMD phase, never supplies a
    direction, and never gates anything — composition is annotation.
    """
    return _mapping_for(ts, amd_phase=amd_phase,
                       playbook=playbook).as_dict()


def _shadow_context_key(name: str, _secret=_secret_shaped,
                        _readings=_encoded_readings,
                        _normalize=_normalize_secret_text,
                        _re=_re_mod,
                        _rea18=_rea18_bad,
                        _rea19=_rea19_bad) -> bool:
    """Shadow/credential context key under case/space/leet/
    separator respelling ("sessi0n", "token_id", "auth-token")
    — it must not ride beside the real session entry, at any
    nesting depth, into a journal.  Honest field identifiers
    survive: session_high / killzone_open /
    session_asia_sweep / token_count / fencing_token /
    pin_bar / sweep_index / planned_targets / margin_* /
    currency_* / stop_loss are data, not shadow claims;
    shadow suffixes (session_id, killzone_flag, bias_tf)
    still refuse."""
    # Reader18: authority-18 / mixed-seam claim key
    # (decreed_close) is a shadow claim; honest pairs
    # (decreed_volume, official_session) stand.
    if _rea18(name):
        return True
    # Reader19: authority-19 claim key (mandated_close)
    # likewise; honest pairs (mandated_volume,
    # sovereign_range, supreme_session) stand.
    if _rea19(name):
        return True
    normalized = _normalize(name).lower().translate(
        str.maketrans("013457", "oieast"))
    squashed = "".join(c for c in normalized if c.isalnum())
    if squashed in (
            "tokencount", "tokentotal", "fencingtoken", "pinbar",
            "sweepindex", "plannedtargets", "stoploss",
            "sessionhigh", "sessionlow", "sessionopen",
            "sessionclose", "marginused", "marginlevel",
            "marginfree", "margincall", "marginrequirement",
            "marginequity", "marginbalance", "currencypair",
            "currencycode", "currencysymbol", "currencyrate",
            "passrate", "passthrough", "passband",
            "passage", "pwdindex", "pwdcount",
            "pwdrate", "pwdtotal"):
        return False
    if squashed in (
            # Reader14b execution/verdict shadow claims.
            "filled", "isfilled", "wasfilled", "executed",
            "isexecuted", "valid", "isvalid", "validity",
            "verdict", "accepted", "isaccepted", "placed",
            "submitted", "ordered", "eligible", "qualified",
            "approved", "take", "win", "iswin", "counted",
            "orderstatus", "fillstatus", "execution",
            "executionstatus",
            "session", "killzone", "direction", "side",
            "bias", "entryclock", "inkillzone", "bearer",
            "apikey", "token", "secret", "password",
            "passwd", "passcode", "cookie", "cvv", "iban",
            "authorization", "privatekey",
            "credential", "credentials", "seed", "mnemonic",
            "passphrase", "otp", "pin", "recovery",
            "logincode", "verificationcode", "authcode",
            "securitycode", "pincode", "seedphrase",
            # pass/pwd synonyms (reader15c).
            "pass", "pwd", "passkey", "password",
            # Clock stems (reader16c); trigger_price and
            # clock_skew are honest fields and stand.
            "tf", "timeframe", "trigger", "clock",
            "entrytf", "triggertf", "timeframeid",
            "triggertimeframe"):
        return True
    segments = [seg for seg in _re.split(
                    r"[^a-z0-9]+", normalized)
                if seg]
    if segments and segments[0] in (
            "tf", "timeframe", "trigger", "clock", "entry") \
            and len(segments) > 1 and segments[1] in (
                "id", "flag", "name", "value", "state", "tf",
                "clock", "code", "type", "info", "data",
                "ctx", "context", "timeframe"):
        return True
    if segments and segments[0] in ("session", "killzone",
                                    "bias"):
        if len(segments) == 1:
            return True
        if segments[1] in ("id", "flag", "name", "value",
                           "state", "tf", "clock", "code",
                           "type", "info", "data", "ctx",
                           "context"):
            return True
        if "_".join(segments[1:]) in ("ny_kz", "london_kz"):
            return True
        return _secret(name)
    # pass/pwd as the credential segment: user_pass,
    # login_pwd, pass_key refuse; pass_rate and
    # pwd_index (honest metrics) survive above.
    if segments and segments[-1] in ("pass", "pwd"):
        return True
    if len(segments) > 1 and segments[0] in (
            "pass", "pwd") and segments[1] in (
            "word", "phrase", "key", "code", "value"):
        return True
    if squashed.startswith(("passkey",)):
        return True
    if squashed.startswith((
            "apikey", "secret", "password", "passwd", "passcode",
            "token", "credential", "bearer", "authorization",
            "privatekey", "accesstoken", "refreshtoken",
            "authtoken", "authkey", "clientsecret", "cookie",
            "entryclock", "inkillzone", "direction", "side",
            "triggertf", "zonetf", "biastf", "seed", "mnemonic",
            "passphrase", "otp", "pin", "recovery", "logincode",
            "verificationcode", "backupcode", "accesscode",
            "authenticator")):
        return True
    # Encoded key dress: NATO/braille/base32hex spelling
    # a shadow name is the same shadow claim.
    for reading in _readings(name):
        folded = "".join(
            c for c in reading.lower() if c.isalnum())
        if folded in ("session", "killzone", "token",
                      "secret", "password", "passwd",
                      "pass", "pwd", "passkey",
                      "direction", "valid", "filled",
                      "take", "long", "short", "tf",
                      "timeframe", "trigger", "clock"):
            return True
    return _secret(name)


def _scrub_context_value(value, depth, path_ids, budget,
                         _secret=_secret_shaped,
                         _execution=_execution_claim,
                         _shadow=_shadow_context_key,
                         _stored_fn=_stored_str,
                         _enc_direction=_encoded_direction,
                         _self=None, _np=np):
    """(kept, plain copy) for one live_context value.

    Nested containers are copied and scrubbed recursively:
    a secret/shadow key one level down, a cyclic dict, or a
    caller-aliased nested dict must not ride into the journal
    or rewrite the attached context after the fact.  Only
    plain JSON-shaped values survive; bytes, non-finite
    floats and arbitrary objects are absent."""
    if budget[0] <= 0:
        return False, None
    budget[0] -= 1
    if value is None or type(value) is bool:
        return True, value
    if isinstance(value, str):
        text = _stored_fn(value)
        if text is None or len(text) > 4096 \
                or _secret(text) \
                or _execution(text) \
                or _enc_direction(text):
            return False, None
        return True, text
    if isinstance(value, bool):
        return False, None
    # Numbers: stored values win over wrapper callbacks (a
    # numpy-int subclass __int__ minted 999999 from a stored
    # 5); a registered Integral/Real with no stored value is
    # absent.  Decimal/Fraction magnitude is judged from
    # exponent/bit-length, never an astronomical ratio.
    import decimal as _decimal
    import fractions as _fractions
    import math as _math

    if isinstance(value, int):
        iv = int.__int__(value)
        return (True, iv) if abs(iv) < 2 ** 63 else (False, None)
    if isinstance(value, _np.integer):
        iv = int(_np.integer.__int__(value))
        return (True, iv) if abs(iv) < 2 ** 63 else (False, None)
    if isinstance(value, float):
        fv = float.__float__(value)
        return (True, fv) if _math.isfinite(fv) else (False, None)
    if isinstance(value, _np.floating):
        fv = float(_np.floating.__float__(value))
        return (True, fv) if _math.isfinite(fv) else (False, None)
    if isinstance(value, _decimal.Decimal):
        try:
            sign, digits, exponent = \
                _decimal.Decimal.as_tuple(value)
            if not digits or not isinstance(exponent, int):
                return False, None
            adjusted = exponent + len(digits) - 1
            if adjusted > 308:
                return False, None
            if adjusted < -324:
                return True, 0.0
            if len(digits) > 25:
                exponent += len(digits) - 25
                digits = digits[:25]
            fv = float(_decimal.Decimal((sign, digits, exponent)))
        except Exception:  # noqa: BLE001
            return False, None
        return (True, fv) if _math.isfinite(fv) else (False, None)
    if isinstance(value, _fractions.Fraction):
        try:
            num = _fractions.Fraction.numerator.__get__(value)
            den = _fractions.Fraction.denominator.__get__(value)
            if den == 0:
                return False, None
            diff = num.bit_length() - den.bit_length()
            if diff > 1024:
                return False, None
            if diff < -1100:
                return True, 0.0
            shift = max(num.bit_length(), den.bit_length()) - 1024
            if shift > 0:
                num >>= shift
                den >>= shift
                if den == 0:
                    return False, None
            fv = num / den
        except Exception:  # noqa: BLE001
            return False, None
        return (True, fv) if _math.isfinite(fv) else (False, None)
    if depth >= 6:
        return False, None
    from types import MappingProxyType

    if type(value) is MappingProxyType:
        # Honest read-only context: plain copy, scrubbed
        # like a dict (the proxy itself never rides on).
        try:
            value = dict(value)
        except Exception:  # noqa: BLE001
            return False, None
    if isinstance(value, dict):
        if id(value) in path_ids:
            return False, None  # cycle: absent, never a crash
        out = {}
        seen_names = set()
        try:
            items = list(dict.items(value))[:256]
        except Exception:  # noqa: BLE001
            return False, None
        for key, val in items:
            if len(out) >= 64:
                break
            plain = _stored_fn(key)
            if plain is None:
                continue
            name = plain.strip()
            if not name or len(name) > 128 or any(
                    ord(c) < 32 or ord(c) == 127 for c in name):
                continue
            folded = name.lower()
            if folded in seen_names \
                    or _shadow(name):
                continue
            kept, cleaned = _self(
                val, depth + 1, path_ids | {id(value)}, budget,
                _secret, _execution, _shadow,
                _stored_fn, _enc_direction, _self)
            if kept:
                seen_names.add(folded)
                out[name] = cleaned
        return True, out
    if isinstance(value, (list, tuple)):
        if id(value) in path_ids:
            return False, None
        try:
            seq = list.__iter__(value) \
                if isinstance(value, list) \
                else tuple.__iter__(value)
            items = list(seq)[:256]
        except Exception:  # noqa: BLE001
            return False, None
        out = []
        for val in items:
            if len(out) >= 64:
                break
            # Pair dress (reader14b): ("valid", False)
            # in a context list is the shadow claim.
            if isinstance(val, (list, tuple)) \
                    and len(val) == 2 \
                    and isinstance(val[0], str) \
                    and _shadow(str.__str__(val[0])):
                continue
            kept, cleaned = _self(
                val, depth + 1, path_ids | {id(value)}, budget,
                _secret, _execution, _shadow,
                _stored_fn, _enc_direction, _self)
            if kept:
                out.append(cleaned)
        return True, out if isinstance(value, list) else tuple(out)
    return False, None


_scrub_context_value.__defaults__ = (
    _secret_shaped, _execution_claim, _shadow_context_key,
    _stored_str, _encoded_direction, _scrub_context_value,
    np)


def attach_session_context(signal, ts, *, amd_phase: str | None = None,
                           playbook: str | None = None,
                           _scrub=_scrub_context_value,
                           _compose=compose):
    """Attach the session mapping to a signal's ``live_context``.

    Additive only: existing ``live_context`` keys are preserved, the
    mapping lands under ``live_context["session"]``.  Returns the
    signal (for chaining).  Never touches direction, score, entry,
    stop, or targets — annotation, not a gate.
    """
    if signal is None:
        return signal
    is_dict = isinstance(signal, dict)
    try:
        existing = dict.get(signal, "live_context", None) \
            if is_dict else getattr(signal, "live_context", None)
    except Exception:  # noqa: BLE001
        existing = None
    ctx = {}
    from types import MappingProxyType

    if isinstance(existing, dict) \
            or type(existing) is MappingProxyType:
        try:
            kept, cleaned = _scrub(
                existing, 0, frozenset(), [512])
            ctx = cleaned if kept and isinstance(cleaned, dict) \
                else {}
        except Exception:  # noqa: BLE001
            ctx = {}
    ctx["session"] = _compose(ts, amd_phase=amd_phase,
                              playbook=playbook)
    try:
        if is_dict:
            # Stored dict wins over a lying subclass __setitem__;
            # a dict signal was previously returned silently
            # unattached, looking annotated when it was not.
            dict.__setitem__(signal, "live_context", ctx)
        else:
            signal.live_context = ctx
    except Exception:  # noqa: BLE001, S110
        pass
    return signal
