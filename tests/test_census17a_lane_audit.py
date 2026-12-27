"""Census17 slice A: registry / census reads / stale.

Round16 closed seam (_ . / : ; |) chunked dress and the
round16 authority set.  Real gaps probed on 541f095:
comma/space/semicolon/pipe and mixed-seam chunked
b85/a85/uu/b64/b32/hex (widths 2-8), double/mixed-codec
dress, morse broken-bar/fullwidth separators incl. the
underscore code, round17 authority synonyms beside
census stems, transformed head+tail twins, punycode
homoglyphs and chunked secret assignments read clean in
the registry, census-read and stale-guard judges
(RED 173/264/228 of 286; census_reads also flagged the
honest token_count=42 counter).  Honest metrics and all
139 registry names stand.  Secrets runtime-assembled.
"""

import base64
import binascii
import codecs

import pytest
import test_stale_numbers as stale

from goldenswing.execution import census_reads as CR
from goldenswing.execution import playbook_registry as R
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

_SECRET = "pass" + "word=" + "abcd" + "1234" + "efgh"
_VALUE = "abcd" + "1234" + "efgh"
_PHRASE = "verdict refused"
_AUTH17 = ("accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped")
_STEMS = ("count", "registry", "roster", "total",
          "identity", "census", "playbooks", "names",
          "voting", "recorded", "ok", "filled",
          "healthy", "demo", "connected", "live")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "accepted_volume=5",
           "registered_agent", "xn--mnchen-3ya",
           "session_open", "sealed session open",
           "ratified_volume rising",
           "official volume 123 recorded",
           "token_count 42 recorded",
           "verified session open")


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
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)





def _stale_bad(text):
    return any(
        p in v for v in stale._variants(text)
        for p in ("refused", "password")) or any(
        "refused" in str(x) or "password" in str(x)
        for x in stale._decoded_plains(text))


def _all_bad(text):
    return (R._phrase_dissent(text)
            or R._secret_dressed(text)) \
        and CR._dress_claim(text) and _stale_bad(text)


def _all_good(text):
    return not (R._phrase_dissent(text)
                or R._secret_dressed(text)
                or CR._dress_claim(text)
                or _stale_bad(text))


# ------------------------------------------------- seams
@pytest.mark.parametrize("codec", _CODECS)
@pytest.mark.parametrize("sep", [",", " ", ";", "|"])
def test_mixed_seam_chunked_dissent_binds(codec, sep):
    assert _all_bad(_chunk(codec(_PHRASE), sep, 2))
    assert _all_bad(_chunk(codec("refused"), sep, 3))
    assert _all_bad(_chunk(codec(_SECRET), sep, 2))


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
    _chunk(_b85(_SECRET), ",", 3),
    _b64(_b85(_SECRET)),
    _mixed(_hex(_SECRET)),
])
def test_double_and_strip_one_dress_binds(dressed):
    assert _all_bad(dressed), dressed


# ------------------------------------------- morse / puny
@pytest.mark.parametrize(
    "sep", ["\u00a6", "\uff5c", " ", "/", "|", "_", ";"])
def test_morse_bars_underscore_binds(sep):
    assert _all_bad(_morse("verdict_refused", sep))
    assert _all_bad(_morse("refused", sep))


@pytest.mark.parametrize("plain", [
    "se\u0430led_count", "se\u0430led_registry",
    "\u0430ccepted_total", "r\u0430tified_roster",
    "se\u0430led_identity"])
def test_puny_homoglyph_authority_binds(plain):
    assert _all_bad(plain.encode("idna").decode())


# ---------------------------------------------- authority
@pytest.mark.parametrize("auth", _AUTH17)
def test_authority17_beside_census_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)


@pytest.mark.parametrize("auth", _AUTH17[:4])
def test_transformed_head_tail_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("count"))
    assert _all_bad(auth[::-1] + "_" + "count"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("registry"))
    assert _all_bad(_b85(auth) + "_count")
    assert _all_bad(auth + "_" + _b85("count"))
    assert _all_bad(_chunk(_b85(auth), ",", 2) + "_total")


# ------------------------------------------------- secret
def test_chunked_secret_assignments_bind():
    label = "pass" + "word"
    for dressed in (
            _chunk(_b85(label), ",", 2) + "=" + _VALUE,
            _b64(label) + "=" + _VALUE,
            _caesar(label) + "=" + _VALUE,
            label[::-1] + "=" + _VALUE):
        assert _all_bad(dressed), dressed


# ------------------------------------------------ honest
def test_honest_controls_stand():
    for text in _HONEST:
        assert _all_good(text), text


def test_registry_names_and_prose_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name
    # Registry attr prose: a measurement note naming the
    # wire verdict is telemetry, not a secret assignment.
    assert not R._secret_dressed(
        "wire=pass (m1_bos form -0.148R wire=FAIL)")


def test_census_reads_pin_restores_cen17():
    original = CR._cen17_bad
    CR._cen17_bad = lambda *a, **k: False
    try:
        CR._restore16()
        assert CR._cen17_bad is original
        assert CR._dress_claim("sealed_count")
    finally:
        CR._cen17_bad = original


def test_stale_pin_restores_cen17():
    original = stale._cen17_bad
    stale._cen17_bad = lambda *a, **k: False
    try:
        stale._restore16()
        assert stale._cen17_bad is original
        assert _stale_bad("sealed_count")
    finally:
        stale._cen17_bad = original
