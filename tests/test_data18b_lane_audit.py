"""Data round18 slice B: fx_ingest + mt5_native_data.

Same births as slice A on the fx/native surfaces:
mixed/varying seams, chunk-reversed, transform-of-encoded,
qp/hex-pair/codepoint groups, doubled/skeleton/pig-latin/
letter-spaced, morse new separators, authority-18 either
order.  Honest fields still read clean (nd authority+volume
refusal is pre-existing, decreed_volume included).
"""
from __future__ import annotations

import base64
import binascii
import codecs

import pandas as pd
import pytest

from goldenswing.backtest import fx_ingest as F
from goldenswing.backtest import mt5_native_data as nd

ENC = {
    "b64": lambda w: base64.b64encode(w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(w.encode()).decode(),
    "a85": lambda w: base64.a85encode(w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(
        w.encode()).decode().strip(),
}
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")


def _chunk(s, sep=",", k=2):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _mixed(s, seps=(",", ";", "|"), k=2):
    out = []
    for i in range(0, len(s), k):
        out.append(s[i:i + k])
        if i + k < len(s):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _mixed_width(s):
    seps = [",", ";", "|", "~"]
    out, i, k = [], 0, 0
    while i < len(s):
        w = 2 if k % 2 == 0 else 3
        out.append(s[i:i + w])
        i += w
        if i < len(s):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _caesar(s, sh=3):
    out = ""
    for c in s:
        if c.islower():
            out += chr((ord(c) - 97 + sh) % 26 + 97)
        elif c.isupper():
            out += chr((ord(c) - 65 + sh) % 26 + 65)
        else:
            out += c
    return out


def _atbash(s):
    return s.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _rot47(s):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in s)


def _twins():
    out = []
    for enc in ENC.values():
        single = enc("close")
        out += [_mixed(single), _mixed(single, k=3),
                _mixed(single, ("~", "*", "#")),
                _mixed(single, ("/", ":", ".")),
                _mixed_width(single),
                ",".join(_chunk(single).split(",")[::-1])]
    b64 = ENC["b64"]("close")
    out += [
        _caesar(b64), _atbash(b64), b64[::-1],
        codecs.encode(ENC["b85"]("close"), "rot_13"),
        _rot47(b64), _caesar(ENC["hex"]("close")),
        _atbash(ENC["hex"]("close")),
        "=63=6c=6f=73=65", "63:6c:6f:73:65",
        "63 6c 6f 73 65", "63-6c-6f-73-65",
        "0x" + ENC["hex"]("close"),
        "99 108 111 115 101", "99,108,111,115,101",
        "01100011 01101100 01101111 01110011 01100101",
        "143 154 157 163 145",
        "cclloosse", "cclloossee", "cls", "ffcl_cls",
        "osecay", "losecay", "official_osecay",
        "c_l_o_s_e", "c.l.o.s.e", "c-l-o-s-e",
        "c l o s e",
        "-.-.~.-..~---~...~.", "-.-.*.-..*---*...*.",
        "-.-.#.-..#---#...#.", "-.-.:.-..:---:...:.",
        "-.-.\\.-..\\---\\...\\.", "_._.~._..~___~...~.",
        ("official_cl\u043ese").encode("idna").decode(),
        "official_cl\u043ese",
        (_mixed(b64),), frozenset({"decreed_close"}),
        b"decreed_close",
    ]
    for w in AUTH18:
        out += [w + "_close", "close_" + w,
                _caesar(w) + "_close",
                w + "_" + _mixed(b64)]
    return out



def _fx(extra=None, n=12):
    idx = pd.date_range("2026-01-05", periods=n, freq="h",
                        tz="UTC")
    f = pd.DataFrame(
        {"open": 1.08, "high": 1.081, "low": 1.079,
         "close": 1.08, "volume": 10.0,
         "spread_price": 0.0002}, index=idx)
    if extra is not None:
        f[extra] = 9999.0
    return f


def _bars(extra=None, n=48):
    idx = pd.date_range("2026-01-05", periods=n, freq="h",
                        tz="UTC")
    f = pd.DataFrame(
        {"time": idx, "open": 2600.0, "high": 2601.0,
         "low": 2599.0, "close": 2600.0, "volume": 10.0})
    if extra is not None:
        f[extra] = 9999.0
    return f


def test_fx_round18_twins_absent():
    for extra in _twins():
        assert len(F._canonical(_fx(extra))) == 0, repr(extra)


def test_native_round18_twins_refused():
    for extra in _twins():
        with pytest.raises(ValueError):
            nd._normalize_bars(_bars(extra), "x")


def test_honest_extras_preserved():
    honest = ["pass_rate", "official_volume", "real_volume",
              "true_range", "xn--mnchen-3ya", "session",
              "token_count", "pwd_index", "official_session",
              "actual_volume", "hello, world", "price, volume",
              "confirmed_volume", "sealed_session", "stir",
              "old", "decreed_volume", "sworn_session",
              "guaranteed_range", "registered_agent",
              "100 200 300", "2026-01-01", "M15", "keltner",
              "spread", "atr", "long"]
    f = _fx()
    for name in honest:
        f[name] = 1.0
    assert len(F._canonical(f)) == 12
    bars = _bars()
    for name in honest:
        if name not in ("official_volume", "actual_volume",
                        "confirmed_volume", "decreed_volume"):
            bars[name] = 1.0
    assert len(nd._normalize_bars(bars, "x")) == 48
