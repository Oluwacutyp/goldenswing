# Ported from pyvsmc 0.3.7 (https://github.com/Khaymat/pyvsmc), MIT License,
# Copyright (c) 2026 vector_smc contributors. Vendored 2026-12-12 as
# GoldenSwing's SMC reference implementation (see __init__.py). Adaptations:
# Polars helpers dropped (not a GS dependency); docstring module paths
# renamed; FVG inverted/IFVG made path-independent (see fvg.py). Detector
# logic otherwise unchanged so the cross-check measures GS against the
# upstream definitions, not against a rewrite.
"""Liquidity sweeps / equal highs-lows — fully vectorized."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from .swings import (
    clean_mask,
    clean_ohlc,
    exact_param_int,
    finite_param,
    resolve_confirm_lag,
    validate_tie,
)


@dataclass(frozen=True, slots=True)
class LiquidityResult:
    """Container for liquidity detection.

    All arrays shape (n,).

    Attributes:
        equal_high: True where High[i] ≈ High[i-1] within threshold (adjacent).
        equal_low: True where Low[i] ≈ Low[i-1] within threshold (adjacent).
        equal_swing_high: True where swing High ≈ previous swing High (EQH).
        equal_swing_low: True where swing Low ≈ previous swing Low (EQL).
        sweep_high: True where High[i] > recent swing high then close back below (liquidity grab).
        sweep_low: True where Low[i] < recent swing low then close back above.
        sweep_level: Level that was swept (prior high/low), np.nan elsewhere
            and where BOTH sides swept on one bar (one field cannot
            carry both levels; the high side's level wearing the
            low sweep was a false level).
    """

    equal_high: npt.NDArray[np.bool_]
    equal_low: npt.NDArray[np.bool_]
    equal_swing_high: npt.NDArray[np.bool_]
    equal_swing_low: npt.NDArray[np.bool_]
    sweep_high: npt.NDArray[np.bool_]
    sweep_low: npt.NDArray[np.bool_]
    sweep_level: npt.NDArray[np.float64]




def detect_liquidity(
    high: npt.ArrayLike,
    low: npt.ArrayLike,
    close: npt.ArrayLike,
    *,
    equal_threshold: float = 0.001,
    sweep_lookback: int = 20,
    window_size: int = 2,
    tie: str = "first",
    swing_high: npt.NDArray[np.bool_] | None = None,
    swing_low: npt.NDArray[np.bool_] | None = None,
    confirm_lag: int | None = None,
) -> LiquidityResult:
    """Detect equal highs/lows and liquidity sweeps — vectorized.

    * Equal highs: |High[i]-High[i-1]| / High[i-1] <= threshold (or abs if threshold>1)
    * Sweep high: High[i] > max(High[i-lookback:i]) and Close[i] < that max (grab)
    * Sweep low: Low[i] < min(Low[i-lookback:i]) and Close[i] > that min

    Args:
        high, low, close: OHLC arrays (n,).
        equal_threshold: Fraction for equal detection (0.001=0.1%). If >1 interpreted as absolute.
        sweep_lookback: Lookback for sweep level.
        window_size: Swing window ``N`` used when swings are computed internally.
        tie: Passed to ``detect_swings`` when swings computed internally.
        swing_high: Optional precomputed swing_high mask. If supplied, must be
            supplied together with ``swing_low`` and will be used verbatim.
        swing_low: Optional precomputed swing_low mask.
        confirm_lag: EQH/EQL flags are placed on the bar where the later swing
            is confirmed (swing bar + lag). Defaults to ``window_size`` for
            internal swings, ``0`` for injected masks.

    Returns:
        LiquidityResult
    """
    equal_threshold = finite_param(equal_threshold, "equal_threshold")
    sweep_lookback = exact_param_int(sweep_lookback, "sweep_lookback", 1)
    window_size = exact_param_int(window_size, "window_size", 1)
    tie = validate_tie(tie)
    resolve_confirm_lag(confirm_lag, window_size,
                        injected=swing_high is not None)
    if (swing_high is None) ^ (swing_low is None):
        raise ValueError("Either both swing_high and swing_low must be provided or neither")
    cleaned = clean_ohlc(high=high, low=low, close=close)
    h, lo, cl = cleaned["high"], cleaned["low"], cleaned["close"]
    n = h.shape[0]
    if swing_high is not None and swing_low is not None:
        sh_arr = clean_mask(swing_high, "swing_high", n) \
            & np.isfinite(h)
        sl_arr = clean_mask(swing_low, "swing_low", n) \
            & np.isfinite(lo)
        # Injected swings take precedence; window_size and tie irrelevant to swing generation
        _swing_high_inj = sh_arr
        _swing_low_inj = sl_arr
    else:
        _swing_high_inj = None
        _swing_low_inj = None
    equal_high = np.zeros(n, dtype=bool)
    equal_low = np.zeros(n, dtype=bool)
    equal_swing_high = np.zeros(n, dtype=bool)
    equal_swing_low = np.zeros(n, dtype=bool)
    sweep_high = np.zeros(n, dtype=bool)
    sweep_low = np.zeros(n, dtype=bool)
    sweep_level = np.full(n, np.nan, dtype=np.float64)

    if n < 2:
        return LiquidityResult(equal_high, equal_low, equal_swing_high, equal_swing_low, sweep_high, sweep_low, sweep_level)

    # Equal detection vectorized
    valid_h = ~np.isnan(h[:-1]) & ~np.isnan(h[1:])
    valid_l = ~np.isnan(lo[:-1]) & ~np.isnan(lo[1:])
    if equal_threshold > 1:
        eq_h = np.abs(h[1:] - h[:-1]) <= equal_threshold
        eq_l = np.abs(lo[1:] - lo[:-1]) <= equal_threshold
    else:
        # fraction
        with np.errstate(divide="ignore", invalid="ignore"):
            denom_h = np.abs(h[:-1])
            denom_h[denom_h==0]=np.nan
            eq_h = np.abs(h[1:]-h[:-1])/denom_h <= equal_threshold
            denom_l = np.abs(lo[:-1])
            denom_l[denom_l==0]=np.nan
            eq_l = np.abs(lo[1:]-lo[:-1])/denom_l <= equal_threshold
        eq_h = np.nan_to_num(eq_h, nan=False)
        eq_l = np.nan_to_num(eq_l, nan=False)
    equal_high[1:][valid_h] = eq_h[valid_h]
    equal_low[1:][valid_l] = eq_l[valid_l]

    lag = resolve_confirm_lag(confirm_lag, window_size, injected=_swing_high_inj is not None)
    # Swing-based EQH/EQL: compare swing highs/lows
    # Composition: use injected swings if provided, else compute with tie
    if _swing_high_inj is not None and _swing_low_inj is not None:
        sh_idx = np.where(_swing_high_inj)[0]
        sl_idx = np.where(_swing_low_inj)[0]
    elif n >= 2 * window_size + 1:
        from .swings import detect_swings
        swings = detect_swings(h, lo, window_size=window_size, tie=tie)
        sh_idx = np.where(swings.swing_high)[0]
        sl_idx = np.where(swings.swing_low)[0]
    else:
        sh_idx = np.array([], dtype=np.int64)
        sl_idx = np.array([], dtype=np.int64)
    if sh_idx.size >= 2:
        sh_prices = h[sh_idx]
        valid_sh = ~np.isnan(sh_prices[:-1]) & ~np.isnan(sh_prices[1:])
        if equal_threshold > 1:
            eq_sh = np.abs(sh_prices[1:] - sh_prices[:-1]) <= equal_threshold
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                denom = np.abs(sh_prices[:-1])
                denom[denom==0]=np.nan
                eq_sh = np.abs(sh_prices[1:]-sh_prices[:-1])/denom <= equal_threshold
            eq_sh = np.nan_to_num(eq_sh, nan=False)
        # mark true at later swing index where condition holds and both windows valid
        for k in range(1, sh_idx.size):
            if valid_sh[k-1] and eq_sh[k-1] and sh_idx[k] + lag < n:
                equal_swing_high[sh_idx[k] + lag] = True
    if sl_idx.size >= 2:
            sl_prices = lo[sl_idx]
            valid_sl = ~np.isnan(sl_prices[:-1]) & ~np.isnan(sl_prices[1:])
            if equal_threshold > 1:
                eq_sl = np.abs(sl_prices[1:] - sl_prices[:-1]) <= equal_threshold
            else:
                with np.errstate(divide="ignore", invalid="ignore"):
                    denom = np.abs(sl_prices[:-1])
                    denom[denom==0]=np.nan
                    eq_sl = np.abs(sl_prices[1:]-sl_prices[:-1])/denom <= equal_threshold
                eq_sl = np.nan_to_num(eq_sl, nan=False)
            for k in range(1, sl_idx.size):
                if valid_sl[k-1] and eq_sl[k-1] and sl_idx[k] + lag < n:
                    equal_swing_low[sl_idx[k] + lag] = True

    # Sweep detection: rolling max/min of lookback (excluding current)
    # Use stride view for efficiency
    if n > sweep_lookback:
        try:
            from numpy.lib.stride_tricks import sliding_window_view
        except ImportError as e:
            raise ImportError("sliding_window_view requires numpy>=1.20") from e
        # For i >= sweep_lookback, level = max(high[i-lookback:i])
        # sliding_window_view of size lookback gives windows [0:lb], [1:lb+1] ...
        # window j corresponds to high[j:j+lb] -> max for i = j+lb
        h_windows = sliding_window_view(h, window_shape=sweep_lookback)
        l_windows = sliding_window_view(lo, window_shape=sweep_lookback)
        # h_windows shape (n-lb+1, lb) -> we need up to n-1
        # valid where no nan in window
        h_valid = ~np.isnan(h_windows).any(axis=1)
        l_valid = ~np.isnan(l_windows).any(axis=1)
        with np.errstate(invalid="ignore"):
            h_max = np.max(np.where(np.isnan(h_windows), -np.inf,
                                    h_windows), axis=1)
            l_min = np.min(np.where(np.isnan(l_windows), np.inf,
                                    l_windows), axis=1)
        # Align: for i = lb .. n-1, level = h_max[i-lb]
        idx = np.arange(sweep_lookback, n)
        # High sweep: high[i] > h_max[i-lb] and close[i] < h_max[i-lb]
        # only where window valid and current not nan
        valid_curr = ~np.isnan(h[idx]) & ~np.isnan(cl[idx])
        cond_h = (h[idx] > h_max[idx - sweep_lookback]) & (cl[idx] < h_max[idx - sweep_lookback])
        sweep_high[idx] = cond_h & h_valid[idx - sweep_lookback] & valid_curr
        sweep_level[idx[sweep_high[idx]]] = h_max[idx[sweep_high[idx]] - sweep_lookback]
        valid_curr_l = ~np.isnan(lo[idx]) & ~np.isnan(cl[idx])
        cond_l = (lo[idx] < l_min[idx - sweep_lookback]) & (cl[idx] > l_min[idx - sweep_lookback])
        sweep_low[idx] = cond_l & l_valid[idx - sweep_lookback] & valid_curr_l
        mask_low = sweep_low[idx]
        low_idx = idx[mask_low]
        need = np.isnan(sweep_level[low_idx])
        sweep_level[low_idx[need]] = l_min[low_idx[need] - sweep_lookback]
        # Both sides swept on one bar: neither level may wear the
        # other's sweep — the level is unknown, the flags stand.
        both = sweep_high & sweep_low
        if both.any():
            sweep_level[both] = np.nan

    return LiquidityResult(equal_high, equal_low, equal_swing_high, equal_swing_low, sweep_high, sweep_low, sweep_level)
