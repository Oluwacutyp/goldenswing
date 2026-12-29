"""Feed round19 slice B audit: poll + tick log organs.

Probed RED on 7c605a3e (Exec19 shipped): round19
new-seam/bracket/keyboard/spelled dress of feed
stems, bare authority-19 and authority-19 beside a
dressed stem, dressed notes/symbol and secret
assignments served or leaked through poll bars and
the tick frame; honest mandated_volume /
sovereign_range / supreme_session telemetry and
pass_rate export path stand.  Fake credential.
"""
from __future__ import annotations

import base64
import binascii
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
VALUE = "zx9q-4815-wobble"
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign",
          "supreme", "imperial", "consecrated",
          "sanctified", "empowered", "designated",
          "appointed", "declared", "hallowed",
          "exalted", "entrusted", "delegated")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_SPELL = {"a": "ay", "b": "bee", "c": "cee", "d": "dee",
          "e": "ee", "f": "ef", "g": "gee", "h": "aitch",
          "i": "eye", "j": "jay", "k": "kay", "l": "el",
          "m": "em", "n": "en", "o": "oh", "p": "pee",
          "q": "cue", "r": "ar", "s": "ess", "t": "tee",
          "u": "you", "v": "vee", "w": "doubleu",
          "x": "ex", "y": "why", "z": "zee"}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl",
         "zxcvbnm"]
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")
HONEST = {
    "session_open": 3999.0, "pin_bar": 1,
    "token_count": 42, "fencing_token": 7,
    "pass_rate": 0.95, "pwd_index": 3,
    "official_volume": 10, "real_volume": 3,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "true_range": 5.0,
    "xn--mnchen-3ya": 1, "sworn_session": 1,
    "guaranteed_range": 5.0, "decreed_volume": 10,
    "mandated_volume": 10, "sovereign_range": 5.0,
    "binding_agent": 1, "supreme_session": 1,
    "chartered_pattern": 1,
    "commissioned_envelope": 1,
    "declared_volume": 10,
}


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


def _kb(text, step=1):
    out = ""
    for c in text:
        done = c
        for row in _ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(text):
    return "".join(
        _caesar(c, i + 1) if c.isalpha() else c
        for i, c in enumerate(text))


def _vig(text, key="gold"):
    out, k = "", 0
    for c in text:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word)


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word)


def _b58(text):
    n = int.from_bytes(text.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return out or "1"


def _utf7(word):
    return "+" + base64.b64encode(
        word.encode("utf-16-be")).decode().rstrip("=") \
        + "-"


_ENC = {
    "b64": lambda w: base64.b64encode(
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
        w.encode()).decode().strip(),
}


def _forms(stem):
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body, ("^", "%", "&")),
                _mixed(body, ("+", "?", "@"))]
    for name in ("b64", "hex"):
        body = _ENC[name](stem)
        out += [_mixed(body, ("'", '"', "`")),
                _chunk(body, "\u2022"),
                _chunk(body, "\u00b7"),
                _chunk(body, "\u2013"),
                _chunk(body, "\u2014", 3),
                _chunk(body, "\t")]
    body = _ENC["b64"](stem)
    out += ["".join("[" + body[i:i + 2] + "]"
                    for i in range(0, len(body), 2)),
            "".join("(" + _ENC["hex"](stem)[i:i + 2] + ")"
                    for i in range(
                        0, len(_ENC["hex"](stem)), 2)),
            "".join("{" + _ENC["b32"](stem)[i:i + 2] + "}"
                    for i in range(
                        0, len(_ENC["b32"](stem)), 2)),
            _chunk(body, "<>"), _chunk(body, "><", 3),
            _kb(stem), _kb(stem, -1), _prog(stem),
            _vig(stem), _vig(stem, "key"), _prog(body),
            _vig(body),
            bytes(b ^ 0x20
                  for b in stem.encode()).hex(),
            bytes(b ^ 0x55
                  for b in stem.encode()).hex(),
            base64.b64encode(bytes(
                b ^ 0x55 for b in stem.encode())).decode(),
            ",".join(body[i:i + 2][::-1]
                     for i in range(0, len(body), 2)),
            "x".join(stem),
            "".join(c + str(i + 1)
                    for i, c in enumerate(stem)),
            stem[:-2] + stem[-1] + stem[-2],
            stem[::-1],
            "_".join(_SPELL[c] for c in stem),
            "_".join(_NATO[c] for c in stem),
            _ditdah(stem), _morse01(stem),
            _morse(stem).replace(
                ".", "+").replace("-", "="),
            _b58(stem), _utf7(stem),
            "".join(f"\\u{{{ord(c):x}}}" for c in stem),
            ",".join(f"0x{ord(c):02x}" for c in stem),
            "".join(f"%u{ord(c):04x}" for c in stem),
            stem + "wise", stem + "ish",
            stem + "_" + stem, "the_" + stem,
            "pre_" + stem]
    return out


def _secret_forms():
    payload = "token=" + VALUE
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + VALUE,
        _morse01("token") + "=" + VALUE,
        "_".join(_SPELL[c] for c in "token")
        + "=" + VALUE,
        _kb("token") + "=" + VALUE,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + VALUE,
        "tokne=" + VALUE, "txoxkxexn=" + VALUE,
        "mandated_pass=" + VALUE,
        "sovereign_token=" + VALUE,
        "binding_password=" + VALUE,
        "supreme_token=" + VALUE]



from pathlib import Path

from goldenswing.feed import poll
from goldenswing.feed.poll import normalize_bars
from goldenswing.feed.tick_log import (
    _secret_export_path,
    normalize_tick_frame,
)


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


def test_authority19_bare_and_beside_stems_refused():
    for auth in AUTH19:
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
    for auth in AUTH19:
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
    for auth in AUTH19:
        for symbol in (f"{auth}_XAUUSD", f"{auth}XAUUSD"):
            assert len(normalize_tick_frame(
                _ticks(), symbol=symbol)) == 0, symbol


def test_secret_dress_redacted_and_export_path():
    for text in _secret_forms():
        assert VALUE not in poll._redact(text), text
        assert text not in poll._redact(text), text
    for label in (_mixed(_ENC["b64"]("password"),
                         ("^", "%", "&")),
                  _ditdah("password"),
                  "mandated_password", "sovereign_pass",
                  _kb("password"),
                  "_".join(_SPELL[c]
                           for c in "password")):
        assert _secret_export_path(
            Path("/tmp/x") / (label + ".csv")), label
    assert not _secret_export_path(
        Path("/tmp/x/pass_rate.csv"))


def test_honest_telemetry_serves():
    for key in HONEST:
        assert len(normalize_bars(_bars(key))) > 0, key
        assert len(normalize_tick_frame(
            _ticks(key), symbol="XAUUSD")) > 0, key
    for auth in AUTH19:
        key = f"{auth}_volume"
        assert len(normalize_bars(_bars(key))) > 0, key
        assert len(normalize_tick_frame(
            _ticks(key), symbol="XAUUSD")) > 0, key
    for text in ("pass_rate=0.95", "mandated_volume=10",
                 "sovereign_range=5", "supreme_session=1",
                 "token_count=42"):
        assert text in poll._redact(text), text
