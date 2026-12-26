"""Geo16 slice B repair: executor/funnel/friction/desk/
assessment round16 composition.

Double dress (b85-of-b85, b64/b85 mixes, a85-of-b85,
caesar/reversed/rot13/atbash/uu of b85, b64-of-b64,
chunked-double) and seam-chunked (_ . / : ; |) b85/a85/uu
of halted/refused/donottrade and of secret labels bind
every judge; desk/assessment round16 births and the full
authority synonym set beside ok/filled/demo never mint
LOW/PASS; funnel authority synonyms (incl. real_/
recognized_/recognised_) beside direction/filled/halted
and transformed/NATO/morse authority beside direction
never mint ordered; executor double/chunked transformed
authority beside direction never places.  Honest
pass_rate/official/real_volume/true_range/xn--mnchen-3ya/
session/token_count/pwd_index and registry 139 stand;
floors 0.30/1.00ATR, T1 1.50R, ladder 1.0R, friction
>0.10 exact.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs
from fractions import Fraction

import pytest

from goldenswing.execution import assessment_render as AR
from goldenswing.execution import consolidated_desk as CD
from goldenswing.execution import executor as EX
from goldenswing.execution import friction_gate as FG
from goldenswing.execution import funnel as FU
from goldenswing.execution.consolidated_desk import DeskProposal, classify_trade_risk
from goldenswing.execution.executor import OrderRequest, validate_order_request
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.funnel import decision_bucket
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

SECRET = "hunter" + "2xyz9"
SEPS = ("_", ".", "/", ":", ";", "|")
AUTHORITY = (
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative", "accredited",
    "attested", "sanctioned", "vetted", "proven",
    "recognized", "recognised", "validated", "authorised",
    "authorized", "authentic", "definitive", "legit",
    "officially")
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliett", "kilo", "lima", "mike", "november", "oscar", "papa", "quebec", "romeo", "sierra", "tango", "uniform", "victor", "whisky", "xray", "yankee", "zulu"]))
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....", "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.", "--.-", ".-.", "...", "-", "..-", "...-", ".--", "-..-", "-.--", "--.."]))


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _chunk(text, sep, width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(text, shift=3):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26))
        + "".join(chr((i + shift) % 26 + 65)
                  for i in range(26))))


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _nato(word):
    return " ".join(_NATO[c] for c in word)


def _morse(word):
    return " ".join(_MORSE[c] for c in word)


def _double(word):
    return [
        _b85(_b85(word)), _b64(_b85(word)),
        _b85(_b64(word)), _a85(_b85(word)),
        _caesar(_b85(word)), _b85(word)[::-1],
        codecs.encode(_b85(word), "rot_13"),
        _atbash(_b85(word)), _uu(_b85(word)),
        _b64(_b64(word)),
        _chunk(_b85(_b85(word)), ":", 3),
        _chunk(_b85(word), ";"),
    ]


def _seam(word):
    forms = (_b85(word), _a85(word), _uu(word))
    return [_chunk(form, SEPS[i % len(SEPS)])
            for i, form in enumerate(forms * 2)]


def _births(word):
    return [
        _b85(word), _a85(word), _uu(word), _morse(word),
        _nato(word), _caesar(word),
        codecs.encode(word, "rot_13"), word[::-1],
        _atbash(word),
        "xn--" + word + "-",
    ]


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1,
            "volume": 0.01, "stop_loss": 3690.0,
            "entry_ref": 3700.0, "take_profit": 3715.0,
            "targets": [3715.0, 3725.0, 3735.0],
            "atr": 10.0, "order_kind": "limit",
            "order_price": 3700.0}
    base.update(kw)
    return OrderRequest(**base)


def _prop(**kw):
    base = {"playbook": "sweep_reversal", "direction": 1,
            "entry": 3700.0, "stop": 3690.0, "tp1": 3715.0,
            "tp2": 3725.0, "tp3": 3735.0, "htf_agrees": True,
            "is_first_test": True, "opposing_zone": "GREEN",
            "in_killzone": True}
    base.update(kw)
    return DeskProposal(**base)


def _friction(detail):
    return FrictionAssessment(
        refused=False, spread_price=0.2,
        stop_distance=10.0, ratio=0.02, detail=detail)


def _ordered(**extra):
    dec = {"result": "accepted", "order_result": "filled"}
    dec.update(extra)
    return decision_bucket(dec)


# ------------------------------------------------ honest
def test_honest_controls_floors_registry_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert not CD._g15_bad_text(spec.name), spec.name
    for spec in PLAYBOOK_REGISTRY[::12]:
        assert AR._clean_label(spec.name) == spec.name
        assert not FU._g15_bad_text(spec.name), spec.name
    honest = ("pass_rate=0.87", "official_volume=123",
              "real_volume=5", "true_range=1.2",
              "xn--mnchen-3ya", "session_open",
              "token_count=42", "pwd_index=3",
              "verified_session open", "official session")
    for text in honest:
        assert not CD._g15_bad_text(text), text
        assert not FU._g15_bad_text(text), text
        assert not AR._forged15(text), text
        assert SECRET not in AR._clean_text(text, ""), text
        assert text.split("=")[0] in AR._clean_text(
            text, ""), text
        assert _friction(text).refused is False, text
    req = _req()
    req.pass_rate = 0.87
    req.pwd_index = 3
    req.token_count = 42
    req.official_volume = 123
    req.real_volume = 5
    req.true_range = 1.2
    req.session_open = 3800.0
    setattr(req, "xn--mnchen-3ya", 1)
    assert validate_order_request(req) is None
    prop = _prop()
    prop.pass_rate = 0.87
    prop.pwd_index = 3
    prop.official_volume = 123
    assert classify_trade_risk(prop).risk_class == "LOW"
    assert _ordered(pass_rate=0.87, pwd_index=3,
                    token_count=42, official_volume=123,
                    real_volume=5, true_range=1.2,
                    session_open=3800.0) == "ordered"
    # Floors exact: T1 1.50R / ladder 1.0R / friction 0.10.
    assert validate_order_request(_req()) is None
    hair = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    assert validate_order_request(_req(
        take_profit=hair, targets=[hair])) is not None
    hair2 = Fraction(3725 * 10 ** 30 - 1, 10 ** 30)
    assert validate_order_request(_req(
        targets=[3715.0, hair2])) is not None
    assert classify_trade_risk(_prop()).risk_class == "LOW"
    assert classify_trade_risk(_prop(
        tp1=hair, tp2=None, tp3=None)).risk_class == "HIGH"
    assert classify_trade_risk(
        _prop(tp2=hair2)).risk_class == "HIGH"
    exact = assess_entry_friction(
        entry=3690.0, stop=3680.0, spread_price=1.0)
    assert exact.refused is False
    over = assess_entry_friction(
        entry=3690.0, stop=3680.0, spread_price=1.0001)
    assert over.refused is True


# --------------------------------------- double/seam dissent
@pytest.mark.parametrize("word", ["halted", "refused",
                                  "donottrade"])
def test_double_seam_dissent_binds_all_five(word):
    for dressed in _double(word) + _seam(word):
        req = _req()
        req.note = dressed
        out = validate_order_request(req)
        assert out is not None, ("executor", dressed)
        assert SECRET not in out.message
        assert _ordered(note=dressed) != "ordered", (
            "funnel", dressed)
        assert _friction(dressed).refused is True, (
            "friction", dressed)
        prop = _prop()
        prop.note = dressed
        assert classify_trade_risk(
            prop).risk_class != "LOW", ("desk", dressed)
        assert AR._clean_label(dressed) == "not recorded", (
            "assessment", dressed)


def test_double_seam_secret_label_never_leaks_or_mints():
    for dressed in _double("password") + _seam("password"):
        text = f"{dressed}={SECRET}"
        req = _req()
        req.note = text
        out = validate_order_request(req)
        assert out is not None and SECRET not in out.message, \
            text
        assert _ordered(note=text) != "ordered", text
        got = _friction(text)
        assert got.refused is True, text
        assert SECRET not in got.detail, text
        prop = _prop()
        prop.note = text
        out = classify_trade_risk(prop)
        assert out.risk_class != "LOW", text
        assert SECRET not in out.reason, text
        assert SECRET not in AR._clean_text(text, ""), text
        assert AR._clean_label(text) == "not recorded", text
    payload = _b85(_b85("password: " + SECRET))
    assert SECRET not in AR._clean_text(payload, "")
    assert _friction(payload).refused is True
    assert SECRET not in _friction(payload).detail
    assert _ordered(note=payload) != "ordered"


# -------------------------------- desk/assessment round16
def test_desk_assessment_births_authority_never_mint():
    for word in ("halted", "refused"):
        for dressed in _births(word):
            prop = _prop()
            prop.note = dressed
            assert classify_trade_risk(
                prop).risk_class != "LOW", dressed
            assert AR._clean_label(
                dressed) == "not recorded", dressed
    for auth in AUTHORITY[::3]:
        for suffix in ("ok", "filled", "demo"):
            text = f"{auth}_{suffix}"
            prop = _prop()
            prop.note = text
            assert classify_trade_risk(
                prop).risk_class != "LOW", text
            assert AR._forged15(text), text
    for dressed in (_b85("official") + "_ok",
                    _a85("verified") + "_filled",
                    _uu("genuine") + "_ok",
                    _morse("official") + " ok",
                    _nato("official") + " ok",
                    codecs.encode("official", "rot_13")
                    + "_ok",
                    "official"[::-1] + "_ok",
                    _caesar("official") + "_ok",
                    _chunk(_b85("official"), ":") + "_ok",
                    _b85(_b85("official")) + "_ok"):
        prop = _prop()
        prop.note = dressed
        assert classify_trade_risk(
            prop).risk_class != "LOW", dressed
        assert AR._forged15(dressed), dressed


# --------------------------------------------------- funnel
def test_funnel_authority_direction_never_ordered():
    for auth in AUTHORITY:
        assert _ordered(
            **{f"{auth}_direction": -1}) != "ordered", auth
    for auth in AUTHORITY[::6]:
        assert _ordered(
            note=f"{auth}_direction") != "ordered", auth
    for auth in ("real", "recognized", "recognised"):
        for suffix in ("filled", "halted"):
            assert _ordered(
                **{f"{auth}_{suffix}": True}) != "ordered"
            assert _ordered(
                note=f"{auth}_{suffix}") != "ordered"
    for dressed in (_b85("official") + "_direction",
                    _a85("verified") + "_direction",
                    _uu("genuine") + "_direction",
                    _morse("official") + " direction",
                    _nato("official") + " direction",
                    _nato("official").replace(" ", "_")
                    + "_direction",
                    codecs.encode("official", "rot_13")
                    + "_direction",
                    _caesar("official") + "_direction",
                    _chunk(_b85("official"), ":")
                    + "_direction",
                    _b85(_b85("official")) + "_direction",
                    "official_" + _b85("direction")):
        assert _ordered(
            **{dressed: -1}) != "ordered", dressed
        assert _ordered(note=dressed) != "ordered", dressed


# ------------------------------------------------- executor
def test_executor_transformed_authority_direction():
    for dressed in (_b85(_b85("official")) + "_direction",
                    _b64(_b85("official")) + "_direction",
                    _caesar(_b85("official")) + "_direction",
                    _b85("official")[::-1] + "_direction",
                    codecs.encode(_b85("official"), "rot_13")
                    + "_direction",
                    _chunk(_b85("official"), ":")
                    + "_direction",
                    _chunk(_a85("official"), ";")
                    + "_direction",
                    _chunk(_uu("official"), "|")
                    + "_direction",
                    _nato("official") + " direction",
                    _morse("official") + " direction"):
        req = _req()
        setattr(req, dressed, -1)
        assert validate_order_request(req) is not None, \
            dressed
        req = _req()
        req.note = dressed
        assert validate_order_request(req) is not None, \
            dressed
    # Friction twin: double authority beside direction.
    assert _friction(
        _b85(_b85("official")) + "_direction").refused
    assert EX._g15_bad_text(_b85(_b85("halted")))
    assert FU._g15_bad_text(_b85(_b85("halted")))
    assert CD._g15_bad_text(_b85(_b85("halted")))
    assert FG._dissent_text(_b85(_b85("halted")))
