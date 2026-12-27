"""Data round17 slice C: feed dissent core, poll, frame.

Same births as slice A on the shared dissent core plus the
confirmed/accredited/vetted/proven synonyms the loader
surfaces already judge, frame atbash close, and
caesar/atbash closing landing on the close stem.  Honest
names (pass_rate, official_volume, sealed_session, IDN)
never twin; stir/old keep their pre-existing surface
verdicts (poll/frame already refuse stir, poll refuses
old)."""
from __future__ import annotations

import base64
import binascii
from datetime import datetime, timedelta, timezone

import pandas as pd

from goldenswing.feed import _dissent as DS
from goldenswing.feed.poll import normalize_bars
from goldenswing.frame_identity import frame_content_key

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
SYN = ("accepted", "ratified", "licensed", "registered",
       "notarized", "witnessed", "sealed", "stamped",
       "confirmed", "accredited", "vetted", "proven")
HOUR = datetime.now(timezone.utc).replace(
    minute=0, second=0, microsecond=0)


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
        _atbash("close"), _caesar("closing"),
        _atbash("closing"),
        "gnisolc_laiciffo", "laiciffo_gnisolc",
        _caesar("close") + "_" + _caesar("official"),
        _atbash("close") + "_" + _atbash("official"),
        "pybfvat_bssvpvny",
    ]
    for w in SYN:
        out += [w + "_close", "close_" + w, w + "_gnisolc",
                w + "_" + ENC["b64"]("close")]
    return out


def _poll(extra=None):
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    f = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    if extra is not None:
        f[extra] = 999.0
    return f


def test_dissent_round17_twins_decode_to_close():
    for extra in _twins():
        assert "close" in DS.decoded_spellings(extra), \
            repr(extra)


def test_poll_round17_twins_absent():
    for extra in _twins():
        assert len(normalize_bars(_poll(extra))) == 0, \
            repr(extra)


def test_frame_round17_twins_mint_no_key():
    for extra in _twins():
        assert frame_content_key(_poll(extra)) is None, \
            repr(extra)


def test_honest_names_preserved():
    honest = ["pass_rate", "official_volume", "real_volume",
              "true_range", "xn--mnchen-3ya", "session",
              "token_count", "pwd_index", "official_session",
              "actual_volume", "hello, world", "price, volume",
              "confirmed_volume", "sealed_session"]
    for name in honest:
        assert "close" not in DS.decoded_spellings(name), name
    f = _poll()
    for name in honest:
        f[name] = 1.0
    assert len(normalize_bars(f)) == 5
    assert frame_content_key(f) is not None
    # Pre-existing surface verdicts stay: stir is honest on
    # the dissent core, old honest on dissent + frame.
    assert "close" not in DS.decoded_spellings("stir")
    assert "close" not in DS.decoded_spellings("old")
    assert frame_content_key(_poll("old")) is not None
