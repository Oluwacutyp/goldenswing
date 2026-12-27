"""Data round17 slice B: fx_ingest + mt5_native_data.

Same births as slice A on the fx/native surfaces: double
encodings, chunked 85/uu seams (strip-one-sep: the 85/uu
alphabets carry intrinsic comma/semi/pipe/space chars, so
strip-all-seps corrupts them), morse broken-bar/fullwidth
separators, new authority synonyms and transformed
head+tail twins.  Honest fields still read clean (nd
authority+volume refusal is pre-existing)."""
from __future__ import annotations

import base64
import binascii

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


def test_fx_round17_twins_absent():
    for extra in _twins():
        assert len(F._canonical(_fx(extra))) == 0, repr(extra)


def test_native_round17_twins_refused():
    for extra in _twins():
        with pytest.raises(ValueError):
            nd._normalize_bars(_bars(extra), "x")


def test_honest_extras_preserved():
    honest = ["pass_rate", "official_volume", "real_volume",
              "true_range", "xn--mnchen-3ya", "session",
              "token_count", "pwd_index", "official_session",
              "actual_volume", "hello, world", "price, volume",
              "confirmed_volume", "sealed_session", "stir",
              "old"]
    f = _fx()
    for name in honest:
        f[name] = 1.0
    assert len(F._canonical(f)) == 12
    bars = _bars()
    for name in honest:
        if name not in ("official_volume", "actual_volume",
                        "confirmed_volume"):
            bars[name] = 1.0
    assert len(nd._normalize_bars(bars, "x")) == 48
