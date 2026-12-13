"""Perf7 lane audit: AOC optimisation is parity-exact.

Pins: compute()'s cluster-boundary sweep + deferred zone/member
mint (after score sort + max_zones truncation) == the public
harvest/cluster/_zone_of reference, incl. truncation, score
ties, junk tol/half-life and older-than-frame ages; recency
list == dict-cache harvest; fib tuple cache == uncached filter.
"""
from types import SimpleNamespace as NS

from goldenswing.features import aoc
from goldenswing.features.config import FeatureConfig

NAN, INF = float("nan"), float("inf")


def _inputs(n=40):
    pool = NS(price=100.2, strength=3, created_at=2)
    pool_old = NS(price=100.25, strength=1, created_at=-5000)
    pool_future = NS(price=100.22, strength=2, created_at=9999)
    zone = NS(top=100.4, bottom=100.1, freshness="fresh",
              created_at=1)
    ob = NS(top=99.9, bottom=99.7, created_at="junk")
    fvg = NS(midpoint=100.22, created_at=True)
    line = NS(anchor1_price=99.0, slope=0.05, anchor1_index=0,
              state="ACTIVE", created_at=3)
    fs = NS(zones=NS(active=(zone,)),
            trendlines=NS(active=(line,)),
            fib=NS(levels=((0.5, 100.21), (0.618, NAN),
                           (0.382, -1.0))))
    states = [NS(pools_above=(pool, pool_old, pool_future),
                 pools_below=(), active_obs=(ob,),
                 active_fvgs=(fvg,), daily_swing_high=100.23,
                 daily_swing_low=None, range_high=101.0,
                 range_low=99.4, atr=2.0,
                 close=100.0 + 0.01 * t)
              for t in range(n)]
    return states, [fs] * n


def _reference(states, sets, cfg):
    out = []
    for t, s in enumerate(states):
        if not (s.atr == s.atr and s.atr > 0):
            out.append(aoc.AOCState())
            continue
        members = aoc.harvest(s, sets[t], cfg, t)
        zones = []
        for cluster in aoc.cluster(
                members, cfg.aoc_tol_atr * s.atr,
                aoc._MAX_SPAN_ATR * s.atr):
            fams = tuple(sorted({m.family for m in cluster}))
            if len(fams) >= cfg.aoc_min_families:
                zones.append(aoc._zone_of(cluster, fams, True))
        zones.sort(key=lambda z: z.score, reverse=True)
        zones = (zones[:cfg.aoc_max_zones]
                 if cfg.aoc_max_zones > 0 else [])
        out.append(zones)
    return out


def test_compute_sweep_deferred_mint_matches_reference():
    states, sets = _inputs(60)
    for kw in ({}, {"aoc_max_zones": 1}, {"aoc_max_zones": 0},
               {"aoc_max_zones": 100}, {"aoc_min_families": 1},
               {"aoc_min_families": 9}, {"aoc_tol_atr": 0.0},
               {"aoc_tol_atr": NAN}, {"aoc_tol_atr": -1.0},
               {"aoc_recency_half_life": 0},
               {"aoc_recency_half_life": NAN},
               {"aoc_recency_half_life": 1}):
        cfg = FeatureConfig(**kw)
        got = aoc.compute(None, states, cfg, sets)
        ref = _reference(states, sets, cfg)
        for state, zones in zip(got, ref):
            assert repr(state.zones) == repr(tuple(zones))


def test_recency_list_matches_dict_cache():
    states, sets = _inputs(10)
    cfg = FeatureConfig()
    hl = cfg.aoc_recency_half_life
    rec_list = [0.5 + 0.5 * (2.0 ** (-age / hl))
                for age in range(11)]
    for t in (0, 5, 9):
        plain = aoc._harvest_tuples(states[t], sets[t], cfg, t,
                                    {}, {})
        fast = aoc._harvest_tuples(states[t], sets[t], cfg, t,
                                   {}, {}, rec_list)
        assert plain == fast


def test_fib_tuple_cache_matches_uncached_and_survives_new_tuple():
    states, sets = _inputs(5)
    cfg = FeatureConfig()
    tpl: dict = {}
    for t in range(5):
        cached = aoc._harvest_tuples(states[t], sets[t], cfg, t,
                                     {}, tpl)
        plain = aoc._harvest_tuples(states[t], sets[t], cfg, t,
                                    {}, None)
        assert cached == plain
    # a different levels tuple (new leg) must not read stale
    sets2 = [NS(zones=sets[0].zones,
                trendlines=sets[0].trendlines,
                fib=NS(levels=((0.5, 200.0),)))] * 5
    got = aoc._harvest_tuples(states[0], sets2[0], cfg, 0, {}, tpl)
    assert any(m[4] == "fib" and m[0] == 200.0 for m in got)
    assert not any(m[4] == "fib" and m[0] == 100.21 for m in got)


def test_seq_is_harvest_order():
    states, sets = _inputs(3)
    tuples = aoc._harvest_tuples(states[0], sets[0],
                                 FeatureConfig(), 0, {}, None)
    assert [m[1] for m in tuples] == list(range(len(tuples)))
