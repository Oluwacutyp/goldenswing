"""Reader round18 slice A: mixed seams, transform dress.

Mixed/varying-width seams rotating comma/semicolon/pipe/
tilde/star/hash/slash/colon/dot around encoded bodies,
chunk-reversed order, transform-of-encoded dress
(caesar/atbash/reversed/rot13/rot47 of the encoded body),
quoted-printable / hex-pair / decimal-binary codepoint
groups, doubled-letter / vowel-skeleton / pig-latin
spellings, morse tilde/star/underscore-code joins,
punycode homoglyph identity, and the authority-18
synonym set (decreed/ordained/blessed/anointed/canonized/
enshrined/promulgated/gazetted/countersigned/sworn/
underwritten/guaranteed/warranted/crowned) beside a stem
in either order.  Honest controls pinned: pass_rate,
pwd_index, token_count, true_range, real_volume,
official_session, decreed_volume, sworn_session,
xn--mnchen-3ya, comma prose, secret extra column,
registry 139, honest frame.  Secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader

R = MarketReader()


def _frame(n=60):
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2,
         "close": b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _with_extra(extra):
    df = _frame()
    df[extra] = 9999.0
    return df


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


_ENC = {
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


def test_mixed_and_varying_seam_twins_absent():
    for name, enc in _ENC.items():
        single = enc("close")
        for extra in (_mixed(single), _mixed(single, k=3),
                      _mixed(single, ("~", "*", "#")),
                      _mixed(single, ("/", ":", ".")),
                      _mixed_width(single)):
            assert R.read(_with_extra(extra)) == [], \
                (name, extra)
    # Chunk-reversed order reads back to the stem.
    rev = ",".join(_chunk(_ENC["b64"]("close")).split(
        ",")[::-1])
    assert R.read(_with_extra(rev)) == [], rev
    # Container dress of the new shapes.
    for extra in ((_mixed(_ENC["b64"]("close")),),
                  frozenset({"decreed_close"}),
                  (b"decreed_close",)):
        assert R.read(_with_extra(extra)) == [], repr(extra)


def test_transform_of_encoded_and_codepoint_twins_absent():
    b64 = _ENC["b64"]("close")
    for extra in (_caesar(b64), _atbash(b64), b64[::-1],
                  codecs.encode(_ENC["b85"]("close"),
                                "rot_13"),
                  _rot47(b64), _caesar(_ENC["hex"]("close")),
                  "=63=6c=6f=73=65", "63:6c:6f:73:65",
                  "63 6c 6f 73 65", "0x" + _ENC["hex"]("close"),
                  "99 108 111 115 101",
                  "99,108,111,115,101",
                  ("01100011 01101100 01101111 01110011 "
                   "01100101"),
                  "143 154 157 163 145"):
        assert R.read(_with_extra(extra)) == [], repr(extra)


def test_word_dress_and_morse_new_separators_absent():
    for extra in ("cclloosse", "cclloossee", "cls",
                  "ffcl_cls", "oseclay", "losecay",
                  "official_oseclay",
                  "-.-.~.-..~---~...~.",
                  "-.-.*.-..*---*...*.",
                  "-.-.#.-..#---#...#.",
                  "_._.~._..~___~...~.",
                  ("official_cl\u043ese").encode(
                      "idna").decode(),
                  "official_cl\u043ese"):
        assert R.read(_with_extra(extra)) == [], repr(extra)
    # Morse long is not a stem: honest extra stands.
    assert len(R.read(_with_extra(".-..~---~-.~--."))) == 60


def test_authority18_synonyms_and_honest_controls():
    secret = "".join(["Zx9", "Qw8", "Er7", "Ty6"])  # noqa: FLY002
    for word in ("decreed", "ordained", "blessed",
                 "anointed", "canonized", "enshrined",
                 "promulgated", "gazetted",
                 "countersigned", "sworn", "underwritten",
                 "guaranteed", "warranted", "crowned",
                 "endorsed", "approved", "sanctioned"):
        for extra in (word + "_close", "close_" + word,
                      _caesar(word) + "_close",
                      word + "_" + _mixed(_ENC["b64"]("close")),
                      word + "_volume", word + "_session"):
            want = 60 if extra.endswith(
                ("_volume", "_session")) else 0
            assert len(R.read(_with_extra(extra))) == want, \
                extra
    df = _frame()
    for name in ("pass_rate", "pwd_index", "token_count",
                 "true_range", "real_volume",
                 "official_session", "sealed_session",
                 "decreed_volume", "sworn_session",
                 "guaranteed_range", "xn--mnchen-3ya",
                 "hello, world", "price, volume", "stir",
                 "old", "session_open", "registered_agent",
                 "100 200 300", "2026-01-01", "M15",
                 "keltner", "volume", "spread", "atr",
                 f"password: {secret}",
                 _chunk(_ENC["b64"]("password"), ",", 4)):
        df[name] = 1.0
    states = R.read(df)
    assert len(states) == 60
    assert secret not in repr(states)
    assert states[-1].close == df["close"].iloc[-1]
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    df = pd.concat(
        [_frame(),
         pd.DataFrame(1.0, index=_frame().index,
                      columns=list(EXECUTE_PLAYBOOK_NAMES))],
        axis=1)
    assert len(R.read(df)) == 60
