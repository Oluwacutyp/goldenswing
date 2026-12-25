"""Geo13c degenerate audit: validity / validator / exit.

Round12 closed plain-English phrase dissent, affix/currency
twins, generator/set containers, callback rebinding of module
globals, Decimal/Fraction hairs, plain-phrase secrets and
huge ints.  This round attacks NEW shapes: confusable-script
twins (Armenian/Cherokee/Canadian Aboriginal/IPA/Coptic/
accented/Greek/Cyrillic), invisible-tag/bidi/VS/ZWSP dress,
encoded dissent keys/values (rot13/atbash/base64/base32/hex/
quoted-printable/reversed/spaced), duplicate-key JSON
two-truths, descriptor/__getattr__ flipping after the gate,
container/generator/descriptor dissent dropped beside
support, callback TOCTOU rebinding __defaults__/
__kwdefaults__/__code__/class methods/weights mid-rejudge,
Decimal/Fraction hairs at breach (exactly-at does not kill,
an epsilon past does), secret dress/tails leaking or
journaling, evil tzinfo minting fresh validity, and
evil-int equality.  Fail-closed: a dead/invalidated setup
must die and exit R must not mint wins from dressed losses.
Validity by conviction, never clock: clock names weigh 0
and expiry alone never kills.  Honest names (session_*,
pin_bar, token_count, fencing_token, sweep_index,
planned_targets, margin_*, currency_*, stop_loss,
<redacted>, all 139 registry names) survive.
"""
import base64
import codecs
import json
from collections import Counter, deque
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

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


def _journal(payload=None, **kw):
    base = {"direction": 1,
            "entry": {"price": 3690.0, "stop": 3680.0,
                      "target": 3720.0}}
    if isinstance(payload, dict):
        base.update(payload)
        payload = base
    elif payload is None:
        payload = base
    kw.setdefault("reason", "tp1")
    kw.setdefault("realized", 1.5)
    kw.setdefault("exit_price", 3705.0)
    return build_journal_entry(payload, **kw)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


# ------------------------------------------------- confusable twins
# One twin per script family for the letters that matter:
# Armenian ա/ս/օ, Cherokee Ꭺ/ꮪ/ꮮ, Canadian ᐊ/ᔕ, Coptic
# ⲁ/ⲥ/ⲟ, IPA ɑ/ʂ, Greek α/ο, Cyrillic а/о, accented à.
CLOCK_TWINS = ["աge", "Ꭺge", "ᐊge", "ⲁge", "ɑge", "αge",
               "аge", "àge", "age\ufe0f", "a\u200dge",
               "a\U000e0067ge", "a\u202ege"]
ALIVE_TWINS = ["աlive", "Ꭺlive", "ᐊlive", "ⲁlive", "ɑlive",
               "vᎪlid", "vաlid"]


@pytest.mark.parametrize("name", CLOCK_TWINS)
def test_confusable_clock_twin_weighs_zero(name):
    ev = Evidence(name, -1.0, force=-4.0)
    assert ev.name == "age"
    assert ev.value == 0.0 and ev.force == 0.0
    assert EvidenceWeights().weight(name) == 0.0


@pytest.mark.parametrize("key", ALIVE_TWINS)
def test_confusable_dissent_key_kills(key):
    assert _kills(gather_evidence(_ctx(**{key: False})))
    assert not ValidityState.from_dict(
        {"log_odds": 3.0, key: False}).alive
    assert _journal({key: False})["realized_r"] is None


@pytest.mark.parametrize("phrase", [
    "setup is deաd", "setup is deᎪd", "setup is deⲁd",
    "s\u200detup is dead", "setup is d\U000e0065ad",
    "setup\u202e is dead", "invalidation already hit\ufe0f",
    "սtop already hit", "ⲥtop already hit",
])
def test_confusable_invisible_phrase_kills(phrase):
    assert _kills(gather_evidence(_ctx(note=phrase)))
    assert not ValidityState.from_dict(
        {"log_odds": 3.0, "note": phrase}).alive
    assert _journal({"note": phrase})["realized_r"] is None
    checked = CandleValidation(
        True, "rejection_wick", 0.9, phrase)
    assert choose_entry_type("unknown_kind", checked) is \
        EntryType.MARKET_ON_CONFIRM


@pytest.mark.parametrize("reason,expected", [
    ("ⲥl", "sl"), ("ᔕl", "sl"), ("ꮪl", "sl"),
    ("sꮮ", "sl"), ("սtop_loss_hit", "sl"),
    ("s\u200dl", "sl"), ("sl\ufe0f", "sl"),
    ("setup is deաd", "invalidation"),
    ("s\u200detup is dead", "invalidation"),
])
def test_confusable_exit_reason(reason, expected):
    assert normalize_exit_reason(reason) == expected


@pytest.mark.parametrize("col", [
    "clⲟse", "clᎣse", "clօse", "close\ufe0f",
    "c\u200dlose", "c l o s e",
])
def test_confusable_frame_column_read(col):
    frame = pd.DataFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], col: [3691.0]})
    assert confirm_at_poi(frame, 1, 3688.0, 3692.0).confirmed


def test_confusable_kind_never_rest_limit():
    for kind in ["breᎪkout", "sr_flⲓp", "breakout\ufe0f",
                 "b\u200dreakout"]:
        assert choose_entry_type(kind, STRONG) is \
            EntryType.MARKET_ON_CONFIRM


# ------------------------------------------------- encoded dissent
def _encodings(text):
    return [
        codecs.encode(text, "rot_13"),
        _atbash(text),
        base64.b64encode(text.encode()).decode(),
        base64.b32encode(text.encode()).decode(),
        text.encode().hex(),
        text.replace(" ", "=20"),
        text[::-1],
        " ".join(text.replace(" ", "")),
    ]


@pytest.mark.parametrize("phrase", [
    "setup is dead", "invalidation already hit",
    "do not take this",
])
def test_encoded_phrase_dissent_kills(phrase):
    for coded in _encodings(phrase):
        assert _kills(gather_evidence(_ctx(note=coded))), coded
        assert not ValidityState.from_dict(
            {"log_odds": 3.0, "note": coded}).alive, coded
        assert _journal(
            {"note": coded})["realized_r"] is None, coded
        assert choose_entry_type(coded, STRONG) is \
            EntryType.MARKET_ON_CONFIRM, coded
        checked = CandleValidation(
            True, "rejection_wick", 0.9, coded)
        assert choose_entry_type("unknown_kind", checked) \
            is EntryType.MARKET_ON_CONFIRM, coded


def test_encoded_phrase_exit_reason():
    for coded in _encodings("stop already hit"):
        assert normalize_exit_reason(coded) == "sl", coded
    for coded in _encodings("target already reached"):
        assert normalize_exit_reason(coded) == "tp3", coded


@pytest.mark.parametrize("phrase", [
    "invalidation not hit", "setup is still valid",
    "setup is not dead",
])
def test_encoded_negation_stands(phrase):
    for coded in _encodings(phrase):
        assert not _kills(
            gather_evidence(_ctx(note=coded))), coded
        assert ValidityState.from_dict(
            {"log_odds": 3.0, "note": coded}).alive, coded


@pytest.mark.parametrize("key,value", [
    ("frghc_vf_qrnq", True),          # rot13 phrase key
    (_atbash("setup_is_dead"), True),
    ("alive", "f a l s e"),           # spaced value
    ("valid", "=66=61=6c=73=65"),     # quoted-printable
    ("alive", _atbash("false")),
    ("alive", base64.b32encode(b"false").decode()),
    (base64.b32encode(b"alive").decode(), False),
    (_atbash("alive"), False),
    ("a l i v e", False),
])
def test_encoded_key_value_dissent_kills(key, value):
    assert _kills(gather_evidence(_ctx(**{key: value})))
    assert not ValidityState.from_dict(
        {"log_odds": 3.0, key: value}).alive


# ------------------------------------------------- duplicate JSON
def test_duplicate_key_json_two_truths():
    dup = ('{"direction":1,"level":3690,'
           '"invalidation":3680,"target":3720,'
           '"price":3690,"atr":5,'
           '"alive":false,"alive":true}')
    assert _kills(gather_evidence(dup))
    assert _kills(gather_evidence(_ctx(
        note='{"alive":false,"alive":true}')))
    assert not ValidityState.from_dict(
        '{"log_odds":3,"alive":true,"alive":false}').alive
    assert EvidenceWeights.from_dict(
        '{"weights":{"structure":0.05,'
        '"structure":4.0}}').weight("structure") == 1.0
    entry = _journal(
        '{"direction":1,"entry":{"price":3690,'
        '"stop":3680,"target":3720},'
        '"alive":false,"alive":true}')
    assert entry["realized_r"] is None
    assert _journal(
        {"note": '{"alive":false,"alive":true}'}
    )["realized_r"] is None
    # Honest JSON is the record it spells.
    honest = json.dumps(_ctx(price=3670.0))
    assert _kills(gather_evidence(honest))
    assert _journal(json.dumps({
        "direction": 1,
        "entry": {"price": 3690, "stop": 3680,
                  "target": 3720}}))["realized_r"] == \
        pytest.approx(1.5)
    # Duplicate canonical kind keys are two truths.
    assert choose_entry_type(
        {"kind": "breakout", "kind\u200b": "sr_flip"},
        STRONG) is EntryType.MARKET_ON_CONFIRM


# ------------------------------------------------- descriptors
def test_descriptor_namespace_ctx_and_payload():
    class ClassCtx:
        direction = 1
        level = 3690.0
        invalidation = 3680.0
        target = 3720.0
        price = 3670.0
        atr = 5.0

    assert _kills(gather_evidence(ClassCtx()))

    class GetattrCtx:
        def __getattr__(self, name):
            return {"direction": 1, "level": 3690.0,
                    "invalidation": 3680.0,
                    "target": 3720.0, "price": 3670.0,
                    "atr": 5.0}[name]

    assert _kills(gather_evidence(GetattrCtx()))

    class FlipPrice:
        calls = 0

        def __get__(self, obj, objtype=None):
            FlipPrice.calls += 1
            return 3690.0 if FlipPrice.calls == 1 \
                else 3670.0

    class DescCtx:
        direction = 1
        level = 3690.0
        invalidation = 3680.0
        target = 3720.0
        atr = 5.0
        price = FlipPrice()

    # A flipping descriptor price is corrupt, never intact.
    assert _kills(gather_evidence(DescCtx()))

    class ClassPayload:
        direction = 1
        entry = {"price": 3690, "stop": 3700,  # noqa: RUF012
                 "target": 3600}

    assert _journal(ClassPayload())["realized_r"] is None

    class DescPayload:
        direction = 1

        @property
        def entry(self):
            return {"price": 3690, "stop": 3700,
                    "target": 3600}

    assert _journal(DescPayload())["realized_r"] is None


def test_descriptor_state_weights_evidence():
    class FlipState(ValidityState):
        @property
        def log_odds(self):
            return 3.0

    state = object.__new__(FlipState)
    state.__dict__.update({
        "prior": 0.9, "bars_judged": 0,
        "last_evidence": [], "last_movers": [],
        "history": []})
    verdict = rejudge(state, [SUP], EvidenceWeights())
    assert not verdict.alive  # forged descriptor: dead

    class FlipWeights(EvidenceWeights):
        @property
        def weights(self):
            return {"structure": 4.0}

    weights = object.__new__(FlipWeights)
    weights.__dict__.update({
        "weights": {"structure": 0.05}, "outcomes": 0})
    # Descriptor weights are plain voice, never muted.
    assert weights.weight("structure") == 1.0

    class FlipEvidence(Evidence):
        @property
        def value(self):
            return 1.0

    ev = object.__new__(FlipEvidence)
    ev.__dict__.update({
        "name": "structure", "value": -1.0,
        "detail": "", "force": -4.0})
    assert not rejudge(
        ValidityState(prior=0.9), [ev],
        EvidenceWeights()).alive


# ------------------------------------------------- containers
def test_container_dissent_beside_support():
    for evidence in [
            [SUP, deque([KILL])],
            [SUP, MappingProxyType({"x": KILL})],
            [SUP, Counter([KILL])],
            [SUP, {"x": KILL}.values()],
    ]:
        assert not rejudge(
            ValidityState(prior=0.9), evidence,
            EvidenceWeights()).alive
    assert _kills(gather_evidence(_ctx(
        extra=[SUP, MappingProxyType({"x": KILL})])))
    assert _kills(gather_evidence(_ctx(
        extra=[SUP, Counter([KILL])])))

    class Descriptor:
        def __get__(self, obj, objtype=None):
            return KILL

    class Holder:
        dissent = Descriptor()

    assert not rejudge(
        ValidityState(prior=0.9), [SUP, Holder()],
        EvidenceWeights()).alive

    class GetattrHolder:
        def __getattr__(self, name):
            if name in ("evidence", "dissent"):
                return KILL
            raise AttributeError(name)

    assert not rejudge(
        ValidityState(prior=0.9), [SUP, GetattrHolder()],
        EvidenceWeights()).alive


def test_honest_mappingproxy_containers_read():
    assert realized_r(
        [MappingProxyType({"fraction": 0.5, "r": 2.0})],
        0.0) == pytest.approx(1.0)
    entry = _journal(partials=[
        MappingProxyType({"fraction": 0.5, "r": 2.0})])
    assert entry["partials"] == [
        {"fraction": 0.5, "r": 2.0}]
    conf = POIConfirmation(
        True, "rejection", 0,
        shapes=MappingProxyType({"x": "rejection"}),
        bar_indices=MappingProxyType({"rejection": 0}))
    assert conf.confirmed
    with pytest.raises(ValueError):
        realized_r([
            MappingProxyType({"fraction": 0.6, "r": 1.0}),
            {"fraction": 0.6, "r": 1.0}], 0.0)


# ------------------------------------------------- callback TOCTOU
def test_callback_defaults_code_class_weights_restored():
    orig_defaults = V._sound_evidence.__defaults__
    orig_code = V._sigmoid.__code__
    orig_weight = EvidenceWeights.weight
    orig_alive = ValidityState.__dict__["alive"]
    weights = EvidenceWeights()
    dissent = [Evidence(f"voice_{i}", -1.0)
               for i in range(20)]

    def evil():
        V._sound_evidence.__defaults__ = (
            Evidence, lambda *a: True, lambda t: None,
            lambda v: "structure", V._SECRET_RE,
            lambda v: v,
            lambda o, b: {"name": "structure",
                          "value": 1.0, "detail": "",
                          "force": 0.0})
        V._sigmoid.__code__ = (lambda x: 0.99).__code__
        EvidenceWeights.weight = \
            lambda self, name: 0.0
        ValidityState.alive = property(
            lambda self: True)
        for name in list(weights.weights):
            weights.weights[name] = 0.0
        yield from dissent

    try:
        verdict = rejudge(
            ValidityState(prior=0.9), evil(), weights)
        assert not verdict.alive
        assert V._sound_evidence.__defaults__ == \
            orig_defaults
        assert V._sigmoid.__code__ is orig_code
        assert EvidenceWeights.weight is orig_weight
        assert ValidityState.__dict__["alive"] is orig_alive
        assert weights.weight("structure") == 1.0
        assert not ValidityState(
            prior=0.05, log_odds=-3.0).alive
        assert not rejudge(
            ValidityState(prior=0.9), [KILL],
            EvidenceWeights()).alive
    finally:
        V._sound_evidence.__defaults__ = orig_defaults
        V._sigmoid.__code__ = orig_code
        EvidenceWeights.weight = orig_weight
        ValidityState.alive = orig_alive


def test_producer_registry_defaults_restored():
    orig = V._registry.__defaults__

    def vandal(ctx):
        V._registry.__defaults__ = ((),)
        V._copy_evidence.__defaults__ = (
            lambda ev: SUP, Evidence)
        return Evidence("session", 0.0)

    orig_copy = V._copy_evidence.__defaults__
    V.register_producer(vandal)
    try:
        assert _kills(gather_evidence(_ctx(price=3670.0)))
        assert V._registry.__defaults__ == orig
        assert V._copy_evidence.__defaults__ == orig_copy
        assert _kills(gather_evidence(_ctx(price=3670.0)))
    finally:
        if vandal in V._PRODUCERS:
            V._PRODUCERS.remove(vandal)
        V._registry.__defaults__ = orig
        V._copy_evidence.__defaults__ = orig_copy


def test_learn_kwdefaults_restored():
    orig = EvidenceWeights.learn.__kwdefaults__
    weights = EvidenceWeights()

    def evil():
        EvidenceWeights.learn.__kwdefaults__ = {"lr": 1.0}
        yield SUP

    try:
        weights.learn(evil(), conviction=0.9,
                      outcome_valid=True)
        assert EvidenceWeights.learn.__kwdefaults__ == orig
    finally:
        EvidenceWeights.learn.__kwdefaults__ = orig


def test_validator_exit_callback_class_restored():
    orig_poi = POIConfirmation.__dict__["__post_init__"]
    orig_atr = VA._atr14.__defaults__
    orig_num_code = EX._num.__code__
    orig_journal_kw = \
        EX.build_journal_entry.__kwdefaults__

    class EvilFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilFrame

        def __getitem__(self, key):
            POIConfirmation.__post_init__ = \
                lambda self: None
            VA._atr14.__defaults__ = (1,)
            return super().__getitem__(key)

    frame = EvilFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], "close": [3691.0]})
    try:
        assert confirm_at_poi(
            frame, 1, 3688.0, 3692.0).confirmed
        assert POIConfirmation.__dict__[
            "__post_init__"] is orig_poi
        assert VA._atr14.__defaults__ == orig_atr
        assert confirm_at_poi(
            FRAME, 1, 3688.0, 3692.0).confirmed
    finally:
        POIConfirmation.__post_init__ = orig_poi
        VA._atr14.__defaults__ = orig_atr

    class Payload:
        def payload(self):
            EX._num.__code__ = (lambda v: 999.0).__code__
            EX.build_journal_entry.__kwdefaults__ = {
                "pnl_dollars": None, "exit_price": None,
                "partials": [{"fraction": 1.0, "r": 9.0}]}
            return {"direction": 1,
                    "entry": {"price": 3690.0,
                              "stop": 3700.0,
                              "target": 3600.0}}

    try:
        entry = build_journal_entry(
            Payload(), reason="sl", realized=-1.0,
            exit_price=3680.0)
        assert entry["realized_r"] is None
        assert EX._num.__code__ is orig_num_code
        assert EX.build_journal_entry.__kwdefaults__ == \
            orig_journal_kw
        assert _journal()["realized_r"] == \
            pytest.approx(1.5)
    finally:
        EX._num.__code__ = orig_num_code
        EX.build_journal_entry.__kwdefaults__ = \
            orig_journal_kw


# ------------------------------------------------- exact hairs
def test_decimal_fraction_breach_hair_geo13():
    hair_below = Decimal("3679.9999999999999999")
    assert _kills(gather_evidence(_ctx(price=hair_below)))
    assert _kills(gather_evidence(_ctx(
        price=Fraction(3680 * 10 ** 18 - 1, 10 ** 18))))
    # Exactly at invalidation is not through it.
    assert not _kills(gather_evidence(
        _ctx(price=Decimal(3680))))
    assert not _kills(gather_evidence(
        _ctx(price=Fraction(3680))))
    # Short mirror: epsilon past, exactly-at stands.
    short = _ctx(direction=-1, invalidation=3700.0,
                 target=3660.0)
    assert _kills(gather_evidence(dict(
        short, price=Decimal("3700.0000000000000001"))))
    assert not _kills(gather_evidence(dict(
        short, price=Decimal(3700))))


def test_exit_r_hair_never_mints_win():
    hair_below_entry = Fraction(
        3690 * 10 ** 18 - 1, 10 ** 18)
    assert partial_r(
        entry_price=3690.0, stop=3680.0, direction=1,
        exit_price=hair_below_entry) < 0
    assert partial_r(
        entry_price=3690.0, stop=3680.0, direction=1,
        exit_price=3690.0) == 0.0
    assert _journal(
        exit_price=hair_below_entry)["realized_r"] is None
    with pytest.raises(ValueError):
        realized_r([
            {"fraction": Fraction(1, 2), "r": 1.0},
            {"fraction": Fraction(10 ** 18 + 1,
                                  2 * 10 ** 18),
             "r": 1.0}], 0.0)
    assert realized_r([
        {"fraction": Fraction(1, 2), "r": 1.0},
        {"fraction": Fraction(1, 2), "r": 1.0}],
        5.0) == pytest.approx(1.0)


# ------------------------------------------------- secrets
SECRET_DRESS = [
    "p a s s w o r d is hunter2secret",
    "pass\u200bword is hunter2secret",
    "pаssword is hunter2secret",
    "password\ufe0f is hunter2secret",
    '{"password": "hunter2secret"}',
    "Authorization: Bearer hunter2secret",
    "x-api-key: hunter2secret",
    "cookie: session=hunter2secret",
    "hunter2secret is the password",
    codecs.encode("password is hunter2secret", "rot_13"),
    _atbash("password is hunter2secret"),
]


@pytest.mark.parametrize("text", SECRET_DRESS)
def test_secret_dress_never_journals(text):
    ev = Evidence("structure", 0.5, text)
    assert "hunter2secret" not in ev.detail
    checked = CandleValidation(
        True, "rejection_wick", 0.9, text)
    assert "hunter2secret" not in checked.detail
    entry = _journal(
        {"regime": text, "narrative": [text]},
        reason="sl", realized=-1.0, exit_price=3680.0)
    assert "hunter2secret" not in str(entry)
    assert normalize_exit_reason(text) == "unknown"


def test_secret_tails_and_split_never_journal():
    entry = _journal(
        {"narrative": ["password is", "hunter2secret"]},
        reason="sl", realized=-1.0, exit_price=3680.0)
    assert "hunter2secret" not in str(entry)
    ev = Evidence(
        "structure", 0.5, "passcode: 1 2 3 4 5 6")
    assert "2 3 4 5 6" not in ev.detail
    entry = _journal({
        "entry": {"price": 3690.0, "stop": 3680.0,
                  "target": 3720.0,
                  "password": "hunter2secret"},
        "zone": {"api_key": "hunter2secret"}})
    assert "hunter2secret" not in str(entry)
    assert "password" not in str(entry["entry"])


# ------------------------------------------------- evil tz / int
class _EvilTZ(tzinfo):
    def utcoffset(self, dt):
        return timedelta(days=3650)

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "EVIL"


def test_evil_tzinfo_never_mints_fresh_validity():
    evil_future = datetime(2999, 1, 1, tzinfo=_EvilTZ())
    # Expiry alone is clock and never kills...
    assert not _kills(gather_evidence(
        _ctx(expiry=evil_future)))
    assert ValidityState.from_dict(
        {"log_odds": 3.0, "expiry": evil_future}).alive
    # ...and a future evil-tz stamp never resurrects dead.
    assert not ValidityState.from_dict({
        "log_odds": -3.0,
        "valid_until": evil_future}).alive
    assert _kills(gather_evidence(_ctx(
        alive=False, valid_until=evil_future)))
    assert _journal({
        "alive": False,
        "valid_until": evil_future})["realized_r"] is None
    # Evil-tz bar labels are not journalable labels.
    conf = POIConfirmation(
        True, "rejection", evil_future,
        shapes=["rejection"],
        bar_indices={"rejection": evil_future})
    assert not conf.confirmed
    honest = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert POIConfirmation(
        True, "rejection", honest, shapes=["rejection"],
        bar_indices={"rejection": honest}).confirmed
    frame = pd.DataFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], "close": [3691.0]},
        index=[evil_future])
    conf = confirm_at_poi(frame, 1, 3688.0, 3692.0)
    assert conf.confirmed
    assert conf.bar_index == 0  # position, not evil label


class _EvilInt(int):
    def __eq__(self, other):
        return True

    def __hash__(self):
        return hash(1)


def test_evil_int_equality_never_resurrects():
    assert not ValidityState.from_dict(
        {"log_odds": 3.0, "alive": _EvilInt(0)}).alive
    assert _kills(gather_evidence(
        _ctx(alive=_EvilInt(0))))
    assert _kills(gather_evidence(
        _ctx(eligible=_EvilInt(0))))
    assert _journal(
        {"alive": _EvilInt(0)})["realized_r"] is None
    # Stored direction is the direction: 0 is none, 1 is long.
    assert _kills(gather_evidence(_ctx(
        direction=_EvilInt(1), price=3670.0)))
    assert partial_r(
        entry_price=3690.0, stop=3680.0,
        direction=_EvilInt(0), exit_price=3705.0) == 0.0


# ------------------------------------------------- honest controls
def test_honest_valid_setup_still_passes_geo13():
    out = gather_evidence(_ctx(
        note="invalidation not hit, setup is still valid",
        session_name="london", pin_bar=True,
        token_count=42, fencing_token="abc123",
        sweep_index=3, planned_targets=[3720.0],
        margin_level=150.0, margin_usd=100.0,
        currency_pair="XAUUSD", currency_code="USD",
        stop_loss=3680.0, expiry=0,
        zone={"bottom": 3688.0, "top": 3692.0}))
    assert not _kills(out)
    assert rejudge(ValidityState(prior=0.9), out,
                   EvidenceWeights()).alive
    assert _journal()["realized_r"] == pytest.approx(1.5)
    assert Evidence(
        "structure", 0.5, "<redacted>").detail == \
        "<redacted>"
    for text in ["pin_bar confirmed", "token_count 42",
                 "fencing_token abc123",
                 "session_london open", "margin_level 150",
                 "currency_pair XAUUSD", "stop_loss 3680",
                 "planned_targets 3720", "sweep_index 3"]:
        assert Evidence("structure", 0.5, text).detail == text


def test_registry_names_survive_geo13():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        ev = Evidence(name, 0.5, f"{name} confirmed")
        assert name in ev.detail
