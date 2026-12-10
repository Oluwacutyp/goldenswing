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

import pandas as pd


def check_cutoff(timestamps: Iterable, as_of, *, what: str) -> None:
    """Raise ValueError if any timestamp is after ``as_of``.

    ``timestamps`` is any iterable of pandas-compatible
    timestamps (a DatetimeIndex, a list of Timestamps, or the
    ``timestamp`` column of states). ``what`` names the source
    in the error so a refusal says exactly what leaked.
    A timestamp equal to ``as_of`` is the decision instant
    itself and is allowed; anything after it is future data.
    """
    if as_of is None:
        return
    cutoff = pd.Timestamp(as_of)
    for ts in timestamps:
        stamp = pd.Timestamp(ts)
        if pd.isna(stamp):
            continue
        if stamp > cutoff:
            raise ValueError(
                f"look-ahead: {what} contains a timestamp after "
                f"the decision instant (as_of={cutoff}, "
                f"offending={stamp})")


def frame_cutoff(frame: pd.DataFrame, as_of, *, what: str) -> None:
    """Refuse a bar frame containing any bar after ``as_of``."""
    if frame is None or len(frame) == 0:
        return
    check_cutoff(frame.index, as_of, what=what)


def states_cutoff(states: Iterable[Any], as_of) -> None:
    """Refuse states dated after ``as_of`` (``MarketState.timestamp``)."""
    check_cutoff((s.timestamp for s in states), as_of,
                 what="MarketState")
