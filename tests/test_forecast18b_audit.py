"""Forecast round18 slice B: labels own pipeline.

Mixed/varying seams, chunk-reversed, transform-of-
encoded, qp/hex-pair/codepoint, doubled/skeleton/
pig-latin/letter-spaced, morse new separators and
underscore code, authority-18 synonyms beside a
direction stem (glued and bare), dressed authority
beside a plain stem, secret label dress, nested
object/dict dissent and planted old-formula / _fc18
caches.  Honest pass_rate/token_count/decreed_volume/
sworn_session/guaranteed_range/xn--mnchen-3ya/session
prose and the 139 registry names stand.  Secrets are
runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs


def _j(*parts):
    return "".join(parts)


_SEC = _j("hun", "ter", "2xyz", "99")
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz0123456789",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "-----",
     ".----", "..---", "...--", "....-", ".....",
     "-....", "--...", "---..", "----."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcba"
    "ZYXWVUTSRQPONMLKJIHGFEDCBA")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalnum())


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
    out = []
    i = k = 0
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


_ENC = {"b64": lambda w: base64.b64encode(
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
            w.encode()).decode().strip()}


def _forms(stem):
    """Round18 dress, sampled every 3rd (judgment18
    shape): mixed/varying seams ~*#/:., chunk-reversed,
    transform-of-encoded, qp/hex-pair/0x/codepoint,
    doubled/skeleton/pig-latin/letter-spaced, morse
    ~*#:\\ + underscore, punycode homoglyph."""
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
    return [f for i, f in enumerate(out.values())
            if i % 3 == 0]


def _secrets():
    payload = f"pass={_SEC}"
    out = []
    for enc in _ENC.values():
        blob = enc(payload)
        out.append(_mixed(blob, ("~", "*", "#")))
        out.append(",".join(_chunk(blob).split(",")[::-1]))
        out.append(_mixed_width(blob))
    out.append(_caesar(_ENC["b64"](payload)))
    out.append(_ENC["b64"](payload)[::-1])
    out.append(_rot47(_ENC["b64"](payload)))
    for form in _forms("password"):
        out.append(form + "=" + _SEC)
    for auth in _AUTH18:
        out.append(f"{auth}_pass={_SEC}")
    return out


_HONEST = (
    "pass_rate=0.87", "pwd_index=3", "token_count=42",
    "true_range", "real_volume", "official_volume",
    "sealed_volume", "registered_agent", "decreed_volume",
    "sworn_session", "guaranteed_range", "xn--mnchen-3ya",
    "session_open", "volume rose, session open",
    "sealed volume held, registered agent note",
    "decreed volume held", "sworn session note")


import hashlib

from goldenswing.forecast import labels as L


def test_authority18_beside_direction():
    for syn in _AUTH18:
        assert L._auth_stem16(f"{syn}_direction"), syn
        assert L._auth_stem16(f"{syn}direction"), syn
        assert L._auth_stem16(f"{syn} direction"), syn
        assert L._auth_stem16(f"direction_{syn}"), syn
        assert L._auth_stem16(f"{syn}_decision"), syn
        assert L._auth_stem16(f"{syn}_live"), syn
        # Honest telemetry beside the same synonym stands.
        assert not L._auth_stem16(f"{syn}_volume"), syn
        assert not L._auth_stem16(f"{syn}_agent"), syn
        assert not L._auth_stem16(f"{syn}_session"), syn
        assert not L._auth_stem16(f"{syn}_range"), syn
        assert not L._secret16(f"{syn}_volume=3"), syn
        assert not L._dissent16(f"{syn}_volume", {"down"}), syn


def test_round18_dissent_and_birth():
    for form in _forms("down"):
        assert L._dissent16(form, {"down"}), form
    for form in _forms("72h"):
        assert "72h" in L._birth_plains16(form), form


def test_dressed_authority_and_nested():
    for form in _forms("decreed"):
        assert L._auth_stem16(f"{form}_direction"), form

    class Nested:
        pass

    obj = Nested()
    obj.decreed_direction = -1
    assert L._nested_dissent16({"meta": obj}, {"down"})
    assert L._nested_dissent16(
        {"meta": {"decreed_direction": -1}}, {"down"})
    assert L._nested_dissent16(
        {"meta": {"inner": {"sworn_decision": "reject"}}},
        {"down"})
    assert L._nested_dissent16({"meta": [obj]}, {"down"})
    # Honest nested telemetry stands.
    assert not L._nested_dissent16(
        {"meta": {"decreed_volume": 3,
                  "sworn_session": "x"}}, {"down"})
    assert not L._nested_dissent16(
        {"meta": {"pass_rate": 0.87, "token_count": 42,
                  "note": "xn--mnchen-3ya"}}, {"down"})


def test_secret_label_dress():
    for secret in _secrets():
        assert L._secret16(secret), secret


def test_planted_caches_do_not_mint_or_hide():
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
        L._IDENT_CACHE16["decreed_direction"] = (
            ids,
            hashlib.sha256(
                "\x00".join(sorted(ids)).encode()
            ).hexdigest())
        assert L._auth_stem16("decreed_direction")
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


def test_registry_names_stand():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not L._auth_stem16(name), name
        assert not L._dissent16(name, {"down"}), name
        assert not L._secret16(name), name
