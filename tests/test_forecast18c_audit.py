"""Forecast round18 slice C: features own pipeline.

Mixed/varying seams, chunk-reversed, transform-of-
encoded, qp/hex-pair/codepoint, doubled/skeleton/
pig-latin/letter-spaced, morse new separators and
underscore code state the down they spell; authority-18
synonyms beside a stem (honest beside volume/agent/
session/range), dressed authority beside a plain stem,
secret label dress, planted old-formula cache and the
feature-frame consumption path.  Honest pass_rate/
decreed_volume/sworn_session/xn--mnchen-3ya and the
139 registry names stand.  Secrets runtime-assembled.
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


from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.forecast import features as F


def test_round18_forms_state_down():
    forms = _forms("down")
    missing = [f for f in forms
               if "down" not in F._compacts16(f)]
    assert missing == []
    # Double dress, both layers seamed.
    inner = _chunk(base64.b85encode(b"down").decode(), "~")
    outer = _chunk(base64.b64encode(
        inner.encode()).decode(), "*")
    assert "down" in F._compacts16(outer)


def test_authority18_and_honest_neighbours():
    for syn in _AUTH18:
        assert F._auth16(F._compact16(f"{syn}_direction")), syn
        assert F._auth16(F._compact16(f"{syn}direction")), syn
        assert F._phrase16(f"{syn}_direction"), syn
        assert F._honest16(f"{syn}_volume"), syn
        assert F._honest16(f"{syn}_agent"), syn
        assert not F._secret16(f"{syn}_volume"), syn
        assert not F._phrase16(f"{syn}_volume"), syn
        assert not F._phrase16(f"{syn}_agent"), syn
        assert not F._phrase16(f"{syn}_session"), syn
        assert not F._phrase16(f"{syn}_range"), syn


def test_dressed_authority_phrase():
    for form in _forms("decreed"):
        assert F._phrase16(f"{form}_direction"), form


def test_secret_label_dress():
    for text in _secrets():
        assert F._secret16(text), text[:44]


def test_planted_old_formula_cache_never_mints():
    saved = dict(F._DECODE_CACHE16)
    try:
        key = _chunk(base64.b85encode(b"down").decode(), "~")
        val = set()
        F._DECODE_CACHE16[key] = (
            val, hash((id(F._CACHE_SEAL16), key, repr(val))))
        assert "down" in F._decode16(key) or \
            "down" in F._compacts16(key)
        F._DECODE_CACHE16[key] = frozenset()
        assert "down" in F._compacts16(key)
    finally:
        F._DECODE_CACHE16.clear()
        F._DECODE_CACHE16.update(saved)


def test_honest_and_registry_stand():
    for text, honest in (
            ("pass_rate=0.87", True),
            ("decreed_volume", True),
            ("sworn_session", True),
            ("guaranteed_range", True),
            ("sealed_volume", True),
            ("registered_agent", True),
            ("xn--mnchen-3ya", True),
            ("volume rose, session open", False)):
        assert not F._secret16(text), text
        assert F._honest16(text) is honest, text
        assert not F._phrase16(text), text
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not F._phrase16(name), name
        assert not F._secret16(name), name


def _state():
    return NS(
        close=4000.0, atr=10.0, index=0, bias=1,
        trend="up", structure_event_age=1,
        last_structure_event=None, trend_since=0,
        sweep_age=1, last_sweep=None, pools_above=[],
        pools_below=[], bull_disp_3=0.0, bear_disp_3=0.0,
        bull_disp_age=1, bear_disp_age=1, active_fvgs=[],
        active_obs=[], eq_position=0.0, zone="discount",
        range_high=4100.0, range_low=3900.0,
        atr_percentile=50.0, vol_regime="normal",
        momentum=0.0, body_ratio=0.0, daily_bias=1,
        daily_trend="up", session="london",
        killzone=False, session_high=4100.0,
        session_low=3900.0, features=None, timestamp=None)


def _opinions():
    return pd.DataFrame(
        {"det_score": [50.0], "det_dir": [1],
         "det_sweep": [0.0], "session_high": [4100.0]})


def test_feature_frame_consumption():
    assert len(F.build_feature_frame(
        [_state()], _opinions())) == 1
    for col in (
            "decreed_direction", "sworn_direction",
            "bonded_direction",
            _chunk(base64.b85encode(b"down").decode(), "~"),
            _morse("down", "~"),
            _secrets()[0]):
        dressed = _opinions()
        dressed[col] = [1]
        with pytest.raises(ValueError):
            F.build_feature_frame([_state()], dressed)
    for col, val in (("decreed_volume", [12.0]),
                     ("sworn_session", ["x"]),
                     ("pass_rate", [0.9]),
                     ("note", ["xn--mnchen-3ya"]),
                     ("note", ["volume rose, session open"])):
        honest = _opinions()
        honest[col] = val
        assert len(F.build_feature_frame(
            [_state()], honest)) == 1, col
