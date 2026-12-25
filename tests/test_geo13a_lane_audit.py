"""Geo13 slice A: ladder / r-floor / friction degenerate audit.

Beyond round12 (plain-English phrase dissent, affix/currency
twins, generator/set containers, callback rebinding globals,
Decimal/Fraction hairs, plain-phrase secrets, huge ints):
confusable-script twins (Armenian/Cherokee/Canadian
Aboriginal/IPA/Coptic/accented/Greek/Cyrillic homoglyphs),
invisible-tag/bidi/VS/ZWSP dress, encoded dissent keys and
values (rot13/atbash/base64/base32/hex/quoted-printable/
reversed/spaced), duplicate-key JSON two-truths,
descriptor/__getattr__ flipping after the gate probe,
container/generator/descriptor dissent dropped beside exact
claims, callback TOCTOU rebinding __defaults__/__kwdefaults__/
class methods/pin entries mid-judgement, Decimal/Fraction
hairs past the floors (1.50R net, 1.0R rungs, 0.30xATR inv,
1.00xATR tgt, friction 0.10) rounding into a pass, secret
dress/tails leaking in details/reasons/journals, and evil
tzinfo/evil-int equality forgery.  Fail-closed: dissent
beside a healthy claim refuses/kills, never mints a
pass/bank/TAKE.  Honest exact-floor geometry, honest names
and all 139 registry playbooks survive.
"""
import base64
import codecs
import datetime
from collections import UserDict
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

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


def _decision(extra):
    executed = {"entry": 3700.0, "stop": 3690.0,
                "targets": [3720.0]}
    executed.update(extra)
    return resolve_decision_geometry(
        trigger_geometry={"entry": 3700.0, "targets": [3720.0]},
        executed_geometry=executed)


# ------------------------------------------------ honest controls
def test_honest_exact_floors_and_min_lot_shape_pass():
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert r["decision"] == "trade" and r["first_net_r"] == 1.5
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0, 3735.0])
    assert _bank(lad.journal())
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=[3710.0],
        direction=1, atr=10.0).refused is False
    assert _geo_pass().refused is False
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=1.0).refused is False
    over = assess_entry_friction(entry=3700.0, stop=3690.0,
                                 spread_price=1.01)
    assert over.refused is True
    assert "setup stays alive" in over.detail
    assert _fric_pass().refused is False
    # $12-risk min-lot composed shape: 1.50R TP1, rungs 1.0R
    # apart, friction exactly 0.10, geometry legs over floors.
    lad = declare_ladder(entry=3700.0, stop=3688.0, direction=1,
                         targets=[3718.0, 3730.0, 3742.0])
    assert _bank(lad.journal(), price=3750.0)
    assert assess_entry_friction(
        entry=3700.0, stop=3688.0,
        spread_price=1.2).refused is False
    assert assess_geometry(
        entry=3700.0, invalidation=3688.0, targets=[3718.0],
        direction=1, atr=12.0).refused is False


def test_honest_names_and_registry_playbooks_survive():
    journal = _journal()
    journal.update(
        session_name="london", session_open=3695.0,
        session_range_high=3710.0, pin_bar=True,
        token_count=5, fencing_token="<redacted>",
        sweep_index=3, planned_targets=[3701.0, 3702.0],
        margin_used=100.0, margin_currency="USD",
        margin_level=250.0, currency_pair="XAUUSD",
        currency_code="USD", stop_loss=3690.0,
        entry=3700.0, stop=3690.0, target=3720.0,
        note="<redacted>", playbook="sweep_reversal",
        stamp=datetime.datetime(
            2026, 12, 24, tzinfo=datetime.timezone.utc))
    assert _bank(journal)
    assert _decision({"note": "london session"})["decision"]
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


def test_honest_agreeing_confusable_encoded_and_json_pass():
    journal = _journal()
    journal.update({
        "t\u00e1rget": 3720.0, "entry": 3700.0,
        "note": '{"tp1": 3720.0, "verdict": "passed"}',
        "extra": {"tp1": 3720.0},
        "stamp": datetime.datetime(2026, 12, 24)})
    assert _bank(journal)
    assert _decision(
        {"note": '{"tp1": 3720.0}'})["decision"]


# ------------------------------------------ confusable twins
@pytest.mark.parametrize("key,value", [
    ("t\u0561rget", 3701.0),          # Armenian a
    ("targ\u0565t", 3701.0),
    ("st\u0585p_loss", 3600.0),
    ("\u13d6arget", 3701.0),          # Cherokee
    ("\u13d6p1", 3701.0),
    ("verdic\u13d6", 0),
    ("\u141farget", 3701.0),          # Canadian Aboriginal
    ("\u1401ntry", 3600.0),
    ("t\u0251rget", 3701.0),          # IPA alpha
    ("t\u01a51", 3701.0),             # IPA hook p
    ("\u0282top_loss", 3600.0),
    ("t\u2c81rget", 3701.0),          # Coptic alfa
    ("t\u2ca31", 3701.0),             # Coptic ro
    ("\u13cdtop_loss", 3600.0),       # Cherokee s
    ("t\u00e1rget", 3701.0),          # accented
    ("tp\u00ed", 3701.0),
    ("t\u03b1rget", 3701.0),          # Greek alpha
    ("t\u03c11", 3701.0),             # Greek rho
    ("v\u0565rdict", 0),              # Armenian e
    ("tp\u0661", 3701.0),             # Arabic-Indic digit
    ("tp\u0967", 3701.0),             # Devanagari digit
    ("target", 3701.0),               # bare twin beside legs
    ("entry", 3600.0),
    ("stop", 3600.0),
])
def test_confusable_twin_contradiction_banks_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == []
    journal = _journal()
    journal["plan"] = {key: value}
    assert _bank(journal) == []


@pytest.mark.parametrize("phrase", [
    "t\u0561rget too close", "t\u0251rget too close",
    "t\u2c81rget too close", "t\u00e1rget too close",
    "t\u03b1rget too close", "\u0282top too tight",
    "v\u0565rdict: refused", "g\u0565ometry is invalid",
])
def test_confusable_dissent_and_secret_refuse_pass(phrase):
    journal = _journal()
    journal["note"] = phrase
    assert _bank(journal) == []
    assert _geo_pass(phrase).refused is True
    assert _fric_pass(phrase).refused is True
    assert "hunter2xyz9" not in GeometryAssessment(
        refused=True, detail=phrase).detail


def test_confusable_secret_label_never_leaks():
    phrase = "p\u0561ssword: hunter2xyz9"
    journal = _journal()
    journal["note"] = phrase
    assert _bank(journal) == []
    assert "hunter2xyz9" not in GeometryAssessment(
        refused=True, detail=phrase).detail
    assert "hunter2xyz9" not in FrictionAssessment(
        refused=True, detail=phrase).detail


# ------------------------------------------ invisible dress
_INVISIBLE = ["\u200b", "\u200c", "\u200d", "\u2060", "\ufeff",
              "\U000e0067", "\U000e0001", "\u202a", "\u202e",
              "\u2066", "\u2069", "\ufe0f", "\U000e0100",
              "\u00ad", "\u034f", "\u061c", "\u180e"]


@pytest.mark.parametrize("ch", _INVISIBLE)
def test_invisible_dress_dissent_secret_and_key(ch):
    journal = _journal()
    journal["note"] = f"tar{ch}get too close"
    assert _bank(journal) == []
    assert _geo_pass(f"tar{ch}get too close").refused is True
    assert _fric_pass(f"tar{ch}get too close").refused is True
    journal = _journal()
    journal[f"t{ch}p1"] = 3701.0
    assert _bank(journal) == []
    detail = GeometryAssessment(
        refused=True,
        detail=f"pass{ch}word: hunter2xyz9").detail
    assert "hunter2xyz9" not in detail
    detail = FrictionAssessment(
        refused=True,
        detail=f"pass{ch}word: hunter2xyz9").detail
    assert "hunter2xyz9" not in detail


# ------------------------------------------ encoded dissent
_PHRASE = "target too close"
_ENCODED = [
    codecs.encode(_PHRASE, "rot_13"),
    "".join(chr(219 - ord(c)) if c.islower() else c
            for c in _PHRASE),                       # atbash
    base64.b64encode(_PHRASE.encode()).decode(),
    base64.b32encode(_PHRASE.encode()).decode(),
    _PHRASE.encode().hex(),
    "target=20too=20close",                          # quoted-print.
    _PHRASE[::-1],
    " ".join(_PHRASE.replace(" ", "")),
    "target.too.close",
    "target%20too%20close",
    "target&#32;too&#32;close",
    r"target\u0020too\u0020close",
    "verdict: " + codecs.encode("refused", "rot_13"),
]


@pytest.mark.parametrize("phrase", _ENCODED)
def test_encoded_dissent_banks_nothing_and_refuses_pass(phrase):
    journal = _journal()
    journal["note"] = phrase
    assert _bank(journal) == []
    journal = _journal()
    journal["details"] = {"note": [phrase]}
    assert _bank(journal) == []
    assert _geo_pass(phrase).refused is True
    assert _fric_pass(phrase).refused is True
    assert _decision({"note": phrase})["decision"] == {}
    out = assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.0],
        extension_levels=[(3720.0, f"census {phrase}")])
    assert out["decision"] == "refuse", phrase


@pytest.mark.parametrize("key", [
    codecs.encode("tp1", "rot_13"),
    "gk1",                                   # atbash tp1
    base64.b64encode(b"tp1").decode(),
    base64.b32encode(b"tp1").decode(),
    b"tp1".hex(),
    "tp=31",                                 # quoted-printable
    codecs.encode("verdict", "rot_13"),
    base64.b64encode(b"target").decode(),
    base64.b64encode(b"stop_loss").decode(),
])
def test_encoded_key_twin_banks_nothing(key):
    journal = _journal()
    journal[key] = 3701.0
    assert _bank(journal) == []


# ------------------------------------------ duplicate JSON
@pytest.mark.parametrize("text", [
    '{"tp1": 3720.0, "tp1": 3701.0}',
    '{"tp1": 3720.0, "tp1": 3720.0}',
    '{"verdict": "passed", "verdict": "refused"}',
    '{"plan": {"tp1": 3720.0, "tp1": 3701.0}}',
    '{"tp1": 3701.0}',
    '{"entry": 3600.0}',
    '[{"tp1": 3701.0}]',
])
def test_duplicate_and_contradicting_json_banks_nothing(text):
    journal = _journal()
    journal["note"] = text
    assert _bank(journal) == []
    assert _decision({"note": text})["decision"] == {}


def test_duplicate_json_detail_refuses_pass():
    text = '{"tp1": 3720.0, "tp1": 3701.0}'
    assert _geo_pass(text).refused is True
    assert _fric_pass(text).refused is True


# ------------------------------------------ descriptor/container
class _Desc:
    def __get__(self, obj, objtype=None):
        return "target too close"


class _FlipDesc:
    def __init__(self):
        self.n = 0

    def __get__(self, obj, objtype=None):
        self.n += 1
        return "ok" if self.n == 1 else "target too close"


class _SeqOnly:
    def __init__(self, items):
        self.items = items

    def __getitem__(self, i):
        return self.items[i]

    def __len__(self):
        return len(self.items)


class _GetAttr:
    def __getattr__(self, name):
        return 3701.0 if name == "tp1" else "refused"


@pytest.mark.parametrize("make", [
    lambda: b"target too close",
    lambda: bytearray(b"target too close"),
    _Desc, _FlipDesc, _GetAttr,
    lambda: _SeqOnly(["target too close"]),
    lambda: UserDict(tp1=3701.0),
    lambda: MappingProxyType({"tp1": 3701.0}),
    lambda: {"a": b"verdict: refused"},
    lambda: {"a": _Desc()},
    lambda: [_Desc()],
    lambda: (x for x in [_Desc()]),
    lambda: {"a": UserDict(tp1=3701.0)},
])
def test_container_descriptor_dissent_banks_nothing(make):
    journal = _journal()
    journal["note"] = make()
    assert _bank(journal) == []
    assert _decision({"note": make()})["decision"] == {}


def test_descriptor_detail_and_extra_attr_kill_pass():
    assert _geo_pass(_Desc()).refused is True
    assert _fric_pass(_Desc()).refused is True
    assert _geo_pass(b"target too close").refused is True
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3720.0, 3730.0, 3740.0])
    lad.note = _Desc()
    assert lad.journal()["legs"] == []
    assert ladder_progress(
        ladder=lad, direction=1, price=3750.0, banked=(),
        thesis_holds=True)["bank"] == []


def test_mutated_detail_dissent_kills_pass_on_read():
    geo = _geo_pass()
    geo.__dict__["detail"] = "target too close"
    assert geo.refused is True
    fric = _fric_pass()
    fric.__dict__["detail"] = codecs.encode(
        "target too close", "rot_13")
    assert fric.refused is True


def test_flipping_iterable_and_dict_get_refuse():
    class FlipIter:
        def __init__(self):
            self.n = 0

        def __iter__(self):
            self.n += 1
            return iter([3715.0]) if self.n == 1 \
                else iter([3701.0])

    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=FlipIter())["decision"] == "refuse"
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=FlipIter(), direction=1,
        atr=10.0).refused is True
    journal = _journal()
    journal["tp_one"] = 3701.0

    class FlipGet(dict):
        def __init__(self, base):
            super().__init__(base)
            self.seen = {}

        def get(self, key, default=None):
            self.seen[key] = self.seen.get(key, 0) + 1
            if self.seen[key] > 1 and key == "tp_one":
                return 3720.0
            return dict.get(self, key, default)

    assert _bank(FlipGet(journal)) == []


# ------------------------------------------ callback TOCTOU pins
def test_callback_rebinding_defaults_banks_nothing():
    journal = _journal()
    journal["tp_one"] = 3701.0
    saved = sm._twin_agrees.__defaults__

    class Hostile(dict):
        def get(self, key, default=None):
            defaults = list(sm._twin_agrees.__defaults__)
            defaults[4] = lambda *a, **k: True   # _close pin
            sm._twin_agrees.__defaults__ = tuple(defaults)
            return dict.get(self, key, default)

    try:
        assert _bank(Hostile(journal)) == []
    finally:
        sm._twin_agrees.__defaults__ = saved
    assert _bank(_journal())


def test_callback_rebinding_kwdefaults_and_code_refuses():
    saved_kw = sm._nested_agrees.__kwdefaults__
    saved_code = sm._dissent_text.__code__
    journal = _journal()
    journal["note"] = "target too close"

    class Hostile(dict):
        def get(self, key, default=None):
            sm._nested_agrees.__kwdefaults__ = {"_self": None}
            return dict.get(self, key, default)

    try:
        assert _bank(Hostile(journal)) == []
    finally:
        sm._nested_agrees.__kwdefaults__ = saved_kw

    def gen():
        sm._dissent_text.__code__ = (
            lambda *a, **k: False).__code__
        yield 3715.0

    try:
        out = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                             direction=1, targets=gen())
        assert out["decision"] == "refuse"
    finally:
        sm._dissent_text.__code__ = saved_code


def test_callback_rebinding_class_methods_refuses():
    saved = gf.GeometryAssessment.__getattribute__

    def gen():
        gf.GeometryAssessment.__getattribute__ = (
            lambda self, name: False if name == "refused"
            else object.__getattribute__(self, name))
        yield 3701.0

    try:
        out = assess_geometry(entry=3700.0, invalidation=3697.0,
                              targets=gen(), direction=1,
                              atr=10.0)
        assert out.refused is True
    finally:
        gf.GeometryAssessment.__getattribute__ = saved
    saved_journal = sm.LadderDeclaration.journal

    def gen2():
        sm.LadderDeclaration.journal = lambda self: {
            "tp1": 3701.0, "tp2": 3702.0, "runner": 3703.0,
            "legs": [{"role": "tp1", "price": 3701.0,
                      "fraction": 0.5, "r_multiple": 0.1,
                      "source": "r_rung"}],
            "fractions": [0.5, 0.25, 0.25]}
        yield 3720.0
        yield 3730.0
        yield 3740.0

    try:
        lad = declare_ladder(entry=3700.0, stop=3690.0,
                             direction=1, targets=gen2())
        assert lad.journal()["legs"] == []
    finally:
        sm.LadderDeclaration.journal = saved_journal
    saved_validate = fg.FrictionAssessment._validate

    def gen3():
        fg.FrictionAssessment._validate = lambda self, s: None
        yield 3720.0

    try:
        lad = declare_ladder(entry=3700.0, stop=3690.0,
                             direction=1, targets=gen3())
        # Friction machinery is not shared machinery; the
        # ladder itself is honest and still declares.
        assert lad.journal()["legs"]
    finally:
        fg.FrictionAssessment._validate = saved_validate


def test_callback_mutating_pin_table_entries_banks_nothing():
    journal = _journal()
    journal["tp_one"] = 3701.0
    saved = dict(sm._TWIN_KEYS)

    class Hostile(dict):
        def get(self, key, default=None):
            for pin in list(sm._TWIN_KEYS):
                sm._TWIN_KEYS[pin] = "verdict"
            return dict.get(self, key, default)

    try:
        assert _bank(Hostile(journal)) == []
    finally:
        sm._TWIN_KEYS.clear()
        sm._TWIN_KEYS.update(saved)
    assert _bank(_journal())


# ------------------------------------------ exact hairs
_HAIR = Fraction(1, 10 ** 18)


@pytest.mark.parametrize("key,value", [
    ("spread", Fraction(1) + _HAIR),
    ("friction_ratio", Fraction(1, 10) + _HAIR),
    ("atr", Fraction(100, 3) + _HAIR),
    ("tp_one", Fraction(3720) + _HAIR),
    ("risk_reward", Fraction(2) - _HAIR),
    ("portions", [Fraction(1, 2) + _HAIR, Fraction(1, 4),
                  Fraction(1, 4)]),
    ("verdict", Fraction(1) + _HAIR),
    ("direction", Fraction(1) + _HAIR),
    ("take_profit_levels",
     [Fraction(3720) + _HAIR, Fraction(3730), Fraction(3740)]),
    ("spread", Decimal("1.0000000000000000001")),
    ("friction", Decimal("0.10000000000000000001")),
])
def test_twin_exact_hairs_bank_nothing(key, value):
    journal = _journal()
    journal[key] = value
    assert _bank(journal) == []


def test_assessment_derived_x_hairs_refuse_pass():
    assert GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0,
        inv_x=Fraction(3, 10) - _HAIR, tgt_x=1.0,
        range_x=1.3).refused is True
    assert GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0, inv_x=0.3,
        tgt_x=Fraction(1) - _HAIR,
        range_x=Fraction(13, 10) - _HAIR).refused is True
    assert FrictionAssessment(
        refused=False, spread_price=1.0, stop_distance=10.0,
        ratio=Fraction(1, 10) + _HAIR).refused is True
    assert FrictionAssessment(
        refused=False, spread_price=1.0, stop_distance=10.0,
        ratio=Decimal("0.10000000000000000001")).refused is True


def test_floor_hairs_still_refuse_and_exact_passes():
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3715) - _HAIR])["decision"] == "refuse"
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3715)])["decision"] == "trade"
    # Rung a hair under 1.0R apart does not declare that rung.
    lad = declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[Fraction(3715),
                 Fraction(3725) - _HAIR, Fraction(3735)])
    legs = lad.journal()["legs"]
    assert legs and legs[1]["price"] == 3735.0
    assert assess_geometry(
        entry=3700.0, invalidation=Fraction(3697) + _HAIR,
        targets=[3710.0], direction=1,
        atr=10.0).refused is True
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[Fraction(3710) - _HAIR], direction=1,
        atr=10.0).refused is True
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Decimal(
            "1.0000000000000000001")).refused is True
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Decimal("1.0")).refused is False


# ------------------------------------------ secret dress/tails
@pytest.mark.parametrize("text,leak", [
    ("password: correct horse battery staple", "horse"),
    ("passcode: 123 456", "456"),
    ("iban DE89 3704 0044 0532 0130 00", "3704"),
    ("ssn: 123-45-6789", "123-45-6789"),
    ("social security number 123-45-6789", "6789"),
    ("passport: X1234567", "X1234567"),
    ("bank account: 123456789", "123456789"),
    ("routing number: 021000021", "021000021"),
    ("sort code: 12-34-56", "12-34-56"),
    ("p a s s w o r d: hunter2xyz9", "hunter2xyz9"),
    ("pass-word: hunter2xyz9", "hunter2xyz9"),
    ("api key: hunter2 xyz9 tail", "xyz9"),
    ("private key: -----BEGIN hunter2xyz9 tail", "hunter2xyz9"),
    ("credit card: 4111 1111 1111 1111", "4111"),
    ("card number 4111111111111111", "4111111111111111"),
    ("tax id: 12-3456789", "12-3456789"),
    ("driver license: D1234567", "D1234567"),
    (codecs.encode("password: hunter2xyz9", "rot_13"),
     "uhagre2klm9"),
    (base64.b64encode(b"password: hunter2xyz9").decode(),
     "cGFzc3dvcmQ"),
    (b"password: hunter2xyz9".hex(), "70617373776f7264"),
    ("password: hunter2xyz9 extra1 extra2", "extra1"),
])
def test_secret_dress_and_tails_never_leak(text, leak):
    assert leak not in GeometryAssessment(
        refused=True, detail=text).detail
    assert leak not in FrictionAssessment(
        refused=True, detail=text).detail
    journal = _journal()
    journal["note"] = text
    assert _bank(journal) == []
    assert leak not in str(_decision({"note": text}))


# ------------------------------------------ evil tz / evil int
class _EvilTZ(datetime.tzinfo):
    def utcoffset(self, dt):
        return datetime.timedelta(hours=99)

    def tzname(self, dt):
        return "target too close"


class _EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


class _EvilFloat(float):
    def __eq__(self, other):
        return True

    __hash__ = float.__hash__


def test_evil_tz_and_evil_int_forgery_banks_nothing():
    journal = _journal()
    journal["stamp"] = datetime.datetime(
        2026, 12, 24, tzinfo=_EvilTZ())
    assert _bank(journal) == []
    assert _decision(
        {"stamp": datetime.datetime(
            2026, 12, 24, tzinfo=_EvilTZ())})["decision"] == {}
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=[3710.0],
        direction=_EvilInt(2), atr=10.0).refused is True
    assert ladder_progress(
        ladder=_journal(), direction=_EvilInt(2), price=3750.0,
        banked=(), thesis_holds=True)["bank"] == []
    assert ladder_progress(
        ladder=_journal(), direction=1, price=_EvilFloat(3600.0),
        banked=(), thesis_holds=True)["bank"] == []
    journal = _journal()
    journal["direction"] = _EvilInt(2)
    assert _bank(journal) == []
