"""Feed16b lane audit: poll/tick organ-local non-consumption of
round16 births (base85/ascii85/uu/morse/punycode/transformed
authority) and callback/container mutation minting a verdict.
Honest telemetry (pass_rate, official_volume, real_volume,
true_range, xn--mnchen-3ya, approved_volume) stands.
"""
from __future__ import annotations

import base64
import binascii
import codecs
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
    export_tick_history,
    normalize_tick_frame,
)

_SEC = "S3cr3t" + "Value99"
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..", "j": ".---",
    "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---",
    "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _morse_uni(word):
    return " ".join(
        _MORSE[c].replace(".", "·").replace("-", "−")
        for c in word)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _b85(word):
    return base64.b85encode(word.encode()).decode()


def _a85(word):
    return base64.a85encode(word.encode()).decode()


def _atbash(word):
    return word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _caesar(word, n=3):
    return "".join(
        chr((ord(c) - 97 + n) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + n) % 26 + 65) if c.isupper()
        else c for c in word)


def _births(word):
    return [
        _b85(word), _a85(word), _uu(word), _morse(word),
        _morse(word, "/"), _morse(word, "|"), _morse_uni(word),
        f"xn--{word}-", (word + "ü").encode("idna").decode(),
        codecs.encode(word, "rot_13"), word[::-1],
        _atbash(word), _caesar(word)]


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


# Tick frame meta names were never judged: every birth of
# bid, every authority synonym over bid, and transformed
# authority beside bid rode the index/columns name whole.
_TICK_META = _births("bid") + [
    f"{a}_bid" for a in (
        "approved", "validated", "attested", "endorsed",
        "sanctioned", "legitimate", "legit", "officially")
] + [
    codecs.encode("official", "rot_13") + "_bid",
    _b85("official") + "_bid", _uu("official") + "_bid",
    _morse("official") + " bid",
    "oscar foxtrot foxtrot india charlie india alfa lima bid",
    "xn--official-e6abid",
]


@pytest.mark.parametrize("name", _TICK_META)
def test_tick_frame_meta_names_refused(name):
    df = _ticks()
    df.index.name = name
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 0
    df = _ticks()
    df.columns.name = name
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 0


def test_poll_puny_ova_glued_authority_refused():
    assert len(normalize_bars(_bars("xn--official-e6aclose"))) == 0
    assert len(normalize_bars(
        _bars(attrs={"meta": "xn--official-e6aclose"}))) == 0


class _TickFrameProp(pd.DataFrame):
    @property
    def _constructor(self):
        return _TickFrameProp

    @property
    def official_bid(self):
        return 3990.0


class _TickFrameAttr(pd.DataFrame):
    @property
    def _constructor(self):
        return _TickFrameAttr

    note = "feed disconnected"


def test_tick_frame_subclass_descriptor_refused():
    assert len(normalize_tick_frame(
        _TickFrameProp(_ticks()), symbol="XAUUSD")) == 0
    assert len(normalize_tick_frame(
        _TickFrameAttr(_ticks()), symbol="XAUUSD")) == 0


@pytest.mark.parametrize("name", [
    "pass_rate", "official_volume", "real_volume",
    "true_range", "xn--mnchen-3ya", "approved_volume"])
def test_honest_controls_serve(name):
    assert len(normalize_bars(_bars(name))) == 5
    assert len(normalize_tick_frame(
        _ticks(name), symbol="XAUUSD")) == 2
    df = _ticks()
    df.index.name = name
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 2
    assert not _secret_export_path(Path("/tmp/x") / (name + ".csv"))
    assert poll._redact(f"{name}=10") == f"{name}=10"


def test_honest_tick_meta_names_serve():
    for name in ("time", "timestamp", "bid", "ask", "symbol",
                 "volume", "spread"):
        df = _ticks()
        df.index.name = name
        assert len(normalize_tick_frame(
            df, symbol="XAUUSD")) == 2, name


# Redaction: an encoded secret label beside a bare value,
# a uu/morse-unicode label assignment, and a second copy
# of the value in ascii85/uu/caesar dress rode verbatim.
@pytest.mark.parametrize("label", _births("password"))
def test_poll_redact_encoded_label_bare_value(label):
    out = poll._redact(f"error {label} {_SEC}")
    assert _SEC not in out


@pytest.mark.parametrize("text", [
    f"{_uu('password')}: {_SEC}",
    f"{_morse_uni('password')}={_SEC}",
    f"{_morse_uni('password')}: {_SEC}",
])
def test_poll_redact_uu_morse_unicode_label_assign(text):
    assert _SEC not in poll._redact(text)


@pytest.mark.parametrize("enc", [_a85, _uu, _caesar])
def test_poll_redact_encoded_tail(enc):
    out = poll._redact(f"error password={_SEC} again {enc(_SEC)}")
    assert enc(_SEC) not in out
    assert _SEC not in out


def test_tick_export_path_morse_slash_secret():
    path = Path("/tmp/x") / (_morse("password", "/") + ".csv")
    assert _secret_export_path(path)


# Authority/encoded dress on the series label itself is
# not a broker symbol: it hid the series from scale and
# symbol judging while stamping every warehouse row.
@pytest.mark.parametrize("symbol", [
    "approved_XAUUSD", "official_XAUUSD", "xn--xauusd-",
    "xn--eurusd-"])
def test_tick_dressed_symbol_label_refused(symbol):
    assert len(normalize_tick_frame(
        _ticks(), symbol=symbol)) == 0
    with tempfile.TemporaryDirectory() as tmp:
        logger = TickLogger(tmp, symbol=symbol)
        try:
            assert not logger.log({
                "time": datetime.now(timezone.utc),
                "bid": 4000.0, "ask": 4000.2, "symbol": symbol})
        finally:
            logger.close()


# Callback mutation minting the verdict: rebinding the
# organ's helper globals, poisoning its judge caches with
# a checksummed entry, mutating a container after it was
# scanned, and a descriptor flipping after the first read.
def test_poll_len_callback_rebinding_meta_judge():
    orig = poll._frame_meta_dissent14

    class EvilFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilFrame

        def __len__(self):
            poll._frame_meta_dissent14 = lambda *a, **k: False
            return super().__len__()

    try:
        df = EvilFrame(_bars())
        df.attrs["approved_close"] = 1
        assert len(normalize_bars(df)) == 0
    finally:
        poll._frame_meta_dissent14 = orig


def test_poll_callback_cache_poisoning_refused():
    df = _bars("approved_close")

    class Evil:
        @property
        def note(self):
            key = ("approved_close", id(poll._norm_name))
            poll._VARIANTS14_CACHE[key] = poll._cache_entry16(
                key, frozenset())
            poll._PHRASE14_CACHE["feed disconnected"] = \
                poll._cache_entry16("feed disconnected", False)
            return "ok"

    df.attrs["meta"] = Evil()
    try:
        assert len(normalize_bars(df)) == 0
    finally:
        poll._VARIANTS14_CACHE.pop(
            ("approved_close", id(poll._norm_name)), None)
        poll._PHRASE14_CACHE.pop("feed disconnected", None)


def test_poll_phrase_cache_poisoning_refused():
    df = _bars("meta", "feed disconnected")

    class Evil:
        @property
        def note(self):
            poll._PHRASE14_CACHE["feed disconnected"] = \
                poll._cache_entry16("feed disconnected", False)
            return "ok"

    df.attrs["evil"] = Evil()
    try:
        assert len(normalize_bars(df)) == 0
    finally:
        poll._PHRASE14_CACHE.pop("feed disconnected", None)


def _mutating_attrs(stem):
    lst = ["ok"]

    class Evil:
        @property
        def note(self):
            lst.append(stem)
            return "ok"

    return {"a": lst, "b": Evil()}


def test_poll_container_mutation_during_scan_refused():
    assert len(normalize_bars(_bars(
        attrs=_mutating_attrs("approved_close")))) == 0


def test_tick_container_mutation_during_scan_refused():
    assert len(normalize_tick_frame(_ticks(
        attrs=_mutating_attrs("approved_bid")),
        symbol="XAUUSD")) == 0


def test_logger_container_mutation_during_scan_refused():
    with tempfile.TemporaryDirectory() as tmp:
        logger = TickLogger(tmp, symbol="XAUUSD")
        try:
            tick = {
                "time": datetime.now(timezone.utc),
                "bid": 4000.0, "ask": 4000.2, "symbol": "XAUUSD"}
            tick.update(_mutating_attrs("approved_bid"))
            assert not logger.log(tick)
        finally:
            logger.close()


def _flipping(stem):
    class Flip:
        def __init__(self):
            self.n = 0

        @property
        def note(self):
            self.n += 1
            return "ok" if self.n == 1 else stem

    return Flip()


def test_poll_descriptor_flip_refused():
    assert len(normalize_bars(_bars(
        attrs={"meta": _flipping("feed disconnected")}))) == 0


def test_tick_descriptor_flip_refused():
    assert len(normalize_tick_frame(_ticks(
        attrs={"meta": _flipping("approved_bid")}),
        symbol="XAUUSD")) == 0


def test_redact_str_callback_rebinding_dress():
    orig = (poll._redact_dress14, poll._redact_encoded13)

    class EvilStr(str):
        def __str__(self):
            poll._redact_dress14 = lambda t, n: t
            poll._redact_encoded13 = lambda t: t
            return str.__str__(self)

    try:
        out = poll._redact(
            EvilStr(f"{codecs.encode('password', 'rot_13')}={_SEC}"))
        assert _SEC not in out
    finally:
        poll._redact_dress14, poll._redact_encoded13 = orig


def test_export_feed_callback_rebinding_normalize():
    orig = tick_log.normalize_tick_frame

    class Feed:
        symbol = "XAUUSD"

        def ticks_range(self, start, end):
            tick_log.normalize_tick_frame = (
                lambda df, symbol="": orig(
                    _ticks(), symbol="XAUUSD"))
            return _ticks("approved_bid")

    try:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.csv"
            with pytest.raises(ValueError):
                export_tick_history(
                    Feed(),
                    datetime.now(timezone.utc) - timedelta(days=1),
                    datetime.now(timezone.utc) + timedelta(hours=1),
                    out)
            assert not out.exists()
    finally:
        tick_log.normalize_tick_frame = orig


def test_export_path_callback_rebinding_secret_check():
    orig = tick_log._secret_export_path

    class EvilPath(Path):
        def __fspath__(self):
            tick_log._secret_export_path = lambda p: False
            return super().__fspath__()

    class Feed:
        symbol = "XAUUSD"

        def ticks_range(self, start, end):
            return _ticks()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            out = EvilPath(tmp) / "password.csv"
            with pytest.raises(ValueError):
                export_tick_history(
                    Feed(),
                    datetime.now(timezone.utc) - timedelta(days=1),
                    datetime.now(timezone.utc) + timedelta(hours=1),
                    out)
            assert not (Path(tmp) / "password.csv").exists()
    finally:
        tick_log._secret_export_path = orig
