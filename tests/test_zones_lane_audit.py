"""Zones lane audit: degenerate inputs fail closed, never maximal.

Probe-confirmed on base (main 3bef9ac): score_zone raised on a NaN
level and graded a NaN-ATR zone MAJOR; ZoneCache.nearby returned
ALL zones for a NaN price/ATR; ZoneStore.apply crashed with an
IntegrityError on a NaN frame (poisoning every refresh);
support_at_or_below returned a level for a NaN price;
liquidity_pools(tol_atr=inf) pooled every swing; the A10 silence
decay never reached its -10 tier.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from goldenswing.live.levels import PreparedLevels, detect_h4_supports
from goldenswing.live.patterns import liquidity_pools
from goldenswing.live.zones import (
    StructuralZone,
    ZoneCache,
    ZoneStore,
    find_clusters,
    score_zone,
)

NAN = float("nan")
INF = float("inf")


def _zone(**kw):
    base = {"tf": "D1", "side": "support", "level": 4000.0,
            "top": 4010.0, "bottom": 3990.0, "atr": 20.0}
    base.update(kw)
    return StructuralZone(**base)


def _frame(n=60, base=4000.0, corrupt=None):
    idx = pd.date_range("2026-01-01", periods=n, freq="4h", tz="UTC")
    rng = np.random.default_rng(7)
    c = base + np.cumsum(rng.normal(0, 3, n))
    df = pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                       "close": c + 0.5, "volume": 100.0}, index=idx)
    if corrupt:
        corrupt(df)
    return df


# ---------------------------------------------------------- scoring

def test_score_zone_nonfinite_level_is_noise_not_crash():
    for bad in (NAN, INF, -INF):
        score, tier = score_zone(_zone(level=bad), [], age_d1=1.0)
        assert (score, tier) == (0.0, "noise")


def test_score_zone_nonfinite_atr_never_major():
    for bad in (NAN, INF):
        score, tier = score_zone(_zone(atr=bad), [], age_d1=1.0)
        assert tier == "noise" and score == 0.0


def test_score_zone_degenerate_terms_earn_nothing():
    # inf volume ratio / NaN base geometry must not add points.
    plain, _ = score_zone(_zone(), [], age_d1=1.0)
    vol, _ = score_zone(_zone(volume_ratio=INF), [], age_d1=1.0)
    assert vol == plain
    base, _ = score_zone(
        _zone(base_proximal=NAN, base_distal=3990.0,
              departure_atr=3.0), [], age_d1=1.0)
    assert base <= plain + 15.0  # ATR-form departure only, no ratio
    assert math.isfinite(base)


def test_score_zone_age_and_silence_degenerate():
    fresh, _ = score_zone(_zone(), [], age_d1=1.0)
    for bad_age in (NAN, INF):
        score, _ = score_zone(_zone(), [], age_d1=bad_age)
        assert score < fresh  # no recency premium for corrupt age
    # Silence decay reaches the -10 tier past 180d (was capped -5).
    s90, _ = score_zone(_zone(), [], age_d1=1.0, silence_d1=100.0)
    s180, _ = score_zone(_zone(), [], age_d1=1.0, silence_d1=200.0)
    assert s180 == s90 - 5.0
    s_nan, _ = score_zone(_zone(), [], age_d1=1.0, silence_d1=NAN)
    assert s_nan == s180  # corrupt silence = long silence, not fresh


def test_zone_lifecycle_and_dict_degenerate():
    z = _zone(tier="MAJOR", touches=-1)
    assert z.lifecycle != "fresh"
    assert z.resting_limit_eligible is False
    d = _zone(level=NAN, top=INF, bottom=-INF, score=NAN,
              atr=NAN).to_dict()
    json.dumps(d, allow_nan=False)  # strict-JSON safe
    assert d["level"] is None and d["score"] is None
    assert "nan" not in _zone(level=NAN, score=NAN).describe()
    # NaN base edge falls back to the band edge, never NaN proximal.
    assert _zone(base_proximal=NAN).proximal == 4010.0
    assert _zone(base_distal=INF).distal == 3990.0


def test_clusters_exclude_degenerate_zones():
    a = _zone(score=80.0)
    b = _zone(tf="H4", level=4005.0, top=4015.0, bottom=3995.0,
              score=70.0)
    bad = _zone(tf="H4", level=NAN, top=NAN, bottom=NAN, atr=NAN,
                score=NAN)
    clusters = find_clusters([a, bad, b])
    assert len(clusters) == 1
    assert clusters[0]["combined_score"] == 90.0
    assert all(math.isfinite(l) for l in clusters[0]["levels"])


# ---------------------------------------------------------- cache

def test_cache_nearby_degenerate_returns_empty():
    cache = ZoneCache()
    cache.swap([_zone(score=80.0),
                _zone(tf="H4", level=NAN, top=NAN, bottom=NAN)], [],
               "t1")
    assert cache.stats()["n_zones"] == 1  # NaN zone never published
    for price, atr, radius in ((NAN, 20.0, 2.0), (4000.0, NAN, 2.0),
                               (4000.0, INF, 2.0), (4000.0, 20.0, NAN),
                               (4000.0, 20.0, -1.0), (INF, 20.0, 2.0)):
        _, zones = cache.nearby(price, atr, radius_atr=radius)
        assert zones == []
    _, zones = cache.nearby(4000.0, 20.0)
    assert len(zones) == 1


# ---------------------------------------------------------- levels

def test_levels_degenerate_frames_and_params():
    assert detect_h4_supports(
        _frame(corrupt=lambda d: d.__setitem__("low", NAN))) == []
    assert detect_h4_supports(_frame(base=-4000.0)) == []
    assert detect_h4_supports(_frame().drop(columns=["low"])) == []
    assert detect_h4_supports(_frame(), swing_n=0) == []
    assert detect_h4_supports(_frame(), swing_n=-1) == []
    tol_nan = detect_h4_supports(_frame(), touch_tol_atr=NAN)
    tol_zero = detect_h4_supports(_frame(), touch_tol_atr=0.0)
    assert [l.tests for l in tol_nan] == [l.tests for l in tol_zero]
    pl = PreparedLevels(_frame())
    assert pl.support_at_or_below(NAN, 50) is None
    assert pl.nearest_support(INF, 50) is None
    assert pl.support_at_or_below(99999.0, NAN) is None


# ---------------------------------------------------------- pools

def test_pools_degenerate_params():
    assert liquidity_pools(_frame(), tol_atr=INF) == []
    assert liquidity_pools(_frame(), tol_atr=NAN) == []
    assert liquidity_pools(_frame(), tol_atr=-1.0) == []
    assert liquidity_pools(_frame(), lookback=-5) == []
    assert liquidity_pools(_frame(), lookback=0) == []
    for pool in liquidity_pools(_frame(), min_points=0):
        assert pool["points"] >= 3  # canon: 3+ equal points
        assert math.isfinite(pool["level"])


# ---------------------------------------------------------- store

def test_store_apply_degenerate_frame_never_crashes(tmp_path):
    store = ZoneStore(str(tmp_path / "z.db"))
    try:
        out = store.apply(
            {"H4": _frame(corrupt=lambda d: d.__setitem__(
                "close", NAN))}, "t-nan")
        assert out == []
        out = store.apply(
            {"H1": _frame(corrupt=lambda d: d.__setitem__(
                "high", INF))}, "t-inf")
        assert out == []
        assert store.apply(
            {"H4": _frame().drop(columns=["close"])}, "t-miss") == []
        assert store.active_zones() == []
        # A clean frame afterwards still catalogs (no poison).
        store.apply({"H4": _frame()}, "t-clean")
        assert all(math.isfinite(z.level)
                   for z in store.active_zones())
    finally:
        store.close()


def test_store_bulk_insert_degenerate_skipped(tmp_path):
    store = ZoneStore(str(tmp_path / "z.db"))
    try:
        bad = _zone(level=NAN, top=INF, bottom=-INF, score=NAN,
                    atr=NAN, swing_ts="2026-01-01T00:00:00+00:00")
        good = _zone(swing_ts="2026-01-02T00:00:00+00:00")
        assert store.bulk_insert([bad, good]) == 1
        assert [z.level for z in store.active_zones()] == [4000.0]
        assert store.load_active_via_rtree(NAN, 20.0) == []
        assert store.load_active_via_rtree(4000.0, INF) == []
    finally:
        store.close()


def test_apply_bar_degenerate_bar_is_no_evidence(tmp_path):
    store = ZoneStore(str(tmp_path / "z.db"))
    try:
        zone = _zone(status="active")
        for bar in ({"ts": "2026-01-01", "high": NAN, "low": NAN,
                     "close": NAN},
                    {"ts": "2026-01-01", "high": INF, "low": 0.0,
                     "close": INF},
                    {"ts": "2026-01-01", "high": -1.0, "low": -2.0,
                     "close": -1.5}):
            term, _ = store._apply_bar(zone, bar, None)
            assert term is None
        assert zone.touches == 0 and zone.status == "active"
        assert zone.swept_first is False
        assert zone.displacement_atr == 0.0
    finally:
        store.close()
