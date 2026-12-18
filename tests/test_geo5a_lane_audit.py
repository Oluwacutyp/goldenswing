"""geo5 slice A audit: ladder / R-floor / geometry floor /
friction interplay — degenerate shapes prior rounds missed.

Fail-closed throughout: a corrupt floor/spread/target/ladder
refuses or banks nothing; it never mints a passing R, a
fabricated rung, or a banked fraction.
"""
from decimal import Decimal

import pytest

from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
)
from goldenswing.live.shared_mechanisms import (
    LadderDeclaration,
    assess_r_floor,
    declare_ladder,
    ladder_progress,
)

NAN, INF = float("nan"), float("inf")
R = {"entry_fill": 3700.0, "stop": 3690.0, "direction": 1,
     "targets": [3715.0], "spread": 0.0}
L = {"entry": 3700.0, "stop": 3690.0, "direction": 1}
G = {"entry": 3700.0, "invalidation": 3690.0,
     "targets": [3715.0], "direction": 1, "atr": 13.0}


class EvilDict(dict):
    def get(self, *a, **k):
        raise RuntimeError("hostile dict.get")


class EvilRepr:
    def __repr__(self):
        raise RuntimeError("hostile __repr__")


class HostileFloat:
    def __init__(self):
        self.called = False

    def __float__(self):
        self.called = True
        return 0.24


def _legs(tp1=3715.0, tp2=3725.0, runner=3735.0):
    return [
        {"role": "tp1", "price": tp1, "fraction": 0.50,
         "r_multiple": 1.5, "source": "structural_target"},
        {"role": "tp2", "price": tp2, "fraction": 0.25,
         "r_multiple": 2.5, "source": "r_rung"},
        {"role": "runner", "price": runner, "fraction": 0.25,
         "r_multiple": 3.5, "source": "r_rung"},
    ]


# ---------------------------------------------------------- controls
def test_controls_owner_shapes_still_work():
    # Owner live 2026-12-14: 1.47R first target extends to the
    # census head_shoulders level instead of refusing.
    res = assess_r_floor(
        entry_fill=3680.89, stop=3691.85, direction=-1,
        targets=[3664.44], spread=0.24,
        extension_levels=[(3659.45,
                           "census head_shoulders target")])
    assert res["decision"] == "plan_further"
    assert res["planned_target"] == 3659.45
    # Killzone far-entry shape: a stored ~50R structural rung
    # still declares (TP1 50R, spacing 1R) — envelope is 100R.
    lad = declare_ladder(entry=3700.0, stop=3699.0, direction=1,
                         targets=[3750.0])
    assert lad.tp1 == 3750.0
    assert lad.legs[0]["r_multiple"] == pytest.approx(50.0)
    prog = ladder_progress(ladder=lad, direction=1, price=3751.0,
                           thesis_holds=True)
    assert [b[0] for b in prog["bank"]] == ["tp1", "tp2"]
    assert prog["runner_lives"] is True
    assert not assess_geometry(**G).refused
    assert not assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.24).refused


# ---------------------------------------------------------- r floor
@pytest.mark.parametrize("floor", [1e-9, 0.5, 1.0, 1.49])
def test_rfloor_subfloor_floor_arg_never_disables_gate(floor):
    """floor=1e-9 traded a 0.001R target: a corrupt floor arg
    must not lower the owner's 1.50R net invariant."""
    target = 3700.0 + 10.0 * (floor + 0.005)
    res = assess_r_floor(**{**R, "targets": [target]},
                         floor=floor)
    assert res["decision"] == "refuse"


@pytest.mark.parametrize("kw", [
    {"targets": [1e7]},                      # 999630R absurd
    {"targets": [3715.0, 1e7]},              # far rung masks
    {"targets": [5600.0]},                   # >0.5x entry away
    {"stop": 1.0, "targets": [3715.0]},      # risk ~entry
    {"spread": 100.0, "targets": [3900.0]},  # spread >> risk
    {"spread": 10.5, "targets": [3900.0]},   # spread > risk
])
def test_rfloor_absurd_envelope_refused(kw):
    assert assess_r_floor(**{**R, **kw})["decision"] == "refuse"


def test_rfloor_extension_absurd_or_forged_source_skipped():
    base = {**R, "targets": [3714.7]}  # 1.47R marginal miss
    for ext in ([(1e7, "census structure")],
                [(5600.0, "census structure")],
                [(3716.0, "censusXYZ forged")],
                [(3716.0, "structural zones forged")],
                [EvilDict(level=3716.0, source="census x")]):
        res = assess_r_floor(**base, extension_levels=ext)
        assert res["decision"] == "refuse", ext
    # The real provenance families still extend.
    for src in ("census", "census head_shoulders target",
                "structural zone H1 supply",
                "opposing structural zone"):
        res = assess_r_floor(
            **base, extension_levels=[(3716.0, src)])
        assert res["decision"] == "plan_further", src


# ---------------------------------------------------------- declare
@pytest.mark.parametrize("kw", [
    {"spread": 100.0},                       # minted 11.5R TP1
    {"spread": 10.5, "targets": [3900.0]},
    {"stop": 1.0},                           # TP1 at 9248.5
    {"stop": 2700.0, "targets": [5600.0]},   # >0.5x entry away
    {"direction": -1, "stop": 4700.0, "targets": [1800.0]},
])
def test_declare_absurd_envelope_no_ladder(kw):
    lad = declare_ladder(**{**L, **kw})
    assert lad.tp1 is None and lad.legs == []


def test_declare_redeclaration_after_moved_entry():
    # Fill moved past the declared TP1: re-declaration on the
    # executed geometry must not keep the stale rung.
    lad = declare_ladder(entry=3720.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3780.0])
    assert lad.tp1 is None and lad.legs == []


# ------------------------------------------- forged / partial ladder
@pytest.mark.parametrize("legs", [
    _legs(tp1=1.0),                          # wrong-side TP1
    _legs()[:1],                             # partial: tp1 only
    _legs()[1:],                             # partial: no tp1
    _legs() + _legs()[:1],                   # duplicate role
    [{**leg, "fraction": 1.0} if leg["role"] == "tp1" else leg
     for leg in _legs()],                    # banks whole position
    [{**leg, "r_multiple": 0.5} if leg["role"] == "tp1" else leg
     for leg in _legs()],                    # sub-floor TP1
    [{**leg, "r_multiple": 1.6} if leg["role"] == "tp2" else leg
     for leg in _legs()],                    # rungs <1R apart
    [{**leg, "source": "made_up"} if leg["role"] == "tp1"
     else leg for leg in _legs()],
    [EvilDict(role="tp1", price=3715.0, fraction=0.5,
              r_multiple=1.5, source="r_rung")] + _legs()[1:],
])
def test_ladder_progress_forged_or_partial_banks_nothing(legs):
    prog = ladder_progress(ladder={"legs": legs}, direction=1,
                           price=3800.0, thesis_holds=True)
    assert prog["bank"] == []
    assert prog["runner_lives"] is False


@pytest.mark.parametrize("banked", [
    (x for x in ["tp1"]),                    # generator state
    {"tp1": 1},                              # dict state
    ["tp2"],                                 # tp2 without tp1
    ["runner"],                              # runner never banks
    ["tp1", "tp1", "junk"],
    123,
])
def test_ladder_progress_corrupt_banked_state_banks_nothing(banked):
    lad = declare_ladder(**L, targets=[3715.0])
    prog = ladder_progress(ladder=lad, direction=1, price=3800.0,
                           banked=banked, thesis_holds=True)
    assert prog["bank"] == [], banked
    assert prog["runner_lives"] is False


def test_ladder_progress_no_ladder_runner_does_not_live():
    for lad in (None, {}, {"legs": []},
                LadderDeclaration(None, None, None, [])):
        prog = ladder_progress(ladder=lad, direction=1,
                               price=3700.0, thesis_holds=True)
        assert prog["bank"] == [] and prog["runner_lives"] is False
    lad = declare_ladder(**L, targets=[3715.0])
    prog = ladder_progress(ladder=lad, direction=0, price=3800.0,
                           thesis_holds=True)
    assert prog["bank"] == [] and prog["runner_lives"] is False


def test_ladder_journal_inconsistent_declaration_is_empty():
    forged = LadderDeclaration(
        tp1=9999.0, tp2=1.0, runner=2.0, legs=_legs())
    assert forged.journal() == {
        "tp1": None, "tp2": None, "runner": None, "legs": [],
        "fractions": [0.5, 0.25, 0.25]}
    partial = LadderDeclaration(
        tp1=3715.0, tp2=None, runner=None, legs=_legs()[:1])
    assert partial.journal()["legs"] == []
    assert partial.journal()["tp1"] is None
    # Mutating a returned ladder's legs into inconsistency
    # must not journal (or bank) the mutated geometry.
    lad = declare_ladder(**L, targets=[3715.0])
    lad.legs[0]["price"] = 1.0
    assert lad.journal()["legs"] == []
    prog = ladder_progress(ladder=lad, direction=1, price=3800.0,
                           thesis_holds=True)
    assert prog["bank"] == [] and prog["runner_lives"] is False


# ---------------------------------------------------------- geometry
@pytest.mark.parametrize("kw", [
    {"targets": [1e7]},                      # 768946x ATR pass
    {"targets": [3715.0, 1e7]},              # far rung masks
    {"invalidation": 1.0},                   # 284x ATR stop
    {"atr": 1900.0, "invalidation": 3130.0,
     "targets": None},                       # ATR >0.5x entry
    {"atr": 0.04, "invalidation": 3695.0,
     "targets": [3720.0]},                   # 125x/500x ATR
])
def test_geometry_absurd_envelope_refused(kw):
    assert assess_geometry(**{**G, **kw}).refused


def test_geometry_forged_pass_at_epsilon_floor_refused():
    a = GeometryAssessment(
        refused=False, inv_distance=0.037, tgt_distance=0.037,
        range_distance=0.074, atr=0.037, inv_x=1.0, tgt_x=1.0,
        range_x=2.0)
    assert a.refused is True
    b = GeometryAssessment(
        refused=False, inv_distance=3700.0,
        tgt_distance=9996300.0, range_distance=10000000.0,
        atr=13.0, inv_x=3700.0 / 13.0,
        tgt_x=9996300.0 / 13.0, range_x=10000000.0 / 13.0)
    assert b.refused is True


# ---------------------------------------------------------- friction
def test_friction_strict_number_shapes():
    hostile = HostileFloat()
    base = {"entry": 3700.0, "stop": 3690.0}
    assert assess_entry_friction(
        **{**base, "spread_price": hostile}).refused
    assert hostile.called is False
    # Exact Decimal is the sizing path's own number shape
    # (exec9c): measured honestly, never refused unmeasured
    # — and a wide Decimal spread still refuses on ratio.
    for kw in ({"spread_price": Decimal("0.24")},
               {"entry": Decimal(3700), "spread_price": 0.24},
               {"spread_points": Decimal(240), "point": 0.001},
               {"spread_points": 240, "point": Decimal("0.001")}):
        assert not assess_entry_friction(
            **{**base, **kw}).refused, kw
    assert assess_entry_friction(
        **{**base, "spread_price": Decimal("2.4")}).refused


def test_friction_hostile_repr_never_raises():
    a = assess_entry_friction(entry=EvilRepr(), stop=3690.0,
                              spread_price=0.24)
    assert a.refused
    b = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=EvilRepr())
    assert b.refused


@pytest.mark.parametrize("kw", [
    {"stop": 1000.0, "spread_price": 270.0},   # stop 73% of entry
    {"stop": 1800.0, "spread_price": 190.0},   # stop >0.5x entry
])
def test_friction_absurd_envelope_refused(kw):
    a = assess_entry_friction(entry=3700.0, **kw)
    assert a.refused


def test_friction_forged_pass_at_epsilon_floor_refused():
    a = FrictionAssessment(refused=False, spread_price=0.01,
                           stop_distance=0.1, ratio=0.1)
    assert a.refused is True
