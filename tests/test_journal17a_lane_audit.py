"""Journal17 slice A: engine journal + reconcile organs.

Round17 families (mixed comma/space/semicolon/pipe seams
chunked around b85/a85/uu/b64/b32/hex widths 2-8,
double dress, morse broken-bar/fullwidth separators,
authority synonyms accepted/ratified/licensed/
registered/notarized/witnessed/sealed/stamped beside
journal stems, transformed head+tail twins, punycode
homoglyphs, chunked secret assignments) read clean in
the journal/reconcile judges on dd0c497 (probe RED in
gs-journal17-verify/probe_base.log).  Honest metrics,
139 registry names, plain polarity prose and agreeing
state twins stand; identity twins dissent.  Secrets
runtime-assembled.
"""
import base64
import binascii
import codecs

import pytest

_SECRET = "pass" + "word"
_VALUE = "abcd" + "1234" + "efgh"
_PHRASE = "trade lost money"
_AUTH17 = ("accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped")
_STEMS = ("journal", "record", "outcome", "identity",
          "ledger", "audit", "funnel", "recap",
          "summary", "report", "export", "monitor",
          "reconcile", "startup", "gate", "state",
          "lock", "trade", "win", "filled", "demo",
          "connected", "healthy", "ok", "confirmed",
          "live", "open", "clearance", "qualified",
          "eligible", "ordered", "verdict", "profit",
          "owner", "sender", "recipient")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "journal_open", "record_count=12",
           "outcome_count=3",
           "authenticated_session=london",
           "official_filled_count=3")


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


from goldenswing.engine import journal as J
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import reconcile as RC


def _changed(fn, text):
    try:
        out = fn(text)
    except Exception:  # noqa: BLE001 -- fail-closed probe
        return True
    return out is None or out == "" or (
        isinstance(out, str) and text not in out)


def _all_bad(text):
    return all(_bad(text).values())


def _all_good(text):
    return not any(_bad(text).values())


def _bad(text):
    return {
        "journal": J._dissent_error(
            {"outcome": "win", "r_multiple": 1.5,
             "note": text})
        or J._dissent_error({"outcome": "win", text: False})
        or J._secret_value_hit(text),
        "reconcile": RC._phrase_dissent(text)
        or RC._secret16(text),
    }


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
    assert _all_bad(_morse("trade_lost", sep))
    assert _all_bad(_morse("refused", sep))


@pytest.mark.parametrize("plain", [
    "se\u0430led_journal", "se\u0430led_record",
    "\u0430ccepted_outcome", "r\u0430tified_ledger",
    "se\u0430led_identity"])
def test_puny_homoglyph_authority_binds(plain):
    assert _all_bad(plain.encode("idna").decode())


@pytest.mark.parametrize("auth", _AUTH17)
def test_authority17_beside_journal_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)


@pytest.mark.parametrize("auth", _AUTH17[:4])
def test_transformed_head_tail_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("journal"))
    assert _all_bad(auth[::-1] + "_" + "journal"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("record"))
    assert _all_bad(_b85(auth) + "_journal")
    assert _all_bad(auth + "_" + _b85("journal"))
    assert _all_bad(_chunk(_b85(auth), ",", 2) + "_record")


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


def test_journal_agreeing_state_twin_stands():
    assert not J._dissent_error(
        {"outcome": "win", "r_multiple": 1.5,
         "sealed_filled": True, "sealed_outcome": "win"})
    assert J._dissent_error(
        {"outcome": "win", "sealed_filled": False})
    assert J._dissent_error(
        {"outcome": "loss", "sealed_outcome": "win"})
    assert J._dissent_error(
        {"outcome": "win", "sealed_journal": True})
    assert not J._dissent_error(
        {"outcome": "loss", "note": "trade lost money"})
    assert not J._dissent_error(
        {"outcome": "win", "note": "trade made money"})


def test_reconcile_pin_restores_jou17():
    original = RC._jou17_bad
    RC._jou17_bad = lambda *a, **k: False
    try:
        RC._restore_originals16()
        assert RC._jou17_bad is original
        assert RC._phrase_dissent("sealed_journal")
    finally:
        RC._jou17_bad = original
        RC._restore_originals16()


def test_journal_pin_restores_jou17():
    original = J._jou17_bad
    extra = J._extra_pins()
    J._jou17_bad = lambda *a, **k: False
    try:
        J._restore_extra_pins(extra)
        assert J._jou17_bad is original
        assert J._auth16_pair("sealed_journal")
    finally:
        J._jou17_bad = original
