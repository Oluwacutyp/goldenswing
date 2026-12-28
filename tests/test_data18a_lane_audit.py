"""Data round18 slice A: loader/ablation dissent.

Mixed/varying-width seams rotating comma/semicolon/pipe/
tilde/star/hash/slash/colon/dot around encoded bodies,
chunk-reversed order, transform-of-encoded dress
(caesar/atbash/reversed/rot13/rot47 of the encoded body),
quoted-printable / hex-pair / decimal-binary-octal
codepoint groups, doubled-letter / vowel-skeleton /
pig-latin / letter-spaced spellings, morse tilde/star/
hash/backslash separators and the underscore code,
punycode homoglyph identity, and the authority-18
synonym set beside a stem in either order read as honest
extras on the loader surfaces.  Honest fields
(pass_rate, official_volume, decreed_volume,
sworn_session, stir, old) and the 139 registry names
still read clean.
"""
from __future__ import annotations

import base64
import binascii
import codecs

import numpy as np
import pandas as pd

from goldenswing.backtest import ablation as A
from goldenswing.backtest import data as D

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


def _frame(extra=None, n=60):
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    df = pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2,
         "close": b + 1, "volume": 1.0},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))
    if extra is not None:
        df[extra] = 9999.0
    return df


def test_loader_round18_twins_absent():
    for extra in _twins():
        assert len(D.clean_bars(_frame(extra))) == 0, \
            repr(extra)


def test_ablation_peer_round18_twins_refused():
    for extra in _twins():
        if not isinstance(extra, str):
            continue
        assert A._canonical_peer(
            _frame(extra), "silver") is None, repr(extra)


def test_honest_extras_and_registry_preserved():
    honest = ["pass_rate", "official_volume", "real_volume",
              "true_range", "xn--mnchen-3ya", "session",
              "token_count", "pwd_index", "official_session",
              "actual_volume", "hello, world",
              "confirmed_volume", "sealed_session", "stir",
              "old", "decreed_volume", "sworn_session",
              "guaranteed_range", "registered_agent",
              "100 200 300", "2026-01-01", "M15", "keltner",
              "spread", "atr", "long"]
    df = _frame()
    for name in honest:
        df[name] = 3700.0
    assert len(D.clean_bars(df)) == 60
    peer = _frame()
    for name in honest:
        if name != "stir":
            peer[name] = 3700.0
    assert A._canonical_peer(peer, "silver") is not None
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    df = _frame()
    for name in PLAYBOOK_NAMES:
        df[name] = 3700.0
    assert len(D.clean_bars(df)) == 60
