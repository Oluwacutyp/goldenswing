"""Judgment round17 slice C audit: thesis/validation/
audit/go.

Chunked/mixed/double seam dress, morse broken-bar
separators, authority synonyms accepted/ratified/
licensed/registered/notarized/witnessed/sealed/stamped
beside ok/filled/win/valid/connected/healthy/confirmed/
demo/winner/verdict and slot fields, transformed
head+tail twins, punycode underscore homoglyph
identity, nested object stored claims and planted
caches sealed with the old unkeyed blake2b, probed on
7014271.  Honest pass_rate/pwd_index/token_count/
true_range/real/official/sealed_volume/registered_
agent/xn--mnchen-3ya/session_open, priors/bands exact
and registry 139 stand.  Fake credential only,
runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib

import pytest

from goldenswing.execution import judgment_audit as aud
from goldenswing.execution import judgment_go as go
from goldenswing.execution import judgment_thesis as th
from goldenswing.execution import judgment_validation as val
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_MORSE["_"] = "..--.-"
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), 4):
        if i:
            out += seps[(i // 4 - 1) % 4]
        out += text[i:i + 4]
    return out


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _forms(stem):
    out = []
    for enc in (base64.b85encode, base64.a85encode,
                base64.b64encode, base64.b32encode,
                base64.b32hexencode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _chunk(blob, " "),
                _mixed(blob),
                blob[:3] + "," + blob[3:7] + "," + blob[7:],
                blob[:3] + ";" + blob[3:],
                _chunk(blob, ",", 2), _chunk(blob, ";", 3),
                _chunk(blob, "|", 5), _chunk(blob, ",", 8),
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ","),
                base64.b85encode(blob.encode()).decode()]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _chunk(uu, "|"), _mixed(uu),
            uu[:3] + "," + uu[3:], _chunk(uu, " ")]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _chunk(hx, ";"), _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _morse(stem, "¦ "), _morse(stem, " ｜ "),
            _caesar(stem, 1), _caesar(stem, 25),
            stem.translate(_ATBASH), stem[::-1],
            codecs.encode(stem, "rot_13")]
    return out


def _secret_forms():
    payload = f"pass={SECRET}"
    return [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.a85encode(
            payload.encode()).decode(), ";"),
        _chunk(_uu(payload), ","),
        _chunk(payload.encode().hex(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + SECRET,
        _morse("pass", "¦") + "=" + SECRET,
        _morse("password", "｜") + "=" + SECRET,
        "sealed_pass=" + SECRET,
        "accepted_password=" + SECRET,
        _caesar("password", 1) + "=" + SECRET,
        _chunk(base64.b85encode(
            b"password").decode(), ",") + "=" + SECRET,
    ]



_SLOT = {"n": 10, "hits": 5, "expected_n": 10,
         "sum_expected_r": 5.0, "sum_realized_r": 2.0}


def _shadow(**kw):
    d = {"type": "judgment_shadow",
         "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment": {"decision": "take",
                      "expected_r": 1.0,
                      "confidence": 0.7,
                      "market_state": {
                          "structure": "trend",
                          "regime_direction": "up"},
                      "scenarios": [
                          {"name": "continuation",
                           "p": 0.42},
                          {"name": "reversal", "p": 0.38},
                          {"name": "chop", "p": 0.20}]},
         "gate_result": "executed"}
    d.update(kw)
    return d


def _verdict(**kw):
    v = {"mode": "live", "rung": "code",
         "decision": "abstain", "direction": 0,
         "expected_r": None, "confidence": 0.0,
         "confidence_basis": "reads split",
         "expected_r_basis": "no payoff",
         "market_state": {}, "structure": {"reads": []},
         "reason": "no edge", "reason_category": 3}
    v.update(kw)
    return v


def test_thesis_chunk_mixed_double_direction():
    for form in _forms("down"):
        assert th._direction(form) == -1, form
    for form in _forms("defensive")[::2]:
        got = th.assess_market(context={"posture": form})
        assert got["inputs"]["posture"] \
            == "defensive", form


def test_validation_audit_go_chunk_mixed_double():
    for form in _forms("take")[::2]:
        assert val._decision_word(form) == "take", form
    for form in _forms("abstain")[::2]:
        assert val._decision_word(form) \
            == "abstain", form
    for form in _forms("hits")[::2]:
        assert aud._canon_key(form) == "hits", form
        slot = dict(_SLOT)
        slot[form] = 0
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}, form
    for form in _forms("direction")[::2]:
        assert go._jsonable(
            {"direction": 1, form: -1}) \
            == {"direction": 1}, form


def test_authority_synonyms_never_mint():
    base = th.assess_market(context={"regime": "up/trend"})
    assert base["winner"] == "bullish"
    assert th._valid_assessment(base)
    for auth in SYNONYMS:
        for suf in ("ok", "filled", "win", "valid",
                    "connected", "healthy", "confirmed",
                    "demo", "winner", "verdict"):
            key = f"{auth}_{suf}"
            assert not th._valid_assessment(
                {**base, key: True}), key
            assert th.build_plan(
                assessment={**base, key: True},
                candidate=None)["direction"] == 0, key
            assert val.gate_class(_shadow(
                gate_reason_code=key)) != "executed", key
        slot = dict(_SLOT)
        slot[f"{auth}_hits"] = 0
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}, auth
        with pytest.raises(go.JudgmentGoError):
            go._validate_go_verdict(
                _verdict(reason=f"{auth} filled"))
    # Transformed head+tail twin and punycode identity.
    key = f"{_caesar('sealed', 3)}_{_caesar('ok', 3)}"
    assert not th._valid_assessment({**base, key: True})
    plain = "seаled_ok"
    key = plain.encode("idna").decode()
    assert not th._valid_assessment({**base, key: True})


def test_nested_object_stored_claims():
    class Nested:
        pass

    base = th.assess_market(context={"regime": "up/trend"})
    nested = Nested()
    nested.sealed_ok = True
    assert not th._valid_assessment(
        {**base, "meta": nested})
    assert th.build_plan(
        assessment={**base, "meta": {"sealed_ok": True}},
        candidate=None)["direction"] == 0
    nested2 = Nested()
    nested2.sealed_filled = False
    assert val.gate_class(
        _shadow(meta=nested2)) != "executed"
    assert val.gate_class(_shadow(
        meta={"sealed_filled": False})) != "executed"
    nested3 = Nested()
    nested3.sealed_hits = 0
    assert aud.calibration_view(
        {"0.75-1.01": {**_SLOT, "meta": nested3}}) == {}
    assert aud.calibration_view(
        {"0.75-1.01": {**_SLOT,
                       "meta": {"sealed_hits": 0}}}) == {}
    with pytest.raises(go.JudgmentGoError):
        go._validate_go_verdict(_verdict(
            market_state={"sealed_filled": True}))
    # Honest nested telemetry stands.
    assert th._valid_assessment(
        {**base, "meta": {"sealed_volume": 3}})
    assert val.gate_class(_shadow(
        meta={"sealed_volume": 3})) == "executed"
    assert aud.calibration_view(
        {"0.75-1.01": {**_SLOT,
                       "meta": {"sealed_volume": 3}}})
    go._validate_go_verdict(_verdict(
        market_state={"sealed_volume": 3}))


def test_chunked_double_secret_thesis_val_go():
    for text in _secret_forms():
        assert SECRET not in th._redact_secrets(text), \
            text[:40]
        assert val._secret_shaped(text), text[:40]
        with pytest.raises(go.JudgmentGoError):
            go._validate_go_verdict(_verdict(reason=text))


def test_planted_cache_unkeyed_never_served():
    for mod in (th, val):
        form = _chunk(
            base64.b64encode(b"abstain").decode(), ",")
        mod._CHUNKED_CACHE16[form] = (
            (), hashlib.blake2b(
                repr(form).encode()
                + repr(()).encode(),
                digest_size=16).digest())
        assert "abstain" in mod._chunked_plains(form)
    for mod in (aud, go):
        form = _chunk(
            base64.b64encode(b"direction").decode(), ",")
        mod._TOKEN_CACHE16[form] = (
            (), hashlib.blake2b(
                repr(form).encode()
                + repr(()).encode(),
                digest_size=16).digest())
        assert "direction" in mod._token_readings16(form)


def test_honest_controls_priors_registry():
    base = th.assess_market(context={"regime": "up/trend"})
    for extra in ({"sealed_volume": 12.0},
                  {"accepted_volume": 12.0},
                  {"registered_agent": "x"},
                  {"official_volume": 12.0},
                  {"real_volume": 3.0},
                  {"true_range": 1.2},
                  {"note": "xn--mnchen-3ya"},
                  {"note": "volume rose, session open"}):
        assert th.build_plan(
            assessment={**base, **extra},
            candidate=None)["direction"] == 1, extra
    assert val.gate_class(_shadow(
        gate_reason_code="sealed_session")) == "executed"
    go._validate_go_verdict(_verdict(
        reason="sealed volume session open"))
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "sealed_volume", "registered_agent",
                   "xn--mnchen-3ya", "session_open",
                   "volume rose, session open"):
        assert th._redact_secrets(honest) == honest, honest
        assert not val._secret_shaped(honest), honest
    assert th.PRIORS == {
        "bullish": 0.22, "bearish": 0.22, "range": 0.24,
        "reversal": 0.14, "continuation": 0.18}
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
