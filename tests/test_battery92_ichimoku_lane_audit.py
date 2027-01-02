"""Battery92: ichimoku() mid() was a per-bar Python loop slicing
numpy windows (batch13 backtest stuck >60min, stack in mid/_amax).
The rolling replacement must be bit-identical to the naive loop,
NaN edges included, and fast on large frames."""
import time

import numpy as np
import pandas as pd

from goldenswing.playbooks.strategy_breadth import ichimoku


def _frame(close, spread=0.5):
    c = np.asarray(close, dtype=float)
    return pd.DataFrame({
        "open": c, "high": c + spread, "low": c - spread,
        "close": c})


def _naive(df, tenkan=9, kijun=26, senkou_b=52, disp=26):
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    n = len(df)

    def mid(period):
        out = np.full(n, np.nan)
        for i in range(period - 1, n):
            out[i] = (h[i - period + 1:i + 1].max()
                      + lo[i - period + 1:i + 1].min()) / 2
        return out

    tk, kj = mid(tenkan), mid(kijun)
    span_a_raw = (tk + kj) / 2
    span_b_raw = mid(senkou_b)
    span_a = np.full(n, np.nan)
    span_b = np.full(n, np.nan)
    span_a[disp:] = span_a_raw[:-disp]
    span_b[disp:] = span_b_raw[:-disp]
    cloud_top = np.fmax(span_a, span_b)
    cloud_bot = np.fmin(span_a, span_b)
    twist = np.zeros(n, dtype=int)
    diff = span_a_raw - span_b_raw
    twist[1:] = ((diff[1:] > 0) & (diff[:-1] <= 0)).astype(int) \
        - ((diff[1:] < 0) & (diff[:-1] >= 0)).astype(int)
    score = np.zeros(n, dtype=int)
    score += np.where(c > cloud_top, 1, np.where(c < cloud_bot, -1, 0))
    score += np.where(tk > kj, 1, np.where(tk < kj, -1, 0))
    chikou = np.full(n, np.nan)
    chikou[disp:] = c[:-disp]
    score += np.where(c > chikou, 1, np.where(c < chikou, -1, 0))
    score[np.isnan(cloud_top)] = 0
    return {"tenkan": tk, "kijun": kj, "span_a": span_a,
            "span_b": span_b, "cloud_top": cloud_top,
            "cloud_bot": cloud_bot, "twist": twist, "score": score}


def _assert_identical(df, **kw):
    got = ichimoku(df, **kw)
    want = _naive(df, **kw)
    assert got.keys() == want.keys()
    for key in want:
        # Exact equality, NaNs in identical positions.
        np.testing.assert_array_equal(got[key], want[key],
                                      err_msg=key)


def test_ichimoku_identical_to_naive_default_periods():
    rng = np.random.default_rng(92)
    close = 2000 + np.cumsum(rng.normal(0, 1, 180))
    _assert_identical(_frame(close))


def test_ichimoku_identical_custom_and_edge_periods():
    rng = np.random.default_rng(7)
    close = 2000 + np.cumsum(rng.normal(0, 1, 90))
    _assert_identical(_frame(close), tenkan=3, kijun=5,
                      senkou_b=8, disp=4)
    _assert_identical(_frame(close), tenkan=1, kijun=1,
                      senkou_b=1, disp=1)
    # senkou_b longer than the frame: span_b/cloud all NaN, score 0.
    _assert_identical(_frame(close[:30]))
    # Flat prices: every tie edge (twist/score comparisons) at once.
    _assert_identical(_frame(np.full(120, 2000.0)))
    # Monotone ramp both ways.
    _assert_identical(_frame(np.linspace(1900, 2100, 150)))
    _assert_identical(_frame(np.linspace(2100, 1900, 150)))


def test_ichimoku_large_frame_bounded_time():
    n = 200_000
    rng = np.random.default_rng(13)
    close = 2000 + np.cumsum(rng.normal(0, 1, n))
    df = _frame(close, spread=0.7)
    start = time.perf_counter()
    got = ichimoku(df)
    elapsed = time.perf_counter() - start
    # Per-bar loop took ~15s here; rolling must be far inside this.
    assert elapsed < 2.0, f"ichimoku({n}) took {elapsed:.2f}s"
    # NaN edges unchanged at scale.
    assert np.isnan(got["tenkan"]).sum() == 8
    assert np.isnan(got["kijun"]).sum() == 25
    assert np.isnan(got["span_a"]).sum() == 51
    assert np.isnan(got["span_b"]).sum() == 77
    # Spot-check exact window values against direct slices.
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    for i in (8, 25, 51, 1000, n - 1):
        assert got["tenkan"][i] == (
            h[i - 8:i + 1].max() + lo[i - 8:i + 1].min()) / 2
    for i in (25, 51, 1000, n - 1):
        assert got["kijun"][i] == (
            h[i - 25:i + 1].max() + lo[i - 25:i + 1].min()) / 2
