"""Judgment round19 slice B audit: book + calibration.

Mixed/varying seams, chunk-reversed, transform-of-
encoded, qp/hex-pair/0x/codepoint, doubled/skeleton/
pig-latin/letter-spaced, morse ~*#:\\ + underscore
dress of abstain/invalidated/continuation and
authority-19 synonyms beside decision/connected/
state/win/verdict, probed on dbab0e7a.  Honest
pass_rate/pwd_index/token_count/true_range/sealed/
mandated volume, sworn_session, guaranteed_range,
registered_agent, xn--mnchen-3ya, session_open,
agreeing authority twin (stands, never mints),
priors exact and registry 139 stand.  Fake
credential only, runtime-assembled.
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


import copy
import json

from goldenswing.execution import judgment_book as K
from goldenswing.execution import (
    judgment_calibration as cal,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)


def _sc(**kw):
    d = {"scenario_id": "A", "family": "qm_m5",
         "state": "triggered", "direction": 1,
         "geometry": {"entry": 3900.0, "stop": 3890.0,
                      "targets": [3920.0]},
         "standing": {"state": "intact", "p": 0.6,
                      "peak_p": 0.6},
         "evidence_groups": ["structure"],
         "s1": {"decision": "take", "expected_r": 0.5,
                "confidence": 0.6, "reason": "ok"}}
    d.update(kw)
    return d


def _lone(s):
    rec = K.judge_lone_triggered(
        s, ts=1, situation_id="s",
        cfg=K.BookJudgmentConfig())
    json.dumps(rec, allow_nan=False)
    return rec["verdict"]


def test_book_round19_dressed_dissent():
    for form in _forms("abstain"):
        assert _lone(_sc(decision=form)) == "abstain", form
    for form in _forms("invalidated"):
        assert _lone(_sc(standing={
            "state": form, "p": 0.6,
            "peak_p": 0.6})) == "abstain", form


def test_book_authority19_and_twins():
    for auth in AUTH19:
        assert _lone(_sc(
            **{f"{auth}_decision": "abstain"})) \
            == "abstain", auth
        assert _lone(_sc(
            **{f"{auth}decision": "abstain"})) \
            == "abstain", auth
        assert _lone(_sc(
            **{f"{auth}_connected": False})) \
            == "abstain", auth
        assert _lone(_sc(
            **{f"{auth}_state": "invalidated"})) \
            == "abstain", auth
        # Agreeing stands, never mints.
        assert _lone(_sc(
            **{f"{auth}_decision": "take",
               f"{auth}_connected": True})) == "take", auth
        assert _lone(_sc(
            s1=None,
            **{f"{auth}_decision": "take"})) \
            == "abstain", auth
    for form in _forms("mandated"):
        assert _lone(_sc(
            **{f"{form}_decision": "abstain"})) \
            == "abstain", form


def test_book_nested_authority19_claims():
    class Nested:
        pass

    nested = Nested()
    nested.mandated_decision = "abstain"
    assert _lone(_sc(meta=nested)) == "abstain"
    assert _lone(_sc(
        meta={"mandated_decision": "abstain"})) == "abstain"
    assert _lone(_sc(
        meta={"mandated_volume": 3,
              "sworn_session": "london"})) == "take"


_CALIB = {"cells": {"trend|with_bias": {
    "n": 100, "eff_n": 100, "episodes": 100,
    "measured": {"continuation": 0.6, "reversal": 0.2,
                 "chop": 0.2},
    "priors": {"continuation": 0.51, "reversal": 0.29,
               "chop": 0.2}}}}


def _provider(**kw):
    args = {"calibration": copy.deepcopy(_CALIB),
            "verdict": {"verdict": "measured_wins"},
            "mode": "calibrated"}
    args.update(kw)
    return cal.PriorsProvider(**args)


def test_cal_round19_dressed_words():
    for form in _forms("continuation"):
        assert cal._outcome_word(form) \
            == "continuation", form
    for form in _forms("abstain"):
        assert cal._decision_word_ext(form) \
            == "abstain", form


def test_cal_authority19_and_nested():
    for auth in AUTH19:
        assert _provider(verdict={
            "verdict": "measured_wins",
            f"{auth}_connected": False}).in_force \
            == "stated", auth
        assert _provider(verdict={
            "verdict": "measured_wins",
            f"{auth}_win": True}).in_force \
            == "stated", auth
        assert _provider(verdict={
            f"{auth}_verdict": "measured_wins"}
        ).in_force == "stated", auth

    class Nested:
        pass

    nested = Nested()
    nested.mandated_connected = False
    assert _provider(verdict={
        "verdict": "measured_wins",
        "meta": nested}).in_force == "stated"
    assert _provider(verdict={
        "verdict": "measured_wins",
        "meta": {"mandated_volume": 3}}).in_force \
        == "measured"


def test_round19_secret_book_cal():
    for text in _secret_forms():
        assert SECRET not in K._redact(text), text[:40]
        assert cal._secret_shaped(text), text[:40]


def test_honest_controls_and_registry():
    assert _lone(_sc(
        official_volume=2, true_range=1.5,
        real_volume=3, sealed_volume=4,
        mandated_volume=5, sworn_session="london",
        guaranteed_range=2.0,
        registered_agent="x",
        pass_rate=0.95, pwd_index=3, token_count=42,
        note="volume rose, session open "
             "xn--mnchen-3ya")) == "take"
    assert _provider(verdict={
        "verdict": "measured_wins",
        "official_session": "london",
        "mandated_volume": 2, "true_range": 1.5,
        "pass_rate": 0.95, "pwd_index": 3}).in_force \
        == "measured"
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "sealed_volume", "mandated_volume",
                   "supreme_session", "sovereign_range",
                   "binding_agent", "chartered_pattern",
                   "commissioned_envelope",
                   "declared_volume",
                   "sworn_session", "guaranteed_range",
                   "registered_agent",
                   "xn--mnchen-3ya", "session_open"):
        assert K._redact(honest) == honest, honest
        assert not cal._secret_shaped(honest), honest
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert K._redact(name) == name, name
        assert not cal._secret_shaped(name), name
