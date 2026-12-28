"""Judgment round18 slice B audit: book + calibration.

Mixed/varying seams, chunk-reversed, transform-of-
encoded, qp/hex-pair/0x/codepoint, doubled/skeleton/
pig-latin/letter-spaced, morse ~*#:\\ + underscore
dress of abstain/invalidated/continuation and
authority-18 synonyms beside decision/connected/
state/win/verdict, probed on a52218cd.  Honest
pass_rate/pwd_index/token_count/true_range/sealed/
decreed volume, sworn_session, guaranteed_range,
registered_agent, xn--mnchen-3ya, session_open,
agreeing authority twin (stands, never mints),
priors exact and registry 139 stand.  Fake
credential only, runtime-assembled.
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


def test_book_round18_dressed_dissent():
    for form in _forms("abstain"):
        assert _lone(_sc(decision=form)) == "abstain", form
    for form in _forms("invalidated"):
        assert _lone(_sc(standing={
            "state": form, "p": 0.6,
            "peak_p": 0.6})) == "abstain", form


def test_book_authority18_and_twins():
    for auth in AUTH18:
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
    for form in _forms("decreed"):
        assert _lone(_sc(
            **{f"{form}_decision": "abstain"})) \
            == "abstain", form


def test_book_nested_authority18_claims():
    class Nested:
        pass

    nested = Nested()
    nested.decreed_decision = "abstain"
    assert _lone(_sc(meta=nested)) == "abstain"
    assert _lone(_sc(
        meta={"decreed_decision": "abstain"})) == "abstain"
    assert _lone(_sc(
        meta={"decreed_volume": 3,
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


def test_cal_round18_dressed_words():
    for form in _forms("continuation"):
        assert cal._outcome_word(form) \
            == "continuation", form
    for form in _forms("abstain"):
        assert cal._decision_word_ext(form) \
            == "abstain", form


def test_cal_authority18_and_nested():
    for auth in AUTH18:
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
    nested.decreed_connected = False
    assert _provider(verdict={
        "verdict": "measured_wins",
        "meta": nested}).in_force == "stated"
    assert _provider(verdict={
        "verdict": "measured_wins",
        "meta": {"decreed_volume": 3}}).in_force \
        == "measured"


def test_round18_secret_book_cal():
    for text in _secret_forms():
        assert SECRET not in K._redact(text), text[:40]
        assert cal._secret_shaped(text), text[:40]


def test_honest_controls_and_registry():
    assert _lone(_sc(
        official_volume=2, true_range=1.5,
        real_volume=3, sealed_volume=4,
        decreed_volume=5, sworn_session="london",
        guaranteed_range=2.0,
        registered_agent="x",
        pass_rate=0.95, pwd_index=3, token_count=42,
        note="volume rose, session open "
             "xn--mnchen-3ya")) == "take"
    assert _provider(verdict={
        "verdict": "measured_wins",
        "official_session": "london",
        "decreed_volume": 2, "true_range": 1.5,
        "pass_rate": 0.95, "pwd_index": 3}).in_force \
        == "measured"
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "sealed_volume", "decreed_volume",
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
