"""Reader4 slice B audit: alignment, geometry, overflow, junk types.

Probe-confirmed on base: unsorted featurize misaligned df bars
against reader states (SD zone lost/fabricated by position);
ZoneStore + multitf short-ATR read inverted/inf bars into giant
zones and one inf bar poisoned the whole ZoneStore frame/cursor;
DevelopingSeries cold read recursed per bar (RecursionError +
quadratic); volume profile at huge prices returned poc=inf with
status ok and accepted bool/string columns, unsorted windows and
duplicate bars; negative/zero/bool zone levels scored MAJOR and a
string level crashed score_zone/describe; AOC kept negative-weight
members and _zone_of([]) crashed.
"""
from __future__ import annotations

import math
import time
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.features import aoc
from goldenswing.features.config import FeatureConfig
from goldenswing.features.engine import read_and_featurize
from goldenswing.features.state import AOCMember
from goldenswing.live.day_context import compute_day_context, group_days
from goldenswing.live.developing_value import DevelopingSeries
from goldenswing.live.multitf import atr14, find_swings, zones_by_side
from goldenswing.live.volume_profile import (
    profile_histogram,
    profile_histogram_arrays,
    volume_profile,
)
from goldenswing.live.zones import (
    StructuralZone,
    ZoneCache,
    ZoneStore,
    active_zones,
    find_clusters,
    major_zones,
    score_zone,
)

INF = float("inf")


def _frame(n=60, seed=7, freq="1h"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq, tz="UTC")
    rng = np.random.default_rng(seed)
    c = 4000.0 + np.cumsum(rng.normal(0, 3, n))
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2, "close": c + 0.5,
         "volume": 100.0}, index=idx)


def _sd_frame():
    rows, price = [], 4100.0
    for _ in range(40):
        o, c = price, price - 1.0
        rows.append((o, max(o, c) + 0.5, min(o, c) - 0.5, c, 100.0))
        price = c
    rows += [(4060.0, 4060.6, 4059.4, 4060.2, 100.0)] * 3
    rows.append((4060.2, 4072.0, 4060.0, 4071.0, 100.0))
    rows += [(4071.0, 4072.0, 4070.0, 4071.5, 100.0)] * 10
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="1h",
                        tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low",
                                       "close", "volume"], index=idx)


def _zone_sig(states):
    return [(str(s.timestamp),
             [(z.direction, z.bottom, z.top)
              for z in s.features.zones.active]) for s in states]


# ------------------------------------------------------------- featurize

def test_unsorted_featurize_aligns_sd_zone():
    df = _sd_frame()
    want = _zone_sig(read_and_featurize(df))
    assert any(z for _, z in want)  # the demand zone exists sorted
    got = _zone_sig(read_and_featurize(df.iloc[::-1].copy()))
    assert got == want


def test_duplicate_featurize_dedupes_keep_last():
    df = _sd_frame()
    want = _zone_sig(read_and_featurize(df))
    dup = pd.concat([df, df.iloc[[-1]]])
    assert _zone_sig(read_and_featurize(dup)) == want


# ------------------------------------------------- multitf geometry/ATR

@pytest.mark.parametrize("bad", [
    (4000.0, 3000.0, 5000.0, 4000.0),   # inverted giant
    (4000.0, INF, 3998.0, 4000.0),      # inf high
    (4000.0, 4002.0, 3998.0, 5000.0),   # close outside geometry
    (5000.0, 4002.0, 3998.0, 4000.0),   # open outside geometry
])
def test_multitf_short_atr_geometry_masked(bad):
    clean = _frame(12)
    df = clean.copy()
    df.iloc[5] = [*bad, 100.0]
    atr = atr14(df)
    assert math.isfinite(atr) and atr < 3 * atr14(clean)
    for side in zones_by_side(df).values():
        if side is not None:
            assert math.isfinite(side["top"])
            assert side["top"] - side["bottom"] < 50.0
            assert side["bottom"] > 0


def test_multitf_long_atr_close_outside_masked():
    clean = _frame(60)
    df = clean.copy()
    df.iloc[30] = [4000.0, 4002.0, 3998.0, 5000.0, 100.0]
    assert atr14(df) < 1.5 * atr14(clean)


def test_find_swings_inverted_and_junk():
    h = np.array([10, 10, 10, 50, 10, 10, 10], float)
    lo = np.array([9, 9, 9, 60, 9, 9, 9], float)
    assert find_swings(h, lo, 3) == ([], [])
    assert find_swings([True] * 9, [True] * 9, 3) == ([], [])
    assert find_swings(["10"] * 9, ["9"] * 9, 3) == ([], [])


# ------------------------------------------------------- ZoneStore bars

def _store(tmp_path, name="z.db"):
    return ZoneStore(str(tmp_path / name))


def _mirror_sig(store):
    return sorted((z.tf, z.side, round(z.level, 6), round(z.top, 6),
                   round(z.bottom, 6), z.touches, z.status, z.tier)
                  for z in store._mirror.values())


def test_zonestore_short_inverted_no_giant_zone(tmp_path):
    df = _frame(20, freq="4h")
    df.iloc[5] = [4000.0, 3000.0, 5000.0, 4000.0, 100.0]
    store = _store(tmp_path)
    try:
        store.apply({"H4": df}, "t1")
        assert store._mirror
        for z in store._mirror.values():
            assert z.top - z.bottom < 50.0
            assert z.atr < 25.0 and z.bottom > 0
    finally:
        store.close()


def test_zonestore_inf_bar_masked_cursor_advances(tmp_path):
    df = _frame(60, freq="4h")
    df.loc[df.index[30], "high"] = INF
    store = _store(tmp_path)
    try:
        store.apply({"H4": df}, "t1")
        assert store._mirror  # one corrupt bar voids nothing else
        assert store._cursors["H4"] == df.index[-1].isoformat()
        for z in store._mirror.values():
            assert math.isfinite(z.top) and math.isfinite(z.bottom)
    finally:
        store.close()


def test_zonestore_apply_bar_geometry_no_evidence(tmp_path):
    store = _store(tmp_path)
    try:
        zone = StructuralZone(tf="D1", side="resistance", level=4000.0,
                              top=4010.0, bottom=3990.0, atr=20.0)
        for bar in ({"ts": "2026-01-01", "high": 3000.0,
                     "low": 5000.0, "close": 4020.0},
                    {"ts": "2026-01-01", "high": 4005.0,
                     "low": 3995.0, "close": 4020.0}):
            term, _ = store._apply_bar(zone, bar, None)
            assert term is None
        assert zone.touches == 0 and zone.consec_beyond == 0
        assert zone.swept_first is False
        assert zone.displacement_atr == 0.0
    finally:
        store.close()


def test_zonestore_duplicate_bars_do_not_poison(tmp_path):
    clean = _frame(60, freq="4h")
    dup = pd.concat([clean] + [clean.iloc[[-1]]] * 20)
    a, b = _store(tmp_path, "a.db"), _store(tmp_path, "b.db")
    try:
        out_a = a.apply({"H4": clean}, "t1")
        out_b = b.apply({"H4": dup}, "t1")
        assert len(out_b) == len(out_a)
        assert _mirror_sig(b) == _mirror_sig(a)
        assert b._cursors == a._cursors
        assert b._swing_marks == a._swing_marks
        # And the next clean refresh lands identically.
        nxt = _frame(70, freq="4h")
        a.apply({"H4": nxt}, "t2")
        b.apply({"H4": nxt}, "t2")
        assert _mirror_sig(b) == _mirror_sig(a)
    finally:
        a.close()
        b.close()


# ------------------------------------------------------ developing value

def test_developing_cold_read_iterative_not_quadratic():
    n = 4000
    rng = np.random.default_rng(1)
    c = 4000.0 + np.cumsum(rng.normal(0, 1, n))
    df = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                       "close": c, "volume": 100.0})
    t0 = time.perf_counter()
    state = DevelopingSeries(df).at(n - 1)
    elapsed = time.perf_counter() - t0
    assert state["status"] == "ok" and state["migration"] is not None
    assert elapsed < 3.0


def test_developing_cold_equals_sequential():
    n = 300
    rng = np.random.default_rng(2)
    c = 4000.0 + np.cumsum(rng.normal(0, 1, n))
    df = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                       "close": c, "volume": 100.0})
    seq = DevelopingSeries(df)
    want = [seq.at(j) for j in range(n)]
    cold = DevelopingSeries(df)
    assert cold.at(n - 1) == want[-1]
    assert cold.at(n // 2) == want[n // 2]


# -------------------------------------------------------- volume profile

def test_vp_huge_prices_finite_poc():
    df = _frame(20)
    base = df[["open", "high", "low", "close"]].to_numpy()
    df[["open", "high", "low", "close"]] = \
        1.6e308 + (base - 4000.0) * 1e295
    vp = volume_profile(df)
    assert vp["status"] == "ok"
    for key in ("poc", "vah", "val"):
        assert math.isfinite(vp[key])
        assert df["low"].min() <= vp[key] <= df["high"].max()
    hist, status = profile_histogram(df)
    assert status == "ok" and np.isfinite(hist[0]).all()
    assert np.isfinite(hist[2]).all()
    # Span too fine to resolve at this magnitude: absent with
    # an honest status, never poc=inf with status ok.
    df[["open", "high", "low", "close"]] = \
        1.6e308 + (base - 4000.0) * 1e292
    vp = volume_profile(df)
    assert vp["poc"] is None or math.isfinite(vp["poc"])
    assert vp["status"] != "ok" or math.isfinite(vp["poc"])


def test_vp_unsorted_window_and_duplicates():
    df = _frame(30)
    assert volume_profile(df.iloc[::-1], window=10) == \
        volume_profile(df, window=10)
    dup = pd.concat([df, df.iloc[[-1]].assign(
        high=4100.0, low=4098.0, volume=5000.0)])
    want = pd.concat([df.iloc[:-1], dup.iloc[[-1]]])
    assert volume_profile(dup) == volume_profile(want)


@pytest.mark.parametrize("col", ["high", "low", "volume"])
@pytest.mark.parametrize("junk", ["bool", "string"])
def test_vp_bool_string_columns_absent(col, junk):
    df = _frame(20)
    df[col] = True if junk == "bool" else "100"
    vp = volume_profile(df)
    assert vp["poc"] is None and vp["status"] != "ok"


def test_vp_arrays_bool_string_absent():
    n = 20
    good = np.linspace(4000.0, 4019.0, n)
    for bad in (np.ones(n, dtype=bool), np.array(["1"] * n)):
        hist, status = profile_histogram_arrays(good + 2, good - 2, bad)
        assert hist is None and status != "ok"
        hist, status = profile_histogram_arrays(bad, good - 2,
                                                np.ones(n))
        assert hist is None and status != "ok"


# ------------------------------------------------------------ zone levels

@pytest.mark.parametrize("level,top,bottom", [
    (-4000.0, -3990.0, -4010.0),
    (0.0, 10.0, -10.0),
    (True, 10.0, 0.0),
    ("4000", 4010.0, 3990.0),
    (4000.0, "4010", 3990.0),
    (4000.0, 4010.0, -5.0),
])
def test_zone_junk_levels_never_major_or_crash(level, top, bottom,
                                               tmp_path):
    z = StructuralZone(tf="MN1", side="support", level=level, top=top,
                       bottom=bottom, atr=20.0, displacement_atr=3.0,
                       volume_ratio=2.0, tier="MAJOR", score=95.0,
                       swing_ts="2026-01-01T00:00:00+00:00")
    assert score_zone(z, [], age_d1=1.0) == (0.0, "noise")
    assert active_zones([z]) == []
    assert major_zones([z]) == []
    assert find_clusters([z, z]) == []
    cache = ZoneCache()
    cache.swap([z], [], "t1")
    assert cache.stats()["n_zones"] == 0
    z.describe()  # never raises
    z.to_dict()
    store = _store(tmp_path)
    try:
        assert store.bulk_insert([z]) == 0
    finally:
        store.close()


def test_score_zone_junk_others_no_crash():
    z = StructuralZone(tf="D1", side="support", level=4000.0,
                       top=4010.0, bottom=3990.0, atr=20.0)
    others = [StructuralZone(tf="H4", side="support", level="4000",
                             top=4010.0, bottom=3990.0, atr="x"),
              StructuralZone(tf="H4", side="support", level=-4000.0,
                             top=-3990.0, bottom=-4010.0, atr=20.0)]
    score, _tier = score_zone(z, others, age_d1=1.0)
    assert math.isfinite(score) and not z.confluence


# ------------------------------------------------------------------- AOC

def test_aoc_negative_weights_excluded():
    members = [AOCMember("pool", 4000.0, -5.0, 1.0),
               AOCMember("ob", 4001.0, 1.0, 1.0),
               AOCMember("fib", 4002.0, 1.0, -1.0)]
    clusters = aoc.cluster(members, tol=10.0, max_span=20.0)
    flat = [m for c in clusters for m in c]
    assert [m.family for m in flat] == ["ob"]
    zone = aoc._zone_of(members)
    assert zone is not None and zone.score == 1.0
    assert zone.families == ("ob",) and zone.center == 4001.0


def test_aoc_empty_is_absent_not_crash():
    assert aoc.cluster([], tol=1.0, max_span=1.0) == []
    assert aoc._zone_of([]) is None
    assert aoc._zone_of(
        [AOCMember("pool", 4000.0, -1.0, 1.0)]) is None
    assert aoc.compute(None, [], FeatureConfig(), []) == []


def test_aoc_harvest_junk_members_refused():
    pool = SimpleNamespace(price=4000.0, strength="x", created_at=0)
    zone = SimpleNamespace(top=3990.0, bottom=4010.0,  # inverted
                           freshness="fresh", created_at=0)
    s = SimpleNamespace(pools_above=[pool], pools_below=[],
                        active_obs=[], active_fvgs=[],
                        daily_swing_high=None, daily_swing_low=None,
                        range_high=float("nan"),
                        range_low=float("nan"))
    fs = SimpleNamespace(
        zones=SimpleNamespace(active=[zone]),
        trendlines=SimpleNamespace(active=[]),
        fib=SimpleNamespace(levels=()))
    # Junk strength falls back to the unit prior (never a
    # crash); the inverted zone is refused outright.
    members = aoc.harvest(s, fs, FeatureConfig(), 10)
    assert [m.family for m in members] == ["pool"]
    assert members[0].weight == 1.0


# ------------------------------------------------------------ day context

def test_day_context_geometry_string_dup_unsorted():
    df = _frame(72)
    clean = compute_day_context({"H1": df})
    assert compute_day_context({"H1": df.iloc[::-1]}).day_key == \
        clean.day_key
    bad = df.copy()
    bad.iloc[70] = [4000.0, 3000.0, 5000.0, 4000.0, 100.0]
    ctx = compute_day_context({"H1": bad})
    assert ctx.day_high <= df["high"].max()
    assert ctx.day_low >= df["low"].min()
    junk = df.copy()
    junk["close"] = "4000"
    assert compute_day_context({"H1": junk}).day_key == ""
    dup = pd.concat([df, df.iloc[[-1]]])
    assert sum(len(v) for v in group_days(dup).values()) == len(df)
