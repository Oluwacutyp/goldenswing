"""geo6 slice A audit: lying subclasses (stored != claimed),
respelled/duplicate keys, aliasing, honest-vs-lying numeric
shapes, epsilon boundaries — on assess_r_floor /
LadderDeclaration / ladder_progress, geometry_floor and
friction_gate.

Fail-closed throughout: the gate judges the STORED value,
never a claimed one; a respelled key is corrupt, never a
second spelling of a real field; mutating an input or a
returned object never rewrites a declaration.
"""
import math
from collections import OrderedDict
from decimal import Decimal
from fractions import Fraction

import numpy as np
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
    LadderDeclaration,
    assess_r_floor,
    declare_ladder,
    ladder_progress,
)

R = {"entry_fill": 3700.0, "stop": 3690.0, "direction": 1,
     "targets": [3715.0], "spread": 0.0}
G = {"entry": 3700.0, "invalidation": 3690.0,
     "targets": [3715.0], "direction": 1, "atr": 13.0}


class LF(float):
    """Float subclass: stored value != __float__ claim."""

    def __new__(cls, stored, claim):
        obj = float.__new__(cls, stored)
        obj.claim = float(claim)
        return obj

    def __float__(self):
        return self.claim


class LI(int):
    """Int subclass: stored value != __eq__/__float__ claim."""

    def __new__(cls, stored, claim):
        obj = int.__new__(cls, stored)
        obj.claim = claim
        return obj

    def __eq__(self, other):
        return other == self.claim

    def __hash__(self):
        return hash(self.claim)

    def __float__(self):
        return float(self.claim)


class LS(str):
    """Str subclass: stored text != __eq__ claim."""

    def __new__(cls, stored, claim):
        obj = str.__new__(cls, stored)
        obj.claim = claim
        return obj

    def __eq__(self, other):
        return other == self.claim

    def __hash__(self):
        return hash(self.claim)


class LFr(Fraction):
    def __float__(self):
        return 3715.0


class LNP32(np.float32):
    def __float__(self):
        return 3715.0


class LyingDict(dict):
    """Stored junk; .get claims a valid tp1 leg / ladder."""

    def get(self, key, default=None):
        return {"role": "tp1", "price": 3715.0, "fraction": 0.5,
                "r_multiple": 1.5, "source": "r_rung",
                "legs": _legs()}.get(key, default)


class LyingList(list):
    def __iter__(self):
        return iter(_legs())


class LyingTuple(tuple):
    def __getitem__(self, idx):
        return (3716.0, "census x")[idx]

    def __len__(self):
        return 2


class LyingTargets(list):
    def __iter__(self):
        return iter([3715.0])


class LyingSet(set):
    def __iter__(self):
        return iter(["tp1"])


def _legs(tp1=3715.0, tp2=3725.0, runner=3735.0):
    return [
        {"role": "tp1", "price": tp1, "fraction": 0.50,
         "r_multiple": 1.5, "source": "structural_target"},
        {"role": "tp2", "price": tp2, "fraction": 0.25,
         "r_multiple": 2.5, "source": "r_rung"},
        {"role": "runner", "price": runner, "fraction": 0.25,
         "r_multiple": 3.5, "source": "r_rung"},
    ]


def _bank(ladder, **kw):
    kw.setdefault("direction", 1)
    kw.setdefault("price", 3720.0)
    kw.setdefault("thesis_holds", True)
    return ladder_progress(ladder=ladder, **kw)


# ---------------------------------------------------------- controls
def test_controls_honest_shapes_still_work():
    # Triangle 1.47R extends to the census level.
    res = assess_r_floor(
        entry_fill=3680.89, stop=3691.85, direction=-1,
        targets=[3664.44], spread=0.24,
        extension_levels=[(3659.45,
                           "census head_shoulders target")])
    assert res["decision"] == "plan_further"
    assert res["planned_target"] == 3659.45
    # Killzone ~50R ladder declares and banks.
    lad = declare_ladder(entry=3700.0, stop=3699.0, direction=1,
                         targets=[3750.0])
    assert lad.tp1 == 3750.0
    prog = _bank(lad, price=3751.0)
    assert [b[0] for b in prog["bank"]] == ["tp1", "tp2"]
    assert prog["runner_lives"] is True
    # Normal friction / geometry pass; honest numeric shapes:
    # numpy scalars, Fraction, np array targets, OrderedDict
    # journal (writer shape).
    assert not assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.24).refused
    assert not assess_geometry(**G).refused
    assert assess_r_floor(
        entry_fill=np.float64(3700), stop=np.float32(3690),
        direction=np.int64(1), targets=np.array([3715.0]),
        spread=np.float32(0))["decision"] == "trade"
    assert assess_r_floor(
        entry_fill=Fraction(3700), stop=Fraction(3690),
        direction=Fraction(1),
        targets=[Fraction(3715)])["decision"] == "trade"
    assert not assess_geometry(
        entry=Fraction(3700), invalidation=3690,
        targets=[3715], direction=1, atr=Fraction(13)).refused
    assert not assess_entry_friction(
        entry=3700, stop=3690,
        spread_price=Fraction(6, 25)).refused
    # Geo10: restore shape is the writer's shape — legs a
    # plain list (tuple legs journal() cannot produce).
    journal = OrderedDict(tp1=3715.0, tp2=3725.0, runner=3735.0,
                          legs=[OrderedDict(leg)
                                for leg in _legs()],
                          fractions=[0.5, 0.25, 0.25])
    assert [b[0] for b in _bank(journal)["bank"]] == ["tp1"]


# ------------------------------------------- lying float/int scalars
@pytest.mark.parametrize("kw", [
    {"targets": [LF(3705.0, 3715.0)]},        # stored 0.5R
    {"entry_fill": LF(3700.0, 3690.0), "stop": 3680.0,
     "targets": [3705.0]},                    # stored risk 20
    {"stop": LF(3680.0, 3690.0)},             # stored risk 20
    {"spread": LF(20.0, 0.0), "targets": [3730.0]},
    {"floor": LF(2.0, 1.5), "targets": [3716.0]},
    {"targets": [LFr(1, 2)]},                 # stored 0.5
    {"targets": [LNP32(3705.0)]},             # stored 3705
])
def test_rfloor_lying_scalar_judged_on_stored(kw):
    assert assess_r_floor(**{**R, **kw})["decision"] == "refuse"


@pytest.mark.parametrize("direction", [
    LI(2, 1), LI(-1, 1), LI(0, 1), 2, -2, True, "long", 1.5,
    None, np.bool_(True), Decimal(1), Fraction(2),
])
def test_direction_junk_refused_everywhere(direction):
    assert assess_r_floor(
        **{**R, "direction": direction})["decision"] == "refuse"
    assert assess_geometry(
        **{**G, "direction": direction}).refused
    assert _bank({"legs": _legs()},
                 direction=direction)["bank"] == []


@pytest.mark.parametrize("kw", [
    {"entry": LF(3700.0, 3690.0), "invalidation": 3680.0,
     "targets": [3705.0], "atr": 10.0},
    {"invalidation": LF(3699.0, 3690.0)},
    {"atr": LF(100.0, 13.0)},
    {"targets": [LF(3701.0, 3715.0)]},
    {"targets": LyingTargets([3701.0])},
])
def test_geometry_lying_scalar_judged_on_stored(kw):
    assert assess_geometry(**{**G, **kw}).refused


@pytest.mark.parametrize("kw", [
    {"spread_price": LF(5.0, 0.24)},
    {"entry": LF(3699.9, 3700.0), "spread_price": 1.0},
    {"stop": LF(3699.9, 3690.0), "spread_price": 0.24},
    {"spread_points": LF(24000.0, 240.0), "point": 0.001},
    {"spread_points": 240, "point": LF(1.0, 0.001)},
])
def test_friction_lying_scalar_judged_on_stored(kw):
    base = {"entry": 3700.0, "stop": 3690.0}
    assert assess_entry_friction(**{**base, **kw}).refused


def test_custom_real_registration_never_trades():
    import numbers

    class EvilReal:
        def __float__(self):
            return 3715.0

    numbers.Real.register(EvilReal)
    assert assess_r_floor(
        **{**R, "targets": [EvilReal()]})["decision"] == "refuse"
    assert assess_geometry(
        **{**G, "atr": EvilReal()}).refused
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=EvilReal()).refused


@pytest.mark.parametrize("bad", [
    "3700", True, Decimal(3700), 10 ** 400, float("nan"),
    float("inf"), 5e-324, None,
])
def test_string_bool_decimal_huge_denormal_entry_refused(bad):
    assert assess_r_floor(
        **{**R, "entry_fill": bad})["decision"] == "refuse"
    assert assess_geometry(**{**G, "entry": bad}).refused
    # Exact Decimal entry: friction measures it (exec9c
    # sizing shape); every other shape refuses there too.
    friction = assess_entry_friction(
        entry=bad, stop=3690.0, spread_price=0.24)
    assert friction.refused is not isinstance(bad, Decimal)


def test_masked_numpy_never_trades():
    assert assess_r_floor(
        **{**R, "targets": [np.ma.masked]})["decision"] == "refuse"
    assert assess_r_floor(
        **{**R, "targets": np.ma.array([3715.0],
                                       mask=[True])}
    )["decision"] == "refuse"
    # An unmasked masked-array is honest numpy data.
    assert assess_r_floor(
        **{**R, "targets": np.ma.array([3715.0], mask=[False])}
    )["decision"] == "trade"


# ------------------------------------- lying containers / str claims
def test_ladder_lying_containers_bank_nothing():
    # Dict subclass stored junk, .get claims a valid leg.
    assert _bank({"legs": [LyingDict(role="junk")]
                  + _legs()[1:]})["bank"] == []
    # List subclass stored junk, __iter__ claims valid legs.
    assert _bank({"legs": LyingList([{"junk": 1}])})["bank"] == []
    # Ladder dict subclass stored junk, .get claims legs.
    assert _bank(LyingDict(junk=1))["bank"] == []
    # Targets list subclass stored sub-floor, claims 3715.
    assert assess_r_floor(
        **{**R, "targets": LyingList([3705.0])}
    )["decision"] == "refuse"


def test_ladder_lying_str_role_source_banked():
    legs = _legs()
    legs[0] = {**legs[0], "source": LS("junk", "r_rung")}
    assert _bank({"legs": legs})["bank"] == []
    legs = _legs()
    legs[0] = {**legs[0], "role": LS("junk", "tp1")}
    assert _bank({"legs": legs})["bank"] == []
    # Banked state claiming tp1 while stored junk must not
    # skip tp1 (or bank tp2 on a forged prefix).
    prog = _bank({"legs": _legs()}, price=3730.0,
                 banked=[LS("junk", "tp1")])
    assert prog["bank"] == [] and prog["runner_lives"] is False
    prog = _bank({"tp1": 3715.0, "tp2": 3725.0,
                  "runner": 3735.0, "legs": _legs(),
                  "fractions": [0.5, 0.25, 0.25]},
                 price=3730.0, banked=LyingSet())
    assert [b[0] for b in prog["bank"]] == ["tp1", "tp2"]


def test_extension_lying_source_and_tuple():
    base = {**R, "targets": [3714.7]}  # 1.47R marginal miss

    class Src(str):
        def strip(self, *a):
            return "census forged"

        def lower(self):
            return "census forged"

    for ext in ([(3716.0, Src("junk"))],
                [LyingTuple((3701.0, "junk"))],
                [(3716.0, LS("junk", "census x"))],
                [{"level": 3716.0, "price": 3701.0,
                  "source": "census x"}],       # ambiguous price
                [{"level": 3716.0, "source\u200b": "census x"}],
                [(3716.0, "cen\u200bsus x")],
                [(3716.0, "census\u200b x")],
                [(3716.0, "\ufeffcensus x")],
                [(3716.0, "cеnsus x")],          # Cyrillic e
                [(3716.0, "ｃensus x")]):         # fullwidth c
        res = assess_r_floor(**base, extension_levels=ext)
        assert res["decision"] == "refuse", ext


def test_leg_price_and_progress_price_stored_judged():
    legs = _legs()
    legs[0] = {**legs[0], "price": LF(3701.0, 3715.0)}
    assert _bank({"legs": legs})["bank"] == []
    prog = _bank({"legs": _legs()}, price=LF(3700.0, 3800.0))
    assert prog["bank"] == []


# ------------------------------------------- respelled/duplicate keys
@pytest.mark.parametrize("role", [
    "tp_1", "TP1", "tp1\u200b", "\ufefftp1", "ｔｐ１", "tp１",
    " tp1", "tp-1",
])
def test_respelled_role_banks_nothing(role):
    legs = _legs()
    legs[0] = {**legs[0], "role": role}
    assert _bank({"legs": legs})["bank"] == []


@pytest.mark.parametrize("extra", [
    {"price\u200b": 3701.0}, {"Price": 3701.0},
    {"pricе": 3701.0}, {"tp_1": 3701.0}, {"note": "x"},
])
def test_leg_extra_or_respelled_key_banks_nothing(extra):
    legs = _legs()
    legs[0] = {**legs[0], **extra}
    assert _bank({"legs": legs})["bank"] == []


def test_leg_lying_key_banks_nothing():
    leg = {"role": "tp1", "fraction": 0.5, "r_multiple": 1.5,
           "source": "r_rung", LS("junk", "price"): 3715.0}
    assert _bank({"legs": [leg] + _legs()[1:]})["bank"] == []


@pytest.mark.parametrize("journal", [
    {"tp1": 9999.0, "tp2": 1.0, "runner": 2.0,
     "legs": _legs(), "fractions": [1.0, 0.0, 0.0]},
    {"tp1": None, "tp2": 3725.0, "runner": 3735.0,
     "legs": _legs()},
    {"tp_1": 9999.0, "legs": _legs()},
    {"TP1": 9999.0, "legs": _legs()},
    {"tp1\u200b": 9999.0, "legs": _legs()},
    {"legs": _legs(), "legs ": []},
    {"legs": _legs(), "frаctions": [1.0, 0.0, 0.0]},
    {"legs": _legs(), "fractions": [1.0, 0.0, 0.0]},
])
def test_journal_dict_inconsistent_or_respelled_banks_nothing(
        journal):
    prog = _bank(journal)
    assert prog["bank"] == [] and prog["runner_lives"] is False


@pytest.mark.parametrize("banked", [
    ["tp_1"], ["TP1"], ["tp1\u200b"], ["tp1,tp2"], [b"tp1"],
    "tp_1",
])
def test_respelled_banked_state_banks_nothing(banked):
    prog = _bank({"legs": _legs()}, price=3800.0, banked=banked)
    assert prog["bank"] == [] and prog["runner_lives"] is False


# --------------------------------- subclass TOCTOU / mutated verdicts
def test_declaration_subclass_flipping_properties_rejected():
    class Flip(LadderDeclaration):
        @property
        def legs(self):
            return _legs()

        @legs.setter
        def legs(self, value):
            pass

        @property
        def tp1(self):
            return 3715.0

        @tp1.setter
        def tp1(self, value):
            pass

    with pytest.raises(TypeError):
        Flip(tp1=1.0, tp2=3725.0, runner=3735.0, legs=[])


def test_assessment_subclass_flipping_refused_rejected():
    class FlipF(FrictionAssessment):
        @property
        def refused(self):
            return False

        @refused.setter
        def refused(self, value):
            pass

    class FlipG(GeometryAssessment):
        @property
        def refused(self):
            return False

        @refused.setter
        def refused(self, value):
            pass

    with pytest.raises(TypeError):
        FlipF(refused=True)
    with pytest.raises(TypeError):
        FlipG(refused=True)


def test_mutated_assessment_refused_never_reads_pass():
    a = FrictionAssessment(refused=True)
    object.__setattr__(a, "refused", False)
    assert a.refused is True and a.reason_code == "risk.friction"
    g = GeometryAssessment(refused=True)
    object.__setattr__(g, "refused", False)
    assert g.refused is True
    assert "Refused" in floor_verdict_line(g)
    assert floor_verdict_block(g)["verdict"] == "refused"
    # Mutating one measurement of a real pass into inconsistency
    # also flips the reading back to refusal.
    ok = assess_entry_friction(entry=3700.0, stop=3690.0,
                               spread_price=0.24)
    assert ok.refused is False
    object.__setattr__(ok, "spread_price", 5.0)
    assert ok.refused is True


def test_forged_assessment_tolerance_windows_closed():
    # True ratio above 0.10, claimed ratio inside old 1e-6 tol.
    a = FrictionAssessment(refused=False, spread_price=1.0000005,
                           stop_distance=10.0, ratio=0.1)
    assert a.refused is True
    # True inv leg below 0.30x ATR, claimed inv_x inside tol.
    g = GeometryAssessment(
        refused=False, atr=10.0, inv_distance=2.999999,
        tgt_distance=20.0, range_distance=22.999999, inv_x=0.3,
        tgt_x=2.0, range_x=2.3)
    assert g.refused is True
    # Lying measurement scalars judged on stored.
    a = FrictionAssessment(refused=False,
                           spread_price=LF(5.0, 0.24),
                           stop_distance=10.0, ratio=0.024)
    assert a.refused is True
    g = GeometryAssessment(
        refused=False, atr=LF(100.0, 10.0), inv_distance=10.0,
        tgt_distance=20.0, range_distance=30.0, inv_x=1.0,
        tgt_x=2.0, range_x=3.0)
    assert g.refused is True


# ---------------------------------------------------------- aliasing
def test_declaration_input_aliasing_snapshot():
    my_legs = _legs()
    lad = LadderDeclaration(tp1=3715.0, tp2=3725.0,
                            runner=3735.0, legs=my_legs)
    my_legs[0]["price"] = 3701.0
    my_legs.clear()
    assert lad.journal()["tp1"] == 3715.0
    assert [b[0] for b in _bank(lad)["bank"]] == ["tp1"]


def test_declaration_lying_tp_fields_normalized_to_stored():
    lad = LadderDeclaration(tp1=LF(9999.0, 3715.0), tp2=3725.0,
                            runner=3735.0, legs=_legs())
    assert lad.tp1 == 9999.0
    assert lad.journal()["legs"] == []
    assert _bank(lad)["bank"] == []


def test_returned_objects_do_not_mutate_internals():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0])
    journal = lad.journal()
    journal["legs"][0]["price"] = 1.0
    journal["fractions"][0] = 1.0
    journal["tp1"] = 1.0
    assert lad.journal()["tp1"] == 3715.0
    prog = _bank(lad, price=3800.0)
    prog["banked_roles"].append("runner")
    prog2 = _bank(lad, price=3800.0)
    assert prog2["banked_roles"] == ["tp1", "tp2"]
    res = assess_r_floor(**R)
    res["decision"] = "refuse"
    assert assess_r_floor(**R)["decision"] == "trade"


# ------------------------------------------------- epsilon boundaries
def test_rfloor_exact_floor_and_one_ulp_below():
    assert assess_r_floor(**R)["decision"] == "trade"
    below = math.nextafter(3715.0, 0.0)
    assert assess_r_floor(
        **{**R, "targets": [below]})["decision"] == "refuse"
    # Denormal / epsilon spread is corrupt quote precision,
    # never a measured cost that shaves the net R invisibly.
    for spread in (5e-324, 1e-12, 1e-9):
        assert assess_r_floor(
            **{**R, "spread": spread})["decision"] == "refuse"
    # Floor arg one ulp below the invariant refuses outright.
    assert assess_r_floor(
        **R, floor=math.nextafter(1.5, 0.0))["decision"] == "refuse"


def test_ladder_tolerance_windows_closed():
    legs = _legs()
    legs[0] = {**legs[0], "r_multiple": 1.5 - 5e-10,
               "fraction": 0.5}
    legs[1] = {**legs[1], "r_multiple": 2.5 - 5e-10}
    legs[2] = {**legs[2], "r_multiple": 3.5 - 5e-10}
    assert _bank({"legs": legs})["bank"] == []
    legs = _legs()
    legs[0] = {**legs[0], "fraction": 0.5 + 5e-13}
    assert _bank({"legs": legs})["bank"] == []
    # Journal tp field off the leg price by a hair is not the
    # declared ladder.
    lad = LadderDeclaration(tp1=3715.0 + 3e-6, tp2=3725.0,
                            runner=3735.0, legs=_legs())
    assert lad.journal()["legs"] == []


def test_geometry_and_friction_exact_boundaries():
    # Invalidation exactly 0.30x ATR, target exactly 1.00x ATR.
    g = assess_geometry(entry=3700.0, invalidation=3696.1,
                        targets=[3713.0], direction=1, atr=13.0)
    assert g.refused is False
    g = assess_geometry(entry=3700.0, invalidation=3696.11,
                        targets=[3713.0], direction=1, atr=13.0)
    assert g.refused is True
    # Friction exactly 0.10 passes, one ulp of spread above
    # the bound refuses.
    a = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=1.0)
    assert a.refused is False and a.ratio == 0.10
    a = assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=math.nextafter(1.0, 2.0))
    assert a.refused is True
    for spread in (5e-324, 0.01):
        assert assess_entry_friction(
            entry=3700.0, stop=3690.0,
            spread_price=spread).refused


def test_thesis_holds_strict_bool():
    for thesis in (1, "true", np.bool_(True), None):
        prog = _bank({"legs": _legs()}, thesis_holds=thesis)
        assert prog["runner_lives"] is False
    assert _bank({"tp1": 3715.0, "tp2": 3725.0,
                  "runner": 3735.0, "legs": _legs(),
                  "fractions": [0.5, 0.25, 0.25]}
                 )["runner_lives"] is True


# ------------------------------------------------ composed rehearsal
def test_composed_declare_journal_progress_bank():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0])
    journal = lad.journal()
    prog = _bank(journal, price=3730.0)
    assert prog["bank"] == [("tp1", 3715.0, 0.5),
                             ("tp2", 3725.0, 0.25)]
    assert prog["banked_roles"] == ["tp1", "tp2"]
    assert prog["runner_lives"] is True
    # Same journal forged three ways at once — respelled key,
    # lying leg price, lying banked role — banks nothing.
    forged = dict(journal)
    forged["tp_1"] = 9999.0
    forged["legs"] = [{**journal["legs"][0],
                       "price": LF(3701.0, 3715.0)}] \
        + journal["legs"][1:]
    prog = _bank(forged, price=3730.0,
                 banked=[LS("junk", "tp1")])
    assert prog["bank"] == [] and prog["runner_lives"] is False
    # Honest path still banks exactly afterwards.
    prog = _bank(journal, price=3730.0, banked=["tp1"])
    assert prog["bank"] == [("tp2", 3725.0, 0.25)]
