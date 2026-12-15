"""Trend management exit organ — trail behind HL/LH, exit on CHoCH.

Owner material (2026-12-12): trend following exits trail the stop
behind new higher lows / lower highs and exit when structure breaks
(CHoCH against the trend).  The trend lane measured these exits in
``playbooks/trend_following.simulate_exit`` (modes ``trail`` /
``choch`` / ``trail_choch``); this organ is the SAME rules as a live
management mode sleeves opt into, so the live system is the measured
system — never a fixed-target approximation of it:

- trail: stop candidate = last CONFIRMED swing low (long) / swing
  high (short) ∓ 0.10 ATR, applied only when it tightens.  A swing
  (fractal w=2) is knowable only 2 bars after it prints — causal,
  exactly as TrendContext's last_hi/last_lo.
- choch: close through the last confirmed swing against the
  position exits at that close, only after the entry bar + 2
  (simulate_exit's ``j > i + 2`` guard).
- trail_choch: both.

Opt-in: a candidate declares ``trend_management={"mode": ...}`` in
its live_context; placement then carries no broker TP and no ladder
banking (the measured shapes have no fixed target), and the
bar-close management pass enacts this organ on the position's own
clock, journaling every trail move and exit reason.  Pure verdicts
here; the runner enacts.  Risk guards are untouched: the trail only
ever tightens, the CHoCH exit only ever closes.
"""
from __future__ import annotations

import math

import numpy as np

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.owner_method import swings

MODES = ("trail", "choch", "trail_choch")


def _pos(value) -> float | None:
    """Positive finite float or None — bool/str/NaN/inf absent."""
    if isinstance(value, (bool, str, bytes)):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and out > 0 else None


def _frame_arrays(frame):
    """(high, low, close) float arrays or None: a corrupt frame
    (missing columns, string cells, non-frame) is unreadable,
    never a raise into the management pass (book4b audit)."""
    try:
        if frame is None or len(frame) < 1:
            return None
        arrays = tuple(frame[col].to_numpy(float)
                       for col in ("high", "low", "close"))
    except Exception:  # noqa: BLE001 — any corrupt shape is absent
        return None
    if len({len(a) for a in arrays}) != 1:
        return None
    return arrays
TRAIL_BUFFER_ATR = 0.10
CHOCH_MIN_BARS = 3  # exit bar j must satisfy j > entry + 2


def confirmed_swings(frame) -> tuple[np.ndarray, np.ndarray]:
    """(last_hi, last_lo) per bar, confirmed-swings only — the same
    causal state TrendContext builds for the measurement."""
    arrays = _frame_arrays(frame)
    if arrays is None:
        return np.array([]), np.array([])
    h, lo = arrays[0], arrays[1]
    last_hi = np.full(len(h), np.nan)
    last_lo = np.full(len(h), np.nan)
    hi = lo_ = np.nan
    sw = swings(h, lo)
    si = 0
    for i in range(len(h)):
        while si < len(sw) and sw[si][0] + 2 <= i:
            _idx, price, kind = sw[si]
            if kind > 0:
                hi = price
            else:
                lo_ = price
            si += 1
        last_hi[i] = hi
        last_lo[i] = lo_
    return last_hi, last_lo


def evaluate(frame, *, direction: int, current_stop: float,
             mode: str, bars_since_entry: int) -> dict:
    """One bar-close verdict for an opted-in position.

    ``frame`` is the position clock's frame ending at the just-closed
    bar.  Returns {action: hold|trail|exit, mode, new_stop, swing,
    close, atr, reason} — journal-ready facts, no broker contact.
    Fail-closed to hold: unknown mode, thin frame or unmeasurable
    swing/ATR never moves a stop and never exits.
    """
    # Strict reads (book4b audit): int(True)/int("1") acted as a
    # long, int("10") armed the CHoCH exit, and a junk
    # current_stop (-5 / True / "95") trailed off a stop nobody
    # read — that move can widen the owner's real stop.
    d = direction if isinstance(direction, int) \
        and not isinstance(direction, bool) \
        and direction in (1, -1) else 0
    bars_held = bars_since_entry \
        if isinstance(bars_since_entry, int) \
        and not isinstance(bars_since_entry, bool) else -1
    cur_stop = _pos(current_stop)
    out = {"action": "hold", "mode": str(mode), "new_stop": None,
           "swing": None, "close": None, "atr": None,
           "reason": ""}
    if mode not in MODES or d == 0:
        out["reason"] = f"unknown trend management mode {mode!r}"
        return out
    if cur_stop is None:
        out["reason"] = "current stop unreadable: hold"
        return out
    arrays = _frame_arrays(frame)
    if arrays is None or len(arrays[0]) < 10:
        out["reason"] = "frame too thin to read structure"
        return out
    h, lo, c = arrays
    atr = atr_series(h, lo, c)
    last_hi, last_lo = confirmed_swings(frame)
    swing = float(last_lo[-1] if d > 0 else last_hi[-1])
    close = float(c[-1])
    a = float(atr[-1])
    out.update(close=close if math.isfinite(close) else None,
               atr=a if math.isfinite(a) else None,
               swing=swing if math.isfinite(swing) else None)
    if not math.isfinite(swing) or swing <= 0:
        out["reason"] = "no confirmed swing against the position yet"
        return out
    if not math.isfinite(close) or close <= 0:
        out["reason"] = "corrupt close: structure unmeasurable"
        return out
    if mode in ("choch", "trail_choch") \
            and bars_held >= CHOCH_MIN_BARS \
            and ((d > 0 and close < swing)
                 or (d < 0 and close > swing)):
        out["action"] = "exit"
        out["reason"] = (
            f"CHoCH against trend: close {close:.2f} through last "
            f"{'HL' if d > 0 else 'LH'} {swing:.2f}")
        return out
    if mode in ("trail", "trail_choch") and math.isfinite(a) and a > 0:
        cand = swing - TRAIL_BUFFER_ATR * a if d > 0 \
            else swing + TRAIL_BUFFER_ATR * a
        cur = cur_stop
        if _pos(cand) is None:
            out["reason"] = "trail candidate unreadable"
            return out
        if (d > 0 and cand > cur) or (d < 0 and cand < cur):
            out["action"] = "trail"
            out["new_stop"] = float(cand)
            out["reason"] = (
                f"trail behind {'HL' if d > 0 else 'LH'} "
                f"{swing:.2f} - 0.10 ATR: stop {cur:.2f} -> "
                f"{cand:.2f}")
            return out
        out["reason"] = "trail candidate does not tighten"
        return out
    out["reason"] = "structure intact"
    return out
