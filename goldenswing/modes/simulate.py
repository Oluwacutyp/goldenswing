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
from decimal import Decimal
from fractions import Fraction

import pandas as pd

from ..backtest.harness import (
    Outcome,
    _atr_buffer,
    _dir_ok,
    _fin,
    _frame_arrays,
    _friction_ok,
    _int_ok,
    _pos,
    _risk_ok,
    _snapshot_signal,
    _targets,
)
from ..golden.detector import GoldenSignal
from ..intelligence.data import plain_tz


@dataclass
class ScalpOutcome(Outcome):
    cost_r: float = 0.0     # cost / risk-per-unit for this trade
    target_r: float = 0.0   # reward-to-risk of the pool target


def _exact_num(v):
    """Exact Decimal/Fraction dress -> plain float/int; every
    other shape passes through to the harness seams unchanged
    (they already judge numpy scalars and lying subclasses)."""
    if type(v) is Decimal:
        return float(v) if v.is_finite() else None
    if type(v) is Fraction:
        try:
            return float(v)
        except OverflowError:
            return None
    return v


def _fin_pos(v) -> float | None:
    # Real numbers only: a string target ("102.0") or bool is corrupt
    # geometry, never coerced into a price.
    f = _fin(v)
    return f if f is not None and f > 0 else None


def simulate_scalp(df: pd.DataFrame, sig: GoldenSignal, horizon: int = 8,
                   cost: float = 0.45, stop_buffer_atr: float = 0.25
                   ) -> ScalpOutcome | None:
    # Shared harness seams (bt6a): scalp previously re-implemented
    # degenerate checks and missed truncated-horizon timeouts,
    # behind-entry pool re-planning, friction (cost >> risk booked
    # -451R), negative buffered stops, corrupt signal bars, clock
    # gaps and lying subclasses.  One seam, same law as swing.
    if type(df) is not pd.DataFrame \
            or type(df.index) is not pd.DatetimeIndex \
            or not plain_tz(df.index.tz) or df.index.hasnans:
        # The clock is part of the geometry: a naive/RangeIndex
        # clock is fabricated.  Absent, never simulated.
        return None
    # Clock + labels snapshot BEFORE any signal getter runs: a
    # flipping invalidation property swapping df.index mid-
    # simulation must not re-clock the judged bars (modes9c,
    # the harness _frame_snapshot doctrine).
    index = df.index.copy(deep=True)
    labels = [str.__str__(c) if isinstance(c, str) else c
              for c in df.columns]
    vol_arr = None
    vol_bad = False
    if "volume" in labels:
        if labels.count("volume") != 1:
            vol_bad = True
        else:
            _vol = df["volume"]
            if pd.api.types.is_bool_dtype(_vol.dtype) \
                    or pd.api.types.is_complex_dtype(_vol.dtype) \
                    or not pd.api.types.is_numeric_dtype(_vol.dtype):
                vol_bad = True
            else:
                vol_arr = _vol.to_numpy(dtype=float, copy=True)
    if len(df) and index.max() > pd.Timestamp.now(tz="UTC"):
        # Future-stamped bars are lookahead however they got
        # here; the data layer drops them, the simulator must
        # not mint outcomes from them directly (modes7a).
        return None
    try:
        _masked = any(
            c in df.columns
            and pd.api.types.is_extension_array_dtype(df[c].dtype)
            for c in ("open", "high", "low", "close"))
    except (AttributeError, TypeError, ValueError):
        _masked = True
    if _masked:
        # Masked/nullable extension columns dress pd.NA as a
        # price column (modes7a).
        return None
    arrs = _frame_arrays(df)
    t = _int_ok(getattr(sig, "index", None))
    d_raw = getattr(sig, "direction", None)
    hz_raw = _exact_num(horizon)
    if isinstance(hz_raw, float) and hz_raw.is_integer() \
            and type(horizon) in (Decimal, Fraction):
        hz_raw = int(hz_raw)
    hz = _int_ok(hz_raw)
    cost_f = _fin(_exact_num(cost))
    buffer_atr = _fin(_exact_num(stop_buffer_atr))
    kind_raw = getattr(sig, "kind", None)
    kind = str.__str__(kind_raw) if isinstance(kind_raw, str) \
        else kind_raw
    score = _fin(_exact_num(getattr(sig, "score", None)))
    if arrs is None or t is None or hz is None or hz < 1 \
            or hz > 1_000_000 \
            or kind not in ("continuation", "sweep_reversal") \
            or score is None or not 0.0 <= score <= 100.0 \
            or not _dir_ok(d_raw) or cost_f is None or cost_f < 0 \
            or cost_f > 10_000.0 \
            or buffer_atr is None or buffer_atr < 0 \
            or buffer_atr > 100.0 \
            or 0.0 < cost_f < 1e-4 \
            or 0.0 < buffer_atr < 1e-9:
        # Junk kind/score minted outcomes the detector never
        # emitted (score NaN snapshotted to 0); cost/buffer
        # outside the config vocabulary likewise (modes10b).
        # Epsilon cost/buffer underflows to a zero-cost outcome
        # reading as real-cost (modes7a; cost floor is the
        # harness _MIN_COST quote-precision law, modes9c);
        # exact 0 is honest.
        return None
    d = _int_ok(d_raw)
    n = len(df)
    if not (0 <= t < n - 1):
        return None
    open_, high, low, close, valid = arrs
    if not valid[t] or not valid[t + 1]:
        return None  # corrupt signal/entry bar: no signal, no fill
    # Present-but-corrupt volume in the examined walk
    # (modes8b: NaN/negative/fractional) is a corrupt bar;
    # the OHLC-only contract (no volume column) stays honest,
    # and corrupt volume past the horizon decides nothing.
    if vol_bad:
        return None
    if vol_arr is not None:
        _walk_end = min(t + hz, n - 1)
        _vols = vol_arr[t:_walk_end + 1]
        if not all(math.isfinite(float(v)) and 0.0 <= float(v)
                   <= 1e15 and float(v) == int(float(v))
                   for v in _vols):
            return None
    entry = float(open_[t + 1])
    if not 50.0 <= entry <= 1_000_000.0:
        # Foreign-scale tape (EURUSD 1.08, silver 30) in a gold
        # mode is not gold geometry however clean its bars are;
        # modern gold never prints under $50 (modes9c).
        return None
    invalidation = _pos(getattr(sig, "invalidation", None))
    if invalidation is None or not 50.0 <= invalidation <= 1_000_000.0:
        return None
    buffer = _atr_buffer(sig, buffer_atr)
    if buffer is None:
        return None  # corrupt ATR: no silent zero buffer
    stop = invalidation - d * buffer
    if stop <= 0:
        return None  # buffered stop at/below zero is not a price
    risk = (entry - stop) * d
    if not _risk_ok(risk, entry) or not _friction_ok(cost_f, risk):
        return None
    # Behind/at-entry pools are spent geometry: refuse, never
    # re-plan to a farther pool the signal did not declare first.
    targets = _targets(sig, entry, d)
    if not targets or any(not 50.0 <= p <= 1_000_000.0
                          for p in targets):
        return None  # no mapped pool ahead — no scalp target
    target = float(min(targets, key=lambda p: abs(p - entry)))
    if abs(target - entry) < 0.01 - 1e-9:
        # A sub-cent pool is not a quoted gold price: booking a
        # target fill on it fabricates the exit (feed11b).
        return None
    last = min(t + hz, n - 1)
    if last > t:
        gaps = index[t + 1:last + 1] - index[t:last]
        if len(gaps) and gaps.max() > pd.Timedelta(days=4):
            return None  # clock hole read as adjacent bars
    # A present real timestamp must be the signal bar's stamp.
    # (Non-timestamp placeholders carry no clock claim here; the
    # swing harness is stricter for its own callers.)  A string
    # that PARSES as a timestamp is a clock claim too: a signal
    # stamped 1999 simulated on a 2024 bar is misattributed
    # geometry (modes6a).  Compare plain ns values, never a
    # lying Timestamp subclass's __eq__.
    stamp = getattr(sig, "timestamp", None)
    if stamp is not None:
        if isinstance(stamp, str):
            try:
                ts = pd.Timestamp(str.__str__(stamp))
            except (ValueError, TypeError, OverflowError):
                ts = None       # placeholder, no clock claim
        else:
            try:
                ts = pd.Timestamp(stamp)
            except (ValueError, TypeError, OverflowError):
                return None
        if ts is not None:
            bar = index[t]
            if pd.isna(ts):
                return None
            if ts.tzinfo is None and bar.tzinfo is not None:
                ts = ts.tz_localize("UTC")
            elif ts.tzinfo is not None and bar.tzinfo is None:
                ts = ts.tz_convert("UTC").tz_localize(None)
            if int(ts.value) != int(bar.value):
                return None

    exit_price, exit_idx, reason = float(close[last]), last, "timeout"
    for k in range(t + 1, last + 1):
        if not valid[k]:
            return None  # corrupt bar in the walk voids the outcome
        o, h, lo = open_[k], high[k], low[k]
        if not all(50.0 <= float(v) <= 1_000_000.0
                   for v in (o, h, lo, close[k])):
            # A foreign-scale print in the examined walk is a
            # corrupt bar, never a stop/target fill (feed12b).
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
        if last < t + hz:
            return None  # truncated horizon: unmeasured, not timeout
        exit_price, exit_idx, reason = float(close[last]), last, "timeout"

    r_gross = d * (exit_price - entry) / risk
    cost_r = cost_f / risk
    target_r = d * (target - entry) / risk
    if not all(math.isfinite(v) and abs(v) <= 1e6
               for v in (r_gross - cost_r, cost_r, target_r)):
        return None
    return ScalpOutcome(
        signal=_snapshot_signal(sig, t, d, invalidation, targets),
        entry_index=t + 1, exit_index=exit_idx,
        exit_reason=reason, r_net=float(r_gross - cost_r),
        hold_bars=exit_idx - t,
        r_gross=float(r_gross), r_risk_usd=float(risk),
        precharged_spread_usd=float(cost_f),
        cost_r=float(cost_r),
        target_r=float(target_r))
