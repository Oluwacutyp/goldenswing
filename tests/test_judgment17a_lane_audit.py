"""Judgment round17 slice A audit: core + brain.

Round16 closed plain births and the first authority
synonyms.  The non-consumption probed on 7014271 was:
comma/space/semicolon/pipe/mixed seams (widths 2-8,
strip-one-separator beside an intrinsic separator) and
chunked/double b85/a85/uu/b64/b32/b32hex/hex dress of
stems, authority and secrets, morse broken-bar/fullwidth
separators, authority synonyms accepted/ratified/
licensed/registered/notarized/witnessed/sealed/stamped
beside direction/side/decision (bare, glued, head+tail
transformed twins), punycode underscore homoglyph
identity, nested object stored claims, and planted
caches sealed with the old public checksum.  Honest
pass_rate/pwd_index/token_count/true_range/real/
official/sealed_volume/registered_agent/xn--mnchen-3ya/
session_open, comma prose and registry 139 stand.
Fake credential only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import json

from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_brain as B
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]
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


def _verdict(reads, cand=None, **kw):
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw),
        dict(CAND) if cand is None else cand)
    json.dumps(verdict, allow_nan=False)
    return verdict


def test_chunk_mixed_double_stems_never_mint():
    for form in _forms("confluence"):
        assert "confluence" in J._dress_canons(form), form
    for form in _forms("confluence")[::3]:
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   (form, -1, "d")])
        assert verdict["decision"] == "abstain", form
    # Dressed support alone never mints.
    verdict = _verdict(
        [("displacement", 1, "x"),
         (_forms("confluence")[0], 1, "y")])
    assert verdict["decision"] == "abstain"


def test_authority_synonyms_beside_judgment_stems():
    for auth in SYNONYMS:
        for stem, value in (("direction", -1),
                            ("side", "short"),
                            ("decision", "abstain")):
            assert J._auth_twin_bad(
                J._key_canons(f"{auth}_{stem}"),
                value, 1), (auth, stem)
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
        cand = dict(CAND, **{f"{auth}_direction": 1,
                             f"{auth}_volume": 3})
        assert _verdict(SUP, cand=cand)["decision"] \
            == "take", auth
        assert _verdict([], cand=cand)["decision"] \
            == "abstain", auth


def test_transformed_head_tail_and_punycode_twins():
    for head, tail in (
            (_caesar("sealed", 3),
             _caesar("direction", 3)),
            ("sealed".translate(_ATBASH),
             "direction".translate(_ATBASH)),
            ("sealed"[::-1], "direction"[::-1]),
            (codecs.encode("sealed", "rot_13"),
             codecs.encode("direction", "rot_13"))):
        cand = dict(CAND)
        cand[f"{head}_{tail}"] = -1
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", head
    for plain in ("seаled_direction",
                  "seаled_decision",
                  "аccepted_direction"):
        cand = dict(CAND)
        cand[plain.encode("idna").decode()] = -1
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", plain
    # Chunked authority beside a stem, and the reverse.
    blob = _chunk(base64.b85encode(b"sealed").decode(),
                  ",")
    cand = dict(CAND)
    cand[f"{blob}_direction"] = -1
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"
    blob = _chunk(
        base64.b64encode(b"direction").decode(), ";")
    cand = dict(CAND)
    cand[f"sealed_{blob}"] = -1
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"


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


def test_chunked_double_secret_never_journals():
    for text in _secret_forms():
        assert SECRET not in J._redact_secrets(text), \
            text[:40]
        assert B._SECRET_TEXT.search(
            B._decode_encoded(text)), text[:40]
    verdict = _verdict(
        [("displacement", 1,
          "note " + " ".join(_secret_forms()[:4])),
         ("acceptance", 1, "y")],
        session=_secret_forms()[4])
    assert SECRET not in json.dumps(verdict)


def test_brain_chunked_double_dress():
    for word in ("abstain", "down", "take"):
        for form in _forms(word)[::2]:
            assert B._dressed_text(form) == word, \
                (word, form)


def test_nested_object_stored_claims():
    class Nested:
        pass

    nested = Nested()
    nested.sealed_direction = -1
    cand = dict(CAND, meta=nested)
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"
    nested2 = Nested()
    nested2.__dict__["accepted_decision"] = "abstain"
    cand = dict(CAND, meta={"inner": nested2})
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"
    cand = dict(CAND, meta={"sealed_volume": 3,
                            "registered_agent": "x"})
    assert _verdict(SUP, cand=cand)["decision"] == "take"


def test_planted_cache_old_seal_never_served():
    note = "password=" + SECRET
    saved_redact = dict(J._REDACT_CACHE)
    saved_canon = dict(J._DRESS_CANON_CACHE)
    try:
        J._REDACT_CACHE[note] = (
            note, hash((id(object()), note, repr(note))))
        assert SECRET not in J._redact_secrets(note)
        J._REDACT_CACHE[note] = (
            note, hashlib.blake2b(
                repr(note).encode()
                + repr(note).encode(),
                digest_size=16).digest())
        assert SECRET not in J._redact_secrets(note)
        encoded = base64.b64encode(
            b"confluence").decode()
        J._DRESS_CANON_CACHE[encoded] = (frozenset(), 12345)
        assert "confluence" in J._dress_canons(encoded)
    finally:
        J._REDACT_CACHE.clear()
        J._REDACT_CACHE.update(saved_redact)
        J._DRESS_CANON_CACHE.clear()
        J._DRESS_CANON_CACHE.update(saved_canon)


def test_honest_controls_and_registry():
    note = ("pass_rate=0.95 pwd_index=3 token_count=42 "
            "true_range real_volume official_volume "
            "sealed_volume accepted_volume "
            "registered_agent xn--mnchen-3ya "
            "session_open volume rose, session open "
            "sealed volume held registered agent note")
    verdict = _verdict(
        [("displacement", 1, note),
         ("acceptance", 1, "y")], session="london")
    assert verdict["decision"] == "take"
    assert verdict["structure"]["reads"][0]["note"] == note
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "sealed_volume", "registered_agent",
                   "xn--mnchen-3ya", "session_open",
                   "volume rose, session open"):
        assert J._redact_secrets(honest) == honest, honest
        assert not B._SECRET_TEXT.search(
            B._decode_encoded(honest)), honest
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert J._redact_secrets(name) == name, name
