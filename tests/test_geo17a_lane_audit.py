"""Geo17 slice A: geometry/entry/confirmation round17.

Round16 closed seam (_ . / : ; |) chunked b85/a85/uu,
morse/puny/caesar dress and the round16 authority set.
Real gaps probed on 1ad1fbd: comma/space/semicolon/pipe
and mixed-seam chunked b85/a85/uu/b64/b32/hex (widths
2-8, strip-one-separator), double/mixed-codec dress,
morse broken-bar/fullwidth separators incl. the
underscore code, round17 authority synonyms beside
geometry stems (sl/tp/target/stop/price/atr/risk/lots),
transformed head+tail twins, punycode homoglyphs and
chunked/double secret assignments read clean.  Honest
pass_rate/pwd_index/token_count/true_range/real/
official/sealed volume/registered_agent/xn--mnchen-3ya/
session_open and all 139 registry names stand; floors
0.30/1.00 ATR exact.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs

import pytest

from goldenswing.entry import validator as V
from goldenswing.execution.geometry_floor import GeometryAssessment, assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import confirmation as C
from goldenswing.live import entry as E

_SECRET = "hunter" + "2secret" + "x9"
_PHRASE = "target too close"
_G15 = (V, E, C)
_AUTH17 = ("accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped")
_STEMS = ("ok", "filled", "healthy", "demo", "connected",
          "live", "sl", "tp", "target", "stop", "price",
          "atr", "risk", "lots")


def _geo(detail=""):
    return GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0, inv_x=0.30,
        tgt_x=1.00, range_x=1.30, detail=detail).refused


def _all_bad(text):
    return _geo(text) and all(
        m._g15_bad_text(text) for m in _G15)


def _all_good(text):
    return not _geo(text) and not any(
        m._g15_bad_text(text) for m in _G15)


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _b32(s):
    return base64.b32encode(s.encode()).decode()


def _hex(s):
    return s.encode().hex()


_CODECS = (_b85, _a85, _uu, _b64, _b32, _hex)


def _chunk(text, sep, width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, width=2):
    seps = [",", " ", ";", "|"]
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % 4])
    return "".join(out)


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....", "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.", "--.-", ".-.", "...", "-", "..-", "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


# ------------------------------------------------ honest
def test_honest_controls_and_registry_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range=1.2",
                 "real_volume=5", "official_volume=5",
                 "sealed_volume=5", "accepted_volume=5",
                 "registered_agent", "xn--mnchen-3ya",
                 "session_open", "geometry ok",
                 "sealed session open",
                 "ratified_volume rising"):
        assert _all_good(text), text
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[3710.0], direction=1,
        atr=10.0).refused is False
    assert assess_geometry(
        entry=3700.0, invalidation=3690.0,
        targets=[3715.0], direction=1,
        atr=10.0).refused is False


# ------------------------------------------------- seams
@pytest.mark.parametrize("codec", _CODECS)
@pytest.mark.parametrize("sep", [",", " ", ";", "|"])
def test_mixed_seam_chunked_dissent_binds(codec, sep):
    assert _all_bad(_chunk(codec(_PHRASE), sep, 2))
    assert _all_bad(_chunk(codec("refused"), sep, 3))


@pytest.mark.parametrize("codec", _CODECS)
def test_mixed_seams_and_widths_bind(codec):
    assert _all_bad(_mixed(codec(_PHRASE)))
    assert _all_bad(_mixed(codec("refused"), 3))
    for width in (2, 4, 8):
        assert _all_bad(_chunk(codec(_PHRASE), ",", width))


@pytest.mark.parametrize("dressed", [
    _mixed(_b85(_b85("refused"))),
    _chunk(_b64(_b85(_PHRASE)), ",", 3),
    _hex(_b85("refused")),
    _b32(_b64("refused")),
    _chunk(_b85("refused"), ",", 2),
    codecs.encode(_chunk(_b85(_PHRASE), ";"), "rot_13"),
])
def test_double_and_strip_one_dress_binds(dressed):
    assert _all_bad(dressed), dressed


# ------------------------------------------- morse / puny
@pytest.mark.parametrize("sep", ["¦", "｜", " ", "/", "|"])
def test_morse_bars_underscore_binds(sep):
    assert _all_bad(_morse("target_too_close", sep))
    assert _all_bad(_morse("refused", sep))


@pytest.mark.parametrize("plain", [
    "se\u0430led_target", "se\u0430led_ok",
    "\u0430ccepted_sl", "r\u0430tified_tp",
    "se\u0430led_stop"])
def test_puny_homoglyph_authority_binds(plain):
    assert _all_bad(plain.encode("idna").decode())


# ---------------------------------------------- authority
@pytest.mark.parametrize("auth", _AUTH17)
def test_authority17_beside_geometry_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)


@pytest.mark.parametrize("auth", _AUTH17[:4])
def test_transformed_head_tail_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("ok"))
    assert _all_bad(auth[::-1] + "_" + "ok"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("target"))
    assert _all_bad(_b85(auth) + "_target")
    assert _all_bad(
        auth + "_" + _chunk(_b85("target"), ",", 2))


# ------------------------------------------------ secrets
@pytest.mark.parametrize("dressed", [
    _chunk(_b85("password: " + _SECRET), ",", 2),
    _mixed(_b85("password: " + _SECRET)),
    _b85(_b85("password: " + _SECRET)),
    _caesar("password") + ": " + _SECRET,
    "password"[::-1] + ": " + _SECRET,
    "sealed_password: " + _SECRET,
    _chunk(_b85("password"), ",", 2) + ": " + _SECRET,
])
def test_chunked_double_secret_never_passes(dressed):
    detail = GeometryAssessment(
        refused=True, detail=dressed).detail
    assert _SECRET not in detail, dressed
    assert _all_bad(dressed), dressed
