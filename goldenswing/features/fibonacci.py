"""Auto-Fibonacci from the reader's dealing range.

Levels are drawn on the current dealing range (the reader's confirmed-
swing high/low inside its lookback): for the most recently completed
leg, retracement levels sit at high - frac * (high - low).  The OTE
(optimal trade entry) zone is the 0.62-0.79 retracement band — the
zone matters for the direction of the *completed* leg: after an up leg
(low->high), a pullback into the OTE band is the long entry zone
(``in_ote_long``); after a down leg, a bounce into it is the short
entry zone (``in_ote_short``).

Leg direction: whichever of the last confirmed swing high / swing low
was confirmed with the larger *swing index* marks the end of the last
completed leg.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .common import finite_positive
from .config import FeatureConfig
from .state import FibState

FRACS = (0.382, 0.5, 0.618, 0.705, 0.79)
OTE_LO, OTE_HI = 0.62, 0.79


def _idx(sp):
    try:
        v = float(sp.index)
    except (TypeError, ValueError, AttributeError):
        return None
    return v if math.isfinite(v) else None


def compute(df: pd.DataFrame, states, cfg: FeatureConfig) -> list[FibState]:
    out: list[FibState] = []
    append = out.append
    isfinite = math.isfinite
    # perf12: the dealing range repeats for long stretches;
    # levels/OTE are pure functions of (r_hi, r_lo), so the
    # last range's tuple is reused verbatim (identical floats,
    # levels tuple immutable).  finite_positive inlined for
    # plain float/int (its float() verdict is identical there);
    # junk types keep the original call.
    last_range = None
    last_levels = last_ote = None
    for s in states:
        r_hi, r_lo, close = s.range_high, s.range_low, s.close
        if type(r_hi) is float and type(r_lo) is float \
                and type(close) is float:
            if not (isfinite(r_hi) and r_hi > 0
                    and isfinite(r_lo) and r_lo > 0
                    and isfinite(close) and close > 0) \
                    or r_hi <= r_lo:
                append(FibState())
                continue
        elif not (finite_positive(r_hi) and finite_positive(r_lo)) \
                or r_hi <= r_lo or not finite_positive(close):
            append(FibState())
            continue
        span = r_hi - r_lo
        if last_range is not None and r_hi == last_range[0] \
                and r_lo == last_range[1] \
                and type(r_hi) is type(last_range[0]) \
                and type(r_lo) is type(last_range[1]):
            levels = last_levels
            ote_high, ote_low = last_ote
        else:
            levels = tuple((f, r_hi - f * span) for f in FRACS)
            ote_high = r_hi - OTE_LO * span
            ote_low = r_hi - OTE_HI * span
            last_range = (r_hi, r_lo)
            last_levels = levels
            last_ote = (ote_high, ote_low)

        leg = 0
        last_hi = s.recent_swing_highs[-1] if s.recent_swing_highs else None
        last_lo = s.recent_swing_lows[-1] if s.recent_swing_lows else None
        hi_i = _idx(last_hi) if last_hi is not None else None
        lo_i = _idx(last_lo) if last_lo is not None else None
        if hi_i is not None and lo_i is not None:
            leg = 1 if hi_i > lo_i else -1
        elif hi_i is not None:
            leg = 1
        elif lo_i is not None:
            leg = -1

        nearest_frac, nearest_dist = float("nan"), float("inf")
        for f, price in levels:
            d = abs(s.close - price)
            if d < nearest_dist:
                nearest_frac, nearest_dist = f, d
        # inf ATR read dist 0.0 / at_fib=True — fabricated proximity
        dist_atr = nearest_dist / s.atr if finite_positive(s.atr) \
            else float("nan")

        in_zone = ote_low <= s.close <= ote_high
        append(FibState(
            range_high=float(r_hi), range_low=float(r_lo),
            leg_direction=leg, levels=levels,
            nearest_frac=float(nearest_frac),
            nearest_dist_atr=float(dist_atr),
            at_fib=bool(np.isfinite(dist_atr)
                        and dist_atr <= cfg.fib_at_tol_atr),
            ote_low=float(ote_low), ote_high=float(ote_high),
            in_ote_long=bool(in_zone and leg == 1),
            in_ote_short=bool(in_zone and leg == -1),
        ))
    return out
