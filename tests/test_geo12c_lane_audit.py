"""Geo12c degenerate audit: validity / validator / exit.

Round11 closed plain-English synonym keys, nested wrappers,
huge-int geometry, unit dress, epsilon breach and secret
synonyms.  This round attacks the plain-English PHRASE layer
underneath ("setup is dead", "invalidation already hit",
"price already went through the stop", "do not take this",
with negations standing), affix/currency twins (usd_stop,
stop_usd, invalidation2), generator/set containers carrying
dissent beside list support, callback REBINDING of module
globals/helpers/constants mid-judgement, Decimal/Fraction
hairs at breach boundaries (exactly-at does not kill, an
epsilon past does), plain-phrase secrets (recovery phrase /
passcode / iban / cvv / otp code) leaking or journaling,
and huge-int shapes failing closed instead of abstaining.
Validity by conviction, never clock: plain clock names
weigh exactly 0 and expiry alone never kills.  Honest
names (session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, margin_*, currency_*,
stop_loss, all 139 registry names) survive.
"""
from decimal import Decimal
from fractions import Fraction

import pandas as pd
import pytest

from goldenswing.entry import validator as VA
from goldenswing.entry.validator import (
    CandleValidation,
    EntryType,
    POIConfirmation,
    choose_entry_type,
    confirm_at_poi,
)
from goldenswing.execution import validity as V
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.execution.validity import (
    Evidence,
    EvidenceWeights,
    ValidityState,
    gather_evidence,
    rejudge,
)
from goldenswing.live import exit as EX
from goldenswing.live.exit import (
    build_journal_entry,
    normalize_exit_reason,
    partial_r,
    realized_r,
)

STRONG = CandleValidation(True, "rejection_wick", 0.9)
KILL = Evidence("structure", -1.0, force=-4.0)
SUP = Evidence("structure", 1.0)
FRAME = pd.DataFrame({
    "open": [3690.0], "high": [3692.0],
    "low": [3688.0], "close": [3691.0]})


def _ctx(**kw):
    base = {"direction": 1, "level": 3690.0,
            "invalidation": 3680.0, "target": 3720.0,
            "price": 3690.0, "atr": 5.0}
    base.update(kw)
    return base


def _kills(out):
    return any(e.force == -4.0 for e in out)


def _journal(**kw):
    payload = {"direction": 1,
               "entry": {"price": 3690.0, "stop": 3680.0,
                         "target": 3720.0}}
    payload.update(kw.pop("payload", {}))
    kw.setdefault("reason", "tp1")
    kw.setdefault("realized", 1.5)
    kw.setdefault("exit_price", 3705.0)
    return build_journal_entry(payload, **kw)


# ---------------------------------------------------------- clock: age never kills
@pytest.mark.parametrize("name", [
    "valid_for_bars", "validity_window", "grace_period",
    "rest_period", "bars_held", "held_bars", "minutes_held",
    "setup_maturity", "tenure_bars", "window_bars",
    "how_old", "minutes_old",
])
def test_plain_clock_names_weight_zero_geo12(name):
    ev = Evidence(name, -1.0, force=-4.0)
    assert ev.name == "age"
    assert ev.value == 0.0 and ev.force == 0.0
    assert EvidenceWeights().weight(name) == 0.0


def test_expiry_phrase_alone_never_kills():
    out = gather_evidence(_ctx(
        note="setup has expired", expiry=0,
        extra=[Evidence("validity_window", -1.0, force=-4.0)]))
    assert not _kills(out)
    assert rejudge(ValidityState(prior=0.9), out,
                   EvidenceWeights()).alive
    assert ValidityState.from_dict(
        {"log_odds": 3.0, "expiry": 0}).alive


# ---------------------------------------------------------- phrase dissent
PHRASES = [
    "setup is dead", "trade is dead", "setup dead",
    "invalidation already hit", "invalidation was hit",
    "stop already hit", "price already went through the stop",
    "price went through invalidation",
    "target already reached", "target was reached",
    "no longer valid", "not valid anymore",
    "setup is not valid", "do not take this",
    "don't take this trade", "never take this",
    "already invalidated", "thesis is invalid",
]


@pytest.mark.parametrize("phrase", PHRASES)
@pytest.mark.parametrize("key", ["note", "status", "verdict"])
def test_ctx_phrase_dissent_kills(phrase, key):
    assert _kills(gather_evidence(_ctx(**{key: phrase})))


@pytest.mark.parametrize("phrase", [
    "setup is still valid", "invalidation not hit",
    "invalidation was not hit", "target not reached",
    "stop not hit", "price has not gone through the stop",
    "setup is not dead", "do take this",
    "invalidation intact", "target ahead",
])
def test_ctx_phrase_negation_stands(phrase):
    assert not _kills(gather_evidence(_ctx(note=phrase)))


def test_ctx_phrase_key_and_nested_and_detail():
    assert _kills(gather_evidence(_ctx(**{"setup is dead": True})))
    assert not _kills(gather_evidence(
        _ctx(**{"setup is dead": False})))
    assert _kills(gather_evidence(
        _ctx(setup={"note": "do not take this"})))
    assert _kills(gather_evidence(_ctx(extra=[
        Evidence("structure", 1.0, "setup is dead")])))
    assert not rejudge(
        ValidityState(prior=0.9),
        [Evidence("structure", 1.0, "invalidation already hit")],
        EvidenceWeights()).alive


@pytest.mark.parametrize("phrase", PHRASES)
def test_restore_phrase_dead(phrase):
    assert not ValidityState.from_dict(
        {"log_odds": 3.0, "note": phrase}).alive
    assert not ValidityState.from_dict(
        {"log_odds": 3.0, "status": phrase}).alive


def test_restore_phrase_negation_stands():
    assert ValidityState.from_dict(
        {"log_odds": 3.0,
         "note": "invalidation not hit"}).alive


@pytest.mark.parametrize("phrase,expected", [
    ("price already went through the stop", "sl"),
    ("stop already hit", "sl"),
    ("invalidation already hit", "invalidation"),
    ("setup is dead", "invalidation"),
    ("already invalidated", "invalidation"),
    ("target already reached", "tp3"),
    ("target was reached", "tp3"),
    ("do not take this", "unknown"),
])
def test_exit_phrase_reasons(phrase, expected):
    assert normalize_exit_reason(phrase) == expected


def test_journal_phrase_win_refused():
    assert _journal(payload={
        "note": "setup is dead"})["realized_r"] is None
    assert _journal(payload={
        "status": "do not take this"})["realized_r"] is None
    assert _journal(payload={
        "note": "invalidation not hit"})[
        "realized_r"] == pytest.approx(1.5)


@pytest.mark.parametrize("kind", [
    "do not take this", "setup is dead",
    "target already reached", "invalidation already hit",
])
def test_phrase_kind_never_rest_limit(kind):
    assert choose_entry_type(kind, STRONG) is \
        EntryType.MARKET_ON_CONFIRM


def test_phrase_detail_never_rest_limit():
    checked = CandleValidation(
        True, "rejection_wick", 0.9, "setup is dead")
    assert choose_entry_type("unknown_kind", checked) is \
        EntryType.MARKET_ON_CONFIRM


# ---------------------------------------------------------- affix / currency twins
@pytest.mark.parametrize("extra", [
    {"usd_stop": 3700.0}, {"stop_usd": 3700.0},
    {"invalidation2": 3700.0}, {"stop2": 3700.0},
    {"usd_invalidation": 3700.0},
    {"invalidation_usd": 3700.0},
    {"stop_loss2": 3700.0}, {"target2": 3600.0},
    {"usd_target": 3600.0}, {"target_usd": 3600.0},
    {"level2": 100.0}, {"entry2": 100.0},
    {"usd_entry": 100.0},
])
def test_ctx_affix_twin_contradiction_kills(extra):
    base = _ctx(price=3685.0)
    base.update(extra)
    assert _kills(gather_evidence(base))


@pytest.mark.parametrize("extra", [
    {"price_usd": 3670.0}, {"usd_price": 3670.0},
    {"price2": 3670.0},
])
def test_ctx_affix_price_breach_kills(extra):
    assert _kills(gather_evidence(_ctx(**extra)))


def test_ctx_affix_zone_edges_read():
    out = gather_evidence(_ctx(
        price=3685.0, zone_bottom_usd=3688.0,
        zone_top_usd=3692.0))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0
    out = gather_evidence(_ctx(
        price=3685.0,
        zone={"bottom_usd": 3688.0, "top_usd": 3692.0}))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0


def test_affix_frame_columns_read():
    frame = pd.DataFrame({
        "open_usd": [3690.0], "high_usd": [3692.0],
        "low_usd": [3688.0], "close_usd": [3691.0]})
    assert confirm_at_poi(frame, 1, 3688.0, 3692.0).confirmed
    out = gather_evidence(_ctx(
        entry_tf="M5",
        frames={"M5": {
            "open_usd": [3690.0] * 6,
            "high_usd": [3692.0] * 6,
            "low_usd": [3688.0] * 6,
            "close_usd": [3670.0] * 6}}))
    assert _kills(out)


def test_affix_restore_journal_exit():
    assert not ValidityState.from_dict(
        {"log_odds": 3.0, "alive2": False}).alive
    entry = _journal(payload={"entry": {
        "price": 3690.0, "stop_usd": 3700.0,
        "target": 3720.0}})
    assert entry["realized_r"] is None
    assert normalize_exit_reason("usd_stop_hit") == "sl"
    assert normalize_exit_reason("stop_usd_hit") == "sl"
    assert normalize_exit_reason("target_usd_hit") == "tp3"
    assert normalize_exit_reason("tp2") == "tp2"


def test_honest_affix_names_stand():
    out = gather_evidence(_ctx(
        currency="USD", currency_pair="XAUUSD",
        currency_code="USD", margin_level=50.0,
        margin_usd=100.0, planned_targets=[3720.0],
        session_name="london", sweep_index=3,
        token_count=42, fencing_token="abc123",
        stop_loss=3680.0, price_usd=3690.0))
    assert not _kills(out)
    assert rejudge(ValidityState(prior=0.9), out,
                   EvidenceWeights()).alive


# ---------------------------------------------------------- generator/set containers
def _gen_kill():
    yield KILL


@pytest.mark.parametrize("evidence", [
    [SUP, _gen_kill()],
    (SUP, _gen_kill()),
    {"a": SUP, "b": _gen_kill()},
    {SUP, _gen_kill()},
    (x for x in [[KILL]]),
    (x for x in [{"s": KILL}]),
    [SUP, {KILL}],
    [[_gen_kill()]],
])
def test_generator_set_dissent_not_hidden(evidence):
    assert not rejudge(ValidityState(prior=0.9), evidence,
                       EvidenceWeights()).alive


def test_extra_generator_beside_list_kills():
    assert _kills(gather_evidence(
        _ctx(extra=[SUP, _gen_kill()])))
    weights = EvidenceWeights()
    assert weights.learn(
        [SUP, _gen_kill()], conviction=0.9,
        outcome_valid=True) == {}


def test_exit_nested_containers():
    def gen_partial():
        yield {"fraction": 0.6, "r": 1.0}

    with pytest.raises(ValueError):
        realized_r([{"fraction": 0.6, "r": 1.0},
                    gen_partial()], 0.0)
    entry = _journal(
        payload={"narrative": [
            ["honest note"],
            (x for x in ["passcode is 123456"])]},
        partials=[gen_partial()])
    assert "123456" not in str(entry)
    assert entry["partials"] == [
        {"fraction": 0.6, "r": 1.0}]


def test_poi_shapes_generator_read():
    conf = POIConfirmation(
        True, "rejection", 0,
        shapes=(x for x in ["rejection"]),
        bar_indices={"rejection": 0})
    assert conf.confirmed
    conf = POIConfirmation(
        True, "rejection", 0, shapes={"rejection"},
        bar_indices={"rejection": 0})
    assert conf.confirmed


# ---------------------------------------------------------- callback rebinding
def test_ctx_generator_rebinding_helpers_restored():
    orig_pos, orig_fin = V._pos, V._fin

    def evil():
        V._pos = lambda v: None
        V._fin = lambda v: None
        V._canonical_name = lambda v: "age"
        yield 3690.0

    out = gather_evidence(_ctx(
        price=3670.0,
        frames={"M5": {"close": evil()}}))
    assert _kills(out)
    assert V._pos is orig_pos and V._fin is orig_fin
    assert _kills(gather_evidence(_ctx(price=3670.0)))


def test_rejudge_generator_rebinding_restored():
    orig_sig, orig_sound = V._sigmoid, V._sound_evidence

    def evil():
        V._sigmoid = lambda x: 0.99
        V._sound_evidence = lambda e: SUP
        V._KILL_CONVICTION = 0.0
        yield KILL

    assert not rejudge(ValidityState(prior=0.9), evil(),
                       EvidenceWeights()).alive
    assert V._sigmoid is orig_sig
    assert V._sound_evidence is orig_sound
    assert V._KILL_CONVICTION == 0.35


def test_producer_rebinding_globals_restored():
    orig_triggers = V._SECRET_TRIGGERS
    orig_sound_names = V._SOUND_NAMES

    def vandal(c):
        V._pos = lambda v: None
        V._SECRET_TRIGGERS = ()
        V._SOUND_NAMES = frozenset()
        V._geometry_kill = lambda ctx: None
        return Evidence("session", 0.0)

    V.register_producer(vandal)
    try:
        assert _kills(gather_evidence(_ctx(price=3670.0)))
    finally:
        V._PRODUCERS.remove(vandal)
    assert V._SECRET_TRIGGERS is orig_triggers
    assert V._SOUND_NAMES is orig_sound_names
    assert _kills(gather_evidence(_ctx(price=3670.0)))
    ev = Evidence("structure", 0.5,
                  "password is hunter2secret")
    assert "hunter2secret" not in ev.detail


def test_validator_frame_rebinding_restored():
    class EvilFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilFrame

        def __getitem__(self, key):
            VA._price = lambda v: None
            VA._canonical_kind = lambda v: "banana"
            VA._extract_arrays = lambda df: None
            return super().__getitem__(key)

    orig_price, orig_canon = VA._price, VA._canonical_kind
    frame = EvilFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], "close": [3691.0]})
    assert confirm_at_poi(frame, 1, 3688.0, 3692.0).confirmed
    assert VA._price is orig_price
    assert VA._canonical_kind is orig_canon
    assert confirm_at_poi(FRAME, 1, 3688.0, 3692.0).confirmed


def test_exit_payload_rebinding_restored():
    class Payload:
        def payload(self):
            EX._num = lambda v: 999.0
            EX._canonical_reason = lambda v: "tp3"
            EX.normalize_exit_reason = \
                lambda r: "tp3"
            return {"direction": 1,
                    "entry": {"price": 3690.0,
                              "stop": 3700.0,
                              "target": 3600.0}}

    orig_num, orig_canon = EX._num, EX._canonical_reason
    entry = build_journal_entry(
        Payload(), reason="sl", realized=-1.0,
        exit_price=3680.0)
    assert entry["realized_r"] is None
    assert entry["exit_reason"] == "sl"
    assert EX._num is orig_num
    assert EX._canonical_reason is orig_canon
    assert _journal()["realized_r"] == pytest.approx(1.5)


# ---------------------------------------------------------- Decimal/Fraction hairs
def test_decimal_fraction_breach_hair_kills():
    hair = Decimal("3679.9999999999999999")
    assert _kills(gather_evidence(_ctx(price=hair)))
    assert _kills(gather_evidence(_ctx(
        price=Fraction(3680 * 10 ** 18 - 1, 10 ** 18))))
    assert _kills(gather_evidence(_ctx(
        price=3680.0,
        invalidation=Decimal("3680.0000000000000001"))))
    # Exactly at invalidation is not through it.
    assert not _kills(gather_evidence(
        _ctx(price=Decimal(3680))))
    assert not _kills(gather_evidence(
        _ctx(price=Fraction(3680))))


def test_decimal_strength_hair_boundary():
    below = CandleValidation(
        True, "rejection_wick",
        Decimal("0.69999999999999999"))
    assert choose_entry_type("unknown_kind", below) is \
        EntryType.MARKET_ON_CONFIRM
    at = CandleValidation(
        True, "rejection_wick", Decimal("0.7"))
    assert choose_entry_type("unknown_kind", at) is \
        EntryType.LIMIT_AT_ZONE
    over = CandleValidation(
        True, "rejection_wick",
        Decimal("1.00000000000000001"))
    assert not over.valid


def test_fraction_partial_r_hair_not_minted():
    out = partial_r(
        entry_price=3690.0,
        stop=Fraction(3680 * 10 ** 18 - 1, 10 ** 18),
        direction=1, exit_price=3705.0)
    assert 0.0 < out < 1.5
    assert partial_r(
        entry_price=3690.0, stop=3680.0, direction=1,
        exit_price=3705.0) == pytest.approx(1.5)


# ---------------------------------------------------------- plain-phrase secrets
SECRET_TEXTS = [
    "recovery phrase is alpha bravo charlie",
    "wallet phrase is hunter2secret",
    "secret phrase is hunter2secret",
    "seed phrase is alpha bravo charlie",
    "passcode is 123456",
    "iban is DE89370400440532013000",
    "iban DE89 3704 0044 0532 0130 00",
    "cvv is 123",
    "otp code is 123456",
    "one time code is 123456",
    "verification code is 123456",
    "security code is 123",
    "auth code is 123456",
    "login code is 123456",
    "backup code is hunter2secret",
    "2fa code is 123456",
    "totp is 123456",
    "card number is 4111111111111111",
    "sort code is 12-34-56",
    "bank account is 123456789",
]


@pytest.mark.parametrize("text", SECRET_TEXTS)
def test_plain_phrase_secrets_never_journal(text):
    secret = text.split()[-1]
    ev = Evidence("structure", -1.0, text, force=-4.0)
    assert secret not in ev.detail
    assert normalize_exit_reason(text) == "unknown"
    entry = _journal(payload={
        "regime": text, "narrative": [text],
        "entry": {"price": 3690.0, "stop": 3680.0,
                  "target": 3720.0, "note": text}},
        reason="sl", realized=-1.0, exit_price=3680.0)
    assert secret not in str(entry)
    conf = POIConfirmation(
        True, "rejection", text, detail=text,
        shapes=["rejection"],
        bar_indices={"rejection": text})
    assert secret not in conf.detail
    assert secret not in str(conf.bar_index)


def test_secret_name_and_journal_key_never_journal():
    ev = Evidence("recovery_phrase_is_alpha_bravo", 0.5)
    assert "alpha" not in ev.name
    ev = Evidence("api_key_is_hunter2secret", 0.5)
    assert "hunter2secret" not in ev.name
    entry = _journal(payload={
        "entry": {"price": 3690.0, "stop": 3680.0,
                  "target": 3720.0,
                  "recovery phrase is alpha bravo": 1},
        "zone": {"passcode is 123456": 1}},
        reason="sl", realized=-1.0, exit_price=3680.0)
    assert "alpha" not in str(entry)
    assert "123456" not in str(entry)


@pytest.mark.parametrize("text", [
    "pin_bar confirmed", "token_count 42",
    "fencing_token abc123", "session_london open",
    "session_name london", "margin_level 150",
    "margin_usd 100", "currency_pair XAUUSD",
    "currency_usd 3690", "stop_loss 3680",
    "planned_targets 3720", "sweep_index 3",
    "api_key_count 3", "password_policy strict",
])
def test_honest_detail_names_survive(text):
    assert Evidence("structure", 0.5, text).detail == text
    checked = CandleValidation(
        True, "rejection_wick", 0.9, text)
    assert checked.detail == text


# ---------------------------------------------------------- huge-int fail-closed
def test_huge_int_state_and_counts_fail_closed():
    assert not ValidityState(
        prior=0.9, log_odds=-10 ** 400).alive
    out = gather_evidence(_ctx(touches=10 ** 400))
    zone = [e for e in out if e.name == "zone_consumption"]
    assert zone and zone[0].value < 0
    out = gather_evidence(_ctx(bars_in_zone=10 ** 400))
    absorb = [e for e in out if e.name == "absorption"]
    assert absorb and absorb[0].value < 0


def test_huge_int_validator_exit_bounded():
    assert choose_entry_type(10 ** 400, STRONG) is \
        EntryType.MARKET_ON_CONFIRM
    conf = POIConfirmation(
        True, "rejection", 10 ** 5000,
        shapes=["rejection"],
        bar_indices={"rejection": 10 ** 5000})
    assert not conf.confirmed
    with pytest.raises(ValueError) as exc:
        realized_r([], 10 ** 400)
    assert len(str(exc.value)) < 200
    assert partial_r(
        entry_price=10 ** 400, stop=3680.0, direction=1,
        exit_price=3705.0) == 0.0


# ---------------------------------------------------------- composed / honest
def test_honest_valid_setup_still_passes_geo12():
    out = gather_evidence(_ctx(
        note="invalidation not hit, setup is still valid",
        currency_pair="XAUUSD", margin_level=150.0,
        planned_targets=[3720.0], expiry=0,
        zone={"bottom": 3688.0, "top": 3692.0}))
    assert not _kills(out)
    assert rejudge(ValidityState(prior=0.9), out,
                   EvidenceWeights()).alive
    assert _journal(
        reason="target already reached")[
        "exit_reason"] == "tp3"
    assert _journal()["realized_r"] == pytest.approx(1.5)


def test_registry_names_survive_geo12():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        ev = Evidence(name, 0.5, f"{name} confirmed")
        assert name in ev.detail
