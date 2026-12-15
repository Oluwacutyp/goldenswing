"""Perf3 lane audit: every optimisation is parity-exact.

Each test pins a vectorised/precomputed path against a
brute-force reference written from the original semantics
(ties, NaN/inf, degenerate shapes included).  The lane's
full parity harness (reader states + featurize + 29
playbook signal reprs on live-sized frames) hashed
identical before/after; these tests keep the individual
seams honest in the battery.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.features.aoc import AOCMember, _zone_of
from goldenswing.features.divergence import fractal_pivots
from goldenswing.live.multitf import find_swings
from goldenswing.live.volume_profile import profile_histogram
from goldenswing.reader import sessions
from goldenswing.reader.indicators import rolling_percentile
from goldenswing.reader.reader import MarketReader


def _frames(rng, n):
    base = np.round(rng.normal(100, 5, n))  # ties on purpose
    high = base + np.abs(rng.normal(0, 1, n))
    low = base - np.abs(rng.normal(0, 1, n))
    return high, low


def test_fractal_pivots_matches_brute_force():
    def brute(high, low, left, right):
        highs, lows = [], []
        for i in range(left, len(high) - right):
            w = slice(i - left, i + right + 1)
            if not (np.all(np.isfinite(high[w]))
                    and np.all(high[w] > 0)
                    and np.all(np.isfinite(low[w]))
                    and np.all(low[w] > 0)):
                continue
            if all(high[i] > high[i - k]
                   for k in range(1, left + 1)) and all(
                    high[i] >= high[i + k]
                    for k in range(1, right + 1)):
                highs.append((i, i + right))
            if all(low[i] < low[i - k]
                   for k in range(1, left + 1)) and all(
                    low[i] <= low[i + k]
                    for k in range(1, right + 1)):
                lows.append((i, i + right))
        return highs, lows

    rng = np.random.default_rng(3)
    for trial in range(120):
        n = int(rng.integers(0, 60))
        high, low = _frames(rng, n)
        if n > 10 and trial % 3 == 0:
            high[5] = np.inf
            low[7] = np.nan
        for left, right in [(3, 2), (0, 0), (0, 3), (4, 0),
                            (1, 1), (5, 5)]:
            assert fractal_pivots(high, low, left, right) == \
                brute(high, low, left, right)


def test_find_swings_matches_brute_force():
    def brute(h, l, n):
        def lev(s, want_high):
            out = []
            for i in range(n, len(s) - n):
                # Reader4 geometry: a corrupt bar (either series
                # non-finite/non-positive, or high < low) is
                # absent on BOTH series — no swing confirms on
                # a window containing one.
                wh = h[i - n:i + n + 1]
                wl = l[i - n:i + n + 1]
                if not (np.all(np.isfinite(wh) & (wh > 0))
                        and np.all(np.isfinite(wl) & (wl > 0))
                        and np.all(wh >= wl)):
                    continue
                if want_high and s[i] > max(s[i - n:i]) \
                        and s[i] > max(s[i + 1:i + n + 1]):
                    out.append((i, float(s[i])))
                if not want_high and s[i] < min(s[i - n:i]) \
                        and s[i] < min(s[i + 1:i + n + 1]):
                    out.append((i, float(s[i])))
            return out
        return lev(h, True), lev(l, False)

    rng = np.random.default_rng(5)
    for trial in range(120):
        n = int(rng.integers(0, 80))
        high, low = _frames(rng, n)
        if n > 10 and trial % 3 == 0:
            high[5] = np.inf
            low[7] = np.nan
            high[9] = -1.0
        for k in (1, 2, 3, 5, 10):
            if n < 2 * k + 1:
                assert find_swings(high, low, k) == ([], [])
            else:
                assert find_swings(high, low, k) == \
                    brute(high, low, k)
    with pytest.raises(ValueError):
        find_swings([1.0, 2.0], [1.0, 2.0], 0)


def test_rolling_percentile_matches_brute_force():
    def brute(values, window):
        out = np.full(len(values), 50.0)
        for t in range(len(values)):
            w = values[max(0, t - window + 1):t + 1]
            w = w[np.isfinite(w)]
            if len(w) and np.isfinite(values[t]):
                out[t] = 100.0 * float(np.mean(w <= values[t]))
        return out

    rng = np.random.default_rng(1)
    for n in (0, 1, 5, 300, 2000):
        v = rng.normal(0, 1, n)
        if n > 20:
            v[::17] = np.nan
            v[3] = np.inf
        for w in (1, 2, 10, 252, 1000):
            assert np.array_equal(rolling_percentile(v, w),
                                  brute(v, w))


def test_tag_sessions_matches_scalar_partition():
    base = pd.date_range("2026-03-06", periods=96, freq="h")
    for idx in (base.tz_localize("UTC"),
                pd.date_range("2026-03-06", periods=96,
                              freq="h", tz="America/New_York"),
                base,
                pd.DatetimeIndex(
                    ["2026-01-05 08:00", None,
                     "2026-01-05 23:00"], tz="UTC")):
        names, kzs = sessions.tag_sessions(idx)
        want = [sessions.session_of(ts) for ts in idx]
        assert names == [w[0] for w in want]
        assert kzs == [w[1] for w in want]
    assert sessions.tag_sessions(None) == ([], [])


def test_zone_of_keeps_compensated_sum():
    # CPython's float sum() is Neumaier-compensated; a hand
    # += loop rounds differently.  Pin the exact values.
    # The cancellation witness now rides the weights: the
    # old -1e16 price member is a junk level reader4
    # excludes from _zone_of (negative price is absent, its
    # family/score with it), so it can no longer carry the
    # pin.  Positive weights 1e16/1/1 still separate
    # compensated sum() (1e16+2) from a += loop (1e16).
    members = [
        AOCMember(family="pool", price=1.0, weight=1e16,
                  recency=1.0),
        AOCMember(family="ob", price=2.0, weight=1.0,
                  recency=1.0),
        AOCMember(family="fib", price=3.0, weight=1.0,
                  recency=1.0),
    ]
    zone = _zone_of(members)
    assert zone.score == sum([1e16, 1.0, 1.0])
    assert zone.score != 1e16  # the += loop's rounded value
    assert zone.center == sum([1e16, 2.0, 3.0]) / zone.score
    assert zone.top == 3.0 and zone.bottom == 1.0
    assert zone.families == ("fib", "ob", "pool")
    # Fail-closed half: a negative-price member is excluded.
    junk = _zone_of(members + [AOCMember(
        family="daily", price=-1e16, weight=1.0, recency=1.0)])
    assert junk.score == zone.score
    assert "daily" not in junk.families


def test_histogram_matches_naive_center_scan():
    rng = np.random.default_rng(7)
    n = 120
    close = 4000 + np.cumsum(rng.normal(0, 2, n))
    frame = pd.DataFrame({
        "open": close,
        "high": close + np.abs(rng.normal(0, 1, n)),
        "low": close - np.abs(rng.normal(0, 1, n)),
        "close": close,
        "volume": np.abs(rng.normal(100, 30, n)),
    }, index=pd.date_range("2026-01-05", periods=n,
                           freq="15min", tz="UTC"))
    got, status = profile_histogram(frame, bins=24)
    assert status == "ok" and got is not None
    centers_got, bin_vol_got, _edges = got
    # Naive reference: every bar scans every center.
    lo = float(frame["low"].min())
    hi = float(frame["high"].max())
    edges = np.linspace(lo, hi, 25)
    centers = (edges[:-1] + edges[1:]) / 2
    bin_vol = np.zeros(24)
    for _, row in frame.iterrows():
        touched = np.where((centers >= row["low"])
                           & (centers <= row["high"]))[0]
        if len(touched):
            bin_vol[touched] += row["volume"] / len(touched)
        else:
            mid = (row["low"] + row["high"]) / 2.0
            bin_vol[int(np.argmin(np.abs(centers - mid)))] += \
                row["volume"]
    assert np.array_equal(centers_got, centers)
    assert np.array_equal(bin_vol_got, bin_vol)


def _reader_frame(n=300):
    rng = np.random.default_rng(11)
    close = 4000 + np.cumsum(rng.normal(0, 2, n))
    return pd.DataFrame({
        "open": close,
        "high": close + np.abs(rng.normal(0, 1, n)),
        "low": close - np.abs(rng.normal(0, 1, n)),
        "close": close,
        "volume": np.abs(rng.normal(100, 30, n)),
    }, index=pd.date_range("2026-01-05", periods=n,
                           freq="h", tz="UTC"))


def test_reader_fast_path_and_slow_path_agree():
    frame = _reader_frame()
    clean = MarketReader().read(frame)
    assert len(clean) == len(frame)
    # Unsorted + duplicate + stale _ts column: the slow
    # path must land on the identical states.
    messy = frame.iloc[::-1].copy()
    messy["_ts"] = "junk"
    messy = pd.concat([messy, frame.iloc[[10]]])
    got = MarketReader().read(messy)
    assert [repr(s) for s in got] == [repr(s) for s in clean]
    # The caller's frame is never mutated by a read.
    before = frame.copy()
    MarketReader().read(frame)
    pd.testing.assert_frame_equal(frame, before)


def test_reader_pool_tie_order_is_stable():
    # heapq nsmallest/nlargest must keep sorted()[:6]'s
    # tie order (append order among equal prices).
    from goldenswing.reader.state import LiquidityPool

    reader = MarketReader()
    pools = [LiquidityPool(price=4010.0, side="bsl",
                           strength=i + 1, created_at=i)
             for i in range(10)]
    pools += [LiquidityPool(price=3990.0, side="ssl",
                            strength=i + 1, created_at=20 + i)
              for i in range(10)]
    state = reader._snapshot(
        t=50, ts=None, close=4000.0, atr=5.0, trend="range",
        swing_highs=[], swing_lows=[], pools=pools, fvgs=[],
        obs=[], last_event=None, last_sweep=None,
        atr_pct=50.0, momentum=0.0, body=0.0, bull_disp=0.0,
        bear_disp=0.0, session="london", killzone=False,
        sess_hi=4010.0, sess_lo=3990.0,
        high=np.array([4010.0]), low=np.array([3990.0]))
    assert [p.strength for p in state.pools_above] == \
        [1, 2, 3, 4, 5, 6]
    assert [p.strength for p in state.pools_below] == \
        [1, 2, 3, 4, 5, 6]
