"""Degenerate-input seam for the experiments package.

Every experiment organ shares the same failure shapes: NaN/inf
prices or ATRs compare False against every gate and sail through
as fabricated setups/outcomes, direction 0/2 falls into the short
branch, negative indices wrap to the LAST bar (lookahead), and
NaN R values poison aggregate stats.  One seam: corrupt input
reads absent, never as evidence.  Clean inputs are untouched.
"""
from __future__ import annotations

import math

import numpy as np


def fin(x) -> float | None:
    """Finite float or None (absent)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def pos(x) -> float | None:
    """Finite positive float or None."""
    v = fin(x)
    return v if v is not None and v > 0 else None


def dir_ok(d) -> bool:
    return isinstance(d, (int, np.integer)) and not isinstance(d, bool) \
        and d in (1, -1)


def idx_ok(i, n: int) -> bool:
    return isinstance(i, (int, np.integer)) and not isinstance(i, bool) \
        and 0 <= i < n


def clean_rs(rs) -> list[float]:
    """Finite R values only — corrupt outcomes never poison stats."""
    out = []
    for r in rs or []:
        v = fin(r)
        if v is not None:
            out.append(v)
    return out


def pf(rs) -> float:
    """Profit factor over finite Rs; nan when nothing measurable."""
    vals = clean_rs(rs)
    if not vals:
        return float("nan")
    wins = sum(r for r in vals if r > 0)
    losses = -sum(r for r in vals if r < 0)
    if losses > 0:
        return wins / losses
    return float("inf") if wins > 0 else float("nan")


def atr_array(states, n: int) -> np.ndarray:
    """Per-bar ATR from states; corrupt/missing reads NaN (absent),
    never inf (an infinite ATR passes every ``atr > 0`` gate)."""
    out = np.full(n, np.nan)
    for i, s in enumerate(states or []):
        if i >= n:
            break
        v = pos(getattr(s, "atr", None))
        if v is not None:
            out[i] = v
    return out


def bar_arrays(df):
    """(open, high, low, close) float arrays, or None when the frame
    lacks usable OHLC columns."""
    try:
        return tuple(df[k].to_numpy(dtype=float)
                     for k in ("open", "high", "low", "close"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def bar_finite(o, h, l, c, i) -> bool:
    """Bar usable as evidence: in range, all finite positive,
    high >= low.  Body containment is geometry's job (heikin_ashi
    bar_ok); walks only need prices that cannot fabricate fills."""
    if not idx_ok(i, min(len(o), len(h), len(l), len(c))):
        return False
    return all(pos(x[i]) is not None for x in (o, h, l, c)) \
        and h[i] >= l[i]
