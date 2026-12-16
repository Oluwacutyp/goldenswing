"""Perf11 audit: trading-day int arithmetic, AOC Neumaier sweep
accumulation, zones ts/iso precompute + age parse cache +
score-window levels, reader snapshot pool partition."""
import math
import random
from types import SimpleNamespace

import pandas as pd

from goldenswing.features import FeatureConfig
from goldenswing.features.aoc import compute as aoc_compute
from goldenswing.features.state import (
    FeatureSet,
    FibState,
    SDZone,
    TrendlinesState,
    ZonesState,
)
from goldenswing.live.zones import (
    StructuralZone,
    ZoneStore,
    _age_d1,
    _score_index_new,
    _score_index_window,
    _ts_iso,
)
from goldenswing.reader.reader import MarketReader
from goldenswing.reader.session_timeframes import NEW_YORK, trading_day_keys
from goldenswing.reader.state import LiquidityPool, MarketState


def _tdk_reference(idx):
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    return (idx.tz_convert(NEW_YORK) + pd.Timedelta(hours=6)) \
        .normalize().tz_localize(None)


def test_trading_day_keys_arith_exact():
    idxs = [
        pd.date_range("2026-03-07", periods=96, freq="h", tz="UTC"),
        pd.date_range("2026-10-31", periods=96, freq="h", tz="UTC"),
        pd.date_range("2026-12-01", periods=500, freq="5min",
                      tz="UTC"),
        pd.date_range("1965-06-01", periods=48, freq="h", tz="UTC"),
        pd.date_range("2026-01-01", periods=48, freq="h"),
        pd.DatetimeIndex([], tz="UTC"),
        pd.date_range("2026-01-01", periods=48, freq="h",
                      tz="UTC").insert(5, pd.NaT),
        pd.date_range("2026-01-01", periods=48, freq="h",
                      tz="America/New_York"),
    ]
    for idx in idxs:
        got = trading_day_keys(idx)
        ref = _tdk_reference(idx)
        assert got.equals(ref), (idx[:3], got[:3], ref[:3])
        assert got.dtype == ref.dtype


def test_neumaier_matches_sum():
    def neu(terms):
        total = comp = 0.0
        for x in terms:
            t = total + x
            if abs(total) >= abs(x):
                comp += (total - t) + x
            else:
                comp += (x - t) + total
            total = t
        return total + comp

    rng = random.Random(11)
    for _ in range(3000):
        terms = [rng.choice([rng.uniform(0, 2),
                             rng.uniform(0, 1e6),
                             rng.uniform(-1e16, 1e16), 0.0])
                 for _ in range(rng.randint(0, 40))]
        assert neu(terms) == sum(terms)


def _aoc_inputs(strength=2):
    s = MarketState(
        index=100, timestamp="t", close=2000.0, atr=10.0,
        trend="up", bias=1,
        pools_above=[LiquidityPool(price=2060.0, side="bsl",
                                   strength=strength,
                                   created_at=40)],
        daily_swing_high=2070.0, daily_swing_low=1930.0,
        range_high=2060.0, range_low=1940.0)
    fs = FeatureSet(
        index=100,
        zones=ZonesState(active=(SDZone(
            top=2062.0, bottom=2058.0, direction=1,
            created_at=78, base_bars=2, departure=1.3),)),
        trendlines=TrendlinesState(active=()),
        fib=FibState(levels=((0.618, 2061.0),), leg_direction=1))
    return s, fs


def test_aoc_sweep_sums_exact_and_dirty_fallback():
    for strength in (2, 10 ** 308):
        s, fs = _aoc_inputs(strength)
        out = aoc_compute(None, [s], FeatureConfig(), [fs])
        assert out[0].zones
        for z in out[0].zones:
            sw = sum([m.weight * m.recency for m in z.members])
            cw = sum([m.weight * m.recency * m.price
                      for m in z.members])
            assert z.score == sw
            assert z.center == (cw / sw if sw > 0 else z.bottom)
            assert z.top == max(m.price for m in z.members)
            assert z.bottom == min(m.price for m in z.members)


def test_zones_ctx_precompute_and_age_cache():
    idx = pd.date_range("2026-01-01", periods=30, freq="h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 4300.0, "high": 4310.0, "low": 4290.0,
         "close": 4300.0}, index=idx)
    ctx = ZoneStore._tf_ctx(
        frame, frame[["open", "high", "low", "close"]]
        .to_numpy(dtype=float))
    assert ctx["ts"] == list(idx)
    assert ctx["iso_list"] == [_ts_iso(ts) for ts in idx]
    bar = ZoneStore._bar_at_ctx(ctx, 7)
    assert bar == {"ts": idx[7], "ts_iso": _ts_iso(idx[7]),
                   "high": 4310.0, "low": 4290.0, "close": 4300.0}
    now = pd.Timestamp("2026-12-11T12:00:00+00:00")
    assert _age_d1("2026-12-01T00:00:00+00:00", now) == \
        _age_d1("2026-12-01T00:00:00+00:00", now) == 10.5
    assert _age_d1("junk", now) == math.inf
    assert _age_d1("2027-01-01T00:00:00+00:00", now) == 0.0
    assert _age_d1(None, now) == math.inf


def test_score_window_levels_in_pass():
    def mk(level, status="active"):
        return StructuralZone(
            tf="H1", side="support", level=level, top=level + 5,
            bottom=level - 5, status=status, atr=10.0,
            swing_ts="2026-01-01T00:00:00")
    mirror = {z.key: z for z in
              [mk(4290.0), mk(4300.0), mk(4310.0, "broken"),
               mk(4320.0, "noise"), mk(5000.0)]}
    state = _score_index_new(mirror)
    win = _score_index_window(state, mk(4305.0))
    assert win.levels == [e[1] for e in win]
    assert win.levels == sorted(win.levels)
    assert all(e[0].status in ("active", "noise") for e in win)


def test_snapshot_pool_partition_junk():
    # Sound pools carry the full LiquidityPool shape
    # (side/strength/created_at); the snapshot's junk guard
    # drops a pool missing any of it, so fixtures must too.
    def pool(price, side, **kw):
        return SimpleNamespace(
            price=price, side=side, strength=2, created_at=1,
            swept_at=kw.get("swept_at"),
            cleared_at=kw.get("cleared_at"))
    pools = [
        pool(4310.0, "bsl"),
        pool(4290.0, "ssl"),
        pool(4320.0, "bsl", swept_at=5),
        pool("junk", "bsl"),
        SimpleNamespace(),  # no attrs at all
        pool(float("nan"), "bsl"),
        pool(4300.0, "bsl"),  # at close: neither
    ]
    reader = MarketReader()
    kw = {"t": 10, "ts": "t", "close": 4300.0, "atr": 10.0,
          "trend": "up", "swing_highs": [], "swing_lows": [],
          "pools": pools, "fvgs": [], "obs": [],
          "last_event": None, "last_sweep": None,
          "atr_pct": 50.0, "momentum": 0.0, "body": 0.0,
          "bull_disp": False, "bear_disp": False,
          "session": "london", "killzone": None,
          "sess_hi": 4310.0, "sess_lo": 4290.0,
          "high": [4310.0] * 20, "low": [4290.0] * 20}
    import numpy as np
    kw["high"] = np.array(kw["high"])
    kw["low"] = np.array(kw["low"])
    st = reader._snapshot(**kw)
    assert [p.price for p in st.pools_above] == [4310.0]
    assert [p.price for p in st.pools_below] == [4290.0]
    kw["close"] = float("nan")
    st = reader._snapshot(**kw)
    assert st.pools_above == [] and st.pools_below == []
