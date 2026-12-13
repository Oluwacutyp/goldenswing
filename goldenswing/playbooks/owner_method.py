"""Owner method components 2+3 (2026-12-12): currency-pair framework.

Owner spec, verbatim in substance: 200 SMA + 50 SMA for direction on
4H/1H/15min; he fades the 4H unless there is a key level there and
price is there; mostly SMC + chart patterns (break and retest, OB,
FVG, iFVG, breaker block); entries after a confirmation candlestick
pattern on 5/15min; continuation when price retraces after a big
move, does not break 61.8% Fibonacci, then creates continuation
market structure.  Refinement: entry is always after a market
structure, most likely 5min market structure.

Symbol-agnostic by construction: nothing here hardcodes XAUUSD, a
pip size, or a price scale.  Distances are ATR multiples or R.
Measured on gold (the only export that exists); the FX pairs
version needs FX bars — named in the lane record, never faked.

Pre-declared definitions (fixed before measuring):
  Direction(TF): +1 if close > SMA200 and SMA50 > SMA200;
    -1 if close < SMA200 and SMA50 < SMA200; else 0.
  H4 key level: an H4 fractal swing (2-bar) from the last 60 H4
    bars, or an unfilled H4 FVG, within 0.25x H4 ATR of price.
  Impulse (fib): fractal swing A->B, |B-A| >= 3x ATR14(M15),
    duration <= 24 M15 bars.  Retracement must reach >= 23.6%
    and hold the 61.8% level (no close beyond it).  Continuation
    structure = the SAME M5 structure event used everywhere:
    an M5 close breaking the last M5 fractal swing in the impulse
    direction (BOS), after the retracement extreme.
  Confirmation candle (M15 trigger bar or prior 2): engulfing,
    pin/rejection (wick >= 2x body, close in far half), or
    inside-bar break, in trade direction.
  M5 structure: M5 BOS in trade direction within the last
    12 M5 bars, with no opposite BOS after it.
  Exits: stop beyond zone/retracement extreme + 0.10 ATR buffer;
    SMC triggers target 1.5R; fib targets the impulse extreme.
    Timeout 96 M15 bars, same-bar stop-first, $0.24 spread on gold
    replay (a parameter, not a constant of the method).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

SPREAD_GOLD = 0.24


@dataclass
class Trigger:
    kind: str          # fib|break_retest|fvg|ifvg|breaker
    index: int         # M15 bar index of trigger (entry at its close)
    direction: int
    entry: float
    stop: float
    target: float
    zone: tuple[float, float] = (0.0, 0.0)


def sma(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def direction_series(df: pd.DataFrame) -> np.ndarray:
    close = df["close"].to_numpy(float)
    s50, s200 = sma(close, 50), sma(close, 200)
    d = np.zeros(len(df), dtype=int)
    d[(close > s200) & (s50 > s200)] = 1
    d[(close < s200) & (s50 < s200)] = -1
    d[np.isnan(s200)] = 0
    return d


def swings(high: np.ndarray, low: np.ndarray, w: int = 2):
    """Fractal swings; returns (_idx, price, kind) kind +1 high/-1 low.
    A swing at i is only knowable at i+w (causality handled by caller
    requiring i+w <= decision bar).

    Vectorized (perf lane 2026-12-12): identical comparisons to the
    per-bar loop — strict vs the w left bars, non-strict vs the w
    right bars — evaluated as shifted-array masks.  Exact float
    comparisons, no arithmetic, so the swing set is bit-identical.
    """
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    n = len(high)
    if n <= 2 * w or w < 1:
        return []
    core_h = high[w:n - w]
    core_l = low[w:n - w]
    hi_ok = np.ones(len(core_h), dtype=bool)
    lo_ok = np.ones(len(core_l), dtype=bool)
    for k in range(1, w + 1):
        hi_ok &= core_h > high[w - k:n - w - k]
        hi_ok &= core_h >= high[w + k:n - w + k]
        lo_ok &= core_l < low[w - k:n - w - k]
        lo_ok &= core_l <= low[w + k:n - w + k]
    out = []
    hi_idx = np.flatnonzero(hi_ok) + w
    lo_idx = np.flatnonzero(lo_ok) + w
    # Merge in bar order; a bar that is both appends high first,
    # exactly as the loop did.
    merged = sorted(
        [(int(i), float(high[i]), 1) for i in hi_idx]
        + [(int(i), float(low[i]), -1) for i in lo_idx],
        key=lambda r: (r[0], -r[2]))
    out.extend(merged)
    return out


def confirmation_candle(df: pd.DataFrame, i: int, direction: int) -> str | None:
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    for j in range(max(1, i - 2), i + 1):
        body = abs(c[j] - o[j]); rng = max(h[j] - lo[j], 1e-12)
        if direction > 0:
            if c[j] > o[j] and c[j - 1] < o[j - 1] and \
                    c[j] >= o[j - 1] and o[j] <= c[j - 1]:
                return "engulfing"
            if (min(o[j], c[j]) - lo[j]) >= 2 * max(body, 1e-12) and \
                    (c[j] - lo[j]) / rng >= 0.5 and c[j] > o[j]:
                return "pin"
            if h[j - 1] <= h[j - 2] and lo[j - 1] >= lo[j - 2] and \
                    c[j] > h[j - 1] if j >= 2 else False:
                return "inside_break"
        else:
            if c[j] < o[j] and c[j - 1] > o[j - 1] and \
                    c[j] <= o[j - 1] and o[j] >= c[j - 1]:
                return "engulfing"
            if (h[j] - max(o[j], c[j])) >= 2 * max(body, 1e-12) and \
                    (h[j] - c[j]) / rng >= 0.5 and c[j] < o[j]:
                return "pin"
            if j >= 2 and h[j - 1] <= h[j - 2] and \
                    lo[j - 1] >= lo[j - 2] and c[j] < lo[j - 1]:
                return "inside_break"
    return None


def bos_events(df: pd.DataFrame):
    """M5 (or any TF) BOS events: (bar_index, direction).  Close
    breaks the most recent confirmed fractal swing in that
    direction; each swing breaks once."""
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    sw = swings(h, lo)
    events, last_hi, last_lo = [], None, None
    si = 0
    for i in range(len(df)):
        while si < len(sw) and sw[si][0] + 2 <= i:
            _idx, price, kind = sw[si]
            if kind > 0:
                last_hi = price
            else:
                last_lo = price
            si += 1
        if last_hi is not None and c[i] > last_hi:
            events.append((i, 1)); last_hi = None
        if last_lo is not None and c[i] < last_lo:
            events.append((i, -1)); last_lo = None
    return events


def fvg_zones(df: pd.DataFrame):
    """3-candle FVGs: (formed_idx, direction, lo, hi)."""
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    out = []
    for i in range(2, len(df)):
        if lo[i] > h[i - 2]:
            out.append((i, 1, float(h[i - 2]), float(lo[i])))
        if h[i] < lo[i - 2]:
            out.append((i, -1, float(h[i]), float(lo[i - 2])))
    return out


def simulate(df: pd.DataFrame, t: Trigger, spread: float = SPREAD_GOLD,
             timeout: int = 96) -> dict | None:
    """Entry at trigger-bar close; exits from next bar, stop-first."""
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    risk = abs(t.entry - t.stop)
    if risk <= 0 or t.index + 1 >= len(df):
        return None
    if (t.target - t.entry) * t.direction <= 0:
        return None
    cost_r = spread / risk
    end = min(len(df), t.index + 1 + timeout)
    for j in range(t.index + 1, end):
        if t.direction > 0:
            if lo[j] <= t.stop:
                return {"r": -1.0 - cost_r, "exit": j, "why": "stop"}
            if h[j] >= t.target:
                return {"r": (t.target - t.entry) / risk - cost_r,
                        "exit": j, "why": "target"}
        else:
            if h[j] >= t.stop:
                return {"r": -1.0 - cost_r, "exit": j, "why": "stop"}
            if lo[j] <= t.target:
                return {"r": (t.entry - t.target) / risk - cost_r,
                        "exit": j, "why": "target"}
    r = (c[end - 1] - t.entry) * t.direction / risk - cost_r
    return {"r": float(r), "exit": end - 1, "why": "timeout"}
