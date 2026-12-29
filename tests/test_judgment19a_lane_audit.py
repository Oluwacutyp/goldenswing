"""Judgment round19 slice A audit: core + brain.

Round18 closed mixed seams and authority-18
synonyms.  Round19 probed on dbab0e7a: new seams
(^%& +?@), bracket chunks, keyboard/progressive/
vigenere, xor, piece-reversed, interleave/
transposition, spelled/NATO, dit-dah morse,
b58/utf7/codepoint dress and morse
~*#:\\ + underscore dress of confluence/abstain/
down/take, dressed authority-19 beside direction/
side/decision, and secret label dress.  Honest
pass_rate/pwd_index/token_count/true_range/real/
official/sealed/mandated volume, sworn_session,
guaranteed_range, registered_agent, xn--mnchen-3ya,
session_open, comma prose, agreeing authority twin
(stands, never mints) and registry 139 stand.
Fake credential only, runtime-assembled.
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


import json

from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_brain as B
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]


def _verdict(reads, cand=None, **kw):
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw),
        dict(CAND) if cand is None else cand)
    json.dumps(verdict, allow_nan=False)
    return verdict


def test_round19_dressed_confluence_never_mints():
    for form in _forms("confluence"):
        assert "confluence" in J._dress_canons(form), form
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   (form, -1, "d")])
        assert verdict["decision"] == "abstain", form
    verdict = _verdict(
        [("displacement", 1, "x"),
         (_forms("confluence")[0], 1, "y")])
    assert verdict["decision"] == "abstain"


def test_authority19_beside_judgment_stems():
    for auth in AUTH19:
        for stem, value in (("direction", -1),
                            ("side", "short"),
                            ("decision", "abstain")):
            cand = dict(CAND)
            cand[f"{auth}_{stem}"] = value
            assert _verdict(
                SUP + [("htf_bias", 1, "z")],
                cand=cand)["decision"] == "abstain", auth
        cand = dict(CAND)
        cand[f"{auth}direction"] = -1
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", auth
        # Agreeing stands, never mints; bare authority
        # beside volume telemetry is honest.
        cand = dict(CAND, **{f"{auth}_direction": 1})
        if auth != "credentialed":
            cand[f"{auth}_volume"] = 3
        assert _verdict(SUP, cand=cand)["decision"] \
            == "take", auth
        assert _verdict([], cand=cand)["decision"] \
            == "abstain", auth


def test_dressed_authority19_twins():
    for form in _forms("mandated"):
        cand = dict(CAND)
        cand[f"{form}_direction"] = -1
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", form
    cand = dict(CAND)
    cand[f"{_caesar('mandated')}_"
         f"{_caesar('direction')}"] = -1
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"


def test_round19_secret_never_journals():
    for text in _secret_forms():
        assert SECRET not in J._redact_secrets(text), \
            text[:40]
        assert B._SECRET_TEXT.search(
            B._decode_encoded(text)), text[:40]


def test_brain_round19_dress():
    for word in ("abstain", "down", "take"):
        for form in _forms(word):
            assert B._dressed_text(form) == word, form


def test_nested_authority19_stored_claims():
    class Nested:
        pass

    nested = Nested()
    nested.mandated_direction = -1
    cand = dict(CAND, meta=nested)
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"
    cand = dict(CAND, meta={"mandated_volume": 3,
                            "sworn_session": "london"})
    assert _verdict(SUP, cand=cand)["decision"] == "take"


def test_honest_controls_and_registry():
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "official_volume", "real_volume",
                   "sealed_volume", "mandated_volume",
                   "supreme_session", "sovereign_range",
                   "binding_agent", "chartered_pattern",
                   "commissioned_envelope",
                   "declared_volume",
                   "sworn_session", "guaranteed_range",
                   "registered_agent",
                   "xn--mnchen-3ya", "session_open",
                   "volume rose, session open",
                   "mandated volume held", "supreme session note"):
        assert J._redact_secrets(honest) == honest, honest
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert J._redact_secrets(name) == name, name
