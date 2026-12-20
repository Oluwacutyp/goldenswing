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

from ._guard import _numeric_array, label_array, prob_array, stored_list, stored_str
from ._guard import fin as _fin_g
from ._guard import unit as _unit_g


def _exact(value) -> bool:
    # Exact Decimal/Fraction are real stored numerics
    # (round7 dress); their subclasses are claims.
    from decimal import Decimal
    from fractions import Fraction
    return type(value) in (int, float, Decimal, Fraction) or (
        isinstance(value, (np.integer, np.floating))
        and type(value).__module__ == "numpy")


def fin(value):
    return _fin_g(value) if _exact(value) else None


def _unit(value):
    return _unit_g(value) if _exact(value) else None


def _unmasked(values):
    """Masked array -> NaN at masked cells (np.asarray drops
    the mask and reads hidden stored values, round6)."""
    if isinstance(values, np.ma.MaskedArray):
        return np.where(np.ma.getmaskarray(values), np.nan,
                        np.asarray(values.data, dtype=float)) \
            if values.dtype.kind in "fiu" else np.full(
                values.shape, np.nan)
    return values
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
    from pathlib import Path as _Path

    if not _Path(path).is_file():
        # A FIFO/device blocks read_csv forever; a directory is
        # not a bar export. Absent, named.
        raise ValueError(f"no bar spread file at {path}")
    bars = pd.read_csv(path, usecols=["time", "spread"])
    # Parse every respelling to the same instant: a tz-aware
    # and a naive spelling of one hour are ONE bar, and
    # conflicting duplicates drop the hour (round6).
    bars["time"] = pd.to_datetime(
        bars["time"], errors="coerce", utc=True, format="mixed")
    bars = bars[bars["time"].notna()]
    # Future/ancient spread hours are forged coverage
    # (round7): a 2099 bar cannot cover a live signal.
    import datetime as _dt
    _now = pd.Timestamp(_dt.datetime.now(_dt.timezone.utc))
    bars = bars[(bars["time"] >= pd.Timestamp(
        "2000-01-01", tz="UTC"))
        & (bars["time"] <= _now + pd.Timedelta(days=1))]
    bars["spread"] = pd.to_numeric(bars["spread"], errors="coerce")
    # Sub-point spread is a corrupt quote, not free execution.
    bars = bars[np.isfinite(bars["spread"])
                & (bars["spread"] >= 1.0)]
    # Exact duplicates collapse; CONFLICTING duplicates (same
    # hour, two spreads) are ambiguous — drop the hour rather
    # than keep whichever row came first.
    nunique = bars.groupby("time")["spread"].nunique()
    bars = bars[bars["time"].isin(nunique[nunique == 1].index)]
    bars = bars.drop_duplicates(subset="time", keep="first")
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
    def _clean(series):
        if type(series) is not pd.Series \
                or series.dtype.kind not in "fiu":
            # Bool/string spreads coerce under to_numeric
            # (True->1.0, "0.2"->0.2): not measurements.
            # Exact Series only (round7): a subclass index
            # flipping between clean and merge is a claim.
            return pd.Series(dtype=float)
        vals = series.astype(float)
        # Respelled hours are one hour (round7): a string-
        # indexed tick series beside a Timestamp-indexed
        # bar series stated two spreads for one hour and
        # the merge kept both.
        if not pd.api.types.is_numeric_dtype(vals.index.dtype):
            try:
                vals.index = pd.to_datetime(
                    vals.index, errors="coerce", utc=True,
                    format="mixed")
            except Exception:  # noqa: BLE001 — absent index
                return pd.Series(dtype=float)
        vals = vals[np.isfinite(vals) & (vals >= POINT)]
        vals = vals[~vals.index.isna()]
        # Conflicting duplicates are ambiguous, not last-wins.
        nunique = vals.groupby(level=0).nunique()
        vals = vals[vals.index.isin(nunique[nunique == 1].index)]
        return vals[~vals.index.duplicated(keep="first")]
    merged = _clean(bar_spreads)
    tick = _clean(tick_spreads)
    if len(tick) == 0:
        return merged.sort_index()
    if len(merged) == 0:
        return tick.sort_index()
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
    # The friction limit is predeclared and pinned before
    # any label parsing callback can run (round10 TOCTOU):
    # a replaced/loosened GATES object cannot widen it.
    _ratio = fin(getattr(GATES, "friction_max_ratio", None))
    max_ratio = _ratio if _ratio is not None \
        and 0.0 <= _ratio <= 0.10 else 0.10
    p_up = prob_array(_unmasked(p_up))
    p_dn = prob_array(_unmasked(p_dn))
    y_up = label_array(_unmasked(y_up))
    y_dn = label_array(_unmasked(y_dn))
    atr = _numeric_array(_unmasked(atr))
    # Stored snapshot only (round7): a generator/set/dict of
    # times crashed on len()/indexing instead of stating no
    # signals, and a flipping iterable stated one set of
    # instants to the length check and another to the loop.
    snap = stored_list(times)
    if snap is not None:
        times = snap
    elif isinstance(times, np.ndarray) \
            and not isinstance(times, np.ma.MaskedArray):
        times = list(np.asarray(times, dtype=object))
    elif type(times).__module__.startswith("pandas") \
            and type(times).__name__ in (
                "Index", "DatetimeIndex", "RangeIndex",
                "Series"):
        times = list(times)
    else:
        times = None
    th = _unit(threshold)
    if type(spreads) is not pd.Series:
        spreads = pd.Series(dtype=float)

    def _instant_ns(value):
        """One instant under every spelling (round9): a
        string hour, a Timestamp hour, and the same wall
        time naive vs aware are ONE hour.  Naive reads as
        UTC, matching the state seam."""
        try:
            plain = stored_str(value)
            stamp = pd.Timestamp(
                plain if plain is not None else value)
            if pd.isna(stamp):
                return None
            aware = stamp if stamp.tzinfo is not None \
                else stamp.tz_localize("UTC")
            return int(aware.tz_convert("UTC").value)
        except Exception:  # noqa: BLE001 — absent instant
            return None

    # Conflicting duplicate spread hours are ambiguous
    # coverage (round7), never first-wins tiny — including
    # respelled duplicates (round9), whose groupby also
    # crashed on naive+aware labels.  Identical duplicates
    # collapse to the one statement.
    spread_map: dict = {}
    for label, value in zip(spreads.index, spreads.tolist()):
        ns = _instant_ns(label)
        if ns is None:
            continue
        spread_f = fin(value)
        if ns in spread_map:
            if spread_map[ns] != spread_f:
                spread_map[ns] = None  # ambiguous hour
        else:
            spread_map[ns] = spread_f
    n = len(p_up)
    if th is None or times is None or not (
            len(p_dn) == len(y_up) == len(y_dn)
            == len(atr) == len(times) == n):
        return {"n_fired": 0, "n_signals": 0,
                "n_dropped_no_coverage": 0, "n_refused": 0,
                "hit_rate": None}
    threshold = th
    # A tie states no dominant direction; >= picked UP and
    # graded a direction the probabilities never made.
    fired = np.maximum(p_up, p_dn) >= threshold
    direction_up = p_up > p_dn
    hit = np.where(direction_up, y_up == 1.0, y_dn == 1.0)
    n_signals = n_refused = n_dropped = hits = 0
    seen_times: set = set()
    for i in np.flatnonzero(fired):
        # One decision instant is one signal: duplicate rows
        # double-counted the gate denominator (round6), and
        # a respelled clock is the same instant (round9).
        tkey = _instant_ns(times[i])
        if tkey is None or tkey in seen_times:
            n_dropped += 1
            continue
        seen_times.add(tkey)
        if y_up[i] == 1.0 and y_dn[i] == 1.0:
            n_dropped += 1  # both races won: impossible label
            continue
        if p_up[i] == p_dn[i]:
            n_dropped += 1  # tie: no dominant direction stated
            continue
        # Bool/string spread is absent coverage, and a zero
        # spread is a corrupt quote, not free execution.
        spread_f = spread_map.get(tkey)
        if spread_f is None or spread_f < POINT \
                or not np.isfinite(atr[i]) or atr[i] <= 0 \
                or not np.isfinite(
                    y_up[i] if direction_up[i] else y_dn[i]):
            n_dropped += 1
            continue
        n_signals += 1
        if spread_f / atr[i] > max_ratio:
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
