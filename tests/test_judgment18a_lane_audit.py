"""Judgment round18 slice A audit: core + brain.

Round17 closed comma dress and the first authority
synonyms.  The non-consumption probed on a52218cd
was: mixed/varying seams (~*#/:.), chunk-reversed,
transform-of-encoded (caesar/atbash/reversed/
rot13-b85/rot47), qp/hex-pair/0x/codepoint groups,
doubled/skeleton/pig-latin/letter-spaced and morse
~*#:\\ + underscore dress of confluence/abstain/
down/take, dressed authority-18 beside direction/
side/decision, and secret label dress.  Honest
pass_rate/pwd_index/token_count/true_range/real/
official/sealed/decreed volume, sworn_session,
guaranteed_range, registered_agent, xn--mnchen-3ya,
session_open, comma prose, agreeing authority twin
(stands, never mints) and registry 139 stand.
Fake credential only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs

SECRET = bytes([
    122, 120, 57, 113, 45, 52, 56, 49, 53, 45, 119, 111,
    98, 98, 108, 101]).decode()
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled",
          "pledged", "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-",
    "..-", "...-", ".--", "-..-", "-.--", "--.."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _chunk(text, sep=",", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=(",", ";", "|"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = [",", ";", "|", "~"]
    out, i, k = [], 0, 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else
        chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_ENC = {
    "b64": lambda w: base64.b64encode(
        w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(
        w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(
        w.encode()).decode(),
    "a85": lambda w: base64.a85encode(
        w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(
        w.encode()).decode().strip(),
}


def _forms(stem):
    """Round18 dress families, sampled every third."""
    out = {}
    for name, enc in _ENC.items():
        blob = enc(stem)
        out[name + "-mixed"] = _mixed(blob)
        out[name + "-mixed3"] = _mixed(blob, width=3)
        out[name + "-mixed~*#"] = _mixed(
            blob, ("~", "*", "#"))
        out[name + "-mixed/:."] = _mixed(
            blob, ("/", ":", "."))
        out[name + "-width"] = _mixed_width(blob)
        out[name + "-chunkrev"] = ",".join(
            _chunk(blob).split(",")[::-1])
        for sep in "~*#":
            out[name + "-chunk" + sep] = _chunk(blob, sep)
    b64 = _ENC["b64"](stem)
    out["caesar-b64"] = _caesar(b64)
    out["atbash-b64"] = b64.translate(_ATBASH)
    out["rev-b64"] = b64[::-1]
    out["rot13-b85"] = codecs.encode(
        _ENC["b85"](stem), "rot_13")
    out["rot47-b64"] = _rot47(b64)
    out["caesar-hex"] = _caesar(_ENC["hex"](stem))
    out["qp"] = "".join(f"={ord(c):02x}" for c in stem)
    out["hexpair:"] = ":".join(
        f"{ord(c):02x}" for c in stem)
    out["hexpair-"] = "-".join(
        f"{ord(c):02x}" for c in stem)
    out["0xhex"] = "0x" + _ENC["hex"](stem)
    out["dec"] = " ".join(str(ord(c)) for c in stem)
    out["dec,"] = ",".join(str(ord(c)) for c in stem)
    out["bin"] = " ".join(f"{ord(c):08b}" for c in stem)
    out["oct"] = " ".join(f"{ord(c):o}" for c in stem)
    out["doubled"] = "".join(c * 2 for c in stem)
    out["skeleton"] = "".join(
        c for c in stem if c not in "aeiou") or stem
    out["piglatin"] = stem[1:] + stem[0] + "ay"
    out["letterspaced_"] = "_".join(stem)
    out["letterspaced."] = ".".join(stem)
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
    for i, c in enumerate(stem):
        if c in table:
            out["puny"] = (stem[:i] + table[c]
                           + stem[i + 1:]).encode(
                               "idna").decode()
            break
    for sep in ("~", "*", "#", ":", "\\"):
        out["morse" + sep] = _morse(stem, sep)
    out["morse-underscore"] = _morse(
        stem, "~").replace("-", "_")
    return [form for i, form in enumerate(out.values())
            if i % 3 == 0]


def _secret_forms():
    payload = f"pass={SECRET}"
    out = []
    for enc in _ENC.values():
        blob = enc(payload)
        out.append(_mixed(blob, ("~", "*", "#")))
        out.append(",".join(
            _chunk(blob).split(",")[::-1]))
        out.append(_mixed_width(blob))
    out.append(_caesar(_ENC["b64"](payload)))
    out.append(_ENC["b64"](payload)[::-1])
    out.append(_rot47(_ENC["b64"](payload)))
    for form in _forms("password"):
        out.append(form + "=" + SECRET)
    for auth in AUTH18:
        out.append(f"{auth}_pass={SECRET}")
    return out


import json

from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_brain as B
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]


def _verdict(reads, cand=None, **kw):
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw),
        dict(CAND) if cand is None else cand)
    json.dumps(verdict, allow_nan=False)
    return verdict


def test_round18_dressed_confluence_never_mints():
    for form in _forms("confluence"):
        assert "confluence" in J._dress_canons(form), form
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   (form, -1, "d")])
        assert verdict["decision"] == "abstain", form
    verdict = _verdict(
        [("displacement", 1, "x"),
         (_forms("confluence")[0], 1, "y")])
    assert verdict["decision"] == "abstain"


def test_authority18_beside_judgment_stems():
    for auth in AUTH18:
        for stem, value in (("direction", -1),
                            ("side", "short"),
                            ("decision", "abstain")):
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


def test_dressed_authority18_twins():
    for form in _forms("decreed"):
        cand = dict(CAND)
        cand[f"{form}_direction"] = -1
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", form
    cand = dict(CAND)
    cand[f"{_caesar('decreed')}_"
         f"{_caesar('direction')}"] = -1
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"


def test_round18_secret_never_journals():
    for text in _secret_forms():
        assert SECRET not in J._redact_secrets(text), \
            text[:40]
        assert B._SECRET_TEXT.search(
            B._decode_encoded(text)), text[:40]


def test_brain_round18_dress():
    for word in ("abstain", "down", "take"):
        for form in _forms(word):
            assert B._dressed_text(form) == word, form


def test_nested_authority18_stored_claims():
    class Nested:
        pass

    nested = Nested()
    nested.decreed_direction = -1
    cand = dict(CAND, meta=nested)
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"
    cand = dict(CAND, meta={"decreed_volume": 3,
                            "sworn_session": "london"})
    assert _verdict(SUP, cand=cand)["decision"] == "take"


def test_honest_controls_and_registry():
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "official_volume", "real_volume",
                   "sealed_volume", "decreed_volume",
                   "sworn_session", "guaranteed_range",
                   "registered_agent",
                   "xn--mnchen-3ya", "session_open",
                   "volume rose, session open",
                   "decreed volume held"):
        assert J._redact_secrets(honest) == honest, honest
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert J._redact_secrets(name) == name, name
