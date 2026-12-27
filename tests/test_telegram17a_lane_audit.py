"""Telegram17 slice A: telegram/email/service/model.

Round17 families (mixed comma/space/semicolon/pipe seams
chunked around b85/a85/uu/b64/b32/hex widths 2-8,
double dress, morse broken-bar/fullwidth separators,
authority synonyms accepted/ratified/licensed/
registered/notarized/witnessed/sealed/stamped beside
telegram stems, transformed head+tail twins, punycode
homoglyphs, chunked secret assignments) read clean in
the send/mirror/service/model judges on a8a9547 (probe
RED 170/293/272/183 of 302).  Honest metrics, 139 names
and the receive-only mirror stand.  Runtime secrets.
"""

import base64
import binascii
import codecs

import pytest

from goldenswing.alerts import email as E
from goldenswing.alerts import model as M
from goldenswing.alerts import narrator as N
from goldenswing.alerts import service as SV
from goldenswing.alerts import telegram as T
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

_SECRET = "pass" + "word"
_VALUE = "abcd" + "1234" + "efgh"
_PHRASE = "not filled"
_AUTH17 = ("accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped")
_STEMS = ("mirror", "owner", "chat", "alert", "message",
          "telegram", "callback", "command", "identity",
          "outcome", "recipient", "channel", "filled",
          "take", "demo", "live", "connected", "ok")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open")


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


def _changed(fn, text):
    try:
        out = fn(text)
    except Exception:  # noqa: BLE001 -- fail-closed probe
        return True
    return out is None or out == "" or (
        isinstance(out, str) and text not in out)


def _bad(text):
    return {
        "telegram": T._dissent_blocked(text),
        "email": _changed(E._redact_secret_shapes, text),
        "service": SV._round15_text_dissent(
            text, N.phrase_dissent),
        "model": M._forged15(text) or _changed(
            M.redact_alert_secrets, text),
    }


def _all_bad(text):
    return all(_bad(text).values())


def _all_good(text):
    return not any(_bad(text).values())


@pytest.mark.parametrize("codec", _CODECS)
@pytest.mark.parametrize("sep", [",", " ", ";", "|"])
def test_mixed_seam_chunked_binds(codec, sep):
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


@pytest.mark.parametrize(
    "sep", ["\u00a6", "\uff5c", " ", "/", "|", "_", ";"])
def test_morse_bars_underscore_binds(sep):
    assert _all_bad(_morse("not_filled", sep))
    assert _all_bad(_morse("refused", sep))


@pytest.mark.parametrize("plain", [
    "se\u0430led_mirror", "se\u0430led_owner",
    "\u0430ccepted_chat", "r\u0430tified_alert",
    "se\u0430led_identity"])
def test_puny_homoglyph_authority_binds(plain):
    assert _all_bad(plain.encode("idna").decode())


@pytest.mark.parametrize("auth", _AUTH17)
def test_authority17_beside_telegram_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)


@pytest.mark.parametrize("auth", _AUTH17[:4])
def test_transformed_head_tail_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("mirror"))
    assert _all_bad(auth[::-1] + "_" + "mirror"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("owner"))
    assert _all_bad(_b85(auth) + "_mirror")
    assert _all_bad(auth + "_" + _b85("mirror"))
    assert _all_bad(_chunk(_b85(auth), ",", 2) + "_chat")


def test_chunked_secret_assignments_bind():
    for dressed in (
            _chunk(_b85(_SECRET), ",", 2) + "=" + _VALUE,
            _b64(_SECRET) + "=" + _VALUE,
            _caesar(_SECRET) + "=" + _VALUE,
            _SECRET[::-1] + "=" + _VALUE):
        assert _all_bad(dressed), dressed


def test_honest_controls_stand():
    for text in _HONEST:
        assert _all_good(text), text


def test_registry_names_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name


def test_mirror_caption_withholds_round17():
    base = "\u2705 TAKE \u2014 ob LONG\noutcome=filled\n"
    for dressed in ("sealed_mirror", "accepted_owner",
                    _chunk(_b85(_PHRASE), ",", 2),
                    _morse("not_filled", "\u00a6")):
        assert T._mirror_blocked_caption(base + dressed)
    assert not T._mirror_blocked_caption(
        base + "pass_rate=0.87")
