"""Fib-continuation extension-target variants (measurement, 2026-12-12).

The owner-method lane measured the fib entry (impulse, retracement
holds 61.8%, M5 BOS continuation) at 67.4% win but median target
only 0.41R: entry works, target (impulse extreme) too close.  This
module measures labelled TARGET variants on the SAME entries; the
entry construction in owner_method.py is untouched.

Pre-declared variants (fixed before measuring):
  control    target = impulse extreme B (original).
  ext1272    A + 1.272*(B-A)  (= B + 0.272*impulse leg, signed).
  ext1618    A + 1.618*(B-A)  (= B + 0.618*impulse leg, signed).
  structural nearest confirmed M15 fractal swing (2-bar) beyond B
             in trade direction, swing bar within the 200 M15 bars
             before the trigger and confirmed by the trigger bar
             (swing_idx + 2 <= trigger_idx).  Unavailable entries
             are excluded from this variant only (n reported, and
             control is also reported on that subset).
  ladder     50% at B, 50% runner to ext1618; stop UNCHANGED after
             the partial (no breakeven move — that would be another
             variant); spread charged once.

Mechanics match the original lane exactly: entry at M15 trigger-bar
close, exits from next bar, same-bar stop-first, timeout 96 M15
bars, spread $0.24 charged as spread/risk in R.  Single-target
variants reuse owner_method.simulate with only the target swapped.
"""
from __future__ import annotations

import math

import numpy as np

from goldenswing.playbooks.common import _float_array
from goldenswing.playbooks.owner_method import SPREAD_GOLD, Trigger

STRUCT_LOOKBACK = 200


_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _exact_dir(value) -> int:
    if type(value) not in _EXACT_INTS:
        return 0
    out = int(value)
    return out if out in (1, -1) else 0


def impulse_leg(t: Trigger) -> float:
    """Impulse leg |B-A| recovered from the trigger's stored zone.

    owner_method fib triggers store zone=(lvl618, lvl236) and
    target=B, with lvl618 = B - direction*0.618*leg.  Junk
    geometry is NaN, never a fabricated leg (play7b).
    """
    d = _exact_dir(getattr(t, "direction", None))
    target = _strict(getattr(t, "target", None))
    try:
        lvl618 = _strict(t.zone[0])
    except (TypeError, IndexError, KeyError):
        lvl618 = None
    if d == 0 or target is None or lvl618 is None \
            or target <= 0 or lvl618 <= 0:
        return float("nan")
    leg = d * (target - lvl618) / 0.618
    return leg if math.isfinite(leg) and leg > 0 else float("nan")


def extension_target(t: Trigger, ratio: float) -> float:
    """A + ratio*(B-A), signed: B + direction*(ratio-1)*leg."""
    d = _exact_dir(getattr(t, "direction", None))
    target = _strict(getattr(t, "target", None))
    ratio_v = _strict(ratio)
    leg = impulse_leg(t)
    if d == 0 or target is None or ratio_v is None \
            or not 1.0 < ratio_v <= 3.0 \
            or not math.isfinite(leg):
        return float("nan")
    out = target + d * (ratio_v - 1.0) * leg
    return out if math.isfinite(out) and out > 0 else float("nan")


def structural_target(t: Trigger, swing_list: list) -> float | None:
    """Nearest confirmed fractal swing beyond B in trade direction."""
    d = _exact_dir(getattr(t, "direction", None))
    target = _strict(getattr(t, "target", None))
    idx_t = getattr(t, "index", None)
    if d == 0 or target is None or isinstance(
            idx_t, (bool, np.bool_)) or not isinstance(
            idx_t, (int, np.integer)):
        return None
    if type(swing_list) not in (list, tuple):
        return None
    best = None
    for row in swing_list[:100000]:
        try:
            idx, price, kind = row
        except (TypeError, ValueError):
            continue
        price = _strict(price)
        if type(idx) not in _EXACT_INTS or int(idx) < 0 \
                or price is None or price <= 0 \
                or _exact_dir(kind) != d:
            continue
        if idx < int(idx_t) - STRUCT_LOOKBACK \
                or idx + 2 > int(idx_t):
            continue
        beyond = (price - target) * d
        if beyond <= 0:
            continue
        if best is None or beyond < (best - target) * d:
            best = price
    return best


def _strict(x) -> float | None:
    # Exact scalars only (round10): a lying float subclass
    # fabricated the bar/price its stored value denied.
    if type(x) not in _EXACT_NUMBERS:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) <= 10 ** 7 else None


def simulate_ladder(high, low, close, t: Trigger, t2: float,
                    spread: float = SPREAD_GOLD,
                    timeout: int = 96, open_=None) -> dict | None:
    """50% at t.target (impulse extreme), 50% runner to t2.

    Same-bar stop-first throughout: a bar touching the stop exits
    whatever remains at the stop, even if it also touches a target.
    A bar touching both targets (no stop) fills both; a gap
    through a target fills at the open when opens are supplied.

    Strict (geo4): t2 must lie beyond the partial target (a
    behind/at-entry t2 used to book "both_targets" on the first
    favourable bar); a corrupt bar in the walk voids the outcome
    (an inf high minted both fills); and a horizon truncated by
    the data end is UNMEASURED (None), never booked as a timeout
    at whatever bar the data happened to stop.
    """
    d = getattr(t, "direction", None)
    entry = _strict(getattr(t, "entry", None))
    stop = _strict(getattr(t, "stop", None))
    target = _strict(getattr(t, "target", None))
    t2_v = _strict(t2)
    spread_v = _strict(spread)
    idx = getattr(t, "index", None)
    if type(d) not in _EXACT_INTS \
            or int(d) not in (1, -1) \
            or entry is None or stop is None or target is None \
            or t2_v is None or spread_v is None or spread_v < 0 \
            or min(entry, stop, target, t2_v) <= 0 \
            or type(idx) not in _EXACT_INTS or int(idx) < 0 \
            or type(timeout) not in _EXACT_INTS \
            or not 1 <= int(timeout) <= 100000:
        return None
    d, idx, timeout = int(d), int(idx), int(timeout)
    risk = (entry - stop) * d
    if risk <= max(1e-7, abs(entry) * 1e-10):
        return None  # stop on the wrong side / epsilon risk
    if (target - entry) * d <= 0 or (t2_v - target) * d <= 0:
        return None  # partial behind entry, or runner not beyond it
    try:
        n = len(close)
        if len(high) != n or len(low) != n \
                or (open_ is not None and len(open_) != n):
            return None
    except TypeError:
        return None
    if idx + 1 >= n:
        return None
    cost_r = spread_v / risk
    t1_r = (target - entry) * d / risk
    partial = False
    partial_r = t1_r
    end = min(n, idx + 1 + timeout)
    for j in range(idx + 1, end):
        vals = [_strict(high[j]), _strict(low[j]), _strict(close[j])]
        open_v = _strict(open_[j]) if open_ is not None else None
        if any(v is None or v <= 0 for v in vals) \
                or (open_ is not None
                    and (open_v is None or open_v <= 0)):
            return None  # corrupt bar in the walk: unmeasured
        hh, ll, cc = vals
        if open_v is not None and not (
                0.5 * entry <= open_v <= 2.0 * entry):
            return None  # foreign-scale gap bar (round12)
        body_hi = max(cc, open_v) if open_v is not None else cc
        body_lo = min(cc, open_v) if open_v is not None else cc
        if hh < body_hi or ll > body_lo:
            return None  # impossible bar
        stopped = ll <= stop if d > 0 else hh >= stop
        if stopped:
            fill = stop
            if open_v is not None:  # gap through stop fills at open
                fill = min(open_v, stop) if d > 0 else max(open_v, stop)
            stop_r = (fill - entry) * d / risk
            r = (0.5 * partial_r + 0.5 * stop_r) if partial else stop_r
            return {"r": float(r - cost_r), "exit": j,
                    "why": "partial_stop" if partial else "stop"}
        hit2 = hh >= t2_v if d > 0 else ll <= t2_v
        if hit2:
            fill2 = t2_v if open_v is None else (
                max(open_v, t2_v) if d > 0 else min(open_v, t2_v))
            t2_r = (fill2 - entry) * d / risk
            if not partial:
                fill1 = target if open_v is None else (
                    max(open_v, target) if d > 0
                    else min(open_v, target))
                partial_r = (fill1 - entry) * d / risk
            return {"r": float(0.5 * partial_r + 0.5 * t2_r - cost_r),
                    "exit": j, "why": "both_targets"}
        hit1 = hh >= target if d > 0 else ll <= target
        if hit1 and not partial:
            partial = True
            if open_v is not None:
                fill1 = (max(open_v, target) if d > 0
                         else min(open_v, target))
                partial_r = (fill1 - entry) * d / risk
    if end < idx + 1 + timeout:
        return None  # truncated horizon: unmeasured, not a timeout
    last_close = _strict(close[end - 1])
    if last_close is None:
        return None
    last_r = (last_close - entry) * d / risk
    r = (0.5 * partial_r + 0.5 * last_r) if partial else last_r
    return {"r": float(r - cost_r), "exit": end - 1,
            "why": "partial_timeout" if partial else "timeout"}

def excursions(high, low, t: Trigger, exit_idx: int) -> tuple[float, float]:
    """(MAE_R, MFE_R) magnitudes over bars entry+1..exit inclusive."""
    d = _exact_dir(getattr(t, "direction", None))
    entry, stop = _strict(getattr(t, "entry", None)), \
        _strict(getattr(t, "stop", None))
    idx = getattr(t, "index", None)
    # Total + sound (round10): junk arrays raised, string bars
    # coerced, and a wrong-side stop booked excursions for a
    # trade that never existed.
    h_arr, l_arr = _float_array(high), _float_array(low)
    if h_arr is None or l_arr is None:
        return 0.0, 0.0
    if d == 0 or entry is None or stop is None \
            or entry <= 0 or stop <= 0 \
            or (entry - stop) * d <= max(1e-7, entry * 1e-10) \
            or type(idx) not in _EXACT_INTS \
            or type(exit_idx) not in _EXACT_INTS \
            or len(h_arr) != len(l_arr) \
            or not 0 <= int(idx) < int(exit_idx) < len(h_arr):
        return 0.0, 0.0
    risk = abs(entry - stop)
    seg_h = h_arr.astype(float)[int(idx) + 1:int(exit_idx) + 1]
    seg_l = l_arr.astype(float)[int(idx) + 1:int(exit_idx) + 1]
    if not (np.isfinite(seg_h).all() and np.isfinite(seg_l).all()
            and (seg_h > 0).all() and (seg_l > 0).all()
            and (seg_h >= seg_l).all()
            and (seg_l >= 0.5 * entry).all()
            and (seg_h <= 2.0 * entry).all()):
        return 0.0, 0.0  # foreign-scale segment (round12)
    if len(seg_h) == 0 or risk <= 0:
        return 0.0, 0.0
    if d > 0:
        mfe = (seg_h.max() - entry) / risk
        mae = (entry - seg_l.min()) / risk
    else:
        mfe = (entry - seg_l.min()) / risk
        mae = (seg_h.max() - entry) / risk
    return float(max(mae, 0.0)), float(max(mfe, 0.0))


_KNOWN_WHY = frozenset({
    "stop", "partial_stop", "target", "both_targets",
    "timeout", "partial_timeout", "data_end", "open",
    "invalidation", "trail", "choch", "horizon"})


def _why_bucket(why) -> str:
    return why if type(why) is str and why in _KNOWN_WHY \
        else "other"


def variant_stats(rows: list[dict]) -> dict:
    """rows: dicts with r, tgt_r, mae_r, mfe_r, session, in entry
    order.  H1/H2 = first/second half by count (original lane's
    definition)."""
    # Aliased duplicate rows are one trade replayed, not n
    # independent trades; absurd R / negative excursions /
    # newline-secret why text are corrupt rows, absent whole
    # (round10).
    clean, seen_ids = [], set()
    if type(rows) in (list, tuple):
        for x in rows[:100000]:
            if id(x) in seen_ids or type(x) is not dict:
                continue
            seen_ids.add(id(x))
            vals = {k: _strict(x.get(k))
                    for k in ("r", "tgt_r", "mae_r", "mfe_r")}
            why = x.get("why")
            if None in vals.values() \
                    or abs(vals["r"]) > 1000.0 \
                    or not 0 <= vals["tgt_r"] <= 1000.0 \
                    or not 0 <= vals["mae_r"] <= 1000.0 \
                    or not 0 <= vals["mfe_r"] <= 1000.0 \
                    or x.get("session") not in (
                        "asia", "london", "overlap",
                        "newyork", "off") \
                    or type(why) is not str or not why \
                    or len(why) > 64 \
                    or any(ord(ch) < 32 for ch in why):
                continue
            clean.append({**x, **vals})
    rows = clean
    if not rows:
        return {"n": 0}
    r = np.array([x["r"] for x in rows], dtype=float)
    half = len(rows) // 2

    def cell(rs):
        if not rs:
            return {"n": 0}
        a = np.array([x["r"] for x in rs], dtype=float)
        w, lo_ = a[a > 0], a[a < 0]
        return {"n": len(rs),
                "win": round(float((a > 0).mean()), 3),
                "exp": round(float(a.mean()), 3),
                "pf": round(float(w.sum() / abs(lo_.sum())), 2)
                if len(lo_) else None}

    return {
        **cell(rows),
        "total_r": round(float(r.sum()), 1),
        "median_tgt_r": round(float(np.median(
            [x["tgt_r"] for x in rows])), 3),
        "mean_tgt_r": round(float(np.mean(
            [x["tgt_r"] for x in rows])), 3),
        "h1": cell(rows[:half]),
        "h2": cell(rows[half:]),
        "sessions": {s: cell([x for x in rows if x["session"] == s])
                     for s in ["asia", "london", "overlap",
                               "newyork", "off"]},
        "mae_r_median": round(float(np.median(
            [x["mae_r"] for x in rows])), 3),
        "mae_r_mean": round(float(np.mean(
            [x["mae_r"] for x in rows])), 3),
        "mfe_r_median": round(float(np.median(
            [x["mfe_r"] for x in rows])), 3),
        "mfe_r_mean": round(float(np.mean(
            [x["mfe_r"] for x in rows])), 3),
        # Unknown why text is bucketed, never echoed: a
        # secret-shaped why journalled verbatim (round11).
        "why": {w: sum(1 for x in rows
                       if _why_bucket(x["why"]) == w)
                for w in sorted({_why_bucket(x["why"])
                                 for x in rows})},
    }
