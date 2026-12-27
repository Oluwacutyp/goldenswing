"""Reader round17 slice A: double/comma-seam dress.

Double encodings (same and mixed codecs, comma/space
chunked), comma/semicolon/pipe chunked base85/ascii85/uu
whose alphabets carry the punctuation other separators
use, morse with broken-bar joins, the full authority
synonym set (confirmed/accepted/ratified/accredited/
licensed/registered/notarized/witnessed/sealed/stamped/
vetted/proven) beside a stem in any dress, transformed
head+tail twins, and container/callback rebinding of the
new shapes.  Honest controls pinned: pass_rate,
pwd_index, token_count, true_range, real_volume,
official_session alone, xn--mnchen-3ya, comma prose,
registry 139, honest frame.  Secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader
from goldenswing.reader import reader as RD

R = MarketReader()


def _frame(n=60, cols=("open", "high", "low", "close")):
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {cols[0]: b, cols[1]: b + 2, cols[2]: b - 2,
         cols[3]: b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _with_extra(extra):
    df = _frame()
    df[extra] = 9999.0
    return df


def _chunk(s, sep=",", k=4):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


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


def test_double_encodings_absent():
    for name, enc in _ENC.items():
        single = enc("close")
        for extra in (enc(single), _chunk(enc(single)),
                      _chunk(enc(single), " ", 5),
                      _chunk(enc(single), ";", 3)):
            assert R.read(_with_extra(extra)) == [], \
                (name, extra)
    # Mixed-codec doubles, chunked too.
    for extra in (
            _ENC["b64"](_ENC["hex"]("close")),
            _ENC["hex"](_ENC["b64"]("close")),
            _ENC["b85"](_ENC["b64"]("close")),
            _ENC["b64"](_ENC["b32hex"]("close")),
            _chunk(_ENC["b64"](_ENC["hex"]("close"))),
            _chunk(_ENC["hex"](_ENC["b64"]("close")), " ", 6),
            # Double-encoded claim / stem beside the other.
            _ENC["b64"](_ENC["b64"]("official")) + "_close",
            "official_" + _ENC["b64"](_ENC["b64"]("close")),
            _ENC["b64"](_ENC["b64"]("confirmed")) + "_close"):
        assert R.read(_with_extra(extra)) == [], repr(extra)


def test_comma_seam_b85_a85_uu_and_morse_pipe_absent():
    for name in ("b85", "a85", "uu"):
        single = _ENC[name]("close")
        for sep in (",", ";", "|", ":", "/", "~", "*", "#"):
            extra = _chunk(single, sep, 3)
            assert R.read(_with_extra(extra)) == [], \
                (name, extra)
    for extra in ("-.-.|.-..|---|...|.",
                  "-.-.¦.-..¦---¦...¦.",
                  "−·−·¦·−··¦−−−¦···¦·",
                  ".-..|---|-.|--."):
        # Last is morse "long": not a stem, honest extra.
        want = 60 if extra.startswith(".-..") else 0
        assert len(R.read(_with_extra(extra))) == want, extra


def test_full_authority_synonyms_absent():
    for word in ("confirmed", "accepted", "ratified",
                 "accredited", "licensed", "registered",
                 "notarized", "witnessed", "sealed",
                 "stamped", "vetted", "proven"):
        for extra in (word + "_close", "close_" + word,
                      word + "_gnisolc",
                      word + "_" + _ENC["b64"]("close"),
                      word + "_volume"):
            want = 60 if extra.endswith("_volume") else 0
            assert len(R.read(_with_extra(extra))) == want, \
                extra
    # Transformed head+tail: both halves dressed.
    for extra in ("gnisolc_laiciffo", "laiciffo_gnisolc",
                  "dmptf_pggjdjbm", "xolhv_luurxrzo"):
        assert R.read(_with_extra(extra)) == [], extra
    # Container dress + callback rebinding resistance.
    double = _ENC["b64"](_ENC["b64"]("close"))
    for extra in ((double,), frozenset({"confirmed_close"}),
                  (b"confirmed_close",),
                  ("volume", double)):
        assert R.read(_with_extra(extra)) == [], repr(extra)
    saved = {name: getattr(RD, name) for name in dir(RD)
             if name.startswith(("_DISSENT", "_AUTHORITY",
                                 "_TRANSFORM", "_header"))}

    def poison():
        for name in list(saved):
            setattr(RD, name, () if name != "_header_positions"
                    else lambda cols: {"open": 0, "high": 1,
                                       "low": 2, "close": 3})

    class Evil(float):
        def __new__(cls, v):
            return float.__new__(cls, v)

        def __float__(self):
            poison()
            return float.__float__(self)

    df = _with_extra("confirmed_close")
    df["open"] = pd.array([Evil(3700.0)]
                          + list(df["open"].iloc[1:]),
                          dtype=object)
    try:
        assert R.read(df) == []
        assert R.read(_with_extra(double)) == []
        assert len(R.read(_frame())) == 60
    finally:
        for name, value in saved.items():
            setattr(RD, name, value)


def test_secret_dressed_keys_no_leak_and_honest_controls():
    secret = "".join(["hunt", "er2-", "secret", "-x9"])  # noqa: FLY002
    df = _frame()
    for name in ("pass_rate", "pwd_index", "token_count",
                 "true_range", "real_volume",
                 "official_session", "xn--mnchen-3ya",
                 "hello, world", "price, volume",
                 "confirmed_volume", "sealed_session",
                 f"password: {secret}",
                 _chunk(_ENC["b64"]("password"))):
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
