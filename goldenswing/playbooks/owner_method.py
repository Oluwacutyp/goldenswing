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

import math
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import sound_ohlc_frame
from goldenswing.playbooks.common import _float_array

SPREAD_GOLD = 0.24

_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _exact_dir(value) -> int:
    # Exact types only (round8): an int subclass stored as 2
    # whose __eq__ answers for 1 minted direction 2, a float
    # subclass stored negative whose __float__ answers 4000
    # minted a price.  Decimal/Fraction dress is not declared.
    if type(value) not in _EXACT_NUMBERS:
        return 0
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return 0
    return int(out) if out in (1.0, -1.0) else 0


def _finite_pos(value) -> float | None:
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) and 0 < out <= 10 ** 7 \
        else None


def _clock(times):
    """DatetimeIndex for a real datetime clock, else None.
    String/epoch clocks parse into a different era than the
    bars they label (round8); only datetime dtype is a clock."""
    try:
        if isinstance(times, pd.DatetimeIndex):
            return times
        dtype = getattr(times, "dtype", None)
        if dtype is not None and \
                pd.api.types.is_datetime64_any_dtype(dtype):
            return pd.DatetimeIndex(times)
    except (TypeError, ValueError, OverflowError):
        return None
    return None


def _same_awareness(a, b) -> bool:
    return (a.tz is None) == (b.tz is None)


def _spacing_ok(tf: str, times) -> bool:
    """Median bar spacing is the labelled TF; a mislabelled
    HTF frame reads forming bars as closed (lookahead)."""
    clock = _clock(times)
    if type(tf) is not str or tf not in DUR or clock is None \
            or len(clock) < 3 or clock.hasnans \
            or clock.has_duplicates \
            or not clock.is_monotonic_increasing:
        return False
    diffs = np.diff(clock.asi8) / 60e9
    want = float(DUR[tf])
    return bool(0.98 * want <= np.median(diffs) <= 1.02 * want
                and diffs.min() >= 0.5 * want)


#: Bias/key-level reads older than TF + long weekend are a
#: dead feed, not a read (play5b audit).
_STALE_EXTRA_MIN = 96 * 60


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
    # Exact numeric bars only (round11): string/masked/lying
    # bars coerced into a direction read.
    arr = _float_array(x)
    if arr is None:
        try:
            size = len(x)
        except Exception:  # noqa: BLE001 - junk absent
            size = 0
        return np.full(size if type(size) is int
                       and 0 <= size <= 10_000_000 else 0,
                       np.nan)
    x = arr
    out = np.full(len(x), np.nan)
    if type(n) not in _EXACT_INTS or not 1 <= int(n) <= 100_000:
        return out
    n = int(n)
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def direction_series(df: pd.DataFrame) -> np.ndarray:
    try:
        if type(df) is not pd.DataFrame \
                or list(df.columns).count("close") != 1 \
                or pd.api.types.is_bool_dtype(df["close"].dtype) \
                or pd.api.types.is_complex_dtype(
                    df["close"].dtype) \
                or not pd.api.types.is_numeric_dtype(
                    df["close"].dtype):
            n = len(df) if hasattr(df, "__len__") else 0
            return np.zeros(n, dtype=int)
        close = df["close"].to_numpy(float)
    except (TypeError, ValueError, KeyError):
        return np.zeros(0, dtype=int)
    s50, s200 = sma(close, 50), sma(close, 200)
    d = np.zeros(len(df), dtype=int)
    d[(close > s200) & (s50 > s200)] = 1
    d[(close < s200) & (s50 < s200)] = -1
    d[~np.isfinite(s200) | ~np.isfinite(s50)
      | ~np.isfinite(close) | (close <= 0)] = 0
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
    high = _float_array(high)
    low = _float_array(low)
    if high is None or low is None:
        return []
    n = len(high)
    if n != len(low) or type(w) not in _EXACT_INTS \
            or n <= 2 * int(w) or int(w) < 1:
        return []
    w = int(w)
    core_h = high[w:n - w]
    core_l = low[w:n - w]
    # Degenerate bars mint nothing (centre + confirmation window
    # finite positive), same seam as every swing detector.
    hi_ok = np.isfinite(core_h) & (core_h > 0) & (core_h >= core_l)
    lo_ok = np.isfinite(core_l) & (core_l > 0) & (core_h >= core_l)
    for k in range(1, w + 1):
        hi_ok &= core_h > high[w - k:n - w - k]
        hi_ok &= core_h >= high[w + k:n - w + k]
        hi_ok &= np.isfinite(high[w - k:n - w - k]) \
            & (high[w - k:n - w - k] > 0)
        hi_ok &= np.isfinite(high[w + k:n - w + k]) \
            & (high[w + k:n - w + k] > 0)
        lo_ok &= core_l < low[w - k:n - w - k]
        lo_ok &= core_l <= low[w + k:n - w + k]
        lo_ok &= np.isfinite(low[w - k:n - w - k]) \
            & (low[w - k:n - w - k] > 0)
        lo_ok &= np.isfinite(low[w + k:n - w + k]) \
            & (low[w + k:n - w + k] > 0)
        # An inverted neighbour bar is an impossible window:
        # no swing mints from it (round11).
        hi_ok &= high[w - k:n - w - k] >= low[w - k:n - w - k]
        hi_ok &= high[w + k:n - w + k] >= low[w + k:n - w + k]
        lo_ok &= high[w - k:n - w - k] >= low[w - k:n - w - k]
        lo_ok &= high[w + k:n - w + k] >= low[w + k:n - w + k]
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
    direction = _exact_dir(direction)
    if direction == 0 or type(i) not in _EXACT_INTS \
            or not sound_ohlc_frame(df) \
            or int(i) < 1 or int(i) >= len(df):
        return None
    i = int(i)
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


def bos_events_levels(df: pd.DataFrame):
    """BOS events with the broken swing level:
    (bar_index, direction, level).  Close breaks the most
    recent confirmed fractal swing in that direction; each
    swing breaks once.  The level is the retest-limit price
    for the entry-approach shapes."""
    if not sound_ohlc_frame(df):
        return []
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
        if not np.isfinite(c[i]) or c[i] <= 0:
            continue  # corrupt close breaks nothing
        if last_hi is not None and c[i] > last_hi:
            events.append((i, 1, float(last_hi))); last_hi = None
        if last_lo is not None and c[i] < last_lo:
            events.append((i, -1, float(last_lo))); last_lo = None
    return events


def bos_events(df: pd.DataFrame):
    """M5 (or any TF) BOS events: (bar_index, direction)."""
    return [(i, d) for i, d, _lv in bos_events_levels(df)]


def fvg_zones(df: pd.DataFrame):
    """3-candle FVGs: (formed_idx, direction, lo, hi)."""
    if not sound_ohlc_frame(df):
        return []
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    out = []
    for i in range(2, len(df)):
        if not np.isfinite([h[i], lo[i], h[i - 2],
                            lo[i - 2]]).all() \
                or min(h[i], lo[i], h[i - 2], lo[i - 2]) <= 0 \
                or h[i] < lo[i] or h[i - 2] < lo[i - 2]:
            continue
        if lo[i] > h[i - 2]:
            out.append((i, 1, float(h[i - 2]), float(lo[i])))
        if h[i] < lo[i - 2]:
            out.append((i, -1, float(h[i]), float(lo[i - 2])))
    return out


def simulate(df: pd.DataFrame, t: Trigger, spread: float = SPREAD_GOLD,
             timeout: int = 96) -> dict | None:
    """Entry at trigger-bar close; exits from next bar, stop-first.
    Junk geometry (NaN/wrong-side stop, direction 2/True,
    negative index wrapping to the frame tail, negative spread
    fabricating R) returns None, never an outcome (play5b)."""
    if not sound_ohlc_frame(df) or t is None:
        return None
    d = _exact_dir(getattr(t, "direction", None))
    entry = _finite_pos(getattr(t, "entry", None))
    stop = _finite_pos(getattr(t, "stop", None))
    target = _finite_pos(getattr(t, "target", None))
    index = getattr(t, "index", None)
    if d == 0 or entry is None or stop is None or target is None \
            or type(index) not in _EXACT_INTS \
            or type(timeout) not in _EXACT_INTS \
            or not 1 <= int(timeout) <= 1_000_000 \
            or (_finite_pos(spread) is None and spread != 0) \
            or (_finite_pos(spread) or 0) > 100 \
            or type(spread) not in _EXACT_NUMBERS \
            or type(getattr(t, "kind", None)) is not str:
        return None
    timeout = int(timeout)
    spread = float(spread)
    t = Trigger(t.kind, int(index), d, entry, stop, target,
                getattr(t, "zone", (0.0, 0.0)))
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float); o = df["open"].to_numpy(float)
    risk = (t.entry - t.stop) * d
    # Epsilon/off-scale risk divides sizing and spread cost
    # into fabricated R (round8).
    if not t.entry * 1e-5 <= risk <= t.entry \
            or t.index < 0 or t.index + 1 >= len(df):
        return None
    # The entry price must have traded inside the entry bar:
    # a fabricated entry far from the market minted R from
    # nothing (play6b).  Limit fills sit inside the fill bar.
    if not lo[t.index] <= t.entry <= h[t.index]:
        return None
    if not t.entry * 1e-5 <= (t.target - t.entry) * d <= t.entry:
        return None
    cost_r = spread / risk
    end = min(len(df), t.index + 1 + timeout)
    for j in range(t.index + 1, end):
        if not 0.5 * t.entry <= o[j] <= 2.0 * t.entry:
            # A foreign-scale gap bar (gold entry, FX open)
            # booked hundreds of R (round11): unmeasured.
            return None
        if t.direction > 0:
            if lo[j] <= t.stop:
                fill = min(float(o[j]), t.stop)  # gap fills at open
                return {"r": (fill - t.entry) / risk - cost_r,
                        "exit": j, "why": "stop"}
            if h[j] >= t.target:
                return {"r": (t.target - t.entry) / risk - cost_r,
                        "exit": j, "why": "target"}
        else:
            if h[j] >= t.stop:
                fill = max(float(o[j]), t.stop)
                return {"r": (t.entry - fill) / risk - cost_r,
                        "exit": j, "why": "stop"}
            if lo[j] <= t.target:
                return {"r": (t.entry - t.target) / risk - cost_r,
                        "exit": j, "why": "target"}
    r = (c[end - 1] - t.entry) * t.direction / risk - cost_r
    # Truncated horizon is unmeasured, never a timeout (play7b).
    why = "timeout" if end >= t.index + 1 + int(timeout) else "data_end"
    return {"r": float(r), "exit": end - 1, "why": why}


DUR = MappingProxyType({"M1": 1, "M5": 5, "M15": 15,
                        "H1": 60, "H4": 240, "D1": 1440})


def asof_dir(htf: pd.DataFrame, dirs: np.ndarray, tf: str,
             times: pd.Series) -> np.ndarray:
    """Direction of last HTF bar CLOSED by each M15 bar end.
    Stale (dead-feed) or mislabelled-spacing HTF reads 0."""
    q_clock = _clock(times)
    if q_clock is None:
        return np.zeros(0, dtype=int)
    out = np.zeros(len(q_clock), dtype=int)
    if type(tf) is not str or tf not in DUR \
            or type(htf) is not pd.DataFrame \
            or list(htf.columns).count("time") != 1 \
            or dirs is None:
        return out
    try:
        dirs = list(dirs)
    except TypeError:
        return out
    h_clock = _clock(htf["time"])
    if h_clock is None or len(dirs) != len(htf) \
            or not _same_awareness(h_clock, q_clock) \
            or not _spacing_ok(tf, h_clock):
        return out
    end = (h_clock + pd.Timedelta(minutes=DUR[tf])).to_numpy()
    q = (q_clock + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    age_min = (pd.DatetimeIndex(q).asi8
               - pd.DatetimeIndex(end).asi8[
                   np.maximum(idx, 0)]) / 60e9
    ok = (idx >= 0) & (age_min <= DUR[tf] + _STALE_EXTRA_MIN)
    vals = np.array([_exact_dir(v) for v in dirs], dtype=int)
    out[ok] = vals[idx[ok]]
    return out


def key_level(h4: pd.DataFrame, times: pd.Series,
              price: np.ndarray) -> np.ndarray:
    """Price within 0.25xH4-ATR of a recent H4 swing or unfilled FVG."""
    q_clock = _clock(times)
    if q_clock is None:
        return np.zeros(0, dtype=bool)
    out = np.zeros(len(q_clock), dtype=bool)
    if not sound_ohlc_frame(h4) \
            or list(h4.columns).count("time") != 1:
        return out
    h_clock = _clock(h4["time"])
    try:
        price = np.asarray(price, dtype=float)
    except (TypeError, ValueError):
        return out
    if h_clock is None or not _same_awareness(h_clock, q_clock) \
            or not _spacing_ok("H4", h_clock) \
            or price.ndim != 1 or len(price) != len(q_clock):
        return out
    h = h4["high"].to_numpy(float); lo = h4["low"].to_numpy(float)
    c = h4["close"].to_numpy(float)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    fvgs = fvg_zones(h4)
    end = (h_clock + pd.Timedelta(minutes=240)).to_numpy()
    q = (q_clock + pd.Timedelta(minutes=15)).to_numpy()
    for n in range(len(q_clock)):
        k = np.searchsorted(end, q[n], side="right") - 1
        if k < 0 or not np.isfinite(atr[k]) or atr[k] <= 0 \
                or not np.isfinite(price[n]) or price[n] <= 0 \
                or (pd.Timestamp(q[n]) - pd.Timestamp(end[k])
                    ).total_seconds() / 60 \
                > DUR["H4"] + _STALE_EXTRA_MIN:
            continue
        tol = 0.25 * atr[k]
        levels = [p for (i, p, _) in sw if k - 60 <= i and i + 2 <= k]
        if any(abs(price[n] - p) <= tol for p in levels):
            out[n] = True
            continue
        for (i, d, zlo, zhi) in fvgs:
            if i > k or i < k - 60:
                continue
            seg = slice(i + 1, k + 1)
            filled = (lo[seg] <= zlo).any() if d > 0 else \
                (h[seg] >= zhi).any()
            if not filled and zlo - tol <= price[n] <= zhi + tol:
                out[n] = True
                break
    return out


def gen_triggers(m15: pd.DataFrame, m5: pd.DataFrame):
    # Gold scale only (round12): foreign-scale frames that
    # are internally sound minted owner triggers.
    try:
        _med = float(m15["close"].median())
    except Exception:  # noqa: BLE001 - junk absent
        return [], {}
    if not math.isfinite(_med) or _med < 100.0:
        return [], {}
    if not sound_ohlc_frame(m15) or not sound_ohlc_frame(m5) \
            or list(m15.columns).count("time") != 1 \
            or list(m5.columns).count("time") != 1:
        return [], {}
    m15_clock, m5_clock = _clock(m15["time"]), _clock(m5["time"])
    if m15_clock is None or m5_clock is None \
            or not _same_awareness(m15_clock, m5_clock) \
            or not _spacing_ok("M15", m15_clock) \
            or not _spacing_ok("M5", m5_clock):
        return [], {}
    h = m15["high"].to_numpy(float); lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float); o = m15["open"].to_numpy(float)
    atr = atr_series(h, lo, c)
    trig: list[Trigger] = []

    def add(kind, i, d, stop, target, zone=(0.0, 0.0)):
        if i < 210 or i >= len(c) or _exact_dir(d) == 0 \
                or not np.isfinite(atr[i]) or atr[i] <= 0 \
                or _finite_pos(c[i]) is None \
                or _finite_pos(stop) is None \
                or _finite_pos(target) is None \
                or (c[i] - stop) * d <= 0 \
                or (target - c[i]) * d <= 0:
            return
        if abs(c[i] - stop) < 0.2 * atr[i]:
            return
        trig.append(Trigger(kind, i, d, float(c[i]), float(stop),
                            float(target), zone))

    # --- break and retest (20-bar swing level) ---
    sw = swings(h, lo)
    for (si, lvl, kind) in sw:
        d = kind  # break of swing high = long
        for j in range(si + 3, min(len(c), si + 40)):
            broke = c[j] > lvl if d > 0 else c[j] < lvl
            if not broke:
                continue
            for k in range(j + 1, min(len(c), j + 11)):
                touched = lo[k] <= lvl + 0.05 * atr[k] if d > 0 else \
                    h[k] >= lvl - 0.05 * atr[k]
                back = c[k] > lvl if d > 0 else c[k] < lvl
                if touched and back:
                    stop = (min(lo[j:k + 1]) - 0.1 * atr[k]) if d > 0 \
                        else (max(h[j:k + 1]) + 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("break_retest", k, d, stop,
                        c[k] + d * 1.5 * risk, (lvl, lvl))
                    break
            break

    # --- FVG return / iFVG ---
    for (i, d, zlo, zhi) in fvg_zones(m15):
        state = "open"
        for k in range(i + 1, min(len(c), i + 41)):
            if state == "open":
                inside = lo[k] <= zhi and h[k] >= zlo
                violated = c[k] < zlo if d > 0 else c[k] > zhi
                if violated:
                    state = "inverse"
                    continue
                if inside and ((c[k] > zlo) if d > 0 else (c[k] < zhi)):
                    stop = (zlo - 0.1 * atr[k]) if d > 0 else \
                        (zhi + 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("fvg", k, d, stop, c[k] + d * 1.5 * risk,
                        (zlo, zhi))
                    break
            else:  # inverse FVG: retest flipped zone, trade violation dir
                nd = -d
                inside = lo[k] <= zhi and h[k] >= zlo
                back = c[k] < zhi if nd < 0 else c[k] > zlo
                if inside and back:
                    stop = (zhi + 0.1 * atr[k]) if nd < 0 else \
                        (zlo - 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("ifvg", k, nd, stop, c[k] + nd * 1.5 * risk,
                        (zlo, zhi))
                    break

    # --- breaker block: OB failed, retest flipped ---
    for i in range(210, len(c) - 45):
        disp = abs(c[i] - o[i]) >= 1.5 * atr[i] if np.isfinite(atr[i]) \
            else False
        if not disp:
            continue
        d = 1 if c[i] > o[i] else -1
        # OB = last opposite candle within prior 3 bars
        ob = None
        for j in range(i - 1, i - 4, -1):
            if (c[j] < o[j]) == (d > 0):
                ob = j
                break
        if ob is None:
            continue
        zlo, zhi = float(lo[ob]), float(h[ob])
        failed = None
        for k in range(i + 1, min(len(c), i + 41)):
            if (c[k] < zlo) if d > 0 else (c[k] > zhi):
                failed = k
                break
        if failed is None:
            continue
        nd = -d
        for k in range(failed + 1, min(len(c), failed + 21)):
            inside = lo[k] <= zhi and h[k] >= zlo
            back = c[k] < zhi if nd < 0 else c[k] > zlo
            if inside and back:
                stop = (zhi + 0.1 * atr[k]) if nd < 0 else \
                    (zlo - 0.1 * atr[k])
                risk = abs(c[k] - stop)
                add("breaker", k, nd, stop, c[k] + nd * 1.5 * risk,
                    (zlo, zhi))
                break

    # --- fib continuation (M5 BOS = continuation structure) ---
    m5_bos = bos_events(m5)
    m5_end = (m5_clock + pd.Timedelta(minutes=5)).to_numpy()
    bos_by_m15: dict[int, list[int]] = {}
    m15_end = (m15_clock + pd.Timedelta(minutes=15)).to_numpy()
    for (bi, bd) in m5_bos:
        k = int(np.searchsorted(m15_end, m5_end[bi], side="left"))
        # Only a BOS ending inside that M15 bar's window
        # buckets there; an ancient/gap BOS used to land on
        # bar 0 (or the first bar after a gap).
        if k < len(c) and m5_end[bi] > m15_end[k] \
                - pd.Timedelta(minutes=15):
            bos_by_m15.setdefault(k, []).append(bd)
    sw_sorted = sorted(sw)
    for a in range(len(sw_sorted)):
        for b in range(a + 1, min(len(sw_sorted), a + 4)):
            ia, pa, ka = sw_sorted[a]
            ib, pb, kb = sw_sorted[b]
            if ka == kb or ib - ia > 24 or ib < 210:
                continue
            d = 1 if kb > 0 else -1
            move = abs(pb - pa)
            if not np.isfinite(atr[ib]) or move < 3 * atr[ib]:
                continue
            lvl618 = pb - d * 0.618 * move
            lvl236 = pb - d * 0.236 * move
            retraced = False
            extreme = pb
            for k in range(ib + 3, min(len(c), ib + 49)):
                if (c[k] < lvl618) if d > 0 else (c[k] > lvl618):
                    break  # 61.8 broken: setup dead
                extreme = min(extreme, lo[k]) if d > 0 else \
                    max(extreme, h[k])
                if (lo[k] <= lvl236) if d > 0 else (h[k] >= lvl236):
                    retraced = True
                # Latest BOS in the bucket must be the trade
                # direction: an opposite BOS after it flipped
                # structure before the M15 close (play6b).
                bucket = bos_by_m15.get(k, [])
                if retraced and bucket and bucket[-1] == d:
                    stop = (min(extreme, lvl618) - 0.1 * atr[k]) \
                        if d > 0 else \
                        (max(extreme, lvl618) + 0.1 * atr[k])
                    add("fib", k, d, stop, float(pb), (lvl618, lvl236))
                    break
    # dedupe same kind/bar/dir
    seen, out = set(), []
    for t in sorted(trig, key=lambda x: x.index):
        key = (t.kind, t.index, t.direction)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out, bos_by_m15


def stats(rows: list[dict]) -> dict:
    try:
        presented = list(rows) if rows is not None else []
    except TypeError:
        presented = []
    clean, seen_ids = [], set()
    for x in presented[:100_000]:
        if type(x) is not dict or id(x) in seen_ids:
            continue  # aliased twin row counted once
        seen_ids.add(id(x))
        r = x.get("r")
        if type(r) in _EXACT_NUMBERS:
            try:
                rv = float(r)
            except (OverflowError, ValueError):
                continue  # huge exact int: absent, no crash
            if math.isfinite(rv) and abs(rv) <= 1e6:
                clean.append({"r": rv})
    rows = clean
    if not rows:
        return {"n": 0}
    r = np.array([x["r"] for x in rows], dtype=float)
    wins, losses = r[r > 0], r[r < 0]
    half = len(rows) // 2
    return {
        "n": len(rows), "win": round(float((r > 0).mean()), 3),
        "exp": round(float(r.mean()), 3),
        "pf": round(float(wins.sum() / abs(losses.sum())), 2)
        if len(losses) else None,
        "total_r": round(float(r.sum()), 1),
        "h1_exp": round(float(np.mean([x["r"] for x in rows[:half]])), 3)
        if half else None,
        "h2_exp": round(float(np.mean([x["r"] for x in rows[half:]])), 3),
    }


def session(hour: int) -> str:
    if type(hour) not in _EXACT_INTS \
            or not 0 <= int(hour) <= 23:
        return "off"
    hour = int(hour)
    return ("asia" if hour < 7 else "london" if hour < 12 else
            "overlap" if hour < 16 else "newyork" if hour < 21 else "off")


