"""Perf4 lane audit: every optimisation is parity-exact.

Pins: array histogram == frame histogram (statuses too);
developing-value incremental histogram == fresh full
construction under in-order / reverse / corrupt /
range-extending reads; AOC recency cache + cluster-valid
+ family bitmask == public paths; slots dataclasses;
visibility clock memo; sequence/episode/session/coil
memo copy isolation; auction trigger-array threading
and _bar_ok junk verdicts.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.features import aoc
from goldenswing.features.config import FeatureConfig
from goldenswing.features.state import AOCMember, AOCState, AOCZone
from goldenswing.live import auction_value as av
from goldenswing.live import mean_reversion as mr
from goldenswing.live import session_range as sr
from goldenswing.live import trend_momentum as tm
from goldenswing.live import vol_expansion as ve
from goldenswing.live.developing_value import DevelopingSeries
from goldenswing.live.volume_profile import profile_histogram, profile_histogram_arrays
from goldenswing.playbooks.auction_value import _bar_ok, _trigger_arrays
from goldenswing.reader.state import LiquidityPool

NAN, INF = float("nan"), float("inf")


def _frame(n=48, seed=7, corrupt=None, extend=False):
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 0.4, n))
    high = close + rng.uniform(0.1, 0.9, n)
    low = close - rng.uniform(0.1, 0.9, n)
    if extend:  # later bars extend the day range hard
        high[-3:] += 8.0
        low[-2:] -= 6.0
    vol = rng.uniform(1, 50, n)
    if corrupt is not None:
        high[corrupt] = NAN
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": close, "high": high, "low": low,
         "close": close, "volume": vol}, index=idx)


# ------------------------------------------------ histogram

@pytest.mark.parametrize("corrupt", [None, 3])
def test_array_histogram_equals_frame(corrupt):
    f = _frame(corrupt=corrupt)
    got, status = profile_histogram(f)
    want, wstatus = profile_histogram_arrays(
        f["high"].to_numpy(float), f["low"].to_numpy(float),
        f["volume"].to_numpy(float))
    assert status == wstatus
    if got is None:
        assert want is None
    else:
        for a, b in zip(got, want):
            assert np.array_equal(a, b)


@pytest.mark.parametrize("high,low,vol,bins", [
    (None, None, None, 24),
    (np.zeros(3), np.zeros(3), np.zeros(3), 24),
    (np.ones(10), np.ones(9), np.ones(10), 24),
    (np.ones((10, 2)), np.ones(10), np.ones(10), 24),
    (np.full(10, 101.0), np.full(10, 99.0),
     np.ones(10), True),
    (np.full(10, NAN), np.full(10, 99.0), np.ones(10), 24),
    (np.full(10, 101.0), np.full(10, 99.0),
     np.full(10, -1.0), 24),
    (np.full(10, 100.0), np.full(10, 100.0),
     np.ones(10), 24),
    (np.full(10, 101.0), np.full(10, 99.0),
     np.zeros(10), 24),
])
def test_array_histogram_degenerate_is_absent(
        high, low, vol, bins):
    got, status = profile_histogram_arrays(
        high, low, vol, bins=bins)
    assert got is None and status != "ok"


# ------------------------------------------------ developing

@pytest.mark.parametrize("kw", [{}, {"extend": True},
                                {"corrupt": 20},
                                {"seed": 11}])
def test_developing_read_order_irrelevant(kw):
    f = _frame(**kw)
    forward = DevelopingSeries(f)
    fwd = [forward.at(j) for j in range(len(f))]
    reverse = DevelopingSeries(f)
    rev = [reverse.at(j) for j in reversed(range(len(f)))]
    assert fwd == list(reversed(rev))
    for j in (0, 5, 23, 24, 47):
        assert DevelopingSeries(f).at(j) == fwd[j]


def test_developing_junk_frame_statuses():
    for f in (None, pd.DataFrame(), _frame().drop(
            columns=["volume"]),
            _frame().assign(volume="x")):
        ds = DevelopingSeries(f)
        assert ds.at(0)["status"] != "ok"
        assert ds.at(-1)["status"] == "no frame"
        assert ds.at(True)["status"] == "no frame"


# ------------------------------------------------ AOC

def _members():
    fams = ["pool", "ob", "fvg", "daily", "eq", "fib",
            "sd_zone", "trendline"]
    return [AOCMember(fams[i % len(fams)], 100.0 + i * 0.1,
                      1.0 + i * 0.01, 0.9)
            for i in range(24)]


def test_cluster_valid_equals_cluster_on_clean():
    members = _members()
    assert aoc._cluster_valid(list(members), 0.35, 2.0) \
        == aoc.cluster(list(members), 0.35, 2.0)
    assert aoc._cluster_valid(members, NAN, 2.0) == []
    assert aoc._cluster_valid(members, 0.35, -1.0) == []


def test_zone_family_bitmask_sorted_tuple():
    members = _members()
    zone = aoc._zone_of(members)
    assert zone.families == tuple(sorted(
        {m.family for m in members}))
    # compute-path sorted-members shortcut agrees
    ordered = sorted(members, key=lambda m: m.price)
    assert aoc._zone_of(ordered, _sorted=True) == zone


def test_slots_dataclasses_have_no_dict():
    for obj in (_members()[0],
                AOCZone(1.0, 2.0, 0.5, 1.5, ("pool",), 1.0, ()),
                AOCState(),
                LiquidityPool(price=1.0, side="bsl",
                              strength=1, created_at=0)):
        assert not hasattr(obj, "__dict__")
    assert LiquidityPool(1.0, "bsl", 1, 0).active
    pool = LiquidityPool(1.0, "bsl", 1, 0)
    pool.swept_at = 3
    assert not pool.active


def test_recency_cache_equals_uncached():
    # harvest through compute on a tiny reader-shaped state
    from goldenswing.features.engine import FeatureEngine
    from goldenswing.reader.reader import MarketReader
    f = _frame(120)
    states = MarketReader().read(f)
    FeatureEngine().attach(f, states, None)
    cfg = FeatureConfig()
    fs = [s.features for s in states]
    cached = aoc.compute(f, states, cfg, fs)
    again = aoc.compute(f, states, cfg, fs)
    assert cached == again
    for t in (30, 60, 119):
        plain = aoc.harvest(states[t], fs[t], cfg, t)
        shared = aoc.harvest(states[t], fs[t], cfg, t,
                             _rec_cache={})
        assert plain == shared


# ------------------------------------------------ visibility

def test_index_clock_matches_clock_gate():
    good = pd.date_range("2026-01-05", periods=10,
                         freq="1h", tz="UTC")
    naive = pd.date_range("2026-01-05", periods=10,
                          freq="1h")
    nat = good.insert(3, pd.NaT)
    unsorted = good[::-1]
    for idx, ok, tz in ((good, True, True),
                        (naive, True, False),
                        (nat, False, False),
                        (unsorted, False, False),
                        (pd.RangeIndex(10), False, False)):
        ns, tz_aware = tm._index_clock(idx)
        assert (ns is not None) is ok
        assert tz_aware is tz
        assert tm._index_ns(idx) is ns
        if ns is not None:
            assert not ns.flags.writeable


def test_visibility_junk_is_absent():
    f = _frame(24)
    for j in (True, 1.5, "3", None, -1, 10_000):
        assert tm.last_formation_bar(
            f, j, f, formation_tf="H1",
            trigger_tf="H1") == -1 or j in (True,)


# ------------------------------------------------ memo copies

def test_sequence_memo_copy_isolation():
    prep = av.PreparedAuction(_frame(96))
    first = [av.auction_sequence_at(prep, j)
             for j in range(96)]
    for seq in first:
        if seq is not None:
            seq["phase"] = "MUTATED"
            seq["ref"]["poc"] = -1.0
    second = [av.auction_sequence_at(prep, j)
              for j in range(96)]
    fresh = av.PreparedAuction(_frame(96))
    assert second == [av.auction_sequence_at(fresh, j)
                      for j in range(96)]


def test_episode_and_session_memo_copy_isolation():
    f = _frame(96)
    prep = mr.PreparedReversion(f)
    eps = [mr.reversion_episode_at(prep, j)
           for j in range(96)]
    for ep in eps:
        if ep is not None:
            ep["phase"] = "MUTATED"
            ep["ref"]["poc"] = -1.0
    fresh = mr.PreparedReversion(f)
    assert [mr.reversion_episode_at(prep, j)
            for j in range(96)] == \
        [mr.reversion_episode_at(fresh, j)
         for j in range(96)]

    sprep = sr.PreparedSession(f)
    days = [sr.session_day_at(sprep, j) for j in range(96)]
    for day in days:
        if day is not None:
            day["day_key"] = "MUTATED"
            if isinstance(day.get("ib"), dict):
                day["ib"]["high"] = -1.0
    sfresh = sr.PreparedSession(f)
    assert [sr.session_day_at(sprep, j)
            for j in range(96)] == \
        [sr.session_day_at(sfresh, j) for j in range(96)]


def test_coil_memo_copy_isolation_and_squeeze():
    f = _frame(200, seed=3)
    prep = ve.PreparedFrame(f)
    coils = [ve.coil_ending_at(prep, j) for j in range(200)]
    for coil in coils:
        if coil is not None:
            coil["high"] = -1.0
    fresh = ve.PreparedFrame(f)
    assert [ve.coil_ending_at(prep, j)
            for j in range(200)] == \
        [ve.coil_ending_at(fresh, j) for j in range(200)]
    assert [prep.squeeze(j) for j in range(200)] == \
        [fresh.squeeze(j) for j in range(200)]
    for j in (True, 1.5, None, -1, 10_000):
        assert prep.squeeze(j) is False
        assert ve.coil_ending_at(prep, j) is None


# ------------------------------------------------ auction playbook

@pytest.mark.parametrize("o,h,l,c,ok", [
    (100.0, 101.0, 99.0, 100.5, True),
    (100.0, 101.0, 99.0, 102.0, False),
    (True, 101.0, 99.0, 100.0, False),
    (NAN, 101.0, 99.0, 100.0, False),
    (100.0, INF, 99.0, 100.0, False),
    # String geometry is absent, never coerced (round10).
    ("100", 101.0, 99.0, 100.0, False),
    (None, 101.0, 99.0, 100.0, False),
    (-100.0, 101.0, 99.0, 100.0, False),
    (100.0, 101.0, 99.0, 0.0, False),
])
def test_bar_ok_verdicts(o, h, l, c, ok):
    assert _bar_ok(o, h, l, c) is ok


def test_trigger_arrays_threading_equals_extract():
    f = _frame(30)
    arrays = _trigger_arrays(f)
    assert arrays is not None
    for got, col in zip(arrays,
                        ("open", "high", "low", "close")):
        assert np.array_equal(
            got, f[col].to_numpy(dtype=float))
    assert _trigger_arrays(f.drop(columns=["open"])) is None
    assert _trigger_arrays(None) is None
    assert _trigger_arrays(f.assign(close="x")) is None
