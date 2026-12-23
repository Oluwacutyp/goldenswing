"""Composition + market-maker model (2026-12-12, owner correction).

Owner: stop consuming indicators and testing them singularly;
become the trader/market maker — design from market mechanics,
compose components into a system, measure the SYSTEM.  A component
failing solo does not make it useless; passing solo does not make
it good.  This module is that design, unregistered.

PRE-DECLARED RULES (fixed before measuring; ablations labelled):

PART 1 — composed re-measure.  Context C(i, dir), all required:
  bias      all-align SMA direction (H4+H1+M15, owner_method
            direction_series, causal as-of bar close) == dir
  keylevel  price within 0.25xH4-ATR of a recent H4 fractal swing
            or unfilled H4 FVG (owner-method definition, unchanged)
  confirm   confirmation candle (owner_method) at trigger bar
  struct    M5 BOS in dir within last 12 M5 bars, no opposite
            BOS after it (owner-method definition, unchanged)
Triggers (event definitions faithful to the lanes that measured
them solo; exits UNIFIED so marginal contribution is comparable:
entry trigger-bar close, target 1.5R, timeout 96 M15 bars,
stop-first, spread charged):
  ob_retest    BOS+displacement OB, retest rejection close out
               (mining lane study2 definition)
  reaction     impulse-born zone, first-touch sweep+wick reaction
               (mining lane study2; stop beyond zone +0.1ATR)
  cisd         delivery run >=3 consecutive opposite candles;
               close beyond first candle's open in dir (ICT CISD,
               labelled approximation of tradewsamet HTF CISD)
  two_touch    swing level touched, second touch (>=8 bars later)
               rejection close back; fade (mining lane shape)
  breaker      control: failed OB retest flipped (owner-method)
  break_retest control: swing break, retest hold (owner-method)
Cells per trigger: solo / composed (full context) / and one
context-without-trigger baseline (first confirm+struct bar under
bias+keylevel, 1.0ATR stop, 1.5R).  Non-overlap one-at-a-time is
the headline shape (live-honest); overlapping counts also kept.

PART 2 — market-maker model.  Think like the other side: retail
stops rest beyond obvious levels; price is drawn to pools, the
sweep fills the other side, displacement proves intent, the
retest is the entry the sweep paid for.  Components are STATES,
not signals:
  POOL       named liquidity: equal highs/lows (two fractal swings
             within 0.08ATR), prior-day H/L, completed session
             extremes (Asia 00-08, London 08-13, NY 13-21 UTC)
  INDUCEMENT an obvious nearer swing on the pool's side was swept
             within the prior 48 bars before the pool sweep
             (retail got taken first, then the real pool)
  ARMED      bias (all-align) points away from the pool side and
             price is in discount (long) / premium (short) of the
             H4 dealing range (last-60-H4 swing H/L midpoint)
  SWEPT      wick 0.02-0.8ATR beyond pool, close back inside
             within 3 bars (reclaim)
  DISPLACED  within 6 bars of reclaim: body >=0.5ATR in bias dir
  RETEST     within 20 bars: touch of displacement zone, close
             back in bias dir, confirmation candle + M5 structure
  ENTRY      retest close; stop beyond sweep extreme +0.1ATR;
             target nearest opposing pool capped [1R, 3R],
             else 1.5R; timeout 96 bars; stop-first.
Ablations (labelled, one state removed at a time): no_bias,
no_premium_discount, no_inducement, no_displacement (enter at
reclaim), no_retest (enter at displacement), no_confirm_struct,
any_swing_pool (every swing is a pool — unnamed liquidity),
fixed_target (1.5R always).

AMENDMENT (labelled, after first run, rationale not tuning): the
full AND-composition and all-align MM fired ~never (n=0-18/cell).
Cause is structural, not parametric: M15 SMA alignment fights the
sweep/pullback that creates the entry — bias belongs on HTF, entry
on LTF, and composition is a SEQUENCE (level visited, then
confirm+structure) not simultaneity at one bar.  Variants measured
under that amendment: composed_seq (HTF bias H4+H1, keylevel within
prior 12 bars, confirm within prior 4, struct) and htf_* MM cells.
Original cells reported unchanged beside them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import sound_ohlc_frame
from goldenswing.playbooks.live_band import frame_spacing_ok
from goldenswing.playbooks.owner_method import (
    Trigger,
    bos_events,
    confirmation_candle,
    direction_series,
    fvg_zones,
    simulate,
    swings,
)

DUR = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}


_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)
_MM_ABLATES = ("", "no_bias", "no_premium_discount",
               "no_inducement", "no_displacement", "no_retest",
               "no_confirm_struct", "fixed_target",
               "any_swing_pool")


def _exact_dir(value) -> int:
    if type(value) not in _EXACT_NUMBERS:
        return 0
    try:
        out = float(value)
    except OverflowError:  # huge int absent (round12)
        return 0
    return int(out) if out in (1.0, -1.0) else 0


def _finite_pos(value):
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) and 0 < out <= 10 ** 7 \
        else None


def _delta_seconds(delta):
    """Seconds for a timedelta scalar/array (battery78):
    tz-aware time columns subtract to Timedelta objects
    with no numpy astype; tz-naive subtract to
    timedelta64.  Both are the same honest clock."""
    return pd.to_timedelta(delta).total_seconds()


def _timed_frame(df) -> bool:
    """Plain frame with one real datetime ``time`` column
    and no duplicate columns (round9): junk structure is
    absent, never a KeyError into the earner scan.  Bar
    VALUES stay tolerant here — build_context's corrupt-bar
    reference behaviour is pinned (coldstart lane)."""
    if type(df) is not pd.DataFrame:
        return False
    cols = list(df.columns)
    if len(cols) != len(set(cols)) \
            or cols.count("time") != 1 \
            or any(cols.count(c) != 1 for c in
                   ("open", "high", "low", "close")):
        return False
    from .signal_sanity import normalize_key
    if any(normalize_key(c) in ("open", "high", "low", "close",
                                 "time", "volume") and c not in (
            "open", "high", "low", "close", "time", "volume")
            for c in cols):
        return False  # respelled twin column
    dtype = df["time"].dtype
    if not (isinstance(dtype, pd.DatetimeTZDtype) or (
            isinstance(dtype, np.dtype) and dtype.kind == "M")):
        return False
    # One clock, strictly increasing (round10): duplicated /
    # unsorted timestamps replay bars as new evidence.
    times = df["time"]
    return bool(len(times) == 0 or (
        not times.isna().any() and not times.duplicated().any()
        and times.is_monotonic_increasing))


def _empty_context() -> Context:
    return Context(bias=np.zeros(0, dtype=int),
                   keylevel=np.zeros(0, dtype=bool), struct={},
                   bos_by_bar={},
                   dealing_mid=np.zeros(0, dtype=float),
                   bias_htf=np.zeros(0, dtype=int))


def _snapshot_pools(pools, n: int):
    """Plain deduped pools or []: junk side/level/avail and
    respelled duplicates are one pool, not two votes."""
    try:
        presented = list(pools) if pools is not None else []
    except Exception:  # noqa: BLE001 - evil roster absent
        return []
    out, seen = [], {}
    for pl in presented[:10000]:
        side = _exact_dir(getattr(pl, "side", None))
        level = _finite_pos(getattr(pl, "level", None))
        avail = getattr(pl, "avail", None)
        kind = getattr(pl, "kind", "")
        if kind not in ("equal", "swing", "pdh", "pdl", "asia",
                        "london", "ny") or side == 0 \
                or level is None \
                or type(avail) not in _EXACT_INTS \
                or not 0 <= int(avail) < n \
                or (kind == "pdh" and side != 1) \
                or (kind == "pdl" and side != -1):
            continue
        # Epsilon-twin pool (round11): same side/avail level
        # respelled a billionth away is one pool, one vote;
        # pdh is buy-side and pdl sell-side by definition.
        bucket = seen.setdefault((side, int(avail)), [])
        if any(abs(level - old) <= level * 1e-6 for old in bucket):
            continue
        bucket.append(level)
        out.append(Pool(level=level, side=side,
                        avail=int(avail),
                        kind=kind))
    return out


def _dedupe_trigger_roster(trig):
    """Exact-geometry duplicates collapsed, order kept:
    the same trigger minted by two swing levels is one
    vote (round9)."""
    out, seen = [], set()
    for t in trig:
        key = (t.index, t.direction, t.stop, t.target)
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def asof_series(htf: pd.DataFrame, values: np.ndarray, tf: str,
                times: pd.Series) -> np.ndarray:
    if type(tf) is not str or tf not in DUR \
            or not _timed_frame(htf) \
            or type(times) is not pd.Series \
            or not (isinstance(times.dtype, pd.DatetimeTZDtype)
                    or (isinstance(times.dtype, np.dtype)
                        and times.dtype.kind == "M")):
        return np.zeros(0, dtype=float)
    try:
        raw = np.asarray(values)
        if raw.dtype == bool or not (
                np.issubdtype(raw.dtype, np.integer)
                or np.issubdtype(raw.dtype, np.floating)):
            return np.full(len(times), np.nan)
        values = raw.astype(float)
    except (TypeError, ValueError):
        return np.full(len(times), np.nan)
    if values.shape != (len(htf),):
        return np.full(len(times), np.nan)
    # Mislabelled clock (round11): M15 bars read as H1 as-of
    # evidence is lookahead wearing the H1 label.
    if len(htf) >= 2 and not frame_spacing_ok(htf, DUR[tf]):
        return np.full(len(times), np.nan)
    if len(times) >= 2:
        _q = pd.DataFrame({"time": times.to_numpy()})
        if not frame_spacing_ok(_q, 15):
            return np.full(len(times), np.nan)
    end = (htf["time"] + pd.Timedelta(minutes=DUR[tf])).to_numpy()
    q = (times + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.full(len(times), np.nan)
    ok = idx >= 0
    if ok.any():
        # Stale HTF evidence (round12): the last completed
        # bar carried across a gap beyond a long weekend is
        # history wearing a bias label.
        age = _delta_seconds(q[ok] - end[idx[ok]])
        fresh = age <= max(4 * DUR[tf] * 60, 4 * 24 * 3600)
        chosen = np.flatnonzero(ok)[fresh]
        out[chosen] = values[idx[chosen]]
    return out


@dataclass
class Context:
    bias: np.ndarray          # all-align direction per M15 bar
    keylevel: np.ndarray      # bool
    struct: dict              # (bar, dir) -> bool via last BOS
    bos_by_bar: dict = field(default_factory=dict)
    dealing_mid: np.ndarray = None
    bias_htf: np.ndarray = None  # H4+H1 align (amendment)

    def _arrays_ok(self) -> bool:
        # Forged context arrays (round10): float bias, string
        # keylevels and bool BOS buckets are not evidence.
        try:
            for arr in (self.bias, self.bias_htf):
                if type(arr) is not np.ndarray:
                    return False
                a = arr
                if a.ndim != 1 or a.dtype == bool or not \
                        np.issubdtype(a.dtype, np.integer) \
                        or not set(np.unique(a).tolist()) \
                        <= {-1, 0, 1}:
                    return False
            if type(self.keylevel) is not np.ndarray:
                return False
            key = self.keylevel
            if key.ndim != 1 or key.dtype != bool:
                return False
            # One frame's state (round11): mismatched array
            # lengths, BOS bars outside the frame, duplicated
            # bucket directions and a non-dict struct are
            # forged context, not evidence.
            n = len(np.asarray(self.bias))
            if len(np.asarray(self.bias_htf)) != n \
                    or len(key) != n \
                    or type(self.struct) is not dict:
                return False
            if self.dealing_mid is not None:
                if type(self.dealing_mid) is not np.ndarray:
                    return False
                mid = self.dealing_mid
                if mid.ndim != 1 or len(mid) != n \
                        or mid.dtype == bool \
                        or not np.issubdtype(
                            mid.dtype, np.floating) \
                        or np.isinf(mid).any() \
                        or bool((np.isfinite(mid)
                                 & ((mid <= 0)
                                    | (mid > 1e7))).any()):
                    return False
            if type(self.bos_by_bar) is not dict \
                    or len(self.bos_by_bar) > 100000 \
                    or len(self.struct) > 100000:
                return False
            for k, bucket in self.bos_by_bar.items():
                if type(k) not in _EXACT_INTS \
                        or not 0 <= int(k) < n \
                        or type(bucket) not in (list, tuple) \
                        or len(bucket) != len(set(bucket)) \
                        or any(_exact_dir(bd) == 0
                               for bd in bucket):
                    return False
        except Exception:  # noqa: BLE001 - junk ctx absent
            return False
        return True

    def struct_ok(self, i: int, d: int) -> bool:
        if not self._arrays_ok():
            return False
        if type(i) not in _EXACT_INTS or _exact_dir(d) == 0 \
                or type(self.bos_by_bar) is not dict:
            return False
        i, d = int(i), _exact_dir(d)
        last = None
        for k in range(max(0, i - 3), i + 1):  # 12 M5 bars = 4 M15
            bucket = self.bos_by_bar.get(k, [])
            if type(bucket) not in (list, tuple):
                return False
            for bd in bucket:
                last = _exact_dir(bd)
        return last == d

    def ok_seq(self, df, i: int, d: int) -> bool:
        if not self._arrays_ok() or type(i) not in _EXACT_INTS \
                or _exact_dir(d) == 0:
            return False
        i, d = int(i), _exact_dir(d)
        try:
            if i < 0 or i >= len(self.bias_htf) \
                    or i >= len(self.keylevel):
                return False
        except Exception:  # noqa: BLE001 - junk ctx absent
            return False
        # Amendment (labelled, rationale in record): composition as
        # SEQUENCE not simultaneity — HTF bias, key level visited
        # within prior 12 bars, confirm+struct within prior 4.
        if self.bias_htf[i] != d:
            return False
        if not self.keylevel[max(0, i - 12):i + 1].any():
            return False
        conf = any(confirmation_candle(df, k, d) is not None
                   for k in range(max(1, i - 3), i + 1))
        return conf and self.struct_ok(i, d)

    def ok(self, df, i: int, d: int) -> bool:
        if not self._arrays_ok() or type(i) not in _EXACT_INTS \
                or _exact_dir(d) == 0:
            return False
        i, d = int(i), _exact_dir(d)
        try:
            if i < 0 or i >= len(self.bias) \
                    or i >= len(self.keylevel):
                return False
        except Exception:  # noqa: BLE001 - junk ctx absent
            return False
        return (self.bias[i] == d and self.keylevel[i]
                and confirmation_candle(df, i, d) is not None
                and self.struct_ok(i, d))


def build_context(m15, m5, h1, h4) -> Context:
    if not all(_timed_frame(f) for f in (m15, m5, h1, h4)):
        return _empty_context()
    try:
        med = [float(np.nanmedian(
            f["close"].to_numpy(dtype=float)))
            for f in (m15, m5, h1, h4)]
    except Exception:  # noqa: BLE001 - unreadable scale
        return _empty_context()
    if not all(math.isfinite(m) and m > 0 for m in med) \
            or any(not med[0] * 0.5 <= m <= med[0] * 2.0
                   for m in med[1:]):
        return _empty_context()  # foreign-scale timeframe
    d15 = direction_series(m15)
    d1 = asof_series(h1, direction_series(h1).astype(float), "H1",
                     m15["time"])
    d4 = asof_series(h4, direction_series(h4).astype(float), "H4",
                     m15["time"])
    bias = np.zeros(len(m15), dtype=int)
    bias[(d15 == 1) & (d1 == 1) & (d4 == 1)] = 1
    bias[(d15 == -1) & (d1 == -1) & (d4 == -1)] = -1

    h = h4["high"].to_numpy(float); lo = h4["low"].to_numpy(float)
    c = h4["close"].to_numpy(float)
    atr4 = atr_series(h, lo, c)
    sw = swings(h, lo); fvgs = fvg_zones(h4)
    price = m15["close"].to_numpy(float)
    end = (h4["time"] + pd.Timedelta(minutes=240)).to_numpy()
    q = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
    key = np.zeros(len(m15), dtype=bool)
    mid4 = np.full(len(h4), np.nan)
    # Cold-start lane: identical windows/comparisons, evaluated
    # with swing/FVG arrays + bars grouped by their H4 bar k
    # instead of rescanning every swing/FVG per bar.  Swings are
    # bar-ordered (owner_method.swings), so a k-window is a slice.
    if sw:
        si = np.array([r[0] for r in sw])
        sp = np.array([r[1] for r in sw], dtype=float)
        skd = np.array([r[2] for r in sw])
    else:
        si = np.empty(0, dtype=int)
        sp = np.empty(0, dtype=float)
        skd = np.empty(0, dtype=int)
    ks_all = np.arange(len(h4))
    win_lo = np.searchsorted(si, ks_all - 60)
    win_hi = np.searchsorted(si, ks_all - 2, side="right")
    for k in range(len(h4)):
        a, b = win_lo[k], win_hi[k]
        if a >= b:
            continue
        kinds = skd[a:b]
        hi = sp[a:b][kinds > 0]
        lw = sp[a:b][kinds < 0]
        if len(hi) and len(lw):
            mid4[k] = (hi.max() + lw.min()) / 2
    if fvgs:
        fi = np.array([r[0] for r in fvgs])
        fd = np.array([r[1] for r in fvgs])
        flo = np.array([r[2] for r in fvgs], dtype=float)
        fhi = np.array([r[3] for r in fvgs], dtype=float)
        # First fill bar per FVG (j > i): filled at k iff that
        # bar is <= k — the same any() over lo/h[i+1:k+1].
        bars = np.arange(len(h4))
        fill_at = np.full(len(fvgs), len(h4), dtype=int)
        for s in range(0, len(fvgs), 256):
            e = min(len(fvgs), s + 256)
            hit = np.where(
                (fd[s:e] > 0)[:, None],
                lo[None, :] <= flo[s:e, None],
                h[None, :] >= fhi[s:e, None])
            hit &= bars[None, :] > fi[s:e, None]
            any_hit = hit.any(axis=1)
            fill_at[s:e] = np.where(any_hit, hit.argmax(axis=1),
                                    len(h4))
    else:
        fi = np.empty(0, dtype=int)
        flo = fhi = np.empty(0, dtype=float)
        fill_at = np.empty(0, dtype=int)
    if len(m15) and len(h4):
        k_of_n = np.searchsorted(end, q, side="right") - 1
        for k in np.unique(k_of_n[k_of_n >= 0]):
            if not np.isfinite(atr4[k]) or atr4[k] <= 0:
                continue
            tol = 0.25 * atr4[k]
            ns = np.flatnonzero(k_of_n == k)
            prices = price[ns]
            a, b = win_lo[k], win_hi[k]
            if a < b:
                near = (np.abs(prices[:, None] - sp[None, a:b])
                        <= tol).any(axis=1)
                key[ns[near]] = True
                ns = ns[~near]
                if not len(ns):
                    continue
                prices = price[ns]
            fa = np.searchsorted(fi, k - 60)
            fb = np.searchsorted(fi, k, side="right")
            if fa >= fb:
                continue
            live = fill_at[fa:fb] > k
            if not live.any():
                continue
            zlo = flo[fa:fb][live]
            zhi = fhi[fa:fb][live]
            inside = ((prices[:, None] >= zlo[None, :] - tol)
                      & (prices[:, None] <= zhi[None, :] + tol)
                      ).any(axis=1)
            key[ns[inside]] = True
    bos_by_bar: dict[int, list[int]] = {}
    m5_end = (m5["time"] + pd.Timedelta(minutes=5)).to_numpy()
    m15_end = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
    for (bi, bd) in bos_events(m5):
        k = int(np.searchsorted(m15_end, m5_end[bi], side="left"))
        if k < len(m15):
            bos_by_bar.setdefault(k, []).append(bd)
    bias_htf = np.zeros(len(m15), dtype=int)
    bias_htf[(d1 == 1) & (d4 == 1)] = 1
    bias_htf[(d1 == -1) & (d4 == -1)] = -1
    return Context(bias=bias, bias_htf=bias_htf, keylevel=key,
                   struct={},
                   bos_by_bar=bos_by_bar,
                   dealing_mid=asof_series(h4, mid4, "H4", m15["time"]))


# ---------------- Part 1 triggers ----------------

def gen_triggers(m15) -> list[Trigger]:
    if not sound_ohlc_frame(m15):
        return []
    # Mislabelled clock (round12): hourly bars are not M15
    # triggers.  A clockless plain frame stays readable.
    if len(m15) >= 2 and (
            isinstance(m15.index, pd.DatetimeIndex)
            or "time" in m15.columns) \
            and not frame_spacing_ok(m15, 15):
        return []
    h = m15["high"].to_numpy(float); lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float); o = m15["open"].to_numpy(float)
    atr = atr_series(h, lo, c)
    N = len(c)
    trig: list[Trigger] = []

    def add(kind, i, d, stop):
        if i < 210 or i >= N - 2 or not np.isfinite(atr[i]) \
                or atr[i] <= 0:
            return
        risk = abs(c[i] - stop)
        if risk < 0.2 * atr[i] or risk < c[i] * 1e-5 \
                or risk > c[i] * 0.05 \
                or (stop - c[i]) * d >= 0:
            return
        trig.append(Trigger(kind, i, d, float(c[i]), float(stop),
                            float(c[i] + d * 1.5 * risk)))

    sw = swings(h, lo)
    # break_retest + two_touch from swing levels
    for (si, lvl, kind) in sw:
        d = kind
        for j in range(si + 3, min(N, si + 40)):
            if (c[j] > lvl if d > 0 else c[j] < lvl):
                for k in range(j + 1, min(N, j + 11)):
                    touched = lo[k] <= lvl + 0.05 * atr[k] if d > 0 \
                        else h[k] >= lvl - 0.05 * atr[k]
                    back = c[k] > lvl if d > 0 else c[k] < lvl
                    if touched and back:
                        stop = min(lo[j:k + 1]) - 0.1 * atr[k] if d > 0 \
                            else max(h[j:k + 1]) + 0.1 * atr[k]
                        add("break_retest", k, d, stop)
                        break
                break
        # two-touch fade: touches of the level, 2nd rejection
        touches = []
        for k in range(si + 3, min(N, si + 200)):
            near = abs((h[k] if kind > 0 else lo[k]) - lvl) \
                <= 0.08 * atr[k]
            broke = c[k] > lvl + 0.35 * atr[k] if kind > 0 \
                else c[k] < lvl - 0.35 * atr[k]
            if broke:
                break
            if near and (not touches or k - touches[-1] >= 8):
                touches.append(k)
                if len(touches) == 2:
                    d2 = -kind
                    rej = c[k] < o[k] if d2 < 0 else c[k] > o[k]
                    if rej:
                        stop = lvl + 0.25 * atr[k] if d2 < 0 \
                            else lvl - 0.25 * atr[k]
                        add("two_touch", k, d2, stop)
                    break
    # breaker (owner-method definition)
    for i in range(210, N - 45):
        if not np.isfinite(atr[i]) or abs(c[i] - o[i]) < 1.5 * atr[i]:
            continue
        d = 1 if c[i] > o[i] else -1
        ob = next((j for j in range(i - 1, i - 4, -1)
                   if (c[j] < o[j]) == (d > 0)), None)
        if ob is None:
            continue
        zlo, zhi = float(lo[ob]), float(h[ob])
        failed = next((k for k in range(i + 1, min(N, i + 41))
                       if (c[k] < zlo if d > 0 else c[k] > zhi)), None)
        if failed is None:
            continue
        nd = -d
        for k in range(failed + 1, min(N, failed + 21)):
            if lo[k] <= zhi and h[k] >= zlo and \
                    (c[k] < zhi if nd < 0 else c[k] > zlo):
                add("breaker", k, nd,
                    zhi + 0.1 * atr[k] if nd < 0 else zlo - 0.1 * atr[k])
                break
    # ob_retest (mining study2)
    watch = None; sh = []; sl = []
    for i in range(300, N - 70):
        p = i - 5
        if h[p] == h[p - 5:p + 6].max():
            sh.append((p, h[p]))
        if lo[p] == lo[p - 5:p + 6].min():
            sl.append((p, lo[p]))
        if watch is None:
            if sh and c[i] > sh[-1][1] and c[i - 1] <= sh[-1][1] \
                    and abs(c[i] - o[i]) >= 0.5 * atr[i]:
                seg = slice(sh[-1][0], i)
                ob_i = sh[-1][0] + int(np.argmin(lo[seg]))
                watch = [1, lo[ob_i], h[ob_i], i]; sh.pop()
            elif sl and c[i] < sl[-1][1] and c[i - 1] >= sl[-1][1] \
                    and abs(c[i] - o[i]) >= 0.5 * atr[i]:
                seg = slice(sl[-1][0], i)
                ob_i = sl[-1][0] + int(np.argmax(h[seg]))
                watch = [-1, lo[ob_i], h[ob_i], i]; sl.pop()
        else:
            d, zlo, zhi, born = watch
            if i - born > 32 or (c[i] < zlo if d > 0 else c[i] > zhi):
                watch = None; continue
            if lo[i] <= zhi and h[i] >= zlo and \
                    (c[i] > zhi and c[i] > o[i] if d > 0
                     else c[i] < zlo and c[i] < o[i]):
                add("ob_retest", i, d,
                    zlo - 0.1 * atr[i] if d > 0 else zhi + 0.1 * atr[i])
                watch = None
    # reaction (mining study2, stop beyond zone +0.1ATR)
    zones = []
    for i in range(300, N - 70):
        p = i - 3
        if lo[p] == lo[p - 3:p + 4].min():
            nxt = p + 1
            if h[nxt] - lo[nxt] >= 0.8 * atr[nxt] and \
                    c[nxt] - o[nxt] >= 0.35 * atr[nxt]:
                zones.append([lo[p], lo[p] + 0.35 * atr[p], 1, 0, i])
        if h[p] == h[p - 3:p + 4].max():
            nxt = p + 1
            if h[nxt] - lo[nxt] >= 0.8 * atr[nxt] and \
                    o[nxt] - c[nxt] >= 0.35 * atr[nxt]:
                zones.append([h[p] - 0.35 * atr[p], h[p], -1, 0, i])
        keep = []
        for z in zones:
            zlo, zhi, d, touches, born = z
            if i - born > 500:
                continue
            if (c[i] < zlo - 0.25 * atr[i] if d > 0
                    else c[i] > zhi + 0.25 * atr[i]):
                continue
            if lo[i] <= zhi and h[i] >= zlo and i > born:
                z[3] += 1
                if z[3] == 1:
                    rng = max(h[i] - lo[i], 1e-9)
                    if d > 0:
                        ok = lo[i] < lo[i - 10:i].min() and \
                            (min(o[i], c[i]) - lo[i]) / rng >= 0.25 and \
                            c[i] > o[i] and c[i] > (zlo + zhi) / 2
                        stop = zlo - 0.1 * atr[i]
                    else:
                        ok = h[i] > h[i - 10:i].max() and \
                            (h[i] - max(o[i], c[i])) / rng >= 0.25 and \
                            c[i] < o[i] and c[i] < (zlo + zhi) / 2
                        stop = zhi + 0.1 * atr[i]
                    if ok:
                        add("reaction", i, d, stop)
                if z[3] >= 2:
                    continue
            keep.append(z)
        zones = keep[-60:]
    # cisd: delivery run >=3, close beyond first open
    i = 300
    while i < N - 70:
        d = 1 if c[i] > o[i] else -1 if c[i] < o[i] else 0
        if d == 0:
            i += 1; continue
        j = i
        while j + 1 < N and (c[j + 1] - o[j + 1]) * d > 0:
            j += 1
        if j - i + 1 >= 3:
            nd = -d
            for k in range(j + 1, min(N, j + 7)):
                if (c[k] - o[i]) * nd > 0 and (c[k] - o[k]) * nd > 0:
                    ext = lo[i:j + 1].min() if nd > 0 \
                        else h[i:j + 1].max()
                    add("cisd", k, nd, ext - nd * 0.1 * atr[k])
                    break
                if (c[k] - o[k]) * d > 0:
                    break
        i = j + 1
    return _dedupe_trigger_roster(trig)


def run_cell(m15, triggers, spread=0.24):
    """Non-overlap one-at-a-time; returns (stats, trades).
    Junk triggers/spread are absent, never a crash or a
    fabricated R (round9)."""
    spread_f = _finite_pos(spread) if spread != 0 else 0.0
    if not sound_ohlc_frame(m15) \
            or type(spread) not in _EXACT_NUMBERS \
            or spread_f is None or spread_f > 100:
        return {"n": 0}, []
    try:
        presented = list(triggers) if triggers is not None else []
    except Exception:  # noqa: BLE001 - evil roster absent
        return {"n": 0}, []
    closes = m15["close"].to_numpy(float)
    atr = atr_series(m15["high"].to_numpy(float),
                     m15["low"].to_numpy(float), closes)
    clean = []
    for raw in presented[:10000]:
        kind = getattr(raw, "kind", None)
        index = getattr(raw, "index", None)
        d = _exact_dir(getattr(raw, "direction", None))
        entry = _finite_pos(getattr(raw, "entry", None))
        stop = _finite_pos(getattr(raw, "stop", None))
        target = _finite_pos(getattr(raw, "target", None))
        if kind not in (
                "ob_retest", "reaction", "cisd", "two_touch",
                "breaker", "break_retest", "mm_full",
                "mm_no_bias", "mm_no_premium_discount",
                "mm_no_inducement", "mm_no_displacement",
                "mm_no_retest", "mm_no_confirm_struct",
                "mm_fixed_target", "mm_any_swing_pool") \
                or d == 0 or entry is None \
                or stop is None or target is None \
                or type(index) not in _EXACT_INTS \
                or not 0 <= int(index) < len(closes) \
                or abs(entry - closes[int(index)]) \
                > entry * 1e-6 \
                or not np.isfinite(atr[int(index)]) \
                or atr[int(index)] <= 0 \
                or (entry - stop) * d < 0.2 * atr[int(index)] \
                or not entry * 1e-5 <= (entry - stop) * d \
                <= entry * 0.05 \
                or not entry * 1e-5 <= (target - entry) * d \
                <= entry:
            continue
        clean.append(Trigger(kind, int(index), d, entry, stop,
                             target))
    trades = []
    busy_until = -1
    for t in sorted(_dedupe_trigger_roster(clean),
                    key=lambda x: x.index):
        if t.index <= busy_until:
            continue
        r = simulate(m15, t, spread=spread_f)
        if r is None:
            continue
        trades.append((t, r))
        busy_until = r["exit"]
    return stats([r["r"] for _, r in trades]), trades


def stats(rs):
    try:
        presented = list(rs) if rs is not None else []
    except Exception:  # noqa: BLE001 - evil roster absent
        return {"n": 0}
    clean = []
    for v in presented[:10000]:
        if type(v) not in _EXACT_NUMBERS:
            return {"n": 0}
        try:
            fv = float(v)
        except OverflowError:
            return {"n": 0}
        if not math.isfinite(fv) or abs(fv) > 1e6:
            return {"n": 0}
        clean.append(fv)
    if not clean:
        return {"n": 0}
    a = np.array(clean, float)
    half = len(a) // 2
    wins = a[a > 0].sum(); losses = -a[a < 0].sum()
    return {"n": len(a), "exp": round(float(a.mean()), 3),
            "pf": round(float(wins / losses), 2) if losses else None,
            "total": round(float(a.sum()), 1),
            "h1": round(float(a[:half].mean()), 3) if half else None,
            "h2": round(float(a[half:].mean()), 3) if half else None}


# ---------------- Part 2 market-maker ----------------

@dataclass
class Pool:
    level: float
    side: int        # +1 buy-side (above highs), -1 sell-side
    avail: int       # first M15 bar index pool is known
    kind: str


def gen_pools(m15, d1, any_swing=False) -> list[Pool]:
    if not sound_ohlc_frame(m15) or not sound_ohlc_frame(d1) \
            or not _timed_frame(m15) or not _timed_frame(d1) \
            or type(any_swing) is not bool \
            or (len(m15) >= 2
                and not frame_spacing_ok(m15, 15)):
        return []
    h = m15["high"].to_numpy(float); lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    atr = atr_series(h, lo, c)
    times = m15["time"]
    pools: list[Pool] = []
    sw = swings(h, lo)
    if any_swing:
        for (i, p, kd) in sw:
            pools.append(Pool(p, kd, i + 2, "swing"))
    else:
        for a in range(len(sw)):
            for b in range(a + 1, min(len(sw), a + 6)):
                ia, pa, ka = sw[a]; ib, pb, kb = sw[b]
                if ka == kb or ib - ia > 96:
                    continue
                if abs(pa - pb) <= 0.08 * atr[ib]:
                    pools.append(Pool((pa + pb) / 2, ka, ib + 2,
                                      "equal"))
    # prior-day H/L (only at this instrument's scale)
    med15 = float(np.median(c)) if len(c) else 0.0
    med_d1 = float(np.median(
        d1["close"].to_numpy(float))) if len(d1) else 0.0
    if not (med15 > 0 and med15 * 0.5 <= med_d1 <= med15 * 2.0) \
            or (len(d1) >= 2
                and not frame_spacing_ok(d1, 1440)):
        # Foreign-scale or mislabelled-clock daily frame
        # (round11): hourly bars are not prior-day extremes.
        d1 = d1.iloc[0:0]
    day_end = (d1["time"] + pd.Timedelta(days=1)).to_numpy()
    q = times.to_numpy()
    for n in range(len(d1)):
        k = int(np.searchsorted(q, day_end[n], side="left"))
        if k < len(m15) and len(q) and _delta_seconds(
                q[k] - day_end[n]) <= 4 * 24 * 3600:
            pools.append(Pool(float(d1["high"].iloc[n]), 1, k, "pdh"))
            pools.append(Pool(float(d1["low"].iloc[n]), -1, k, "pdl"))
    # session extremes, available at session end: UTC
    # sessions (round13) — the same instants in a New York
    # frame minted shifted pools from wall-clock hours.
    utc_times = times.dt.tz_convert("UTC") \
        if getattr(times.dtype, "tz", None) is not None \
        else times
    hour = utc_times.dt.hour.to_numpy()
    date = utc_times.dt.date.to_numpy()
    for name, (a, b) in {"asia": (0, 8), "london": (8, 13),
                         "ny": (13, 21)}.items():
        mask = (hour >= a) & (hour < b)
        days = {}
        for i in np.where(mask)[0]:
            days.setdefault(date[i], []).append(i)
        for idxs in days.values():
            k = idxs[-1] + 1
            if k < len(m15):
                pools.append(Pool(float(h[idxs].max()), 1, k, name))
                pools.append(Pool(float(lo[idxs].min()), -1, k, name))
    return _snapshot_pools(pools, len(m15))


def mm_triggers(m15, ctx: Context, pools: list[Pool],
                ablate: str = "", bias_arr=None) -> list[Trigger]:
    # Ablate is stamped into the trigger kind: junk text
    # is not an ablation, it is forged attribution.
    if not sound_ohlc_frame(m15) or type(ablate) is not str \
            or ablate not in _MM_ABLATES or ctx is None:
        return []
    try:
        bias = np.asarray(
            bias_arr if bias_arr is not None else ctx.bias)
        mid_arr = np.asarray(ctx.dealing_mid, dtype=float)
        bos = ctx.bos_by_bar
    except Exception:  # noqa: BLE001 - junk ctx absent
        return []
    if bias.shape != (len(m15),) or bias.dtype == bool \
            or not np.issubdtype(bias.dtype, np.integer) \
            or not set(np.unique(bias).tolist()) <= {-1, 0, 1} \
            or mid_arr.shape != (len(m15),) \
            or np.isinf(mid_arr).any() \
            or type(bos) is not dict:
        return []
    if not isinstance(ctx, Context) or not ctx._arrays_ok():
        return []
    pools = _snapshot_pools(pools, len(m15))
    med = float(np.median(m15["close"].to_numpy(float))) \
        if len(m15) else 0.0
    pools = [p for p in pools
             if med > 0 and med * 0.5 <= p.level <= med * 2.0]
    h = m15["high"].to_numpy(float); lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float); o = m15["open"].to_numpy(float)
    atr = atr_series(h, lo, c)
    N = len(c)
    sw = swings(h, lo)
    out: list[Trigger] = []
    opp = sorted(pools, key=lambda p: p.avail)
    for pool in pools:
        d = -pool.side  # trade away from swept pool
        start = max(pool.avail, 300)
        for i in range(start, min(N - 100, pool.avail + 480)):
            pen = (h[i] - pool.level) if pool.side > 0 \
                else (pool.level - lo[i])
            if pen < 0.02 * atr[i]:
                # invalidation: close far beyond without sweep shape
                if (c[i] - pool.level) * pool.side > 0.8 * atr[i]:
                    break
                continue
            if pen > 0.8 * atr[i]:
                break  # blown through, not a sweep
            # reclaim within 3 bars
            rec = next((k for k in range(i, min(N, i + 4))
                        if (c[k] - pool.level) * d > 0), None)
            if rec is None:
                break
            ext = h[i:rec + 1].max() if pool.side > 0 \
                else lo[i:rec + 1].min()
            if ablate != "no_bias" and bias[rec] != d:
                break
            mid = mid_arr[rec]
            if ablate != "no_premium_discount" and np.isfinite(mid) \
                    and (c[rec] - mid) * d > 0:
                break
            if ablate != "no_inducement":
                ind = any(kd == pool.side and i - 48 <= si + 2 < i
                          and (pool.level - p) * pool.side > 0.1 * atr[i]
                          and ((h[si + 2:i] > p).any() if kd > 0
                               else (lo[si + 2:i] < p).any())
                          for (si, p, kd) in sw)
                if not ind:
                    break
            stop = ext + pool.side * 0.1 * atr[rec]

            def emit(bar, entry, d=d, stop=stop):
                risk = abs(entry - stop)
                if risk < 0.2 * atr[bar] \
                        or risk < entry * 1e-5 \
                        or risk > entry * 0.05:
                    return
                target = entry + d * 1.5 * risk
                if ablate != "fixed_target":
                    cands = [p.level for p in opp
                             if p.side == d and p.avail <= bar
                             and (p.level - entry) * d >= 1.0 * risk]
                    if cands:
                        t = min(cands, key=lambda x: abs(x - entry))
                        target = entry + d * min(
                            abs(t - entry), 3.0 * risk)
                out.append(Trigger("mm_" + (ablate or "full"), bar, d,
                                   float(entry), float(stop),
                                   float(target)))

            if ablate == "no_displacement":
                emit(rec, c[rec]); break
            disp = next((k for k in range(rec, min(N, rec + 7))
                         if (c[k] - o[k]) * d >= 0.5 * atr[k]), None)
            if disp is None:
                break
            if ablate == "no_retest":
                emit(disp, c[disp]); break
            zlo, zhi = float(lo[disp]), float(h[disp])
            for k in range(disp + 1, min(N, disp + 21)):
                if (c[k] - zlo) * d < 0 and d > 0 or \
                        (c[k] - zhi) * d < 0 and d < 0:
                    break
                touch = lo[k] <= zhi and h[k] >= zlo
                back = (c[k] > zlo) if d > 0 else (c[k] < zhi)
                if touch and back and (c[k] - o[k]) * d > 0:
                    if ablate != "no_confirm_struct" and not (
                            confirmation_candle(m15, k, d)
                            and ctx.struct_ok(k, d)):
                        continue
                    emit(k, c[k])
                    break
            break
    return _dedupe_trigger_roster(out)
