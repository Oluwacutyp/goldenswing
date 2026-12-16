# Ported from pyvsmc 0.3.7 (https://github.com/Khaymat/pyvsmc), MIT License,
# Copyright (c) 2026 vector_smc contributors. Vendored 2026-12-12 as
# GoldenSwing's SMC reference implementation (see __init__.py). Adaptations:
# Polars helpers dropped (not a GS dependency); docstring module paths
# renamed; FVG inverted/IFVG made path-independent (see fvg.py). Detector
# logic otherwise unchanged so the cross-check measures GS against the
# upstream definitions, not against a rewrite.
"""Premium / Discount / Dealing Range zones — vectorized.

Premium = upper 50% of dealing range [swing_low, swing_high]
Discount = lower 50%
Equilibrium = 50% midpoint
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from .swings import (
    clean_mask,
    clean_ohlc,
    detect_swings,
    exact_param_int,
    finite_param,
    resolve_confirm_lag,
    shift_forward,
    validate_tie,
)


@dataclass(frozen=True, slots=True)
class ZoneResult:
    """Zones based on dealing range.

    Attributes:
        premium: Close in premium zone (> 50%)
        discount: Close in discount zone (< 50%)
        equilibrium: Close near equilibrium (within threshold)
        range_high: Forward-filled last swing high (top of range)
        range_low: Forward-filled last swing low (bottom)
        equilibrium_level: (high+low)/2
        ote_high: OTE 0.786 level (premium deep)
        ote_low: OTE 0.618 level
        ote_705: OTE 0.705 sweet spot
        in_ote: Close inside OTE zone [0.618, 0.786]
        premium_level: top of premium (same as range_high)
        discount_level: bottom of discount (range_low)
    """

    premium: npt.NDArray[np.bool_]
    discount: npt.NDArray[np.bool_]
    equilibrium: npt.NDArray[np.bool_]
    range_high: npt.NDArray[np.float64]
    range_low: npt.NDArray[np.float64]
    equilibrium_level: npt.NDArray[np.float64]
    ote_high: npt.NDArray[np.float64]
    ote_low: npt.NDArray[np.float64]
    ote_705: npt.NDArray[np.float64]
    in_ote: npt.NDArray[np.bool_]




def _ffill_last_swing(mask: npt.NDArray[np.bool_], price: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    n = mask.shape[0]
    idx = np.where(mask, np.arange(n), -1)
    filled = np.maximum.accumulate(idx)
    res = np.full(n, np.nan, dtype=np.float64)
    valid = filled >= 0
    res[valid] = price[filled[valid]]
    return res


def detect_zones(
    high: npt.ArrayLike,
    low: npt.ArrayLike,
    close: npt.ArrayLike,
    window_size: int = 2,
    eq_threshold: float = 0.02,
    tie: str = "first",
    swing_high: npt.NDArray[np.bool_] | None = None,
    swing_low: npt.NDArray[np.bool_] | None = None,
    confirm_lag: int | None = None,
) -> ZoneResult:
    """Detect premium/discount zones — vectorized.

    Dealing range defined by last swing high/low (forward-filled, shifted by 1 to avoid lookahead).
    Premium if close > equilibrium, discount if close < equilibrium.

    Args:
        high, low, close: OHLC (n,)
        window_size: swing detection N
        eq_threshold: fraction of range to consider equilibrium (0.02 = 2% from 50%)
        tie: Passed to ``detect_swings`` when swings computed internally.
        swing_high: Optional precomputed swing_high mask.
        swing_low: Optional precomputed swing_low mask.
        confirm_lag: Bars before a swing is usable. Defaults to ``window_size``
            for internal swings, ``0`` for injected masks (see
            :func:`goldenswing.smc_reference.detect_structure`).

    Returns:
        ZoneResult
    """
    window_size = exact_param_int(window_size, "window_size", 1)
    eq_threshold = finite_param(eq_threshold, "eq_threshold")
    if eq_threshold > 0.5:
        # A fraction of the range beyond the whole half-range
        # makes every bar "equilibrium": junk, named.
        raise ValueError(
            f"eq_threshold must be <= 0.5, got {eq_threshold!r}")
    tie = validate_tie(tie)
    resolve_confirm_lag(confirm_lag, window_size,
                        injected=swing_high is not None)
    if (swing_high is None) ^ (swing_low is None):
        raise ValueError("Either both swing_high and swing_low must be provided or neither")
    cleaned = clean_ohlc(high=high, low=low, close=close)
    h, lo, cl = cleaned["high"], cleaned["low"], cleaned["close"]
    n = h.shape[0]
    if swing_high is not None and swing_low is not None:
        sh_inj = clean_mask(swing_high, "swing_high", n) \
            & np.isfinite(h)
        sl_inj = clean_mask(swing_low, "swing_low", n) \
            & np.isfinite(lo)
    else:
        sh_inj = None
        sl_inj = None
    if n==0:
        return ZoneResult(premium=np.zeros(0,dtype=bool),discount=np.zeros(0,dtype=bool),equilibrium=np.zeros(0,dtype=bool),range_high=np.zeros(0,dtype=np.float64),range_low=np.zeros(0,dtype=np.float64),equilibrium_level=np.zeros(0,dtype=np.float64),ote_high=np.zeros(0,dtype=np.float64),ote_low=np.zeros(0,dtype=np.float64),ote_705=np.zeros(0,dtype=np.float64),in_ote=np.zeros(0,dtype=bool))
    if sh_inj is not None and sl_inj is not None:
        sh = _ffill_last_swing(sh_inj, h)
        sl = _ffill_last_swing(sl_inj, lo)
    else:
        swings = detect_swings(h, lo, window_size=window_size, tie=tie)
        sh = _ffill_last_swing(swings.swing_high, h)
        sl = _ffill_last_swing(swings.swing_low, lo)
    # shift by 1
    # A swing at s is only confirmed at bar s + lag, so shift by max(1, lag).
    shift = max(1, resolve_confirm_lag(confirm_lag, window_size, injected=sh_inj is not None))
    rh = shift_forward(sh, shift)
    rl = shift_forward(sl, shift)
    valid = np.isfinite(rh) & np.isfinite(rl) & np.isfinite(cl) & (rh > rl)
    eq = np.full(n, np.nan, dtype=np.float64)
    # Overflow-safe midpoint: (rh + rl) / 2 is inf for two
    # near-max prices, which fabricated a discount read.
    eq[valid] = rl[valid] / 2.0 + rh[valid] / 2.0
    premium = np.zeros(n, dtype=bool)
    discount = np.zeros(n, dtype=bool)
    equilibrium = np.zeros(n, dtype=bool)
    # equilibrium where |close - eq| / rng <= threshold
    with np.errstate(divide="ignore", invalid="ignore",
                     over="ignore"):
        # Long-double span: rh - rl overflows float64 at
        # near-max prices and the 0 distance read equilibrium.
        dist = (np.abs(cl.astype(np.longdouble)
                       - eq.astype(np.longdouble))
                / (rh.astype(np.longdouble)
                   - rl.astype(np.longdouble)))
    is_eq = valid & (dist <= eq_threshold)
    equilibrium[is_eq] = True
    # premium: close > eq and not equilibrium
    premium[valid & (cl > eq) & ~is_eq] = True
    discount[valid & (cl < eq) & ~is_eq] = True
    # OTE levels: 0.618, 0.705, 0.786 of range from low
    ote_low = np.full(n, np.nan, dtype=np.float64)
    ote_705 = np.full(n, np.nan, dtype=np.float64)
    ote_high = np.full(n, np.nan, dtype=np.float64)
    for frac, arr in ((0.618, ote_low), (0.705, ote_705),
                      (0.786, ote_high)):
        arr[valid] = rl[valid] * (1.0 - frac) + rh[valid] * frac
    in_ote = np.zeros(n, dtype=bool)
    in_ote[valid] = (cl[valid] >= ote_low[valid]) & (cl[valid] <= ote_high[valid])
    return ZoneResult(premium, discount, equilibrium, rh, rl, eq, ote_high, ote_low, ote_705, in_ote)
