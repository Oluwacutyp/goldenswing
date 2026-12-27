"""Data round17 slice A: loader/ablation dissent.

Double encodings (every alphabet, chunked, mixed), chunked
85/uu seams, morse broken-bar/fullwidth separators, new
authority synonyms (accepted/ratified/licensed/registered/
notarized/witnessed/sealed/stamped) and transformed
head+tail twins beside the honest column read as honest
extras on the loader surfaces.  Honest fields (pass_rate,
official_volume, sealed_session, confirmed_volume, stir,
old) still read clean."""
from __future__ import annotations

import base64
import binascii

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
NEW_SYN = ("accepted", "ratified", "licensed", "registered",
           "notarized", "witnessed", "sealed", "stamped")


def _chunk(s, sep, k):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _caesar(w, k=1):
    return "".join(chr((ord(c) - 97 + k) % 26 + 97) for c in w)


def _atbash(w):
    return "".join(chr(219 - ord(c)) for c in w)


def _twins():
    out = []
    for enc in ENC.values():
        double = enc(enc("close"))
        out += [double, _chunk(double, ",", 4),
                _chunk(double, " ", 5), _chunk(double, ";", 3),
                _chunk(double, "|", 3)]
        single = enc("close")
        out += [_chunk(single, sep, 3) for sep in ",;| "]
    out += [
        ENC["b64"](ENC["hex"]("close")),
        ENC["hex"](ENC["b64"]("close")),
        ENC["b85"](ENC["b64"]("close")),
        ENC["b64"](ENC["b64"]("official")) + "_close",
        "official_" + ENC["b64"](ENC["b64"]("close")),
        "-.-.¦.-..¦---¦...¦.",
        "−·−·¦·−··¦−−−¦···¦·",
        "-.-.｜.-..｜---｜...｜.",
        "gnisolc_laiciffo", "laiciffo_gnisolc",
        _caesar("close") + "_" + _caesar("official"),
        _atbash("close") + "_" + _atbash("official"),
        "pybfvat_bssvpvny",
    ]
    for w in NEW_SYN:
        out += [w + "_close", "close_" + w, w + "_gnisolc",
                w + "_" + ENC["b64"]("close")]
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


def test_loader_round17_twins_absent():
    for extra in _twins():
        assert len(D.clean_bars(_frame(extra))) == 0, repr(extra)


def test_ablation_peer_round17_twins_refused():
    for extra in _twins():
        assert A._canonical_peer(
            _frame(extra), "silver") is None, repr(extra)


def test_honest_extras_preserved():
    honest = ["pass_rate", "official_volume", "real_volume",
              "true_range", "xn--mnchen-3ya", "session",
              "token_count", "pwd_index", "official_session",
              "actual_volume", "hello, world",
              "confirmed_volume", "sealed_session", "stir",
              "old"]
    df = _frame()
    for name in honest:
        df[name] = 3700.0
    assert len(D.clean_bars(df)) == 60
    peer = _frame()
    for name in honest:
        if name != "stir":
            peer[name] = 3700.0
    assert A._canonical_peer(peer, "silver") is not None
