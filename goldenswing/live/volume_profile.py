"""Volume profile: POC / value area / high-low volume nodes.

The owner's bot computes this from OHLCV bars (``calculate_volume_profile``):
each bar's volume is spread across the price bins its range touches,
POC is the highest-volume bin, the value area holds 70% of volume,
and the top/bottom 3 bins are the high/low volume nodes.  This module
is that computation, unchanged in structure, over this engine's
frames (MT5 ``volume`` = tick volume).

The profile is DISPATCH CONTEXT, never a gate: the order-selection
layer uses it to prefer LIMIT at thick levels (high-volume node /
near POC) and MARKET in thin air.  A missing/degenerate frame returns
``poc=None`` — never a fabricated level.  Corrupt bars (non-finite
or negative volume, inverted or non-positive prices) are absent
data, not a profile: one corrupt bar poisons the whole read,
because a POC computed around it is a level nobody traded.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

#: Price bins across the frame's range (the old bot's 24).
PROFILE_BINS = 24
#: Value-area share of total volume (the old bot's 70%).
VALUE_AREA_PCT = 0.70
#: Nodes reported at each extreme (the old bot's top/bottom 3).
NODES = 3
#: Minimum bars for a meaningful profile.
MIN_BARS = 10


def _valid_bins(bins) -> bool:
    if not isinstance(bins, (int, np.integer)) \
            or isinstance(bins, bool):
        return False
    try:
        return NODES <= int(bins) <= 10000
    except Exception:  # noqa: BLE001 - lying int subclass
        return False


def _numeric_array(values):
    """Float array for a price/volume column, or None for junk
    types: bool/string/object columns are absent data, never
    coerced (True read as volume 1, "100" as a traded price)."""
    arr = np.asarray(values)
    if arr.dtype.kind not in "fiu":
        return None
    return arr.astype(float)


def _ordered_frame(frame):
    """Chronological, duplicate-free frame (keep-last, the feed
    convention): an unsorted frame's positional tail is its
    OLDEST bars, so a windowed profile read history as current;
    duplicate timestamps double-counted one bar's volume.
    None when the clock carries NaT (no honest order)."""
    idx = frame.index
    if not isinstance(idx, pd.DatetimeIndex):
        return frame
    if idx.hasnans:
        return None
    if not idx.is_monotonic_increasing:
        frame = frame.sort_index(kind="stable")
        idx = frame.index
    if not idx.is_unique:
        frame = frame[~idx.duplicated(keep="last")]
    return frame


def _strict_float(x):
    """Finite float for a plain numeric, else None: bool /
    string / Decimal / huge-int params are junk, never coerced
    ("0.7" read as a value-area share, 10**400 raised)."""
    if isinstance(x, bool) or not isinstance(
            x, (int, float, np.integer, np.floating)):
        return None
    try:
        v = float(x)
    except Exception:  # noqa: BLE001 - lying numeric subclass
        return None
    return v if math.isfinite(v) else None


def _valid_va_pct(va_pct) -> bool:
    v = _strict_float(va_pct)
    return v is not None and 0.0 < v <= 1.0


def profile_histogram(frame, *, bins: int = PROFILE_BINS):
    """(centers, bin_vol, edges) for ``frame``, or
    ``(None, status)`` when no honest profile exists.

    THE shared histogram construction: ``volume_profile``
    and the developing-value extension both read it, so
    the two can never disagree on identical bars (the
    §6.3 parity contract).  Each bar's volume spreads
    uniformly across the bins its range touches; a bar
    narrower than the bin spacing (regime jump in the
    window) puts its volume in the nearest bin, never
    dropped.  Any corrupt bar — non-finite/negative
    volume, inverted or non-positive prices — voids the
    whole histogram."""
    if not _valid_bins(bins):
        return None, "invalid bins"
    if not isinstance(frame, pd.DataFrame):
        return None, "no frame"
    if len(frame) < MIN_BARS:
        return None, "insufficient bars"
    if not {"high", "low", "volume"}.issubset(frame.columns) \
            or frame.columns.duplicated().any():
        return None, "missing columns"
    frame = _ordered_frame(frame)
    if frame is None:
        return None, "corrupt bars"
    if len(frame) < MIN_BARS:
        return None, "insufficient bars"
    high = _numeric_array(frame["high"])
    low = _numeric_array(frame["low"])
    volume = _numeric_array(frame["volume"])
    if high is None or low is None or volume is None:
        return None, "corrupt bars"
    return profile_histogram_arrays(high, low, volume,
                                    bins=bins)


def profile_histogram_arrays(high, low, volume, *,
                             bins: int = PROFILE_BINS):
    """``profile_histogram``'s construction over already-
    extracted float arrays (perf4): the developing-value
    series extracts a frame's columns ONCE and profiles
    day slices as array views, instead of a pandas slice +
    column extraction per bar.  Identical checks in
    identical order and identical arithmetic — the frame
    entry point delegates here, so the two can never
    disagree on identical bars."""
    if not _valid_bins(bins):
        return None, "invalid bins"
    # Degenerate arrays are absent, never a crash (the
    # frame entry point only ever passes clean columns;
    # direct callers get the same total contract).
    try:
        n = len(high)
        if len(low) != n or len(volume) != n:
            return None, "corrupt bars"
    except TypeError:
        return None, "corrupt bars"
    if n < MIN_BARS:
        return None, "insufficient bars"
    high = _numeric_array(high)
    low = _numeric_array(low)
    volume = _numeric_array(volume)
    if high is None or low is None or volume is None \
            or high.ndim != 1 or low.ndim != 1 \
            or volume.ndim != 1:
        return None, "corrupt bars"
    finite_prices = bool(np.isfinite(high).all()
                         and np.isfinite(low).all())
    if not (finite_prices and np.isfinite(volume).all()):
        return None, "non-finite prices" \
            if not finite_prices else "corrupt volume"
    if (volume < 0).any():
        return None, "corrupt volume"
    if (low <= 0).any() or (high < low).any():
        return None, "corrupt bars"
    lo, hi = float(low.min()), float(high.max())
    if hi <= lo:
        return None, "flat range"
    bins = int(bins)
    if hi <= 8e307:
        # Original construction, bit-identical at every
        # tradeable magnitude (perf2 parity pin).
        edges = np.linspace(lo, hi, bins + 1)
        centers = (edges[:-1] + edges[1:]) / 2
        if not (np.diff(edges) > 0).all() \
                or not (np.diff(centers) > 0).all():
            # Span ~1 ulp: bins are indistinguishable, the
            # "profile" is one price wearing 24 labels.
            return None, "flat range"
    else:
        # Overflow-safe construction: (edge[i] + edge[i+1]) / 2
        # is inf at huge prices (poc=inf, status ok); build
        # edges from lo + span * frac and centers as edge +
        # half-width.  A span too fine to resolve at this
        # magnitude (edges not strictly increasing) is a flat
        # range, honestly absent.
        edges = lo + (hi - lo) * np.linspace(0.0, 1.0, bins + 1)
        edges[0], edges[-1] = lo, hi
        if not np.isfinite(edges).all() \
                or not (np.diff(edges) > 0).all():
            return None, "flat range"
        centers = edges[:-1] + np.diff(edges) / 2
        if not np.isfinite(centers).all() \
                or not (np.diff(centers) > 0).all():
            return None, "flat range"
    # Touched bins are a contiguous run of the sorted
    # centers: searchsorted bounds instead of a np.where
    # scan per bar.  Accumulation in a Python list (perf3 —
    # slice-add overhead dominates on day-sized frames);
    # additions stay in bar order, so each bin accumulates
    # the identical sequence of values.
    first = np.searchsorted(centers, low, side="left").tolist()
    last = (np.searchsorted(centers, high, side="right")
            - 1).tolist()
    vol_list = volume.tolist()
    low_list = low.tolist()
    high_list = high.tolist()
    centers_list = centers.tolist()
    bin_vol_list = [0.0] * bins
    for i in range(len(high)):
        a, b = first[i], last[i]
        if a <= b:
            share = vol_list[i] / (b - a + 1)
            for k in range(a, b + 1):
                bin_vol_list[k] += share
        else:
            mid = low_list[i] + (high_list[i] - low_list[i]) / 2.0
            # Nearest center, ties to the lower index —
            # argmin's exact choice, from the two
            # candidates around the insertion point.
            k = int(np.searchsorted(centers, mid,
                                    side="left"))
            if k <= 0:
                idx = 0
            elif k >= bins:
                idx = bins - 1
            else:
                idx = k - 1 if abs(centers_list[k - 1] - mid) \
                    <= abs(centers_list[k] - mid) else k
            bin_vol_list[idx] += vol_list[i]
    bin_vol = np.asarray(bin_vol_list, dtype=float)
    total = float(bin_vol.sum())
    if not math.isfinite(total) \
            or not np.isfinite(bin_vol).all():
        return None, "corrupt volume"
    if total <= 0:
        return None, "no volume"
    return (centers, bin_vol, edges), "ok"


def volume_profile(frame: pd.DataFrame | None, *,
                   bins: int = PROFILE_BINS,
                   va_pct: float = VALUE_AREA_PCT,
                   window: int | None = None) -> dict:
    """POC / VAH / VAL / high-low nodes for ``frame``.

    Returns a dict with ``poc``, ``vah``, ``val`` (None when
    unmeasurable), ``high_vol_nodes`` / ``low_vol_nodes`` (lists of
    prices), and ``status``.  Never raises on a degenerate frame
    or degenerate parameters."""
    empty = {"poc": None, "vah": None, "val": None,
             "high_vol_nodes": [], "low_vol_nodes": [],
             "status": "no_data"}
    if not _valid_bins(bins):
        return {**empty, "status": "invalid bins"}
    if not _valid_va_pct(va_pct):
        return {**empty, "status": "invalid va_pct"}
    if window is not None:
        try:
            window_ok = isinstance(window, (int, np.integer)) \
                and not isinstance(window, bool) \
                and int(window) > 0
        except Exception:  # noqa: BLE001 - lying int subclass
            window_ok = False
        if not window_ok:
            return {**empty, "status": "invalid window"}
    if not isinstance(frame, pd.DataFrame):
        return {**empty, "status": "no frame"}
    frame = _ordered_frame(frame)
    if frame is None:
        return {**empty, "status": "corrupt bars"}
    if len(frame) < MIN_BARS:
        return {**empty, "status": "insufficient bars"}
    if window is not None and len(frame) > int(window):
        # A current read profiles recent bars only; the full
        # history's POC is a year-old level, identical across TFs.
        frame = frame.iloc[-int(window):]
        if len(frame) < MIN_BARS:
            return {**empty, "status": "insufficient bars"}
    hist, status = profile_histogram(frame, bins=bins)
    if hist is None:
        return {**empty, "status": status}
    centers, bin_vol, _edges = hist
    total = float(bin_vol.sum())
    poc_idx = int(np.argmax(bin_vol))
    poc = float(centers[poc_idx])
    order = np.argsort(bin_vol)[::-1]
    # The POC bin anchors the value area: on tied volumes
    # argsort's reversed order reaches the argmax (lowest)
    # tied bin last, so a top-bins-only VA could exclude the
    # POC itself — poc outside [val, vah] then read as a
    # contradiction downstream and the POC was dropped.
    va_order = [poc_idx] + [int(i) for i in order
                            if int(i) != poc_idx]
    va_bins, acc = [], 0.0
    for idx in va_order:
        if acc >= total * float(va_pct):
            break
        va_bins.append(idx)
        acc += bin_vol[idx]
    va_prices = centers[va_bins]
    return {
        "poc": poc,
        "vah": float(va_prices.max()) if len(va_prices) else poc,
        "val": float(va_prices.min()) if len(va_prices) else poc,
        "high_vol_nodes": [float(centers[i])
                           for i in order[:NODES]],
        "low_vol_nodes": [float(centers[i])
                          for i in order[-NODES:]],
        "status": "ok",
    }


def near_level(price: float, levels, *, tolerance: float) -> bool:
    """True if ``price`` is within ``tolerance`` (price units) of any
    level in ``levels``.  Tolerance is the caller's ATR fraction —
    never pips (the old bot's pip tolerance is wrong for gold).
    Degenerate price/tolerance/levels read False, never raise,
    and an infinite tolerance is not a match-everything pass."""
    price = _strict_float(price)
    tolerance = _strict_float(tolerance)
    if price is None or tolerance is None or tolerance <= 0:
        return False
    if levels is None or isinstance(levels, (str, bytes)):
        return False
    try:
        iterator = iter(levels)
    except TypeError:
        return False
    try:
        for lvl in iterator:
            lvl = _strict_float(lvl)
            if lvl is not None \
                    and abs(price - lvl) <= tolerance:
                return True
    except Exception:  # noqa: BLE001 - lying iterable
        return False
    return False
