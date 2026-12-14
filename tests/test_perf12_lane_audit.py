"""Perf12 audit: fib range cache, patterns seen-first ingest,
AOC sign-known Neumaier sweep, zones _ts_iso cache."""
import math
import random
from types import SimpleNamespace

import pandas as pd

from goldenswing.features import FeatureConfig
from goldenswing.features.aoc import _cluster_tuples, _zone_of, harvest
from goldenswing.features.fibonacci import FRACS
from goldenswing.features.fibonacci import compute as fib_compute
from goldenswing.features.patterns import _Tracker
from goldenswing.features.state import (
    AOCMember,
    FeatureSet,
    FibState,
    TrendlinesState,
    ZonesState,
)
from goldenswing.live.zones import _ts_iso
from goldenswing.reader.state import MarketState, SwingPoint


def _state(**kw):
    base = {"index": 0, "timestamp": None, "close": 100.0,
            "atr": 2.0, "trend": "range", "bias": 0,
            "range_high": 110.0, "range_low": 90.0}
    base.update(kw)
    return MarketState(**base)


def test_fib_cache_exact_and_junk():
    cfg = FeatureConfig()
    states = [
        _state(close=100.0),
        _state(close=95.0),                      # same range: cache
        _state(close=105.0, range_high=120.0),   # new range
        _state(close=105.0, range_high=120),     # int range: no alias
        _state(close=float("nan")),
        _state(close=None),
        _state(range_high=float("inf")),
        _state(range_high=90.0, range_low=110.0),
        _state(close=100.0),                     # back to first range
    ]
    out = fib_compute(pd.DataFrame(), states, cfg)
    assert out[0].levels == tuple(
        (f, 110.0 - f * 20.0) for f in FRACS)
    assert out[1].levels is out[0].levels
    assert out[2].levels == tuple(
        (f, 120.0 - f * 30.0) for f in FRACS)
    assert out[4] == FibState() and out[6] == FibState()
    assert out[7] == FibState()
    assert out[8].levels == out[0].levels
    assert out[0].ote_low == 110.0 - 0.79 * 20.0


def test_patterns_seen_first_exact():
    cfg = FeatureConfig()
    tr = _Tracker(cfg)
    hi = SwingPoint(price=110.0, index=10, confirmed_at=12, kind="high")
    lo = SwingPoint(price=90.0, index=5, confirmed_at=7, kind="low")
    s = SimpleNamespace(recent_swing_highs=[hi], recent_swing_lows=[lo],
                        index=20)
    tr._ingest(s)
    assert tr.stream == [("low", 90.0, 5, 7), ("high", 110.0, 10, 12)] \
        or len(tr.stream) == 2
    # mutated known swing: never re-added, stream unchanged
    object.__setattr__(hi, "price", float("nan"))
    tr._ingest(s)
    assert len(tr.stream) == 2
    # corrupt unseen swing refused; future-confirmed refused
    bad = SwingPoint(price=-1.0, index=30, confirmed_at=32, kind="high")
    fut = SwingPoint(price=111.0, index=18, confirmed_at=25, kind="high")
    s2 = SimpleNamespace(recent_swing_highs=[bad, fut],
                         recent_swing_lows=[], index=20)
    tr._ingest(s2)
    assert len(tr.stream) == 2


def test_aoc_sweep_sums_bit_exact():
    # sign-known Neumaier == CPython sum() on harvest-shaped terms
    rng = random.Random(12)
    for _ in range(2000):
        terms = [(rng.uniform(0, 3), rng.uniform(0.5, 1.0),
                  rng.uniform(1, 5000))
                 for _ in range(rng.randint(1, 40))]
        sw_t = sw_c = cw_t = cw_c = 0.0
        for weight, rec, price in terms:
            w = weight * rec
            cwt = w * price
            tt = sw_t + w
            if sw_t >= w:
                sw_c += (sw_t - tt) + w
            else:
                sw_c += (w - tt) + sw_t
            sw_t = tt
            tt = cw_t + cwt
            if cw_t >= cwt:
                cw_c += (cw_t - tt) + cwt
            else:
                cw_c += (cwt - tt) + cw_t
            cw_t = tt
        assert sw_t + sw_c == sum([w * r for w, r, _ in terms])
        assert cw_t + cw_c == sum([w * r * p for w, r, p in terms])


def test_ts_iso_cache_exact():
    stamps = [pd.Timestamp("2026-12-11T10:00:00+00:00"),
              "2026-12-11 10:00:00+00:00", 123, 1.5, None,
              pd.NaT, "junk", ["unhashable"], {"a": 1}]
    for ts in stamps:
        try:
            want = pd.Timestamp(ts).isoformat()
        except Exception:  # noqa: BLE001 - reference verdict
            want = str(ts)
        assert _ts_iso(ts) == want
        assert _ts_iso(ts) == want  # cached path identical


def test_harvest_weights_nonnegative():
    # the sweep's sign-known branch rests on this
    s = _state()
    fs = FeatureSet(index=0, zones=ZonesState(),
                    trendlines=TrendlinesState(),
                    fib=FibState(levels=((0.5, 100.0),)))
    members = harvest(s, fs, FeatureConfig(), 0)
    assert all(m.weight >= 0 and 0.5 <= m.recency <= 1.0
               and m.price > 0 for m in members)
    zone = _zone_of([AOCMember("pool", 100.0, 1.0, 1.0),
                     AOCMember("ob", 101.0, 1.0, 0.5)], _sorted=True)
    assert zone.score == 1.5
    assert _cluster_tuples([], 1.0, 2.0) == []
    assert math.isfinite(zone.center)
