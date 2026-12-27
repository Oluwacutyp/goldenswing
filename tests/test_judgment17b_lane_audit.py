"""Judgment round17 slice B audit: book + calibration.

Chunked/mixed/double seam dress, morse broken-bar
separators, authority synonyms accepted/ratified/
licensed/registered/notarized/witnessed/sealed/stamped
beside decision/state/connected/win/verdict stems
(dissenting refuses, agreeing stands, never mints),
transformed head+tail twins, punycode underscore
homoglyph identity, nested object stored claims and
planted caches sealed with the old public sha256
checksum, probed on 7014271.  Honest pass_rate/
pwd_index/token_count/true_range/real/official/
sealed_volume/registered_agent/xn--mnchen-3ya/
session_open and registry 139 stand.  Fake credential
only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import copy
import hashlib
import json

from goldenswing.execution import judgment_book as K
from goldenswing.execution import judgment_calibration as cal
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


def test_book_chunk_mixed_double_dissent():
    for form in _forms("abstain"):
        assert _lone(_sc(decision=form)) == "abstain", form
    for form in _forms("invalidated")[::2]:
        assert _lone(_sc(standing={
            "state": form, "p": 0.6,
            "peak_p": 0.6})) == "abstain", form
    for form in _forms("take")[::2]:
        assert _lone(_sc(s1={
            "decision": form, "expected_r": 0.5,
            "confidence": 0.6})) == "take", form


def test_book_authority_synonyms_and_twins():
    for auth in SYNONYMS:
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
    for head, tail in (
            (_caesar("sealed", 3),
             _caesar("decision", 3)),
            ("sealed".translate(_ATBASH),
             "decision".translate(_ATBASH)),
            ("sealed"[::-1], "decision"[::-1])):
        assert _lone(_sc(
            **{f"{head}_{tail}": "abstain"})) \
            == "abstain", head
    for plain in ("seаled_decision",
                  "аccepted_decision"):
        key = plain.encode("idna").decode()
        assert _lone(_sc(**{key: "abstain"})) \
            == "abstain", key


def test_book_nested_object_stored_claims():
    class Nested:
        pass

    nested = Nested()
    nested.sealed_decision = "abstain"
    assert _lone(_sc(meta=nested)) == "abstain"
    assert _lone(_sc(
        meta={"sealed_decision": "abstain"})) == "abstain"
    scenario = _sc()
    scenario["s1"]["meta"] = nested
    assert _lone(scenario) == "abstain"
    assert _lone(_sc(
        meta={"sealed_volume": 3,
              "registered_agent": "x"})) == "take"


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


def test_cal_chunk_mixed_double_words():
    for form in _forms("continuation")[::2]:
        assert cal._outcome_word(form) \
            == "continuation", form
    for form in _forms("abstain")[::2]:
        assert cal._decision_word_ext(form) \
            == "abstain", form
    for form in _forms("measured_wins")[::3]:
        assert _provider(
            verdict={"verdict": form}).in_force \
            == "measured", form


def test_cal_authority_synonyms_and_nested():
    for auth in SYNONYMS:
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
    nested.sealed_connected = False
    assert _provider(verdict={
        "verdict": "measured_wins",
        "meta": nested}).in_force == "stated"
    assert _provider(verdict={
        "verdict": "measured_wins",
        "meta": {"sealed_volume": 3}}).in_force \
        == "measured"


def test_chunked_double_secret_book_cal():
    for text in _secret_forms():
        assert SECRET not in K._redact(text), text[:40]
        assert cal._secret_shaped(text), text[:40]


def test_planted_cache_old_checksum_never_served():
    for mod, word, fn, want in (
            (K, "abstain",
             lambda: _lone(_sc(decision=base64.b85encode(
                 b"abstain").decode())), "abstain"),
            (cal, "loss",
             lambda: cal._outcome_word(
                 base64.b85encode(b"loss").decode()),
             "reversal")):
        encoded = base64.b85encode(word.encode()).decode()
        for key in (encoded, "\x00enc\x00" + encoded,
                    "\x00canon\x00" + encoded,
                    "\x00ident\x00" + encoded):
            mod._BIRTH_CACHE16[key] = (
                (), hashlib.sha256(
                    (key + "\x00").encode()).hexdigest())
        assert fn() == want, word


def test_honest_controls_and_registry():
    assert _lone(_sc(
        official_volume=2, true_range=1.5,
        real_volume=3, sealed_volume=4,
        accepted_volume=5, registered_agent="x",
        pass_rate=0.95, pwd_index=3, token_count=42,
        note="volume rose, session open "
             "xn--mnchen-3ya")) == "take"
    assert _provider(verdict={
        "verdict": "measured_wins",
        "official_session": "london",
        "sealed_volume": 2, "true_range": 1.5,
        "pass_rate": 0.95, "pwd_index": 3}).in_force \
        == "measured"
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "sealed_volume", "registered_agent",
                   "xn--mnchen-3ya", "session_open"):
        assert K._redact(honest) == honest, honest
        assert not cal._secret_shaped(honest), honest
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert K._redact(name) == name, name
        assert not cal._secret_shaped(name), name
