"""Forecast round17 slice B: labels own pipeline.

Comma/space/semicolon/pipe/mixed seams (widths 2-8 and
strip-one) chunked around b85/a85/uu/b64/b32/b32hex/hex
bodies and double-chunked dress, morse broken-bar /
fullwidth separators, authority synonyms beside a
direction stem (glued and bare), transformed head+tail,
punycode homoglyph identity, chunked/double/morse-bar/
sealed-pass secret labels, nested object/dict dissent
and planted old-formula birth/identity caches.  Honest
pass_rate/token_count/sealed_volume/registered_agent/
xn--mnchen-3ya/session prose stand.  Secrets are
runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib

from goldenswing.forecast import labels as L

_SEC = "hun" + "ter2xyz99"
_SYN = ("accepted", "ratified", "licensed", "registered",
        "notarized", "witnessed", "sealed", "stamped")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_0123456789",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-",
     "-----", ".----", "..---", "...--", "....-",
     ".....", "-....", "--...", "---..", "----."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _chunk(text, sep, width=4):
    return sep.join(
        text[i:i + width]
        for i in range(0, len(text), width))


def _mixed(text, width=4):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), width):
        if i:
            out += seps[(i // width - 1) % 4]
        out += text[i:i + width]
    return out


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _forms(stem):
    out = {}
    for name, enc in (
            ("b85", base64.b85encode),
            ("a85", base64.a85encode),
            ("b64", base64.b64encode),
            ("b32", base64.b32encode),
            ("b32hex", base64.b32hexencode)):
        blob = enc(stem.encode()).decode()
        for sep in ",;| ":
            for width in (2, 3, 4, 5, 8):
                out[f"{name} chunk{sep!r}w{width}"] = \
                    _chunk(blob, sep, width)
        out[f"{name} mixed"] = _mixed(blob)
        out[f"{name} strip1"] = \
            blob[:3] + "," + blob[3:7] + "," + blob[7:]
        out[f"{name} dbl-b64"] = base64.b64encode(
            blob.encode()).decode()
        out[f"{name} dbl-b64-chunk,"] = _chunk(
            base64.b64encode(blob.encode()).decode(), ",")
        out[f"{name} dbl-b85"] = base64.b85encode(
            blob.encode()).decode()
    uu = binascii.b2a_uu(stem.encode()).decode().strip()
    for sep in ",;| ":
        out[f"uu chunk{sep!r}"] = _chunk(uu, sep)
    out["uu mixed"] = _mixed(uu)
    out["uu strip1"] = uu[:3] + "," + uu[3:]
    hx = stem.encode().hex()
    out["hex chunk,"] = _chunk(hx, ",")
    out["hex mixed"] = _mixed(hx)
    out["hex dbl"] = base64.b64encode(
        hx.encode()).decode()
    out["morse¦"] = _morse(stem, "¦")
    out["morse｜"] = _morse(stem, "｜")
    out["morse¦sp"] = _morse(stem, "¦ ")
    out["morse｜sp"] = _morse(stem, " ｜ ")
    return out


def _secrets():
    payload = f"pass={_SEC}"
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
        _chunk(binascii.b2a_uu(
            payload.encode()).decode().strip(), ","),
        _chunk(payload.encode().hex(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + _SEC,
        _morse("pass", "¦") + "=" + _SEC,
        _morse("password", "｜") + "=" + _SEC,
        "sealed_pass=" + _SEC,
        "accepted_password=" + _SEC,
        _caesar("password", 1) + "=" + _SEC,
        _chunk(base64.b85encode(
            b"password").decode(), ",") + "=" + _SEC,
        # Double-chunked payload / label dress.
        _chunk(base64.b64encode(base64.b64encode(
            payload.encode())).decode(), ";"),
        _chunk(base64.b64encode(base64.b85encode(
            b"password")).decode(), ",") + "=" + _SEC,
        "sealedpass=" + _SEC,
        "acceptedpassword=" + _SEC,
    ]


_HONEST = (
    "pass_rate=0.87", "pwd_index=3", "token_count=42",
    "sealed_volume", "registered_agent", "xn--mnchen-3ya",
    "session_open", "volume rose, session open",
    "sealed volume held, registered agent note",
    "official_volume", "real_volume", "true_range")


def test_authority_synonyms_beside_direction():
    for syn in _SYN:
        assert L._auth_stem16(f"{syn}_direction"), syn
        assert L._auth_stem16(f"{syn}direction"), syn
        assert L._auth_stem16(f"{syn} direction"), syn
        assert L._auth_stem16(f"direction_{syn}"), syn
        assert L._auth_stem16(f"{syn}_decision"), syn
        assert L._auth_stem16(f"{syn}_live"), syn
        # Honest telemetry beside the same synonym stands.
        assert not L._auth_stem16(f"{syn}_volume"), syn
        assert not L._auth_stem16(f"{syn}_agent"), syn
        assert not L._secret16(f"{syn}_volume=3"), syn
        assert not L._dissent16(
            f"{syn}_volume", {"down"}), syn
        assert not L._dissent16(
            f"{syn}_agent", {"down"}), syn


def test_chunked_mixed_morse_dissent_and_birth():
    for name, form in _forms("down").items():
        assert L._dissent16(form, {"down"}), (name, form)
    for name, form in _forms("72h").items():
        assert "72h" in L._birth_plains16(form), \
            (name, form)


def test_transformed_head_tail_and_puny_homoglyph():
    for head, tail in (
            (_caesar("sealed"), _caesar("direction")),
            ("sealed".translate(_ATBASH),
             "direction".translate(_ATBASH)),
            ("sealed"[::-1], "direction"[::-1]),
            (codecs.encode("sealed", "rot_13"),
             codecs.encode("direction", "rot_13"))):
        assert L._auth_stem16(f"{head}_{tail}"), (head, tail)
        assert L._auth_stem16(f"{head} {tail}"), (head, tail)
    for plain in ("se\u0430led_direction",
                  "se\u0430led_decision",
                  "\u0430ccepted_direction"):
        label = plain.encode("idna").decode()
        assert L._auth_stem16(label), label
        assert L._dissent16(label, {"down"}), label
    # Chunked authority head / chunked stem tail.
    assert L._auth_stem16(
        _chunk(base64.b85encode(b"sealed").decode(), ",")
        + "_direction")
    assert L._auth_stem16(
        "sealed_" + _chunk(
            base64.b64encode(b"direction").decode(), ";"))
    assert L._auth_stem16(
        _morse("sealed", "¦") + "_direction")


def test_chunked_double_morse_sealed_secret_labels():
    for secret in _secrets():
        assert L._secret16(secret), secret


def test_nested_object_and_dict_dissent():
    class Nested:
        pass

    obj = Nested()
    obj.sealed_direction = -1
    assert L._nested_dissent16({"meta": obj}, {"down"})
    assert L._nested_dissent16(
        {"meta": {"sealed_direction": -1}}, {"down"})
    assert L._nested_dissent16(
        {"meta": {"inner": {"accepted_decision": "reject"}}},
        {"down"})
    assert L._nested_dissent16(
        {"meta": [obj]}, {"down"})
    assert L._nested_dissent16(
        {"meta": {"inner": obj}}, {"down"})
    # Honest nested telemetry stands.
    assert not L._nested_dissent16(
        {"meta": {"sealed_volume": 3,
                  "registered_agent": "x"}}, {"down"})
    assert not L._nested_dissent16(
        {"meta": {"pass_rate": 0.87,
                  "token_count": 42,
                  "note": "xn--mnchen-3ya"}}, {"down"})


def test_planted_old_formula_caches_do_not_mint_or_hide():
    saved_birth = dict(L._BIRTH_CACHE16)
    saved_ident = dict(L._IDENT_CACHE16)
    try:
        plains = frozenset()
        L._BIRTH_CACHE16["down"] = (
            plains,
            hashlib.sha256(
                "\x00".join(sorted(plains)).encode()
            ).hexdigest())
        assert "down" in L._plains16("down")
        ids = frozenset({"sessionhigh"})
        L._IDENT_CACHE16["sealed_direction"] = (
            ids,
            hashlib.sha256(
                "\x00".join(sorted(ids)).encode()
            ).hexdigest())
        assert L._auth_stem16("sealed_direction")
    finally:
        L._BIRTH_CACHE16.clear()
        L._BIRTH_CACHE16.update(saved_birth)
        L._IDENT_CACHE16.clear()
        L._IDENT_CACHE16.update(saved_ident)


def test_honest_forms_stand():
    for note in _HONEST:
        assert not L._secret16(note), note
        assert not L._dissent16(note, {"down"}), note
        assert not L._auth_stem16(note), note
