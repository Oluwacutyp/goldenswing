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

import numpy as np

from goldenswing.playbooks.owner_method import SPREAD_GOLD, Trigger

STRUCT_LOOKBACK = 200


def impulse_leg(t: Trigger) -> float:
    """Impulse leg |B-A| recovered from the trigger's stored zone.

    owner_method fib triggers store zone=(lvl618, lvl236) and
    target=B, with lvl618 = B - direction*0.618*leg.
    """
    lvl618 = t.zone[0]
    return t.direction * (t.target - lvl618) / 0.618


def extension_target(t: Trigger, ratio: float) -> float:
    """A + ratio*(B-A), signed: B + direction*(ratio-1)*leg."""
    return t.target + t.direction * (ratio - 1.0) * impulse_leg(t)


def structural_target(t: Trigger, swing_list: list) -> float | None:
    """Nearest confirmed fractal swing beyond B in trade direction."""
    best = None
    for idx, price, kind in swing_list:
        if idx < t.index - STRUCT_LOOKBACK or idx + 2 > t.index:
            continue
        if kind != t.direction:
            continue
        beyond = (price - t.target) * t.direction
        if beyond <= 0:
            continue
        if best is None or beyond < (best - t.target) * t.direction:
            best = price
    return best


def simulate_ladder(high, low, close, t: Trigger, t2: float,
                    spread: float = SPREAD_GOLD,
                    timeout: int = 96, open_=None) -> dict | None:
    """50% at t.target (impulse extreme), 50% runner to t2.

    Same-bar stop-first throughout: a bar touching the stop exits
    whatever remains at the stop, even if it also touches a target.
    A bar touching both targets (no stop) fills both.
    """
    risk = abs(t.entry - t.stop)
    if risk <= 0 or t.index + 1 >= len(close):
        return None
    if (t.target - t.entry) * t.direction <= 0:
        return None
    cost_r = spread / risk
    t1_r = (t.target - t.entry) * t.direction / risk
    t2_r = (t2 - t.entry) * t.direction / risk
    partial = False
    end = min(len(close), t.index + 1 + timeout)
    for j in range(t.index + 1, end):
        stopped = low[j] <= t.stop if t.direction > 0 \
            else high[j] >= t.stop
        if stopped:
            fill = t.stop
            if open_ is not None:  # gap through stop fills at open
                fill = min(float(open_[j]), t.stop) \
                    if t.direction > 0 else max(float(open_[j]), t.stop)
            stop_r = (fill - t.entry) * t.direction / risk
            r = (0.5 * t1_r + 0.5 * stop_r) if partial else stop_r
            return {"r": float(r - cost_r), "exit": j,
                    "why": "partial_stop" if partial else "stop"}
        hit2 = high[j] >= t2 if t.direction > 0 else low[j] <= t2
        if hit2:
            return {"r": float(0.5 * t1_r + 0.5 * t2_r - cost_r),
                    "exit": j, "why": "both_targets"}
        hit1 = high[j] >= t.target if t.direction > 0 \
            else low[j] <= t.target
        if hit1:
            partial = True
    last_r = (close[end - 1] - t.entry) * t.direction / risk
    r = (0.5 * t1_r + 0.5 * last_r) if partial else last_r
    return {"r": float(r - cost_r), "exit": end - 1,
            "why": "partial_timeout" if partial else "timeout"}


def excursions(high, low, t: Trigger, exit_idx: int) -> tuple[float, float]:
    """(MAE_R, MFE_R) magnitudes over bars entry+1..exit inclusive."""
    risk = abs(t.entry - t.stop)
    seg_h = high[t.index + 1:exit_idx + 1]
    seg_l = low[t.index + 1:exit_idx + 1]
    if len(seg_h) == 0 or risk <= 0:
        return 0.0, 0.0
    if t.direction > 0:
        mfe = (seg_h.max() - t.entry) / risk
        mae = (t.entry - seg_l.min()) / risk
    else:
        mfe = (t.entry - seg_l.min()) / risk
        mae = (seg_h.max() - t.entry) / risk
    return float(max(mae, 0.0)), float(max(mfe, 0.0))


def variant_stats(rows: list[dict]) -> dict:
    """rows: dicts with r, tgt_r, mae_r, mfe_r, session, in entry
    order.  H1/H2 = first/second half by count (original lane's
    definition)."""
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
        "why": {w: sum(1 for x in rows if x["why"] == w)
                for w in sorted({x["why"] for x in rows})},
    }
