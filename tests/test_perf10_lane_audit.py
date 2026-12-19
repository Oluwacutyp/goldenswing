"""Perf10 audit: zones exact no-op skip, reader sorted pools,
AOC template-cache hit path."""
import heapq
from types import SimpleNamespace

import numpy as np
import pandas as pd

from goldenswing.features import aoc
from goldenswing.features.config import FeatureConfig
from goldenswing.live.zones import StructuralZone, ZoneStore, _active_entry
from goldenswing.reader.reader import MarketReader
from goldenswing.reader.state import LiquidityPool

NAN = float("nan")
INF = float("inf")


def _zone(**kw):
    base = {"tf": "H1", "side": "support", "level": 4300.0,
            "top": 4305.0, "bottom": 4295.0, "status": "active",
            "atr": 10.0, "swing_ts": "2026-01-01T00:00:00"}
    base.update(kw)
    return StructuralZone(**base)


def test_active_entry_fast_flags():
    e = _active_entry(("H1", "support", "x"), _zone())
    assert e[7] is True and e[5] == 10.0 and e[6] is False
    # atr fallback is _apply_bar's exact 1.0 ruler
    for atr in (0.0, -5.0, NAN, INF):
        e = _active_entry(("k",), _zone(atr=atr))
        assert e[7] is True and e[5] == 1.0
    # junk / inverted geometry keeps the full path
    for kw in ({"level": NAN}, {"top": INF}, {"bottom": "junk"},
               {"atr": "10"}, {"top": 4290.0, "bottom": 4310.0}):
        e = _active_entry(("k",), _zone(**kw))
        assert e[7] is False, kw
    e = _active_entry(("k",), _zone(side="resistance"))
    assert e[6] is True


def test_zones_skip_is_exact_noop():
    idx = pd.date_range("2026-01-01", periods=60, freq="h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 4300.0, "high": 4310.0, "low": 4290.0,
         "close": 4300.0}, index=idx)
    zones = [
        # far resistance: excursion 71 < stored 200 -> skip
        _zone(side="resistance", level=5000.0, top=5005.0,
              bottom=4995.0, displacement_atr=200.0,
              departure_atr=200.0,
              swing_ts="2026-01-01T00:00:00"),
        # far support: excursion 71 < stored 200 -> skip
        _zone(side="support", level=3600.0, top=3605.0,
              bottom=3595.0, displacement_atr=200.0,
              departure_atr=200.0,
              swing_ts="2026-01-01T01:00:00"),
        # away but excursion beats stored maxima -> full apply
        _zone(side="resistance", level=4350.0, top=4355.0,
              bottom=4345.0, displacement_atr=1.0,
              departure_atr=1.0,
              swing_ts="2026-01-01T02:00:00"),
        # beyond-streak to reset -> full apply once, then skip
        _zone(side="resistance", level=5000.0, top=5005.0,
              bottom=4995.0, displacement_atr=200.0,
              departure_atr=200.0, consec_beyond=1,
              swing_ts="2026-01-01T03:00:00"),
        # junk geometry -> full path abstains every bar
        _zone(side="support", level=NAN, top=NAN, bottom=NAN,
              swing_ts="2026-01-01T04:00:00"),
    ]
    zs = ZoneStore(":memory:")
    zs._mirror = {z.key: z for z in zones}
    calls = []
    orig = zs._apply_bar

    def counting(zone, bar, m15):
        calls.append(zone.key)
        return orig(zone, bar, m15)

    zs._apply_bar = counting
    outcomes, changed, _marks = zs.compute({"H1": frame}, "t1")
    by_key = {z.key: z for z in changed}
    # applied bars p=6..59 (54): junk zone every bar; near
    # zone once (displacement reaches the excursion, then
    # it too is an exact no-op); streak zone once; far
    # zones never
    assert len(calls) == 54 + 1 + 1, len(calls)
    assert zones[0].key not in calls
    assert zones[1].key not in calls
    near = by_key[zones[2].key]
    assert near.displacement_atr == 6.0
    assert near.departure_atr == 6.0
    streak = by_key[zones[3].key]
    assert streak.weak_break is True
    assert streak.consec_beyond == 0
    assert streak.displacement_atr == 200.0
    # mirror pristine (compute is pure)
    assert zones[2].displacement_atr == 1.0
    # no bar outcome for far zones (expiry is a separate path)
    assert not [o for o in outcomes
                if o.zone_key in (zones[0].key, zones[1].key)
                and o.outcome in ("TOUCHED", "MITIGATED",
                                  "BROKEN")]


def test_snapshot_pools_sorted_ties():
    prices = [4310.0, 4305.0, 4305.0, 4320.0, 4301.0, 4305.0,
              4330.0, 4302.0, 4290.0, 4295.0, 4295.0, 4280.0,
              4299.0, 4295.0, 4270.0, 4298.0, 4300.0]
    # Side coherence (live invariant: bsl rests above the
    # close, ssl below — a crossed pool is swept/cleared):
    # the fixture names each pool's side by its price.
    pools = [LiquidityPool(price=p,
                           side="bsl" if p > 4300.0 else "ssl",
                           strength=1, created_at=i)
             for i, p in enumerate(prices)]
    pools[3].swept_at = 99  # excluded even though nearest-ish
    reader = MarketReader()
    state = reader._snapshot(
        t=50, ts=None, close=4300.0, atr=10.0, trend="range",
        swing_highs=[], swing_lows=[], pools=pools, fvgs=[],
        obs=[], last_event=None, last_sweep=None, atr_pct=50.0,
        momentum=0.0, body=0.0, bull_disp=0.0, bear_disp=0.0,
        session="ny", killzone=False, sess_hi=4310.0,
        sess_lo=4290.0, high=np.array([4310.0]),
        low=np.array([4290.0]), _range=(4320.0, 4280.0))
    live = [p for p in pools
            if p.swept_at is None and p.cleared_at is None]
    want_above = heapq.nsmallest(
        6, [p for p in live if p.price > 4300.0],
        key=lambda p: p.price)
    want_below = heapq.nlargest(
        6, [p for p in live if p.price < 4300.0],
        key=lambda p: p.price)
    assert state.pools_above == want_above
    assert state.pools_below == want_below


def test_aoc_harvest_template_cache_hit():
    pool = SimpleNamespace(price=4310.0, strength=2,
                           created_at=3)
    junk = SimpleNamespace(price=4290.0, strength=1,
                           created_at="junk")
    s = SimpleNamespace(
        pools_above=[pool], pools_below=[junk], active_obs=[],
        active_fvgs=[], daily_swing_high=4350.0,
        daily_swing_low=None, range_high=4340.0,
        range_low=4260.0)
    fs = SimpleNamespace(
        zones=SimpleNamespace(active=[]),
        trendlines=SimpleNamespace(active=[]),
        fib=SimpleNamespace(levels=((0.5, 4300.0),)))
    cfg = FeatureConfig()
    tpl: dict = {}
    rec_list = [0.5 + 0.5 * (2.0 ** (-age / cfg.aoc_recency_half_life))
                for age in range(11)]
    first = aoc._harvest_tuples(s, fs, cfg, 10, {}, tpl, rec_list)
    second = aoc._harvest_tuples(s, fs, cfg, 10, {}, tpl, rec_list)
    plain = aoc._harvest_tuples(s, fs, cfg, 10, {}, None, rec_list)
    assert first == second == plain
    assert [m[4] for m in first] == ["pool", "fib", "daily", "eq"]
    # cached refusal: junk created_at pool never enters, and
    # its template is cached as a real template (price valid)
    assert tpl
