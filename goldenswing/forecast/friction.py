"""Friction-gate measurement: fired signals under real spread.

The governance friction gate (``governance.GATES``) asks: of the
signals the model fires, how many survive the live friction limit
(spread / stop > 0.10 refuses), and what is the surviving set's
hit rate? Answering it needs a real spread for every fired
signal's execution hour.

Tick files cover only the days someone harvested — measuring
inside that window alone silently drops fired signals for file
availability, not friction (measured 2026-12-12: 51 fired on the
holdout, 8 counted, 43 dropped; the gate read n=8 < 10 while the
spread itself, 0.24 flat, never refused anything). MT5 bar
exports carry a real per-bar spread for every hour, and bar
spread / 1000 (XAUUSDm points) equals the tick-median spread
exactly on every overlapping hour checked (65/65 Oct 2026 hours,
23/23 Dec 2026 hours). So coverage merges both real sources —
tick medians where present (the finer measurement), bar spreads
filling the rest — and every fired signal is accounted for:
covered, refused, or dropped for no coverage, never silent.

Thresholds live in ``governance.GATES`` and do not move here.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ._guard import label_array, prob_array
from ._guard import unit as _unit
from .governance import GATES

#: XAUUSDm quotes 3 decimals; MT5 bar spread is in points.
POINT = 0.001


def load_bar_spreads(path: str | Path) -> pd.Series:
    """Per-hour spread in dollars from an MT5 H1 bar export.

    Bars are stamped at open time, so the bar at ``h`` covers the
    execution hour ``[h, h+1)`` — the same hour a tick median
    keyed by ``floor(tick_time)`` covers. Exact duplicate rows
    (the export repeats month-boundary bars) collapse to one.
    A median outside (0, 2) dollars after conversion means the
    units are not points; refuse rather than invent a spread.
    """
    bars = pd.read_csv(path, usecols=["time", "spread"],
                       parse_dates=["time"])
    bars = bars.drop_duplicates(subset="time", keep="first")
    bars["spread"] = pd.to_numeric(bars["spread"], errors="coerce")
    bars = bars[np.isfinite(bars["spread"]) & (bars["spread"] >= 0)]
    spreads = bars.set_index("time")["spread"].sort_index() * POINT
    if len(spreads) == 0:
        raise ValueError(f"no bar spreads in {path}")
    median = float(spreads.median())
    if not 0.0 < median < 2.0:
        raise ValueError(
            f"bar spread median {median} dollars in {path} is not "
            "plausible XAUUSD spread in points — refusing to "
            "guess the units")
    return spreads


def merge_spread_coverage(tick_spreads: pd.Series,
                          bar_spreads: pd.Series) -> pd.Series:
    """One spread per hour: tick median where measured, else the
    bar spread. Both are real measurements of the same hour; the
    tick median is the finer one and wins overlaps."""
    if len(tick_spreads) == 0:
        return bar_spreads.sort_index()
    if len(bar_spreads) == 0:
        return tick_spreads.sort_index()
    def _clean(series):
        vals = pd.to_numeric(series, errors="coerce")
        vals = vals[np.isfinite(vals) & (vals >= 0)]
        return vals[~vals.index.duplicated(keep="last")]
    merged = _clean(bar_spreads)
    tick = _clean(tick_spreads)
    merged.loc[tick.index] = tick
    return merged.sort_index()


def measure_friction(times, p_up, p_dn, y_up, y_dn, atr,
                     spreads: pd.Series, *,
                     threshold: float) -> dict:
    """Count fired signals through the friction limit.

    A signal fires when ``max(p_up, p_dn) >= threshold``; its
    direction is the larger probability; it hits when that
    direction's label is 1. ``times`` are decision instants
    (H1 close stamps), so the execution hour is ``[t, t+1)`` and
    ``spreads`` is keyed by that hour's start. Stop = 1.0x ATR,
    the label geometry. Returns the governance gate's inputs
    (``n_signals``, ``n_refused``, ``hit_rate``) plus the full
    accounting (``n_fired``, ``n_dropped_no_coverage``) so a
    coverage hole can never again masquerade as few signals.
    """
    p_up, p_dn = prob_array(p_up), prob_array(p_dn)
    y_up, y_dn = label_array(y_up), label_array(y_dn)
    atr = np.asarray(atr, dtype=float)
    th = _unit(threshold)
    n = len(p_up)
    if th is None or not (len(p_dn) == len(y_up) == len(y_dn)
                          == len(atr) == len(times) == n):
        return {"n_fired": 0, "n_signals": 0,
                "n_dropped_no_coverage": 0, "n_refused": 0,
                "hit_rate": None}
    threshold = th
    fired = np.maximum(p_up, p_dn) >= threshold
    direction_up = p_up >= p_dn
    hit = np.where(direction_up, y_up == 1.0, y_dn == 1.0)
    n_signals = n_refused = n_dropped = hits = 0
    for i in np.flatnonzero(fired):
        hour = times[i]
        spread_v = spreads.loc[hour] if hour in spreads.index \
            else None
        if isinstance(spread_v, pd.Series):
            spread_v = spread_v.iloc[0] if len(spread_v) else None
        try:
            spread_f = float(spread_v)
        except (TypeError, ValueError):
            spread_f = float("nan")
        if not np.isfinite(spread_f) or spread_f < 0 \
                or not np.isfinite(atr[i]) or atr[i] <= 0 \
                or not np.isfinite(
                    y_up[i] if direction_up[i] else y_dn[i]):
            n_dropped += 1
            continue
        n_signals += 1
        if spread_f / atr[i] > GATES.friction_max_ratio:
            n_refused += 1
            continue
        hits += int(hit[i])
    surviving = n_signals - n_refused
    return {
        "n_fired": int(fired.sum()),
        "n_signals": n_signals,
        "n_dropped_no_coverage": n_dropped,
        "n_refused": n_refused,
        "hit_rate": (hits / surviving) if surviving else None,
    }
