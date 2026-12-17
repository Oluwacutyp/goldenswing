"""Causal SMC feature extraction.

Ported shapes: Nexus ``mslie/`` (MIT) — swing structure with
confirmation lag (``swing.py``: a pivot at bar i is a candidate at i,
CONFIRMED only once bar i+confirm_window has closed), liquidity
pools from confirmed swings (``liquidity_map.py``), sweep events
requiring pool + penetration + reclaim (``sweep.py``), breakout vs
confirmed structure (``breakout.py``), regime features
(``regime.py``) — all under their INV-008 causality invariant: only
bars closed at/before the decision bar are visible.

GS idiom: one pass over a pandas bar frame producing a feature frame
aligned bar-for-bar, where row t uses only bars <= t.  The invariant
is mechanized, not asserted in prose: ``leakage.assert_causal``
proves truncation invariance, and the test suite runs it.  ATR is
the repo Wilder ruler.  Features are research inputs; no live path
reads them.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...live.atr import atr_series
from .samples import exact_int

SWING_N = 3               # fractal confirm window (GS QM convention)
POOL_LOOKBACK = 20        # confirmed swings kept as liquidity pools
REGIME_WINDOW = 200       # trailing bars for ATR percentile
TREND_WINDOW = 50         # trailing SMA for trend distance
SWEEP_PENETRATION_ATR = 0.05   # Nexus sweep.py floor

FEATURE_COLUMNS = [
    "atr", "body_atr", "range_atr", "close_pos",
    "dist_swing_high_atr", "dist_swing_low_atr",
    "pool_above_atr", "pool_below_atr",
    "structure_bias", "bos_up", "bos_down", "choch_up", "choch_down",
    "sweep_high", "sweep_low", "atr_percentile", "trend_dist_atr",
]


def _is_swing_high(highs: np.ndarray, i: int, n: int) -> bool:
    return all(highs[i] > highs[k] for k in range(i - n, i + n + 1) if k != i)


def _is_swing_low(lows: np.ndarray, i: int, n: int) -> bool:
    return all(lows[i] < lows[k] for k in range(i - n, i + n + 1) if k != i)


def smc_features(bars: pd.DataFrame, swing_n: int = SWING_N) -> pd.DataFrame:
    """Causal SMC features, one row per bar (row t reads bars <= t).

    swing_n is exact: 0/-1/True fabricated pivots (a 0 window
    "confirms" every bar, a negative one reads the future).
    Corrupt frames (bool/str/inf prices, high<low, duplicate
    columns) raise instead of minting features."""
    swing = exact_int(swing_n)
    if swing is None or swing < 1:
        raise ValueError(f"swing_n must be an int >= 1, got {swing_n!r}")
    swing_n = swing
    if type(bars) is not pd.DataFrame or len(bars) == 0:
        raise ValueError("bars must be a non-empty DataFrame")
    if bars.columns.duplicated().any():
        raise ValueError("bars has duplicate columns")
    # A respelled sibling ("Close" beside "close") is a
    # second statement of the same bar field (back9c).
    from .samples import canon_identity
    canon = [canon_identity(c) if type(c) is str else None
             for c in bars.columns]
    if len(set(canon)) != len(canon):
        raise ValueError("bars has respelled duplicate columns")
    arrays = {}
    for col in ("open", "high", "low", "close"):
        if col not in bars.columns:
            raise ValueError(f"bars missing required column {col!r}")
        series = bars[col]
        if series.dtype == bool \
                or pd.api.types.is_complex_dtype(series.dtype) \
                or not pd.api.types.is_numeric_dtype(series):
            raise ValueError(
                f"bars column {col!r} must be numeric, got "
                f"dtype {series.dtype}")
        arr = series.to_numpy(dtype=float)
        if not np.all(np.isfinite(arr)) or np.any(arr <= 0):
            raise ValueError(f"bars {col} must be finite positive")
        arrays[col] = arr
    if np.any(arrays["high"] < arrays["low"]):
        raise ValueError("bars high < low")
    # Row order IS time order (back9c, the triple-barrier /
    # forecast walk-forward rule): a reversed numeric or
    # lexical string index minted "causal" features on tape
    # running future-to-past, and future bars are not
    # history.  Only a strictly increasing datetime or
    # finite numeric index states a verifiable chronology.
    idx = bars.index
    if type(idx) is pd.DatetimeIndex:
        if idx.hasnans or not idx.is_monotonic_increasing \
                or idx.has_duplicates:
            raise ValueError(
                "bars time index must be strictly increasing")
        from datetime import datetime, timedelta, timezone
        last = idx.max()
        last = last if last.tzinfo is not None \
            else last.tz_localize("UTC")
        if last > pd.Timestamp(
                datetime.now(timezone.utc) + timedelta(days=1)):
            raise ValueError(
                "bars are future-stamped — not measured history")
    elif pd.api.types.is_numeric_dtype(idx.dtype) \
            and not pd.api.types.is_bool_dtype(idx.dtype) \
            and not pd.api.types.is_complex_dtype(idx.dtype):
        vals = idx.to_numpy(dtype=float)
        if not np.all(np.isfinite(vals)) or (
                len(vals) > 1 and not np.all(np.diff(vals) > 0)):
            raise ValueError(
                "bars numeric index must be finite and strictly "
                "increasing (reversed/shuffled rows read the "
                "future as the past)")
    else:
        raise ValueError(
            f"bars index dtype {idx.dtype} states no verifiable "
            "chronology — datetime or strictly increasing "
            "numeric index required")
    for col in ("open", "close"):
        if np.any(arrays[col] < arrays["low"]) \
                or np.any(arrays[col] > arrays["high"]):
            raise ValueError(f"bars {col} outside [low, high]")
    o, h, lo, c = (arrays["open"], arrays["high"], arrays["low"],
                   arrays["close"])
    n = len(bars)
    atr = atr_series(h, lo, c)
    out = {col: np.full(n, np.nan) for col in FEATURE_COLUMNS}
    swing_highs: list[float] = []   # confirmed, chronological
    swing_lows: list[float] = []
    sma_cum = np.concatenate([[0.0], np.cumsum(c)])

    for t in range(n):
        # Confirm the pivot whose confirm window closed at bar t.
        i = t - swing_n
        if i >= swing_n:
            if _is_swing_high(h, i, swing_n):
                swing_highs.append(float(h[i]))
            if _is_swing_low(lo, i, swing_n):
                swing_lows.append(float(lo[i]))
        a = atr[t]
        out["atr"][t] = a if np.isfinite(a) else np.nan
        if not np.isfinite(a) or a <= 0:
            continue
        out["body_atr"][t] = abs(c[t] - o[t]) / a
        out["range_atr"][t] = (h[t] - lo[t]) / a
        out["close_pos"][t] = ((c[t] - lo[t]) / (h[t] - lo[t])
                               if h[t] > lo[t] else 0.5)
        if swing_highs:
            out["dist_swing_high_atr"][t] = (swing_highs[-1] - c[t]) / a
            above = [p for p in swing_highs[-POOL_LOOKBACK:] if p > c[t]]
            if above:
                out["pool_above_atr"][t] = (min(above) - c[t]) / a
        if swing_lows:
            out["dist_swing_low_atr"][t] = (c[t] - swing_lows[-1]) / a
            below = [p for p in swing_lows[-POOL_LOOKBACK:] if p < c[t]]
            if below:
                out["pool_below_atr"][t] = (c[t] - max(below)) / a
        # Structure: HH+HL = up, LH+LL = down, else 0.
        bias = 0.0
        if len(swing_highs) >= 2 and len(swing_lows) >= 2:
            hh = swing_highs[-1] > swing_highs[-2]
            hl = swing_lows[-1] > swing_lows[-2]
            lh = swing_highs[-1] < swing_highs[-2]
            ll = swing_lows[-1] < swing_lows[-2]
            bias = 1.0 if (hh and hl) else (-1.0 if (lh and ll) else 0.0)
        out["structure_bias"][t] = bias
        # Break of structure: close through the last confirmed swing.
        bos_up = bool(swing_highs and c[t] > swing_highs[-1]
                      and (t == 0 or c[t - 1] <= swing_highs[-1]))
        bos_down = bool(swing_lows and c[t] < swing_lows[-1]
                        and (t == 0 or c[t - 1] >= swing_lows[-1]))
        out["bos_up"][t] = float(bos_up)
        out["bos_down"][t] = float(bos_down)
        out["choch_up"][t] = float(bos_up and bias < 0)
        out["choch_down"][t] = float(bos_down and bias > 0)
        # Sweep: wick penetrates the last confirmed pool by the ATR
        # floor and the close reclaims it (rejection, Nexus shape).
        pen = SWEEP_PENETRATION_ATR * a
        out["sweep_high"][t] = float(bool(
            swing_highs and h[t] > swing_highs[-1] + pen
            and c[t] < swing_highs[-1]))
        out["sweep_low"][t] = float(bool(
            swing_lows and lo[t] < swing_lows[-1] - pen
            and c[t] > swing_lows[-1]))
        # Regime: ATR rank inside its trailing window only.
        start = max(0, t - REGIME_WINDOW + 1)
        window = atr[start:t + 1]
        window = window[window > 0]
        if len(window) >= 20:
            out["atr_percentile"][t] = float((window <= a).mean())
        if t + 1 >= TREND_WINDOW:
            sma = (sma_cum[t + 1] - sma_cum[t + 1 - TREND_WINDOW]) \
                / TREND_WINDOW
            out["trend_dist_atr"][t] = (c[t] - sma) / a
    # A decayed-to-denormal ATR divided into a real distance
    # overflowed to inf features; corrupt = absent (NaN).
    for col in FEATURE_COLUMNS:
        out[col] = np.where(np.isfinite(out[col]), out[col], np.nan)
    return pd.DataFrame(out, index=bars.index)[FEATURE_COLUMNS]
