"""Geometry/friction audit regressions (2026-12-12 lane).

Defects: the geometry floor measured targets[0], so a far first
target passed while the nearest declared target sat inside noise;
tp_ladder banked fractions at clustered rungs (<1R apart, the
declared-ladder separation rule) and its log labels misaligned
when a rung was filtered.
"""
from itertools import pairwise

from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.live.management_profiles import tp_ladder


def test_floor_measures_nearest_target_not_first():
    # Long, ATR 10, inv 6 (>=0.5x). Targets declared far-first:
    # nearest is 5 = 0.5x ATR < 1.0 floor -> refuse.
    geo = assess_geometry(entry=2000.0, invalidation=1994.0,
                          targets=[2030.0, 2005.0], direction=1,
                          atr=10.0)
    assert geo.refused
    assert geo.tgt_x == 0.5


def test_floor_nearest_target_short_mirror():
    geo = assess_geometry(entry=2000.0, invalidation=2006.0,
                          targets=[1970.0, 1995.0], direction=-1,
                          atr=10.0)
    assert geo.refused
    assert geo.tgt_x == 0.5


def test_floor_passes_when_nearest_clears():
    geo = assess_geometry(entry=2000.0, invalidation=1994.0,
                          targets=[2030.0, 2012.0], direction=1,
                          atr=10.0)
    assert not geo.refused
    assert geo.tgt_x == 1.2


def test_tp_ladder_rungs_separated():
    # Zones clustered within 1R of each other: rungs must sit
    # >=1R apart (declared-ladder rule), not bank 50/25/25 at
    # effectively one level.
    zones = [{"proximal": 2020.0}, {"proximal": 2023.0},
             {"proximal": 2026.0}]
    lad = tp_ladder(entry=2000.0, stop=1990.0, direction=1,
                    zones_ahead=zones)
    rungs = [lad[k] for k in ("tp1", "tp2", "tp3")
             if lad[k] is not None]
    for a, b in pairwise(rungs):
        assert b - a >= 10.0  # 1R = 10
    pcts = [lad[f"tp{i}_pct"] for i in (1, 2, 3)]
    assert abs(sum(pcts) - 1.0) < 1e-9
    assert len(lad["log"]) == len(rungs)
