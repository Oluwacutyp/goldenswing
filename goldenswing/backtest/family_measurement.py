"""Per-family measurement for the GoldenSwing REAL strategy
program (the Nina bar: MFE/MAE, target-reach rates, realized
vs potential R — per family, per arm).

Pure functions over a simulated candidate list: the measurement
is computed from BAR RANGES (attainable excursion), not closes —
a target is "reached" when a bar's high/low touched it intrabar,
and MFE/MAE are the best/worst excursion the trade ever offered
while held.  Risk mirrors ``simulate_signal_v2``'s buffered-stop
risk from the ACTUAL fill (the next bar's open): the stop is the
signal's invalidation less one 0.25-ATR buffer in the trade
direction (the harness default), so the R multiples here agree
with the outcome's own ``r_net``.

A measurement is None when the outcome carries no usable risk
(a fill on the stop, a missing frame) — unmeasured, never
guessed.  Nothing here touches a broker, a journal, or a
playbook: the slices call it from their measurement scripts and
Pass 9 grading can import it.
"""
from __future__ import annotations

import math

#: The harness's standing stop buffer (``ExitConfig.
#: stop_buffer_atr`` default) — the buffered stop the outcome's
#: own risk is measured on.
STOP_BUFFER_ATR = 0.25


def _harness_risk(*, fill: float, invalidation: float,
                  direction: int, atr: float) -> float | None:
    """The buffered-stop risk from the actual fill, in price
    units — ``simulate_signal_v2``'s construction (``stop0 =
    invalidation - direction * 0.25 * atr``; ``risk = (fill -
    stop0) * direction``).  None when the numbers do not form
    a risk (unreadable, non-finite, or the fill sits on the
    stop)."""
    try:
        fill_f = float(fill)
        inv_f = float(invalidation)
        atr_f = float(atr)
        d = int(direction)
    except (TypeError, ValueError):
        return None
    if d not in (1, -1):
        return None
    if not (math.isfinite(fill_f) and math.isfinite(inv_f)
            and math.isfinite(atr_f)):
        return None
    if atr_f <= 0:
        return None
    stop0 = inv_f - d * STOP_BUFFER_ATR * atr_f
    risk = (fill_f - stop0) * d
    if risk <= 0:
        return None
    return float(risk)


def measure_outcome(df, cand) -> dict | None:
    """One simulated candidate's per-trade measurement.

    ``df`` is the trigger frame the outcome was simulated on;
    ``cand`` carries ``.outcome`` (a harness ``Outcome``) and
    ``.playbook``.  Returns ``{"playbook", "signal_index",
    "entry_index", "exit_index", "exit_reason", "risk",
    "mfe_r", "mae_r", "tp1_reached", "tp2_reached",
    "realized_r", "potential_r"}`` — MFE/MAE in R over the
    outcome's hold window ``[entry_index, exit_index]`` from
    bar high/low, TP reach from the signal's own first/second
    targets touched intrabar, realized R the outcome's
    ``r_net``, potential R the MFE (the best the trade ever
    offered).  None when the risk cannot be formed.
    """
    oc = getattr(cand, "outcome", None)
    if oc is None:
        return None
    sig = getattr(oc, "signal", None)
    if sig is None or df is None:
        return None
    try:
        entry_idx = int(oc.entry_index)
        exit_idx = int(oc.exit_index)
        d = int(sig.direction)
    except (TypeError, ValueError):
        return None
    if d not in (1, -1):
        return None
    if entry_idx < 0 or exit_idx < entry_idx \
            or entry_idx >= len(df) or exit_idx >= len(df):
        return None
    try:
        opens = df["open"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
    except (KeyError, TypeError, ValueError):
        return None
    fill = float(opens[entry_idx])
    risk = _harness_risk(fill=fill,
                         invalidation=sig.invalidation,
                         direction=d, atr=sig.atr)
    if risk is None:
        return None
    window_high = highs[entry_idx:exit_idx + 1]
    window_low = lows[entry_idx:exit_idx + 1]
    if d > 0:
        mfe = float(max(0.0, (window_high.max() - fill) / risk))
        mae = float(max(0.0, (fill - window_low.min()) / risk))
    else:
        mfe = float(max(0.0, (fill - window_low.min()) / risk))
        mae = float(max(0.0, (window_high.max() - fill) / risk))
    targets = [float(t) for t in (sig.targets or [])]
    tp1 = targets[0] if targets else None
    tp2 = targets[1] if len(targets) > 1 else None

    def _reached(level):
        if level is None:
            return False
        if d > 0:
            return bool((window_high >= level).any())
        return bool((window_low <= level).any())

    return {
        "playbook": getattr(cand, "playbook", None),
        "signal_index": int(sig.index),
        "entry_index": entry_idx,
        "exit_index": exit_idx,
        "exit_reason": str(oc.exit_reason),
        "risk": float(risk),
        "mfe_r": mfe,
        "mae_r": mae,
        "tp1_reached": _reached(tp1),
        "tp2_reached": _reached(tp2),
        "realized_r": float(oc.r_net),
        "potential_r": mfe,
    }


def summarize_family(rows) -> dict:
    """Aggregate one family's per-trade measurements: mean
    MFE/MAE, TP1/TP2 reach rates, realized vs potential R.
    Empty input aggregates to zeros, never a guess."""
    rows = [dict(r) for r in (rows or [])]
    n = len(rows)
    if n == 0:
        return {"n": 0, "mean_mfe_r": 0.0, "mean_mae_r": 0.0,
                "tp1_reach": 0.0, "tp2_reach": 0.0,
                "realized_r": 0.0, "potential_r": 0.0}
    return {
        "n": n,
        "mean_mfe_r": sum(r["mfe_r"] for r in rows) / n,
        "mean_mae_r": sum(r["mae_r"] for r in rows) / n,
        "tp1_reach": sum(1 for r in rows if r["tp1_reached"]) / n,
        "tp2_reach": sum(1 for r in rows if r["tp2_reached"]) / n,
        "realized_r": sum(r["realized_r"] for r in rows),
        "potential_r": sum(r["potential_r"] for r in rows),
    }
