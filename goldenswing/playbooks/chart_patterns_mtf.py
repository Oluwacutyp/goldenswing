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
    if type(tf) is not str or tf not in BIAS_TF \
            or not _frame_ok(df, tf) \
            or not _frame_ok(bias_df, BIAS_TF[tf]):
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
    end = (bias_df["time"]
           + pd.Timedelta(minutes=DUR[BIAS_TF[tf]])).to_numpy()
    q = (df["time"] + pd.Timedelta(minutes=DUR[tf])).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.full(len(df), np.nan)
    age = (pd.DatetimeIndex(q).asi8
           - pd.DatetimeIndex(end).asi8[np.maximum(idx, 0)]) / 60e9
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


def pattern_trades_mtf(df, tf, bias_df):
    """All pattern families on one TF. dict variant -> trades.

    Trades are (bar, dir, stop, tag) on df bars; ``_bias``
    variants are the bias-agreeing subsets (pre-declared)."""
    if type(tf) is not str or tf not in PATTERN_TFS \
            or not _frame_ok(df, tf) \
            or not _frame_ok(bias_df, BIAS_TF[tf]):
        return {}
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
    bias = bias_series(df, tf, bias_df)
    rb_coef, rb_ss, rb_bot, rb_rim, rb_depth = _rounding_arrays(c, h)
    rect_top, rect_bot = _rectangle_arrays(h, lo)
    out = {}
    fired = set()

    _seen_add = set()

    def add(name, i, d, stop):
        if i < WARMUP or _exact_dir(d) == 0 \
                or not np.isfinite(atr[i]) or atr[i] <= 0 \
                or _finite_pos(stop) is None \
                or _finite_pos(c[i]) is None:
            return
        risk = (c[i] - stop) * d
        if risk < 0.3 * atr[i] or risk > MAX_RISK_ATR * atr[i]:
            return
        key = (name, i, d, float(stop))
        if key in _seen_add:
            return
        _seen_add.add(key)
        out.setdefault(name, []).append((i, d, float(stop), name))
        if bias[i] == d:
            out.setdefault(name + "_bias", []).append(
                (i, d, float(stop), name))

    nh = nl = na = 0
    for i in range(WARMUP, n - 1):
        if np.isnan(atr[i]):
            continue
        while nh < len(hi_idx) and hi_idx[nh] + 3 <= i:
            nh += 1
        while nl < len(lo_idx) and lo_idx[nl] + 3 <= i:
            nl += 1
        while na < len(alt_idx) and alt_idx[na] + 3 <= i:
            na += 1
        if nh < 2 or nl < 1:
            continue
        a = atr[i]

        def necks_lo(j1, j3, nl=nl):
            s = np.searchsorted(lo_idx, j1, side="right")
            e = np.searchsorted(lo_idx, j3, side="left")
            return lo_px[s:min(e, nl)]

        def necks_hi(j1, j3, nh=nh):
            s = np.searchsorted(hi_idx, j1, side="right")
            e = np.searchsorted(hi_idx, j3, side="left")
            return hi_px[s:min(e, nh)]

        # ---- double top / bottom (breadth)
        j1, p1 = hi_idx[nh - 2], hi_px[nh - 2]
        j2, p2 = hi_idx[nh - 1], hi_px[nh - 1]
        neck = necks_lo(j1, j2)
        if len(neck) and abs(p1 - p2) <= 0.25 * a \
                and ("dt", j2) not in fired \
                and c[i] < neck.min() <= c[i - 1]:
            fired.add(("dt", j2)); add("double_top", i, -1, max(p1, p2))
        if nl >= 2:
            j1, p1 = lo_idx[nl - 2], lo_px[nl - 2]
            j2, p2 = lo_idx[nl - 1], lo_px[nl - 1]
            neck = necks_hi(j1, j2)
            if len(neck) and abs(p1 - p2) <= 0.25 * a \
                    and ("db", j2) not in fired \
                    and c[i] > neck.max() >= c[i - 1]:
                fired.add(("db", j2))
                add("double_bottom", i, 1, min(p1, p2))

        # ---- head & shoulders / inverse (breadth)
        if nh >= 3:
            ja, pa = hi_idx[nh - 3], hi_px[nh - 3]
            pb = hi_px[nh - 2]
            je, pe = hi_idx[nh - 1], hi_px[nh - 1]
            neck = necks_lo(ja, je)
            if len(neck) and pb > pa + 0.3 * a and pb > pe + 0.3 * a \
                    and abs(pa - pe) <= 0.6 * a \
                    and ("hs", je) not in fired \
                    and c[i] < neck.min() <= c[i - 1]:
                fired.add(("hs", je)); add("head_shoulders", i, -1, pe)
        if nl >= 3:
            ja, pa = lo_idx[nl - 3], lo_px[nl - 3]
            pb = lo_px[nl - 2]
            je, pe = lo_idx[nl - 1], lo_px[nl - 1]
            neck = necks_hi(ja, je)
            if len(neck) and pb < pa - 0.3 * a and pb < pe - 0.3 * a \
                    and abs(pa - pe) <= 0.6 * a \
                    and ("ihs", je) not in fired \
                    and c[i] > neck.max() >= c[i - 1]:
                fired.add(("ihs", je))
                add("inv_head_shoulders", i, 1, pe)

        # ---- triple top / bottom (sheet)
        if nh >= 3:
            j1, p1 = hi_idx[nh - 3], hi_px[nh - 3]
            p2 = hi_px[nh - 2]
            j3, p3 = hi_idx[nh - 1], hi_px[nh - 1]
            neck = necks_lo(j1, j3)
            if len(neck) and max(p1, p2, p3) - min(p1, p2, p3) \
                    <= 0.35 * a and j3 - j1 >= 12 \
                    and ("tt", j3) not in fired \
                    and c[i] < neck.min() <= c[i - 1]:
                fired.add(("tt", j3))
                add("triple_top", i, -1, max(p1, p2, p3))
        if nl >= 3:
            j1, p1 = lo_idx[nl - 3], lo_px[nl - 3]
            p2 = lo_px[nl - 2]
            j3, p3 = lo_idx[nl - 1], lo_px[nl - 1]
            neck = necks_hi(j1, j3)
            if len(neck) and max(p1, p2, p3) - min(p1, p2, p3) \
                    <= 0.35 * a and j3 - j1 >= 12 \
                    and ("tb", j3) not in fired \
                    and c[i] > neck.max() >= c[i - 1]:
                fired.add(("tb", j3))
                add("triple_bottom", i, 1, min(p1, p2, p3))

        # ---- triangles / wedges / channel (breadth)
        if nh >= 2 and nl >= 2:
            ha, pha = hi_idx[nh - 2], hi_px[nh - 2]
            hb, phb = hi_idx[nh - 1], hi_px[nh - 1]
            la, pla = lo_idx[nl - 2], lo_px[nl - 2]
            lb, plb = lo_idx[nl - 1], lo_px[nl - 1]
            if hb > ha and lb > la and i - max(hb, lb) <= 30:
                up_line = _line(ha, pha, hb, phb, i)
                dn_line = _line(la, pla, lb, plb, i)
                slope_h = (phb - pha) / max(hb - ha, 1)
                slope_l = (plb - pla) / max(lb - la, 1)
                width = up_line - dn_line
                if 0.5 * a < width < 6 * a:
                    converging = slope_h < slope_l
                    if converging and c[i] > up_line >= c[i - 1] \
                            and ("tri_u", hb, lb) not in fired:
                        fired.add(("tri_u", hb, lb))
                        name = "wedge_break_up" if slope_h < 0 \
                            and slope_l < 0 else "triangle_break_up"
                        add(name, i, 1, dn_line)
                    if converging and c[i] < dn_line <= c[i - 1] \
                            and ("tri_d", hb, lb) not in fired:
                        fired.add(("tri_d", hb, lb))
                        name = "wedge_break_dn" if slope_h > 0 \
                            and slope_l > 0 else "triangle_break_dn"
                        add(name, i, -1, up_line)
                    if not converging and abs(slope_h - slope_l) \
                            < 0.02 * a and c[i] > up_line >= c[i - 1] \
                            and ("ch_u", hb, lb) not in fired:
                        fired.add(("ch_u", hb, lb))
                        add("channel_break_up", i, 1, dn_line)
                    if not converging and abs(slope_h - slope_l) \
                            < 0.02 * a and c[i] < dn_line <= c[i - 1] \
                            and ("ch_d", hb, lb) not in fired:
                        fired.add(("ch_d", hb, lb))
                        add("channel_break_dn", i, -1, up_line)

        # ---- flag (breadth)
        for d in (1, -1):
            for cons in (6, 10):
                a0 = i - cons
                if a0 < 12:
                    continue
                leg = d * (c[a0] - c[a0 - 10])
                rng = h[a0:i].max() - lo[a0:i].min()
                if leg >= 2.5 * a and rng <= 1.2 * a:
                    edge = h[a0:i].max() if d > 0 else lo[a0:i].min()
                    brk = c[i] > edge if d > 0 else c[i] < edge
                    key = ("flag", d, a0)
                    if brk and key not in fired:
                        fired.add(key)
                        stop = lo[a0:i].min() if d > 0 \
                            else h[a0:i].max()
                        add("flag", i, d, stop)
                    break

        # ---- rounding bottom (sheet)
        if rb_coef[i] > 0 and rb_ss[i] >= 0.55 \
                and 16 <= rb_bot[i] <= 32 \
                and 1.5 * a <= rb_depth[i] <= 6 * a \
                and ("rb", i // 12) not in fired \
                and c[i] > rb_rim[i] >= c[i - 1]:
            fired.add(("rb", i // 12))
            add("rounding_bottom", i, 1, c[i - 48:i].min())

        # ---- bump and run (sheet)
        if nl >= 3:
            j1, p1 = lo_idx[nl - 3], lo_px[nl - 3]
            j3, p3 = lo_idx[nl - 1], lo_px[nl - 1]
            if j3 - j1 >= 24 and p3 > p1 + 0.5 * a and i > j3:
                line_i = _line(j1, p1, j3, p3, i)
                bump = h[j3:i].max()
                if bump > _line(j1, p1, j3, p3, j3) + 2.0 * a \
                        and ("bar_d", j3) not in fired \
                        and c[i] < line_i <= c[i - 1]:
                    fired.add(("bar_d", j3))
                    add("bump_run_dn", i, -1, bump)
        if nh >= 3:
            j1, p1 = hi_idx[nh - 3], hi_px[nh - 3]
            j3, p3 = hi_idx[nh - 1], hi_px[nh - 1]
            if j3 - j1 >= 24 and p3 < p1 - 0.5 * a and i > j3:
                line_i = _line(j1, p1, j3, p3, i)
                bump = lo[j3:i].min()
                if bump < _line(j1, p1, j3, p3, j3) - 2.0 * a \
                        and ("bar_u", j3) not in fired \
                        and c[i] > line_i >= c[i - 1]:
                    fired.add(("bar_u", j3))
                    add("bump_run_up", i, 1, bump)

        # ---- diamond (sheet)
        if nh >= 3 and nl >= 3:
            hs = list(zip(hi_idx[nh - 3:nh], hi_px[nh - 3:nh]))
            ls = list(zip(lo_idx[nl - 3:nl], lo_px[nl - 3:nl]))
            widths = [hs[t][1] - ls[t][1] for t in range(3)]
            if widths[1] > widths[0] + 0.3 * a \
                    and widths[2] < widths[1] - 0.3 * a \
                    and i - max(hs[-1][0], ls[-1][0]) <= 20:
                up = _line(hs[1][0], hs[1][1], hs[2][0], hs[2][1], i)
                dn = _line(ls[1][0], ls[1][1], ls[2][0], ls[2][1], i)
                if up > dn and c[i] > up >= c[i - 1] \
                        and ("dia_u", hs[2][0]) not in fired:
                    fired.add(("dia_u", hs[2][0]))
                    add("diamond_up", i, 1, dn)
                if up > dn and c[i] < dn <= c[i - 1] \
                        and ("dia_d", ls[2][0]) not in fired:
                    fired.add(("dia_d", ls[2][0]))
                    add("diamond_dn", i, -1, up)

        # ---- pennant (sheet)
        for d in (1, -1):
            for cons in (6, 10, 14):
                a0 = i - cons
                if a0 < 12:
                    continue
                leg = d * (c[a0] - c[a0 - 10])
                if leg < 2.5 * a:
                    continue
                half = cons // 2
                w1 = h[a0:a0 + half].max() - lo[a0:a0 + half].min()
                w2 = h[a0 + half:i].max() - lo[a0 + half:i].min()
                if not (w2 < 0.75 * w1 and w1 <= 1.6 * a):
                    continue
                edge = h[a0 + half:i].max() if d > 0 \
                    else lo[a0 + half:i].min()
                brk = c[i] > edge if d > 0 else c[i] < edge
                key = ("pen", d, a0)
                if brk and key not in fired:
                    fired.add(key)
                    stop = lo[a0:i].min() if d > 0 else h[a0:i].max()
                    add("pennant", i, d, stop)
                break

        # ---- rectangle (sheet)
        top, bot = rect_top[i], rect_bot[i]
        if not np.isnan(top):
            height = top - bot
            if 1.0 * a <= height <= 4.0 * a:
                seg_h = h[i - 32:i]; seg_l = lo[i - 32:i]
                touches_top = int((seg_h >= top - 0.25 * a).sum())
                touches_bot = int((seg_l <= bot + 0.25 * a).sum())
                mid = (top + bot) / 2
                if touches_top >= 3 and touches_bot >= 3 \
                        and ("rect_u", i // 16) not in fired \
                        and c[i] > top >= c[i - 1]:
                    fired.add(("rect_u", i // 16))
                    add("rectangle_up", i, 1, mid)
                if touches_top >= 3 and touches_bot >= 3 \
                        and ("rect_d", i // 16) not in fired \
                        and c[i] < bot <= c[i - 1]:
                    fired.add(("rect_d", i // 16))
                    add("rectangle_dn", i, -1, mid)

        # ---- harmonics (sheet)
        if na >= 4:
            px, kx = alt_px[na - 4], alt_k[na - 4]
            pa, pb = alt_px[na - 3], alt_px[na - 2]
            jc, pc = alt_idx[na - 1], alt_px[na - 1]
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
                        reached = lo[jc:i + 1].min() <= d_price + zone \
                            if d_dir > 0 else \
                            h[jc:i + 1].max() >= d_price - zone
                        if not reached:
                            continue
                        extreme = d_price - d_dir * 0.5 * a
                        if d_dir > 0 and (c[jc:i + 1] < extreme).any():
                            continue
                        if d_dir < 0 and (c[jc:i + 1] > extreme).any():
                            continue
                        key = (fam, tol_name, jc)
                        if key in fired:
                            continue
                        pat = _pattern_arrays(o, h, lo, c, i, d_dir)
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
    if not _frame_ok(df, tf) or not _frame_ok(bias_df,
                                              BIAS_TF[tf]):
        return []
    trades = pattern_trades_mtf(df, tf, bias_df).get(variant, [])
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
