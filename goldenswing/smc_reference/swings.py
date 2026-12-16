# Ported from pyvsmc 0.3.7 (https://github.com/Khaymat/pyvsmc), MIT License,
# Copyright (c) 2026 vector_smc contributors. Vendored 2026-12-12 as
# GoldenSwing's SMC reference implementation (see __init__.py). Adaptations:
# Polars helpers dropped (not a GS dependency); docstring module paths
# renamed; FVG inverted/IFVG made path-independent (see fvg.py). Detector
# logic otherwise unchanged so the cross-check measures GS against the
# upstream definitions, not against a rewrite.
"""Fractal swing highs and lows — fully vectorized rolling-window detection."""

from __future__ import annotations

import math
import operator
import warnings
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt


@dataclass(frozen=True, slots=True)
class SwingResult:
    """Container for swing detection results.

    All array attributes have shape ``(n,)``.

    Attributes:
        swing_high: Boolean mask where ``High[i]`` is the maximum in
            ``[i-window_size, i+window_size]``.
        swing_low: Boolean mask where ``Low[i]`` is the minimum in the same window.
        swing_high_price: Price level of swing highs (``High[i]`` where mask True,
            ``np.nan`` elsewhere).
        swing_low_price: Price level of swing lows (``Low[i]`` where mask True,
            ``np.nan`` elsewhere).
        window_size: The window size ``N`` used for detection.
    """

    swing_high: npt.NDArray[np.bool_]
    swing_low: npt.NDArray[np.bool_]
    swing_high_price: npt.NDArray[np.float64]
    swing_low_price: npt.NDArray[np.float64]
    window_size: int




# ------------------------------------------------------- input validation
# GS adaptation (reader4 slice C): corrupt bar = absent, never
# evidence — the contract every other GS reader honours.  Upstream
# coerced string/bool prices into bars, let an inf high mint a swing
# (and a BOS level), a negative low mint a swing low, and an
# impossible bar (high < low, close outside [low, high]) mint
# structure.  Here a non-finite, non-positive, string/bool/complex
# or geometrically impossible bar is NaN in every array, so no
# detector can claim anything from it; junk parameters are a named
# ValueError, never a TypeError/OverflowError crash or a coercion.
def clean_price_array(arr, name: str) -> npt.NDArray[np.float64]:
    """One price array, corrupt entries mapped to NaN.

    Only a real int/float dtype is a measurement.  An object array
    is read elementwise (exact int/float only — ``"5"``, ``True``
    and ``Decimal`` are not prices); any other dtype (bool, str,
    complex, datetime) is wholly absent."""
    # A masked entry is absent data; np.asarray would silently
    # unmask it and mint a swing at a price that never printed.
    mask = np.ma.getmaskarray(arr) if isinstance(
        arr, np.ma.MaskedArray) else None
    try:
        a = np.asarray(arr)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a 1-D price array") from exc
    if a.ndim != 1:
        raise ValueError(f"{name}: expected 1-D array, got shape {a.shape}")
    if a.dtype.kind in "fiu":
        out = a.astype(np.float64)
    elif a.dtype.kind == "O":
        out = np.full(a.shape[0], np.nan, dtype=np.float64)
        for i, v in enumerate(a):
            if isinstance(v, bool) or not isinstance(
                    v, (int, float, np.integer, np.floating)):
                continue
            try:
                out[i] = float(v)
            except (OverflowError, ValueError):
                continue
    else:
        return np.full(a.shape[0], np.nan, dtype=np.float64)
    out[~np.isfinite(out) | (out <= 0)] = np.nan
    if mask is not None and mask.shape == out.shape:
        out[mask] = np.nan
    return out


def clean_ohlc(**arrays) -> dict:
    """Cleaned OHLC arrays; impossible prints are absent.

    ``high < low`` voids both extremes; ``open``/``close`` outside
    ``[low, high]`` voids only itself.  Lengths must agree."""
    out = {k: clean_price_array(v, k) for k, v in arrays.items()}
    lengths = {len(v) for v in out.values()}
    if len(lengths) > 1:
        raise ValueError(
            f"OHLC arrays must have same length: "
            f"{ {k: len(v) for k, v in out.items()} }")
    if not out:
        return out
    # Per-array absence, with pair geometry: high < low voids
    # both extremes (neither print can be trusted), while an
    # open/close outside [low, high] voids only itself — the
    # extremes remain evidence, the impossible close mints no
    # BOS/sweep/zone claim.  (Frame-level GS readers drop the
    # whole bar; this array-level yardstick keeps each series'
    # own sound prints, as upstream's separate-array API implies.)
    if "high" in out and "low" in out:
        pair_bad = np.isfinite(out["high"]) & np.isfinite(out["low"]) \
            & (out["high"] < out["low"])
        if pair_bad.any():
            out["high"] = np.where(pair_bad, np.nan, out["high"])
            out["low"] = np.where(pair_bad, np.nan, out["low"])
        for k in ("open", "close"):
            if k in out:
                bad = np.isfinite(out[k]) & (
                    ~np.isfinite(out["high"])
                    | ~np.isfinite(out["low"])
                    | (out[k] > out["high"])
                    | (out[k] < out["low"]))
                if bad.any():
                    out[k] = np.where(bad, np.nan, out[k])
    return out


def exact_param_int(v, name: str, lo: int,
                    hi: int = 10 ** 6) -> int:
    """Exact bounded int parameter, else a named ValueError.
    Bool/str/float (2.5, and 2.0) are not counts."""
    if isinstance(v, bool):
        raise ValueError(f"{name} must be an exact int, got {v!r}")  # noqa: TRY004 - named refusal
    try:
        n = operator.index(v)
    except TypeError:
        raise ValueError(f"{name} must be an exact int, got {v!r}") \
            from None
    if not lo <= n <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}], got {n}")
    return n


def finite_param(v, name: str, *, allow_none: bool = False):
    """Finite non-negative float parameter (or None when allowed).
    NaN/inf thresholds silently disabled or universalised a
    detector; string/bool thresholds coerced."""
    if v is None and allow_none:
        return None
    if isinstance(v, bool) or not isinstance(
            v, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} must be a finite number, got {v!r}")  # noqa: TRY004 - named refusal
    try:
        f = float(v)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be finite, got {v!r}") from None
    if not math.isfinite(f) or f < 0:
        raise ValueError(f"{name} must be finite and >= 0, got {v!r}")
    return f


def bool_param(v, name: str) -> bool:
    """Exact bool parameter: ``"false"`` is not True.  A numpy
    bool is exact, like the numpy numbers finite_param accepts."""
    if isinstance(v, np.bool_):
        return bool(v)
    if not isinstance(v, bool):
        raise ValueError(f"{name} must be a bool, got {v!r}")  # noqa: TRY004 - named refusal
    return v


def clean_mask(v, name: str, n: int) -> npt.NDArray[np.bool_]:
    """Injected swing mask: a real bool array of length ``n``.
    ``[0, 1]`` / ``["x", ""]`` coerced to swings upstream."""
    mask = np.ma.getmaskarray(v) if isinstance(
        v, np.ma.MaskedArray) else None
    try:
        a = np.asarray(v)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a bool mask") from exc
    if a.ndim != 1 or a.dtype.kind != "b" or a.shape[0] != n:
        raise ValueError(
            f"{name} must be a bool array of length {n}, "
            f"got shape {a.shape} dtype {a.dtype}")
    out = a.copy()
    if mask is not None and mask.shape == out.shape:
        out[mask] = False       # masked swing = absent swing
    return out


def validate_tie(tie) -> str:
    if tie not in ("all", "first", "strict"):
        raise ValueError(f"tie must be 'all','first','strict', got {tie!r}")
    return tie


def detect_swings(
    high: npt.ArrayLike,
    low: npt.ArrayLike,
    window_size: int = 2,
    tie: str = "first",
) -> SwingResult:
    """Detect fractal swing highs and lows — fully vectorized.

    A bar ``i`` is a **swing high** iff::

        High[i] == max(High[i-N : i+N+1])

    and a **swing low** iff::

        Low[i] == min(Low[i-N : i+N+1])

    where ``N = window_size``.  Bars within ``N`` of the edges cannot be
    swings because the window would be incomplete.  ``NaN`` values in the
    window invalidate the swing.

    Tie/plateau semantics (``tie``):

    - ``"all"`` (legacy): every bar where ``High[i]==max`` is a swing,
      provided the window has prominence (some bar strictly lower;
      mirror for lows).  A completely flat window produces zero
      swings in every mode — upstream ``"all"`` fabricated a swing
      high AND low on every bar of a flat frame.
    - ``"first"`` (default): one deterministic
      representative per equal-price plateau with prominence. Requires
      ``High[i]==max`` **and** ``min(window) < High[i]`` (at least one
      strictly lower) and ``High[i] != High[i-1]`` (first of plateau).
      Completely flat windows produce **zero** swings. For ``[1,5,5,5,1]``
      ``N=1`` → ``[F,T,F,F,F]``. Analogous for lows with ``max(window) >
      Low[i]``.
    - ``"strict"``: ``High[i] > max(other)`` and ``Low[i] < min(other)``
      — unique extremum, no equal neighbor may share max/min.

    The implementation uses ``numpy.lib.stride_tricks.sliding_window_view``
    for O(n) vectorized windowed max/min without Python loops.

    Args:
        high: Array of bar highs, shape ``(n,)``.
        low: Array of bar lows, shape ``(n,)``.
        window_size: Number of bars to look left *and* right (``N``).
            Must be ``>= 1``.  Total window width is ``2*N+1``.
        tie: Plateau handling — ``"all"``, ``"first"``, ``"strict"``.

    Returns:
        :class:`SwingResult` with boolean masks and price arrays.

    Raises:
        ValueError: If inputs have different lengths, are not 1-D, or if
            ``window_size < 1`` or ``tie`` invalid.

    Examples:
        >>> import numpy as np
        >>> high = np.array([1., 3., 2., 5., 4.])
        >>> low  = np.array([0., 1., 0.5, 2., 1.])
        >>> res = detect_swings(high, low, window_size=1)
        >>> res.swing_high
        array([False,  True, False,  True, False])
    """
    window_size = exact_param_int(window_size, "window_size", 1)
    tie = validate_tie(tie)
    cleaned = clean_ohlc(high=high, low=low)
    h, lo = cleaned["high"], cleaned["low"]

    n = h.shape[0]
    swing_high = np.zeros(n, dtype=bool)
    swing_low = np.zeros(n, dtype=bool)
    swing_high_price = np.full(n, np.nan, dtype=np.float64)
    swing_low_price = np.full(n, np.nan, dtype=np.float64)

    if n < 2 * window_size + 1:
        return SwingResult(
            swing_high=swing_high,
            swing_low=swing_low,
            swing_high_price=swing_high_price,
            swing_low_price=swing_low_price,
            window_size=window_size,
        )

    width = 2 * window_size + 1

    # sliding_window_view returns shape (n - width + 1, width)
    # window i corresponds to original indices [i, i+width) -> center = i+window_size
    try:
        from numpy.lib.stride_tricks import sliding_window_view
    except ImportError as exc:
        # fallback for very old numpy (should not happen with >=1.24)
        raise ImportError("numpy.lib.stride_tricks.sliding_window_view requires numpy>=1.20") from exc

    # High windows
    high_windows = sliding_window_view(h, window_shape=width)  # (n-width+1, width)
    low_windows = sliding_window_view(lo, window_shape=width)

    # Valid windows: no NaN in window
    high_valid = ~np.isnan(high_windows).any(axis=1)
    low_valid = ~np.isnan(low_windows).any(axis=1)

    # Center value of each window
    # high_windows[i] corresponds to center index c = i + window_size
    # Check if center equals max of window
    # Use vectorized max/min — all-NaN windows return NaN and emit RuntimeWarning;
    # they are already invalidated by high_valid/low_valid, so suppress locally.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        high_max = np.nanmax(high_windows, axis=1)  # but we already filtered NaN windows
        low_min = np.nanmin(low_windows, axis=1)
        # For prominence / strict need opposite extrema and counts
        high_min = np.nanmin(high_windows, axis=1)
        low_max = np.nanmax(low_windows, axis=1)
    # Count of max/min occurrences for strict
    # Use broadcasting to count equals (vectorized)
    # For tie modes we need additional info, computed below per mode

    center_high = h[window_size : n - window_size]
    center_low = lo[window_size : n - window_size]

    # Base candidate: center == window max/min
    high_is_max = center_high == high_max
    low_is_min = center_low == low_min

    if tie == "all":
        # Prominence, as in "first": a flat window is not a swing.
        high_swing_window = high_is_max & high_valid \
            & (high_min < center_high)
        low_swing_window = low_is_min & low_valid \
            & (low_max > center_low)
    elif tie == "first":
        # Prominence: need at least one strictly lower/higher in window
        high_prom = high_min < center_high
        low_prom = low_max > center_low
        # Plateau first: center is start of equal-price run
        # is_start_high[i] = h[center] != h[center-1]
        # For window centers, compare center vs previous bar
        center_idx = np.arange(window_size, n - window_size)
        # previous price for each center (original h)
        prev_high = h[center_idx - 1]
        prev_low = lo[center_idx - 1]
        # Handle NaN in prev (if prev is NaN, consider start True)
        is_start_high = np.isnan(prev_high) | (center_high != prev_high)
        is_start_low = np.isnan(prev_low) | (center_low != prev_low)
        high_swing_window = high_is_max & high_valid & high_prom & is_start_high
        low_swing_window = low_is_min & low_valid & low_prom & is_start_low
    elif tie == "strict":  # unique extremum
        # Count occurrences of max/min in window
        # Use vectorized count via sum of equality
        high_count_max = np.sum(high_windows == high_max[:, None], axis=1)
        low_count_min = np.sum(low_windows == low_min[:, None], axis=1)
        high_swing_window = high_is_max & high_valid & (high_count_max == 1)
        low_swing_window = low_is_min & low_valid & (low_count_min == 1)
    else:  # unreachable: validate_tie above
        raise ValueError(f"tie must be 'all','first','strict', got {tie!r}")

    # Map back to original indices: window index i -> original index i+window_size
    swing_high[window_size : n - window_size] = high_swing_window
    swing_low[window_size : n - window_size] = low_swing_window

    # Price levels
    swing_high_price[swing_high] = h[swing_high]
    swing_low_price[swing_low] = lo[swing_low]

    return SwingResult(
        swing_high=swing_high,
        swing_low=swing_low,
        swing_high_price=swing_high_price,
        swing_low_price=swing_low_price,
        window_size=window_size,
    )


def resolve_confirm_lag(confirm_lag: int | None, window_size: int, injected: bool) -> int:
    """Bars between a swing bar and the bar at which it is confirmed.

    A fractal swing at bar ``s`` needs ``window_size`` bars to its right, so it
    is only known at the close of bar ``s + window_size``. Internally detected
    swings therefore default to ``window_size``. Injected masks default to ``0``
    (the caller is assumed to pass masks that are already causal, or to set
    ``confirm_lag`` explicitly).
    """
    window_size = exact_param_int(window_size, "window_size", 1)
    if confirm_lag is None:
        return 0 if injected else window_size
    return exact_param_int(confirm_lag, "confirm_lag", 0)


def shift_forward(arr: npt.NDArray[np.float64], k: int) -> npt.NDArray[np.float64]:
    """Shift ``arr`` right by ``k`` bars, filling the head with NaN."""
    k = exact_param_int(k, "shift", 0, hi=10 ** 9)
    n = arr.shape[0]
    out = np.full(n, np.nan, dtype=np.float64)
    if k < n:
        out[k:] = arr[: n - k]
    return out
