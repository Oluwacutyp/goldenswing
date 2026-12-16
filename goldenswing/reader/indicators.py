"""Causal indicator helpers (rolling, past-only windows)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def _price_value(v) -> float:
    """One object-dtype price: real numbers and numeric strings
    parse; bool/complex/bytes/date/timedelta junk is absent —
    float()/to_numeric would fabricate 1.0 from True, discard a
    complex imaginary part, and parse b"2600" as a price."""
    import datetime as _dt

    if isinstance(v, (bool, np.bool_, complex, np.complexfloating,
                       bytes, bytearray, _dt.date, _dt.timedelta)):
        return float("nan")
    try:
        return float(v)
    except (TypeError, ValueError, OverflowError):
        return float("nan")


def coerce_price_array(col: pd.Series) -> np.ndarray:
    """Column as float array with object-junk rejected (above)."""
    if not isinstance(col, pd.Series):
        # A bare list/tuple/array of values coerces elementwise;
        # anything else (scalar/str/dict) is absent, never a crash.
        if isinstance(col, (list, tuple, np.ndarray)):
            return _float_array(col)
        return np.full(0, np.nan)
    if col.dtype.kind in "bcmM":
        # bool/complex/timedelta/datetime prices are absent —
        # to_numeric fabricated 1.0 / the real part / seconds.
        return np.full(len(col), np.nan)
    if col.dtype.kind == "O":
        return np.array([_price_value(v) for v in col], dtype=float)
    try:
        return pd.to_numeric(col, errors="coerce") \
            .to_numpy(dtype=float, na_value=np.nan)
    except (TypeError, ValueError):
        try:
            return pd.to_numeric(col, errors="coerce") \
                .to_numpy(dtype=float)
        except (TypeError, ValueError):
            return np.full(len(col), np.nan)


def _float_array(values) -> np.ndarray:
    """1-D float array with junk absent (NaN), never fabricated.

    ``np.asarray(values, dtype=float)`` cast True -> 1.0, discarded
    a complex imaginary part, read datetime64 as epoch-ns and
    timedelta64 as seconds, and parsed b"3700" as a price.  Clean
    numeric arrays pass through; object/string entries parse via
    :func:`_price_value` (numeric strings still parse).  A scalar /
    matrix / generator is absent (empty)."""
    if isinstance(values, pd.Series):
        return coerce_price_array(values)
    if isinstance(values, (list, tuple)):
        if any(isinstance(v, (list, tuple, dict, set, np.ndarray))
               for v in values):
            return np.full(0, np.nan)  # matrix is absent
        return np.array([_price_value(v) for v in values], dtype=float)
    try:
        arr = np.asarray(values)
    except (TypeError, ValueError):
        return np.full(0, np.nan)
    if arr.ndim != 1:
        return np.full(0, np.nan)
    if arr.dtype.kind in "bcmM":
        return np.full(len(arr), np.nan)
    if arr.dtype.kind in "OU":
        return np.array([_price_value(v) for v in arr], dtype=float)
    if arr.dtype.kind == "S":
        return np.full(len(arr), np.nan)
    try:
        return arr if arr.dtype == np.float64 else arr.astype(float)
    except (TypeError, ValueError, OverflowError):
        return np.full(len(arr), np.nan)


def _column(df, name: str) -> pd.Series:
    """One column as float; missing/non-numeric is absent (all-NaN),
    never a crash in the live path."""
    if not isinstance(df, pd.DataFrame) or name not in df.columns:
        idx = df.index if isinstance(df, pd.DataFrame) else None
        return pd.Series(np.nan, index=idx, dtype=float)
    col = df[name]
    # Duplicate column (ambiguous) / bool / complex / timedelta /
    # datetime dtype is absent — to_numeric would crash on the
    # duplicate and fabricate prices from the rest (True -> 1.0,
    # complex discards its imaginary part, timedelta -> seconds).
    if not isinstance(col, pd.Series) or col.dtype.kind in "bcmM":
        return pd.Series(np.nan, index=df.index, dtype=float)
    return pd.Series(coerce_price_array(col), index=df.index,
                     dtype=float)


def _period(period, default: int) -> int:
    if isinstance(period, bool):
        return default
    try:
        p = int(period)
    except (TypeError, ValueError, OverflowError):
        return default
    return p if p >= 1 else default


def true_range(df: pd.DataFrame) -> pd.Series:
    high, low, close = _column(df, "high"), _column(df, "low"), _column(df, "close")
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    # A corrupt bar (non-finite / non-positive / inverted, or a
    # corrupt previous close) has no true range — NaN, absent,
    # never inf/negative evidence.  Clean frames are identical.
    sound = (
        np.isfinite(high) & np.isfinite(low) & np.isfinite(close)
        & (high > 0) & (low > 0) & (close > 0) & (high >= low)
        & (prev_close.isna() | (np.isfinite(prev_close) & (prev_close > 0)))
    )
    return tr.where(sound)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ATR, textbook seeding.

    Canonical: ``goldenswing.live.atr.atr_series`` (matches ``ta``
    exactly).  The old causal-EWM seed converged to it; the canonical
    is kept so every consumer reads one ruler.
    """
    from ..live.atr import atr_series as _canonical_atr_series
    if not isinstance(df, pd.DataFrame):
        return pd.Series(dtype=float)
    return pd.Series(
        _canonical_atr_series(_column(df, "high"), _column(df, "low"),
                              _column(df, "close"), _period(period, 14)),
        index=df.index)


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """Causal EWM (alpha = 1/period, adjust=False) matching pandas."""
    values = _float_array(values)
    n = len(values)
    out = np.full(n, np.nan)
    if n == 0:
        return out
    alpha = 1.0 / _period(period, 50)
    acc = None
    for i in range(n):
        v = values[i]
        if not np.isfinite(v):
            out[i] = acc if acc is not None else np.nan
            continue
        acc = v if acc is None else alpha * v + (1.0 - alpha) * acc
        out[i] = acc
    return out


def rolling_percentile(values: np.ndarray, window: int) -> np.ndarray:
    """Percentile (0..100) of each value within its trailing window,
    including itself.  Warm-up bars use whatever history exists."""
    values = _float_array(values)
    n = len(values)
    # Window past the frame is exactly window == n (trailing
    # all-history); clamping also stops a huge configured
    # window allocating window-sized padding (OOM).
    window = min(_period(window, 252), max(n, 1))
    out = np.full(n, 50.0)
    if n == 0:
        return out
    # Chunked window matrix (perf3): count of finite window
    # values <= the bar's own, over the finite count — the same
    # ratio the per-bar mean computed (counts are small integers,
    # exact in float; the division is the identical operation).
    padded = np.concatenate(
        (np.full(window - 1, np.nan), values))
    windows = np.lib.stride_tricks.sliding_window_view(
        padded, window)
    finite_v = np.isfinite(values)
    chunk = max(1, (1 << 22) // window)
    for start in range(0, n, chunk):
        block = windows[start:start + chunk]
        finite_w = np.isfinite(block)
        denom = finite_w.sum(axis=1)
        counts = (finite_w
                  & (block <= values[start:start + chunk, None])
                  ).sum(axis=1)
        ok = finite_v[start:start + chunk] & (denom > 0)
        out[start:start + chunk] = np.where(
            ok, 100.0 * (counts / np.maximum(denom, 1)), 50.0)
    return out


def body_ratio(df: pd.DataFrame, atr_s: pd.Series) -> np.ndarray:
    """Signed candle body in ATR units: (close-open)/ATR."""
    body = (_column(df, "close").to_numpy(dtype=float)
            - _column(df, "open").to_numpy(dtype=float))
    a = _float_array(atr_s)
    if len(a) != len(body):
        return np.full(len(body), np.nan)
    a = np.where(np.isfinite(a) & (a > 0), a, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = body / a
    return np.where(np.isfinite(out), out, np.nan)
