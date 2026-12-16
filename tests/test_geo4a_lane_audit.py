"""geo4 slice A audit: geometry floor / R floor / ladders / hot
planner / tp_ladder / desk — strict finite/magnitude/direction
validation, no fabricated rungs, TP1 >= 1.50R, spacing >= 1R."""
import json
import math
import types

import pytest

from goldenswing.execution.consolidated_desk import DeskProposal, classify_trade_risk
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
    floor_verdict_block,
    floor_verdict_line,
)
from goldenswing.live.hot_scalp import HotScalpConfig, _plan_targets, _target_hierarchy
from goldenswing.live.management_profiles import tp_ladder
from goldenswing.live.shared_mechanisms import (
    LadderDeclaration,
    assess_r_floor,
    declare_ladder,
    ladder_progress,
)

NAN, INF = float("nan"), float("inf")


class HostileFloat:
    def __float__(self):
        raise RuntimeError("hostile __float__")


def counting_gen(n, value=115.0):
    state = {"n": 0}

    def gen():
        for _ in range(n):
            state["n"] += 1
            yield value
    return gen(), state


def hostile_iter():
    yield 115.0
    raise RuntimeError("hostile iterable")


# ---------------------------------------------------------- geometry
G = {"entry": 100.0, "invalidation": 90.0, "targets": [115.0],
         "direction": 1, "atr": 10.0}


def test_geo_controls():
    assert not assess_geometry(**G).refused
    assert not assess_geometry(
        entry=100, invalidation=97, targets=[110],
        direction=1, atr=10).refused
    r = assess_geometry(**{**G, "targets": [130, 115, 115]})
    assert not r.refused and r.tgt_x == 1.5


@pytest.mark.parametrize("kw", [
    {"atr": NAN}, {"atr": INF}, {"atr": -10}, {"atr": 0},
    {"atr": True}, {"atr": "10"}, {"atr": 1e-12},
    {"atr": 1e308}, {"entry": NAN}, {"entry": INF},
    {"entry": True}, {"entry": "100"}, {"entry": 1e308},
    {"entry": -100}, {"entry": 1e-9}, {"invalidation": 100},
    {"invalidation": 105}, {"invalidation": 98},
    {"targets": [100]}, {"targets": [95, 130]},
    {"targets": [NAN, 130]}, {"targets": ["115"]},
    {"targets": [True]}, {"targets": [1e308]},
    {"targets": [130, 105]}, {"direction": 0},
    {"direction": 2}, {"direction": True},
    {"direction": "1"}, {"direction": NAN},
    {"atr": HostileFloat()}, {"targets": [HostileFloat()]},
    {"targets": {115.0: "x"}}, {"targets": [115.0] * 65},
    {"targets": hostile_iter()},
])
def test_geo_corrupt_refused(kw):
    assert assess_geometry(**{**G, **kw}).refused


def test_geo_targets_consumption_capped():
    gen, st = counting_gen(20000)
    assert assess_geometry(**{**G, "targets": gen}).refused
    assert st["n"] <= 65


def test_geo_forged_and_foreign_verdict_refused():
    assert GeometryAssessment(refused=False).refused is True
    assert GeometryAssessment(
        refused=False, atr=10, inv_distance=1, inv_x=0.1,
        tgt_distance=5, tgt_x=0.5, range_distance=6,
        range_x=0.6).refused is True
    assert GeometryAssessment(refused="false").refused is True
    duck = types.SimpleNamespace(
        refused=False, inv_x=9.0, tgt_x=9.0, atr=10.0,
        inv_distance=90.0, tgt_distance=90.0,
        range_distance=180.0, range_x=18.0, detail="",
        reason_code=None)
    assert floor_verdict_block(duck)["verdict"] == "refused"
    assert floor_verdict_block(None)["verdict"] == "refused"
    assert "Refused" in floor_verdict_line(None)
    assert "Refused" in floor_verdict_line(duck)
    good = assess_geometry(**G)
    assert floor_verdict_block(good)["verdict"] == "passed"


# ---------------------------------------------------------- r floor
R = {"entry_fill": 100.0, "stop": 90.0, "direction": 1,
         "targets": [115.0], "spread": 0.0}


def test_rfloor_controls():
    assert assess_r_floor(**R)["decision"] == "trade"
    assert assess_r_floor(
        **{**R, "targets": [116.0], "spread": 4.0}
    )["decision"] == "refuse"
    assert assess_r_floor(
        **{**R, "targets": [115.0, 115.0]}
    )["decision"] == "trade"


@pytest.mark.parametrize("kw", [
    {"entry_fill": NAN}, {"entry_fill": "100"},
    {"entry_fill": True}, {"entry_fill": 1e308},
    {"stop": 110}, {"stop": 100}, {"targets": [95, 130]},
    {"targets": [NAN, 130]}, {"targets": ["115"]},
    {"targets": [1e308]}, {"spread": -4}, {"spread": NAN},
    {"spread": INF}, {"spread": "2"}, {"spread": True},
    {"floor": NAN}, {"floor": 0}, {"floor": -1},
    {"floor": "1.5"}, {"floor": True}, {"direction": 0},
    {"direction": 2}, {"direction": True},
    {"entry_fill": HostileFloat()},
    {"targets": hostile_iter()},
])
def test_rfloor_corrupt_refused(kw):
    assert assess_r_floor(**{**R, **kw})["decision"] == "refuse"


def test_rfloor_epsilon_and_huge_refused():
    r = assess_r_floor(entry_fill=3700.0, stop=3699.9999999,
                       direction=1, targets=[3700.0000002],
                       spread=0.0)
    assert r["decision"] == "refuse"
    r = assess_r_floor(entry_fill=1e308, stop=9e307, direction=1,
                       targets=[1.5e308], spread=0.0)
    assert r["decision"] == "refuse"


def test_rfloor_targets_consumption_capped():
    gen, st = counting_gen(20000)
    assert assess_r_floor(**{**R, "targets": gen})[
        "decision"] == "refuse"
    assert st["n"] <= 65


def test_rfloor_extension_bounded_and_marginal_vs_floor_arg():
    r = assess_r_floor(**{**R, "targets": [114.7]},
                       extension_levels=[(1e308, "trust me")])
    assert r["decision"] == "refuse"
    # floor=3.0: first pays 1.30R, nowhere near marginal
    # (3.0-0.25) — extension must not rescue.
    r = assess_r_floor(**{**R, "targets": [113.0], "floor": 3.0},
                       extension_levels=[(131.0, "census structure")])
    assert r["decision"] == "refuse"
    # Marginal vs the floor arg still rescues.
    r = assess_r_floor(**{**R, "targets": [128.0], "floor": 3.0},
                       extension_levels=[(131.0, "census structure")])
    assert r["decision"] == "plan_further"
    # Any-string provenance is not a real level.
    r = assess_r_floor(**{**R, "targets": [114.7]},
                       extension_levels=[{"level": 116.0,
                                          "source": "x"}])
    assert r["decision"] == "refuse"
    # Owner shape at the default floor still extends.
    r = assess_r_floor(**{**R, "targets": [114.7]},
                       extension_levels=[(116.0, "census structure")])
    assert r["decision"] == "plan_further"


# ---------------------------------------------------------- declare
L = {"entry": 100.0, "stop": 90.0, "direction": 1}


def test_declare_control_spacing_and_floor_rungs():
    lad = declare_ladder(**L, targets=[130, 115, 115, 125])
    assert (lad.tp1, lad.tp2, lad.runner) == (115.0, 125.0, 135.0)
    # No targets: plain rungs, but TP1 clears the 1.50R floor.
    lad = declare_ladder(**L)
    assert (lad.tp1, lad.tp2, lad.runner) == (115.0, 125.0, 135.0)
    # Sub-floor nearest, clearing further: plan further.
    lad = declare_ladder(**L, targets=[110.0, 125.0])
    assert lad.tp1 == 125.0


@pytest.mark.parametrize("kw", [
    {"targets": [100.1]}, {"targets": [95.0, 115.0]},
    {"targets": [90.0, 95.0]}, {"targets": [100.0]},
    {"targets": [1e308]}, {"targets": [NAN, 115]},
    {"targets": ["115"]}, {"stop": 110, "targets": [115]},
    {"direction": 0, "targets": [115]},
    {"targets": hostile_iter()},
])
def test_declare_corrupt_no_rungs(kw):
    lad = declare_ladder(**{**L, **kw})
    assert lad.tp1 is None and lad.legs == []


def test_declare_epsilon_risk_no_rungs():
    lad = declare_ladder(entry=3700.0, stop=3699.9999999,
                         direction=1, targets=[])
    assert lad.tp1 is None


def test_ladder_journal_json_safe():
    forged = LadderDeclaration(
        tp1=NAN, tp2=INF, runner="115",
        legs=[{"role": "tp1", "price": "115", "fraction": NAN,
               "r_multiple": 10 ** 400},
              {"role": "tp2", "price": True, "fraction": 5.0},
              "junk", {"role": 7, "price": 120.0,
                       "fraction": 0.25, "extra": object()}])
    text = json.dumps(forged.journal())
    assert "NaN" not in text and "Infinity" not in text
    assert '"115"' not in text
    assert LadderDeclaration(1, 2, 3, legs=123).journal()["legs"] == []
    good = declare_ladder(**L, targets=[115.0])
    json.dumps(good.journal())
    assert good.journal()["tp1"] == 115.0


def test_ladder_progress_fraction_sum_capped():
    prog = ladder_progress(
        ladder={"legs": [
            {"role": "tp1", "price": 110, "fraction": 1.0},
            {"role": "tp99", "price": 111, "fraction": 1.0}]},
        direction=1, price=115, banked=(), thesis_holds=True)
    assert sum(f for _, _, f in prog["bank"]) <= 1.0
    prog = ladder_progress(
        ladder={"legs": [
            {"role": "tp1", "price": 110.0, "fraction": 1.0},
            {"role": "tp2", "price": 110.0, "fraction": 1.0},
            {"role": "tp3", "price": 110.0, "fraction": 1.0}]},
        direction=1, price=110.0, thesis_holds=True)
    assert sum(f for _, _, f in prog["bank"]) <= 1.0
    lad = declare_ladder(entry=4260.0, stop=4245.0, direction=1,
                         targets=[4300.0])
    prog = ladder_progress(ladder=lad, direction=1, price=4315.0,
                           thesis_holds=True)
    assert [b[0] for b in prog["bank"]] == ["tp1", "tp2"]


# ---------------------------------------------------------- hot plan
CFG = HotScalpConfig()
P = {"hierarchy_prices": [115.0], "direction": 1, "entry_mid": 100.0,
         "spread": 0.0, "stop": 90.0, "cfg": CFG}


def test_plan_controls():
    assert _plan_targets(**P)["planned_objective"] == 115.0
    plan = _plan_targets(**{**P, "hierarchy_prices": [116.0],
                            "spread": 4.0})
    assert plan["planned_objective"] is None
    plan = _plan_targets(
        **{**P, "hierarchy_prices": [115.0, 115.0, 116.0, 125.0]})
    assert plan["planned_targets"] == [115.0, 125.0]
    # Unsorted hierarchy sorts nearest-first.
    plan = _plan_targets(**{**P, "hierarchy_prices": [130.0, 120.0],
                            "spread": 0.24})
    assert plan["planned_objective"] == 120.0
    assert [leg["price"] for leg in plan["legs"]] == [120.0, 130.0]


@pytest.mark.parametrize("kw", [
    {"hierarchy_prices": [NAN]}, {"hierarchy_prices": [INF]},
    {"hierarchy_prices": ["115"]}, {"hierarchy_prices": [True]},
    {"hierarchy_prices": [1e308]},
    {"hierarchy_prices": [-50.0], "direction": -1, "stop": 110.0},
    {"entry_mid": "100"}, {"entry_mid": NAN},
    {"stop": "90"}, {"stop": NAN},
    {"hierarchy_prices": [114.0], "spread": -4.0},
    {"hierarchy_prices": [112.0], "spread": -4.0},
    {"spread": "2"}, {"spread": NAN},
    {"direction": 0, "stop": 110.0, "hierarchy_prices": [85.0]},
    {"direction": 2, "spread": 2.0, "hierarchy_prices": [130.0]},
    {"direction": True},
    {"entry_mid": 3700.0, "stop": 3699.9999999,
         "hierarchy_prices": [3700.0000002]},
    {"hierarchy_prices": [100.0]},
    {"hierarchy_prices": [114.0, 116.0],
         "leg_kinds": ["m5", "htf_anchor"],
         "htf_objective": {"timeframe": "H1", "source": "made_up"}},
    {"hierarchy_prices": hostile_iter()},
])
def test_plan_corrupt_blocked(kw):
    plan = _plan_targets(**{**P, **kw})
    assert plan["planned_objective"] is None
    assert plan["planned_targets"] == []
    for leg in plan["legs"]:
        assert math.isfinite(leg["net_rr"])


@pytest.mark.parametrize("kw", [
    {"min_planned_net_rr": NAN}, {"min_planned_net_rr": True},
    {"min_planned_net_rr": "1.5"}, {"min_ladder_step_r": NAN},
    {"min_objective_separation_atr": NAN},
    {"min_planned_net_rr": INF}, {"friction_limit": NAN},
    {"max_setup_age_minutes": "45"}, {"enabled": "yes"},
    {"min_m5_bars": True}, {"fresh_m1_seconds": -1},
])
def test_hot_config_strict(kw):
    with pytest.raises(ValueError):
        HotScalpConfig(**kw)


def test_hot_hierarchy_direction_and_duplicates():
    pd = pytest.importorskip("pandas")
    idx = pd.date_range("2026-01-01", periods=20, freq="5min",
                        tz="UTC")
    m5 = pd.DataFrame({"open": [100.0] * 20, "high": [100.0] * 20,
                       "low": [99.0] * 20, "close": [100.0] * 20},
                      index=idx)
    htf = pd.DataFrame(
        {"open": [100.0] * 15,
         "high": [100, 100, 100, 120] + [100.0] * 11,
         "low": [99.0] * 15, "close": [100.0] * 15},
        index=pd.date_range("2026-01-01", periods=15, freq="15min",
                            tz="UTC"))
    objs = _target_hierarchy(m5, 1, 99.0, 100.0, atr=NAN,
                             m15=htf, h1=htf)
    prices = [o["price"] for o in objs]
    assert len(prices) == len(set(prices))
    assert _target_hierarchy(m5, 0, 99.0, 100.0, atr=1.0,
                             m15=htf) == []
    assert _target_hierarchy(m5, True, 99.0, 100.0, atr=1.0) == []


# ---------------------------------------------------------- tp_ladder
T = {"entry": 100.0, "stop": 90.0, "direction": 1}


def test_tpladder_controls():
    out = tp_ladder(**T, zones_ahead=[{"proximal": 130.0},
                                      {"proximal": 160.0}])
    assert out["tp1"] and out["tp2"] \
        and out["tp2"] - out["tp1"] >= 10.0
    assert (out["tp1"] - 100.0) / 10.0 >= 1.5
    # No zones: plain rungs clearing the floor.
    out = tp_ladder(**T, zones_ahead=[])
    assert out["tp1"] == 115.0 and out["tp3"] == 135.0
    # Valid top/bottom band: proximal edge is the near edge.
    out = tp_ladder(**T, zones_ahead=[{"top": 130.0,
                                       "bottom": 125.0}])
    assert out["tp1"] is not None and out["tp1"] >= 115.0
    # Corrupt entries dropped when a valid zone stands.
    out = tp_ladder(entry=2000.0, stop=1990.0, direction=1,
                    zones_ahead=["x", {"proximal": NAN},
                                 {"proximal": "2050"},
                                 {"proximal": 2050.0}])
    assert out["tp1"] is not None and out["tp1"] > 2000.0


@pytest.mark.parametrize("zones", [
    [{"proximal": 108.0}], [{"proximal": 116.0}],
    [{"proximal": 95.0}],
    [{"proximal": NAN}, {"proximal": "130"}],
    [{"proximal": NAN, "level": 130.0}],
    [{"proximal": 1e308}], [{"proximal": True}],
    [{"proximal": 80.0}, {"proximal": NAN},
     {"proximal": "130"}],
])
def test_tpladder_corrupt_or_subfloor_no_rungs(zones):
    out = tp_ladder(**T, zones_ahead=zones)
    assert out["tp1"] is None
    assert out["tp1_pct"] == 0.0


def test_tpladder_epsilon_risk_no_rungs():
    out = tp_ladder(entry=3700.0, stop=3699.9999999, direction=1,
                    zones_ahead=[])
    assert out["tp1"] is None


# ---------------------------------------------------------- desk
def _prop(**kw):
    # in_killzone declared: geo5c stopped defaulting an
    # unmeasured proposal into the killzone (unknown != in),
    # and this control is the clean-geometry LOW case.
    base = {"playbook": "probe", "direction": 1, "entry": 100.0,
                "stop": 90.0, "tp1": 115.0, "tp2": 125.0, "tp3": 135.0,
                "in_killzone": True}
    base.update(kw)
    return DeskProposal(**base)


def test_desk_control_low():
    assert classify_trade_risk(_prop()).risk_class == "LOW"


def test_desk_subfloor_close_rungs_not_low():
    prop = _prop(tp1=101.0, tp2=102.0, tp3=116.0)
    risk = classify_trade_risk(prop)
    assert risk.risk_class != "LOW" or prop.degenerate_reason()


def test_desk_rungs_under_1r_apart_not_low():
    prop = _prop(tp1=116.0, tp2=116.5, tp3=117.0)
    assert classify_trade_risk(prop).risk_class != "LOW"
    prop = _prop(tp1=115.0, tp2=115.0001, tp3=115.0002)
    assert classify_trade_risk(prop).risk_class != "LOW"


def test_desk_planned_r_net_of_spread():
    prop = _prop(tp1=116.0, tp2=None, tp3=None, spread=4.0)
    # attainable 102, risk 12, net (14-2)/12 = 1.0R
    assert prop.planned_r() == pytest.approx(1.0)
    assert classify_trade_risk(prop).risk_class == "HIGH"
    assert _prop(spread=-1.0).degenerate_reason()
    assert _prop(spread=NAN).degenerate_reason()


def test_desk_invalidation_side():
    prop = _prop(tp1=115.0, tp2=None, tp3=None,
                 invalidation_level=120.0)
    assert prop.degenerate_reason()
    assert classify_trade_risk(prop).risk_class == "HIGH"
    assert _prop(invalidation_level=100.0).degenerate_reason()
    assert not _prop(invalidation_level=95.0).degenerate_reason()
