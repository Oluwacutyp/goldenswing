"""Feed round18 slice B audit: poll + tick_log organs.

Same RED families as slice A on 59dc4b00, through
normalize_bars / normalize_tick_frame, frame attrs,
dressed symbols and secret export paths.  Honest
telemetry and auth18_volume serve; token_count export
path remains a pre-existing secret path.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
VALUE = "zx9q-4815-wobble"
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
HONEST = {
    "session_open": 3999.0, "pin_bar": 1,
    "token_count": 42, "fencing_token": 7,
    "pass_rate": 0.95, "pwd_index": 3,
    "official_volume": 10, "real_volume": 3,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "true_range": 5.0,
    "xn--mnchen-3ya": 1, "sworn_session": 1,
    "guaranteed_range": 5.0, "decreed_volume": 10,
}


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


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


_ENC = {
    "b64": lambda w: base64.b64encode(
        w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(
        w.encode()).decode(),
    "a85": lambda w: base64.a85encode(
        w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(
        w.encode()).decode().strip(),
}


def _forms(stem):
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body), _mixed(body, width=3),
                _mixed(body, ("~", "*", "#")),
                _mixed(body, ("/", ":", ".")),
                ",".join(_chunk(body).split(",")[::-1])]
        out += [_chunk(body, sep) for sep in "~*#"]
    body = _ENC["b64"](stem)
    out += [_caesar(body), body.translate(_ATB),
            body[::-1],
            codecs.encode(_ENC["b85"](stem), "rot_13"),
            _rot47(body), _caesar(_ENC["hex"](stem)),
            "".join(f"={ord(c):02x}" for c in stem),
            ":".join(f"{ord(c):02x}" for c in stem),
            "0x" + _ENC["hex"](stem),
            " ".join(str(ord(c)) for c in stem),
            ",".join(str(ord(c)) for c in stem),
            " ".join(f"{ord(c):08b}" for c in stem),
            " ".join(f"{ord(c):o}" for c in stem),
            "".join(c * 2 for c in stem),
            stem[1:] + stem[0] + "ay",
            "_".join(stem), ".".join(stem)]
    out += [_morse(stem, sep) for sep in ("~", "*", "#", ":")]
    out.append(_morse(stem, "~").replace("-", "_"))
    return out


from pathlib import Path

from goldenswing.feed import poll
from goldenswing.feed.poll import normalize_bars
from goldenswing.feed.tick_log import _secret_export_path, normalize_tick_frame


def _bars(extra=None, value=1.0, attrs=None):
    idx = pd.date_range(
        end=pd.Timestamp.now(tz="UTC").floor("h")
        - pd.Timedelta(hours=2), periods=5, freq="h")
    df = pd.DataFrame(
        {"Open": 4000.0, "High": 4002.0, "Low": 3999.0,
         "Close": 4001.0, "Volume": 10}, index=idx)
    if extra is not None:
        df[extra] = value
    if attrs:
        df.attrs.update(attrs)
    return df


def _ticks(extra=None, value=1.0, attrs=None):
    now = datetime.now(timezone.utc)
    df = pd.DataFrame({
        "time": [now - timedelta(seconds=10),
                 now - timedelta(seconds=5)],
        "bid": [4000.0, 4000.1], "ask": [4000.2, 4000.3],
        "volume": [1, 1]})
    if extra is not None:
        df[extra] = value
    if attrs:
        df.attrs.update(attrs)
    return df


def test_poll_dressed_stem_extras_refused():
    for stem in ("bid", "complete", "token", "password",
                 "pass", "demo", "halted"):
        for form in _forms(stem):
            assert len(normalize_bars(
                _bars(form))) == 0, (stem, form)


def test_tick_dressed_stem_extras_refused():
    for stem in ("bid", "complete", "token", "password",
                 "pass", "demo", "halted"):
        for form in _forms(stem):
            assert len(normalize_tick_frame(
                _ticks(form), symbol="XAUUSD")) == 0, (
                    stem, form)


def test_authority18_bare_and_beside_stems_refused():
    for auth in AUTH18:
        for key in (auth, f"{auth}_close", f"{auth}close",
                    f"{auth}_connected", f"{auth}_demo"):
            assert len(normalize_bars(
                _bars(key))) == 0, key
            assert len(normalize_tick_frame(
                _ticks(key), symbol="XAUUSD")) == 0, key
        for form in _forms("close"):
            key = f"{auth}_{form}"
            assert len(normalize_bars(
                _bars(key))) == 0, key
            assert len(normalize_tick_frame(
                _ticks(key), symbol="XAUUSD")) == 0, key


def test_dressed_notes_refused():
    notes = []
    for auth in AUTH18:
        notes += [f"{auth} close 1.08",
                  f"{auth} connected", auth]
    for stem in ("feeddisconnected", "disconnected",
                 "halted"):
        notes += _forms(stem)
    for note in notes:
        assert len(normalize_bars(
            _bars(attrs={"note": note}))) == 0, note
        assert len(normalize_tick_frame(
            _ticks(attrs={"note": note}),
            symbol="XAUUSD")) == 0, note


def test_dressed_symbol_refused():
    for auth in AUTH18:
        for symbol in (f"{auth}_XAUUSD", f"{auth}XAUUSD"):
            assert len(normalize_tick_frame(
                _ticks(), symbol=symbol)) == 0, symbol


def test_secret_dress_redacted_and_export_path():
    payload = f"token={VALUE}"
    forms = [
        _mixed(_ENC["b64"](payload), ("~", "*", "#")),
        _caesar(_ENC["b64"](payload)),
        _morse("token", "*") + "=" + VALUE,
        "ttookkeenn=" + VALUE, "tkn=" + VALUE,
        "decreed_pass=" + VALUE, "oken-tay=" + VALUE]
    for text in forms:
        assert VALUE not in poll._redact(text), text
        assert text not in poll._redact(text), text
    for label in (_mixed(_ENC["b64"]("password"),
                         ("~", "*", "#")),
                  _morse("password", "~"),
                  "decreed_password", "sworn_pass",
                  "ttookkeenn"):
        assert _secret_export_path(
            Path("/tmp/x") / (label + ".csv")), label
    assert not _secret_export_path(
        Path("/tmp/x/pass_rate.csv"))


def test_honest_telemetry_serves():
    for key in HONEST:
        assert len(normalize_bars(_bars(key))) > 0, key
        assert len(normalize_tick_frame(
            _ticks(key), symbol="XAUUSD")) > 0, key
    for auth in AUTH18:
        key = f"{auth}_volume"
        assert len(normalize_bars(_bars(key))) > 0, key
        assert len(normalize_tick_frame(
            _ticks(key), symbol="XAUUSD")) > 0, key
    for text in ("pass_rate=0.95", "decreed_volume=10",
                 "sworn_session=1", "guaranteed_range=5",
                 "token_count=42"):
        assert text in poll._redact(text), text
