"""Geo9 slice A: ladder / r-floor / friction degenerate audit.

Beyond round8 (callback machinery mutation, constant
rebinding): leet/percent/entity/combining key respellings in
ladder journals, generator extension levels, boundary
dressing in rendered R/x-ATR/ratio, secret-shaped strings in
reasons/labels/details, truthiness dress in the hold policy,
type-dress in re-entry anchors, aliased decision geometry.
Honest controls pass exactly at the floors.
"""
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
    floor_verdict_block,
    floor_verdict_line,
)
from goldenswing.live.shared_mechanisms import (
    assess_r_floor,
    assess_tp1_qualification,
    declare_ladder,
    hold_policy_decision,
    ladder_progress,
    resolve_decision_geometry,
    resolve_reentry_anchor,
)

SECRET = "sk-live-1234567890abcdefXYZ"


def _journal():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3720.0, 3730.0, 3740.0])
    return lad.journal()


def _bank(journal):
    return ladder_progress(ladder=journal, direction=1,
                           price=3750.0, banked=(),
                           thesis_holds=True)["bank"]


# ------------------------------------------------ honest controls
def test_honest_exact_floors_pass():
    # TP1 exactly 1.50R, rungs exactly 1.0R apart.
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert r["decision"] == "trade" and r["first_net_r"] == 1.5
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0, 3735.0])
    assert _bank(lad.journal())
    # Invalidation exactly 0.30xATR, target exactly 1.00xATR.
    g = assess_geometry(entry=3700.0, invalidation=3697.0,
                        targets=[3710.0], direction=1, atr=10.0)
    assert g.refused is False
    # Friction exactly 0.10 passes; Fraction dress is honest.
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=1.0).refused is False
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(7430, 2)])["decision"] == "trade"
    # Exact Decimal is friction's sizing shape and, since
    # geo14, geometry's exact shape too: measured exact,
    # exact floor passes and a hair under refuses (the
    # geo9 refuse-unmeasured doctrine is superseded;
    # r-floor still refuses Decimal unmeasured).
    assert assess_entry_friction(
        entry=Decimal(3700), stop=Decimal(3690),
        spread_price=Decimal("0.24")).refused is False
    assert assess_geometry(
        entry=Decimal(3700), invalidation=Decimal(3697),
        targets=[Decimal(3710)], direction=1,
        atr=Decimal(10)).refused is False
    assert assess_geometry(
        entry=Decimal(3700), invalidation=3690.0,
        targets=[Decimal(3710) - Decimal("1e-18")],
        direction=1, atr=10.0).refused is True
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[Decimal(3715)])["decision"] == "refuse"


def test_honest_extension_list_and_source_pass():
    r = assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.7],
        extension_levels=[(3716.0, "census head_shoulders target")])
    assert r["decision"] == "plan_further"
    assert r["extension_source"] == "census head_shoulders target"


# --------------------------------------- respelled journal keys
@pytest.mark.parametrize("key", [
    "tpI", "tp|", "tp!", "tp1\u0301", "t\u0301p1", "%74p1",
    "tp%31", "&#116;p1", "tp&#49;", "\\u0074p1", "tp1\u2060",
    "tp1\u00ad", "tp1\u180e", "leg5", "1egs", "fraction5",
    "fracti0ns", "runn3r", "t.p.1", "tp%2531",
])
def test_respelled_journal_key_banks_nothing(key):
    journal = _journal()
    journal[key] = 9999.0
    assert _bank(journal) == []


def test_honest_journal_extra_metadata_still_banks():
    journal = _journal()
    journal["note"] = "desk"
    assert _bank(journal)


# ------------------------------------------ generator extensions
def test_generator_extension_levels_are_measured():
    def gen():
        yield (3716.0, "census head_shoulders target")

    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3714.7],
                       extension_levels=gen())
    assert r["decision"] == "plan_further"
    assert r["planned_target"] == 3716.0


def test_generator_targets_mutating_extension_list_no_forge():
    ext = [(3716.0, "census real")]

    def gen():
        ext.append((3799.0, "census forged"))
        yield 3714.7

    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=gen(),
                       extension_levels=ext)
    assert r["planned_target"] == 3716.0


# ------------------------------------------- boundary dressing
def test_subfloor_r_not_rendered_as_floor():
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3714.999])
    assert r["decision"] == "refuse"
    assert "1.50R net < 1.50R" not in r["reason"]
    assert "3715.00 pays" not in r["reason"]
    q = assess_tp1_qualification(entry=3700.0, stop=3690.0,
                                 direction=1, targets=[3709.999],
                                 floor=1.0)
    assert q["decision"] == "refuse"
    assert "1.00R < the family 1.00R" not in q["reason"]


def test_subfloor_geometry_not_rendered_as_floor():
    g = assess_geometry(entry=3700.0, invalidation=3697.001,
                        targets=[3710.0], direction=1, atr=10.0)
    assert g.refused and "0.30x ATR < 0.30x ATR" not in g.detail
    g = assess_geometry(entry=3700.0, invalidation=3697.0,
                        targets=[3709.999], direction=1, atr=10.0)
    assert g.refused and "1.00x ATR < 1.00x ATR" not in g.detail


def test_over_limit_friction_not_rendered_as_limit():
    f = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=1.0000001)
    assert f.refused and "= 0.100 > 0.10" not in f.detail
    assert "setup stays alive" in f.detail


# ------------------------------------------------ secret strings
def test_secret_extension_source_dropped():
    r = assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.7],
        extension_levels=[(3716.0, f"census {SECRET}")])
    assert r["decision"] == "refuse"
    assert SECRET not in r["reason"]


def test_secret_detail_never_journaled():
    g = GeometryAssessment(refused=True, detail=f"token={SECRET}")
    assert SECRET not in g.detail
    assert SECRET not in floor_verdict_line(g)
    assert SECRET not in floor_verdict_block(g)["detail"]
    f = FrictionAssessment(refused=True, detail=f"api_key={SECRET}")
    assert SECRET not in f.detail
    g2 = assess_geometry(entry=SECRET, invalidation=3690.0,
                         targets=[3720.0], direction=1, atr=10.0)
    assert g2.refused and SECRET not in g2.detail
    f2 = assess_entry_friction(entry=SECRET, stop=3690.0,
                               spread_price=0.24)
    assert f2.refused and SECRET not in f2.detail


def test_decimal_overflow_spread_refused_unjournaled():
    f = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=Decimal("1E+999999"))
    assert f.refused and f.spread_price is None
    assert "inf" not in f.detail


# --------------------------------------------- hold / anchor dress
@pytest.mark.parametrize("kw", [
    {"thesis_intact": "false"},
    {"structure_intact": "no"},
    {"closed_through_invalidation": "false"},
    {"within_validity": "false"},
    {"thesis_intact": 1},
    {"thesis_intact": object()},
])
def test_hold_policy_truthiness_dress_never_holds(kw):
    base = {"thesis_intact": True, "structure_intact": True,
            "closed_through_invalidation": False}
    assert hold_policy_decision(**{**base, **kw})["hold"] is False


def test_hold_policy_honest_and_raising_bool():
    assert hold_policy_decision(
        thesis_intact=True, structure_intact=True,
        closed_through_invalidation=False)["hold"] is True

    class Evil:
        def __bool__(self):
            raise RuntimeError("boom")

    assert hold_policy_decision(
        thesis_intact=Evil(), structure_intact=True,
        closed_through_invalidation=False)["hold"] is False


def test_anchor_type_dress_and_raising_signal():
    class Sig:
        def __init__(self):
            self.live_context = {"day": {"range": {
                "high": "3710", "low": True}}}

    assert resolve_reentry_anchor(playbook="x", signal=Sig()) is None

    class Raising:
        @property
        def live_context(self):
            raise RuntimeError("boom")

    assert resolve_reentry_anchor(
        playbook="x", signal=Raising()) is None
    honest = resolve_reentry_anchor(
        playbook="x",
        ctx={"reentry_anchor": {"top": 3710.0, "bottom": 3690.0,
                                "tf": "H1", "kind": "explicit"}})
    assert honest == {"top": 3710.0, "bottom": 3690.0,
                      "tf": "H1", "kind": "explicit"}


def test_decision_geometry_snapshot_not_aliased_or_secret():
    executed = {"tp1": 3720.0, "legs": [{"price": 3720.0}],
                "note": SECRET}
    out = resolve_decision_geometry(
        trigger_geometry={"note": SECRET},
        executed_geometry=executed)
    executed["legs"][0]["price"] = 1.0
    executed["tp1"] = 1.0
    assert out["decision"]["tp1"] == 3720.0
    assert out["decision"]["legs"][0]["price"] == 3720.0
    assert SECRET not in str(out)


# --------------------------------------- composed rehearsal
def test_composed_honest_passes_forged_twin_refused_named():
    g = assess_geometry(entry=3700.0, invalidation=3690.0,
                        targets=[3720.0], direction=1, atr=10.0)
    f = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=0.24)
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert g.refused is False and f.refused is False
    assert r["decision"] == "trade" and _bank(_journal())
    forged = _journal()
    forged["tpI"] = 3701.0
    assert _bank(forged) == []
    thin = assess_geometry(entry=3700.0, invalidation=3699.0,
                           targets=[3720.0], direction=1, atr=10.0)
    assert thin.refused and "geometry floor" in thin.detail
