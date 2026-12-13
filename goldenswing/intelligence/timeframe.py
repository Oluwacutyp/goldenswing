"""Independent per-timeframe market intelligence (blueprint §4.1).

Each timeframe owns its own reader and market state, computed from
ITS OWN closed bars only.  A timeframe must be intelligible on its
own: H4 does not need H1 to tell it what its own swing structure
is, and an M5 structure break never rewrites H4 structure.

Interfaces (blueprint §4.1):
- ``get_timeframe_snapshot(symbol, timeframe, as_of)``
- ``evaluate_timeframe(symbol, timeframe, as_of, requested_analyses)``
- ``get_timeframe_chart_spec(symbol, timeframe, as_of, overlays)``

No lookahead: every read uses only bars closed by ``as_of`` (the
frames passed in are already closed-bars-only; the snapshot asserts
its last close is closed by ``as_of``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .data import NINE_TFS, TF_MINUTES, sound_bars, to_utc

STRUCTURES = ("uptrend", "downtrend", "range", "unclear")
REGIMES = ("trend", "range", "compression", "transition", "unclear")

# The ladder, top first; each timeframe's context is the one above
# it (D1 is its own context — W1 is not in the slice).
LADDER = NINE_TFS

SOURCE_BY_TF = {
    "D1": "derived:closed-H1 (oanda)",
    "H4": "derived:closed-H1 (oanda)",
    "H2": "derived:closed-H1 (oanda)",
    "H1": "oanda XAUUSD H1",
    "M30": "derived:closed-M15 (oanda)",
    "M15": "oanda XAUUSD M15",
    "M5": "oanda XAUUSD M5",
    "M3": "derived:closed-M1 (dukascopy)",
    "M1": "dukascopy XAUUSD bid M1",
}


@dataclass(frozen=True)
class TimeframeState:
    """One timeframe's independent market state at one ``as_of``."""
    symbol: str
    timeframe: str
    as_of: pd.Timestamp
    last_close_ts: pd.Timestamp
    last_close: float
    structure: str
    regime: str
    atr: float
    swings: tuple = ()       # [{"ts", "price", "kind": "high"|"low"}]
    levels: tuple = ()       # [{"price", "kind": "support"|"resistance", "ts"}]
    n_bars: int = 0
    data_quality: str = "ok"  # ok | stale | missing | gap
    source: str = ""
    provenance: str = ""     # feature parameters + data version

    def summary(self) -> str:
        return (f"{self.timeframe}: {self.structure}/{self.regime}, "
                f"last {self.last_close:.2f} @ {self.last_close_ts}, "
                f"ATR {self.atr:.2f}, {len(self.swings)} swings")


def _atr(frame: pd.DataFrame, n: int = 14) -> float:
    frame = sound_bars(frame)
    if not len(frame) or n <= 0:
        return 0.0
    high, low, close = frame["high"], frame["low"], frame["close"]
    prev = close.shift(1)
    tr = pd.concat([(high - low).abs(), (high - prev).abs(),
                    (low - prev).abs()], axis=1).max(axis=1)
    val = float(tr.tail(n).mean())
    return val if math.isfinite(val) else 0.0


def _swings(frame: pd.DataFrame, window: int = 3,
            limit: int = 8) -> list[dict]:
    """Pivot swings: a bar whose high (low) is the max (min) over
    ``window`` bars either side.  Exact bar time + price."""
    frame = sound_bars(frame)
    if window <= 0 or limit <= 0:
        return []
    highs, lows = frame["high"], frame["low"]
    out: list[dict] = []
    for i in range(window, len(frame) - window):
        h = highs.iloc[i]
        l = lows.iloc[i]
        if h == highs.iloc[i - window:i + window + 1].max():
            out.append({"ts": frame.index[i], "price": float(h),
                        "kind": "high"})
        if l == lows.iloc[i - window:i + window + 1].min():
            out.append({"ts": frame.index[i], "price": float(l),
                        "kind": "low"})
    # Most recent first, cap the count.
    out.sort(key=lambda s: s["ts"], reverse=True)
    return out[:limit]


def _structure(frame: pd.DataFrame, swings: list[dict]) -> str:
    """Structure from the timeframe's OWN swings: rising swing highs
    + rising swing lows = uptrend; falling = downtrend; else range
    or unclear."""
    highs = [s for s in swings if s["kind"] == "high"]
    lows = [s for s in swings if s["kind"] == "low"]
    if len(highs) >= 2 and len(lows) >= 2:
        hh = highs[0]["price"] > highs[1]["price"]
        hl = lows[0]["price"] > lows[1]["price"]
        lh = highs[0]["price"] < highs[1]["price"]
        ll = lows[0]["price"] < lows[1]["price"]
        if hh and hl:
            return "uptrend"
        if lh and ll:
            return "downtrend"
        return "range"
    # Fall back to the slope of recent closes.
    frame = sound_bars(frame)
    closes = frame["close"].tail(20) if len(frame) else frame.get("close", [])
    if len(closes) >= 10:
        slope = float(np.polyfit(np.arange(len(closes)), closes, 1)[0])
        atr = _atr(frame)
        if slope > 0.15 * atr:
            return "uptrend"
        if slope < -0.15 * atr:
            return "downtrend"
    return "unclear"


def _regime(frame: pd.DataFrame, atr: float, structure: str) -> str:
    """Regime from the timeframe's OWN volatility + displacement."""
    frame = sound_bars(frame)
    if not len(frame) or not math.isfinite(atr):
        return "unclear"
    closes = frame["close"]
    if len(closes) < 30:
        return "unclear"
    disp = abs(float(closes.iloc[-1] - closes.iloc[-21]))
    rng = float(frame["high"].tail(20).max()
                - frame["low"].tail(20).min())
    if disp > 1.5 * atr and structure in ("uptrend", "downtrend"):
        return "trend"
    if rng < 1.2 * atr:
        return "compression"
    if structure == "range":
        return "range"
    return "transition"


def _levels(swings: list[dict]) -> list[dict]:
    levels: list[dict] = []
    for s in swings:
        kind = "resistance" if s["kind"] == "high" else "support"
        levels.append({"price": s["price"], "kind": kind, "ts": s["ts"]})
    return levels


def get_timeframe_snapshot(
        symbol: str, timeframe: str, as_of: pd.Timestamp,
        frames: dict[str, pd.DataFrame] | None = None,
        data_dir=None, m1_dir=None) -> TimeframeState:
    """Independent snapshot of one timeframe at ``as_of`` (blueprint
    §4.1).  Reads ONLY that timeframe's own closed bars."""
    as_of = to_utc(as_of)
    if timeframe not in TF_MINUTES:
        raise ValueError(f"unknown timeframe {timeframe!r}")
    if frames is None:
        from .data import load_frames
        frames = load_frames(as_of, data_dir=data_dir, m1_dir=m1_dir)
    minutes = TF_MINUTES[timeframe]
    raw = frames.get(timeframe) if isinstance(frames, dict) else None
    frame = sound_bars(raw)
    # Lookahead dead by construction: bars not closed by as_of are
    # excluded, never read and never an assert crash.
    if len(frame):
        frame = frame[frame.index + pd.Timedelta(minutes=minutes)
                      <= as_of]
    if not len(frame):
        return TimeframeState(
            symbol=symbol, timeframe=timeframe, as_of=as_of,
            last_close_ts=as_of, last_close=float("nan"),
            structure="unclear", regime="unclear", atr=0.0,
            n_bars=0, data_quality="missing",
            source=SOURCE_BY_TF[timeframe],
            provenance="no sound closed bars at or before as_of")
    last_ts = frame.index[-1]
    atr = _atr(frame)
    swings = _swings(frame)
    structure = _structure(frame, swings)
    regime = _regime(frame, atr, structure)
    provenance = (f"atr14, pivot-window 3, structure from own swings; "
                  f"bars {len(frame)}, source {SOURCE_BY_TF[timeframe]}")
    return TimeframeState(
        symbol=symbol, timeframe=timeframe, as_of=as_of,
        last_close_ts=last_ts, last_close=float(frame["close"].iloc[-1]),
        structure=structure, regime=regime, atr=atr,
        swings=tuple(swings), levels=tuple(_levels(swings)),
        n_bars=len(frame), data_quality="ok",
        source=SOURCE_BY_TF[timeframe], provenance=provenance)


def evaluate_timeframe(
        symbol: str, timeframe: str, as_of: pd.Timestamp,
        requested_analyses: list[str] | None = None,
        frames: dict[str, pd.DataFrame] | None = None,
        data_dir=None, m1_dir=None) -> TimeframeState:
    """Evaluate one timeframe, optionally restricting the analyses
    run (blueprint §4.1).  ``requested_analyses`` names the analyses
    wanted (structure, regime, swings, levels, volatility); None
    runs all.  The state is the same object a snapshot returns —
    one reader, one state owner per timeframe."""
    state = get_timeframe_snapshot(symbol, timeframe, as_of, frames,
                                   data_dir, m1_dir)
    if requested_analyses is None:
        return state
    # Analyses are computed together by the reader; a restricted
    # request returns the same state with only the requested parts
    # populated (the rest are honest empties, never another
    # timeframe's values).
    keep = set(requested_analyses)
    return TimeframeState(
        symbol=state.symbol, timeframe=state.timeframe, as_of=state.as_of,
        last_close_ts=state.last_close_ts, last_close=state.last_close,
        structure=state.structure if "structure" in keep else "unclear",
        regime=state.regime if "regime" in keep else "unclear",
        atr=state.atr if "volatility" in keep else 0.0,
        swings=state.swings if "swings" in keep else (),
        levels=state.levels if "levels" in keep else (),
        n_bars=state.n_bars, data_quality=state.data_quality,
        source=state.source, provenance=state.provenance)


def get_timeframe_chart_spec(
        symbol: str, timeframe: str, as_of: pd.Timestamp,
        overlays=None, frames: dict[str, pd.DataFrame] | None = None,
        data_dir=None, m1_dir=None):
    """Chart spec for one timeframe (blueprint §4.1, §7.3).  The
    spec is built from the same canonical snapshot the reader
    produced — the renderer never invents a fact."""
    from .charts import build_chart_spec
    state = get_timeframe_snapshot(symbol, timeframe, as_of, frames,
                                   data_dir, m1_dir)
    if frames is None:
        from .data import load_frames
        frames = load_frames(as_of, data_dir=data_dir, m1_dir=m1_dir)
    frame = frames.get(timeframe)
    return build_chart_spec(symbol, timeframe, as_of, frame, state,
                            overlays or [])
