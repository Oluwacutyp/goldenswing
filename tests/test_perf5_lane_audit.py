"""Perf5 lane audit: every optimisation is parity-exact.

Pins: AOC tuple harvest/cluster + template cache == public
member paths; ichimoku vectorized == retained loop (corrupt /
NaT / unsorted / tiny frames); MTF plain-sum resample + run-
length map == lambda-agg / naive map; mtf12 resample volume
NaN buckets; zones prefix ATR == atr14(prefix), prepared
confluence snapshot == plain scan, ctx bars == iloc bars.
"""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.mtf12 import resample_bars
from goldenswing.features import aoc, ichimoku, mtf
from goldenswing.features.config import FeatureConfig
from goldenswing.live import zones as zones_mod
from goldenswing.live.multitf import atr14
from goldenswing.live.zones import (
    StructuralZone,
    ZoneStore,
    _prepared_others,
    score_zone,
)
from goldenswing.reader.reader import MarketReader

CFG = FeatureConfig()
NAN, INF = float("nan"), float("inf")


def _frame(n=600, seed=11, corrupt=False, nat=False,
           unsorted=False, vol_nan=False):
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 0.4, n))
    high = close + rng.uniform(0.1, 0.9, n)
    low = close - rng.uniform(0.1, 0.9, n)
    vol = rng.uniform(1, 50, n)
    if corrupt and n > 60:
        high[50] = INF
        low[51] = NAN
        close[52] = -3.0
    if vol_nan and n > 200:
        vol[100:200] = NAN
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    df = pd.DataFrame({"open": close, "high": high, "low": low,
                       "close": close, "volume": vol}, index=idx)
    if nat and n > 10:
        df.index = idx.where(np.arange(n) != 5, pd.NaT)
    if unsorted and n > 10:
        df = df.iloc[::-1]
    return df


# ---------------------------------------------------------------- AOC
def _aoc_inputs(n=40):
    pool = NS(price=100.2, strength=3, created_at=2)
    pool2 = NS(price=100.25, strength=NAN, created_at=5.0)
    pool_bad = NS(price=-1.0, strength=2, created_at=0)
    zone = NS(top=100.4, bottom=100.1, freshness="fresh",
              created_at=1)
    ob = NS(top=99.9, bottom=99.7, created_at="junk")
    fvg = NS(midpoint=100.22, created_at=True)
    line = NS(anchor1_price=99.0, slope=0.05, anchor1_index=0,
              state="ACTIVE", created_at=3)
    line_dead = NS(anchor1_price=100.2, slope=0.0, anchor1_index=0,
                   state="BROKEN", created_at=0)
    fs = NS(zones=NS(active=(zone,)),
            trendlines=NS(active=(line, line_dead)),
            fib=NS(levels=((0.5, 100.21), (0.618, NAN))))
    states = []
    for t in range(n):
        states.append(NS(
            pools_above=(pool, pool_bad), pools_below=(pool2,),
            active_obs=(ob,), active_fvgs=(fvg,),
            daily_swing_high=100.23, daily_swing_low=None,
            range_high=101.0, range_low=99.4,
            atr=2.0, close=100.0 + 0.01 * t))
    return states, [fs] * n


def test_aoc_tuples_match_public_harvest_and_cluster():
    states, sets = _aoc_inputs()
    for t in (0, 7, 39):
        members = aoc.harvest(states[t], sets[t], CFG, t)
        tuples = aoc._harvest_tuples(states[t], sets[t], CFG, t,
                                     {}, None)
        assert [(m.family, m.price, m.weight, m.recency)
                for m in members] == [
            (m[4], m[0], m[2], m[3]) for m in tuples]
        ref = aoc.cluster(list(members), 0.7, 2.0)
        got = aoc._cluster_tuples(list(tuples), 0.7, 2.0)
        assert [[(m.family, m.price) for m in c] for c in ref] == [
            [(m[4], m[0]) for m in c] for c in got]


def test_aoc_compute_template_cache_matches_member_reference():
    states, sets = _aoc_inputs(60)
    got = aoc.compute(None, states, CFG, sets)
    for t, state in enumerate(got):
        members = aoc.harvest(states[t], sets[t], CFG, t)
        zones = []
        for cluster in aoc.cluster(members, CFG.aoc_tol_atr * 2.0,
                                   aoc._MAX_SPAN_ATR * 2.0):
            fams = tuple(sorted({m.family for m in cluster}))
            if len(fams) >= CFG.aoc_min_families:
                zones.append(aoc._zone_of(cluster, fams, True))
        zones.sort(key=lambda z: z.score, reverse=True)
        assert repr(state.zones) == repr(
            tuple(zones[:CFG.aoc_max_zones]))


# ------------------------------------------------------------ ichimoku
@pytest.mark.parametrize("kw", [{}, {"corrupt": True},
                                {"nat": True},
                                {"unsorted": True}])
def test_ichimoku_vector_matches_loop(kw):
    df = _frame(600, **kw)
    states = MarketReader().read(df)
    assert repr(ichimoku.compute(df, states, CFG)) == repr(
        ichimoku._compute_loop(df, states, CFG))


@pytest.mark.parametrize("n", [0, 1, 30, 90])
def test_ichimoku_vector_matches_loop_tiny(n):
    df = _frame(n)
    states = MarketReader().read(df)
    assert repr(ichimoku.compute(df, states, CFG)) == repr(
        ichimoku._compute_loop(df, states, CFG))


def test_ichimoku_junk_displacement_keeps_loop():
    # Config6a mutation sanitize supersedes the old pin: a
    # mutated negative displacement (lookahead) clamps to 0 at
    # the config seam, so compute no longer raises — it reads
    # the causal d=0 cloud, byte-identical to explicit 0 and
    # to the retained loop, with no future bar touched
    # (prefix-stable) and chikou neutral.  A forged config
    # bypassing sanitize still keeps the loop's IndexError.
    df = _frame(120)
    states = MarketReader().read(df)
    cfg = FeatureConfig()
    cfg.displacement = -1
    assert cfg.displacement == 0
    out = ichimoku.compute(df, states, cfg)
    cfg0 = FeatureConfig()
    cfg0.displacement = 0
    assert repr(out) == repr(ichimoku.compute(df, states, cfg0))
    assert repr(out) == repr(ichimoku._compute_loop(df, states, cfg))
    prefix = ichimoku.compute(df.iloc[:100], states[:100], cfg)
    assert repr(prefix) == repr(out[:100])
    assert all(s.chikou == 0 for s in out)
    forged = FeatureConfig()
    object.__setattr__(forged, "displacement", -1)
    with pytest.raises(IndexError):
        ichimoku.compute(df, states, forged)


# ----------------------------------------------------------------- mtf
def test_mtf_resample_volume_nan_bucket_matches_lambda():
    df = _frame(800, vol_nan=True)
    idx = df.index
    got = mtf._htf_states(df, "4h")
    sub = df.resample("4h", origin="start_day").agg(
        {"open": "first", "high": "max", "low": "min",
         "close": "last",
         "volume": lambda s: s.sum(min_count=1)}).dropna(
        subset=["open", "high", "low", "close"])
    assert sub["volume"].isna().any()  # the NaN-bucket case ran
    # Same known-at grid and same reader verdicts downstream.
    assert len(got[0]) == len(sub)
    mapped = mtf._map(idx, got)
    naive = []
    pos = np.searchsorted(got[0], idx.asi8
                          + mtf.bar_duration(idx).value,
                          side="right") - 1
    for p in pos:
        naive.append(("range", 0, None, None) if p < 0 else
                     (got[1][p], got[2][p], got[3][p], got[4][p]))
    assert mapped == naive


def test_mtf_compute_rejects_long_states():
    df = _frame(120)
    states = MarketReader().read(df)
    with pytest.raises(IndexError):
        mtf.compute(df, states + states[:1], CFG)


def test_mtf12_resample_volume_nan_bucket():
    # _clean_resample_source zeroes invalid volume before the
    # agg, so an all-NaN bucket cannot occur: the plain sum is
    # the lambda sum(min_count=1) value, bucket for bucket.
    df = _frame(800, vol_nan=True)
    out = resample_bars(df, "H4")
    assert out["volume"].notna().all()
    assert (out["volume"] >= 0).all()
    assert (out["volume"] == 0).any()  # the NaN stretch, zeroed


# --------------------------------------------------------------- zones
def test_zones_prefix_atr_matches_atr14():
    df = _frame(300)
    df.iloc[40, df.columns.get_loc("high")] = \
        df.iloc[40]["low"] - 1.0  # inverted bar: NaN true range
    ohlc = df[["open", "high", "low", "close"]].to_numpy(dtype=float)
    ctx = ZoneStore._tf_ctx(df, ohlc)
    for p in (1, 6, 12, 13, 14, 60, 299):
        want = atr14(df.iloc[:p + 1])
        if p + 1 >= 14:
            got = float(ctx["atr"][p])
        elif p + 1 >= 2:
            got = float(np.mean(ctx["raw_tr"][:p + 1]))
        else:
            got = 0.0
        assert got == want, p


def test_zones_ctx_bar_matches_iloc_bar():
    df = _frame(50)
    ohlc = df[["open", "high", "low", "close"]].to_numpy(dtype=float)
    ctx = ZoneStore._tf_ctx(df, ohlc)
    for p in (0, 25, 49):
        got = ZoneStore._bar_at_ctx(ctx, p)
        want = ZoneStore._bar_at(df, p)
        assert got["ts"] == want["ts"]
        assert got["high"] == want["high"]
        assert got["low"] == want["low"]
        assert got["close"] == want["close"]
        assert got["ts_iso"] == zones_mod._ts_iso(want["ts"])


def _zone(**kw):
    base = {"tf": "H1", "side": "support", "level": 100.0,
            "top": 100.5, "bottom": 99.5, "status": "active",
            "swing_ts": "2026-01-01T00:00:00+00:00", "atr": 2.0}
    base.update(kw)
    return StructuralZone(**base)


def test_score_zone_prepared_matches_plain():
    zone = _zone()
    others = [zone, _zone(tf="H4", level=100.3),
              _zone(level=101.0, status="noise"),
              _zone(level=NAN), _zone(level=100.1, atr=NAN),
              _zone(level=100.2, status="broken"),
              _zone(level=130.0)]
    plain = score_zone(_zone(), others, age_d1=3.0)
    prepared = score_zone(_zone(), others, age_d1=3.0,
                          _prepared=_prepared_others(others))
    assert plain == prepared


def test_zones_seed_apply_deterministic(tmp_path):
    frames = {"H1": _frame(400, seed=3), "M15": _frame(400, seed=4)}
    store = ZoneStore(str(tmp_path / "z.db"))
    first = store.seed(frames)
    mirror1 = sorted((z.key, z.status, z.touches, z.score)
                      for z in store._mirror.values())
    assert mirror1  # zones were actually catalogued
    store.apply(frames, "tick2")
    # A fresh store over the same frames derives the identical
    # book (ctx arrays / pairs / prepared scan are value-exact).
    store2 = ZoneStore(str(tmp_path / "z2.db"))
    store2.seed(frames)
    mirror2 = sorted((z.key, z.status, z.touches, z.score)
                      for z in store2._mirror.values())
    assert mirror1 == mirror2
    assert first is not None
