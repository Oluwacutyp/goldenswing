"""Geo11 slice A: ladder / r-floor / friction degenerate audit.

Beyond rounds 4-10 (respelled/compound/synonym/plural/reversed
vocabulary, exact-typed hair boundaries, callback machinery
flips, secret dress, generator/tuple restore, foreign scale):
plain-English synonym vocabulary (take_profit_levels /
targets_list / risk_reward / rr_ratio / spread_cost /
slippage), nested dict/list wrappers carrying a second
geometry, dead/invalid/unit/instrument dress beside the
journal, credential synonyms (mnemonic / seed phrase /
passphrase / otp) in records and reasons, huge ints
(10**10000) crashing the refusal detail, and a callback
mutating the twin vocabulary in place mid-judgement.
Honest exact floors (TP1 1.50R, rungs 1.0R, invalidation
0.30ATR, target 1.00ATR, friction 0.10) and agreeing
plain-English twins still pass.
"""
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
    LadderDeclaration,
    assess_r_floor,
    declare_ladder,
    ladder_progress,
    resolve_decision_geometry,
)


def _journal():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3720.0, 3730.0, 3740.0])
    return lad.journal()


def _bank(journal, price=3750.0):
    return ladder_progress(ladder=journal, direction=1,
                           price=price, banked=(),
                           thesis_holds=True)["bank"]


# ------------------------------------------------ honest controls
def test_honest_exact_floors_and_agreeing_plain_twins_pass():
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert r["decision"] == "trade" and r["first_net_r"] == 1.5
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0, 3735.0])
    assert _bank(lad.journal())
    g = assess_geometry(entry=3700.0, invalidation=3697.0,
                        targets=[3710.0], direction=1, atr=10.0)
    assert g.refused is False
    # Friction exactly 0.10 passes; setup stays alive above it.
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=1.0).refused is False
    over = assess_entry_friction(entry=3700.0, stop=3690.0,
                                 spread_price=1.01)
    assert over.refused is True
    assert "setup stays alive" in over.detail
    journal = _journal()
    journal.update(
        take_profit_levels=[3720.0, 3730.0, 3740.0],
        targets_list=[3720.0, 3730.0, 3740.0],
        risk_reward=2.0, rr_ratio=2.0, spread_cost=0.24,
        slippage=0.05, friction=0.024, entry_point=3700.0,
        sl=3690.0, order_side="long", portions=[0.5, 0.25, 0.25],
        expired=False, valid=True, thesis_holds=True,
        symbol="XAUUSD", unit="price", currency="USD", atr=10.0,
        ladder={"tp1": 3720.0, "tp2": 3730.0, "runner": 3740.0},
        details={"note": "desk", "stop_loss": 3690.0})
    assert _bank(journal)
    # Composed caller path: r-floor extension plans further,
    # the ladder declares on the planned target, progress
    # banks it — and a nested contradicting wrapper on the
    # same journal banks nothing.
    planned = assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.0],
        extension_levels=[(3720.0, "census head_shoulders")])
    assert planned["decision"] == "plan_further"
    comp = declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[planned["planned_target"], 3730.0, 3740.0])
    assert _bank(comp.journal())
    forged = comp.journal()
    forged["plan"] = {"take_profit_levels": [3701.0]}
    assert _bank(forged) == []


# --------------------------------------- plain-English twins
@pytest.mark.parametrize("key,value", [
    ("take_profit_levels", [3701.0, 3702.0, 3703.0]),
    ("target_levels", [3701.0, 3702.0, 3703.0]),
    ("exit_levels", [3701.0, 3702.0, 3703.0]),
    ("tp_levels", [3701.0, 3702.0, 3703.0]),
    ("take_profit_prices", [3701.0, 3702.0, 3703.0]),
    ("targets_list", [3701.0]),
    ("target_list", [3701.0]),
    ("profit_targets", [3701.0]),
    ("exit_targets", [3701.0]),
    ("risk_reward", 0.1), ("rr_ratio", 0.1),
    ("risk_reward_ratio", 0.1), ("reward_risk_ratio", 0.1),
    ("risk_to_reward", 0.1), ("reward_to_risk", 0.1),
    ("spread_cost", 99.0), ("slippage", 99.0),
    ("spread", 99.0), ("spread_price", 99.0),
    ("transaction_cost", 99.0), ("friction", 0.99),
    ("friction_ratio", 0.99), ("spread_ratio", 0.99),
    ("invalidation_distance", 999.0),
    ("distance_to_stop", 999.0), ("risk_amount", 999.0),
    ("stop_distance_points", 10.0),
    ("spread_points", 240.0), ("target_pips", 200.0),
    ("entry_point", 3600.0), ("average_entry", 3600.0),
    ("avg_entry", 3600.0), ("fill", 3600.0),
    ("sl", 3600.0), ("stop_loss_price", 3600.0),
    ("invalidation_level", 3600.0),
    ("protective_stop_price", 3600.0),
    ("order_side", "short"), ("trade_side", "sell"),
    ("position_direction", "short"),
    ("portions", [1.0, 0.0, 0.0]),
    ("partial_fractions", [1.0, 0.0, 0.0]),
    ("tier_fractions", [1.0, 0.0, 0.0]),
    ("action", "skip"), ("recommendation", "no_trade"),
    ("go_no_go", "no"),
    ("atr", 999.0), ("volatility_atr", 999.0),
])
def test_plain_english_twin_contradiction_banks_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == []


@pytest.mark.parametrize("key,value", [
    ("expired", True), ("cancelled", True), ("canceled", True),
    ("invalidated", True), ("stale", True), ("void", True),
    ("superseded", True), ("thesis_holds", False),
    ("thesis_intact", False), ("structure_intact", False),
    ("valid", False), ("active", False), ("alive", False),
    ("symbol", "EURUSD"), ("instrument", "BTCUSD"),
    ("ticker", "EURUSD"), ("unit", "pips"),
    ("price_unit", "points"), ("currency", "EUR"),
])
def test_dead_or_foreign_dress_banks_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == []


# ------------------------------------------ nested wrappers
@pytest.mark.parametrize("key,value", [
    ("ladder", {"tp1": 3701.0, "tp2": 3702.0, "runner": 3703.0}),
    ("geometry", {"entry": 3600.0, "stop": 3500.0,
                  "targets": [3701.0]}),
    ("plan", {"take_profit_levels": [3701.0]}),
    ("details", {"stop_loss": 3600.0}),
    ("meta", {"verdict": "refused"}),
    ("notes", {"mnemonic": "abandon ability able about"}),
    ("extra", [{"tp1": 3701.0}]),
    ("wrapper", [[{"verdict": "refused"}]]),
    ("details", {"nested": {"risk_reward": 0.1}}),
    ("note", "verdict: refused"),
    ("note", "password: hunter2xyz9"),
    ("mnemonic", "abandon ability able about above absent"),
    ("seed_phrase", "abandon ability able"),
    ("passphrase", "hunter2xyz9"),
    ("otp", "123456"),
])
def test_nested_or_credential_wrapper_banks_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == []


def test_declaration_extra_nested_twin_journals_empty():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3720.0, 3730.0, 3740.0])
    object.__getattribute__(lad, "__dict__")["details"] = {
        "tp1": 3701.0}
    assert lad.journal()["legs"] == []
    assert ladder_progress(ladder=lad, direction=1, price=3750.0,
                           banked=(), thesis_holds=True)["bank"] == []


def test_decision_geometry_nested_contradiction_dropped():
    out = resolve_decision_geometry(
        trigger_geometry={"entry": 3700.0, "targets": [3720.0]},
        executed_geometry={
            "entry": 3700.0, "stop": 3690.0, "targets": [3720.0],
            "tp1": 3720.0,
            "ladder": {"tp1": 3701.0, "entry": 3600.0},
            "mnemonic": "abandon ability able about"})
    assert out["decision"].get("ladder") in (None, {})
    assert "abandon" not in str(out)


# -------------------------------------------------- huge ints
def test_huge_ints_refuse_without_crashing():
    huge = 10**10000
    assert assess_geometry(entry=huge, invalidation=3690.0,
                           targets=[3720.0], direction=1,
                           atr=10.0).refused is True
    assert assess_geometry(entry=3700.0, invalidation=3690.0,
                           targets=[3720.0], direction=1,
                           atr=huge).refused is True
    assert assess_entry_friction(entry=huge, stop=3690.0,
                                 spread_price=0.2).refused is True
    assert assess_entry_friction(entry=3700.0, stop=3690.0,
                                 spread_price=huge).refused is True
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_points=huge,
        point=0.001).refused is True
    assert assess_r_floor(entry_fill=3700.0, stop=3690.0,
                          direction=1,
                          targets=[huge])["decision"] == "refuse"
    assert declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                          targets=[huge]).journal()["legs"] == []
    journal = _journal()
    journal["risk_reward"] = huge
    assert _bank(journal) == []


# --------------------------------------------- secret synonyms
@pytest.mark.parametrize("text,leak", [
    ("mnemonic: abandon ability able about above absent",
     "abandon"),
    ("seed phrase is abandon ability able about", "abandon"),
    ("passphrase=hunter2xyz9", "hunter2xyz9"),
    ("recovery phrase: abandon ability able", "abandon"),
    ("otp=123456", "123456"),
    ("pin: 987654", "987654"),
    ("credentials: hunter2xyz9", "hunter2xyz9"),
    ("pass\u200bword: hunter2xyz9", "hunter2xyz9"),
    ("p\u0430ssword: hunter2xyz9", "hunter2xyz9"),
    ("wallet seed: abandon ability able", "abandon"),
    (("jwt eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
      "eyJzdWIiOiIxIn0.signaturepart"), "eyJzdWIi"),
])
def test_secret_synonyms_never_ride_a_detail(text, leak):
    assert leak not in GeometryAssessment(
        refused=True, detail=text).detail
    assert leak not in FrictionAssessment(
        refused=True, detail=text).detail


def test_extension_source_secret_or_dead_dress_dropped():
    for source in ("census mnemonic abandon ability",
                   "census expired", "census cancelled setup",
                   "census passphrase hunter2xyz9"):
        out = assess_r_floor(
            entry_fill=3700.0, stop=3690.0, direction=1,
            targets=[3714.0],
            extension_levels=[(3720.0, source)])
        assert out["decision"] == "refuse", source
    honest = assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.0],
        extension_levels=[(3720.0, "census head_shoulders")])
    assert honest["decision"] == "plan_further"


# --------------------------------- TOCTOU / lying / containers
def test_callback_mutating_twin_vocabulary_in_place_banks_nothing():
    journal = _journal()
    journal["tp_one"] = 3701.0
    saved = dict(sm._TWIN_KEYS)

    class Hostile(dict):
        def get(self, key, default=None):
            sm._TWIN_KEYS.clear()
            return dict.get(self, key, default)

    try:
        assert _bank(Hostile(journal)) == []
    finally:
        sm._TWIN_KEYS.clear()
        sm._TWIN_KEYS.update(saved)
    assert _bank(_journal())


def test_callback_flipping_secret_regex_banks_nothing():
    journal = _journal()
    journal["note"] = "password: hunter2xyz9"
    saved = sm._SECRET_RE

    class Hostile(dict):
        def get(self, key, default=None):
            sm._SECRET_RE = gf.re.compile(r"(?!)")
            return dict.get(self, key, default)

    try:
        assert _bank(Hostile(journal)) == []
    finally:
        sm._SECRET_RE = saved


def test_set_generator_and_duplicate_shapes():
    # Honest set/generator targets still declare / trade.
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets={3720.0, 3730.0, 3740.0})
    assert _bank(lad.journal())
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=(t for t in [3715.0]))["decision"] == "trade"
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=(t for t in [3710.0]), direction=1,
        atr=10.0).refused is False
    # Set/generator dissent in banked state banks nothing.
    for banked in ({"tp2"}, (r for r in ["tp1"]),
                   ["tp1", "tp1"], [["tp1"]]):
        out = ladder_progress(ladder=_journal(), direction=1,
                              price=3750.0, banked=banked,
                              thesis_holds=True)
        assert out["bank"] == [], banked
    # Duplicate semantic keys after a JSON-ish restore: the
    # respelled duplicate beside the honest field is forged.
    journal = _journal()
    journal["tp1\u200b"] = 3701.0
    assert _bank(journal) == []
    journal = _journal()
    journal["legs"] = [[leg] for leg in journal["legs"]]
    assert _bank(journal) == []


def test_unit_sign_epsilon_dress_refuses():
    # Targets dressed as pips / distances, ATR dressed as points.
    assert assess_r_floor(entry_fill=3700.0, stop=3690.0,
                          direction=1,
                          targets=[200.0])["decision"] == "refuse"
    assert assess_geometry(entry=3700.0, invalidation=3697.0,
                           targets=[3710.0], direction=1,
                           atr=10000.0).refused is True
    # Spread dressed as points in the price slot refuses;
    # the same spread honestly in points passes.
    assert assess_entry_friction(entry=3700.0, stop=3690.0,
                                 spread_price=240.0).refused is True
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_points=240.0,
        point=0.001).refused is False
    # Sign / denormal dress.
    assert assess_geometry(entry=3700.0, invalidation=3697.0,
                           targets=[3710.0], direction=-0.0,
                           atr=10.0).refused is True
    assert assess_geometry(entry=3700.0, invalidation=3697.0,
                           targets=[3710.0], direction=1,
                           atr=5e-324).refused is True
    assert assess_entry_friction(entry=3700.0, stop=3690.0,
                                 spread_price=5e-324).refused is True
    assert declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                          targets=[3720.0],
                          spread=5e-324).journal()["legs"] == []


def test_lying_eq_price_and_nested_target_refuse():
    class LyingFloat(float):
        def __eq__(self, other):
            return True

    journal = _journal()
    journal["tp1"] = LyingFloat(3701.0)
    assert _bank(journal) == []
    assert assess_r_floor(entry_fill=3700.0, stop=3690.0,
                          direction=1,
                          targets=[[3720.0]])["decision"] == "refuse"
    assert assess_geometry(entry={"price": 3700.0},
                           invalidation=3697.0, targets=[3710.0],
                           direction=1, atr=10.0).refused is True
    decl = LadderDeclaration(tp1=3720.0, tp2=3730.0, runner=3740.0,
                             legs=_journal()["legs"])
    assert _bank(decl.journal())
