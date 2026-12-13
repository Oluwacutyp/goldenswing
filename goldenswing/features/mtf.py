"""Multi-timeframe context: H4 and D1 read with the SAME MarketReader,
mapped causally onto the H1 bars.

An HTF bar's reader state is only *known* when that bar closes, so an
H1 bar starting at ``ts`` uses the last HTF state whose bar end is
``<= ts + 1h`` (the H1 bar's own close — the moment its features are
evaluated and any signal would fire).  Completed bars only: a
still-forming H4/D1 bar never contributes.  HTF key levels are the
most recent confirmed HTF swing high/low from the mapped state.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..reader.reader import MarketReader
from .common import bar_duration, cleaned_frame, finite_positive
from .state import MTFState

_AGG = {"open": "first", "high": "max", "low": "min", "close": "last",
        "volume": lambda s: s.sum(min_count=1)}
_SPANS = {"4h": pd.Timedelta(hours=4), "1D": pd.Timedelta(days=1)}


def _htf_states(df: pd.DataFrame, rule: str):
    """(known_at array, trend list, bias list, swing-high list,
    swing-low list) for one resampled timeframe."""
    sub = cleaned_frame(df).resample(rule, origin="start_day").agg(
        _AGG).dropna(subset=["open", "high", "low", "close"])
    if len(sub) == 0:
        return None
    states = MarketReader().read(sub)
    known_at = (sub.index + _SPANS[rule]).asi8
    trends = [s.trend for s in states]
    biases = [s.bias if s.bias in (1, -1) else 0 for s in states]
    def _swing_price(swings):
        if not swings:
            return None
        p = swings[-1].price
        return float(p) if finite_positive(p) else None
    shs = [_swing_price(s.recent_swing_highs) for s in states]
    sls = [_swing_price(s.recent_swing_lows) for s in states]
    return known_at, trends, biases, shs, sls


def _map(h1_index: pd.DatetimeIndex, packed) -> list[tuple]:
    n = len(h1_index)
    if packed is None:
        return [("range", 0, None, None)] * n
    known_at, trends, biases, shs, sls = packed
    # int64-ns keys (perf3): the object-Timestamp searchsorted
    # compared Python datetimes per probe.  Ordering is the
    # identical instant ordering; NaT (iNaT) sorts before every
    # real instant on both paths, so a NaT bar maps to no HTF
    # state exactly as the Timestamp comparison read it.
    keys = h1_index.asi8 + bar_duration(h1_index).value
    pos = np.searchsorted(known_at, keys, side="right") - 1
    out = []
    for p in pos:
        if p < 0:
            out.append(("range", 0, None, None))
        else:
            out.append((trends[p], biases[p], shs[p], sls[p]))
    return out


def compute(df: pd.DataFrame, states, cfg) -> list[MTFState]:
    idx = df.index
    if not isinstance(idx, pd.DatetimeIndex):
        try:
            idx = pd.to_datetime(idx, utc=True)
        except (ValueError, TypeError):
            return [MTFState() for _ in states]
    df = df.copy()
    df.index = idx
    h4 = _map(idx, _htf_states(df, "4h"))
    d1 = _map(idx, _htf_states(df, "1D"))
    out: list[MTFState] = []
    for t, s in enumerate(states):
        h4t, h4b, h4sh, h4sl = h4[t]
        d1t, d1b, d1sh, d1sl = d1[t]
        out.append(MTFState(
            h4_trend=h4t, h4_bias=h4b, d1_trend=d1t, d1_bias=d1b,
            h4_swing_high=h4sh, h4_swing_low=h4sl,
            d1_swing_high=d1sh, d1_swing_low=d1sl,
            alignment=(d1b + h4b
                       + (s.bias if s.bias in (1, -1) else 0)) / 3.0,
        ))
    return out
