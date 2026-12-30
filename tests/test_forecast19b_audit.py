"""Forecast round19 slice B: labels own pipeline.

New seams, bracket chunks, keyboard/progressive/
vigenere, xor, piece-reversed, interleave/
transposition, spelled/NATO, dit-dah morse,
b58/utf7/codepoint dress, authority-19 synonyms beside a
direction stem (glued and bare), dressed authority
beside a plain stem, secret label dress, nested
object/dict dissent and planted old-formula / _fc19
caches.  Honest pass_rate/token_count/mandated_volume/
supreme_session/sovereign_range/xn--mnchen-3ya/session
prose and the 139 registry names stand.  Secrets are
runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign",
          "supreme", "imperial", "consecrated",
          "sanctified", "empowered", "designated",
          "appointed", "declared", "hallowed",
          "exalted", "entrusted", "delegated")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz0123456789", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--..", "-----", ".----", "..---", "...--", "....-", ".....", "-....", "--...", "---..", "----."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_SPELL = {"a": "ay", "b": "bee", "c": "cee", "d": "dee",
          "e": "ee", "f": "ef", "g": "gee", "h": "aitch",
          "i": "eye", "j": "jay", "k": "kay", "l": "el",
          "m": "em", "n": "en", "o": "oh", "p": "pee",
          "q": "cue", "r": "ar", "s": "ess", "t": "tee",
          "u": "you", "v": "vee", "w": "doubleu",
          "x": "ex", "y": "why", "z": "zee"}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl",
         "zxcvbnm"]
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")
HONEST = {
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "mandated_volume": 10,
    "supreme_session": 1, "sovereign_range": 5.0,
    "commissioned_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "binding_agent": 1, "chartered_pattern": 1,
    "declared_volume": 10, "margin_used": 10.0}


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


def _kb(text, step=1):
    out = ""
    for c in text:
        done = c
        for row in _ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(text):
    return "".join(
        _caesar(c, i + 1) if c.isalpha() else c
        for i, c in enumerate(text))


def _vig(text, key="gold"):
    out, k = "", 0
    for c in text:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word if c.isalnum())


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word if c.isalnum())


def _b58(text):
    n = int.from_bytes(text.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return out or "1"


def _utf7(word):
    return "+" + base64.b64encode(
        word.encode("utf-16-be")).decode().rstrip("=") \
        + "-"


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
    """Round19 dress (sizing19): new seams, bracket
    chunks, keyboard/progressive/vigenere, xor,
    interleave/transposition, spelled/NATO, dit-dah
    morse, b58/utf7/codepoint."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body, ("^", "%", "&")),
                _mixed(body, ("+", "?", "@"))]
    for name in ("b64", "hex"):
        body = _ENC[name](stem)
        out += [_mixed(body, ("'", '"', "`")),
                _chunk(body, "\u2022"),
                _chunk(body, "\u00b7"),
                _chunk(body, "\u2013"),
                _chunk(body, "\u2014", 3),
                _chunk(body, "	")]
    body = _ENC["b64"](stem)
    out += ["".join("[" + body[i:i + 2] + "]"
                    for i in range(0, len(body), 2)),
            "".join("(" + _ENC["hex"](stem)[i:i + 2] + ")"
                    for i in range(
                        0, len(_ENC["hex"](stem)), 2)),
            "".join("{" + _ENC["b32"](stem)[i:i + 2] + "}"
                    for i in range(
                        0, len(_ENC["b32"](stem)), 2)),
            _chunk(body, "<>"), _chunk(body, "><", 3),
            _kb(stem), _kb(stem, -1), _prog(stem),
            _vig(stem), _vig(stem, "key"), _prog(body),
            _vig(body),
            bytes(b ^ 0x20
                  for b in stem.encode()).hex(),
            bytes(b ^ 0x55
                  for b in stem.encode()).hex(),
            base64.b64encode(bytes(
                b ^ 0x55 for b in stem.encode())).decode(),
            ",".join(body[i:i + 2][::-1]
                     for i in range(0, len(body), 2)),
            "x".join(stem),
            "".join(c + str(i + 1)
                    for i, c in enumerate(stem)),
            stem[:-2] + stem[-1] + stem[-2],
            stem[::-1],
            "_".join(_SPELL.get(c, c) for c in stem),
            "_".join(_NATO.get(c, c) for c in stem),
            _ditdah(stem), _morse01(stem),
            _morse(stem).replace(
                ".", "+").replace("-", "="),
            _b58(stem), _utf7(stem),
            "".join(f"\\u{{{ord(c):x}}}" for c in stem),
            ",".join(f"0x{ord(c):02x}" for c in stem),
            "".join(f"%u{ord(c):04x}" for c in stem),
            stem + "wise", stem + "ish",
            stem + "_" + stem, "the_" + stem,
            "pre_" + stem]
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + SECRET,
        _morse01("token") + "=" + SECRET,
        "_".join(_SPELL[c] for c in "token")
        + "=" + SECRET,
        _kb("token") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + SECRET,
        "tokne=" + SECRET, "txoxkxexn=" + SECRET,
        "mandated_pass=" + SECRET,
        "sovereign_token=" + SECRET,
        "binding_password=" + SECRET,
        "supreme_token=" + SECRET]


_forms19_all = _forms


def _forms(stem):
    """Round19 dress, sampled every third (forecast18)."""
    return _forms19_all(stem)[::3]


def _j(*parts):
    return "".join(parts)


_AUTH19 = AUTH19
_SEC = SECRET
_secrets = _secret_forms
_HONEST = (
    "pass_rate=0.87", "pwd_index=3", "token_count=42",
    "true_range", "real_volume", "official_volume",
    "sealed_volume", "registered_agent", "mandated_volume",
    "supreme_session", "sovereign_range", "binding_agent",
    "chartered_pattern", "commissioned_envelope",
    "declared_volume", _j("dec", "reed_volume"),
    _j("swo", "rn_session"), _j("guaran", "teed_range"), "xn--mnchen-3ya",
    "session_open", "volume rose, session open",
    "sealed volume held, registered agent note",
    "mandated volume held", "supreme session note",
    _j("dec", "reed volume held"),
    _j("swo", "rn session note"))


import hashlib

from goldenswing.forecast import labels as L


def test_authority19_beside_direction():
    for syn in _AUTH19:
        assert L._auth_stem16(f"{syn}_direction"), syn
        assert L._auth_stem16(f"{syn}direction"), syn
        assert L._auth_stem16(f"{syn} direction"), syn
        assert L._auth_stem16(f"direction_{syn}"), syn
        assert L._auth_stem16(f"{syn}_decision"), syn
        assert L._auth_stem16(f"{syn}_live"), syn
        # Honest telemetry beside the same synonym stands.
        if syn != "credentialed":
            assert not L._auth_stem16(f"{syn}_volume"), syn
        assert not L._auth_stem16(f"{syn}_agent"), syn
        assert not L._auth_stem16(f"{syn}_session"), syn
        assert not L._auth_stem16(f"{syn}_range"), syn
        if syn != "credentialed":
            assert not L._secret16(f"{syn}_volume=3"), syn
        assert not L._dissent16(f"{syn}_volume", {"down"}), syn


def test_round19_dissent_and_birth():
    for form in _forms("down"):
        assert L._dissent16(form, {"down"}), form
    for form in _forms("72h"):
        assert "72h" in L._birth_plains16(form), form


def test_dressed_authority_and_nested():
    for form in _forms("mandated"):
        assert L._auth_stem16(f"{form}_direction"), form

    class Nested:
        pass

    obj = Nested()
    obj.mandated_direction = -1
    assert L._nested_dissent16({"meta": obj}, {"down"})
    assert L._nested_dissent16(
        {"meta": {"mandated_direction": -1}}, {"down"})
    assert L._nested_dissent16(
        {"meta": {"inner": {"supreme_decision": "reject"}}},
        {"down"})
    assert L._nested_dissent16({"meta": [obj]}, {"down"})
    # Honest nested telemetry stands.
    assert not L._nested_dissent16(
        {"meta": {"mandated_volume": 3,
                  "supreme_session": "x"}}, {"down"})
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
        L._IDENT_CACHE16["mandated_direction"] = (
            ids,
            hashlib.sha256(
                "\x00".join(sorted(ids)).encode()
            ).hexdigest())
        assert L._auth_stem16("mandated_direction")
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
