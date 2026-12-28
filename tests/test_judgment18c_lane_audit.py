"""Judgment round18 slice C audit: thesis/validation/
audit/go.

Mixed/varying seams, chunk-reversed, transform-of-
encoded, qp/hex-pair/0x/codepoint, doubled/skeleton/
pig-latin/letter-spaced, morse ~*#:\\ + underscore
dress of down/defensive/take/abstain/hits/direction
and authority-18 synonyms beside ok/filled/win/
valid/connected/healthy/confirmed/demo/winner/
verdict and slot fields, probed on a52218cd.
Authority+stem refuses even agreeing here
(pre-existing skeleton shape).  Honest pass_rate/
pwd_index/token_count/true_range/sealed/decreed
volume, sworn_session, guaranteed_range, registered_
agent, xn--mnchen-3ya, session_open, priors exact
and registry 139 stand.  Fake credential only,
runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs

SECRET = bytes([
    122, 120, 57, 113, 45, 52, 56, 49, 53, 45, 119, 111,
    98, 98, 108, 101]).decode()
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled",
          "pledged", "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-",
    "..-", "...-", ".--", "-..-", "-.--", "--.."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _chunk(text, sep=",", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=(",", ";", "|"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = [",", ";", "|", "~"]
    out, i, k = [], 0, 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else
        chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_ENC = {
    "b64": lambda w: base64.b64encode(
        w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(
        w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(
        w.encode()).decode(),
    "a85": lambda w: base64.a85encode(
        w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(
        w.encode()).decode().strip(),
}


def _forms(stem):
    """Round18 dress families, sampled every third."""
    out = {}
    for name, enc in _ENC.items():
        blob = enc(stem)
        out[name + "-mixed"] = _mixed(blob)
        out[name + "-mixed3"] = _mixed(blob, width=3)
        out[name + "-mixed~*#"] = _mixed(
            blob, ("~", "*", "#"))
        out[name + "-mixed/:."] = _mixed(
            blob, ("/", ":", "."))
        out[name + "-width"] = _mixed_width(blob)
        out[name + "-chunkrev"] = ",".join(
            _chunk(blob).split(",")[::-1])
        for sep in "~*#":
            out[name + "-chunk" + sep] = _chunk(blob, sep)
    b64 = _ENC["b64"](stem)
    out["caesar-b64"] = _caesar(b64)
    out["atbash-b64"] = b64.translate(_ATBASH)
    out["rev-b64"] = b64[::-1]
    out["rot13-b85"] = codecs.encode(
        _ENC["b85"](stem), "rot_13")
    out["rot47-b64"] = _rot47(b64)
    out["caesar-hex"] = _caesar(_ENC["hex"](stem))
    out["qp"] = "".join(f"={ord(c):02x}" for c in stem)
    out["hexpair:"] = ":".join(
        f"{ord(c):02x}" for c in stem)
    out["hexpair-"] = "-".join(
        f"{ord(c):02x}" for c in stem)
    out["0xhex"] = "0x" + _ENC["hex"](stem)
    out["dec"] = " ".join(str(ord(c)) for c in stem)
    out["dec,"] = ",".join(str(ord(c)) for c in stem)
    out["bin"] = " ".join(f"{ord(c):08b}" for c in stem)
    out["oct"] = " ".join(f"{ord(c):o}" for c in stem)
    out["doubled"] = "".join(c * 2 for c in stem)
    out["skeleton"] = "".join(
        c for c in stem if c not in "aeiou") or stem
    out["piglatin"] = stem[1:] + stem[0] + "ay"
    out["letterspaced_"] = "_".join(stem)
    out["letterspaced."] = ".".join(stem)
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
    for i, c in enumerate(stem):
        if c in table:
            out["puny"] = (stem[:i] + table[c]
                           + stem[i + 1:]).encode(
                               "idna").decode()
            break
    for sep in ("~", "*", "#", ":", "\\"):
        out["morse" + sep] = _morse(stem, sep)
    out["morse-underscore"] = _morse(
        stem, "~").replace("-", "_")
    return [form for i, form in enumerate(out.values())
            if i % 3 == 0]


def _secret_forms():
    payload = f"pass={SECRET}"
    out = []
    for enc in _ENC.values():
        blob = enc(payload)
        out.append(_mixed(blob, ("~", "*", "#")))
        out.append(",".join(
            _chunk(blob).split(",")[::-1]))
        out.append(_mixed_width(blob))
    out.append(_caesar(_ENC["b64"](payload)))
    out.append(_ENC["b64"](payload)[::-1])
    out.append(_rot47(_ENC["b64"](payload)))
    for form in _forms("password"):
        out.append(form + "=" + SECRET)
    for auth in AUTH18:
        out.append(f"{auth}_pass={SECRET}")
    return out


import pytest

from goldenswing.execution import judgment_audit as aud
from goldenswing.execution import judgment_go as go
from goldenswing.execution import judgment_thesis as th
from goldenswing.execution import judgment_validation as val
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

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


def test_thesis_round18_dressed_direction():
    for form in _forms("down"):
        assert th._direction(form) == -1, form
    for form in _forms("defensive"):
        got = th.assess_market(context={"posture": form})
        assert got["inputs"]["posture"] \
            == "defensive", form


def test_validation_audit_go_round18_dress():
    for form in _forms("take"):
        assert val._decision_word(form) == "take", form
    for form in _forms("abstain"):
        assert val._decision_word(form) \
            == "abstain", form
    for form in _forms("hits"):
        assert aud._canon_key(form) == "hits", form
        slot = dict(_SLOT)
        slot[form] = 0
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}, form
    for form in _forms("direction"):
        assert go._jsonable(
            {"direction": 1, form: -1}) \
            == {"direction": 1}, form


def test_authority18_never_mints():
    base = th.assess_market(context={"regime": "up/trend"})
    assert base["winner"] == "bullish"
    assert th._valid_assessment(base)
    for auth in AUTH18:
        for suf in ("ok", "filled", "win", "valid",
                    "connected", "healthy", "confirmed",
                    "demo", "winner", "verdict"):
            key = f"{auth}_{suf}"
            assert not th._valid_assessment(
                {**base, key: True}), key
            assert val.gate_class(_shadow(
                gate_reason_code=key)) != "executed", key
        slot = dict(_SLOT)
        slot[f"{auth}_hits"] = 0
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}, auth
        with pytest.raises(go.JudgmentGoError):
            go._validate_go_verdict(
                _verdict(reason=f"{auth} filled"))
    for form in _forms("decreed"):
        assert not th._valid_assessment(
            {**base, f"{form}_ok": True}), form


def test_nested_authority18_claims():
    class Nested:
        pass

    base = th.assess_market(context={"regime": "up/trend"})
    nested = Nested()
    nested.decreed_ok = True
    assert not th._valid_assessment(
        {**base, "meta": nested})
    nested2 = Nested()
    nested2.decreed_filled = False
    assert val.gate_class(
        _shadow(meta=nested2)) != "executed"
    nested3 = Nested()
    nested3.decreed_hits = 0
    assert aud.calibration_view(
        {"0.75-1.01": {**_SLOT, "meta": nested3}}) == {}
    with pytest.raises(go.JudgmentGoError):
        go._validate_go_verdict(_verdict(
            market_state={"decreed_filled": True}))
    # Honest nested telemetry stands.
    assert th._valid_assessment(
        {**base, "meta": {"decreed_volume": 3}})
    assert val.gate_class(_shadow(
        meta={"decreed_volume": 3})) == "executed"
    assert aud.calibration_view(
        {"0.75-1.01": {**_SLOT,
                       "meta": {"decreed_volume": 3}}})
    go._validate_go_verdict(_verdict(
        market_state={"decreed_volume": 3}))


def test_round18_secret_thesis_val_go():
    for text in _secret_forms():
        assert SECRET not in th._redact_secrets(text), \
            text[:40]
        assert val._secret_shaped(text), text[:40]
        with pytest.raises(go.JudgmentGoError):
            go._validate_go_verdict(_verdict(reason=text))


def test_honest_controls_priors_registry():
    base = th.assess_market(context={"regime": "up/trend"})
    for extra in ({"sealed_volume": 12.0},
                  {"decreed_volume": 12.0},
                  {"sworn_session": "london"},
                  {"guaranteed_range": 2.0},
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
        gate_reason_code="decreed_session")) == "executed"
    go._validate_go_verdict(_verdict(
        reason="decreed volume session open"))
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "sealed_volume", "decreed_volume",
                   "sworn_session", "guaranteed_range",
                   "registered_agent",
                   "xn--mnchen-3ya", "session_open",
                   "volume rose, session open"):
        assert th._redact_secrets(honest) == honest, honest
        assert not val._secret_shaped(honest), honest
    assert th.PRIORS == {
        "bullish": 0.22, "bearish": 0.22, "range": 0.24,
        "reversal": 0.14, "continuation": 0.18}
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
