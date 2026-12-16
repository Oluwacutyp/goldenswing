"""Scalp-mode trade simulation: nearest-pool target, short horizon.

Same conservative conventions as the swing harness — signal at close
of bar t, entry at the OPEN of t+1, stop wins same-bar ties, cost in R
as cost / risk-per-unit — with the scalp exit shape from the spec:

- stop = the signal's structural invalidation, buffered by
  ``stop_buffer_atr`` x ATR (same buffer the v2 swing exits use, so
  the wider stop is paid for in size via R, not hidden);
- target = the NEAREST mapped liquidity pool ahead of entry.  No 2R
  floor: a scalp takes what the map offers.  A signal with NO pool
  ahead is not a scalp setup at all (no defined target) and is
  skipped;
- time stop at ``horizon`` bars.

Every result carries ``cost_r`` — the round-trip cost expressed in R
at that trade's stop distance.  At M15/M5 stop sizes this number is
the whole story, so it is reported per-trade and aggregated, never
buried inside r_net alone.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real

import pandas as pd

from ..backtest.harness import Outcome
from ..golden.detector import GoldenSignal


@dataclass
class ScalpOutcome(Outcome):
    cost_r: float = 0.0     # cost / risk-per-unit for this trade
    target_r: float = 0.0   # reward-to-risk of the pool target


def _fin_pos(v) -> float | None:
    # Real numbers only: a string target ("102.0") or bool is corrupt
    # geometry, never coerced into a price.
    if isinstance(v, bool) or not isinstance(v, Real):
        return None
    try:
        f = float(v)
    except (OverflowError, ValueError):
        # A huge int price/cost (10**400) is corrupt geometry,
        # not an OverflowError escaping the simulator.
        return None
    return f if math.isfinite(f) and f > 0 else None


def simulate_scalp(df: pd.DataFrame, sig: GoldenSignal, horizon: int = 8,
                   cost: float = 0.45, stop_buffer_atr: float = 0.25
                   ) -> ScalpOutcome | None:
    # Degenerate geometry is absent, never a fabricated outcome: a
    # negative index must not wrap to the last bars, direction is
    # exactly +/-1 (2 used to run the short branch at double risk),
    # horizon < 1 must not book R off a bar at/before the signal.
    if not isinstance(df, pd.DataFrame) \
            or not {"open", "high", "low", "close"} <= set(df.columns) \
            or df.columns.duplicated().any() \
            or any(df[c].dtype.kind not in "fiu"
                   for c in ("open", "high", "low", "close")):
        # bool/string OHLC columns would coerce into fabricated
        # prices (True -> 1.0, "100" -> 100.0): absent, not traded.
        return None
    if not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None or df.index.hasnans \
            or not df.index.is_monotonic_increasing \
            or df.index.duplicated().any():
        # The clock is part of the geometry: a reversed frame
        # books past bars as the future, a naive/RangeIndex clock
        # is fabricated, and duplicate stamps invent sequential
        # bars at one instant.  Absent, never simulated.
        return None
    t = getattr(sig, "index", None)
    if isinstance(t, bool) or not isinstance(t, int) or t < 0:
        return None
    d = getattr(sig, "direction", None)
    if isinstance(d, bool) or not isinstance(d, int) \
            or d not in (1, -1):
        return None
    if isinstance(horizon, bool) or not isinstance(horizon, int) \
            or horizon < 1:
        return None
    if isinstance(cost, bool) or not isinstance(cost, Real) \
            or isinstance(stop_buffer_atr, bool) \
            or not isinstance(stop_buffer_atr, Real):
        return None
    cost_f = _fin_pos(cost) if cost != 0 else 0.0
    buffer_atr = _fin_pos(stop_buffer_atr) \
        if stop_buffer_atr != 0 else 0.0
    if cost_f is None or buffer_atr is None:
        return None
    n = len(df)
    if t + 1 >= n:
        return None
    try:
        open_ = df["open"].to_numpy(dtype=float)
        high = df["high"].to_numpy(dtype=float)
        low = df["low"].to_numpy(dtype=float)
        close = df["close"].to_numpy(dtype=float)
    except (TypeError, ValueError):
        return None

    entry = _fin_pos(open_[t + 1])
    invalidation = _fin_pos(getattr(sig, "invalidation", None))
    if entry is None or invalidation is None:
        return None
    atr = _fin_pos(getattr(sig, "atr", None))
    if buffer_atr > 0 and atr is None:
        # A corrupt ATR with a buffer configured used to drop the
        # buffer silently and trade a tighter stop than configured.
        return None
    buffer = buffer_atr * atr if atr is not None else 0.0
    stop = invalidation - d * buffer
    risk = (entry - stop) * d
    # Tiny risk (float noise, far below any broker point) mints
    # astronomical R from ordinary moves: absent, not an outcome.
    if not math.isfinite(stop) or not math.isfinite(risk) \
            or risk < 1e-6:
        return None

    raw_targets = getattr(sig, "targets", None)
    if not isinstance(raw_targets, (list, tuple)):
        # A dict's keys / a string's characters are not pools.
        return None
    targets = [_fin_pos(p) for p in raw_targets]
    if any(p is None for p in targets):
        # One corrupt pool voids the target map: dropping it used
        # to trade the next, farther pool as if it were nearest.
        return None
    ahead = [p for p in targets if (p - entry) * d > 0]
    if not ahead:
        return None  # no mapped pool ahead — no scalp target, no trade
    target = float(min(ahead, key=lambda p: abs(p - entry)))

    last = min(t + horizon, n - 1)
    exit_price, exit_idx, reason = float(close[last]), last, "timeout"
    for k in range(t + 1, last + 1):
        o, h, lo, c = open_[k], high[k], low[k], close[k]
        # Corrupt bar in the walk voids the outcome (an inf high used
        # to mint a target fill; a NaN timeout close booked NaN R).
        # An exit on an earlier sound bar still books.
        if not all(math.isfinite(v) and v > 0 for v in (o, h, lo, c)) \
                or h < lo or not lo <= o <= h or not lo <= c <= h:
            return None
        if d == 1:
            if lo <= stop:                # stop first — wins ties
                exit_price = stop if o > stop else o
                exit_idx, reason = k, "stop"
                break
            if h >= target:
                exit_price = target if o < target else o
                exit_idx, reason = k, "target"
                break
        else:
            if h >= stop:
                exit_price = stop if o < stop else o
                exit_idx, reason = k, "stop"
                break
            if lo <= target:
                exit_price = target if o > target else o
                exit_idx, reason = k, "target"
                break
    else:
        if _fin_pos(exit_price) is None:
            return None

    r_gross = d * (exit_price - entry) / risk
    cost_r = cost_f / risk
    target_r = d * (target - entry) / risk
    if not all(math.isfinite(v) and abs(v) <= 1e6
               for v in (r_gross - cost_r, cost_r, target_r)):
        # Non-finite (or astronomically finite) R is corrupt
        # geometry, not a measured outcome.
        return None
    return ScalpOutcome(
        signal=sig, entry_index=t + 1, exit_index=exit_idx,
        exit_reason=reason, r_net=float(r_gross - cost_r),
        hold_bars=exit_idx - t,
        cost_r=float(cost_r),
        target_r=float(target_r))
