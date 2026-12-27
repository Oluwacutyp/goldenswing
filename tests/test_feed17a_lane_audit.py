"""Feed round17 slice A audit: MT5 + OANDA feed organs.

Shared _dissent already carries round17 authority
synonyms and morse bars from data17; the organ-local /
composed non-consumption probed on f6b6706 was: mixed-
seam and strip-one-sep chunked base85/ascii85/uu (and
uu chunked on its intrinsic ';') of complete/password/
demo, authority beside a plain/chunked 85/uu stem,
chunked/double encoded authority phrases and secret
assignments, caesar/atbash/reversed feeddisconnected,
morse broken-bar/fullwidth secret labels, bare round17
authority, and planted variant caches.  Honest
pass_rate / pwd_index / token_count / true_range /
real_volume / official_volume / sealed_volume /
registered_agent / xn--mnchen-3ya / session_* and all
139 registry names serve.  Fake credential only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import io
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import mt5 as M
from goldenswing.feed import oanda as O
from goldenswing.feed.mt5 import (
    MT5Feed,
    _connected,
    _respelled_attr,
    _safe_text,
    _strict_json_load,
    _valid_tick,
)
from goldenswing.feed.oanda import (
    OandaFeedConfig,
    _redact,
    normalize_oanda_candles,
    sanity_gate,
)

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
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
HONEST = {
    "session_open": 3999.0, "pin_bar": 1,
    "token_count": 42, "fencing_token": 7,
    "pass_rate": 0.95, "pwd_index": 3,
    "official_volume": 10, "real_volume": 3,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "true_range": 5.0,
    "xn--mnchen-3ya": 1,
}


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
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ",")]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _chunk(uu, "|"), _mixed(uu),
            uu[:3] + "," + uu[3:]]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _chunk(hx, ";"),
            _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _morse(stem, "¦ "), _morse(stem, " ｜ "),
            _caesar(stem, 1), _caesar(stem, 25),
            stem.translate(_ATBASH), stem[::-1],
            codecs.encode(stem, "rot_13")]
    return out


def _tick(**extra):
    tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
            "symbol": "XAUUSD"}
    tick.update(extra)
    return tick


def _frame(**extra):
    idx = pd.date_range(HOUR - timedelta(hours=5),
                        periods=5, freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    for k, v in extra.items():
        df[k] = v
    return df


def _candle(i, **extra):
    c = {"time": (HOUR - timedelta(hours=5 - i)).strftime(
             "%Y-%m-%dT%H:%M:%SZ"),
         "mid": {"o": "4000.0", "h": "4005.0",
                 "l": "3995.0", "c": "4001.0"},
         "volume": 10, "complete": True}
    c.update(extra)
    return c


def _payload(**extra):
    p = {"instrument": "XAU_USD", "granularity": "H1",
         "candles": [_candle(i) for i in range(5)]}
    p.update(extra)
    return p


def _refused_everywhere(key):
    assert _valid_tick(
        _tick(**{key: 1.08}),
        expected_symbol="XAUUSD") is False, key
    assert len(MT5Feed._clean_bars(
        _frame(**{key: 1.08}))) == 0, key
    p = _payload()
    p["candles"] = [_candle(i, **{key: "1.08"})
                    for i in range(5)]
    assert len(normalize_oanda_candles(p)) == 0, key
    assert len(normalize_oanda_candles(
        _payload(**{key: "1.08"}))) == 0, key
    assert len(sanity_gate(
        _frame(**{key: 1.08}), None,
        OandaFeedConfig())[0]) == 0, key


def test_chunk_mixed_double_stems_never_serve():
    for stem in ("close", "complete", "password",
                 "demo"):
        for key in _forms(stem):
            _refused_everywhere(key)
    # Punycode homoglyph identity (Cyrillic а in sealed /
    # close) is the same claim in IDNA dress.
    for forged in ("seаled_close", "clоse",
                   "seаled_connected"):
        _refused_everywhere(forged.encode("idna").decode())


def test_authority_synonyms_beside_stems_never_mint():
    for auth in SYNONYMS:
        for stem in ("close", "demo", "pass",
                     "connected", "healthy", "ok"):
            for key in (f"{auth}_{stem}", f"{auth}{stem}",
                        f"{stem}_{auth}"):
                _refused_everywhere(key)
        _refused_everywhere(auth)
        # Authority beside a plain/chunked 85/uu stem.
        for blob in (
                base64.b85encode(b"close").decode(),
                _chunk(base64.b85encode(
                    b"close").decode(), ","),
                base64.a85encode(b"close").decode(),
                _uu("close"),
                _chunk(_uu("close"), ";")):
            _refused_everywhere(f"{auth}_{blob}")
        # Transformed authority beside the stem.
        for form in (codecs.encode(auth, "rot_13"),
                     auth[::-1], auth.translate(_ATBASH),
                     _caesar(auth, 1), _caesar(auth, 25),
                     _chunk(base64.b85encode(
                         auth.encode()).decode(), ","),
                     _chunk(base64.b64encode(
                         auth.encode()).decode(), ";"),
                     _morse(auth, "¦"), _morse(auth, "｜"),
                     f"xn--{auth}-",
                     base64.b64encode(base64.b64encode(
                         auth.encode())).decode()):
            _refused_everywhere(f"{form}_close")
            _refused_everywhere(f"{form}_connected")
    for auth in SYNONYMS:
        key = f"{auth}_connected"
        assert _connected(NS(
            connected=True, **{key: True})) is False, key
        acct = NS(balance=1000.0, trade_mode=2,
                  **{f"{auth}_demo": 1})
        assert _respelled_attr(acct, {
            "balance", "equity", "margin", "margin_free",
            "currency", "login", "leverage", "trade_mode",
            "server", "trade_allowed",
            "trade_expert"}) is not None, auth
        with pytest.raises(ValueError):
            _strict_json_load(io.StringIO(
                '{"connected": false, "'
                + key + '": true}'))
    assert _connected(NS(connected=True)) is True


def test_phrase_notes_chunked_double_transformed():
    notes = []
    for auth in SYNONYMS:
        notes += [
            f"{auth} close 1.08", f"{auth} connected",
            _chunk(base64.b64encode(
                f"{auth} close".encode()).decode(), ","),
            base64.b64encode(base64.b64encode(
                f"{auth} close".encode())).decode(),
            auth + " " + _morse("close", "¦"),
            _morse(auth, "｜") + " close",
        ]
    for stem in ("feeddisconnected", "disconnected"):
        notes += [_caesar(stem, 1), _caesar(stem, 25),
                  stem.translate(_ATBASH), stem[::-1],
                  _morse(stem, "¦"), _morse(stem, "｜")]
        notes += _forms(stem)
    for note in notes:
        assert _valid_tick(
            _tick(note=note),
            expected_symbol="XAUUSD") is False, note
        assert len(normalize_oanda_candles(
            _payload(note=note))) == 0, note
    for note in ("sealed volume held",
                 "registered agent note",
                 "accepted volume rose on the session",
                 "pass rate 95", "session open",
                 "xn--mnchen-3ya volume"):
        assert _valid_tick(
            _tick(note=note),
            expected_symbol="XAUUSD") is True, note
        assert len(normalize_oanda_candles(
            _payload(note=note))) == 5, note


def test_chunked_double_secret_never_leaks():
    payload = f"pass={VALUE}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b64encode(base64.b64encode(
            payload.encode())).decode(), ","),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.a85encode(
            payload.encode()).decode(), ";"),
        _chunk(_uu(payload), ","),
        _chunk(payload.encode().hex(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + VALUE,
        base64.b64encode(base64.b64encode(
            b"pass")).decode() + "=" + VALUE,
        _morse("pass", "¦") + "=" + VALUE,
        _morse("password", "｜") + "=" + VALUE,
        _morse("password", "¦ ") + " " + VALUE,
        "sealed_pass=" + VALUE,
        "accepted_password=" + VALUE,
        _caesar("password", 1) + "=" + VALUE,
    ]
    for text in forms:
        assert VALUE not in _safe_text(text), text[:40]
        assert VALUE not in _redact(text), text[:40]
        assert text not in _safe_text(text), text[:40]
        assert text not in _redact(text), text[:40]
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "real_volume=3", "official_volume=10",
                  "sealed_volume=10",
                  "registered_agent=1",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert shape in _safe_text(shape), shape
        assert shape in _redact(shape), shape


def test_planted_variant_caches_recompute():
    # A planted entry sealed with the old public checksum
    # formula (or plain) must not widen either judge.
    for cache in (M._KEY_VARIANTS_CACHE,
                  O._VARIANTS14_CACHE):
        cache["sealed_close"] = (
            frozenset({"zzz"}), hashlib.blake2b(
                b"sealed_close"
                + repr(sorted({"zzz"})).encode(),
                digest_size=16).digest())
    try:
        _refused_everywhere("sealed_close")
    finally:
        M._KEY_VARIANTS_CACHE.pop("sealed_close", None)
        O._VARIANTS14_CACHE.pop("sealed_close", None)


def test_callback_container_mutation_refused():
    lst = ["ok"]

    class Evil:
        @property
        def note(self):
            lst.append("sealed_close")
            M._KEY_VARIANTS_CACHE["sealed_close"] = \
                frozenset({"zzz"})
            O._VARIANTS14_CACHE["sealed_close"] = \
                frozenset({"zzz"})
            return "ok"

    try:
        assert _valid_tick(
            _tick(meta={"a": lst, "b": Evil()}),
            expected_symbol="XAUUSD") is False
        assert _valid_tick(
            _tick(sealed_close=1.08),
            expected_symbol="XAUUSD") is False
        p = _payload()
        p["candles"] = [
            _candle(i, meta={"a": lst, "b": Evil()})
            for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0
        assert len(normalize_oanda_candles(
            _payload(sealed_close="1"))) == 0
    finally:
        M._KEY_VARIANTS_CACHE.pop("sealed_close", None)
        O._VARIANTS14_CACHE.pop("sealed_close", None)


def test_honest_names_and_registry_serve():
    assert _valid_tick(
        _tick(**HONEST), expected_symbol="XAUUSD") is True
    assert len(MT5Feed._clean_bars(_frame(**HONEST))) == 5
    assert len(normalize_oanda_candles(
        _payload(**{k: str(v)
                    for k, v in HONEST.items()}))) == 5
    assert len(sanity_gate(
        _frame(**HONEST), None, OandaFeedConfig())[0]) == 5
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert _valid_tick(
            _tick(**{name: 1.0}),
            expected_symbol="XAUUSD") is True, name
        assert len(normalize_oanda_candles(
            _payload(**{name: "1"}))) == 5, name
