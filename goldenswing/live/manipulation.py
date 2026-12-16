"""Manipulation-leg / liquidity-test filter — entry selection, NOT a veto.

A real trader reads the market, not just the setup.  When price
approaches a prior high/low (liquidity — the Asia range edge, a
confirmed swing level), the FIRST interpretation is a sweep /
manipulation candidate, NOT a breakout to chase:

- Test FAILS (wick beyond the level, close back inside, no
  follow-through) -> the push was manipulation.  The engine does
  NOT enter in the push direction by chasing past the level.  It
  waits for the post-manipulation retest (entry AT the level) or the
  real leg, and reversal setups in the opposite direction stay open.
- Test HOLDS (close beyond the level with displacement, and the
  next bar holds beyond it) -> the break is real.  Breakout entries
  are allowed again.

This is ENTRY SELECTION, not a veto and not an AMD veto: AMD stays a
tag, never a gate.  The filter blocks only the CHASE — an entry
beyond a level whose most recent test failed.  Retest entries (at
the level) and opposite-direction reversals always pass.  Once the
test resolves (real break holds, or the failed test ages out), the
block lifts on its own.

Pure function of closed bars: no persistent state, nothing to
desync.  The caller (the MT5 runner's signal path) passes the
closed frame on the trade's OWN entry clock, the signal's
direction / entry level / ATR, and gets ``(blocked, reason)`` —
an H1 sweep failure is not the same fact as an M15 sweep
failure, so the frame is never H1 by default (survey
finding 2.2).
"""
from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction

import numpy as np

from ..reader.session_timeframes import session_of
from .hierarchy import TF_MINUTES
from ..playbooks.common import confirmed_swings

#: How far back a level test still counts, in H1 bars.  What the
#: number MEANS is 8 hours of market time — a failed test older
#: than this is stale, the market has moved on — so on another
#: clock the same window is more bars (see :func:`_lookback_bars`):
#: 8 H1 bars, 32 M15 bars, 96 M5 bars.  The window is time, not
#: bars; keeping "8 bars" on every clock would shrink the
#: protection to 40 minutes on M5.
LOOKBACK_BARS = 8
#: A sweep must wick beyond the level by this x ATR to count (dust
#: wicks are not manipulation).
SWEEP_MARGIN_ATR = 0.10
#: A confirmed break needs this body (displacement, not a drift).
BREAK_BODY_ATR = 0.5
#: An entry beyond the level by more than this x ATR is a chase.
CHASE_TOLERANCE_ATR = 0.25


def _strict_num(value) -> float | None:
    """Stored-value finite number or None (geo5b/geo6b):
    bool/str/NaN/inf are corrupt, never coerced, and a float
    subclass stored 103 claiming at-level 102 (or stored ATR
    1 claiming 100, stretching the chase tolerance) is judged
    on the STORED value via base-class conversion — honest
    numpy/Decimal/Fraction producers measure the same."""
    if isinstance(value, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, np.floating):
            out = np.floating.__float__(value)
        elif isinstance(value, np.integer):
            out = float(np.integer.__int__(value))
        elif isinstance(value, Decimal):
            out = Decimal.__float__(value)
        elif isinstance(value, Fraction):
            out = Fraction.__float__(value)
        else:
            return None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return out if math.isfinite(out) else None


def _exact_direction(value) -> int | None:
    """Exact stored +/-1 (geo6b): int subclass stored 999
    claiming +1 via __int__/__eq__ flipped the push side."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, int):
        stored = int.__int__(value)
    elif isinstance(value, np.integer):
        stored = np.integer.__int__(value)
    else:
        return None
    return stored if stored in (1, -1) else None


def _cap_ceiling(value, canonical: float) -> float:
    """Measured cap as a ceiling, re-judged at use (geo5b):
    tighter honoured, looser/NaN/inf/string mutation falls
    back to canonical instead of unblocking the chase."""
    out = _strict_num(value)
    return out if out is not None and 0.0 < out <= canonical \
        else canonical


def _cap_floor(value, canonical: float, hi: float) -> float:
    """Measured threshold as a floor: a smaller mutation would
    lift the block on weaker evidence, so it falls back."""
    out = _strict_num(value)
    return out if out is not None and canonical <= out <= hi \
        else canonical


def _asia_range(highs, lows, index) -> tuple[float, float] | None:
    """High/low of the most recent Asia session block in the
    snapshot arrays.  Today's Asia block if present, else
    yesterday's (the frame may start after Asia opened).  None
    when no Asia bar exists at all."""
    sessions = [session_of(ts)[0] for ts in index]
    asia_idx = [i for i, s in enumerate(sessions) if s == "asia"]
    if not asia_idx:
        return None
    # Most recent Asia block = the trailing run of Asia bars ending
    # at the last Asia bar (the block is contiguous by construction).
    last_asia = asia_idx[-1]
    start = last_asia
    while start - 1 >= 0 and sessions[start - 1] == "asia":
        start -= 1
    hi = _strict_num(float(np.max(highs[start:last_asia + 1])))
    lo = _strict_num(float(np.min(lows[start:last_asia + 1])))
    if hi is None or lo is None or hi <= 0 or lo <= 0 or hi < lo:
        return None
    return hi, lo


def _key_levels(o, h, l, c, index) -> list[dict]:
    """Liquidity levels from the snapshot arrays: Asia range
    edges + most recent swing high/low.  Each level carries
    its push direction (beyond the level = the manipulation
    push direction for a high, the mirror for a low)."""
    levels: list[dict] = []
    rng = _asia_range(h, l, index)
    if rng is not None:
        hi, lo = rng
        levels.append({"level": hi, "push": 1, "label": "asia_high"})
        levels.append({"level": lo, "push": -1, "label": "asia_low"})
    n = len(c)
    if n >= 2 * 3 + 5:
        highs, lows = confirmed_swings(h, l, n - 1 - 3, n=3)
        if highs:
            levels.append({"level": highs[-1][1], "push": 1,
                           "label": "swing_high"})
        if lows:
            levels.append({"level": lows[-1][1], "push": -1,
                           "label": "swing_low"})
    return levels


def _latest_test(o, h, l, c, level: float, push: int,
                 atr: float,
                 lookback: int = LOOKBACK_BARS) -> str | None:
    """Most recent test of ``level`` in the last ``lookback``
    snapshot bars.  Returns ``"sweep_fail"`` (wick beyond,
    close back inside — the push was manipulation),
    ``"confirmed_break"`` (close beyond with displacement,
    next bar holds beyond — the break is real), or None."""
    n = len(c)
    # One extra bar back: a confirmed break is a (break, hold) PAIR,
    # so a break whose hold bar is the first in-window bar still counts.
    start = max(0, n - lookback - 1)
    latest: tuple[int, str] | None = None
    for i in range(start, n):
        if push == 1:  # testing a high
            if h[i] > level + _cap_ceiling(
                    SWEEP_MARGIN_ATR, 0.10) * atr \
                    and c[i] < level:
                latest = (i, "sweep_fail")
            if i + 1 < n and c[i] > level \
                    and atr > 0 and abs(c[i] - o[i]) >= \
                    _cap_floor(BREAK_BODY_ATR, 0.5, 5.0) * atr \
                    and c[i + 1] > level:
                latest = (i + 1, "confirmed_break")
        else:  # testing a low
            if l[i] < level - _cap_ceiling(
                    SWEEP_MARGIN_ATR, 0.10) * atr \
                    and c[i] > level:
                latest = (i, "sweep_fail")
            if i + 1 < n and c[i] < level \
                    and atr > 0 and abs(c[i] - o[i]) >= \
                    _cap_floor(BREAK_BODY_ATR, 0.5, 5.0) * atr \
                    and c[i + 1] < level:
                latest = (i + 1, "confirmed_break")
    return latest[1] if latest is not None else None


def _lookback_bars(tf: str) -> int:
    """Bars covering the lookback window on clock ``tf``.

    The window is 8 hours of market time (``LOOKBACK_BARS`` H1
    bars): 8 on H1, 32 on M15, 96 on M5, 2 on H4.  A clock slower
    than the window (D1: 8 hours is a third of a bar) keeps 1
    bar — the most recent test still counts, older ones age out.
    An unknown clock reads as H1.
    """
    # Stored tf text only (geo6b): a str subclass stored "M5"
    # claiming "H1" via __eq__/__hash__ shrank the lookback
    # window; respelled clocks read as the H1 default.
    tf = str.__str__(tf) if isinstance(tf, str) else ""
    raw_minutes = TF_MINUTES.get(tf, 60.0)
    minutes = _strict_num(raw_minutes)
    if minutes is None or not 1.0 <= minutes <= 43200.0:
        minutes = 60.0
    lookback_v = _strict_num(LOOKBACK_BARS)
    lookback = int(lookback_v) if lookback_v is not None \
        and lookback_v == int(lookback_v) \
        and 1 <= lookback_v <= 1000 else 8
    return max(1, round(lookback * 60.0 / minutes))


def chase_blocked(df, direction: int, entry_ref: float,
                  atr_value: float, tf: str = "H1"
                  ) -> tuple[bool, str]:
    """Is this signal chasing a manipulation push past a failed test?

    ``df`` is the CLOSED frame on the trade's own entry clock
    (``tf`` names it; "H1" is the default, for the H1-clocked
    callers).  A signal is a chase when its direction matches a
    level's push direction AND its entry sits beyond that level
    (past the chase tolerance) while the level's most recent test
    FAILED.  Retest entries (at the level) and opposite-direction
    reversals are never blocked.
    """
    # Pinned: no frame = no levels = no block.  Everything
    # else degenerate fails CLOSED named (geo5b): inf ATR made
    # the tolerance infinite, string ATR/entry crashed, junk
    # direction read as "opposite" and passed, NaN bars made
    # every test comparison False and passed.
    try:
        n_bars = len(df) if df is not None else 0
    except Exception:  # noqa: BLE001 - hostile frame shape
        n_bars = 0
    if df is None or n_bars < 2:
        return False, ""
    dir_v = _exact_direction(direction)
    if dir_v is None:
        return True, (f"chase unmeasurable: direction "
                      f"{direction!r} — waiting, no chase "
                      "selected blind")
    direction = dir_v
    entry = _strict_num(entry_ref)
    if entry is None or not 1e-4 <= entry <= 1e7:
        return True, (f"chase unmeasurable: entry "
                      f"{entry_ref!r} — waiting, no chase "
                      "selected blind")
    entry_ref = entry
    lookback = _lookback_bars(tf)
    try:
        # Snapshot read-once (geo6b): columns, index and OHLC
        # arrays are copied out exactly once and every level /
        # test read judges the snapshot — a frame subclass
        # whose __getitem__ shifts after validation (TOCTOU)
        # or a masked/object column cannot move the level
        # between the check and the use.  The whole frame is
        # validated, not only the lookback window: levels are
        # derived from all of it.
        cols = list(df.columns)
        if not all(col in cols for col in
                   ("open", "high", "low", "close")):
            raise ValueError("corrupt OHLC shape")
        index = list(df.index)
        arrays = {}
        for col in ("open", "high", "low", "close"):
            series = df[col]
            if getattr(series.dtype, "kind", "") not in "fiu" \
                    or len(series) != n_bars \
                    or len(index) != n_bars:
                raise ValueError("corrupt OHLC shape")
            arrays[col] = np.array(
                series.to_numpy(dtype=float), dtype=float,
                copy=True)
        o, h = arrays["open"], arrays["high"]
        low, c = arrays["low"], arrays["close"]
        if not all(np.all(np.isfinite(a)) and np.all(a > 0)
                   and np.all(a <= 1e7)
                   for a in (o, h, low, c)) \
                or not np.all(h >= np.maximum(o, c)) \
                or not np.all(low <= np.minimum(o, c)):
            raise ValueError("corrupt OHLC bars")
        levels = _key_levels(o, h, low, c, index)
    except Exception:  # noqa: BLE001 - corrupt frame, fail closed
        return True, ("chase unmeasurable: corrupt entry-clock "
                      "frame — waiting for the retest / real leg")
    atr_raw = _strict_num(atr_value)
    atr = atr_raw if atr_raw is not None \
        and entry_ref * 1e-5 < atr_raw <= entry_ref * 0.5 else 0.0
    tol = _cap_ceiling(CHASE_TOLERANCE_ATR, 0.25) * atr
    for lv in levels:
        level = _strict_num(lv["level"])
        push, label = lv["push"], lv["label"]
        if direction != push:
            continue  # opposite direction: reversal, always allowed
        if level is None or not 1e-4 <= level <= 1e7:
            return True, (f"chase unmeasurable: {label} level "
                          "corrupt — waiting for the retest / "
                          "real leg")
        test = _latest_test(o, h, low, c, level, push, atr,
                            lookback)
        if test != "sweep_fail":
            continue  # no failed test: nothing to protect against
        if push == 1 and entry_ref > level + tol:
            return True, (
                f"manipulation: {label} {level:.1f} swept and failed, "
                f"entry {entry_ref:.1f} chases past it — waiting for "
                f"the retest / real leg")
        if push == -1 and entry_ref < level - tol:
            return True, (
                f"manipulation: {label} {level:.1f} swept and failed, "
                f"entry {entry_ref:.1f} chases past it — waiting for "
                f"the retest / real leg")
    return False, ""
