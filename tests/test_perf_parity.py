"""Perf-lane parity pins (2026-12-12): vectorized swings /
confirmed_swings must equal the per-bar loop definitions exactly,
the reader compaction must not change states, and the hierarchy
prep cache must serve identical prep for identical frames and
never stale prep for a revised frame."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.common import confirmed_swings
from goldenswing.playbooks.hierarchy import _PREP_CACHE, _prep_frame
from goldenswing.playbooks.owner_method import swings
from goldenswing.reader.reader import MarketReader


def _loop_swings(high, low, w=2):
    out = []
    for i in range(w, len(high) - w):
        if high[i] == high[i - w:i + w + 1].max() and \
                (high[i] > high[i - w:i]).all() and \
                (high[i] >= high[i + 1:i + w + 1]).all():
            out.append((i, float(high[i]), 1))
        if low[i] == low[i - w:i + w + 1].min() and \
                (low[i] < low[i - w:i]).all() and \
                (low[i] <= low[i + 1:i + w + 1]).all():
            out.append((i, float(low[i]), -1))
    return out


def _loop_confirmed(high, low, up_to, n=3, lookback=200):
    highs, lows = [], []
    lo = max(n, up_to - lookback)
    hi = min(up_to, len(high) - n - 1)
    for i in range(lo, hi + 1):
        if float(high[i]) > float(np.max(high[i - n:i])) and \
                float(high[i]) > float(np.max(high[i + 1:i + n + 1])):
            highs.append((i, float(high[i])))
        if float(low[i]) < float(np.min(low[i - n:i])) and \
                float(low[i]) < float(np.min(low[i + 1:i + n + 1])):
            lows.append((i, float(low[i])))
    return highs, lows


def _bars(n=600, seed=7):
    rng = np.random.default_rng(seed)
    close = 3700 + np.cumsum(rng.normal(0, 3, n))
    # plant exact ties: swing definitions hinge on strictness
    close[100:110] = close[100]
    high = close + np.abs(rng.normal(0, 1.5, n))
    low = close - np.abs(rng.normal(0, 1.5, n))
    high[200:206] = high[200]
    low[300:306] = low[300]
    # Ties must sit on POSSIBLE bars: clamping the opposite
    # extreme keeps high >= low.  Unclamped, the planted high
    # tie left bars 201/203/204/205 inverted (low > high), and
    # swings() rightly mints nothing from an impossible window
    # (round11, pinned in test_play11c_audit) while the plain
    # fractal loop above still does — that divergence is the
    # guard working, not a vectorization break.  This parity
    # pin is vectorized-vs-loop on sound bars.
    low[200:206] = np.minimum(low[200:206], high[200])
    high[300:306] = np.maximum(high[300:306], low[300])
    return high, low, close


def test_swings_vectorized_matches_loop():
    high, low, _ = _bars()
    for w in (1, 2, 3, 5):
        assert swings(high, low, w) == _loop_swings(high, low, w)


def test_confirmed_swings_vectorized_matches_loop():
    high, low, _ = _bars()
    for up_to in (50, 200, 599, 10000):
        for n in (2, 3):
            assert confirmed_swings(high, low, up_to, n=n) == \
                _loop_confirmed(high, low, up_to, n=n)


def test_reader_states_stable_over_long_frame():
    high, low, close = _bars(3000, seed=11)
    idx = pd.date_range("2026-01-01", periods=3000, freq="5min",
                        tz="UTC")
    df = pd.DataFrame({"open": close, "high": high, "low": low,
                       "close": close}, index=idx)
    states = MarketReader().read(df)
    assert len(states) == 3000
    # compaction must not drop structures the snapshot needs
    last = states[-1]
    assert len(last.active_fvgs) <= 8
    assert len(last.active_obs) <= 8
    assert len(last.pools_above) <= 6
    assert len(last.pools_below) <= 6
    assert all(p.price > last.close for p in last.pools_above)
    assert all(p.price < last.close for p in last.pools_below)
    created = [g.created_at for g in last.active_fvgs]
    assert created == sorted(created, reverse=True)


def test_hierarchy_prep_cache_identity_and_revision():
    _PREP_CACHE.clear()
    n = 400
    idx = pd.date_range("2026-01-01", periods=n, freq="5min",
                        tz="UTC")
    close = 3700 + np.cumsum(np.random.default_rng(3).normal(0, 2, n))
    df = pd.DataFrame({"time": idx, "open": close,
                       "high": close + 1, "low": close - 1,
                       "close": close})
    a = _prep_frame("M5", df)
    b = _prep_frame("M5", df.copy())
    assert a is b  # identical content, shared prep
    revised = df.copy()
    revised.loc[n - 1, "close"] = close[-1] + 5.0
    c = _prep_frame("M5", revised)
    assert c is not a  # revised bar never served stale prep
    assert c.c[-1] == close[-1] + 5.0
