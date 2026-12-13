"""Derived owned frames — H2 from closed H1, M3 from closed M1 (audit P4).

The live engine owns all nine timeframes, but only seven arrive
from the feed (the six stack TFs + native M1).  H2 and M3 are
derived from the owned lower frames with the slice's exact
``_aggregate`` convention (resample origin start_day, OHLCV agg,
dropna, closed-bars-only for any ``as_of``) — the same aggregation
the nine-timeframe slice proves, and the same one the v0.3 desks
lane used to derive H2 at evaluation time.  P4 promotes that
derivation to first-class stack ownership: the derived frame lives
in the stack like any feed frame, with its own forward-only cursor.

Aggregation runs DOWNWARD only, never upward: a higher timeframe
is composed of complete lower bars.  No M1 from H1, no M3 from M5,
no M5 from H1 — the only derivations that exist are H2 <- H1 and
M3 <- M1, pinned by :data:`DERIVATIONS` (any other requested TF
raises).  A window with no lower bars produces NO bar (dropna —
the gap is never forward-filled from the higher timeframe).
"""
from __future__ import annotations

import pandas as pd

from ..intelligence.data import _aggregate, to_utc

#: The only derivations that exist: derived TF -> (source TF,
#: resample rule, minutes).  Downward only — a higher timeframe
#: from complete lower bars, never the reverse.
DERIVATIONS: dict[str, tuple[str, str, int]] = {
    "H2": ("H1", "2h", 120),
    "M3": ("M1", "3min", 3),
}


def derive_frame(tf: str, lower_frame: pd.DataFrame,
                 *, as_of: pd.Timestamp | None = None) -> pd.DataFrame:
    """The derived frame for ``tf`` from its lower frame.

    Closed bars only for any ``as_of`` (a bar whose window has not
    closed by ``as_of`` is dropped).  Raises ValueError for any TF
    with no downward derivation — there is no upward derivation,
    ever.
    """
    if not isinstance(tf, str) or tf not in DERIVATIONS:
        raise ValueError(
            f"no upward derivation: {tf!r} has no lower-frame "
            f"source (derivations are H2<-H1, M3<-M1 only)")
    _source, rule, minutes = DERIVATIONS[tf]
    if lower_frame is None or len(lower_frame) == 0:
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"])
    return _aggregate(lower_frame, rule, minutes, as_of)


def derive_h2(h1_frame: pd.DataFrame,
              *, as_of: pd.Timestamp | None = None) -> pd.DataFrame:
    """H2 bars from closed H1 bars, aligned to UTC day start."""
    return derive_frame("H2", h1_frame, as_of=as_of)


def derive_m3(m1_frame: pd.DataFrame,
              *, as_of: pd.Timestamp | None = None) -> pd.DataFrame:
    """M3 bars from closed M1 bars, aligned to 3-minute boundaries."""
    return derive_frame("M3", m1_frame, as_of=as_of)


def derive_owned_new(frames: dict[str, pd.DataFrame],
                     cursors: dict[str, pd.Timestamp | None],
                     *, as_of: pd.Timestamp | None = None
                     ) -> dict[str, pd.DataFrame]:
    """Newly closed derived bars, per derived TF.

    For each derivation, derives the full frame from the owned
    lower frame and returns only the bars strictly newer than
    that TF's cursor (missing cursor = warm start: the whole
    derived frame).  Empty dict when nothing new closed.  The
    caller appends the returned bars through
    ``TimeframeStack.append`` — the forward-only cursor is what
    makes a re-derivation return nothing new.
    """
    if not isinstance(frames, dict):
        return {}
    cursors = cursors if isinstance(cursors, dict) else {}
    out: dict[str, pd.DataFrame] = {}
    for tf, (source, _rule, _minutes) in DERIVATIONS.items():
        lower = frames.get(source)
        if lower is None or len(lower) == 0:
            continue
        derived = derive_frame(tf, lower, as_of=as_of)
        if len(derived) == 0:
            continue
        cursor = cursors.get(tf)
        if cursor is not None:
            try:
                cursor = to_utc(cursor)
            except ValueError:
                cursor = None  # unusable cursor: warm start, loud
                # in the sense the whole frame re-derives and the
                # stack's forward-only append dedupes it
            if cursor is not None:
                derived = derived[derived.index > cursor]
        if len(derived):
            out[tf] = derived
    return out
