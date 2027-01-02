"""Chart patterns, multi-timeframe (2026-12-12 owner correction).

The breadth + sheet pattern lanes measured H1 only — "the H1
bullshit".  Each timeframe has its own chart; patterns form and
earn per timeframe.  This module generalises BOTH pattern organs
(strategy_breadth.chart_pattern_trades + chart_patterns.
chart_pattern2_trades, definitions unchanged) to any timeframe
and re-measures every family on M5/M15/H1/H4/D1.

PRE-DECLARED (fixed before measuring; variants labelled):
- Fractal geometry: swing w=3 and every bar-count parameter
  (spans, windows, consolidation lengths) identical on every TF.
  A pattern is a shape in bars; its clock duration scales with
  the TF.  No per-TF parameter tuning.
- Bias variant ``_bias``: direction_series (SMA50/200) of ONE
  timeframe up (M5->M15, M15->H1, H1->H4, H4->D1), asof the
  decision bar's close (bias bar known when it has closed).
  D1 has no higher TF in the export: ``_bias`` there is D1's own
  direction_series (same-TF trend, causal at close) — labelled
  self-bias wherever reported, never conflated with HTF bias.
  NOTE: the H1 lanes' asof used an M15-end query (conservative
  lag); causal-at-close here can shift H1 _bias numbers slightly
  vs those lanes.  Legacy H1 numbers stay on their records.
- Unified add(): warmup 80 bars, risk within [0.3, 3.5] ATR
  (sheet lane's geometry cap applied to breadth families too),
  stop on the loss side.  Entry at decision-bar close.
- Unified exits (strategy_breadth.simulate): 1.5R target,
  timeout 48 bars OF THE PATTERN TF, stop-first, spread $0.24
  charged.  Non-overlap per variant (run_trades), halves by
  entry bar vs frame midpoint.
- Harmonics strict/loose and confirmation-at-D as the sheet lane.

Families: double/triple top/bottom, head & shoulders / inverse,
triangle/wedge/channel breaks, flag, pennant, rectangle,
diamond, rounding bottom, bump-and-run, harmonics
(gartley/butterfly/abcd x strict/loose).
"""
from __future__ import annotations

import hashlib
import math

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import sound_ohlc_frame
from goldenswing.playbooks.common import _float_array
from goldenswing.playbooks.market_maker import DUR
from goldenswing.playbooks.owner_method import direction_series, swings
from goldenswing.playbooks.strategy_breadth import _pattern_arrays

MAX_RISK_ATR = 3.5
WARMUP = 80
TIMEOUT_BARS = 48
#: pattern TF -> bias TF (one up; D1 self, see module docstring)
BIAS_TF = {"M5": "M15", "M15": "H1", "H1": "H4", "H4": "D1",
           "D1": "D1"}
PATTERN_TFS = ("M5", "M15", "H1", "H4", "D1")


_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _exact_dir(value) -> int:
    # Exact ints only (round10): a lying subclass / float 1.0
    # minted a direction the producer never declared.
    if type(value) not in _EXACT_INTS:
        return 0
    out = int(value)
    return out if out in (1, -1) else 0


def _finite_pos(value) -> float | None:
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and 0 < out <= 10 ** 7 \
        else None


def _frame_ok(df, tf: str) -> bool:
    """Sound OHLC + time + median spacing actually ``tf``:
    a D1 frame threaded as the H1 bias frame reads forming
    daily bars as closed (lookahead, play5b audit)."""
    if type(tf) is not str or tf not in DUR \
            or not sound_ohlc_frame(df) or len(df) < 3 \
            or list(df.columns).count("time") != 1 \
            or not pd.api.types.is_datetime64_any_dtype(
                df["time"]):
        # String/epoch clocks parse into another era
        # (round11, sibling _frame_ok contract).
        return False
    times = pd.DatetimeIndex(df["time"])
    if isinstance(df.index, pd.DatetimeIndex) and (
            (df.index.tz is None) != (times.tz is None)
            or not (df.index.asi8 == times.asi8).all()):
        return False
    if times.hasnans or not times.is_monotonic_increasing \
            or times.has_duplicates:
        return False
    diffs = np.diff(times.asi8) / 60e9
    want = float(DUR[tf])
    return bool(0.98 * want <= np.median(diffs) <= 1.02 * want
                and diffs.min() >= 0.5 * want)


def _line(j0, p0, j1, p1, x):
    return p0 + (p1 - p0) * (x - j0) / max(j1 - j0, 1)


def bias_series(df, tf, bias_df):
    """direction_series of bias_df asof each df bar close.
    Mislabelled spacing or a stale (dead-feed) bias bar reads
    NaN — no bias vote, never an ancient one."""
    return _bias_series(df, tf, bias_df, validated=False)


def _bias_series(df, tf, bias_df, validated):
    if type(tf) is not str or tf not in BIAS_TF \
            or (not validated and (not _frame_ok(df, tf)
                                   or not _frame_ok(
                                       bias_df, BIAS_TF[tf]))):
        try:
            n = len(df)
        except Exception:  # noqa: BLE001 - junk frame absent
            n = 0
        return np.full(n if type(n) is int and n >= 0 else 0,
                       np.nan)
    # Same instrument scale + same clock awareness, or the
    # bias votes from a foreign chart (round11).
    if (pd.DatetimeIndex(df["time"]).tz is None) != (
            pd.DatetimeIndex(bias_df["time"]).tz is None):
        return np.full(len(df), np.nan)
    med = float(np.median(df["close"].to_numpy(float)))
    bias_med = float(np.median(bias_df["close"].to_numpy(float)))
    if not (np.isfinite(med) and np.isfinite(bias_med)
            and med > 0 and 0.5 * med <= bias_med <= 2.0 * med):
        return np.full(len(df), np.nan)
    values = direction_series(bias_df).astype(float)
    # battery92: the asof arithmetic in int64 ns.  The old form
    # materialised an object array of every bias Timestamp
    # ((time + Timedelta).to_numpy() on a tz-aware column,
    # ~224ms at 47924 bias bars) only to searchsorted it and
    # read its asi8 back.  _frame_ok spacing already proved
    # both clocks ns-resolution, so asi8 + offset is the exact
    # same end/query instants; near the int64 ceiling the old
    # construction (and its overflow verdict) runs instead.
    bias_asi8 = pd.DatetimeIndex(bias_df["time"]).asi8
    df_asi8 = pd.DatetimeIndex(df["time"]).asi8
    bias_offset = DUR[BIAS_TF[tf]] * 60_000_000_000
    df_offset = DUR[tf] * 60_000_000_000
    ceiling = np.iinfo(np.int64).max
    if (len(bias_asi8) and int(bias_asi8.max())
            > ceiling - bias_offset) \
            or (len(df_asi8) and int(df_asi8.max())
                > ceiling - df_offset):
        end = (bias_df["time"]
               + pd.Timedelta(minutes=DUR[BIAS_TF[tf]])).to_numpy()
        q = (df["time"]
             + pd.Timedelta(minutes=DUR[tf])).to_numpy()
        idx = np.searchsorted(end, q, side="right") - 1
        out = np.full(len(df), np.nan)
        age = (pd.DatetimeIndex(q).asi8
               - pd.DatetimeIndex(end).asi8[
                   np.maximum(idx, 0)]) / 60e9
        ok = (idx >= 0) & (age <= DUR[BIAS_TF[tf]] + 96 * 60)
        out[ok] = values[idx[ok]]
        return out
    end = bias_asi8 + bias_offset
    q = df_asi8 + df_offset
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.full(len(df), np.nan)
    age = (q - end[np.maximum(idx, 0)]) / 60e9
    ok = (idx >= 0) & (age <= DUR[BIAS_TF[tf]] + 96 * 60)
    out[ok] = values[idx[ok]]
    return out


def _rounding_arrays(c, h, w=48):
    """Per decision bar i: (coef0, ss, bottom_j, rim, depth) for
    the quadratic U over c[i-w:i]; NaN where undefined."""
    c, h = _float_array(c), _float_array(h)
    if c is None or h is None or len(c) != len(h):
        size = len(c) if c is not None else 0
        nan = np.full(size, np.nan)
        return nan, nan.copy(), np.full(size, -1), \
            nan.copy(), nan.copy()
    n = len(c)
    if type(w) is not int or not 3 <= w <= 100_000:
        w = 48
    coef0 = np.full(n, np.nan); ss = np.full(n, np.nan)
    bottom = np.full(n, -1); rim = np.full(n, np.nan)
    depth = np.full(n, np.nan)
    if n <= w:
        return coef0, ss, bottom, rim, depth
    x = np.arange(w, dtype=float)
    vander = np.vander(x, 3)              # x^2, x, 1
    pinv = np.linalg.pinv(vander)
    seg = np.lib.stride_tricks.sliding_window_view(c, w)
    coef = seg @ pinv.T                   # (n-w+1, 3)
    fit = coef @ vander.T
    resid = ((seg - fit) ** 2).sum(axis=1)
    total = ((seg - seg.mean(axis=1, keepdims=True)) ** 2).sum(axis=1)
    # window k covers c[k:k+w]; decision bar i = k + w
    coef0[w:] = coef[:-1, 0] if len(coef) > 1 else coef[:, 0]
    ss[w:] = (1 - resid / np.maximum(total, 1e-12))[:-1] \
        if len(coef) > 1 else 1 - resid / np.maximum(total, 1e-12)
    bottom[w:] = np.argmin(seg, axis=1)[:-1] \
        if len(seg) > 1 else np.argmin(seg, axis=1)
    seg_h = np.lib.stride_tricks.sliding_window_view(h, w)
    rim[w:] = seg_h[:, :12].max(axis=1)[:-1] \
        if len(seg_h) > 1 else seg_h[:, :12].max(axis=1)
    depth[w:] = rim[w:] - seg.min(axis=1)[:-1] \
        if len(seg) > 1 else rim[w:] - seg.min(axis=1)
    return coef0, ss, bottom, rim, depth


def _rectangle_arrays(h, lo, w=32):
    """Per decision bar i: (top, bot) percentiles of h/lo[i-w:i]."""
    h, lo = _float_array(h), _float_array(lo)
    if h is None or lo is None or len(h) != len(lo):
        size = len(h) if h is not None else 0
        return np.full(size, np.nan), np.full(size, np.nan)
    n = len(h)
    if type(w) is not int or not 3 <= w <= 100_000:
        w = 32
    top = np.full(n, np.nan); bot = np.full(n, np.nan)
    if n <= w:
        return top, bot
    seg_h = np.lib.stride_tricks.sliding_window_view(h, w)
    seg_l = np.lib.stride_tricks.sliding_window_view(lo, w)
    top[w:] = np.percentile(seg_h, 95, axis=1)[:-1]
    bot[w:] = np.percentile(seg_l, 5, axis=1)[:-1]
    return top, bot


#: battery92: one compute per distinct (scan, tf, bias)
#: content.  The 14 MTF earners share 4 distinct contents per
#: cycle (M5x4, M15x5, H1x4, H4x1) and every earner used to
#: recompute ALL families (~400-520ms each, 7.9s a pass).
#: The key hashes exactly what the compute reads — scan
#: time/OHLC and bias time/close as int64/float64 bytes, both
#: clock dtypes and tz-awareness — and is built only AFTER
#: _frame_ok validated both frames whole, so an unsound aux
#: column still refuses before any cache lookup and a sound
#: aux revision (never read by the compute) hits honestly.
#: Any bar revised/appended/swapped changes the key.  The
#: store is never handed out: every caller gets fresh lists.
_TRADES_CACHE: dict = {}
_TRADES_CACHE_MAX = 16


def _trades_cache_key(tf, df, bias_df):
    try:
        scan_times = pd.DatetimeIndex(df["time"])
        bias_times = pd.DatetimeIndex(bias_df["time"])
        digest = hashlib.blake2b(digest_size=16)
        for part in (tf.encode(),
                     str(scan_times.dtype).encode(),
                     str(bias_times.dtype).encode(),
                     b"aware" if scan_times.tz is not None
                     else b"naive",
                     b"aware" if bias_times.tz is not None
                     else b"naive"):
            digest.update(len(part).to_bytes(8, "little"))
            digest.update(part)
        for arr in (scan_times.asi8,
                    df["open"].to_numpy(float),
                    df["high"].to_numpy(float),
                    df["low"].to_numpy(float),
                    df["close"].to_numpy(float),
                    bias_times.asi8,
                    bias_df["close"].to_numpy(float)):
            raw = np.ascontiguousarray(arr).tobytes()
            digest.update(len(raw).to_bytes(8, "little"))
            digest.update(raw)
        return digest.hexdigest()
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unkeyable: fresh
        return None


def pattern_trades_mtf(df, tf, bias_df):
    """All pattern families on one TF. dict variant -> trades.

    Trades are (bar, dir, stop, tag) on df bars; ``_bias``
    variants are the bias-agreeing subsets (pre-declared)."""
    if type(tf) is not str or tf not in PATTERN_TFS \
            or not _frame_ok(df, tf) \
            or not _frame_ok(bias_df, BIAS_TF[tf]):
        return {}
    key = _trades_cache_key(tf, df, bias_df)
    if key is not None:
        hit = _TRADES_CACHE.get(key)
        if hit is not None:
            _TRADES_CACHE[key] = _TRADES_CACHE.pop(key)
            return {name: list(rows) for name, rows in hit.items()}
    out = _pattern_trades_mtf_compute(df, tf, bias_df)
    if key is not None:
        while len(_TRADES_CACHE) >= _TRADES_CACHE_MAX:
            _TRADES_CACHE.pop(next(iter(_TRADES_CACHE)))
        _TRADES_CACHE[key] = out
        return {name: list(rows) for name, rows in out.items()}
    return out


def _pattern_trades_mtf_compute(df, tf, bias_df):
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    o = df["open"].to_numpy(float); c = df["close"].to_numpy(float)
    n = len(df)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo, w=3)
    hi = [(i, p) for i, p, k in sw if k > 0]
    li = [(i, p) for i, p, k in sw if k < 0]
    hi_idx = np.array([i for i, _ in hi], dtype=int)
    hi_px = np.array([p for _, p in hi], float)
    lo_idx = np.array([i for i, _ in li], dtype=int)
    lo_px = np.array([p for _, p in li], float)
    alt_idx = np.array([i for i, _, _ in sw], dtype=int)
    alt_px = np.array([p for _, p, _ in sw], float)
    alt_k = np.array([k for _, _, k in sw], dtype=int)
    bias = _bias_series(df, tf, bias_df, validated=True)
    rb_coef, rb_ss, rb_bot, rb_rim, rb_depth = _rounding_arrays(c, h)
    rect_top, rect_bot = _rectangle_arrays(h, lo)
    # Rectangle touches for every decision bar at once: bar i
    # reads h/lo[i-32:i] against rect_top/bot[i] -/+ 0.25 ATR.
    # Same float comparisons as the per-bar form, one matrix.
    rect_touch_top = np.zeros(n, dtype=int)
    rect_touch_bot = np.zeros(n, dtype=int)
    if n > 32:
        seg_h = np.lib.stride_tricks.sliding_window_view(h, 32)
        seg_l = np.lib.stride_tricks.sliding_window_view(lo, 32)
        rect_touch_top[32:] = (
            seg_h[:n - 32]
            >= (rect_top[32:] - 0.25 * atr[32:])[:, None]
        ).sum(axis=1)
        rect_touch_bot[32:] = (
            seg_l[:n - 32]
            <= (rect_bot[32:] + 0.25 * atr[32:])[:, None]
        ).sum(axis=1)
    # Flag/pennant slice extremes for every decision bar at
    # once (rolling max/min, exact same sets): flag reads
    # h/lo[i-cons:i], pennant its two halves and the whole.
    # The per-bar form re-reduced those slices up to 22x a bar
    # across directions/cons lengths.
    def _roll(arr, w, want_max):
        out_roll = np.full(n, np.nan)
        if n > w:
            win = np.lib.stride_tricks.sliding_window_view(arr, w)
            vals = win.max(axis=1) if want_max else win.min(axis=1)
            out_roll[w:] = vals[:n - w]
        return out_roll.tolist()

    roll_h_max = {w: _roll(h, w, True)
                  for w in (3, 5, 6, 7, 10, 14)}
    roll_lo_min = {w: _roll(lo, w, False)
                   for w in (3, 5, 6, 7, 10, 14)}
    # Scalar reads as Python floats/ints (exact float64
    # values): numpy scalar arithmetic per bar per family was
    # the loop's dominant cost.  Arrays stay for slice reads.
    cl = c.tolist()
    atr_l = atr.tolist()
    bias_l = bias.tolist()
    rb_coef_l = rb_coef.tolist(); rb_ss_l = rb_ss.tolist()
    rb_bot_l = rb_bot.tolist(); rb_rim_l = rb_rim.tolist()
    rb_depth_l = rb_depth.tolist()
    rect_top_l = rect_top.tolist(); rect_bot_l = rect_bot.tolist()
    rect_touch_top_l = rect_touch_top.tolist()
    rect_touch_bot_l = rect_touch_bot.tolist()
    hi_idx_l = hi_idx.tolist(); hi_px_l = hi_px.tolist()
    lo_idx_l = lo_idx.tolist(); lo_px_l = lo_px.tolist()
    alt_idx_l = alt_idx.tolist(); alt_px_l = alt_px.tolist()
    alt_k_l = alt_k.tolist()
    out = {}
    fired = set()

    _seen_add = set()

    def add(name, i, d, stop):
        if i < WARMUP or _exact_dir(d) == 0 \
                or not np.isfinite(atr_l[i]) or atr_l[i] <= 0 \
                or _finite_pos(stop) is None \
                or _finite_pos(cl[i]) is None:
            return
        risk = (cl[i] - stop) * d
        if risk < 0.3 * atr_l[i] \
                or risk > MAX_RISK_ATR * atr_l[i]:
            return
        key = (name, i, d, float(stop))
        if key in _seen_add:
            return
        _seen_add.add(key)
        out.setdefault(name, []).append((i, d, float(stop), name))
        if bias_l[i] == d:
            out.setdefault(name + "_bias", []).append(
                (i, d, float(stop), name))

    # Neckline aggregates repeat identically on every bar until
    # the next swing confirms (same j1/j3, same confirmed cap):
    # cache (count, min, max) per exact slice instead of two
    # searchsorted + a slice reduction per family per bar.
    _neck_cache = {}

    def neck_lo(j1, j3, cap):
        key = (0, int(j1), int(j3), cap)
        hit = _neck_cache.get(key)
        if hit is None:
            s = int(lo_idx.searchsorted(j1, side="right"))
            e = min(int(lo_idx.searchsorted(j3, side="left")), cap)
            seg = lo_px[s:e]
            hit = (len(seg), seg.min() if len(seg) else None)
            _neck_cache[key] = hit
        return hit

    def neck_hi(j1, j3, cap):
        key = (1, int(j1), int(j3), cap)
        hit = _neck_cache.get(key)
        if hit is None:
            s = int(hi_idx.searchsorted(j1, side="right"))
            e = min(int(hi_idx.searchsorted(j3, side="left")), cap)
            seg = hi_px[s:e]
            hit = (len(seg), seg.max() if len(seg) else None)
            _neck_cache[key] = hit
        return hit

    # Bump-and-run extremes h/lo[j3:i] with j3 fixed for a
    # stretch of bars: extend the running extreme by the one
    # new bar instead of re-reducing an unbounded slice (in a
    # long trend j3 sits hundreds of bars back) every bar.
    _bump_dn = [None, 0, None]   # j3, i covered, h max
    _bump_up = [None, 0, None]   # j3, i covered, lo min

    def bump_extreme(state, arr, j3, i, want_max):
        if state[0] == j3 and state[1] == i - 1:
            state[2] = max(state[2], arr[i - 1]) if want_max \
                else min(state[2], arr[i - 1])
        elif state[0] == j3 and state[1] < i:
            seg = arr[state[1]:i]
            state[2] = max(state[2], seg.max()) if want_max \
                else min(state[2], seg.min())
        else:
            seg = arr[j3:i]
            state[2] = seg.max() if want_max else seg.min()
        state[0] = j3
        state[1] = i
        return state[2]

    # Harmonic segment extremes over [jc, i+1]: jc fixed for a
    # stretch, extend by the one new bar (same running shape
    # as bump-and-run above).
    _harm_seg = [None, 0, None, None, None, None]

    def harm_extremes(jc, i):
        if _harm_seg[0] == jc and _harm_seg[1] == i - 1:
            _harm_seg[2] = min(_harm_seg[2], lo[i])
            _harm_seg[3] = max(_harm_seg[3], h[i])
            _harm_seg[4] = min(_harm_seg[4], cl[i])
            _harm_seg[5] = max(_harm_seg[5], cl[i])
        elif _harm_seg[0] == jc and _harm_seg[1] < i:
            start = _harm_seg[1] + 1
            _harm_seg[2] = min(_harm_seg[2],
                               lo[start:i + 1].min())
            _harm_seg[3] = max(_harm_seg[3],
                               h[start:i + 1].max())
            _harm_seg[4] = min(_harm_seg[4],
                               c[start:i + 1].min())
            _harm_seg[5] = max(_harm_seg[5],
                               c[start:i + 1].max())
        else:
            _harm_seg[2] = lo[jc:i + 1].min()
            _harm_seg[3] = h[jc:i + 1].max()
            _harm_seg[4] = c[jc:i + 1].min()
            _harm_seg[5] = c[jc:i + 1].max()
        _harm_seg[0] = jc
        _harm_seg[1] = i
        return _harm_seg[2], _harm_seg[3], \
            _harm_seg[4], _harm_seg[5]

    nh = nl = na = 0
    for i in range(WARMUP, n - 1):
        if math.isnan(atr_l[i]):
            continue
        while nh < len(hi_idx_l) and hi_idx_l[nh] + 3 <= i:
            nh += 1
        while nl < len(lo_idx_l) and lo_idx_l[nl] + 3 <= i:
            nl += 1
        while na < len(alt_idx_l) and alt_idx_l[na] + 3 <= i:
            na += 1
        if nh < 2 or nl < 1:
            continue
        a = atr_l[i]

        # ---- double top / bottom (breadth)
        j1, p1 = hi_idx_l[nh - 2], hi_px_l[nh - 2]
        j2, p2 = hi_idx_l[nh - 1], hi_px_l[nh - 1]
        neck_n, neck_ext = neck_lo(j1, j2, nl)
        if neck_n and abs(p1 - p2) <= 0.25 * a \
                and ("dt", j2) not in fired \
                and cl[i] < neck_ext <= cl[i - 1]:
            fired.add(("dt", j2)); add("double_top", i, -1, max(p1, p2))
        if nl >= 2:
            j1, p1 = lo_idx_l[nl - 2], lo_px_l[nl - 2]
            j2, p2 = lo_idx_l[nl - 1], lo_px_l[nl - 1]
            neck_n, neck_ext = neck_hi(j1, j2, nh)
            if neck_n and abs(p1 - p2) <= 0.25 * a \
                    and ("db", j2) not in fired \
                    and cl[i] > neck_ext >= cl[i - 1]:
                fired.add(("db", j2))
                add("double_bottom", i, 1, min(p1, p2))

        # ---- head & shoulders / inverse (breadth)
        if nh >= 3:
            ja, pa = hi_idx_l[nh - 3], hi_px_l[nh - 3]
            pb = hi_px_l[nh - 2]
            je, pe = hi_idx_l[nh - 1], hi_px_l[nh - 1]
            neck_n, neck_ext = neck_lo(ja, je, nl)
            if neck_n and pb > pa + 0.3 * a and pb > pe + 0.3 * a \
                    and abs(pa - pe) <= 0.6 * a \
                    and ("hs", je) not in fired \
                    and cl[i] < neck_ext <= cl[i - 1]:
                fired.add(("hs", je)); add("head_shoulders", i, -1, pe)
        if nl >= 3:
            ja, pa = lo_idx_l[nl - 3], lo_px_l[nl - 3]
            pb = lo_px_l[nl - 2]
            je, pe = lo_idx_l[nl - 1], lo_px_l[nl - 1]
            neck_n, neck_ext = neck_hi(ja, je, nh)
            if neck_n and pb < pa - 0.3 * a and pb < pe - 0.3 * a \
                    and abs(pa - pe) <= 0.6 * a \
                    and ("ihs", je) not in fired \
                    and cl[i] > neck_ext >= cl[i - 1]:
                fired.add(("ihs", je))
                add("inv_head_shoulders", i, 1, pe)

        # ---- triple top / bottom (sheet)
        if nh >= 3:
            j1, p1 = hi_idx_l[nh - 3], hi_px_l[nh - 3]
            p2 = hi_px_l[nh - 2]
            j3, p3 = hi_idx_l[nh - 1], hi_px_l[nh - 1]
            neck_n, neck_ext = neck_lo(j1, j3, nl)
            if neck_n and max(p1, p2, p3) - min(p1, p2, p3) \
                    <= 0.35 * a and j3 - j1 >= 12 \
                    and ("tt", j3) not in fired \
                    and cl[i] < neck_ext <= cl[i - 1]:
                fired.add(("tt", j3))
                add("triple_top", i, -1, max(p1, p2, p3))
        if nl >= 3:
            j1, p1 = lo_idx_l[nl - 3], lo_px_l[nl - 3]
            p2 = lo_px_l[nl - 2]
            j3, p3 = lo_idx_l[nl - 1], lo_px_l[nl - 1]
            neck_n, neck_ext = neck_hi(j1, j3, nh)
            if neck_n and max(p1, p2, p3) - min(p1, p2, p3) \
                    <= 0.35 * a and j3 - j1 >= 12 \
                    and ("tb", j3) not in fired \
                    and cl[i] > neck_ext >= cl[i - 1]:
                fired.add(("tb", j3))
                add("triple_bottom", i, 1, min(p1, p2, p3))

        # ---- triangles / wedges / channel (breadth)
        if nh >= 2 and nl >= 2:
            ha, pha = hi_idx_l[nh - 2], hi_px_l[nh - 2]
            hb, phb = hi_idx_l[nh - 1], hi_px_l[nh - 1]
            la, pla = lo_idx_l[nl - 2], lo_px_l[nl - 2]
            lb, plb = lo_idx_l[nl - 1], lo_px_l[nl - 1]
            if hb > ha and lb > la and i - max(hb, lb) <= 30:
                up_line = _line(ha, pha, hb, phb, i)
                dn_line = _line(la, pla, lb, plb, i)
                slope_h = (phb - pha) / max(hb - ha, 1)
                slope_l = (plb - pla) / max(lb - la, 1)
                width = up_line - dn_line
                if 0.5 * a < width < 6 * a:
                    converging = slope_h < slope_l
                    if converging and cl[i] > up_line >= cl[i - 1] \
                            and ("tri_u", hb, lb) not in fired:
                        fired.add(("tri_u", hb, lb))
                        name = "wedge_break_up" if slope_h < 0 \
                            and slope_l < 0 else "triangle_break_up"
                        add(name, i, 1, dn_line)
                    if converging and cl[i] < dn_line <= cl[i - 1] \
                            and ("tri_d", hb, lb) not in fired:
                        fired.add(("tri_d", hb, lb))
                        name = "wedge_break_dn" if slope_h > 0 \
                            and slope_l > 0 else "triangle_break_dn"
                        add(name, i, -1, up_line)
                    if not converging and abs(slope_h - slope_l) \
                            < 0.02 * a and cl[i] > up_line >= cl[i - 1] \
                            and ("ch_u", hb, lb) not in fired:
                        fired.add(("ch_u", hb, lb))
                        add("channel_break_up", i, 1, dn_line)
                    if not converging and abs(slope_h - slope_l) \
                            < 0.02 * a and cl[i] < dn_line <= cl[i - 1] \
                            and ("ch_d", hb, lb) not in fired:
                        fired.add(("ch_d", hb, lb))
                        add("channel_break_dn", i, -1, up_line)

        # ---- flag (breadth)
        for d in (1, -1):
            for cons in (6, 10):
                a0 = i - cons
                if a0 < 12:
                    continue
                leg = d * (cl[a0] - cl[a0 - 10])
                if leg < 2.5 * a:
                    continue
                seg_h_max = roll_h_max[cons][i]
                seg_lo_min = roll_lo_min[cons][i]
                rng = seg_h_max - seg_lo_min
                if rng <= 1.2 * a:
                    edge = seg_h_max if d > 0 else seg_lo_min
                    brk = cl[i] > edge if d > 0 else cl[i] < edge
                    key = ("flag", d, a0)
                    if brk and key not in fired:
                        fired.add(key)
                        stop = seg_lo_min if d > 0 else seg_h_max
                        add("flag", i, d, stop)
                    break

        # ---- rounding bottom (sheet)
        if rb_coef_l[i] > 0 and rb_ss_l[i] >= 0.55 \
                and 16 <= rb_bot_l[i] <= 32 \
                and 1.5 * a <= rb_depth_l[i] <= 6 * a \
                and ("rb", i // 12) not in fired \
                and cl[i] > rb_rim_l[i] >= cl[i - 1]:
            fired.add(("rb", i // 12))
            add("rounding_bottom", i, 1, c[i - 48:i].min())

        # ---- bump and run (sheet)
        if nl >= 3:
            j1, p1 = lo_idx_l[nl - 3], lo_px_l[nl - 3]
            j3, p3 = lo_idx_l[nl - 1], lo_px_l[nl - 1]
            if j3 - j1 >= 24 and p3 > p1 + 0.5 * a and i > j3:
                line_i = _line(j1, p1, j3, p3, i)
                bump = bump_extreme(_bump_dn, h, j3, i, True)
                if bump > _line(j1, p1, j3, p3, j3) + 2.0 * a \
                        and ("bar_d", j3) not in fired \
                        and cl[i] < line_i <= cl[i - 1]:
                    fired.add(("bar_d", j3))
                    add("bump_run_dn", i, -1, bump)
        if nh >= 3:
            j1, p1 = hi_idx_l[nh - 3], hi_px_l[nh - 3]
            j3, p3 = hi_idx_l[nh - 1], hi_px_l[nh - 1]
            if j3 - j1 >= 24 and p3 < p1 - 0.5 * a and i > j3:
                line_i = _line(j1, p1, j3, p3, i)
                bump = bump_extreme(_bump_up, lo, j3, i, False)
                if bump < _line(j1, p1, j3, p3, j3) - 2.0 * a \
                        and ("bar_u", j3) not in fired \
                        and cl[i] > line_i >= cl[i - 1]:
                    fired.add(("bar_u", j3))
                    add("bump_run_up", i, 1, bump)

        # ---- diamond (sheet)
        if nh >= 3 and nl >= 3:
            width0 = hi_px_l[nh - 3] - lo_px_l[nl - 3]
            width1 = hi_px_l[nh - 2] - lo_px_l[nl - 2]
            width2 = hi_px_l[nh - 1] - lo_px_l[nl - 1]
            if width1 > width0 + 0.3 * a \
                    and width2 < width1 - 0.3 * a \
                    and i - max(hi_idx_l[nh - 1],
                                lo_idx_l[nl - 1]) <= 20:
                up = _line(hi_idx_l[nh - 2], hi_px_l[nh - 2],
                           hi_idx_l[nh - 1], hi_px_l[nh - 1], i)
                dn = _line(lo_idx_l[nl - 2], lo_px_l[nl - 2],
                           lo_idx_l[nl - 1], lo_px_l[nl - 1], i)
                if up > dn and cl[i] > up >= cl[i - 1] \
                        and ("dia_u", hi_idx_l[nh - 1]) not in fired:
                    fired.add(("dia_u", hi_idx_l[nh - 1]))
                    add("diamond_up", i, 1, dn)
                if up > dn and cl[i] < dn <= cl[i - 1] \
                        and ("dia_d", lo_idx_l[nl - 1]) not in fired:
                    fired.add(("dia_d", lo_idx_l[nl - 1]))
                    add("diamond_dn", i, -1, up)

        # ---- pennant (sheet)
        for d in (1, -1):
            for cons in (6, 10, 14):
                a0 = i - cons
                if a0 < 12:
                    continue
                leg = d * (cl[a0] - cl[a0 - 10])
                if leg < 2.5 * a:
                    continue
                half = cons // 2
                w1 = roll_h_max[half][a0 + half] \
                    - roll_lo_min[half][a0 + half]
                half_h_max = roll_h_max[half][i]
                half_lo_min = roll_lo_min[half][i]
                w2 = half_h_max - half_lo_min
                seg_h_max = roll_h_max[cons][i]
                seg_lo_min = roll_lo_min[cons][i]
                if not (w2 < 0.75 * w1 and w1 <= 1.6 * a):
                    continue
                edge = half_h_max if d > 0 else half_lo_min
                brk = cl[i] > edge if d > 0 else cl[i] < edge
                key = ("pen", d, a0)
                if brk and key not in fired:
                    fired.add(key)
                    stop = seg_lo_min if d > 0 else seg_h_max
                    add("pennant", i, d, stop)
                break

        # ---- rectangle (sheet)
        top, bot = rect_top_l[i], rect_bot_l[i]
        if not math.isnan(top):
            height = top - bot
            if 1.0 * a <= height <= 4.0 * a:
                touches_top = int(rect_touch_top_l[i])
                touches_bot = int(rect_touch_bot_l[i])
                mid = (top + bot) / 2
                if touches_top >= 3 and touches_bot >= 3 \
                        and ("rect_u", i // 16) not in fired \
                        and cl[i] > top >= cl[i - 1]:
                    fired.add(("rect_u", i // 16))
                    add("rectangle_up", i, 1, mid)
                if touches_top >= 3 and touches_bot >= 3 \
                        and ("rect_d", i // 16) not in fired \
                        and cl[i] < bot <= cl[i - 1]:
                    fired.add(("rect_d", i // 16))
                    add("rectangle_dn", i, -1, mid)

        # ---- harmonics (sheet)
        if na >= 4:
            px, kx = alt_px_l[na - 4], alt_k_l[na - 4]
            pa, pb = alt_px_l[na - 3], alt_px_l[na - 2]
            jc, pc = alt_idx_l[na - 1], alt_px_l[na - 1]
            xa = abs(pa - px); ab = abs(pb - pa); bc = abs(pc - pb)
            if xa > 1.5 * a and ab > 0.3 * a and bc > 0.3 * a \
                    and jc + 3 <= i <= jc + 60:
                d_dir = 1 if kx < 0 else -1
                cands = {
                    "gartley": pa - d_dir * 0.786 * xa,
                    "butterfly": pa - d_dir * 1.272 * xa,
                    "abcd": pc - d_dir * ab,
                }
                b_ratio = ab / xa
                # Segment extremes + confirmation candle are
                # the same read for all 3 families x 2
                # tolerances; the old form re-reduced
                # lo/h/cl[jc:i+1] and re-copied all four arrays
                # inside _pattern_arrays up to 6x per bar.
                seg_lo_min, seg_h_max, seg_c_min, seg_c_max = \
                    harm_extremes(jc, i)
                pat = None
                pat_read = False
                for fam, d_price in cands.items():
                    for tol_name, tol in (("strict", 0.05),
                                          ("loose", 0.12)):
                        if fam == "gartley" \
                                and abs(b_ratio - 0.618) > tol:
                            continue
                        if fam == "butterfly" \
                                and abs(b_ratio - 0.786) > tol:
                            continue
                        if fam == "abcd" and not (
                                0.382 - tol <= bc / ab <= 0.886 + tol):
                            continue
                        zone = tol * xa + 0.15 * a
                        reached = seg_lo_min <= d_price + zone \
                            if d_dir > 0 else \
                            seg_h_max >= d_price - zone
                        if not reached:
                            continue
                        extreme = d_price - d_dir * 0.5 * a
                        if d_dir > 0 and seg_c_min < extreme:
                            continue
                        if d_dir < 0 and seg_c_max > extreme:
                            continue
                        key = (fam, tol_name, jc)
                        if key in fired:
                            continue
                        if not pat_read:
                            # _pattern_arrays reads only bars
                            # k-2..k; the 4-bar window with
                            # k=3 is the exact same read, and
                            # its _float_array validation no
                            # longer copies all four full
                            # arrays per candidate bar.
                            pat = _pattern_arrays(
                                o[i - 3:i + 1], h[i - 3:i + 1],
                                lo[i - 3:i + 1], c[i - 3:i + 1],
                                3, d_dir)
                            pat_read = True
                        if pat in ("engulfing", "pin", "star",
                                   "doji_reject", "tweezer"):
                            fired.add(key)
                            stop = d_price - d_dir * 0.5 * a
                            add(f"{fam}_{tol_name}", i, d_dir, stop)
    return out


# ------------------------------------------------- registration shape
#: Measured earners per TF (2026-12-12 MTF lane, real export,
#: bar: exp >= +0.08R, both halves positive, PF >= 1.15;
#: thin = n < 25, caveat in record).  (name, tf) -> variant.
EARNERS_MTF = {
    ("pennant", "M5"): "pennant",                    # +0.133 n=152
    ("triple_top", "M5"): "triple_top",              # +0.202 n=39
    ("bump_run_dn", "M5"): "bump_run_dn_bias",       # +0.106 n=79
    ("triangle_break_dn", "M5"): "triangle_break_dn_bias",
    #                                                  +0.084 n=296
    ("double_top", "M15"): "double_top_bias",        # +0.380 n=45
    ("abcd_strict", "M15"): "abcd_strict_bias",      # +0.246 n=60
    ("triangle_break_dn", "M15"): "triangle_break_dn",
    #                                                  +0.109 n=203
    ("bump_run_dn", "M15"): "bump_run_dn",           # +0.130 n=86
    ("diamond_dn", "M15"): "diamond_dn_bias",        # +0.081 n=89
    ("rectangle_dn", "H1"): "rectangle_dn_bias",     # +0.610 n=30
    ("diamond_dn", "H1"): "diamond_dn",              # +0.228 n=51
    ("abcd_loose", "H1"): "abcd_loose_bias",         # +0.379 n=18 thin
    ("triangle_break_dn", "H1"): "triangle_break_dn",
    #                                                  +0.146 n=53
    ("rectangle_dn", "H4"): "rectangle_dn",          # +0.392 n=15 thin
}


def earner_triggers_mtf(name, tf, df, bias_df):
    """Desk-ready Trigger pairs for a measured (pattern, TF) earner.

    Exact measured pipeline (pattern_trades_mtf variant), 1.5R
    target geometry as measured.  Registration is one Playbook
    subclass + registry line per (pattern x TF) shape."""
    from goldenswing.playbooks.owner_method import Trigger
    variant = EARNERS_MTF.get((name, tf)) \
        if type(name) is str and type(tf) is str else None
    if variant is None:
        return []  # unknown earner vocabulary: named refusal
    # pattern_trades_mtf validates both frames whole before
    # any cache lookup; re-validating here was a second full
    # sound scan per earner per bar.  Empty trades (junk or
    # simply no setup) return before df is read again, so a
    # junk frame still refuses instead of raising on close.
    trades = pattern_trades_mtf(df, tf, bias_df).get(variant, [])
    if not trades:
        return []
    close = df["close"].to_numpy(float)
    pairs = []
    for i, d, stop, _tag in trades:
        if _exact_dir(d) == 0 or isinstance(i, bool) \
                or not isinstance(i, int) \
                or not 0 <= i < len(close) \
                or _finite_pos(stop) is None \
                or _finite_pos(close[i]) is None:
            continue
        entry = float(close[i])
        risk = (entry - stop) * d
        if risk <= 0:
            continue
        pairs.append((Trigger(f"{name}_{tf.lower()}", int(i), int(d),
                              entry, float(stop),
                              entry + d * 1.5 * risk),
                      {"trigger": name, "tf": tf, "variant": variant}))
    return pairs
