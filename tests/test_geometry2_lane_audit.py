"""Geometry lane audit (2026-12-13): degenerate floor/target paths.

Probe-confirmed on base 1b3fd0b: negative/bool prices and
truncated directions passed the geometry floor; a NaN declared
target read as "no target" and skipped the target check; a
wrong-side/at-entry rung was masked by a far rung; overflow
journaled inf distances.  The R floor read NaN spread as
"unassessed" (proceed), negative spread inflated net R, a
negative floor disabled the gate, string targets iterated
characters.  declare_ladder minted inf/negative rungs;
ladder_progress direction 0 / inf price banked every leg and
junk legs raised.  tp_ladder direction 0 banked at entry,
abs() accepted a wrong-side stop, a NaN zone minted a NaN TP.
floor_aware_invalidation raised on junk extra levels/bars and
selected on a negative entry bar.  scenario geometry raised
on junk direction and accepted negative prices.
"""
import math

import pytest

from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
    floor_verdict_block,
)
from goldenswing.execution.scenario_book import (
    scenario_geometry_reason,
    targets_as_prices,
)
from goldenswing.live.management_profiles import tp_ladder
from goldenswing.live.shared_mechanisms import (
    assess_r_floor,
    declare_ladder,
    ladder_progress,
    resolve_decision_geometry,
)
from goldenswing.playbooks.common import floor_aware_invalidation

NAN = float("nan")
INF = float("inf")


def _floor(**kw):
    base = {"entry": 2000.0, "invalidation": 1990.0,
            "targets": [2020.0], "direction": 1, "atr": 10.0}
    base.update(kw)
    return assess_geometry(**base)


def test_floor_clean_parity_and_degenerate_refusals():
    assert not _floor().refused
    assert _floor(entry=-100.0, invalidation=-110.0,
                  targets=[-80.0]).refused
    assert _floor(entry=True, invalidation=0.5,
                  targets=[3.0], direction=True, atr=1.0).refused
    assert _floor(direction=1.9).refused
    assert _floor(direction="1").refused
    assert _floor(entry="2000").refused
    assert _floor(entry=1e308, invalidation=-1e308,
                  targets=[1.5e308]).refused


def test_floor_corrupt_declared_target_never_skips_check():
    for targets in ([NAN], [INF], ["x"], [None], [True], [-5.0],
                    "2020", {2020.0: "x"}, [INF, 2020.0],
                    [NAN, 2020.0]):
        assert _floor(targets=targets).refused, targets
    # No declared target still skips, honestly.
    assert not _floor(targets=None).refused
    assert not _floor(targets=[]).refused


def test_floor_wrong_side_rung_not_masked_by_far_rung():
    assert _floor(targets=[2000.0, 2020.0]).refused
    assert _floor(targets=[1999.0, 2020.0]).refused
    geo = _floor(targets=[1995.0])
    assert geo.refused and "does not pay" in geo.detail


def test_floor_verdict_block_never_journals_nonfinite():
    geo = GeometryAssessment(refused=True, atr=INF, inv_x=NAN,
                             tgt_x=INF, range_x=-INF)
    block = floor_verdict_block(geo)
    for key in ("atr", "invalidation_atr", "target_atr",
                "range_atr"):
        assert block[key] is None
    assert "inf" not in block["line"]
    assert "nan" not in block["line"]


def _rfloor(**kw):
    base = {"entry_fill": 2000.0, "stop": 1990.0,
            "direction": 1, "targets": [2020.0]}
    base.update(kw)
    return assess_r_floor(**base)


def test_r_floor_clean_and_unassessed_parity():
    assert _rfloor()["decision"] == "trade"
    assert _rfloor(targets=[])["decision"] == "unassessed"
    assert _rfloor(targets=None)["decision"] == "unassessed"


def test_r_floor_degenerate_never_trades_or_proceeds():
    assert _rfloor(spread=NAN)["decision"] == "refuse"
    assert _rfloor(spread=INF)["decision"] == "refuse"
    assert _rfloor(spread=-4.0, targets=[2014.0])["decision"] \
        == "refuse"
    assert _rfloor(floor=-1.0, targets=[2001.0])["decision"] \
        == "refuse"
    assert _rfloor(floor=NAN)["decision"] == "refuse"
    assert _rfloor(floor=0.0)["decision"] == "refuse"
    assert _rfloor(direction=True)["decision"] == "refuse"
    assert _rfloor(direction=1.9)["decision"] == "refuse"
    assert _rfloor(entry_fill=-100.0, stop=-110.0,
                   targets=[-80.0])["decision"] == "refuse"
    assert _rfloor(direction=-1, stop=2010.0,
                   targets=[-100.0])["decision"] == "refuse"
    assert _rfloor(targets="4300")["decision"] == "refuse"
    assert _rfloor(targets=[NAN])["decision"] == "refuse"
    assert _rfloor(targets=[1999.0, 2020.0])["decision"] \
        == "refuse"


def test_declare_ladder_degenerate_is_empty_not_fabricated():
    clean = declare_ladder(entry=4260.0, stop=4245.0, direction=1,
                           targets=[4300.0])
    assert clean.tp1 == 4300.0 and clean.runner == 4330.0
    for kw in ({"entry": -100.0, "stop": -110.0, "direction": 1,
                    "targets": [-80.0]},
               {"entry": 2.0, "stop": 1.0, "direction": 1,
                    "targets": "4300"},
               {"entry": 1e308, "stop": 1.0, "direction": 1},
               {"entry": 2000.0, "stop": 1990.0, "direction": 0},
               {"entry": 2000.0, "stop": 1990.0, "direction": True},
               {"entry": 2000.0, "stop": 1990.0, "direction": 1,
                    "targets": [NAN]}):
        lad = declare_ladder(**kw)
        assert lad.tp1 is None and lad.legs == [], kw
        assert all(v is None or math.isfinite(v)
                   for v in lad.journal().values()
                   if isinstance(v, float))


def test_ladder_progress_degenerate_banks_nothing():
    lad = declare_ladder(entry=2000.0, stop=1990.0, direction=1)
    clean = ladder_progress(ladder=lad, direction=1, price=2025.0,
                            thesis_holds=True)
    assert [b[0] for b in clean["bank"]] == ["tp1", "tp2"]
    for kw in ({"direction": 0, "price": 2000.0},
               {"direction": 2, "price": 2025.0},
               {"direction": 1, "price": INF},
               {"direction": 1, "price": NAN},
               {"direction": 1, "price": -5.0}):
        prog = ladder_progress(ladder=lad, thesis_holds=True, **kw)
        assert prog["bank"] == [], kw
    junk = ladder_progress(
        ladder={"legs": ["x", {"role": "tp1", "price": 2010.0,
                               "fraction": 5.0},
                         {"role": "tp2", "price": NAN,
                          "fraction": 0.25}]},
        direction=1, price=2025.0, thesis_holds="false")
    assert junk["bank"] == [] and junk["runner_lives"] is False
    # A banked role named as one string is that role, not chars.
    prog = ladder_progress(ladder=lad, direction=1, price=2025.0,
                           banked="tp1", thesis_holds=True)
    assert [b[0] for b in prog["bank"]] == ["tp2"]


def test_resolve_decision_geometry_total_on_junk():
    out = resolve_decision_geometry(trigger_geometry="ab",
                                    executed_geometry=[1])
    assert out == {"decision_geometry": "executed",
                   "decision": {}, "evidence": {}}
    out = resolve_decision_geometry(trigger_geometry={"a": 1},
                                    executed_geometry={"b": 2})
    assert out["decision"] == {"b": 2}
    assert out["evidence"] == {"a": 1}


def test_tp_ladder_degenerate_no_rungs():
    clean = tp_ladder(entry=2000.0, stop=1990.0, direction=1,
                      zones_ahead=[{"proximal": 2020.0},
                                   {"proximal": 2023.0},
                                   {"proximal": 2026.0}])
    assert clean["tp1"] is not None
    for kw in ({"entry": 2000.0, "stop": 1990.0, "direction": 0},
               {"entry": 2000.0, "stop": 2010.0, "direction": 1},
               {"entry": NAN, "stop": 1990.0, "direction": 1},
               {"entry": -100.0, "stop": -110.0, "direction": 1},
               {"entry": 2000.0, "stop": 1990.0, "direction": True}):
        lad = tp_ladder(zones_ahead=[], **kw)
        assert lad["tp1"] is None and lad["tp1_pct"] == 0.0, kw
    # Corrupt zones are absent, never a NaN rung.
    lad = tp_ladder(entry=2000.0, stop=1990.0, direction=1,
                    zones_ahead=["x", {"proximal": NAN},
                                 {"proximal": "2050"},
                                 {"proximal": 2050.0}])
    rungs = [lad[k] for k in ("tp1", "tp2", "tp3")
             if lad[k] is not None]
    assert rungs and all(math.isfinite(r) and r > 2000.0
                         for r in rungs)


def test_floor_aware_selection_total_and_causal():
    high = [2010.0] * 30
    low = [1990.0] * 30
    assert floor_aware_invalidation(
        high, low, 2000.0, 1, 10.0, 25,
        extra_levels=["x", NAN, 1994.0]) == 1994.0
    assert floor_aware_invalidation(
        high, low, 2000.0, True, 10.0, 25,
        extra_levels=[1994.0]) is None
    assert floor_aware_invalidation(
        high, low, 2000.0, 1, 10.0, -5,
        extra_levels=[1994.0]) is None
    assert floor_aware_invalidation(
        ["x"] * 30, low, 2000.0, 1, 10.0, 25) is None
    assert floor_aware_invalidation(
        high, low, -2000.0, 1, 10.0, 25,
        extra_levels=[-1994.0]) is None
    assert floor_aware_invalidation(
        high, low, 2000.0, 1, NAN, 25,
        extra_levels=[1994.0]) is None


def test_scenario_geometry_total_and_positive():
    assert scenario_geometry_reason(
        entry=2000.0, stop=1990.0, targets=[2020.0],
        direction=1) is None
    assert scenario_geometry_reason(
        entry=2000.0, stop=1990.0, targets=[2020.0],
        direction="x") is not None
    assert scenario_geometry_reason(
        entry=-100.0, stop=-110.0, targets=[-80.0],
        direction=True) is not None
    assert scenario_geometry_reason(
        entry=2000.0, stop=1990.0, targets=[-80.0],
        direction=1) is not None
    with pytest.raises(TypeError):
        targets_as_prices([True, 2020.0])
    # Non-finite staged rungs ride through to the gate.
    assert scenario_geometry_reason(
        entry=2000.0, stop=1990.0,
        targets={"tp1": NAN, "tp2": 2020.0},
        direction=1) is not None
