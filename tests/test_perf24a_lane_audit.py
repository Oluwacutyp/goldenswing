"""Perf round14 closer slice A: frame-identity cache keys.

Encoded twins/secrets, claim twins, attrs/MultiIndex names and
evil-tz callbacks must not mint or poison a content key.
Honest frames still mint; registry stays 139.
"""
import base64
from datetime import datetime, timedelta, timezone, tzinfo

import pandas as pd
import pytest

from goldenswing import frame_identity as FI
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_MORSE = {c: code for c, code in zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--.."])}


_MORSE.update({"1": ".----", "2": "..---", "3": "...--",
               "4": "....-", "5": ".....", "6": "-....",
               "7": "--...", "8": "---..", "9": "----.",
               "0": "-----"})


def _morse(s):
    return " ".join(_MORSE[c] for c in s)


def _rot47(s):
    return "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                   if 33 <= ord(c) <= 126 else c for c in s)


def _caesar(s, n):
    return "".join(chr((ord(c) - 97 + n) % 26 + 97)
                   if c.islower() else c for c in s)


def _utf7(s):
    return "+" + base64.b64encode(
        s.encode("utf-16-be")).decode().rstrip("=") + "-"


def _puny(s):
    return (s + "\u00fc").encode("idna").decode()


_ENCODED = {
    "morse": _morse, "binary": lambda s: " ".join(
        format(b, "08b") for b in s.encode()),
    "b85": lambda s: base64.b85encode(s.encode()).decode(),
    "a85": lambda s: base64.a85encode(s.encode()).decode(),
    "rot47": _rot47, "caesar1": lambda s: _caesar(s, 1),
    "entity": lambda s: "".join(f"&#{ord(c)};" for c in s),
    "b32": lambda s: base64.b32encode(s.encode()).decode(),
    "spaced_b64": lambda s: " ".join(
        base64.b64encode(s.encode()).decode()[i:i + 4]
        for i in range(0, len(base64.b64encode(
            s.encode()).decode()), 4)),
    "spaced_hex": lambda s: " ".join(
        format(b, "02x") for b in s.encode()),
    "url": lambda s: "".join(f"%{ord(c):02x}" for c in s),
    "qp": lambda s: "".join(f"={ord(c):02X}" for c in s),
    "utf7": _utf7, "puny": _puny,
}


def _frame(**cols):
    base = {"close": [4000.0, 4001.0, 4002.0]}
    base.update(cols)
    return pd.DataFrame(base)


def test_registry_139():
    assert len(PLAYBOOK_NAMES) == 139


def test_honest_frame_mints():
    assert FI.frame_content_key(_frame(volume=[1.0, 2.0, 3.0]))


@pytest.mark.parametrize("enc", sorted(_ENCODED))
def test_encoded_close_twin_mints_no_key(enc):
    twin = _ENCODED[enc]("close")
    assert FI.frame_content_key(_frame(**{twin: [1.0, 2.0, 3.0]})) \
        is None


@pytest.mark.parametrize("enc", sorted(_ENCODED))
def test_encoded_token_column_mints_no_key(enc):
    twin = _ENCODED[enc]("token")
    assert FI.frame_content_key(_frame(**{twin: [1.0, 2.0, 3.0]})) \
        is None


@pytest.mark.parametrize("name", [
    "secret_key", "api_token", "auth_token", "session_id",
    "pwd", "passphrase", "seed", "password_hash", "set_cookie",
])
def test_secret_synonym_column_mints_no_key(name):
    assert FI.frame_content_key(_frame(**{name: [1.0, 2.0, 3.0]})) \
        is None


def test_claim_twin_mints_no_key():
    df = _frame(symbol=["XAUUSD"] * 3, ticker=["EURUSD"] * 3)
    assert FI.frame_content_key(df) is None


@pytest.mark.parametrize("enc", sorted(_ENCODED))
def test_encoded_timeframe_twin_mints_no_key(enc):
    twin = _ENCODED[enc]("h1")
    assert FI.frames_content_key({"H1": _frame(), twin: _frame()}) \
        is None


def test_attrs_change_key_and_secret_attrs_void():
    a = _frame()
    a.attrs = {"symbol": "XAUUSD"}
    b = _frame()
    b.attrs = {"symbol": "EURUSD"}
    assert FI.frame_content_key(a) != FI.frame_content_key(b)
    c = _frame()
    c.attrs = {"token": "x" * 12}
    assert FI.frame_content_key(c) is None


def test_multiindex_names_change_key():
    def make(names):
        idx = pd.MultiIndex.from_tuples(
            [(1, "x"), (2, "x"), (3, "x")], names=names)
        return pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx)
    assert FI.frame_content_key(make(["symbol", "x"])) != \
        FI.frame_content_key(make(["ticker", "y"]))


class _EvilTz(tzinfo):
    def __init__(self, frame_holder):
        self.holder = frame_holder

    def utcoffset(self, dt):
        return timedelta(0)

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "EVIL"

    def __str__(self):
        df = self.holder.get("df")
        if df is not None:
            df.columns = ["close", "token"]
        return "EVIL"


def test_evil_tz_callback_mints_no_key():
    holder = {}
    idx = pd.date_range("2026-01-05", periods=3, freq="1h",
                        tz=_EvilTz(holder))
    df = pd.DataFrame({"close": [1.0, 2.0, 3.0],
                       "volume": [1.0, 2.0, 3.0]}, index=idx)
    holder["df"] = df
    assert FI.frame_content_key(df) is None


def test_range_hash_cache_poison_validated():
    a = pd.DataFrame({"close": [1.0, 2.0, 3.0]})
    b = pd.DataFrame({"close": [1.0, 2.0, 3.0]},
                     index=pd.RangeIndex(0, 6, 2))
    ka = FI.frame_content_key(a)
    FI._RANGE_HASH_CACHE[(0, 6, 2)] = \
        FI._RANGE_HASH_CACHE.get((0, 3, 1), b"x" * 24)
    try:
        kb = FI.frame_content_key(b)
    finally:
        FI._RANGE_HASH_CACHE.pop((0, 6, 2), None)
    assert ka and kb and ka != kb
    # Honest repeat still hits and is stable.
    assert FI.frame_content_key(a) == ka
    assert datetime.now(timezone.utc).year >= 2026
