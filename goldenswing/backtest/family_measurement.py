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
    from .harness import _dir_ok, _pos
    fill_f, inv_f, atr_f = _pos(fill), _pos(invalidation), _pos(atr)
    if fill_f is None or inv_f is None or atr_f is None \
            or not _dir_ok(direction):
        return None
    d = int(direction)
    if (fill_f - inv_f) * d <= 0:
        return None  # invalidation already through the fill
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
    from .harness import _dir_ok, _fin, _frame_arrays, _int_ok, _targets
    entry_idx = _int_ok(getattr(oc, "entry_index", None))
    exit_idx = _int_ok(getattr(oc, "exit_index", None))
    sig_idx = _int_ok(getattr(sig, "index", None))
    realized = _fin(getattr(oc, "r_net", None))
    if entry_idx is None or exit_idx is None or sig_idx is None \
            or realized is None or not _dir_ok(sig.direction):
        return None
    d = int(sig.direction)
    if entry_idx <= sig_idx or exit_idx < entry_idx \
            or entry_idx >= len(df) or exit_idx >= len(df):
        # Fill on/before the signal bar: the signal is known at that
        # bar's close, so an open fill there is lookahead; a signal
        # after the entry is a forged outcome.  Neither measures.
        return None
    arrs = _frame_arrays(df)
    if arrs is None:
        return None
    opens, highs, lows, _closes, valid = arrs
    if not valid[entry_idx:exit_idx + 1].all():
        return None  # corrupt bar in the hold window: MFE/MAE unknown
    fill = float(opens[entry_idx])
    risk = _harness_risk(fill=fill,
                         invalidation=sig.invalidation,
                         direction=d, atr=sig.atr)
    if risk is None:
        return None
    window_high = highs[entry_idx:exit_idx + 1]
    window_low = lows[entry_idx:exit_idx + 1]
    # On a stop/trail exit bar the favourable extreme may post-date
    # the stop (intrabar sequence unknown): MFE/TP-reach read bars
    # BEFORE the exit bar only.  MAE keeps the exit bar — the
    # adverse excursion to the stop is guaranteed.  Banked-leg
    # flags from the simulator still count as reached.
    stop_exit = str(getattr(oc, "exit_reason", "")) in ("stop", "trail")
    fav_end = exit_idx if stop_exit else exit_idx + 1
    fav_high = highs[entry_idx:fav_end]
    fav_low = lows[entry_idx:fav_end]
    if d > 0:
        mfe = float(max(0.0, (fav_high.max() - fill) / risk)) \
            if len(fav_high) else 0.0
        mae = float(max(0.0, (fill - window_low.min()) / risk))
    else:
        mfe = float(max(0.0, (fill - fav_low.min()) / risk)) \
            if len(fav_low) else 0.0
        mae = float(max(0.0, (window_high.max() - fill) / risk))
    targets = _targets(sig)
    tp1 = targets[0] if targets else None
    tp2 = targets[1] if len(targets) > 1 else None
    if tp1 is not None and tp2 is not None \
            and (tp2 - tp1) * d <= 0:
        return None  # unordered targets: tp2 nearer than tp1 is corrupt

    def _reached(level):
        # A wrong-side target (below a long fill) is touched by
        # construction on every bar — never "reached".
        if level is None or not len(fav_high) \
                or (level - fill) * d <= 0:
            return False
        if d > 0:
            return bool((fav_high >= level).any())
        return bool((fav_low <= level).any())

    return {
        "playbook": getattr(cand, "playbook", None),
        "signal_index": sig_idx,
        "entry_index": entry_idx,
        "exit_index": exit_idx,
        "exit_reason": str(oc.exit_reason),
        "risk": float(risk),
        "mfe_r": mfe,
        "mae_r": mae,
        "tp1_reached": _reached(tp1)
            or getattr(oc, "tp1_taken", False) is True,
        "tp2_reached": _reached(tp2)
            or getattr(oc, "tp2_taken", False) is True,
        "realized_r": realized,
        "potential_r": mfe,
    }


def summarize_family(rows) -> dict:
    """Aggregate one family's per-trade measurements: mean
    MFE/MAE, TP1/TP2 reach rates, realized vs potential R.
    Rows with non-finite measurements are unmeasured and excluded
    (a NaN MFE used to poison every mean); empty input aggregates
    to zeros, never a guess."""
    from .harness import _fin
    if not isinstance(rows, (list, tuple)):
        rows = []  # forged container: unmeasured, never a crash
    clean = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        vals = {k: _fin(r.get(k)) for k in
                ("mfe_r", "mae_r", "realized_r", "potential_r")}
        if any(v is None for v in vals.values()):
            continue
        if vals["mfe_r"] < 0 or vals["mae_r"] < 0 \
                or vals["potential_r"] < 0 \
                or abs(vals["potential_r"] - vals["mfe_r"]) > 1e-9 \
                or (r.get("tp2_reached") is True
                    and r.get("tp1_reached") is not True):
            continue  # forged geometry: negative excursion, potential
            # that is not the MFE, or TP2 reached without TP1
        clean.append({**vals,
                      "tp1_reached": r.get("tp1_reached") is True,
                      "tp2_reached": r.get("tp2_reached") is True})
    n = len(clean)
    if n == 0:
        return {"n": 0, "mean_mfe_r": 0.0, "mean_mae_r": 0.0,
                "tp1_reach": 0.0, "tp2_reach": 0.0,
                "realized_r": 0.0, "potential_r": 0.0}
    return {
        "n": n,
        "mean_mfe_r": sum(r["mfe_r"] for r in clean) / n,
        "mean_mae_r": sum(r["mae_r"] for r in clean) / n,
        "tp1_reach": sum(1 for r in clean if r["tp1_reached"]) / n,
        "tp2_reach": sum(1 for r in clean if r["tp2_reached"]) / n,
        "realized_r": sum(r["realized_r"] for r in clean),
        "potential_r": sum(r["potential_r"] for r in clean),
    }
