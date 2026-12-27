"""Census17 slice B: state_io / evidence surface.

Same round17 dress probed RED on 541f095 in the
state_io judges (247/286) and the evidence-surface
judges (236/286): mixed seams, morse bars, authority
synonyms beside census stems, transformed twins, puny
homoglyphs and chunked secret assignments rode stored
state and rendered evidence clean.  Honest metrics and
registry names stand; nested stored secret dress and a
planted unsealed cache entry bind.  Secrets
runtime-assembled.
"""

import base64
import binascii
import codecs

import pytest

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


from goldenswing import state_io as sio
from goldenswing.charts import evidence_surface as es


def _all_bad(text):
    return (sio._forged15_text(text)
            or sio._dress14_secret_or_dissent(text)
            or sio.secret_bearing(text)) \
        and (es._phrase12(text) or es._dressed14(text))


def _all_good(text):
    return not (sio._forged15_text(text)
                or sio._dress14_secret_or_dissent(text)
                or sio.secret_bearing(text)
                or es._phrase12(text)
                or es._dressed14(text))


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


def test_nested_stored_secret_binds():
    dressed = _chunk(_b85(_SECRET), ",", 2)
    assert sio.secret_bearing({"note": dressed})
    assert sio.secret_bearing(
        {"outer": {"items": ["clean", dressed]}})
    label = _chunk(_b85("pass" + "word"), ",", 2)
    assert sio.secret_bearing({label: _VALUE})
    assert not sio.secret_bearing(
        {"note": "token_count=42", "n": 139})


def test_planted_unsealed_cache_does_not_blind():
    es._DRESSED14_CACHE["sealed_count"] = (False, "forged")
    try:
        assert es._dressed14("sealed_count")
    finally:
        es._DRESSED14_CACHE.pop("sealed_count", None)


def test_state_io_pin_restores_cen17():
    original = sio._cen17_bad
    sio._cen17_bad = lambda *a, **k: False
    try:
        sio._restore_dress15()
        assert sio._cen17_bad is original
        assert sio._forged15_text("sealed_count")
    finally:
        sio._cen17_bad = original
