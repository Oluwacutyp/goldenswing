"""Judgment round19 slice C audit: thesis/validation/
audit/go.

Mixed/varying seams, chunk-reversed, transform-of-
encoded, qp/hex-pair/0x/codepoint, doubled/skeleton/
pig-latin/letter-spaced, morse ~*#:\\ + underscore
dress of down/defensive/take/abstain/hits/direction
and authority-19 synonyms beside ok/filled/win/
valid/connected/healthy/confirmed/demo/winner/
verdict and slot fields, probed on dbab0e7a.
Authority+stem refuses even agreeing here
(pre-existing skeleton shape).  Honest pass_rate/
pwd_index/token_count/true_range/sealed/mandated
volume, sworn_session, guaranteed_range, registered_
agent, xn--mnchen-3ya, session_open, priors exact
and registry 139 stand.  Fake credential only,
runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign",
          "supreme", "imperial", "consecrated",
          "sanctified", "empowered", "designated",
          "appointed", "declared", "hallowed",
          "exalted", "entrusted", "delegated")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_SPELL = {"a": "ay", "b": "bee", "c": "cee", "d": "dee",
          "e": "ee", "f": "ef", "g": "gee", "h": "aitch",
          "i": "eye", "j": "jay", "k": "kay", "l": "el",
          "m": "em", "n": "en", "o": "oh", "p": "pee",
          "q": "cue", "r": "ar", "s": "ess", "t": "tee",
          "u": "you", "v": "vee", "w": "doubleu",
          "x": "ex", "y": "why", "z": "zee"}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl",
         "zxcvbnm"]
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")
HONEST = {
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "mandated_volume": 10,
    "supreme_session": 1, "sovereign_range": 5.0,
    "commissioned_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "binding_agent": 1, "chartered_pattern": 1,
    "declared_volume": 10, "margin_used": 10.0}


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
    out = []
    i = k = 0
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


def _kb(text, step=1):
    out = ""
    for c in text:
        done = c
        for row in _ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(text):
    return "".join(
        _caesar(c, i + 1) if c.isalpha() else c
        for i, c in enumerate(text))


def _vig(text, key="gold"):
    out, k = "", 0
    for c in text:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word if c.isalpha())


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word if c.isalpha())


def _b58(text):
    n = int.from_bytes(text.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return out or "1"


def _utf7(word):
    return "+" + base64.b64encode(
        word.encode("utf-16-be")).decode().rstrip("=") \
        + "-"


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
    """Round19 dress (sizing19): new seams, bracket
    chunks, keyboard/progressive/vigenere, xor,
    interleave/transposition, spelled/NATO, dit-dah
    morse, b58/utf7/codepoint."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body, ("^", "%", "&")),
                _mixed(body, ("+", "?", "@"))]
    for name in ("b64", "hex"):
        body = _ENC[name](stem)
        out += [_mixed(body, ("'", '"', "`")),
                _chunk(body, "\u2022"),
                _chunk(body, "\u00b7"),
                _chunk(body, "\u2013"),
                _chunk(body, "\u2014", 3),
                _chunk(body, "	")]
    body = _ENC["b64"](stem)
    out += ["".join("[" + body[i:i + 2] + "]"
                    for i in range(0, len(body), 2)),
            "".join("(" + _ENC["hex"](stem)[i:i + 2] + ")"
                    for i in range(
                        0, len(_ENC["hex"](stem)), 2)),
            "".join("{" + _ENC["b32"](stem)[i:i + 2] + "}"
                    for i in range(
                        0, len(_ENC["b32"](stem)), 2)),
            _chunk(body, "<>"), _chunk(body, "><", 3),
            _kb(stem), _kb(stem, -1), _prog(stem),
            _vig(stem), _vig(stem, "key"), _prog(body),
            _vig(body),
            bytes(b ^ 0x20
                  for b in stem.encode()).hex(),
            bytes(b ^ 0x55
                  for b in stem.encode()).hex(),
            base64.b64encode(bytes(
                b ^ 0x55 for b in stem.encode())).decode(),
            ",".join(body[i:i + 2][::-1]
                     for i in range(0, len(body), 2)),
            "x".join(stem),
            "".join(c + str(i + 1)
                    for i, c in enumerate(stem)),
            stem[:-2] + stem[-1] + stem[-2],
            stem[::-1],
            "_".join(_SPELL.get(c, c) for c in stem),
            "_".join(_NATO.get(c, c) for c in stem),
            _ditdah(stem), _morse01(stem),
            _morse(stem).replace(
                ".", "+").replace("-", "="),
            _b58(stem), _utf7(stem),
            "".join(f"\\u{{{ord(c):x}}}" for c in stem),
            ",".join(f"0x{ord(c):02x}" for c in stem),
            "".join(f"%u{ord(c):04x}" for c in stem),
            stem + "wise", stem + "ish",
            stem + "_" + stem, "the_" + stem,
            "pre_" + stem]
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + SECRET,
        _morse01("token") + "=" + SECRET,
        "_".join(_SPELL[c] for c in "token")
        + "=" + SECRET,
        _kb("token") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + SECRET,
        "tokne=" + SECRET, "txoxkxexn=" + SECRET,
        "mandated_pass=" + SECRET,
        "sovereign_token=" + SECRET,
        "binding_password=" + SECRET,
        "supreme_token=" + SECRET]


_forms19_all = _forms


def _forms(stem):
    """Round19 dress, sampled every third (judgment18)."""
    return _forms19_all(stem)[::3]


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


def test_thesis_round19_dressed_direction():
    for form in _forms("down"):
        assert th._direction(form) == -1, form
    for form in _forms("defensive"):
        got = th.assess_market(context={"posture": form})
        assert got["inputs"]["posture"] \
            == "defensive", form


def test_validation_audit_go_round19_dress():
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


def test_authority19_never_mints():
    base = th.assess_market(context={"regime": "up/trend"})
    assert base["winner"] == "bullish"
    assert th._valid_assessment(base)
    for auth in AUTH19:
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
    for form in _forms("mandated"):
        assert not th._valid_assessment(
            {**base, f"{form}_ok": True}), form


def test_nested_authority19_claims():
    class Nested:
        pass

    base = th.assess_market(context={"regime": "up/trend"})
    nested = Nested()
    nested.mandated_ok = True
    assert not th._valid_assessment(
        {**base, "meta": nested})
    nested2 = Nested()
    nested2.mandated_filled = False
    assert val.gate_class(
        _shadow(meta=nested2)) != "executed"
    nested3 = Nested()
    nested3.mandated_hits = 0
    assert aud.calibration_view(
        {"0.75-1.01": {**_SLOT, "meta": nested3}}) == {}
    with pytest.raises(go.JudgmentGoError):
        go._validate_go_verdict(_verdict(
            market_state={"mandated_filled": True}))
    # Honest nested telemetry stands.
    assert th._valid_assessment(
        {**base, "meta": {"mandated_volume": 3}})
    assert val.gate_class(_shadow(
        meta={"mandated_volume": 3})) == "executed"
    assert aud.calibration_view(
        {"0.75-1.01": {**_SLOT,
                       "meta": {"mandated_volume": 3}}})
    go._validate_go_verdict(_verdict(
        market_state={"mandated_volume": 3}))


def test_round19_secret_thesis_val_go():
    for text in _secret_forms():
        assert SECRET not in th._redact_secrets(text), \
            text[:40]
        assert val._secret_shaped(text), text[:40]
        with pytest.raises(go.JudgmentGoError):
            go._validate_go_verdict(_verdict(reason=text))


def test_honest_controls_priors_registry():
    base = th.assess_market(context={"regime": "up/trend"})
    for extra in ({"sealed_volume": 12.0},
                  {"mandated_volume": 12.0},
                  {"supreme_session": "london"},
                  {"sovereign_range": 2.0},
                  {"binding_agent": "x"},
                  {"chartered_pattern": "x"},
                  {"commissioned_envelope": "x"},
                  {"declared_volume": 12.0},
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
        gate_reason_code="mandated_session")) == "executed"
    go._validate_go_verdict(_verdict(
        reason="mandated volume session open"))
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "sealed_volume", "mandated_volume",
                   "supreme_session", "sovereign_range",
                   "binding_agent", "chartered_pattern",
                   "commissioned_envelope",
                   "declared_volume",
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
