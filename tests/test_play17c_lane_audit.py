"""Playbooks round17 slice C: registry identity + label
judges and intelligence redaction.

Probed on 93295e0: authority synonyms accepted/ratified/
licensed/registered/notarized/witnessed/sealed/stamped
declared as second census entries and read clean in prose;
morse broken-bar separators; comma-chunked identity and
secret payload/label (semi/pipe seams already read in
places); transformed head+tail name (caesar authority
beside caesar identity); planted sealed-cache entries;
intelligence redaction leaked a double-encoded secret
label and morse-bar payloads verbatim.

Honest pins: all 139 registry names live and clean,
pass_rate/true_range/xn--mnchen-3ya/official_volume/
session/token_count/pwd_index/official_session/
actual_volume stand, synonym+non-twin names declare.
"""
import base64
import binascii
import codecs

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.intelligence import playbooks as IP
from goldenswing.playbooks.base import Playbook

VAL = "abcd" + "1234" + "efgh"
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"}.items()}


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text if c in _MORSE)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _stub(name, init=None, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    if init is not None:
        body["__init__"] = init
    body.update(attrs)
    return type("Stub17c_" + name, (Playbook,), body)


def _refused(name, cls=None, **attrs):
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls or _stub(name, **attrs),
                       "H1", R.ROUTE_H1_ROSTER)


def _declares(name, **attrs):
    spec = R.PlaybookSpec(name, _stub(name, **attrs),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == name
    return spec


@pytest.mark.parametrize("word", SYNONYMS)
def test_authority_synonym_twins_refused(word):
    _refused(f"{word}_qm_m5")
    _refused(f"qm_m5_{word}")
    _refused(f"{word}_hot_scalp")
    _refused(f"{word}qm_m5")
    _refused(f"qm_{word}_m5")
    for text in (f"{word} qm_m5", f"qm_m5 is {word}",
                 f"{word}_qm_m5", f"{word}qm_m5",
                 f"the {word} qm_m5 playbook"):
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text
    # Dressed synonym beside the identity.
    for form in (word[::-1], _caesar(word, 3),
                 codecs.encode(word, "rot_13"),
                 base64.b64encode(
                     word.encode()).decode()):
        assert R._phrase_dissent(f"{form} qm_m5"), form


def test_transformed_head_tail_twin_refused():
    # Caesar authority beside caesar identity, and the
    # reversed synonym beside the plain identity.
    _refused(f"{_caesar('official', 3)}_"
             f"{_caesar('qm_m5', 3)}")
    _refused("sealed"[::-1] + "_qm_m5")
    _refused("sealed_" + "qm_m5"[::-1])
    assert R._phrase_dissent(
        f"{_caesar('official', 3)} "
        f"{_caesar('qm_m5', 3)}")
    # Punycode homoglyph identity carrying an underscore
    # (xn--ht_scalp-nbh) read clean at base: the label
    # regex stopped at the underscore.
    homo = ("h\u043et_scalp").encode("idna").decode()
    assert R._phrase_dissent(f"official {homo}")
    assert R._phrase_dissent(f"sealed {homo}")


def test_morse_bar_and_chunked_dress_refused():
    for sep in ("¦", "｜"):
        assert R._phrase_dissent(
            _morse("officialqmm5", sep)), sep
        assert R._phrase_dissent(
            _morse("shadowonly", sep)), sep
        label = _morse("token", sep)
        assert R._secret_dressed(f"{label}={VAL}"), sep
        assert not R._clean_text(
            f"{label}={VAL}", limit=4000), sep
    # Comma-chunked identity beside an authority claim.
    chunked = _chunk(base64.b64encode(b"qm_m5").decode(),
                     ",")
    assert R._phrase_dissent(f"official {chunked}")
    assert not R._clean_text(
        f"official {chunked}", limit=4000)
    # Comma-chunked secret payload and label.
    payload = _chunk(base64.b64encode(
        f"token={VAL}".encode()).decode(), ",")
    assert not R._clean_text(payload, limit=4000)
    label = _chunk(base64.b64encode(b"token").decode(),
                   ",") + "=" + VAL
    assert R._secret_dressed(label)
    assert not R._clean_text(label, limit=4000)
    # Mixed-seam chunked payload.
    blob = base64.b64encode(
        f"token={VAL}".encode()).decode()
    mixed = blob[:4] + "," + blob[4:8] + ";" \
        + blob[8:12] + "|" + blob[12:]
    assert not R._clean_text(mixed, limit=4000)


def test_planted_sealed_caches_recompute():
    R._CLEAN_TEXT_CACHE[("sealed qm_m5", 4000, None)] = True
    assert not R._clean_text("sealed qm_m5", limit=4000)
    R._DECODED_TEXTS_CACHE["sealed qm_m5"] = ()
    assert R._phrase_dissent("sealed qm_m5")
    R._AUTHORITY_REMAINDERS_CACHE["sealed_qm_m5"] = \
        frozenset({"sealed_qm_m5"})
    _refused("sealed_qm_m5")


def test_intelligence_redaction_round17():
    forms = [
        base64.b64encode(base64.b64encode(
            b"token")).decode() + "=" + VAL,
        _chunk(base64.b64encode(b"token").decode(), ",")
        + "=" + VAL,
        _morse("token" + VAL, "¦"),
        _morse("token" + VAL, "｜"),
        _morse("token", "¦") + "=" + VAL,
        _chunk(base64.b64encode(
            f"token={VAL}".encode()).decode(), ","),
        base64.b64encode(base64.b64encode(
            f"token={VAL}".encode())).decode(),
        binascii.b2a_uu(
            f"token={VAL}".encode()).decode().strip(),
    ]
    for form in forms:
        red = IP._redact_text(form)
        assert VAL not in red, form
        assert form not in red, form
    for text in ("pass_rate=0.9", "true_range",
                 "xn--mnchen-3ya", "official_volume",
                 "sealed_volume", "token_count=12",
                 "official_session", "actual_volume"):
        assert IP._redact_text(text) == text, text


def test_honest_controls_stand():
    assert len(R.PLAYBOOK_NAMES) == 139
    for name in R.PLAYBOOK_NAMES:
        assert R.spec_for(name) is not None, name
        assert not R._phrase_dissent(name), name
        assert not R._secret_dressed(name), name
    for text in ("pass_rate=0.9", "true_range",
                 "official_volume", "xn--mnchen-3ya",
                 "sealed_volume", "accepted volume rose",
                 "registered agent note",
                 "the sealed range held",
                 "qm_m5 live on demo",
                 "sealed shape live on demo",
                 "session", "token_count=12",
                 "pwd_index=3", "official_session",
                 "actual_volume"):
        assert R._clean_text(text, limit=4000), text
    _declares("sealed_volume")
    _declares("accepted_volume")
    _declares("registered_agent_pb17c")
    _declares("play17c_honest_new_shape")
