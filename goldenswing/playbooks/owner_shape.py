"""Owner-shape candidate producer (REGISTERED 2026-12-12).

Hardens the adoptable shape from the owner-method lane
(2026-12-12, ``gs-owner-method-verify/LANE_RECORD.md``) into a
desk-ready playbook candidate producer, registered into the
live desk 2026-12-12 on the owner order (nothing for
decorations); desk-native M15 route in the runner.

The shape, exactly as measured (definitions pre-declared in
``owner_method.py``; nothing here redefines them):

- Direction: SMA200 + SMA50 all-align on H4, H1 and M15
  (close vs SMA200 and SMA50 vs SMA200 agree, same side on all
  three clocks; HTF reads are last-CLOSED bars only).
- Triggers (M15): break-and-retest and breaker block only.
  FVG / iFVG / fib continuation were measured and rejected in
  the lane; they are not produced here.
- Confirmation candle on M15 (engulfing / pin / inside-bar
  break, trigger bar or prior 2) — the measured gate.  The
  owner's rule names 5/15min; the M5 confirmation read is
  computed and carried as evidence on every candidate, and
  ``confirmation_tf="M5_or_M15"`` is available as a named
  variant, but it is NOT the default gate: measured on the
  export it dilutes the shape (non-overlap +0.029R vs +0.091R
  for the M15 gate — see ``scripts/owner_shape_replay.py``).
- Entry only after M5 market structure: an M5 BOS (close
  through the last confirmed M5 fractal swing) in the trade
  direction within the trigger M15 bar or the prior 3 M15 bars
  (12 M5 bars), no opposite BOS after it.  Entry at the M15
  trigger-bar close (confirmed-close only, non-repaint: every
  input is known at that close).
- Exit machinery as measured: stop beyond the zone/retest
  extreme + 0.10 ATR, single 1.5R target, 96-M15-bar timeout,
  same-bar stop-first, spread charged in R (a parameter —
  $0.24 is the gold replay value, not a constant of the
  method).  One active trade at a time (the non-overlap shape
  the lane measured as the honest live form).

Symbol-agnostic: no XAUUSD/pip/price-scale hardcoding; distances
are ATR multiples or R.  Measured on gold (the only export that
exists); the pairs version needs FX bars per symbol — named in
the lane record, never faked from gold.

Honesty note on the headline number: the lane's +0.102R / PF
1.19 non-overlap cell is all-align over ALL trigger kinds with
no confirmation/structure filter (n=520).  This producer's exact
shape measures +0.091R / PF 1.16 non-overlap (n=134) on the same
export.  The replay script reproduces both cells so the two are
never conflated.

Geometry floor: candidates carry the floor legs (invalidation
and target distance in ATR units) computed at production; the
desk's geometry floor (``execution/geometry_floor.py``: inv
>= 0.30x ATR admission, target >= 1.00x ATR; producer legs
stay at the stricter 0.50x selection) remains the refusing
authority at decision time, as for ``fvg_edge_m15`` /
``macd_momentum``.  The constants below mirror that module and
are pinned equal to it by test, so the legs a candidate carries
can never silently drift from the floor that judges it.
"""
from __future__ import annotations

import math
from types import MappingProxyType

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import atr_series
from .base import (
    Candidate,
    EngineContext,
    Playbook,
    _plain_copy,
    sound_ohlc_frame,
    sound_spread,
)
from .common import _float_array
from .macd_momentum import _ema
from .owner_method import (
    Trigger,
    direction_series,
    simulate,
    sma,
)
from .signal_sanity import facts_keys_ok

#: Sleeve base score — documented placeholder ranking the sleeve,
#: NOT a measured quality score (the fvg_edge_m15 convention).
#: The evidence block carries the facts; the desk's asymmetry
#: score is the decision score.  No composite is invented here:
#: the MACD lane's composite ranked quality inverted.
SLEEVE_BASE_SCORE = 60.0

#: Geometry-floor mirrors (execution/geometry_floor.py), pinned
#: by test.  Legs are computed here; refusal stays with the desk.
FLOOR_MIN_INVALIDATION_ATR = 0.50
FLOOR_MIN_TARGET_ATR = 1.00

TRIGGER_KINDS = ("break_retest", "breaker")
DIRECTION_MODES = ("sma_all_align", "ema200_h1_m15")
CONFIRMATION_MODES = ("M15", "M5_or_M15")
_DUR_MIN = MappingProxyType(
    {"M5": 5, "M15": 15, "H1": 60, "H4": 240})
_TIMEOUT_BARS = 96


_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _exact_dir(value) -> int:
    # Exact types only (round8): lying subclasses minted
    # direction 2 / fabricated prices past this gate.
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


def _frame_ok(df, tf: str) -> bool:
    """Sound OHLC + strictly increasing times + median spacing
    actually ``tf``.  A mislabelled HTF frame reads forming
    bars as closed (lookahead); a same-frame-for-every-TF
    threading aliases one clock into four votes (play5b)."""
    if type(tf) is not str or tf not in _DUR_MIN \
            or not sound_ohlc_frame(df) or len(df) < 3:
        return False
    try:
        times = _times(df)
        # Two clocks that disagree are neither (play7b): a
        # DatetimeIndex shifted against its own time column
        # threaded HTF bars from a different day.
        if isinstance(df.index, pd.DatetimeIndex) \
                and "time" in df.columns:
            col = pd.DatetimeIndex(
                pd.to_datetime(df["time"], utc=True)) \
                if not pd.api.types.is_datetime64_any_dtype(
                    df["time"]) else pd.DatetimeIndex(df["time"])
            if len(col) != len(times) \
                    or (col.tz is None) != (times.tz is None) \
                    or not (col.asi8 == times.asi8).all():
                return False
    except Exception:  # noqa: BLE001 — junk frame is absent
        return False
    if times.hasnans or not times.is_monotonic_increasing \
            or times.has_duplicates:
        return False
    diffs = np.diff(times.asi8) / 60e9
    want = float(_DUR_MIN[tf])
    return bool(0.98 * want <= np.median(diffs) <= 1.02 * want
                and diffs.min() >= 0.5 * want)


#: Direction reads older than TF + long weekend are dead feed.
_STALE_EXTRA_MIN = 96 * 60


def _times(df: pd.DataFrame) -> pd.DatetimeIndex:
    """Bar-open timestamps from a DatetimeIndex or a time column.
    A string/epoch time column is not a clock (round8): it
    parses into an era the bars never claimed."""
    if isinstance(df.index, pd.DatetimeIndex):
        return df.index
    if list(df.columns).count("time") == 1 and \
            pd.api.types.is_datetime64_any_dtype(df["time"]):
        return pd.DatetimeIndex(df["time"])
    return pd.DatetimeIndex([])


def _asof_direction(htf: pd.DataFrame, tf: str,
                    m15_times: pd.DatetimeIndex) -> np.ndarray:
    """Direction of the last HTF bar CLOSED by each M15 bar end.

    Confirmed-close only: an H4/H1 bar still forming at the M15
    trigger close never votes."""
    if type(tf) is not str or tf not in _DUR_MIN \
            or not _frame_ok(htf, tf) \
            or (_times(htf).tz is None) \
            != (m15_times.tz is None):
        return np.zeros(len(m15_times), dtype=int)
    dirs = direction_series(htf)
    end = (_times(htf)
           + pd.Timedelta(minutes=_DUR_MIN[tf])).to_numpy()
    q = (m15_times + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.zeros(len(m15_times), dtype=int)
    age = (pd.DatetimeIndex(q).asi8
           - pd.DatetimeIndex(end).asi8[np.maximum(idx, 0)]) / 60e9
    ok = (idx >= 0) & (age <= _DUR_MIN[tf] + _STALE_EXTRA_MIN)
    out[ok] = dirs[idx[ok]]
    return out


def _ema200_side_asof(df: pd.DataFrame, tf: str,
                      m15_times: pd.DatetimeIndex) -> np.ndarray:
    """Side of EMA200 (+1/-1/0) of the last bar of ``df`` CLOSED
    by each M15 bar end — the owner's gold direction read
    (H1+M15 above EMA200), confirmed-close only.  EMA is the
    Pine-seeded ruler from macd_momentum, the measured pipeline
    of scripts/owner_method_variants.py."""
    if type(tf) is not str or tf not in _DUR_MIN \
            or not _frame_ok(df, tf) \
            or (_times(df).tz is None) != (m15_times.tz is None):
        return np.zeros(len(m15_times), dtype=int)
    close = df["close"].to_numpy(float)
    ema = _ema(close, 200)
    side = np.where(np.isfinite(ema) & (close > ema), 1,
                    np.where(np.isfinite(ema) & (close < ema),
                             -1, 0))
    end = (_times(df)
           + pd.Timedelta(minutes=_DUR_MIN[tf])).to_numpy()
    q = (m15_times + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.zeros(len(m15_times), dtype=int)
    age = (pd.DatetimeIndex(q).asi8
           - pd.DatetimeIndex(end).asi8[np.maximum(idx, 0)]) / 60e9
    ok = (idx >= 0) & (age <= _DUR_MIN[tf] + _STALE_EXTRA_MIN)
    out[ok] = side[idx[ok]]
    return out


def _prep_tf(df: pd.DataFrame) -> dict:
    """Per-clock arrays computed once per scan (direction votes,
    SMA values, bar-open times) — evidence reads never recompute
    whole-frame series per candidate."""
    close = df["close"].to_numpy(float)
    return {"times": _times(df), "close": close,
            "sma50": sma(close, 50), "sma200": sma(close, 200),
            "dirs": direction_series(df)}


def _direction_facts(prep: dict, tf: str,
                     m15_times: pd.DatetimeIndex,
                     i: int) -> dict:
    """The as-of direction read for one clock at M15 bar ``i``:
    the vote plus the SMA values behind it (evidence, not prose).
    HTF reads are the last bar CLOSED by the M15 bar end."""
    if type(tf) is not str or tf not in _DUR_MIN \
            or type(i) not in _EXACT_INTS:
        return {"tf": tf, "direction": 0, "bar_index": None,
                "close": None, "sma50": None, "sma200": None}
    i = int(i)
    if tf != "M15" and (prep["times"].tz is None) \
            != (m15_times.tz is None):
        return {"tf": tf, "direction": 0, "bar_index": None,
                "close": None, "sma50": None, "sma200": None}
    if tf == "M15":
        k = i
    else:
        end = prep["times"] + pd.Timedelta(minutes=_DUR_MIN[tf])
        q = m15_times[i] + pd.Timedelta(minutes=15)
        k = int(end.searchsorted(q, side="right") - 1)
    if k < 0 or k >= len(prep["close"]):
        return {"tf": tf, "direction": 0, "bar_index": None,
                "close": None, "sma50": None, "sma200": None}
    if tf != "M15":
        age = (m15_times[i] + pd.Timedelta(minutes=15)
               - (prep["times"][k]
                  + pd.Timedelta(minutes=_DUR_MIN[tf]))
               ).total_seconds() / 60
        if age > _DUR_MIN[tf] + _STALE_EXTRA_MIN:
            return {"tf": tf, "direction": 0, "bar_index": int(k),
                    "close": None, "sma50": None, "sma200": None}
    s50, s200 = prep["sma50"][k], prep["sma200"][k]
    return {
        "tf": tf, "direction": int(prep["dirs"][k]),
        "bar_index": int(k),
        "close": round(float(prep["close"][k]), 6),
        "sma50": round(float(s50), 6) if np.isfinite(s50) else None,
        "sma200": (round(float(s200), 6)
                   if np.isfinite(s200) else None),
    }


def _swings_fast(high: np.ndarray, low: np.ndarray, w: int = 2):
    """Vectorized ``owner_method.swings`` — identical fractal
    definition and ordering (high before low at the same bar),
    pinned equal by test.  The loop version over 100k M5 bars is
    the scan's hot spot on every M15 close."""
    high = _float_array(high)
    low = _float_array(low)
    if high is None or low is None or len(high) != len(low) \
            or type(w) not in _EXACT_INTS or int(w) < 1:
        return []
    w = int(w)
    n = len(high)
    if n < 2 * w + 1:
        return []
    hw = np.lib.stride_tricks.sliding_window_view(high, 2 * w + 1)
    lw = np.lib.stride_tricks.sliding_window_view(low, 2 * w + 1)
    idx = np.arange(w, n - w)
    hc, lc = high[idx], low[idx]
    # Corrupt bars mint nothing, exactly as owner_method:
    # an inf high used to become a swing level here.
    hw_ok = np.isfinite(hw).all(axis=1) & (hw > 0).all(axis=1)
    lw_ok = np.isfinite(lw).all(axis=1) & (lw > 0).all(axis=1)
    possible = (hw >= lw).all(axis=1)
    hw_ok &= possible
    lw_ok &= possible
    is_hi = hw_ok & (hc == hw.max(axis=1)) \
        & (hc[:, None] > hw[:, :w]).all(axis=1) \
        & (hc[:, None] >= hw[:, w + 1:]).all(axis=1)
    is_lo = lw_ok & (lc == lw.min(axis=1)) \
        & (lc[:, None] < lw[:, :w]).all(axis=1) \
        & (lc[:, None] <= lw[:, w + 1:]).all(axis=1)
    out = []
    for pos in np.where(is_hi | is_lo)[0]:
        i = int(idx[pos])
        if is_hi[pos]:
            out.append((i, float(high[i]), 1))
        if is_lo[pos]:
            out.append((i, float(low[i]), -1))
    return out


def _bos_events_fast(df: pd.DataFrame):
    """``owner_method.bos_events`` on the fast swing scan —
    identical events, pinned equal by test."""
    if not sound_ohlc_frame(df):
        return []
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    sw = _swings_fast(h, lo)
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
            events.append((i, 1))
            last_hi = None
        if last_lo is not None and c[i] < last_lo:
            events.append((i, -1))
            last_lo = None
    return events


def _confirmation(o, h, lo, c, i: int, direction: int):
    """Array form of ``owner_method.confirmation_candle`` —
    identical engulfing/pin/inside-break definitions over bars
    [i-2, i], pinned equal by test (the df form reconverts whole
    columns per call, untenable inside a scan)."""
    if _exact_dir(direction) == 0 or type(i) not in _EXACT_INTS \
            or int(i) < 1 or int(i) >= len(c):
        return None
    i = int(i)
    direction = _exact_dir(direction)
    for j in range(max(1, i - 2), i + 1):
        if not np.isfinite([o[j], h[j], lo[j], c[j],
                            o[j - 1], h[j - 1], lo[j - 1],
                            c[j - 1]]).all() \
                or h[j] < lo[j]:
            continue
        body = abs(c[j] - o[j])
        rng = max(h[j] - lo[j], 1e-12)
        if direction > 0:
            if c[j] > o[j] and c[j - 1] < o[j - 1] and \
                    c[j] >= o[j - 1] and o[j] <= c[j - 1]:
                return "engulfing"
            if (min(o[j], c[j]) - lo[j]) >= 2 * max(body, 1e-12) \
                    and (c[j] - lo[j]) / rng >= 0.5 and c[j] > o[j]:
                return "pin"
            if j >= 2 and h[j - 1] <= h[j - 2] and \
                    lo[j - 1] >= lo[j - 2] and c[j] > h[j - 1]:
                return "inside_break"
        else:
            if c[j] < o[j] and c[j - 1] > o[j - 1] and \
                    c[j] <= o[j - 1] and o[j] >= c[j - 1]:
                return "engulfing"
            if (h[j] - max(o[j], c[j])) >= 2 * max(body, 1e-12) \
                    and (h[j] - c[j]) / rng >= 0.5 and c[j] < o[j]:
                return "pin"
            if j >= 2 and h[j - 1] <= h[j - 2] and \
                    lo[j - 1] >= lo[j - 2] and c[j] < lo[j - 1]:
                return "inside_break"
    return None


def gen_shape_triggers(m15: pd.DataFrame) -> list[Trigger]:
    """Break-and-retest + breaker triggers on M15, byte-for-byte
    the lane replay's generation for these two kinds (same swing
    windows, touch tolerances, stop construction, 1.5R target,
    dedupe).  One deliberate difference: the lane's breaker scan
    stopped 45 bars before the export end (a batch artifact);
    the producer scans to the frame end with bounded inner
    windows so a fresh live breaker is never invisible for its
    first 45 bars.  Every trigger is causal at its bar close."""
    if not sound_ohlc_frame(m15):
        return []
    if (isinstance(m15.index, pd.DatetimeIndex)
            or "time" in m15.columns) \
            and not _frame_ok(m15, "M15"):
        return []
    h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    o = m15["open"].to_numpy(float)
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
    for (si, lvl, kind) in _swings_fast(h, lo):
        d = kind  # break of swing high = long
        for j in range(si + 3, min(len(c), si + 40)):
            broke = c[j] > lvl if d > 0 else c[j] < lvl
            if not broke:
                continue
            for k in range(j + 1, min(len(c), j + 11)):
                touched = lo[k] <= lvl + 0.05 * atr[k] if d > 0 \
                    else h[k] >= lvl - 0.05 * atr[k]
                back = c[k] > lvl if d > 0 else c[k] < lvl
                if touched and back:
                    stop = (min(lo[j:k + 1]) - 0.1 * atr[k]) \
                        if d > 0 else \
                        (max(h[j:k + 1]) + 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("break_retest", k, d, stop,
                        c[k] + d * 1.5 * risk, (lvl, lvl))
                    break
            break

    # --- breaker block: OB failed, retest flipped ---
    for i in range(210, len(c)):
        if not np.isfinite(atr[i]):
            continue
        if abs(c[i] - o[i]) < 1.5 * atr[i]:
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
                add("breaker", k, nd, stop,
                    c[k] + nd * 1.5 * risk, (zlo, zhi))
                break

    # dedupe same kind/bar/dir, generation order preserved
    # (break_retest before breaker at the same bar, as measured)
    seen, out = set(), []
    for t in sorted(trig, key=lambda x: x.index):
        key = (t.kind, t.index, t.direction)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def _bos_by_m15(m5: pd.DataFrame,
                m15_times: pd.DatetimeIndex) -> dict[int, list[dict]]:
    """M5 BOS events bucketed to the M15 bar whose close first
    knows them (M5 bar end <= M15 bar end)."""
    if not _frame_ok(m5, "M5") \
            or (_times(m5).tz is None) != (m15_times.tz is None):
        return {}
    m5_end = (_times(m5) + pd.Timedelta(minutes=5)).to_numpy()
    m15_end = (m15_times + pd.Timedelta(minutes=15)).to_numpy()
    out: dict[int, list[dict]] = {}
    for (bi, bd) in _bos_events_fast(m5):
        k = int(np.searchsorted(m15_end, m5_end[bi], side="left"))
        if k < len(m15_times) and m5_end[bi] > m15_end[k] \
                - pd.Timedelta(minutes=15):
            out.setdefault(k, []).append(
                {"m5_index": int(bi), "direction": int(bd),
                 "m15_index": k})
    return out


def _structure_shift(bos_by_m15: dict[int, list[dict]], i: int,
                     direction: int) -> dict | None:
    """Latest M5 BOS in ``direction`` within M15 bars [i-3, i]
    with no opposite BOS after it — the lane's structure rule.
    Returns the shift facts or None."""
    direction = _exact_dir(direction)
    if direction == 0 or type(i) not in _EXACT_INTS \
            or type(bos_by_m15) is not dict:
        return None
    i = int(i)
    for k in range(i, max(-1, i - 4), -1):
        evs = bos_by_m15.get(k, [])
        if type(evs) is not list or any(
                type(e) is not dict for e in evs):
            return None
        dirs = [_exact_dir(e.get("direction")) for e in evs]
        if direction in dirs:
            # An opposite BOS AFTER the direction BOS in the
            # same bucket flipped structure before entry: the
            # old read ignored it and entered against the
            # latest structure (play5b audit).
            last_dir = len(dirs) - 1 - dirs[::-1].index(direction)
            if -direction in dirs[last_dir + 1:]:
                return None
            ev = evs[last_dir]
            return {**ev, "bars_ago_m15": i - k}
        if -direction in dirs:
            return None
    return None


def _m5_confirmation(m5_arrays, bucket: np.ndarray, i: int,
                     direction: int) -> dict | None:
    """Confirmation-candle read on M5 bars closing inside M15
    bars [i-2, i] (evidence / variant gate; see module doc)."""
    o, h, lo, c = m5_arrays
    lo_j = int(np.searchsorted(bucket, i - 2, side="left"))
    hi_j = int(np.searchsorted(bucket, i, side="right"))
    for j in range(lo_j, hi_j):
        pat = _confirmation(o, h, lo, c, j, direction)
        if pat:
            return {"tf": "M5", "pattern": pat, "bar_index": int(j)}
    return None


def floor_legs(entry: float, stop: float, target: float,
               direction: int, atr: float) -> dict:
    """Geometry-floor legs for one candidate: invalidation and
    target distance in ATR units against the desk floors."""
    entry_v, stop_v, target_v = (_finite_pos(entry),
                                 _finite_pos(stop),
                                 _finite_pos(target))
    atr_v = _finite_pos(atr)
    if _exact_dir(direction) == 0 or entry_v is None \
            or stop_v is None or target_v is None \
            or atr_v is None:
        return {"floor_inv_x": None, "floor_tgt_x": None,
                "floor_passed": False,
                "floors": {"invalidation_atr":
                           FLOOR_MIN_INVALIDATION_ATR,
                           "target_atr": FLOOR_MIN_TARGET_ATR}}
    direction = _exact_dir(direction)
    if atr_v > entry_v * 0.05 \
            or (entry_v - stop_v) * direction > entry_v \
            or (target_v - entry_v) * direction > entry_v:
        # Foreign-scale geometry / forged ATR: legs are large
        # ATR multiples of a scale the entry never traded on
        # (round11).
        return {"floor_inv_x": None, "floor_tgt_x": None,
                "floor_passed": False,
                "floors": {"invalidation_atr":
                           FLOOR_MIN_INVALIDATION_ATR,
                           "target_atr": FLOOR_MIN_TARGET_ATR}}
    inv_x = (entry_v - stop_v) * direction / atr_v
    tgt_x = (target_v - entry_v) * direction / atr_v
    if not (math.isfinite(inv_x) and math.isfinite(tgt_x)):
        # Denormal ATR made both legs inf and floor_passed
        # True on geometry nobody measured (round8).
        return {"floor_inv_x": None, "floor_tgt_x": None,
                "floor_passed": False,
                "floors": {"invalidation_atr":
                           FLOOR_MIN_INVALIDATION_ATR,
                           "target_atr": FLOOR_MIN_TARGET_ATR}}
    return {
        "floor_inv_x": round(float(inv_x), 3),
        "floor_tgt_x": round(float(tgt_x), 3),
        "floor_passed": bool(
            inv_x >= FLOOR_MIN_INVALIDATION_ATR
            and tgt_x >= FLOOR_MIN_TARGET_ATR),
        "floors": {"invalidation_atr": FLOOR_MIN_INVALIDATION_ATR,
                   "target_atr": FLOOR_MIN_TARGET_ATR},
    }


def render_assessment(context: dict) -> str:
    """Verdict-first plain-words assessment for one candidate,
    following the assessment_render conventions: verdict in the
    owner's vocabulary first (signal / rejected), then the
    evidence the candidate actually carries — alignment per
    clock, trigger, confirmation, structure shift, geometry —
    never invented prose for a missing read."""
    if not isinstance(context, dict):
        context = {}
    try:
        context = _plain_copy(context)
    except Exception:  # noqa: BLE001 - junk facts absent
        context = {}
    ev = context.get("owner_shape") or {}
    if not isinstance(ev, dict):
        ev = {}
    d = _exact_dir(context.get("direction", 0))
    side = "LONG" if d > 0 else "SHORT" if d < 0 else "FLAT"
    # floor_passed alone never mints a signal verdict: the
    # geometry it claims must cohere (round11).
    _entry = _finite_pos(context.get("entry"))
    _stop = _finite_pos(context.get("stop"))
    _target = _finite_pos(context.get("target"))
    passed = context.get("floor_passed") is True and d != 0 \
        and None not in (_entry, _stop, _target) \
        and (_entry - _stop) * d >= _entry * 1e-5 \
        and (_target - _entry) * d >= _entry * 1e-5
    def _px(key):
        v = _finite_pos(context.get(key))
        return v if v is not None else float("nan")
    verdict = "signal" if passed else "rejected"
    trigger = ev.get("trigger")
    trigger = trigger if trigger in TRIGGER_KINDS else "?"
    head = (f"{'🟢' if passed else '⛔'} {verdict.upper()} — "
            f"owner_shape {side} {trigger} "
            f"entry {_px('entry'):.2f}, "
            f"stop {_px('stop'):.2f}, "
            f"target {_px('target'):.2f} "
            f"(1.5R)")
    if not passed:
        head += (" — geometry floor: stop/target fits inside "
                 "normal bar noise, no order (risk.geometry)")
    lines = [head]
    align = ev.get("direction_alignment") or {}
    if isinstance(align, dict) and align:
        bits = []
        for tf in ("H4", "H1", "M15"):
            if tf not in align:
                continue
            f = align.get(tf) or {}
            word = {1: "up", -1: "down", 0: "flat"}.get(
                _exact_dir(f.get("direction", 0))
                if isinstance(f, dict) else 0, "flat")
            bits.append(f"{tf} {word}")
        mode = ev.get("direction_mode", "sma_all_align")
        label = ("EMA200 H1+M15" if mode == "ema200_h1_m15"
                 else "SMA200+50 all-align")
        lines.append(f"Direction ({label}): "
                     + ", ".join(bits))
    conf = ev.get("confirmation") or {}
    if isinstance(conf, dict) and conf:
        pat = conf.get("pattern")
        pat = pat if pat in ("engulfing", "pin",
                             "inside_break") else "?"
        ctf = conf.get("tf")
        ctf = ctf if ctf in ("M5", "M15") else "?"
        bar = conf.get("bar_index")
        bar = bar if type(bar) in _EXACT_INTS else "?"
        lines.append(
            f"Confirmation: {pat} on {ctf} (bar {bar})")
    m5c = ev.get("m5_confirmation")
    m5_pat = m5c.get("pattern") if isinstance(m5c, dict) else None
    m5_bar = m5c.get("bar_index") if isinstance(m5c, dict) \
        else None
    lines.append(
        "M5 confirmation read: "
        + (f"{m5_pat} (M5 bar {m5_bar})"
           if m5_pat in ("engulfing", "pin", "inside_break")
           and type(m5_bar) in _EXACT_INTS
           else "none in window"))
    shift = ev.get("structure_shift") or {}
    if isinstance(shift, dict) and shift:
        ago = shift.get("bars_ago_m15")
        ago = ago if type(ago) in _EXACT_INTS else "?"
        m5i = shift.get("m5_index")
        m5i = m5i if type(m5i) in _EXACT_INTS else "?"
        lines.append(
            f"Structure: M5 BOS {'up' if d > 0 else 'down'} "
            f"{ago} M15 bar(s) ago "
            f"(M5 bar {m5i}) — entry after "
            f"market structure")
    inv_x = context.get("floor_inv_x")
    inv_x = inv_x if type(inv_x) in _EXACT_NUMBERS \
        and math.isfinite(float(inv_x)) else None
    tgt_x = context.get("floor_tgt_x")
    tgt_x = tgt_x if type(tgt_x) in _EXACT_NUMBERS \
        and math.isfinite(float(tgt_x)) else None
    lines.append(
        f"Geometry floor legs: invalidation "
        f"{inv_x}x ATR "
        f"(floor {FLOOR_MIN_INVALIDATION_ATR:.2f}x), target "
        f"{tgt_x}x ATR "
        f"(floor {FLOOR_MIN_TARGET_ATR:.2f}x) — "
        f"{'passed' if passed else 'REFUSED'}")
    return "\n".join(lines)


class OwnerShapePlaybook(Playbook):
    name = "owner_shape"
    description = (
        "Owner method adoptable shape (registered 2026-12-12): "
        "SMA200+50 all-align direction H4/H1/M15, break-and-"
        "retest / breaker-block triggers on M15, M15 confirmation "
        "candle, entry only after M5 market-structure shift, "
        "1.5R target, one active trade"
    )
    live = True
    live_threshold = 0.0  # sleeve score is a placeholder; the
    # desk's asymmetry score + geometry floor decide
    context_description = (
        "Symbol-agnostic (pairs method; measured on gold M15 "
        "entries, any session).  Fires only where H4+H1+M15 "
        "SMA200/50 direction all align with the trigger, a "
        "break-retest or breaker trigger completes, an M15 "
        "confirmation candle prints, and M5 structure has "
        "shifted in the trade direction.  Without threaded "
        "M5/H1/H4 frames it produces nothing — direction and "
        "structure cannot be measured, never guessed."
    )
    session_scope = "any"
    hunting_ground = HuntingGround()
    regime_scope = "both"  # its own SMA alignment is the regime gate

    direction_mode = "sma_all_align"

    def __init__(self, *, spread: float = 0.24,
                 confirmation_tf: str = "M15",
                 one_active: bool = True,
                 direction_mode: str | None = None) -> None:
        if direction_mode is not None:
            if type(direction_mode) is not str \
                    or direction_mode not in DIRECTION_MODES:
                raise ValueError(
                    f"direction_mode must be one of "
                    f"{DIRECTION_MODES}")
            self.direction_mode = direction_mode
        if type(confirmation_tf) is not str \
                or confirmation_tf not in CONFIRMATION_MODES:
            raise ValueError(
                f"confirmation_tf must be one of "
                f"{CONFIRMATION_MODES}")
        self.spread = sound_spread(spread)
        self.confirmation_tf = confirmation_tf
        self.one_active = one_active if type(one_active) is bool \
            else True
        self._m5_df: pd.DataFrame | None = None
        self._h1_df: pd.DataFrame | None = None
        self._h4_df: pd.DataFrame | None = None

    def set_frames(self, m5_df, h1_df, h4_df) -> None:
        """Thread the REAL M5/H1/H4 frames (the macd_momentum
        ``set_bias_frames`` / levels_qm ``set_h4_frame`` pattern).
        The scan frame (``ctx.df``) is M15.  Without all three,
        candidates() returns [] — fail closed, labelled in the
        context description, never a guessed direction."""
        # Degenerate threaded frames are absent (fail closed
        # via frames_threaded), never a crash in the scan.
        # Own the threaded frames (round11): caller mutation
        # after threading rewrote the validated chart.
        self._m5_df = m5_df.copy(deep=True) \
            if _frame_ok(m5_df, "M5") else None
        self._h1_df = h1_df.copy(deep=True) \
            if _frame_ok(h1_df, "H1") else None
        self._h4_df = h4_df.copy(deep=True) \
            if _frame_ok(h4_df, "H4") else None

    @property
    def frames_threaded(self) -> bool:
        return all(f is not None and len(f) for f in
                   (self._m5_df, self._h1_df, self._h4_df))

    # ------------------------------------------------------- batch path
    def _identity_ok(self) -> bool:
        # A registered subclass cannot relabel its direction
        # mode; the base class keeps the named variant.  Name
        # is never a constructor variant: an instance renamed
        # qm_m5 traded this shape under another playbook's
        # kill-switch (round8).  Spread/confirmation/one_active
        # are constructor variants, so they must at least stay
        # exact and inside their declared ranges.
        if type(getattr(self, "name", None)) is not str \
                or self.name != type(self).name \
                or type(getattr(self, "direction_mode", None)) \
                is not str \
                or self.direction_mode not in DIRECTION_MODES \
                or type(getattr(self, "confirmation_tf", None)) \
                is not str \
                or self.confirmation_tf not in CONFIRMATION_MODES \
                or type(getattr(self, "one_active", None)) is not bool \
                or type(getattr(self, "spread", None)) \
                not in _EXACT_NUMBERS \
                or not math.isfinite(float(self.spread)) \
                or not 0 <= float(self.spread) <= 100:
            return False
        return bool(
            type(self) is OwnerShapePlaybook
            or self.direction_mode
            == type(self).direction_mode)

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """One candidate per adoptable-shape trigger, pre-simulated
        with the measured exit machinery, one active trade at a
        time.  A still-open final candidate is emitted marked
        ``open`` so a desk-native route executes a fresh signal
        promptly instead of after its simulated exit (the
        macd_momentum convention)."""
        if not self._identity_ok() \
                or self.direction_mode not in DIRECTION_MODES \
                or self.confirmation_tf not in CONFIRMATION_MODES:
            return []  # respelled mode is not a measured shape
        if not self.frames_threaded:
            return []
        m15 = ctx.df
        if len(m15) < 211 or not _frame_ok(m15, "M15"):
            return []
        m15_times = _times(m15)
        if any((_times(f).tz is None) != (m15_times.tz is None)
               for f in (self._m5_df, self._h1_df, self._h4_df)):
            self.last_error = "mixed naive/aware frame clocks"
            return []
        atr = atr_series(m15["high"].to_numpy(float),
                         m15["low"].to_numpy(float),
                         m15["close"].to_numpy(float))
        if self.direction_mode == "ema200_h1_m15":
            d_h4 = None
            d_h1 = _ema200_side_asof(self._h1_df, "H1", m15_times)
            d_m15 = _ema200_side_asof(m15, "M15", m15_times)
        else:
            d_h4 = _asof_direction(self._h4_df, "H4", m15_times)
            d_h1 = _asof_direction(self._h1_df, "H1", m15_times)
            d_m15 = direction_series(m15)
        bos_by_m15 = _bos_by_m15(self._m5_df, m15_times)
        m15_arrays = tuple(m15[k].to_numpy(float) for k in
                           ("open", "high", "low", "close"))
        m5_arrays = tuple(self._m5_df[k].to_numpy(float) for k in
                          ("open", "high", "low", "close"))
        m5_end = (_times(self._m5_df)
                  + pd.Timedelta(minutes=5)).to_numpy()
        m15_end = (m15_times
                   + pd.Timedelta(minutes=15)).to_numpy()
        m5_bucket = np.searchsorted(m15_end, m5_end, side="left")
        in_window = (m5_bucket < len(m15_end)) & (
            m5_end > m15_end[np.minimum(m5_bucket,
                                        len(m15_end) - 1)]
            - pd.Timedelta(minutes=15))
        m5_bucket = np.where(in_window, m5_bucket, -1)
        prep = {"H4": _prep_tf(self._h4_df),
                "H1": _prep_tf(self._h1_df),
                "M15": _prep_tf(m15)}

        out: list[Candidate] = []
        active_until = -1
        for t in gen_shape_triggers(m15):
            i, d = t.index, t.direction
            if d_h4 is None:
                if not (d_h1[i] == d and d_m15[i] == d):
                    continue
            elif not (d_h4[i] == d and d_h1[i] == d
                      and d_m15[i] == d):
                continue
            conf_pat = _confirmation(*m15_arrays, i, d)
            m5_conf = _m5_confirmation(m5_arrays, m5_bucket, i, d)
            if self.confirmation_tf == "M15":
                if not conf_pat:
                    continue
                confirmation = {"tf": "M15", "pattern": conf_pat,
                                "bar_index": i}
            else:  # M5_or_M15 variant gate (measured, not default)
                if conf_pat:
                    confirmation = {"tf": "M15",
                                    "pattern": conf_pat,
                                    "bar_index": i}
                elif m5_conf:
                    confirmation = m5_conf
                else:
                    continue
            shift = _structure_shift(bos_by_m15, i, d)
            if shift is None:
                continue
            if self.one_active and i <= active_until:
                continue
            sim = simulate(m15, t, spread=self.spread,
                           timeout=_TIMEOUT_BARS)
            if sim is None:
                # Trigger on the final bar: no exit bar exists yet.
                # Emit it open (fresh-signal path); r carries only
                # the spread cost, labelled, never a fake outcome.
                if i != len(m15) - 1:
                    continue
                risk = abs(t.entry - t.stop)
                sim = {"r": -self.spread / risk if risk > 0 else 0.0,
                       "exit": i, "why": "open"}
            if not math.isfinite(float(sim["r"])):
                continue
            exit_idx = int(sim["exit"])
            exit_reason = str(sim["why"])
            if (exit_reason in ("timeout", "data_end")
                    and exit_idx == len(m15) - 1
                    and i + 1 + _TIMEOUT_BARS > len(m15)):
                exit_reason = "open"  # marked at frame end, not
                # a real timeout exit yet
            if self.one_active:
                active_until = exit_idx
            atr_i = float(atr[i])
            legs = floor_legs(t.entry, t.stop, t.target, d, atr_i)
            if self.direction_mode == "ema200_h1_m15":
                alignment = {
                    "H1": {"tf": "H1", "direction": int(d_h1[i])},
                    "M15": {"tf": "M15",
                            "direction": int(d_m15[i])},
                }
            else:
                alignment = {
                    tf: _direction_facts(prep[tf], tf, m15_times, i)
                    for tf in ("H4", "H1", "M15")
                }
            evidence = {
                "trigger": t.kind,
                "zone": [float(t.zone[0]), float(t.zone[1])],
                "direction_alignment": alignment,
                "confirmation": confirmation,
                "m5_confirmation": m5_conf,
                "structure_shift": shift,
                "confirmation_mode": self.confirmation_tf,
                "direction_mode": self.direction_mode,
                "atr": round(atr_i, 6),
                "risk": round(abs(t.entry - t.stop), 6),
                "target_r": 1.5,
                "spread_charged": self.spread,
            }
            context = {
                "entry": t.entry, "stop": t.stop,
                "target": t.target, "targets": [t.target],
                "direction": d,
                "zone_top": float(max(t.zone)),
                "zone_bottom": float(min(t.zone)),
                **legs,
                "owner_shape": evidence,
                "score": SLEEVE_BASE_SCORE,
                "score_kind": "sleeve_placeholder",
            }
            context["assessment"] = {
                "verdict": ("signal" if legs["floor_passed"]
                            else "rejected"),
                "render": render_assessment(context),
            }
            sig = GoldenSignal(
                index=i, timestamp=m15_times[i], direction=d,
                score=SLEEVE_BASE_SCORE, kind=self.name,
                factors=[f"owner_{t.kind}",
                         f"confirm_{confirmation['pattern']}",
                         self.direction_mode, "m5_bos"],
                entry_zone=(t.entry, t.entry),
                entry_ref=t.entry, invalidation=t.stop,
                targets=[t.target], atr=atr_i)
            sig.live_context = dict(context)
            thesis = context["assessment"]["render"].replace(
                "\n", "; ") + (
                f"; exit {exit_reason} {sim['r']:+.3f}R net")
            out.append(Candidate(
                playbook=self.name,
                outcome=Outcome(
                    signal=sig, entry_index=i,
                    exit_index=exit_idx, exit_reason=exit_reason,
                    r_net=float(sim["r"]),
                    hold_bars=exit_idx - i,
                    # Zero-risk open branch tolerates risk=0;
                    # stamp only on a real denominator.
                    r_gross=(float(sim["r"])
                             + self.spread
                             / abs(t.entry - t.stop))
                    if t.entry != t.stop else None,
                    r_risk_usd=float(abs(t.entry - t.stop))
                    if t.entry != t.stop else None,
                    precharged_spread_usd=float(self.spread)
                    if t.entry != t.stop else None),
                base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        """Independent re-verification of the shape's facts.  No
        instrument restriction: the method is symbol-agnostic
        (pairs); the desk's own symbol/spread/sizing gates apply
        downstream.  A fact that disagrees with the shape is a
        scanner regression — a system bug, never a trade."""
        if not self._identity_ok():
            return False, "direction mode relabelled"
        c = context or getattr(signal, "live_context", None) or {}
        if not isinstance(c, dict) or not facts_keys_ok(
                c, ("entry", "stop", "target", "direction",
                    "owner_shape")):
            return False, "setup facts are not a mapping"
        try:
            c = _plain_copy(c)
        except Exception:  # noqa: BLE001 - duplicate keys refuse
            return False, "setup facts unreadable"
        need = ("entry", "stop", "target", "direction",
                "owner_shape")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        d = _exact_dir(c["direction"])
        if d == 0:
            return False, "direction must be exactly +/-1"
        entry = _finite_pos(c["entry"])
        stop = _finite_pos(c["stop"])
        target = _finite_pos(c["target"])
        if entry is None or stop is None or target is None:
            return False, "entry/stop/target must be finite prices"
        risk = (entry - stop) * d
        if risk <= 0:
            return False, f"stop on the wrong side (risk {risk:.4f})"
        if abs((target - entry) * d - 1.5 * risk) > 1e-6 * risk:
            return False, (
                f"target distance {(target - entry) * d:.4f} != "
                f"1.5R ({1.5 * risk:.4f}) — the measured shape "
                f"has a single 1.5R target")
        if signal is not None and (
                type(getattr(signal, "kind", None)) is not str
                or getattr(signal, "kind", None) != self.name
                or _exact_dir(getattr(signal, "direction",
                                      None)) != d
                or _finite_pos(getattr(signal, "entry_ref",
                                       None)) != entry
                or _finite_pos(getattr(signal, "invalidation",
                                       None)) != stop
                or type(getattr(signal, "targets", None))
                not in (list, tuple)
                or not signal.targets
                or _finite_pos(signal.targets[0]) != target):
            return False, "signal facts != context facts"
        ev = c["owner_shape"]
        if not isinstance(ev, dict):
            return False, "owner_shape evidence is not a mapping"
        if type(ev.get("trigger")) is not str \
                or ev.get("trigger") not in TRIGGER_KINDS:
            return False, (
                f"trigger {ev.get('trigger')!r} not in "
                f"{TRIGGER_KINDS} — rejected kinds never produce")
        # Evidence cannot relabel the gates: the mode that
        # judges is this playbook's, not the candidate's claim.
        if type(ev.get("direction_mode",
                       self.direction_mode)) is not str \
                or ev.get("direction_mode", self.direction_mode) \
                != self.direction_mode:
            return False, "direction_mode evidence != playbook"
        if type(ev.get("confirmation_mode",
                       self.confirmation_tf)) is not str \
                or ev.get("confirmation_mode",
                          self.confirmation_tf) \
                != self.confirmation_tf:
            return False, "confirmation_mode evidence != playbook"
        align = ev.get("direction_alignment") or {}
        clocks = (("H1", "M15")
                  if self.direction_mode == "ema200_h1_m15"
                  else ("H4", "H1", "M15"))
        if not isinstance(align, dict):
            return False, "direction alignment is not a mapping"
        for tf in clocks:
            if tf not in align:
                return False, (
                    f"{tf} direction missing — alignment on "
                    f"every clock is the gate, scanner regression")
            got = _exact_dir((align.get(tf) or {}).get(
                "direction")) \
                if isinstance(align.get(tf), dict) else 0
            if got != d:
                return False, (
                    f"{tf} direction {got} != trade direction "
                    f"{d} — direction alignment is the gate, "
                    f"scanner regression")
        conf = ev.get("confirmation") or {}
        if not isinstance(conf, dict) \
                or type(conf.get("pattern")) is not str \
                or conf.get("pattern") not in (
                    "engulfing", "pin", "inside_break"):
            return False, "no confirmation candle on the candidate"
        if type(conf.get("tf")) is not str \
                or conf.get("tf") not in (
                ("M15",) if self.confirmation_tf == "M15"
                else ("M15", "M5")):
            return False, (
                "confirmation tf "
                f"{conf.get('tf')!r} not in the measured mode")
        shift = ev.get("structure_shift") or {}
        bars_ago = shift.get("bars_ago_m15") \
            if isinstance(shift, dict) else None
        if not isinstance(shift, dict) \
                or _exact_dir(shift.get("direction")) != d \
                or type(bars_ago) not in _EXACT_INTS \
                or not 0 <= int(bars_ago) <= 3:
            return False, (
                "no M5 structure shift in the trade direction "
                "within the measured window — entry is always "
                "after market structure")
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        """Signal fired at closed M15 bar ``t`` (stateless recompute
        on the truncated frame — parity with the batch producer by
        construction, confirmed-close only, non-repaint)."""
        if df is None or type(t) not in _EXACT_INTS \
                or int(t) < 0 or int(t) >= len(df):
            return []
        t = int(t)
        if not self.frames_threaded:
            return []
        sub = df.iloc[:t + 1]
        ctx = EngineContext(df=sub, states=[], years=0.0)
        return [cand.outcome.signal
                for cand in self.candidates(ctx)
                if cand.signal_index == t]


class OwnerEmaDirPlaybook(OwnerShapePlaybook):
    """Owner's gold direction on the owner-shape triggers
    (measured 2026-12-12, scripts/owner_method_variants.py,
    predeclared): EMA200 H1+M15 agree replaces SMA all-align;
    break-retest/breaker + M15 confirmation + M5 BOS unchanged.
    +0.049R PF 1.085 n=392, halves +0.052/+0.046 — total R and
    half stability beat owner_shape (+0.091R n=134, h1 ~0)."""

    name = "owner_ema_dir"
    direction_mode = "ema200_h1_m15"
    description = (
        "Owner gold direction (EMA200 H1+M15 agree) on "
        "break-and-retest / breaker-block M15 triggers, M15 "
        "confirmation candle, entry only after M5 market-"
        "structure shift, 1.5R target, one active trade"
    )
