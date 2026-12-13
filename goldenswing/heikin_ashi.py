"""Heikin-Ashi seam + OHLC validity (candle lane 2026-12-12).

Three copies of the HA recursion existed (hierarchy playbooks,
charts engine, study page) and all shared one death: the
ha_open recursion propagates a single corrupt bar (NaN/inf/
negative/inverted) into EVERY later bar — HA earners silently
dead and HA charts blank from that bar to the end of the
frame, forever, with no error anywhere.

One seam now: a corrupt bar reads absent (all-NaN HA row) and
the recursion reseeds at the next valid bar exactly as it
seeds at bar 0.  Clean frames are byte-identical to the old
recursion.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def valid_ohlc(o, h, l, c) -> np.ndarray:
    """Per-bar geometric possibility: finite, positive, and
    open/close inside [low, high]."""
    o, h, l, c = (np.asarray(x, dtype=float) for x in (o, h, l, c))
    return (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
            & np.isfinite(c) & (o > 0) & (h > 0) & (l > 0)
            & (c > 0) & (h >= np.maximum(o, c))
            & (l <= np.minimum(o, c)))


def bar_ok(o, h, l, c, i: int) -> bool:
    """Single-bar validity for index-based geometry seams."""
    try:
        vals = [float(o[i]), float(h[i]), float(l[i]), float(c[i])]
    except (IndexError, TypeError, ValueError, KeyError):
        return False
    oo, hh, ll, cc = vals
    return (all(np.isfinite(vals)) and min(vals) > 0
            and hh >= max(oo, cc) and ll <= min(oo, cc))


def heikin_ashi_arrays(o, h, l, c):
    """(ha_o, ha_h, ha_l, ha_c); corrupt bars absent, recursion
    reseeds after them instead of poisoning the frame."""
    o, h, l, c = (np.asarray(x, dtype=float) for x in (o, h, l, c))
    n = len(c)
    ha_o = np.full(n, np.nan)
    ha_h = np.full(n, np.nan)
    ha_l = np.full(n, np.nan)
    ha_c = np.full(n, np.nan)
    ok = valid_ohlc(o, h, l, c)
    prev_o = prev_c = None
    for i in range(n):
        if not ok[i]:
            prev_o = prev_c = None
            continue
        ha_c[i] = (o[i] + h[i] + l[i] + c[i]) / 4.0
        ha_o[i] = ((o[i] + c[i]) / 2.0 if prev_o is None
                   else (prev_o + prev_c) / 2.0)
        ha_h[i] = max(h[i], ha_o[i], ha_c[i])
        ha_l[i] = min(l[i], ha_o[i], ha_c[i])
        prev_o, prev_c = ha_o[i], ha_c[i]
    return ha_o, ha_h, ha_l, ha_c


def heikin_ashi_frame(df: pd.DataFrame) -> pd.DataFrame:
    o, h, l, c = (df[k].to_numpy(dtype=float)
                  for k in ("open", "high", "low", "close"))
    ha_o, ha_h, ha_l, ha_c = heikin_ashi_arrays(o, h, l, c)
    return pd.DataFrame(
        {"open": ha_o, "high": ha_h, "low": ha_l, "close": ha_c},
        index=df.index)
