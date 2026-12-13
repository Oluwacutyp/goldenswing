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
from ..reader.session_timeframes import trading_day_close_ns, trading_day_keys
from .common import bar_duration, cleaned_frame, finite_positive
from .state import MTFState

# Plain "sum" + an explicit all-NaN-bucket mask below (perf5):
# a lambda agg forces pandas' slow per-bucket Python path
# (~107ms vs ~4ms on the H1 warmup frame) for the identical
# result — sum(min_count=1) is sum() with NaN where the bucket
# had no finite volume.
_AGG = {"open": "first", "high": "max", "low": "min", "close": "last",
        "volume": "sum"}
_SPANS = {"4h": pd.Timedelta(hours=4), "1D": pd.Timedelta(days=1)}


def _htf_states(df: pd.DataFrame, rule: str, _cleaned_fn=None):
    """(known_at array, trend list, bias list, swing-high list,
    swing-low list) for one resampled timeframe."""
    cleaned = _cleaned_fn() if _cleaned_fn is not None \
        else cleaned_frame(df)
    if rule == "1D":
        # Trading-day bars (18:00 ET reopen), known at the
        # 17:00 ET close — UTC resample split every session
        # into two fragment candles (322 vs 267 on the export).
        grouped = cleaned.groupby(trading_day_keys(cleaned.index))
        sub = grouped.agg(_AGG)
        sub.loc[grouped["volume"].count() == 0, "volume"] = float("nan")
        sub = sub.dropna(subset=["open", "high", "low", "close"])
        if len(sub) == 0:
            return None
        states = MarketReader().read(sub)
        known_at = trading_day_close_ns(sub.index)
    else:
        resampled = cleaned.resample(rule, origin="start_day")
        sub = resampled.agg(_AGG)
        sub.loc[resampled["volume"].count() == 0, "volume"] = float("nan")
        sub = sub.dropna(subset=["open", "high", "low", "close"])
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
    # Run-length fill (perf5): the mapped HTF state changes only
    # when an HTF bar closes (~500 runs on 8000 M15 bars, not
    # 8000 tuple builds).  Tuples are read-only downstream.
    out: list[tuple] = []
    if n == 0:
        return out
    starts = np.flatnonzero(
        np.concatenate(([True], pos[1:] != pos[:-1])))
    ends = np.concatenate((starts[1:], [n]))
    empty = ("range", 0, None, None)
    for start, end in zip(starts.tolist(), ends.tolist()):
        p = int(pos[start])
        out.extend([empty if p < 0 else
                    (trends[p], biases[p], shs[p], sls[p])]
                   * (end - start))
    return out


def compute(df: pd.DataFrame, states, cfg,
            _cleaned_fn=None) -> list[MTFState]:
    idx = df.index
    if not isinstance(idx, pd.DatetimeIndex):
        try:
            idx = pd.to_datetime(idx, utc=True)
        except (ValueError, TypeError):
            return [MTFState() for _ in states]
    df = df.copy()
    df.index = idx
    h4 = _map(idx, _htf_states(df, "4h", _cleaned_fn))
    d1 = _map(idx, _htf_states(df, "1D", _cleaned_fn))
    if len(states) > len(h4):
        raise IndexError("list index out of range")
    return [MTFState(h4t, h4b, d1t, d1b, h4sh, h4sl, d1sh, d1sl,
                     (d1b + h4b
                      + (s.bias if s.bias in (1, -1) else 0)) / 3.0)
            for (h4t, h4b, h4sh, h4sl), (d1t, d1b, d1sh, d1sl), s
            in zip(h4, d1, states)]
