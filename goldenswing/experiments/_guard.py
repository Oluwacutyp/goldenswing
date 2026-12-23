"""Degenerate-input seam for the experiments package.

Every experiment organ shares the same failure shapes: NaN/inf
prices or ATRs compare False against every gate and sail through
as fabricated setups/outcomes, direction 0/2 falls into the short
branch, negative indices wrap to the LAST bar (lookahead), and
NaN R values poison aggregate stats.  One seam: corrupt input
reads absent, never as evidence.  Clean inputs are untouched.

Round13: exact producer scalars only — a huge exact int crashed
``float()`` out of fin/pos/clean_rs/pf (OverflowError was not
caught), and string/bytes/bool/Decimal/subclass dress parsed
into prices no producer declared.  Rosters are exact
list/tuple/ndarray (a generator is exhausted by its first
reader, a dict/str roster is not outcomes), and bar frames are
exact DataFrames with unique numeric OHLC columns (duplicate
``open`` columns returned a 2-D array, string prices parsed).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def fin(x) -> float | None:
    """Finite exact float or None (absent)."""
    if type(x) not in _EXACT_NUMBERS:
        return None
    try:
        v = float(x)
    except (OverflowError, ValueError):
        return None
    return v if math.isfinite(v) else None


def pos(x) -> float | None:
    """Finite positive exact float or None."""
    v = fin(x)
    return v if v is not None and v > 0 else None


def dir_ok(d) -> bool:
    return type(d) in _EXACT_INTS and int(d) in (1, -1)


def idx_ok(i, n: int) -> bool:
    return type(i) in _EXACT_INTS and type(n) in _EXACT_INTS \
        and 0 <= int(i) < int(n) <= 10 ** 7


def clean_rs(rs) -> list[float]:
    """Finite R values only — corrupt outcomes never poison stats."""
    if type(rs) not in (list, tuple, np.ndarray) \
            or isinstance(rs, np.ma.MaskedArray) \
            or len(rs) > 1_000_000:
        return []
    out = []
    for r in list(rs):
        v = fin(r)
        if v is not None and abs(v) <= 1e6:
            out.append(v)
    return out


def pf(rs) -> float:
    """Profit factor over finite Rs; nan when nothing measurable."""
    vals = clean_rs(rs)
    if not vals:
        return float("nan")
    wins = sum(r for r in vals if r > 0)
    losses = -sum(r for r in vals if r < 0)
    if losses > 0:
        return wins / losses
    return float("inf") if wins > 0 else float("nan")


def atr_array(states, n: int) -> np.ndarray:
    """Per-bar ATR from states; corrupt/missing reads NaN (absent),
    never inf (an infinite ATR passes every ``atr > 0`` gate)."""
    if type(n) not in _EXACT_INTS or not 0 <= int(n) <= 10 ** 7:
        return np.full(0, np.nan)
    n = int(n)
    out = np.full(n, np.nan)
    if type(states) not in (list, tuple):
        return out
    for i, s in enumerate(states[:n]):
        try:
            raw = getattr(s, "atr", None)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001,S112 - evil state absent
            continue
        v = pos(raw)
        if v is not None:
            out[i] = v
    return out


def bar_arrays(df):
    """(open, high, low, close) float arrays, or None when the frame
    lacks usable OHLC columns."""
    if type(df) is not pd.DataFrame:
        return None
    cols = list(df.columns)
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return None
    out = []
    for c in ("open", "high", "low", "close"):
        series = df[c]
        if type(series) is not pd.Series \
                or series.dtype.kind not in "fiu":
            return None
        try:
            out.append(series.to_numpy(dtype=float, copy=True))
        except (TypeError, ValueError, OverflowError):
            return None
    if len({len(a) for a in out}) != 1:
        return None
    return tuple(out)


def bar_finite(o, h, l, c, i) -> bool:
    """Bar usable as evidence: in range, all finite positive,
    high >= low.  Body containment is geometry's job (heikin_ashi
    bar_ok); walks only need prices that cannot fabricate fills."""
    arrays = (o, h, l, c)
    if any(type(a) not in (list, tuple, np.ndarray)
           or isinstance(a, np.ma.MaskedArray) for a in arrays):
        return False
    try:
        n = min(len(a) for a in arrays)
    except (TypeError, ValueError):
        return False
    if not idx_ok(i, n):
        return False
    vals = [pos(a[int(i)]) for a in arrays]
    return all(v is not None for v in vals) and vals[1] >= vals[2]
