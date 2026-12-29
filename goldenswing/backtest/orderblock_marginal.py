"""Order-block marginal measurement (Varis reference, measured only).

Mined validity filters for an order block — displacement leaving a
fair-value gap, unmitigated/first touch, structure break (BOS/CHoCH),
liquidity sweep before formation, higher-timeframe alignment, and the
0.618-0.786 OTE retracement zone — are treated as hypotheses, never
as facts.  This module measures each filter's *marginal* contribution
over a caller-supplied set of already-closed, causal order-block
outcomes: kept vs dropped vs base expectancy in R, split by half so a
one-half fluke cannot read as an edge.

No audited-stats claim: the input rows are caller-declared outcomes,
not verified fills; nothing here promotes a filter, a playbook, or
the forecast.  Forecast stays BLOCKED, ``live_allowed`` stays False.
Junk input is refused by count, never echoed, never crashes.
"""
from __future__ import annotations

import math

FILTERS = (
    "fvg_after",
    "unmitigated_first_touch",
    "structure_break",
    "liquidity_sweep_before",
    "htf_aligned",
    "ote_zone",
)
MAX_ROWS = 100_000
MAX_ABS_R = 100.0
MIN_KEPT = 30
MIN_HALF = 10
VERSION = "orderblock-marginal-v1"


def _snapshot(row):
    """Validate + snapshot exact values; live objects never re-read."""
    if type(row) is not dict:
        return None
    keys = list(row)
    if any(type(k) is not str for k in keys) or set(keys) != {"r", "half", "filters"}:
        return None
    r, half, filters = row["r"], row["half"], row["filters"]
    if type(r) is int:
        if abs(r) > MAX_ABS_R:
            return None
    elif type(r) is float:
        if not math.isfinite(r) or abs(r) > MAX_ABS_R:
            return None
    else:
        return None
    if type(half) is not int or half not in (0, 1):
        return None
    if type(filters) is not dict:
        return None
    fkeys = list(filters)
    if any(type(k) is not str for k in fkeys) or set(fkeys) != set(FILTERS):
        return None
    flags = tuple(filters[k] for k in FILTERS)
    if any(type(v) is not bool for v in flags):
        return None
    return (float(r), half, flags)


def _stats(rs):
    n = len(rs)
    if n == 0:
        return {"n": 0, "mean_r": None, "pf": None, "win_rate": None}
    gross_win = sum(r for r in rs if r > 0)
    gross_loss = -sum(r for r in rs if r < 0)
    return {
        "n": n,
        "mean_r": round(sum(rs) / n, 6),
        "pf": (round(gross_win / gross_loss, 6)
               if gross_loss > 0 and gross_win / gross_loss <= 1e6
               else None),
        "win_rate": round(sum(1 for r in rs if r > 0) / n, 6),
    }


def _marginal(rows, key):
    base = _stats([row[0] for row in rows])
    if key is None:
        kept = list(rows)
    elif key == "all":
        kept = [row for row in rows if all(row[2])]
    else:
        idx = FILTERS.index(key)
        kept = [row for row in rows if row[2][idx]]
    kept_ids = {id(row) for row in kept}
    dropped = [row for row in rows if id(row) not in kept_ids]
    kept_stats = _stats([row[0] for row in kept])
    halves = []
    for half in (0, 1):
        h_base = _stats([row[0] for row in rows if row[1] == half])
        h_kept = _stats([row[0] for row in kept if row[1] == half])
        delta = None
        if h_base["mean_r"] is not None and h_kept["mean_r"] is not None:
            delta = round(h_kept["mean_r"] - h_base["mean_r"], 6)
        halves.append({"half": half, "base": h_base, "kept": h_kept,
                       "delta_r": delta})
    delta = None
    if base["mean_r"] is not None and kept_stats["mean_r"] is not None:
        delta = round(kept_stats["mean_r"] - base["mean_r"], 6)
    if kept_stats["n"] < MIN_KEPT or any(
            h["kept"]["n"] < MIN_HALF for h in halves):
        verdict = "insufficient_sample"
    elif delta is not None and delta > 0 and all(
            h["delta_r"] is not None and h["delta_r"] > 0
            for h in halves):
        verdict = "marginal_positive_both_halves"
    elif delta is not None and delta < 0 and all(
            h["delta_r"] is not None and h["delta_r"] < 0
            for h in halves):
        verdict = "marginal_negative_both_halves"
    else:
        verdict = "marginal_mixed_or_flat"
    return {
        "filter": key or "base",
        "kept": kept_stats,
        "dropped": _stats([row[0] for row in dropped]),
        "delta_r": delta,
        "halves": halves,
        "verdict": verdict,
    }


def measure_orderblock_marginal(rows) -> dict:
    """Measure each validity filter's marginal delta. Measured only."""
    refused = {"status": "refused", "version": VERSION,
               "forecast": "BLOCKED", "live_allowed": False,
               "audited": False, "claim": "none"}
    if type(rows) not in (list, tuple) or len(rows) > MAX_ROWS:
        return {**refused, "reason": "rows_shape", "n": 0, "junk": 0}
    good = [snap for snap in (_snapshot(row) for row in rows) if snap is not None]
    junk = len(rows) - len(good)
    if junk:
        return {**refused, "reason": "junk_rows", "n": len(good),
                "junk": junk}
    if not good:
        return {**refused, "reason": "empty", "n": 0, "junk": 0}
    return {
        "status": "measured",
        "version": VERSION,
        "forecast": "BLOCKED",
        "live_allowed": False,
        "audited": False,
        "claim": "none",
        "n": len(good),
        "junk": 0,
        "base": _stats([row[0] for row in good]),
        "filters": [_marginal(good, k) for k in FILTERS],
        "combined_all_filters": _marginal(good, "all"),
        "note": ("caller-declared closed outcomes only; marginal "
                 "deltas are measurement, not audited stats, not a "
                 "promotion, not live authority"),
    }
