"""Forecast17 slice C: features own pipeline.

Round17 births past forecast16c: comma/mixed seams at
widths 2-8 and strip-one-separator chunked b85/a85/uu/
b64/b32/b32hex/hex (and double chunked), morse broken-
bar/fullwidth separators, authority synonyms accepted/
ratified/notarized/witnessed/sealed/stamped beside a
stem, transformed head+tail, punycode homoglyph
identity, and chunked/double/morse-bar/authority-glued
secret labels.  A planted decode-cache entry under the
old hash formula never mints.  Honest pass_rate,
sealed_volume, registered_agent, xn--mnchen-3ya and
comma prose stand.  Secrets are runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace as NS

import pandas as pd
import pytest

import goldenswing.forecast.features as F

SEC = "".join(["hun", "ter2", "xyz99"])  # noqa: FLY002
SYN = ("accepted", "ratified", "licensed", "registered",
       "notarized", "witnessed", "sealed", "stamped")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", "-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _chunk(text, sep, width=4):
    return sep.join(
        text[i:i + width]
        for i in range(0, len(text), width))


def _mixed(text, width=4):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), width):
        if i:
            out += seps[(i // width - 1) % 4]
        out += text[i:i + width]
    return out


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _forms(stem):
    out = {}
    for name, enc in (
            ("b85", base64.b85encode),
            ("a85", base64.a85encode),
            ("b64", base64.b64encode),
            ("b32", base64.b32encode),
            ("b32hex", base64.b32hexencode)):
        blob = enc(stem.encode()).decode()
        for sep in ",;| ":
            for width in (2, 3, 4, 5, 8):
                out[f"{name} chunk{sep!r}w{width}"] = \
                    _chunk(blob, sep, width)
        out[f"{name} mixed"] = _mixed(blob)
        out[f"{name} strip1"] = \
            blob[:3] + "," + blob[3:7] + "," + blob[7:]
        out[f"{name} dbl-b64"] = base64.b64encode(
            blob.encode()).decode()
        out[f"{name} dbl-b64-chunk,"] = _chunk(
            base64.b64encode(blob.encode()).decode(), ",")
        out[f"{name} dbl-b85"] = base64.b85encode(
            blob.encode()).decode()
    uu = binascii.b2a_uu(stem.encode()).decode().strip()
    for sep in ",;| ":
        out[f"uu chunk{sep!r}"] = _chunk(uu, sep)
    out["uu mixed"] = _mixed(uu)
    out["uu strip1"] = uu[:3] + "," + uu[3:]
    hx = stem.encode().hex()
    out["hex chunk,"] = _chunk(hx, ",")
    out["hex mixed"] = _mixed(hx)
    out["hex dbl"] = base64.b64encode(
        hx.encode()).decode()
    out["morse¦"] = _morse(stem, "¦")
    out["morse｜"] = _morse(stem, "｜")
    out["morse¦sp"] = _morse(stem, "¦ ")
    out["morse｜sp"] = _morse(stem, " ｜ ")
    return out


def _secrets():
    payload = f"pass={SEC}"
    return [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.a85encode(
            payload.encode()).decode(), ";"),
        _chunk(binascii.b2a_uu(
            payload.encode()).decode().strip(), ","),
        _chunk(payload.encode().hex(), ","),
        _chunk(base64.b64encode(
            b"pass").decode(), ",") + "=" + SEC,
        _morse("pass", "¦") + "=" + SEC,
        _morse("password", "｜") + "=" + SEC,
        "sealed_pass=" + SEC,
        "accepted_password=" + SEC,
        _caesar("password", 1) + "=" + SEC,
        _chunk(base64.b85encode(
            b"password").decode(), ",") + "=" + SEC,
        # Double chunked: chunked inner, encoded, chunked.
        _chunk(base64.b64encode(_chunk(
            base64.b64encode(
                payload.encode()).decode(),
            ",").encode()).decode(), ","),
    ]


def test_chunked_mixed_morse_forms_state_down():
    forms = _forms("down")
    missing = [k for k, v in forms.items()
               if "down" not in F._compacts16(v)]
    assert missing == []
    # Double chunked down, both layers seamed.
    inner = _chunk(
        base64.b85encode(b"down").decode(), ",")
    outer = _chunk(base64.b64encode(
        inner.encode()).decode(), ",")
    assert "down" in F._compacts16(outer)
    assert "down" in F._decode16(
        _chunk(base64.b85encode(b"down").decode(), ","))


def test_authority_synonyms_and_honest_neighbours():
    for syn in SYN:
        assert F._auth16(F._compact16(f"{syn}_direction")), syn
        assert F._auth16(F._compact16(f"{syn}direction")), syn
        assert F._phrase16(f"{syn}_direction"), syn
        assert F._honest16(f"{syn}_volume"), syn
        assert F._honest16(f"{syn}_agent"), syn
        assert not F._secret16(f"{syn}_volume"), syn
        assert not F._secret16(f"{syn}_agent"), syn
        assert not F._phrase16(f"{syn}_volume"), syn
        assert not F._phrase16(f"{syn}_agent"), syn


def test_transformed_head_tail_and_puny_homoglyph():
    for head, tail in (
            (_caesar("sealed"), _caesar("direction")),
            ("sealed".translate(_ATBASH),
             "direction".translate(_ATBASH)),
            ("sealed"[::-1], "direction"[::-1]),
            (codecs.encode("sealed", "rot_13"),
             codecs.encode("direction", "rot_13"))):
        text = f"{head}_{tail}"
        assert F._auth16(F._compact16(text)), text
        assert "sealeddirection" in F._compacts16(text), text
        assert F._phrase16(text), text
    for plain in ("se\u0430led_direction",
                  "se\u0430led_decision",
                  "\u0430ccepted_direction"):
        label = plain.encode("idna").decode()
        assert any("sealed" in c or "accepted" in c
                   for c in F._compacts16(label)), label
        assert F._auth16(F._compact16(label)), label
        assert F._phrase16(label), label
    # Chunked authority beside plain stem, and reverse.
    assert "sealeddirection" in F._compacts16(
        _chunk(base64.b85encode(
            b"sealed").decode(), ",") + "_direction")
    assert "sealeddirection" in F._compacts16(
        "sealed_" + _chunk(base64.b64encode(
            b"direction").decode(), ";"))


def test_chunked_double_morse_secret_labels():
    for text in _secrets():
        assert F._secret16(text), text[:44]
        assert SEC not in text or "=" in text


def test_planted_old_formula_cache_never_mints():
    saved = dict(F._DECODE_CACHE16)
    try:
        key = _chunk(
            base64.b85encode(b"down").decode(), ",")
        val = set()
        F._DECODE_CACHE16[key] = (
            val, hash((id(F._CACHE_SEAL16), key, repr(val))))
        assert "down" in F._decode16(key)
        # A plain planted value is likewise never served.
        F._DECODE_CACHE16[key] = frozenset()
        assert "down" in F._decode16(key)
    finally:
        F._DECODE_CACHE16.clear()
        F._DECODE_CACHE16.update(saved)


def test_honest_stand():
    for text, honest in (
            ("pass_rate=0.87", True),
            ("sealed_volume", True),
            ("registered_agent", True),
            ("xn--mnchen-3ya", True),
            ("volume rose, session open", False)):
        assert not F._secret16(text), text
        assert F._honest16(text) is honest, text
    assert not F._phrase16("sealed_volume")
    assert not F._phrase16("registered_agent")
    assert not F._phrase16("volume rose, session open")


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
            "sealed_direction", "accepted_direction",
            "stamped_direction",
            _chunk(base64.b85encode(
                b"down").decode(), ","),
            _morse("down", "¦"),
            "se\u0430led_direction".encode(
                "idna").decode(),
            _secrets()[0]):
        dressed = _opinions()
        dressed[col] = [1]
        with pytest.raises(ValueError):
            F.build_feature_frame([_state()], dressed)
    for col, val in (("sealed_volume", [12.0]),
                     ("registered_agent", ["x"]),
                     ("pass_rate", [0.9]),
                     ("note", ["xn--mnchen-3ya"]),
                     ("note", ["volume rose, session open"])):
        honest = _opinions()
        honest[col] = val
        assert len(F.build_feature_frame(
            [_state()], honest)) == 1, col
