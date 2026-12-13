"""Study mathematics for the chart renderers (SPEC §8.4).

The matplotlib and TradingView renderers both draw declared
studies from the signal-model registry; the calculations live
here, once, so the two mediums cannot disagree about what a
study IS.  A study is computed on ITS OWN clock's frame (the
frame named by its resolved ``clock_tf``) and aligned onto a
panel by as-of join: each panel bar takes the study's last value
at or before its own timestamp — never a value from the future,
never a re-computation on the wrong clock.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _fin(x):
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _period(x, default):
    if isinstance(x, bool):
        return default
    try:
        v = int(x)
    except (TypeError, ValueError, OverflowError):
        return default
    return v if v == x and v >= 1 else default


def _mult(x, default):
    v = _fin(x)
    return v if v is not None and v > 0 else default


def _clean_series(frame, col):
    """Numeric series with corrupt bars absent (NaN): non-finite,
    non-positive prices and duplicate columns never compute."""
    if list(frame.columns).count(col) != 1:
        return None
    v = pd.to_numeric(frame[col], errors="coerce").astype(float)
    return v.where(np.isfinite(v) & (v > 0))


def asof_align(src_index, values, panel_index) -> np.ndarray:
    """Last source value at or before each panel timestamp.

    NaN where the panel bar predates the source series. The
    source clock is sorted and deduped (last read wins) first:
    searchsorted on an unsorted clock read a LATER bar's value
    into an earlier panel bar. NaT stamps are absent on both
    sides — NaT's asi8 is int64-min, which read as "ancient"
    and handed its value to every panel bar."""
    try:
        n_panel = len(panel_index)
    except TypeError:
        return np.full(0, np.nan)
    out = np.full(n_panel, np.nan)
    try:
        vals = np.asarray(values, dtype=float)
        src_ns = np.asarray(src_index.asi8, dtype=np.int64)
        panel_ns = np.asarray(panel_index.asi8, dtype=np.int64)
    except Exception:
        return out
    if vals.ndim != 1 or len(vals) != len(src_ns) or n_panel == 0:
        return out
    keep = src_ns != np.iinfo(np.int64).min
    src_ns, vals = src_ns[keep], vals[keep]
    if len(src_ns) == 0:
        return out
    order = np.argsort(src_ns, kind="stable")
    src_ns, vals = src_ns[order], vals[order]
    last = np.ones(len(src_ns), dtype=bool)
    last[:-1] = src_ns[1:] != src_ns[:-1]
    src_ns, vals = src_ns[last], vals[last]
    pos = np.searchsorted(src_ns, panel_ns, side="right") - 1
    ok = (pos >= 0) & (panel_ns != np.iinfo(np.int64).min)
    out[ok] = vals[pos[ok]]
    return out


def _sma(values: pd.Series, window: int) -> pd.Series:
    return values.rolling(window, min_periods=1).mean()


def study_series(frame, kind: str, params: dict | None = None
                 ) -> dict | None:
    """Full-frame component series for one price/sub study kind.

    Returns {component: np.ndarray} aligned to ``frame``'s index,
    or None when the frame cannot support the study (too short,
    no volume for VWAP).  Kinds: ``bollinger`` (mid/upper/lower),
    ``atr_band`` (upper/lower), ``vwap`` (vwap), ``ao`` (ao),
    ``ema_pair`` (fast/slow)."""
    if frame is None or not isinstance(frame, pd.DataFrame) \
            or len(frame) == 0 or "close" not in frame:
        return None
    if not isinstance(params, dict):
        params = {}
    close = _clean_series(frame, "close")
    if close is None or close.notna().sum() == 0:
        return None
    if kind == "bollinger":
        period = _period(params.get("period", 20), 20)
        mult = _mult(params.get("mult", 2.0), 2.0)
        mid = _sma(close, period)
        # Slice S3 (VOL audit §1/§2 (j)): the detector measures
        # the squeeze with ddof=1 (goldenswing/features/common.py
        # rolling_std), so the chart draws the same bands — the
        # chart used ddof=0 and drew narrower bands than the
        # squeeze the detector measured.
        sd = close.rolling(period, min_periods=1).std(ddof=1)
        return {"mid": mid.to_numpy(dtype=float),
                "upper": (mid + mult * sd).to_numpy(dtype=float),
                "lower": (mid - mult * sd).to_numpy(dtype=float)}
    if kind == "atr_band":
        period = _period(params.get("period", 14), 14)
        mult = _mult(params.get("mult", 1.0), 1.0)
        if "high" not in frame or "low" not in frame:
            return None
        high = _clean_series(frame, "high")
        low = _clean_series(frame, "low")
        if high is None or low is None:
            return None
        prev = close.shift(1)
        tr = pd.concat([(high - low), (high - prev).abs(),
                        (low - prev).abs()], axis=1).max(axis=1)
        atr = tr.ewm(span=period, adjust=False,
                     min_periods=1).mean()
        return {"upper": (close + mult * atr).to_numpy(dtype=float),
                "lower": (close - mult * atr).to_numpy(dtype=float)}
    if kind == "vwap":
        vol_col = next((c for c in ("tick_volume", "volume",
                                    "real_volume")
                        if c in frame), None)
        if vol_col is None or "high" not in frame \
                or "low" not in frame:
            return None
        high = _clean_series(frame, "high")
        low = _clean_series(frame, "low")
        if high is None or low is None \
                or list(frame.columns).count(vol_col) != 1:
            return None
        vol = pd.to_numeric(frame[vol_col], errors="coerce") \
            .astype(float)
        # Corrupt volume (negative / non-finite) is absent, never
        # a negative weight minting a fabricated VWAP.
        vol = vol.where(np.isfinite(vol) & (vol >= 0))
        typical = (high + low + close) / 3.0
        weighted = (typical * vol).where(
            typical.notna() & vol.notna())
        cum_vol = vol.fillna(0.0).cumsum()
        vwap = weighted.fillna(0.0).cumsum() / cum_vol.where(
            cum_vol > 0)
        vwap = vwap.where(typical.notna())
        return {"vwap": vwap.to_numpy(dtype=float)}
    if kind == "ao":
        if "high" not in frame or "low" not in frame:
            return None
        high = _clean_series(frame, "high")
        low = _clean_series(frame, "low")
        if high is None or low is None:
            return None
        median = (high + low) / 2.0
        ao = _sma(median, 5) - _sma(median, 34)
        return {"ao": ao.to_numpy(dtype=float)}
    if kind == "trend_geometry":
        # Slice S4 (audit §3(j)/§4(j)): the trend family's
        # own geometry — the impulse origin/extreme,
        # defended swing and turn swing (pullback) / the
        # broken swing and origin (acceleration).  The
        # levels ride the spec's params (injected by
        # charts/engine.py:build_entry_study from the
        # signal's live_context); the study draws them as
        # flat lines over the formation frame.  No levels
        # means no geometry to draw — uncomputable, never
        # invented (a level read from the wrong signal
        # would be a lie on the chart).
        levels = params.get("levels")
        if not isinstance(levels, dict) or not levels:
            return None
        out = {}
        for name, price in levels.items():
            p = _fin(price)
            if p is None or p <= 0:
                continue
            out[str(name)] = np.full(len(frame), p)
        return out or None
    if kind == "ema_pair":
        fast = close.ewm(span=_period(params.get("fast", 9), 9),
                         adjust=False).mean()
        slow = close.ewm(span=_period(params.get("slow", 21), 21),
                         adjust=False).mean()
        return {"fast": fast.to_numpy(dtype=float),
                "slow": slow.to_numpy(dtype=float)}
    return None


def study_levels(frame, kind: str) -> dict | None:
    """Horizontal level studies: {name: price} or None.

    ``volume_profile`` reads the developing value area of the
    frame (causal, per-bar — the Pass 7c organ): POC / VAH / VAL
    of the frame's final state, volume basis tick_volume as the
    organ itself names it."""
    if frame is None or not isinstance(frame, pd.DataFrame) \
            or len(frame) == 0:
        return None
    if kind == "volume_profile":
        try:
            from ..live.developing_value import current_developing
            state = current_developing(frame)
        except Exception:
            return None
        if not state:
            return None
        out = {}
        for name, key in (("POC", "poc"), ("VAH", "vah"),
                          ("VAL", "val")):
            value = _fin(state.get(key))
            if value is not None and value > 0:
                out[name] = value
        return out or None
    return None
