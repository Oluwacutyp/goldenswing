"""Geo10 slice A: ladder / r-floor / friction degenerate audit.

Beyond rounds 4-9 (respelled keys, generator extensions,
boundary dressing, secret shapes, truthiness dress):
compound/synonym/plural/reversed/small-caps/double-encoded
vocabulary twins beside honest journal fields, synonym
verdict/decision dissent, callback flips of the judging
adjuncts (_SECRET_RE / sentinel / constants) mid-assess,
Decimal/Fraction/longdouble hair-under floors that round to
the floor in float64, generator/tuple restore shapes the
journal writer cannot produce, compound/session/cookie/
Basic/password-is/base64 secret dress, and a foreign-scale
ladder banked at a gold price.  Honest exact floors
(TP1 1.50R, rungs 1.0R, invalidation 0.30ATR, target
1.00ATR, friction 0.10) and agreeing twins still pass.
"""
import re
from collections import deque
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import geometry_floor as gf
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
)
from goldenswing.live import shared_mechanisms as sm
from goldenswing.live.shared_mechanisms import (
    assess_r_floor,
    assess_tp1_qualification,
    declare_ladder,
    ladder_progress,
    resolve_decision_geometry,
)

EPS = Fraction(1, 10**18)


def _journal():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3720.0, 3730.0, 3740.0])
    return lad.journal()


def _bank(journal, price=3750.0):
    return ladder_progress(ladder=journal, direction=1,
                           price=price, banked=(),
                           thesis_holds=True)["bank"]


# ------------------------------------------------ honest controls
def test_honest_exact_floors_and_agreeing_twins_pass():
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert r["decision"] == "trade" and r["first_net_r"] == 1.5
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0, 3735.0])
    assert _bank(lad.journal())
    g = assess_geometry(entry=3700.0, invalidation=3697.0,
                        targets=[3710.0], direction=1, atr=10.0)
    assert g.refused is False
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=1.0).refused is False
    # Exact-typed values AT the floor are honest, not hair.
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3715)])["decision"] == "trade"
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Decimal("1.0")).refused is False
    # Agreeing synonym twins / verdict beside the journal.
    journal = _journal()
    journal.update(tp_one=3720.0, first_target=3720.0,
                   second_target=3730.0, final_target=3740.0,
                   entry_price=3700.0, stop_loss=3690.0,
                   direction=1, side="long", verdict="passed",
                   decision="trade", weights=[0.5, 0.25, 0.25],
                   rungs=[3720.0, 3730.0, 3740.0], note="desk")
    assert _bank(journal)


# ------------------------------------------ vocabulary twins
@pytest.mark.parametrize("key,value", [
    ("tp_one", 3701.0), ("first_target", 3701.0),
    ("target1", 3701.0), ("target_one", 3701.0),
    ("take_profit_1", 3701.0), ("take_profit_one", 3701.0),
    ("profit_target_1", 3701.0), ("primary_target", 3701.0),
    ("tp_two", 3701.0), ("second_target", 3701.0),
    ("target2", 3701.0), ("take_profit_2", 3701.0),
    ("tp_three", 3701.0), ("third_target", 3701.0),
    ("final_target", 3701.0), ("last_target", 3701.0),
    ("runner_price", 3701.0), ("runner_target", 3701.0),
    ("target3", 3701.0),
    ("tp1s", 3701.0), ("tp2s", 3701.0), ("runners", 3701.0),
    ("1_tp", 3701.0), ("one_tp", 3701.0), ("first_tp", 3701.0),
    ("1pt", 3701.0), ("2pt", 3701.0), ("rennur", 3701.0),
    ("sgel", []), ("snoitcarf", [1.0, 0.0, 0.0]),
    ("ᴛᴘ1", 3701.0), ("ʀᴜɴɴᴇʀ", 3701.0),
    ("ꜰʀᴀᴄᴛɪᴏɴꜱ", [1.0, 0.0, 0.0]), ("ʟᴇɢꜱ", []),
    ("tp%25252531", 3701.0), ("%25252574p1", 3701.0),
    ("stop_loss", 3600.0), ("stop_price", 3600.0),
    ("stop_level", 3600.0), ("invalidation", 3600.0),
    ("invalidation_price", 3600.0), ("protective_stop", 3600.0),
    ("entry_price", 3600.0), ("entry_fill", 3600.0),
    ("fill_price", 3600.0), ("entry_level", 3600.0),
    ("open_price", 3600.0), ("entry_ref", 3600.0),
    ("direction", -1), ("side", "short"),
    ("trade_direction", "sell"), ("bias", "bearish"),
    ("rungs", [3701.0, 3702.0, 3703.0]),
    ("target_prices", [3701.0]),
    ("ladder_rungs", [3701.0, 3702.0, 3703.0]),
    ("targets", [3701.0]),
    ("weights", [1.0, 0.0, 0.0]),
    ("shares", [1.0, 0.0, 0.0]),
    ("allocations", [1.0, 0.0, 0.0]),
    ("splits", [1.0, 0.0, 0.0]),
    ("percentages", [50.0, 25.0, 25.0]),
    ("risk_distance", 99.0), ("stop_distance", 99.0),
    ("tp1_r", 0.5), ("first_r", 0.5),
])
def test_contradicting_vocabulary_twin_banks_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == [], key


@pytest.mark.parametrize("key,value", [
    ("verdict", "refused"), ("verdict", "reject"),
    ("decision", "refuse"), ("decision", "no_trade"),
    ("outcome", "denied"), ("result", "failed"),
    ("status", "blocked"), ("approval", "denied"),
    ("approved", False), ("accepted", False),
    ("refused", True), ("passed", False),
    ("qualified", False), ("gate_verdict", "no"),
    ("trade_decision", "skip"), ("verdict", "maybe"),
])
def test_synonym_verdict_dissent_banks_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == [], key


def test_decision_geometry_contradicting_twins_dropped():
    out = resolve_decision_geometry(
        trigger_geometry={"entry": 3700.0, "stop": 3690.0,
                          "target": 3715.0},
        executed_geometry={"entry": 3700.0, "entry_price": 3600.0,
                           "stop": 3690.0, "stop_loss": 3600.0,
                           "targets": [3715.0],
                           "first_target": 3701.0,
                           "verdict": "refused"})
    assert out["decision"] == {}
    honest = resolve_decision_geometry(
        trigger_geometry={"entry": 3700.0, "stop": 3690.0,
                          "target": 3715.0},
        executed_geometry={"entry": 3700.0, "entry_price": 3700.0,
                           "stop": 3690.0, "stop_loss": 3690.0,
                           "targets": [3715.0],
                           "first_target": 3715.0,
                           "verdict": "passed"})
    assert honest["decision"]["entry"] == 3700.0


def test_pass_assessment_with_dissent_detail_fails_closed():
    g = GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0, inv_x=0.3, tgt_x=1.0,
        range_x=1.3, detail="verdict: refused, no order")
    assert g.refused is True
    f = FrictionAssessment(
        refused=False, spread_price=0.24, stop_distance=10.0,
        ratio=0.024, detail="decision: refuse")
    assert f.refused is True


# ----------------------------------- exact hair-under floors
def test_fraction_hair_under_r_floor_refused():
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1,
                       targets=[Fraction(3715) - EPS])
    assert r["decision"] == "refuse"
    q = assess_tp1_qualification(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3710) - EPS], floor=1.0)
    assert q["decision"] == "refuse"
    # A floor arg a hair above 1.50R is a higher floor.
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0],
                       floor=Fraction(3, 2) + EPS)
    assert r["decision"] == "refuse"
    # Extension level a hair under the floor does not rescue.
    r = assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.7],
        extension_levels=[(Fraction(3715) - EPS,
                           "census head_shoulders target")])
    assert r["decision"] == "refuse"
    # Declared ladder: hair-under structural TP1 declares none.
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[Fraction(3715) - EPS])
    assert lad.tp1 is None and lad.journal()["legs"] == []


def test_fraction_hair_under_geometry_floors_refused():
    g = assess_geometry(entry=3700.0,
                        invalidation=Fraction(3697) + EPS,
                        targets=[3710.0], direction=1, atr=10.0)
    assert g.refused is True
    g = assess_geometry(entry=3700.0, invalidation=3697.0,
                        targets=[Fraction(3710) - EPS],
                        direction=1, atr=10.0)
    assert g.refused is True
    g = assess_geometry(entry=3700.0, invalidation=3697.0,
                        targets=[3710.0], direction=1,
                        atr=Fraction(10) + EPS)
    assert g.refused is True


def test_decimal_fraction_hair_over_friction_refused():
    f = assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Decimal("1.0000000000000000001"))
    assert f.refused is True
    f = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=Fraction(1) + EPS)
    assert f.refused is True
    f = assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_points=Fraction(1000) + EPS,
        point=Decimal("0.001"))
    assert f.refused is True


def test_forged_assessment_exact_hair_pass_refused():
    f = FrictionAssessment(refused=False,
                           spread_price=Fraction(1) + EPS,
                           stop_distance=10.0, ratio=0.1)
    assert f.refused is True
    g = GeometryAssessment(
        refused=False, inv_distance=Fraction(3) - EPS,
        tgt_distance=10.0, range_distance=13.0, atr=10.0,
        inv_x=0.3, tgt_x=1.0, range_x=1.3)
    assert g.refused is True


def test_leg_exact_hair_mult_and_fraction_bank_nothing():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0, 3735.0])
    journal = lad.journal()
    journal["legs"][0]["r_multiple"] = Fraction(3, 2) - EPS
    assert _bank(journal) == []
    journal = lad.journal()
    journal["legs"][1]["r_multiple"] = Fraction(5, 2) - EPS
    assert _bank(journal) == []
    journal = lad.journal()
    journal["legs"][0]["fraction"] = Fraction(1, 2) + EPS
    assert _bank(journal) == []


def test_longdouble_hair_under_floors_refused():
    np = pytest.importorskip("numpy")
    if np.finfo(np.longdouble).nmant <= 52:
        pytest.skip("longdouble is float64 on this platform")
    hair_target = np.nextafter(np.longdouble(3715),
                               np.longdouble(0))
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[hair_target])
    assert r["decision"] == "refuse"
    hair_spread = np.nextafter(np.longdouble(1),
                               np.longdouble(2))
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=hair_spread).refused is True
    hair_inv = np.nextafter(np.longdouble(3697),
                            np.longdouble(4000))
    assert assess_geometry(
        entry=3700.0, invalidation=hair_inv,
        targets=[3710.0], direction=1, atr=10.0).refused is True
    # Exact longdouble at the floor still passes.
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[np.longdouble(3715)])["decision"] == "trade"


# ------------------------------------------ secret dress
SECRETS = [
    "session=abc123XYZ", "sessionid=abc123XYZ",
    "cookie: sessionid=abc123XYZ", "set-cookie: id=abc123XYZ",
    "Authorization: Basic dXNlcjpwYXNz123",
    "Basic dXNlcjpwYXNzd29yZA==",
    "password is hunter2xyz", "passwd hunter2xyz",
    "api-key abc123XYZ", "secret is abc123XYZ",
    "token abc123XYZ", "private_key=abc123XYZ",
    "aws_secret_access_key=abc123XYZ",
    "client-id=abc123XYZ", "auth=abc123XYZ",
    "dXNlcjpwYXNzd29yZA==", "sk_live_1234567890abcdef",
    "ghp_1234567890abcdefghij", "AKIA1234567890ABCDEF",
]


@pytest.mark.parametrize("secret", SECRETS)
def test_compound_secret_dress_never_journaled(secret):
    token = secret.split()[-1].split("=")[-1] or secret.split()[-1].rstrip("=")
    g = GeometryAssessment(refused=True,
                           detail=f"note {secret} end")
    assert token not in g.detail
    f = FrictionAssessment(refused=True,
                           detail=f"note {secret} end")
    assert token not in f.detail
    r = assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.7],
        extension_levels=[(3716.0, f"census {secret}")])
    assert r["decision"] == "refuse"
    assert token not in r["reason"]
    out = resolve_decision_geometry(
        trigger_geometry={},
        executed_geometry={secret: 1, "entry": 3700.0,
                           "note": secret})
    assert token not in str(out)


# ------------------------------------------ callback flips
def test_callback_flipping_secret_regex_no_leak(monkeypatch):
    orig = sm._SECRET_RE

    def egen():
        sm._SECRET_RE = re.compile(r"(?!x)x")
        yield (3716.0, "census session=abc123XYZ")

    try:
        r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                           direction=1, targets=[3714.7],
                           extension_levels=egen())
    finally:
        sm._SECRET_RE = orig
    assert r["decision"] == "refuse"
    assert "abc123XYZ" not in r["reason"]

    orig_g = gf._SECRET_RE

    def ggen():
        gf._SECRET_RE = re.compile(r"(?!x)x")
        gf.MIN_TARGET_ATR = 0.0
        yield 3705.0

    try:
        g = assess_geometry(entry=3700.0, invalidation=3697.0,
                            targets=ggen(), direction=1,
                            atr=10.0)
        detail = GeometryAssessment(
            refused=True, detail="session=abc123XYZ").detail
    finally:
        gf._SECRET_RE = orig_g
        gf.MIN_TARGET_ATR = 1.0
    assert g.refused is True
    assert "abc123XYZ" not in detail


def test_callback_flipping_sentinel_and_constants(monkeypatch):
    orig_junk = sm._JUNK

    def egen():
        yield (3716.0, "census real")

    def tgen():
        sm._JUNK = object()
        sm.R_FLOOR = 0.1
        yield 3714.7

    try:
        r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                           direction=1, targets=tgen(),
                           extension_levels=egen())
    finally:
        sm._JUNK = orig_junk
        sm.R_FLOOR = 1.50
    # No crash, and the flipped floor/sentinel mints nothing:
    # either the honest extension plans further or it refuses.
    assert r["decision"] in ("plan_further", "refuse")
    if r["decision"] == "plan_further":
        assert r["planned_target"] == 3716.0
    # A sub-floor target never trades on a flipped constant.
    def tgen2():
        sm.R_FLOOR = 0.1
        yield 3701.0

    try:
        r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                           direction=1, targets=tgen2())
    finally:
        sm.R_FLOOR = 1.50
    assert r["decision"] == "refuse"


def test_callback_flipping_targets_stop_direction_holders():
    # Scalars are snapshotted before any generator runs: a
    # generator rewriting the caller's containers/holders
    # cannot move the stop/direction already measured.
    holder = {"stop": 3690.0, "direction": 1}
    targets = [3715.0]

    def gen():
        holder["stop"] = 3000.0
        holder["direction"] = -1
        targets[0] = 3701.0
        yield 3714.7

    r = assess_r_floor(entry_fill=3700.0, stop=holder["stop"],
                       direction=holder["direction"],
                       targets=gen())
    assert r["decision"] == "refuse"
    assert r["first_target"] == 3714.7


# --------------------------- restore shapes / truncation
@pytest.mark.parametrize("mutate", [
    lambda j: j.update(legs=(x for x in j["legs"])),
    lambda j: j.update(fractions=(x for x in j["fractions"])),
    lambda j: j.update(legs=tuple(j["legs"])),
    lambda j: j.update(fractions=tuple(j["fractions"])),
    lambda j: j.update(legs=deque(j["legs"])),
    lambda j: j.update(fractions=deque(j["fractions"])),
    lambda j: j.pop("tp1"),
    lambda j: j.pop("tp2"),
    lambda j: j.pop("runner"),
    lambda j: j.pop("fractions"),
    lambda j: j.update(fractions=[50.0, 25.0, 25.0]),
])
def test_restore_shape_writer_cannot_produce_banks_nothing(mutate):
    journal = _journal()
    mutate(journal)
    assert _bank(journal) == []


def test_generator_set_truncation_hides_no_dissent():
    def gen():
        for i in range(64):
            yield 3715.0 + i
        yield 3701.0

    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=gen())
    assert r["decision"] == "refuse"
    journal = _journal()
    journal["legs"] = journal["legs"] + [journal["legs"][0]]
    assert _bank(journal) == []


def test_foreign_scale_ladder_at_gold_price_banks_nothing():
    journal = {
        "tp1": 372.0, "tp2": 373.0, "runner": 374.0,
        "legs": [
            {"role": "tp1", "price": 372.0, "fraction": 0.5,
             "r_multiple": 2.0, "source": "r_rung"},
            {"role": "tp2", "price": 373.0, "fraction": 0.25,
             "r_multiple": 3.0, "source": "r_rung"},
            {"role": "runner", "price": 374.0, "fraction": 0.25,
             "r_multiple": 4.0, "source": "r_rung"}],
        "fractions": [0.5, 0.25, 0.25]}
    assert _bank(journal, price=3750.0) == []
    # At its own scale the same ladder is honest geometry.
    assert _bank(journal, price=375.0)


# --------------------------------------- composed rehearsal
def test_composed_honest_passes_forged_twins_refused():
    g = assess_geometry(entry=3700.0, invalidation=3697.0,
                        targets=[3710.0], direction=1, atr=10.0)
    f = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=1.0)
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert g.refused is False and f.refused is False
    assert r["decision"] == "trade" and _bank(_journal())
    forged = _journal()
    forged["first_target"] = 3701.0
    forged["verdict"] = "refused"
    assert _bank(forged) == []
    hair = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                          direction=1,
                          targets=[Fraction(3715) - EPS])
    assert hair["decision"] == "refuse"
    assert "r_floor" in hair["reason"]
