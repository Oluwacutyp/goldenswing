"""Geo12 slice A: ladder / r-floor / friction degenerate audit.

Beyond rounds 4-11 (respelled/compound/synonym/plural/reversed/
plain-English-synonym vocabulary, nested wrappers, exact-typed
hair boundaries, callback vocab clearing, secret dress, huge
ints, foreign scale): plain-English PHRASE dissent ("target too
close", "not enough reward", "geometry is invalid"),
affix/currency twins (usd_target / target_usd / tp1_xau /
entry2), generator/set/frozenset containers carrying dissent
beside list support, callback REBINDING of module globals /
helpers / constants / imports mid-judgement, Decimal/Fraction
hairs at the floors, plain-phrase secrets (passcode / iban /
cvv / recovery code) in records and reasons, and huge-int /
huge-Decimal crashes.  Honest names (session_*, pin_bar,
token_count, fencing_token, sweep_index, planned_targets,
margin_*, currency_*, agreeing stop_loss, <redacted>, all 139
registry playbook names) and honest exact-floor geometry pass.
"""
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import friction_gate as fg
from goldenswing.execution import geometry_floor as gf
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_REGISTRY,
)
from goldenswing.live import shared_mechanisms as sm
from goldenswing.live.shared_mechanisms import (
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


def _geo_pass(detail=""):
    return GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0, inv_x=0.30, tgt_x=1.00,
        range_x=1.30, detail=detail)


def _fric_pass(detail=""):
    return FrictionAssessment(
        refused=False, spread_price=1.0, stop_distance=10.0,
        ratio=0.10, detail=detail)


# ------------------------------------------------ honest controls
def test_honest_exact_floors_pass():
    # TP1 exactly 1.50R net, rungs exactly 1.0R apart.
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert r["decision"] == "trade" and r["first_net_r"] == 1.5
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0, 3735.0])
    assert _bank(lad.journal())
    # Invalidation exactly 0.30xATR, target exactly 1.00xATR.
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=[3710.0],
        direction=1, atr=10.0).refused is False
    assert _geo_pass().refused is False
    # Friction exactly 0.10 passes; above it the setup stays
    # alive for reevaluation.
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=1.0).refused is False
    over = assess_entry_friction(entry=3700.0, stop=3690.0,
                                 spread_price=1.01)
    assert over.refused is True
    assert "setup stays alive" in over.detail
    assert _fric_pass().refused is False


def test_honest_names_and_registry_playbooks_survive():
    journal = _journal()
    journal.update(
        session_name="london", session_open=3695.0,
        session_range_high=3710.0, pin_bar=True,
        token_count=5, fencing_token="abc123", sweep_index=3,
        planned_targets=[3701.0, 3702.0], margin_used=100.0,
        margin_currency="USD", margin_level=250.0,
        currency_pair="XAUUSD", currency_code="USD",
        stop_loss=3690.0, note="<redacted>",
        playbook="sweep_reversal")
    assert _bank(journal)
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        journal = _journal()
        journal["playbook"] = spec.name
        journal["note"] = spec.name
        assert _bank(journal), spec.name
        out = assess_r_floor(
            entry_fill=3700.0, stop=3690.0, direction=1,
            targets=[3714.0],
            extension_levels=[(3720.0, f"census {spec.name}")])
        assert out["decision"] == "plan_further", spec.name


def test_honest_agreeing_affix_and_containers_pass():
    journal = _journal()
    journal.update(
        usd_target=3720.0, target_usd=3720.0, tp1_xau=3720.0,
        entry2=3700.0, usd_entry=3700.0, stop_usd=3690.0,
        spread_usd=0.24, atr_usd=10.0,
        take_profit_levels={3720.0, 3730.0, 3740.0},
        targets_list=frozenset([3720.0, 3730.0, 3740.0]),
        portions=(p for p in [0.50, 0.25, 0.25]),
        notes=(n for n in ["desk", "london session"]))
    assert _bank(journal)
    journal = _journal()
    journal["take_profit_levels"] = (
        t for t in [3720.0, 3730.0, 3740.0])
    assert _bank(journal)


# ------------------------------------------ phrase dissent
_PHRASES = [
    "target too close", "stop too tight",
    "not enough room to target", "reward is too small",
    "spread is too wide", "geometry is invalid",
    "do not trade this", "not enough reward",
    "insufficient reward", "inadequate room to target",
    "geometry invalid", "stop too close",
    "target is too near", "reward too low",
    "spread too wide", "risk too high", "not worth it",
    "skip this trade", "stand aside", "no room to target",
    "entry too close to target", "target inside noise",
    "stop inside the noise", "not enough upside",
    "reward does not pay", "geometry is broken",
    "too close to the target", "insufficient room",
    "target-too-close", "target_too_close",
    "spread's too wide",
]


@pytest.mark.parametrize("phrase", _PHRASES)
def test_phrase_dissent_banks_nothing_and_refuses_pass(phrase):
    journal = _journal()
    journal["note"] = phrase
    assert _bank(journal) == []
    journal = _journal()
    journal["details"] = {"note": phrase}
    assert _bank(journal) == []
    # A pass carrying the phrase is two verdicts.
    assert _geo_pass(phrase).refused is True
    assert _fric_pass(phrase).refused is True


def test_phrase_dissent_extension_and_decision_geometry():
    for phrase in ("target too close", "not enough reward",
                   "geometry is invalid"):
        out = assess_r_floor(
            entry_fill=3700.0, stop=3690.0, direction=1,
            targets=[3714.0],
            extension_levels=[(3720.0, f"census {phrase}")])
        assert out["decision"] == "refuse", phrase
    out = resolve_decision_geometry(
        trigger_geometry={"entry": 3700.0, "targets": [3720.0]},
        executed_geometry={
            "entry": 3700.0, "stop": 3690.0,
            "targets": [3720.0], "note": "target too close"})
    assert out["decision"] == {}


# ------------------------------------------ affix/currency twins
@pytest.mark.parametrize("key,value", [
    ("usd_target", 3701.0), ("target_usd", 3701.0),
    ("tp1_xau", 3701.0), ("xau_tp1", 3701.0),
    ("tp1_usd", 3701.0), ("usd_tp1", 3701.0),
    ("tp2_usd", 3701.0), ("runner_usd", 3701.0),
    ("gold_target", 3701.0), ("target_xauusd", 3701.0),
    ("xauusd_target", 3701.0), ("target_price", 3701.0),
    ("entry2", 3600.0), ("entry_2", 3600.0),
    ("second_entry", 3600.0), ("usd_entry", 3600.0),
    ("entry_usd", 3600.0), ("entry_xau", 3600.0),
    ("stop_usd", 3600.0), ("xau_stop", 3600.0),
    ("stop2", 3600.0), ("sl_usd", 3600.0),
    ("spread_usd", 99.0), ("usd_spread", 99.0),
    ("atr_usd", 999.0), ("targets_usd", [3701.0]),
    ("usd_targets", [3701.0]),
    ("legs_usd", [3701.0, 3702.0, 3703.0]),
    ("fractions_usd", [1.0, 0.0, 0.0]),
    ("direction_usd", "short"), ("risk_usd", 999.0),
    ("rr_usd", 0.1), ("risk_reward_usd", 0.1),
    ("friction_usd", 0.99),
])
def test_affix_currency_twin_contradiction_banks_nothing(
        key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == []


# ------------------------------------------ containers
@pytest.mark.parametrize("key,value", [
    ("notes", (n for n in ["verdict: refused"])),
    ("notes", (n for n in ["target too close"])),
    ("notes", {"verdict: refused"}),
    ("notes", frozenset(["target too close"])),
    ("extra", (e for e in [{"tp1": 3701.0}])),
    ("extra", [{"tp1": 3701.0}]),
    ("take_profit_levels", {3701.0, 3702.0, 3703.0}),
    ("take_profit_levels",
     frozenset([3701.0, 3702.0, 3703.0])),
    ("take_profit_levels", (t for t in [3701.0])),
    ("targets_list", {3701.0}),
    ("targets_list", (t for t in [3701.0])),
    ("portions", (p for p in [1.0, 0.0, 0.0])),
    ("portions", {1.0, 0.0}),
    ("details", {"notes": (n for n in ["spread too wide"])}),
])
def test_container_dissent_banks_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == []


def test_generator_dissent_in_decision_geometry_dropped():
    out = resolve_decision_geometry(
        trigger_geometry={"entry": 3700.0, "targets": [3720.0]},
        executed_geometry={
            "entry": 3700.0, "stop": 3690.0,
            "targets": [3720.0],
            "notes": (n for n in ["target too close"])})
    assert out["decision"] == {}


# ------------------------------------------ plain-phrase secrets
@pytest.mark.parametrize("text,leak", [
    ("recovery phrase abandon ability able about", "abandon"),
    ("seed phrase abandon ability able", "abandon"),
    ("passcode: 123456", "123456"),
    ("passcode is 123456", "123456"),
    ("pass code 123456", "123456"),
    ("iban DE89370400440532013000", "DE89370400440532013000"),
    ("cvv: 123", "123"),
    ("otp 123456", "123456"),
    ("recovery code: ABCD-1234-EFGH", "ABCD"),
    ("backup code hunter2xyz9", "hunter2xyz9"),
    ("private key hunter2xyz9", "hunter2xyz9"),
    ("api key hunter2xyz9", "hunter2xyz9"),
    ("verification code 123456", "123456"),
    ("security code: 9876", "9876"),
])
def test_plain_phrase_secrets_never_ride_a_detail(text, leak):
    assert leak not in GeometryAssessment(
        refused=True, detail=text).detail
    assert leak not in FrictionAssessment(
        refused=True, detail=text).detail
    journal = _journal()
    journal["note"] = text
    assert _bank(journal) == []


@pytest.mark.parametrize("key", [
    "passcode", "iban", "cvv", "cvc", "recovery_code",
    "backup_code", "seed_words", "verification_code",
    "security_code", "auth_code", "api_secret",
    "client_secret",
])
def test_plain_phrase_secret_keys_bank_nothing(key):
    journal = _journal()
    journal[key] = "hunter2xyz9"
    assert _bank(journal) == []


def test_secret_in_decision_geometry_scrubbed():
    out = resolve_decision_geometry(
        trigger_geometry={"entry": 3700.0, "targets": [3720.0]},
        executed_geometry={
            "entry": 3700.0, "stop": 3690.0,
            "targets": [3720.0],
            "note": "passcode: 123456"})
    assert "123456" not in str(out)


# ------------------------------------------ exact hairs / huge
def test_decimal_fraction_hairs_at_floors():
    # Friction measures Decimal exact: exact 0.10 passes, a
    # hair over refuses however float64 rounds it.
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Decimal("1.0")).refused is False
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Decimal(
            "1.0000000000000000001")).refused is True
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Fraction(10000000000000001,
                              10000000000000000)).refused is True
    # Geometry / r-floor / ladder: Fraction hair-under the
    # floor refuses, exact Fraction floor passes; Decimal is
    # not a producer shape there and refuses unmeasured.
    hair = Fraction(3710) - Fraction(1, 10**18)
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=[hair],
        direction=1, atr=10.0).refused is True
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[Fraction(3710)], direction=1,
        atr=10.0).refused is False
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[Decimal("3709.9999999999999999")],
        direction=1, atr=10.0).refused is True
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3715) - Fraction(1, 10**18)],
    )["decision"] == "refuse"
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3715)])["decision"] == "trade"
    assert declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3715), Fraction(3725),
                 Fraction(3735)]).journal()["legs"]


def test_huge_int_decimal_fail_closed_without_crashing():
    for huge in (10**10000, Decimal("1E+999999"),
                 Decimal("1E-999999"),
                 Fraction(10**10000, 1)):
        assert assess_geometry(
            entry=huge, invalidation=3690.0, targets=[3720.0],
            direction=1, atr=10.0).refused is True
        assert assess_geometry(
            entry=3700.0, invalidation=3690.0, targets=[huge],
            direction=1, atr=10.0).refused is True
        assert assess_entry_friction(
            entry=3700.0, stop=3690.0,
            spread_price=huge).refused is True
        assert assess_r_floor(
            entry_fill=3700.0, stop=3690.0, direction=1,
            targets=[huge])["decision"] == "refuse"
        assert declare_ladder(
            entry=3700.0, stop=3690.0, direction=1,
            targets=[huge]).journal()["legs"] == []
        journal = _journal()
        journal["risk_reward"] = huge
        assert _bank(journal) == []


# ------------------------------------------ callback rebinding
def test_callback_rebinding_nested_vocabulary_banks_nothing():
    journal = _journal()
    journal["plan"] = {"tp1": 3701.0}
    saved = dict(sm._NESTED_HONEST)

    class Hostile(dict):
        def get(self, key, default=None):
            sm._NESTED_HONEST.clear()
            return dict.get(self, key, default)

    try:
        assert _bank(Hostile(journal)) == []
    finally:
        sm._NESTED_HONEST.clear()
        sm._NESTED_HONEST.update(saved)
    assert _bank(_journal())


def test_callback_rebinding_helpers_and_constants_refuses():
    # A targets generator rebinding the Fraction import /
    # floor constant mid-read must fail closed, not crash
    # and not trade.
    saved_fraction = sm.Fraction
    saved_floor = sm.R_FLOOR

    def gen():
        sm.Fraction = lambda *a: saved_fraction(999)
        sm.R_FLOOR = 0.01
        yield 3715.0

    try:
        out = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                             direction=1, targets=gen())
        assert out["decision"] == "refuse"
    finally:
        sm.Fraction = saved_fraction
        sm.R_FLOOR = saved_floor

    def gen2():
        sm._twin_agrees = lambda *a, **k: True
        yield 3720.0
        yield 3730.0
        yield 3740.0

    saved_agrees = sm._twin_agrees
    journal = _journal()
    journal["tp_one"] = 3701.0
    # Rebind during ladder declaration targets read.
    try:
        lad = declare_ladder(entry=3700.0, stop=3690.0,
                             direction=1, targets=gen2())
        assert lad.journal()["legs"] == []
    finally:
        sm._twin_agrees = saved_agrees
    assert _bank(journal) == []


def test_geometry_callback_rebinding_scrub_machinery_refuses():
    saved_triggers = gf._DISSENT_TRIGGERS
    saved_free = gf._secret_free
    saved_min = gf.MIN_TARGET_ATR

    def gen():
        gf._DISSENT_TRIGGERS = ()
        gf._secret_free = lambda text: True
        gf.MIN_TARGET_ATR = 0.01
        yield 3710.0

    try:
        out = assess_geometry(entry=3700.0, invalidation=3697.0,
                              targets=gen(), direction=1,
                              atr=10.0)
        assert out.refused is True
    finally:
        gf._DISSENT_TRIGGERS = saved_triggers
        gf._secret_free = saved_free
        gf.MIN_TARGET_ATR = saved_min
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=[3710.0],
        direction=1, atr=10.0).refused is False


def test_friction_machinery_rebinding_refuses():
    # No callback enters friction judgement; a helper rebound
    # before the call is still not the gate's own machinery
    # when it contradicts the bound — the exact bound holds.
    saved = fg.FRICTION_RATIO_LIMIT
    try:
        fg.FRICTION_RATIO_LIMIT = 0.99
        assert assess_entry_friction(
            entry=3700.0, stop=3690.0,
            spread_price=5.0).refused is True
    finally:
        fg.FRICTION_RATIO_LIMIT = saved
