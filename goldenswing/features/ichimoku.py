"""Ichimoku Kinko Hyo, computed causally.

Tenkan (9) and Kijun (26) are rolling midpoints of the highest high /
lowest low.  Senkou Span A/B are *plotted* 26 bars ahead on a chart,
which means the cloud a trader reads AT bar ``t`` was computed from
data at ``t - 26`` — that is exactly what we store: ``cloud_top`` /
``cloud_bottom`` at ``t`` are the span values derived from bars
``<= t - 26``.  No future data is ever touched.

States: price above / inside / below the known cloud, TK crosses
(Tenkan crossing Kijun), cloud twists (span A crossing span B in the
known series), and Chikou position (current close vs the candle 26
bars ago, the standard Chikou reading).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..reader.session_timeframes import trading_day_close_ns, trading_day_keys
from .common import bar_duration, cleaned_frame, ohlcv_arrays, rolling_max, rolling_min
from .config import FeatureConfig
from .state import IchimokuState


def _avg2(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """(a + b) / 2 without overflow: finite 1e308-scale inputs sum
    to inf, fabricating an infinite midpoint/cloud.  The halved
    form only replaces overflowed entries, so ordinary values are
    byte-identical."""
    with np.errstate(over="ignore", invalid="ignore"):
        mid = 0.5 * (a + b)
        over = np.isinf(mid) & np.isfinite(a) & np.isfinite(b)
        if over.any():
            mid = np.where(over, 0.5 * a + 0.5 * b, mid)
    return mid


def _midpoint(high: np.ndarray, low: np.ndarray, period: int) -> np.ndarray:
    return _avg2(rolling_max(high, period), rolling_min(low, period))


def _d1_cloud_loop(df: pd.DataFrame, cfg: FeatureConfig,
                   _cleaned_fn=None):
    """The DAILY cloud mapped causally onto the H1 bars (Phase 4).

    Daily bars are resampled from the H1 frame; a daily bar's *known*
    cloud uses the raw spans ``displacement`` daily bars back (same
    convention as the H1 cloud), and it only becomes visible once
    that daily bar has COMPLETED — an H1 bar uses the last daily bar
    whose end is <= its own end (mirrors features/mtf.py).  Returns
    (d1_position per H1 bar, d1_cloud_bullish per H1 bar), where the
    position compares the H1 close to the mapped daily cloud.
    """
    idx = df.index
    if not isinstance(idx, pd.DatetimeIndex):
        idx = pd.to_datetime(idx, utc=True)
    d = _cleaned_fn().copy(deep=False) \
        if _cleaned_fn is not None else cleaned_frame(df)
    d.index = idx
    # Trading-day bars (18:00 ET reopen), not UTC calendar days:
    # UTC resample split every session into two fragment candles.
    sub = d.groupby(trading_day_keys(idx)).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}
    ).dropna(subset=["open", "high", "low", "close"])
    n = len(df)
    if len(sub) == 0:
        return ["unknown"] * n, [False] * n
    hi = sub["high"].to_numpy(dtype=float)
    lo = sub["low"].to_numpy(dtype=float)
    tenkan = _midpoint(hi, lo, cfg.tenkan_period)
    kijun = _midpoint(hi, lo, cfg.kijun_period)
    span_a = _avg2(tenkan, kijun)
    span_b = _midpoint(hi, lo, cfg.senkou_b_period)
    disp = cfg.displacement
    tops, bots, bulls = [], [], []
    for j in range(len(sub)):
        if j - disp >= cfg.senkou_b_period - 1:
            sa, sb = float(span_a[j - disp]), float(span_b[j - disp])
            tops.append(max(sa, sb))
            bots.append(min(sa, sb))
            bulls.append(sa > sb)
        else:
            tops.append(float("nan"))
            bots.append(float("nan"))
            bulls.append(False)
    known_at = trading_day_close_ns(sub.index)
    # int64-ns keys, same seam as the vector path: known_at is
    # ns ints, so Timestamp keys raise TypeError in searchsorted
    # (day-boundary change broke this loop fallback).
    keys = idx.asi8 + bar_duration(idx).value
    pos_idx = np.searchsorted(known_at, keys, side="right") - 1
    close = ohlcv_arrays(df)["close"]
    positions, bullish = [], []
    for t in range(n):
        p = int(pos_idx[t])
        if p < 0 or not np.isfinite(tops[p]) \
                or not np.isfinite(close[t]):
            positions.append("unknown")
            bullish.append(False)
            continue
        bullish.append(bool(bulls[p]))
        if close[t] > tops[p]:
            positions.append("above")
        elif close[t] < bots[p]:
            positions.append("below")
        else:
            positions.append("inside")
    return positions, bullish


def _compute_loop(df: pd.DataFrame, states, cfg: FeatureConfig,
                  _cleaned_fn=None) -> list[IchimokuState]:
    a = ohlcv_arrays(df)
    high, low, close = a["high"], a["low"], a["close"]
    n = len(df)
    d1_pos, d1_bull = _d1_cloud(df, cfg, _cleaned_fn)
    tenkan = _midpoint(high, low, cfg.tenkan_period)
    kijun = _midpoint(high, low, cfg.kijun_period)
    span_b_raw = _midpoint(high, low, cfg.senkou_b_period)
    span_a_raw = _avg2(tenkan, kijun)
    d = cfg.displacement

    out: list[IchimokuState] = []
    for t in range(n):
        # cloud known at t comes from raw spans at t-d
        if t - d >= cfg.senkou_b_period - 1:
            sa, sb = float(span_a_raw[t - d]), float(span_b_raw[t - d])
            c_top, c_bot = max(sa, sb), min(sa, sb)
            bullish = sa > sb
            if not (np.isfinite(c_top) and np.isfinite(close[t])):
                bullish, pos = False, "unknown"
            elif close[t] > c_top:
                pos = "above"
            elif close[t] < c_bot:
                pos = "below"
            else:
                pos = "inside"
        else:
            sa = sb = c_top = c_bot = float("nan")
            bullish, pos = False, "unknown"

        tk = 0
        if t >= 1 and np.isfinite(tenkan[t]) and np.isfinite(tenkan[t - 1]) \
                and np.isfinite(kijun[t]) and np.isfinite(kijun[t - 1]):
            if tenkan[t - 1] <= kijun[t - 1] and tenkan[t] > kijun[t]:
                tk = 1
            elif tenkan[t - 1] >= kijun[t - 1] and tenkan[t] < kijun[t]:
                tk = -1

        twist = 0
        if t - d - 1 >= cfg.senkou_b_period - 1:
            prev_diff = float(span_a_raw[t - d - 1] - span_b_raw[t - d - 1])
            diff = sa - sb
            if not (np.isfinite(prev_diff) and np.isfinite(diff)):
                twist = 0
            elif prev_diff <= 0 < diff:
                twist = 1
            elif prev_diff >= 0 > diff:
                twist = -1

        chikou = 0
        if t - d >= 0 and np.isfinite(close[t]) \
                and np.isfinite(high[t - d]) and np.isfinite(low[t - d]):
            if close[t] > high[t - d]:
                chikou = 1
            elif close[t] < low[t - d]:
                chikou = -1

        out.append(IchimokuState(
            tenkan=float(tenkan[t]), kijun=float(kijun[t]),
            cloud_top=c_top, cloud_bottom=c_bot,
            cloud_bullish=bool(bullish), position=pos,
            tk_cross=tk, cloud_twist=twist, chikou=chikou,
            d1_position=d1_pos[t], d1_cloud_bullish=d1_bull[t],
        ))
    return out


_DAY_NS = 86_400_000_000_000
_I64_MAX = 9_223_372_036_854_775_807


def _shifted(values: np.ndarray, src: np.ndarray,
             valid: np.ndarray) -> np.ndarray:
    """values[src] where valid, NaN elsewhere (src clipped)."""
    out = np.full(len(src), np.nan)
    if valid.any():
        out[valid] = values[src[valid]]
    return out


def _d1_cloud(df: pd.DataFrame, cfg: FeatureConfig,
              _cleaned_fn=None):
    """Vectorized _d1_cloud_loop (perf5): identical values —
    the cloud known at daily bar j is the raw spans at
    j - displacement (NaN before senkou_b_period - 1), mapped
    by int64-ns searchsorted (the mtf seam).  Junk displacement
    / period types and near-overflow clocks keep the loop's
    exact behaviour (including its raises)."""
    disp = cfg.displacement
    sbp = cfg.senkou_b_period
    if type(disp) is not int or disp < 0 or type(sbp) is not int:
        return _d1_cloud_loop(df, cfg, _cleaned_fn)
    idx = df.index
    if not isinstance(idx, pd.DatetimeIndex):
        idx = pd.to_datetime(idx, utc=True)
    if len(idx) and int(idx.asi8.max()) > _I64_MAX - _DAY_NS:
        return _d1_cloud_loop(df, cfg, _cleaned_fn)
    d = _cleaned_fn().copy(deep=False) \
        if _cleaned_fn is not None else cleaned_frame(df)
    d.index = idx
    # Trading-day bars (18:00 ET reopen), not UTC calendar days:
    # UTC resample split every session into two fragment candles.
    sub = d.groupby(trading_day_keys(idx)).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}
    ).dropna(subset=["open", "high", "low", "close"])
    n = len(df)
    if len(sub) == 0:
        return ["unknown"] * n, [False] * n
    if len(sub) and int(trading_day_close_ns(sub.index).max()) \
            > _I64_MAX - _DAY_NS:
        return _d1_cloud_loop(df, cfg, _cleaned_fn)
    hi = sub["high"].to_numpy(dtype=float)
    lo = sub["low"].to_numpy(dtype=float)
    tenkan = _midpoint(hi, lo, cfg.tenkan_period)
    kijun = _midpoint(hi, lo, cfg.kijun_period)
    span_a = _avg2(tenkan, kijun)
    span_b = _midpoint(hi, lo, sbp)
    src = np.arange(len(sub)) - disp
    valid = src >= sbp - 1
    sa = _shifted(span_a, src, valid)
    sb = _shifted(span_b, src, valid)
    # max(sa, sb) / min(sa, sb) with Python semantics: a NaN
    # second operand never wins, a NaN first operand sticks.
    tops = np.where(sb > sa, sb, sa)
    bots = np.where(sb < sa, sb, sa)
    bulls = sa > sb
    known_at = trading_day_close_ns(sub.index)
    keys = idx.asi8 + bar_duration(idx).value
    pos_idx = np.searchsorted(known_at, keys, side="right") - 1
    close = ohlcv_arrays(df)["close"]
    clipped = np.clip(pos_idx, 0, len(sub) - 1)
    top_p = tops[clipped]
    bot_p = bots[clipped]
    known = (pos_idx >= 0) & np.isfinite(top_p) & np.isfinite(close)
    positions = np.where(
        known & (close > top_p), "above",
        np.where(known & (close < bot_p), "below",
                 np.where(known, "inside", "unknown")))
    bullish = np.where(known, bulls[clipped], False)
    return positions.tolist(), bullish.tolist()


def compute(df: pd.DataFrame, states, cfg: FeatureConfig,
            _cleaned_fn=None) -> list[IchimokuState]:
    """Vectorized compute (perf5): every per-bar verdict is an
    array mask with the loop's exact NaN semantics (see
    _d1_cloud); junk displacement / period types keep the
    loop.  ``_cleaned_fn`` is the engine's shared cleaned-frame
    supplier (one cleaned_frame per featurize, not one per
    family)."""
    d = cfg.displacement
    sbp = cfg.senkou_b_period
    if type(d) is not int or d < 0 or type(sbp) is not int:
        return _compute_loop(df, states, cfg, _cleaned_fn)
    a = ohlcv_arrays(df)
    high, low, close = a["high"], a["low"], a["close"]
    n = len(df)
    d1_pos, d1_bull = _d1_cloud(df, cfg, _cleaned_fn)
    tenkan = _midpoint(high, low, cfg.tenkan_period)
    kijun = _midpoint(high, low, cfg.kijun_period)
    span_b_raw = _midpoint(high, low, sbp)
    span_a_raw = _avg2(tenkan, kijun)
    if n == 0:
        return []
    src = np.arange(n) - d
    cloud_valid = src >= sbp - 1
    sa = _shifted(span_a_raw, src, cloud_valid)
    sb = _shifted(span_b_raw, src, cloud_valid)
    c_top = np.where(sb > sa, sb, sa)
    c_bot = np.where(sb < sa, sb, sa)
    finite_top = np.isfinite(c_top)
    finite_close = np.isfinite(close)
    known = finite_top & finite_close
    bullish = (sa > sb) & known
    position = np.where(
        known & (close > c_top), "above",
        np.where(known & (close < c_bot), "below",
                 np.where(known, "inside", "unknown")))
    # TK cross vs the previous bar (NaN-padded shift).
    ten_prev = np.concatenate(([np.nan], tenkan[:-1]))
    kij_prev = np.concatenate(([np.nan], kijun[:-1]))
    tk_known = (np.isfinite(tenkan) & np.isfinite(ten_prev)
                & np.isfinite(kijun) & np.isfinite(kij_prev))
    tk = np.where(
        tk_known & (ten_prev <= kij_prev) & (tenkan > kijun), 1,
        np.where(tk_known & (ten_prev >= kij_prev)
                 & (tenkan < kijun), -1, 0))
    # Cloud twist: span diff sign flip in the known series.
    src1 = src - 1
    prev_diff = _shifted(span_a_raw - span_b_raw, src1,
                         src1 >= sbp - 1)
    diff = sa - sb
    twist_known = np.isfinite(prev_diff) & np.isfinite(diff)
    twist = np.where(
        twist_known & (prev_diff <= 0) & (diff > 0), 1,
        np.where(twist_known & (prev_diff >= 0) & (diff < 0),
                 -1, 0))
    # Chikou: close vs the candle d bars ago.
    high_d = _shifted(high, src, src >= 0)
    low_d = _shifted(low, src, src >= 0)
    ch_known = finite_close & np.isfinite(high_d) \
        & np.isfinite(low_d)
    chikou = np.where(
        ch_known & (close > high_d), 1,
        np.where(ch_known & (close < low_d), -1, 0))
    return [IchimokuState(t_, k_, ct, cb, bool(b), pos, int(tk_),
                         int(tw), int(ch), dp, db)
            for t_, k_, ct, cb, b, pos, tk_, tw, ch, dp, db in zip(
                tenkan.tolist(), kijun.tolist(), c_top.tolist(),
                c_bot.tolist(), bullish.tolist(),
                position.tolist(), tk.tolist(), twist.tolist(),
                chikou.tolist(), d1_pos, d1_bull)]
