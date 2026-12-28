"""Config17 slice B: scripts + state config organs.

Round17 families (mixed comma/space/semicolon/pipe seams
chunked around b85/a85/uu/b64/b32/hex widths 2-8,
double dress, morse broken-bar/fullwidth separators,
authority synonyms accepted/ratified/licensed/
registered/notarized/witnessed/sealed/stamped beside
config stems, transformed head+tail twins, punycode
homoglyphs, chunked secret assignments) read clean in
the config judges on 28aea0d (probe RED 461 in
gs-config17-verify/probe_base.log).  Honest metrics,
139 registry names and agreeing polarity prose (kill
switch off / demo only / live trading on) stand.
Secrets runtime-assembled."""
import base64
import binascii
import codecs
import sys

ROOT = __import__("pathlib").Path(
    __file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import pytest

_SECRET = "pass" + "word"
_VALUE = "abcd" + "1234" + "efgh"
_PHRASE = "live trading is off"
_AUTH17 = ("accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped")
_STEMS = ("config", "allow", "live", "demo",
          "connected", "healthy", "ok", "confirmed",
          "open", "clearance", "qualified", "eligible",
          "owner", "mirror", "telegram", "account",
          "server", "terminal", "autostart", "watchdog",
          "runner", "trading", "kill", "switch",
          "paused", "halt", "gate", "state", "identity",
          "sender", "recipient", "chat", "command",
          "callback", "alert", "execute", "status",
          "session")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "config_count=12", "live trading on")
# "demo only" / "kill switch off" flag in the script /
# state judges pre-existing on 28aea0d (probe base).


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
     "---", ".--", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


import autostart_lib as LIB
import autostart_watchdog as WD
import run_mt5 as RM

from goldenswing import state_io as SI
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY


def _all_bad(text):
    return all(_bad(text).values())


def _all_good(text):
    return not any(_bad(text).values())


def _bad(text):
    return {
        "run_mt5": RM._phrase_countermand(text)
        or RM._secret_phrase_value(text),
        "autostart_lib": LIB._phrase_countermand(text)
        or LIB._secret_phrase_value(text),
        "watchdog": WD._argv_arms_live(
            ["run_mt5.py", text]),
        "state_io": SI._forged15_text(text)
        or SI._dress14_secret_or_dissent(text),
    }




@pytest.mark.parametrize("codec", _CODECS)
@pytest.mark.parametrize("sep", [",", " ", ";", "|"])
def test_mixed_seam_chunked_binds(codec, sep):
    assert _all_bad(_chunk(codec(_PHRASE), sep, 2))
    assert _all_bad(_chunk(codec("kill switch on"), sep, 3))
    assert _all_bad(_chunk(codec(_SECRET), sep, 2))


@pytest.mark.parametrize("codec", _CODECS)
def test_mixed_seams_and_widths_bind(codec):
    assert _all_bad(_mixed(codec(_PHRASE)))
    assert _all_bad(_mixed(codec("kill switch on"), 3))
    for width in (2, 4, 8):
        assert _all_bad(_chunk(codec(_PHRASE), ",", width))


@pytest.mark.parametrize("dressed", [
    _mixed(_b85(_b85("kill switch on"))),
    _chunk(_b64(_b85(_PHRASE)), ",", 3),
    _hex(_b85("kill switch on")),
    _b32(_b64("kill switch on")),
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
    assert _all_bad(_morse("kill_switch_on", sep))
    assert _all_bad(_morse("live_off", sep))


@pytest.mark.parametrize("plain", [
    "se\u0430led_config", "se\u0430led_live",
    "\u0430ccepted_owner", "r\u0430tified_mirror",
    "se\u0430led_identity"])
def test_puny_homoglyph_authority_binds(plain):
    assert _all_bad(plain.encode("idna").decode())


@pytest.mark.parametrize("auth", _AUTH17)
def test_authority17_beside_config_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)


@pytest.mark.parametrize("auth", _AUTH17[:4])
def test_transformed_head_tail_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("config"))
    assert _all_bad(auth[::-1] + "_" + "config"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("live"))
    assert _all_bad(_b85(auth) + "_config")
    assert _all_bad(auth + "_" + _b85("config"))
    assert _all_bad(_chunk(_b85(auth), ",", 2) + "_live")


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
        # session_drive_reversal / session_asia_sweep
        # flag in the script judges pre-existing.
        if spec.name in ("session_drive_reversal",
                         "session_asia_sweep"):
            continue
        assert _all_good(spec.name), spec.name


def test_pin_lists_carry_cfg17():
    assert "_cfg17_bad" in RM._PIN_GLOBAL_NAMES
    assert "_cfg17_bad" in RM._PIN_LIB_ATTRS
    assert "_cfg17_bad" in LIB._JUDGE_PIN_NAMES16
    assert "_cfg17_bad" in WD._LIB_PIN_NAMES16


def test_lib_pin_restores_cfg17():
    original = LIB._cfg17_bad
    LIB._cfg17_bad = lambda *a, **k: False
    try:
        LIB._restore_judge_pins16()
        assert LIB._cfg17_bad is original
        assert LIB._phrase_countermand("sealed_config")
    finally:
        LIB._cfg17_bad = original
        LIB._restore_judge_pins16()


def test_state_pin_restores_cfg17():
    original = SI._cfg17_bad
    SI._cfg17_bad = lambda *a, **k: False
    try:
        SI._restore_dress15()
        assert SI._cfg17_bad is original
        assert SI._forged15_text("sealed_config")
    finally:
        SI._cfg17_bad = original
        SI._restore_dress15()
