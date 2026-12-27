"""Feed round17 slice B audit: poll + tick_log organs.

Probed on f6b6706: every chunked/mixed/double/morse-bar
form of demo served as a poll/tick extra column (demo
carried no vocab), round17 authority synonyms beside
connected/healthy/ok/demo and bare served, transformed
authority beside connected served, authority beside a
85/uu stem served, chunked/double authority-phrase and
feeddisconnected notes in frame attrs served, dressed
sealed_XAUUSD symbol labels and xn--sealed- / sealed_
XAUUSD frame meta names served, morse-bar secret export
paths missed, chunked/double secret assignments rode
poll redaction verbatim, and a planted checksummed
poll variant cache minted the verdict.  Honest
pass_rate / pwd_index / token_count / true_range /
real_volume / official_volume / sealed_volume /
registered_agent / xn--mnchen-3ya / session_* serve.
Fake credential only; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from goldenswing.feed import poll, tick_log
from goldenswing.feed.poll import normalize_bars
from goldenswing.feed.tick_log import (
    TickLogger,
    _secret_export_path,
    normalize_tick_frame,
)

VALUE = "zx9q-4815-wobble"
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), 4):
        if i:
            out += seps[(i // 4 - 1) % 4]
        out += text[i:i + 4]
    return out


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _forms(stem):
    out = []
    for enc in (base64.b85encode, base64.a85encode,
                base64.b64encode, base64.b32encode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _mixed(blob),
                blob[:3] + "," + blob[3:7] + "," + blob[7:],
                base64.b64encode(blob.encode()).decode()]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _chunk(uu, "|"), _mixed(uu)]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _mixed(hx)]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _caesar(stem, 1), stem.translate(_ATBASH),
            stem[::-1], codecs.encode(stem, "rot_13")]
    return out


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


def _refused(key):
    assert len(normalize_bars(_bars(key))) == 0, key
    assert len(normalize_tick_frame(
        _ticks(key), symbol="XAUUSD")) == 0, key


def test_chunk_mixed_double_demo_never_serves():
    for stem in ("demo", "close", "complete"):
        for key in _forms(stem):
            _refused(key)
    for forged in ("seаled_bid", "dеmo"):
        _refused(forged.encode("idna").decode())


def test_authority_synonyms_health_demo_bare_refused():
    for auth in SYNONYMS:
        for stem in ("close", "bid", "demo",
                     "connected", "healthy", "ok"):
            for key in (f"{auth}_{stem}", f"{auth}{stem}",
                        f"{stem}_{auth}"):
                _refused(key)
        _refused(auth)
        for blob in (base64.b85encode(b"close").decode(),
                     _chunk(base64.b85encode(
                         b"close").decode(), ","),
                     _uu("close")):
            _refused(f"{auth}_{blob}")
        for form in (codecs.encode(auth, "rot_13"),
                     auth[::-1], _caesar(auth, 1),
                     _chunk(base64.b85encode(
                         auth.encode()).decode(), ","),
                     _morse(auth, "¦"), f"xn--{auth}-"):
            _refused(f"{form}_connected")
            _refused(f"{form}_close")


def test_phrase_notes_and_meta_names_refused():
    notes = []
    for auth in SYNONYMS:
        notes += [
            f"{auth} close", f"{auth} connected",
            _chunk(base64.b64encode(
                f"{auth} close".encode()).decode(), ","),
            base64.b64encode(base64.b64encode(
                f"{auth} close".encode())).decode(),
        ]
    notes += [_caesar("feeddisconnected", 1),
              "feeddisconnected".translate(_ATBASH),
              _morse("disconnected", "¦")]
    notes += _forms("feeddisconnected")
    for note in notes:
        assert len(normalize_bars(
            _bars(attrs={"note": note}))) == 0, note
        assert len(normalize_tick_frame(
            _ticks(attrs={"note": note}),
            symbol="XAUUSD")) == 0, note
    for name in ("sealed_bid", "accepted_close",
                 "sealed_connected", "xn--sealed-",
                 "sealed_XAUUSD", _morse("bid", "¦")):
        df = _bars()
        df.index.name = name
        assert len(normalize_bars(df)) == 0, name
        df = _ticks()
        df.index.name = name
        assert len(normalize_tick_frame(
            df, symbol="XAUUSD")) == 0, name
        df = _ticks()
        df.columns.name = name
        assert len(normalize_tick_frame(
            df, symbol="XAUUSD")) == 0, name


def test_dressed_symbol_and_export_path_refused():
    for auth in SYNONYMS:
        for symbol in (f"{auth}_XAUUSD", f"{auth}XAUUSD",
                       f"XAUUSD_{auth}"):
            assert len(normalize_tick_frame(
                _ticks(), symbol=symbol)) == 0, symbol
    with tempfile.TemporaryDirectory() as tmp:
        logger = TickLogger(tmp, symbol="sealed_XAUUSD")
        try:
            assert not logger.log({
                "time": datetime.now(timezone.utc),
                "bid": 4000.0, "ask": 4000.2,
                "symbol": "sealed_XAUUSD"})
        finally:
            logger.close()
    for label in ("sealed_password", "accepted_pass",
                  _chunk(base64.b64encode(
                      b"password").decode(), ","),
                  _morse("password", "¦"),
                  _morse("password", "｜"),
                  base64.b64encode(base64.b64encode(
                      b"password")).decode()):
        assert _secret_export_path(
            Path("/tmp/x") / (label + ".csv")), label


def test_chunked_double_secret_never_leaks():
    payload = f"pass={VALUE}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b64encode(base64.b64encode(
            payload.encode())).decode(), ","),
        _chunk(base64.a85encode(
            payload.encode()).decode(), ";"),
        _morse("password", "¦ ") + " " + VALUE,
        "sealed_pass=" + VALUE,
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + VALUE,
    ]
    for text in forms:
        out = poll._redact(text)
        assert VALUE not in out, text[:40]
        assert text not in out, text[:40]
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "real_volume=3", "official_volume=10",
                  "sealed_volume=10", "registered_agent=1",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert poll._redact(shape) == shape, shape


def test_planted_cache_and_mutation_refused():
    # Planted with the old public checksum formula.
    key = ("sealed_close", id(poll._norm_name))
    poll._VARIANTS14_CACHE[key] = (
        frozenset(),
        hashlib.blake2b(
            repr(key).encode()
            + repr(frozenset()).encode(),
            digest_size=16).digest())
    poll._PHRASE14_CACHE["sealed close"] = (
        False, hashlib.blake2b(
            repr("sealed close").encode()
            + repr(False).encode(),
            digest_size=16).digest())
    try:
        assert len(normalize_bars(
            _bars("sealed_close"))) == 0
        assert len(normalize_bars(
            _bars(attrs={"note": "sealed close"}))) == 0
    finally:
        poll._VARIANTS14_CACHE.pop(key, None)
        poll._PHRASE14_CACHE.pop("sealed close", None)

    def mutating(stem):
        lst = ["ok"]

        class Evil:
            @property
            def note(self):
                lst.append(stem)
                return "ok"

        return {"a": lst, "b": Evil()}

    assert len(normalize_bars(
        _bars(attrs=mutating("sealed_close")))) == 0
    assert len(normalize_tick_frame(
        _ticks(attrs=mutating("sealed_bid")),
        symbol="XAUUSD")) == 0
    with tempfile.TemporaryDirectory() as tmp:
        logger = TickLogger(tmp, symbol="XAUUSD")
        try:
            tick = {
                "time": datetime.now(timezone.utc),
                "bid": 4000.0, "ask": 4000.2,
                "symbol": "XAUUSD"}
            tick.update(mutating("sealed_bid"))
            assert not logger.log(tick)
        finally:
            logger.close()


@pytest.mark.parametrize("name", [
    "pass_rate", "pwd_index", "token_count",
    "true_range", "real_volume", "official_volume",
    "sealed_volume", "registered_agent",
    "accepted_volume", "xn--mnchen-3ya", "session_open"])
def test_honest_controls_serve(name):
    assert len(normalize_bars(_bars(name))) == 5, name
    assert len(normalize_tick_frame(
        _ticks(name), symbol="XAUUSD")) == 2, name
    df = _ticks()
    df.index.name = name
    assert len(normalize_tick_frame(
        df, symbol="XAUUSD")) == 2, name
    if name != "token_count":
        assert not _secret_export_path(
            Path("/tmp/x") / (name + ".csv")), name


def test_honest_frames_serve():
    assert len(normalize_bars(_bars())) == 5
    assert len(normalize_tick_frame(
        _ticks(), symbol="XAUUSD")) == 2
    assert tick_log is not None
