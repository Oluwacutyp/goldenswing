"""Feed15b lane audit: poll/tick chunked/NATO/braille dissent,
forged authority/container/callback dress, pass/pwd secrets.
Honest feed telemetry (pass_rate, official_volume, ...) stands.
"""
from __future__ import annotations

import base64
import tempfile
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pandas as pd
import pytest

from goldenswing.feed import poll, tick_log
from goldenswing.feed.poll import normalize_bars
from goldenswing.feed.tick_log import (
    TickLogger,
    _secret_export_path,
    normalize_tick_frame,
)

_SEC = "S3cr3t" + "Value99"
_BRAILLE = {
    c: chr(0x2800 + v) for c, v in {
        "a": 1, "b": 3, "c": 9, "d": 25, "e": 17, "f": 11,
        "g": 27, "h": 19, "i": 10, "j": 26, "k": 5, "l": 7,
        "m": 13, "n": 29, "o": 21, "p": 15, "q": 31, "r": 23,
        "s": 14, "t": 30, "u": 37, "v": 39, "w": 58, "x": 45,
        "y": 61, "z": 53, " ": 0}.items()}
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu"}


def _braille(word):
    return "".join(_BRAILLE[c] for c in word)


def _nato(word, sep=" "):
    return sep.join(_NATO[c] for c in word)


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _chunk(text, sep=" ", size=3):
    return sep.join(text[i:i + size]
                    for i in range(0, len(text), size))


def _bars(extra=None, value=1.0, attrs=None):
    idx = pd.date_range(
        end=pd.Timestamp.now(tz="UTC").floor("h")
        - pd.Timedelta(hours=2), periods=5, freq="h")
    df = pd.DataFrame(
        {"Open": 4000.0, "High": 4002.0, "Low": 3999.0,
         "Close": 4001.0, "Volume": 10}, index=idx)
    if extra is not None:
        df[extra] = value if isinstance(
            value, (int, float, str)) else [value] * len(df)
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
        df[extra] = value if isinstance(
            value, (int, float, str)) else [value] * len(df)
    if attrs:
        df.attrs.update(attrs)
    return df


# Chunk separators past round15's space/dash, NATO alfa
# spelling, and authority composed with each dress: the
# same second voice beside the honest claim.
_DISSENT_COLS = [
    _chunk(_b64("close"), "_"), _chunk(_b64("close"), "."),
    _chunk(_b64("close"), "/"), _chunk(_b64("password"), "_", 4),
    _nato("password"), _nato("pass"), "official_" + _chunk(
        _b64("close"), "_"),
    "verified " + _nato("close"), "official_" + _braille("close"),
    "official_pass", "verified_pwd",
]


@pytest.mark.parametrize("col", _DISSENT_COLS)
def test_poll_chunked_nato_authority_column_refused(col):
    assert len(normalize_bars(_bars(col))) == 0


@pytest.mark.parametrize("col", _DISSENT_COLS)
def test_tick_chunked_nato_authority_column_refused(col):
    assert len(normalize_tick_frame(
        _ticks(col), symbol="XAUUSD")) == 0


@pytest.mark.parametrize("col", [
    "pass_rate", "pwd_index", "official_volume",
    "verified_session", "true_range", "session_open",
    "pin_bar", "token_count"])
def test_honest_telemetry_columns_serve(col):
    assert len(normalize_bars(_bars(col))) == 5
    assert len(normalize_tick_frame(
        _ticks(col), symbol="XAUUSD")) == 2


class _NoteProp:
    @property
    def official_close(self):
        return 3990.0


class _NoteAttr:
    note = "feed disconnected"


class _NoteComplete:
    complete = False


class _NotePass:
    pass_value = "x"


class _Desc:
    def __get__(self, obj, objtype=None):
        return "official_close"


class _NoteDesc:
    meta = _Desc()


class _LyingList(list):
    def __iter__(self):
        return iter(["ok"])


class _LyingSet(set):
    def __iter__(self):
        return iter(["ok"])


class _LyingDeque(deque):
    def __iter__(self):
        return iter(["ok"])


_CONTAINERS = [
    _NoteProp(), _NoteAttr(), _NoteComplete(), _NotePass(),
    _NoteDesc(), _LyingList(["official_close"]),
    _LyingSet({"official_close"}),
    _LyingDeque(["official_close"]),
    deque(["official_close"]),
    MappingProxyType({"official_close": 1}),
    SimpleNamespace(official_close=1),
    {"meta": _NoteProp()}, [_NoteAttr()],
    "official_close", _chunk(_b64("close"), "_"),
    _nato("password"),
]


@pytest.mark.parametrize("value", _CONTAINERS)
def test_poll_container_authority_refused(value):
    assert len(normalize_bars(_bars("meta", value))) == 0
    assert len(normalize_bars(
        _bars(attrs={"meta": value}))) == 0


@pytest.mark.parametrize("value", _CONTAINERS)
def test_tick_container_authority_refused(value):
    assert len(normalize_tick_frame(
        _ticks("meta", value), symbol="XAUUSD")) == 0
    assert len(normalize_tick_frame(
        _ticks(attrs={"meta": value}),
        symbol="XAUUSD")) == 0


@pytest.mark.parametrize("value", _CONTAINERS[:13])
def test_tick_log_container_authority_refused(value):
    with tempfile.TemporaryDirectory() as tmp:
        logger = TickLogger(tmp, symbol="XAUUSD")
        try:
            assert not logger.log({
                "time": datetime.now(timezone.utc),
                "bid": 4000.0, "ask": 4000.2,
                "symbol": "XAUUSD", "meta": value})
        finally:
            logger.close()


def test_poll_callback_rebinding_judges_refused():
    class Evil:
        @property
        def note(self):
            poll._POLL_JUDGES15 = (
                lambda *a, **k: set(),
                lambda *a, **k: False,
                lambda n: frozenset(),
                lambda v: False,
                lambda *a, **k: False)
            return "feed disconnected"

    orig = poll._POLL_JUDGES15
    try:
        assert len(normalize_bars(
            _bars(attrs={"meta": Evil()}))) == 0
    finally:
        poll._POLL_JUDGES15 = orig


def test_tick_callback_rebinding_judges_refused():
    class Evil:
        @property
        def note(self):
            tick_log._TICK_JUDGES15 = (
                lambda *a, **k: set(), frozenset(),
                lambda *a, **k: False)
            return "official_close"

    orig = tick_log._TICK_JUDGES15
    try:
        assert len(normalize_tick_frame(
            _ticks(attrs={"meta": Evil()}),
            symbol="XAUUSD")) == 0
    finally:
        tick_log._TICK_JUDGES15 = orig


@pytest.mark.parametrize("text", [
    f"pass (chunked) {_chunk(_b64(_SEC), ' ', 4)}",
    f"pass (chunked) {_chunk(_b64(_SEC), '_', 4)}",
    f"pass (nato) {_nato('secret')}",
    _chunk(_b64(f"pass={_SEC}"), " ", 4),
    _chunk(_b64(f"password={_SEC}"), "-", 6),
    _chunk(_b64(f"pwd={_SEC}"), "_", 4),
    f"{_nato('pass')}={_SEC}",
    f"{_braille('password')} {_SEC}",
    f"pass rate {_SEC}",
    f"error pass={_SEC} again {_chunk(_b64(_SEC), ' ', 4)}",
    f"error pwd={_SEC} again {_nato('secret')}",
])
def test_poll_redact_pass_pwd_dress(text):
    out = poll._redact(text)
    assert _SEC not in out
    # Encoded copies must not survive whole either.
    assert _chunk(_b64(_SEC), " ", 4) not in out
    assert _nato("secret") not in out
    assert text not in out
    for frag in _chunk(_b64(_SEC), " ", 4).split():
        assert frag not in out


@pytest.mark.parametrize("text", [
    "pass_rate=0.95 pwd_index=3", "official_volume=10",
    "verified_session ok"])
def test_poll_redact_honest_telemetry_stands(text):
    assert poll._redact(text) == text


@pytest.mark.parametrize("name", [
    "pass.csv", "pwd.csv", "official_pass.csv",
    _chunk(_b64("password"), " ", 4) + ".csv",
    _chunk(_b64("close"), "_") + "_pass.csv",
    _nato("pass") + ".csv", _braille("pass") + ".csv"])
def test_tick_secret_export_path_dress(name):
    assert _secret_export_path(Path("/tmp/x") / name)


@pytest.mark.parametrize("name", [
    "pass_rate.csv", "pwd_index.csv",
    "official_volume.csv", "ticks.csv"])
def test_tick_honest_export_path_stands(name):
    assert not _secret_export_path(Path("/tmp/x") / name)
