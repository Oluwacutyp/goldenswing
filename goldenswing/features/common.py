"""Shared causal helpers for the feature layer.

Everything here is trailing-only: the value at bar ``t`` is a function of
bars ``<= t`` (or, for peer alignment, of peer bars whose timestamp is
``<=`` the gold bar's timestamp).  No centred windows, no full-series
normalisation — the truncation test in tests/test_features_no_lookahead.py
proves the whole layer honours that.

Degenerate-input contract (features lane audit): a corrupt bar
(non-finite, non-positive, or geometrically impossible OHLC) is
ABSENT data, never evidence.  ``ohlcv_arrays`` — the one seam every
family reads bars through — maps such bars to all-NaN so rolling
windows skip them and comparisons against them are false, instead of
an inf high minting a rejection wick or a negative close dragging a
mid-band through zero.  Clean frames pass through byte-identical.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _column(df: pd.DataFrame, name: str) -> np.ndarray:
    """One OHLCV column as float; a missing or non-numeric column is
    absent data (all-NaN), never a crash in the live path."""
    n = len(df)
    if name not in df.columns:
        return np.full(n, np.nan)
    series = df[name]
    if getattr(series, "dtype", None) is not None \
            and series.dtype.kind not in "fiu":
        # String/bool/object prices are corrupt reads, not numbers
        # to coerce into bars that never traded ("5" -> 5.0,
        # True -> 1.0 minted evidence upstream of every family).
        return np.full(n, np.nan)
    try:
        return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    except (TypeError, ValueError, OverflowError):
        return np.full(n, np.nan)


def valid_ohlc_mask(open_: np.ndarray, high: np.ndarray,
                    low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """Finite, positive, geometrically possible bars only."""
    return (
        np.isfinite(open_) & np.isfinite(high)
        & np.isfinite(low) & np.isfinite(close)
        & (open_ > 0) & (high > 0) & (low > 0) & (close > 0)
        & (high >= np.maximum(open_, close))
        & (low <= np.minimum(open_, close))
    )


def ohlcv_arrays(df: pd.DataFrame) -> dict[str, np.ndarray]:
    open_ = _column(df, "open")
    high = _column(df, "high")
    low = _column(df, "low")
    close = _column(df, "close")
    volume = _column(df, "volume")
    ok = valid_ohlc_mask(open_, high, low, close)
    if not ok.all():
        open_ = np.where(ok, open_, np.nan)
        high = np.where(ok, high, np.nan)
        low = np.where(ok, low, np.nan)
        close = np.where(ok, close, np.nan)
    vol_ok = np.isfinite(volume) & (volume >= 0)
    if not vol_ok.all():
        volume = np.where(vol_ok, volume, np.nan)
    return {"open": open_, "high": high, "low": low, "close": close,
            "volume": volume, "valid": ok}


def cleaned_frame(df: pd.DataFrame) -> pd.DataFrame:
    """``df`` with corrupt bars blanked to NaN — for resampling seams
    (MTF / daily cloud) where an inf high would otherwise become the
    HTF bar's high.  Index and clean values are preserved."""
    a = ohlcv_arrays(df)
    return pd.DataFrame(
        {k: a[k] for k in ("open", "high", "low", "close", "volume")},
        index=df.index)


def finite_positive(x) -> bool:
    """Exact finite positive measurement: bool/str/Decimal are
    not prices, and a huge int is absent, not an OverflowError."""
    if isinstance(x, bool) or not isinstance(
            x, (int, float, np.integer, np.floating)):
        return False
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(v) and v > 0


def _window(window) -> int | None:
    if isinstance(window, bool):
        return None
    try:
        import operator
        w = operator.index(window)
    except TypeError:
        return None
    return w if 1 <= w <= 10 ** 7 else None


def rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    """Trailing mean including the current bar; warm-up uses the bars
    that exist (min_periods=1).  NaNs are skipped per-window.  A
    degenerate window is absent data, never a crash."""
    w = _window(window)
    if w is None:
        return np.full(len(values), np.nan)
    s = pd.Series(values)
    return s.rolling(w, min_periods=1).mean().to_numpy(dtype=float)


def rolling_std(values: np.ndarray, window: int) -> np.ndarray:
    w = _window(window)
    if w is None:
        return np.full(len(values), np.nan)
    s = pd.Series(values)
    return s.rolling(w, min_periods=min(2, w)).std(ddof=1).to_numpy(dtype=float)


def rolling_max(values: np.ndarray, window: int) -> np.ndarray:
    w = _window(window)
    if w is None:
        return np.full(len(values), np.nan)
    s = pd.Series(values)
    return s.rolling(w, min_periods=1).max().to_numpy(dtype=float)


def rolling_min(values: np.ndarray, window: int) -> np.ndarray:
    w = _window(window)
    if w is None:
        return np.full(len(values), np.nan)
    s = pd.Series(values)
    return s.rolling(w, min_periods=1).min().to_numpy(dtype=float)


def rolling_sum(values: np.ndarray, window: int) -> np.ndarray:
    w = _window(window)
    if w is None:
        return np.full(len(values), np.nan)
    s = pd.Series(values)
    return s.rolling(w, min_periods=1).sum().to_numpy(dtype=float)


def bar_duration(index: pd.DatetimeIndex) -> pd.Timedelta:
    """The frame's bar length: median positive spacing, 1h fallback.

    The causality seams compare bar ENDS.  Hardcoding 1h was correct
    only for H1 input — on an M5 frame it admitted an HTF bar ending
    up to an hour after the bar being featurized, and a daily peer's
    close was visible from 01:00 on its own day."""
    if len(index) >= 2:
        diffs = np.diff(index.asi8)
        diffs = diffs[diffs > 0]
        if len(diffs):
            return pd.Timedelta(int(np.median(diffs)), unit="ns")
    return pd.Timedelta(hours=1)


def _utc_index(index) -> pd.DatetimeIndex | None:
    if not isinstance(index, pd.DatetimeIndex):
        return None
    if getattr(index, "tz", None) is None:
        return index.tz_localize("UTC")
    return index.tz_convert("UTC")


def align_peer_close(gold_index: pd.DatetimeIndex,
                     peer: pd.DataFrame | None) -> np.ndarray:
    """Causal as-of alignment of a peer close series onto gold bars.

    For each gold bar the value is the close of the last peer bar
    whose *end* is ``<=`` the gold bar's end (the moment features
    are evaluated).  Bar lengths are inferred from each frame's own
    spacing, so an hourly peer on hourly gold behaves exactly as
    before while a daily peer only becomes visible once its day has
    completed.  All-NaN when the peer frame is missing/degenerate;
    corrupt peer closes are absent, never a ratio.  Gold bars may
    arrive in any order."""
    n = len(gold_index)
    out = np.full(n, np.nan)
    if not isinstance(peer, pd.DataFrame) or len(peer) == 0 \
            or "close" not in peer.columns:
        return out
    p_index = _utc_index(peer.index)
    g_index = _utc_index(gold_index)
    if p_index is None or g_index is None:
        return out
    close = _column(peer, "close")
    close = np.where(np.isfinite(close) & (close > 0), close, np.nan)
    order = np.argsort(p_index.asi8, kind="stable")
    p_sorted = p_index[order]
    c_sorted = close[order]
    keep = np.ones(len(p_sorted), dtype=bool)
    if len(p_sorted) > 1:
        keep[:-1] = p_sorted.asi8[:-1] != p_sorted.asi8[1:]
    p_sorted, c_sorted = p_sorted[keep], c_sorted[keep]
    peer_ends = (p_sorted + bar_duration(p_sorted)).asi8
    gold_ends = (g_index + bar_duration(g_index)).asi8
    pos = np.searchsorted(peer_ends, gold_ends, side="right") - 1
    hit = pos >= 0
    out[hit] = c_sorted[pos[hit]]
    return out


def utc_day_starts(index: pd.DatetimeIndex) -> np.ndarray:
    """Integer day id (days since epoch, UTC) per bar — for session VWAP
    resets and other per-day grouping without string keys.  NaT bars
    get unique negative ids so each resets its own session instead of
    grouping into a phantom day."""
    idx = index
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    raw = np.asarray(idx.normalize().view("int64"))
    days = raw // 86_400_000_000_000
    nat = idx.isna()
    if nat.any():
        days = days.copy()
        days[nat] = -1 - np.arange(len(days))[nat]
    return days
