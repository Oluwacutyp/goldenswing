"""Urgency score (0-100) for order execution decisions.

The owner's bot's ``UrgencyScoreCalculator``: base 50 + session
(London +20, NY +30) + ATR velocity (fast moves +10/+20/+40) + RSI
(extreme +15, neutral -10) + zone proximity (+20/+40).  This module
is that formula adapted to what this engine actually has:

- Session from the engine's DST-aware session names (london +20,
  overlap/newyork +30 — overlap is London+NY both open, so it takes
  the NY weight; asia/off 0).
- ATR velocity: current ATR vs the mean of the last 14 ATR readings
  (same +10/+20/+40 bands at >5% / >15% / >30%).
- Zone proximity: price inside the POI zone +40; within 0.5 ATR of
  an edge +20; within 1.0 ATR +10 (the old bot's SMC OB/OS bands).
- NO RSI term: this engine computes no RSI in its features, and an
  urgency score must not invent one.  Dropped deliberately and
  documented, not silently approximated.

Urgency is DISPATCH CONTEXT, recorded on the verdict and the signal
record.  It never overrides the engine's no-chase discipline: it can
make execution MORE patient (market -> limit at a thick level), it
never converts a limit into a market at a worse-than-POI price (see
``select_order_type``).  Fail-open to 50.0 on any error.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

BASE = 50.0
SESSION_BONUS = {"london": 20.0, "overlap": 30.0, "newyork": 30.0}
ATR_FAST = 0.30
ATR_MID = 0.15
ATR_SLOW = 0.05


def _finite_pos(x) -> float | None:
    if isinstance(x, (bool, str, bytes)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def _sound_frame(frame) -> bool:
    """Every bar geometrically possible.  A corrupt frame's ATR
    is inf/NaN, and inf ATR made the zone distance 0 — inside
    the zone, +40, fabricated (NaN frame scored 100)."""
    if not isinstance(frame, pd.DataFrame):
        return False
    if not {"high", "low", "close"}.issubset(frame.columns):
        return False
    try:
        arr = {}
        for c in ("high", "low", "close"):
            if not pd.api.types.is_numeric_dtype(frame[c]) \
                    or pd.api.types.is_bool_dtype(frame[c]):
                return False
            arr[c] = frame[c].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — corrupt frame is absent
        return False
    for v in arr.values():
        if not np.all(np.isfinite(v)) or not np.all(v > 0):
            return False
    return not (np.any(arr["high"] < arr["low"])
                or np.any(arr["high"] < arr["close"])
                or np.any(arr["low"] > arr["close"]))


def _atr_series(frame: pd.DataFrame, period: int = 14) -> np.ndarray:
    """Simple-moving-average ATR series over ``frame`` (self-consistent
    for the velocity ratio — current vs its own mean).  Wilder's ATR
    lives in live/multitf; the velocity needs a SERIES, not a point.
    """
    if not _sound_frame(frame) or not len(frame):
        return np.array([])
    if isinstance(period, bool) or not isinstance(period, int) \
            or period <= 0:
        period = 14
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    prev = np.concatenate([[close[0]], close[:-1]])
    tr = np.maximum(high - low,
                    np.maximum(np.abs(high - prev), np.abs(low - prev)))
    if len(tr) < period:
        return np.array([float(np.mean(tr))]) if len(tr) else np.array([])
    return pd.Series(tr).rolling(period).mean().dropna().to_numpy(float)


def _zone_distance(price: float, zone: dict | None,
                   atr: float) -> float | None:
    """Distance from ``price`` to the POI zone in ATR units: 0 when
    inside the zone, else edge distance / ATR.  None when the zone
    or ATR is unusable."""
    atr = _finite_pos(atr)
    price = _finite_pos(price)
    if not isinstance(zone, dict) or atr is None or price is None:
        return None
    # Both edges must be present and possible: a missing bottom
    # defaulted to 0 and read every price as inside (+40); a NaN
    # edge / inf top did the same through the inside check.
    bottom = _finite_pos(zone.get("bottom"))
    top = _finite_pos(zone.get("top"))
    if bottom is None or top is None or top <= bottom:
        return None
    if bottom <= price <= top:
        return 0.0
    return min(abs(price - bottom), abs(price - top)) / atr


def urgency_score(price: float, *, session: str | None,
                  zone: dict | None, frame: pd.DataFrame | None,
                  ) -> float:
    """Urgency 0-100 for an order decision at ``price``.

    ``session`` is the engine session name (asia/london/overlap/
    newyork/off); ``zone`` the POI band; ``frame`` the H1 closed
    bars (ATR velocity source).  Any missing input degrades its
    term to 0 — never a crash, never a fabricated term.
    """
    # A corrupt price is no dispatch reading at all: fail open
    # to BASE (the documented contract), never session+zone
    # points priced off NaN/inf/negative.
    if _finite_pos(price) is None:
        return BASE
    try:
        urgency = BASE
        sess = session.strip().lower() \
            if isinstance(session, str) else ""
        urgency += SESSION_BONUS.get(sess, 0.0)
        atr_now = None
        if _sound_frame(frame) and len(frame) >= 2:
            series = _atr_series(frame)
            if len(series) >= 2:
                atr_now = _finite_pos(series[-1])
                mean_atr = _finite_pos(np.mean(series[-14:]))
                if atr_now is not None and mean_atr is not None:
                    vel = atr_now / mean_atr - 1.0
                    if vel > ATR_FAST:
                        urgency += 40.0
                    elif vel > ATR_MID:
                        urgency += 20.0
                    elif vel > ATR_SLOW:
                        urgency += 10.0
        if atr_now is None and _sound_frame(frame) \
                and len(frame) >= 2:
            # Too few bars for a velocity series: still measure the
            # zone distance on a single ATR reading.
            from .multitf import atr14

            atr_now = _finite_pos(atr14(frame))
        dist = _zone_distance(float(price), zone, atr_now or 0.0)
        if dist is not None:
            if dist <= 0.0:
                urgency += 40.0
            elif dist < 0.5:
                urgency += 20.0
            elif dist < 1.0:
                urgency += 10.0
        from ..finite import clamp_finite
        return clamp_finite(urgency, 0.0, 100.0, BASE)
    except Exception:
        return BASE
