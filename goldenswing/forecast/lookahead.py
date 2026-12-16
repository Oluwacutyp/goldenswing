"""Look-ahead guard (audit P5): the feature builder refuses future
timestamps.

A feature row is a function of bars at or before its own time.
The builders in this package are causal by construction (trailing
windows, as-of merges) — but none of them ever checked the input
against the DECISION instant. A frame built from a later snapshot
scores as if it were the decision instant, and nothing refused
it. This module is the structural check: given the decision
instant (``as_of``), any input timestamp after it is a leak, and
the builder raises instead of building.

Labels look ahead BY DESIGN (a label is the forward outcome) and
are handled by the horizon purge in validation, not by this
guard — this guard is for FEATURES, the inputs a decision reads.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd


def check_cutoff(timestamps: Iterable, as_of, *, what: str) -> None:
    """Raise ValueError if any timestamp is after ``as_of``.

    ``timestamps`` is any iterable of pandas-compatible
    timestamps (a DatetimeIndex, a list of Timestamps, or the
    ``timestamp`` column of states). ``what`` names the source
    in the error so a refusal says exactly what leaked.
    A timestamp equal to ``as_of`` is the decision instant
    itself and is allowed; anything after it is future data.

    Fail-closed on degenerate clocks: an unparseable/NaT
    ``as_of`` is not "no cutoff" (a NaN cutoff compared False
    against every future bar and waved the leak through), and
    a tz-naive stamp against a tz-aware cutoff (or the reverse)
    is refused, never guessed into a timezone."""
    if as_of is None:
        return
    if isinstance(as_of, (bool, int, float, np.integer,
                          np.floating, np.bool_)):
        raise ValueError(  # noqa: TRY004 — guard channel
            f"look-ahead guard: as_of {as_of!r} is not a "
            f"timestamp for {what} — an epoch number admits "
            "nothing")
    try:
        cutoff = pd.Timestamp(as_of)
    except Exception as exc:
        raise ValueError(
            f"look-ahead guard: unparseable as_of {as_of!r} "
            f"for {what}") from exc
    if pd.isna(cutoff):
        raise ValueError(
            f"look-ahead guard: as_of is NaT for {what} — "
            "a missing decision instant admits nothing")
    if timestamps is None or isinstance(
            timestamps, (str, bytes)):
        raise ValueError(
            f"look-ahead guard: no timestamps stated for {what}")
    for ts in timestamps:
        # An int/float stamp is an epoch number (RangeIndex
        # read as 1970), not a bar time; NaT is a missing
        # decision input, not a pass. Both refuse.
        if isinstance(ts, (bool, int, float, np.integer,
                           np.floating, np.bool_)):
            raise ValueError(  # noqa: TRY004 — guard channel
                f"look-ahead guard: timestamp {ts!r} in {what} "
                "is not a timestamp")
        try:
            stamp = pd.Timestamp(ts)
        except Exception as exc:
            raise ValueError(
                f"look-ahead guard: unparseable timestamp "
                f"{ts!r} in {what}") from exc
        if pd.isna(stamp):
            raise ValueError(
                f"look-ahead guard: NaT timestamp in {what} — "
                "a missing bar time admits nothing")
        if (stamp.tzinfo is None) != (cutoff.tzinfo is None):
            raise ValueError(
                f"look-ahead guard: {what} timestamp {stamp} and "
                f"as_of {cutoff} disagree on timezone — refused, "
                "never guessed")
        if stamp > cutoff:
            raise ValueError(
                f"look-ahead: {what} contains a timestamp after "
                f"the decision instant (as_of={cutoff}, "
                f"offending={stamp})")


def frame_cutoff(frame: pd.DataFrame, as_of, *, what: str) -> None:
    """Refuse a bar frame containing any bar after ``as_of``."""
    if frame is None:
        # Still validate the clock: an empty/absent frame with
        # a NaT decision instant is a broken guard call, not a
        # pass the caller can lean on.
        check_cutoff((), as_of, what=what)
        return
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(  # noqa: TRY004 — guard channel
            f"look-ahead guard: {what} is not a bar frame")
    check_cutoff(frame.index, as_of, what=what)


def states_cutoff(states: Iterable[Any], as_of) -> None:
    """Refuse states dated after ``as_of`` (``MarketState.timestamp``)."""
    if states is not None and not hasattr(states, "__iter__"):
        raise ValueError(
            "look-ahead guard: states is not iterable")
    check_cutoff((getattr(s, "timestamp", None)
                  for s in states or []), as_of,
                 what="MarketState")
