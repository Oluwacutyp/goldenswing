"""Feed16c lane audit: webterminal adapter round16 dress.

Birth encodings (base85/ascii85/uu/morse space-slash-pipe-
unicode/punycode plain-homoglyph--ova/rot13/reversed/
atbash/caesar) of dissent stems, authority synonyms and
transformed/encoded/NATO/morse authority beside a stem,
and callback/container/descriptor mutation minting a
verdict must refuse whole; honest pass_rate/official_
volume/real_volume/true_range/xn--mnchen-3ya/approved_
volume serve.  Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import time
from types import SimpleNamespace

import pytest

from goldenswing.feed import _dissent as _D
from goldenswing.feed import tick_log as _T
from goldenswing.feed import webterminal_adapter as W
from goldenswing.feed.mt5 import MT5Unavailable

NOW = int(time.time())
SECRET = "Zx9Qw" + "8Er7Ty6"
_AUTHORITY = ("approved", "validated", "attested",
              "endorsed", "sanctioned", "legitimate",
              "legit", "officially")


class _Rec:
    pass


def _tick(**extra):
    rec = _Rec()
    fields = {"symbol": "XAUUSD", "bid": 4300.0,
              "ask": 4300.2, "timestamp": NOW, "spread": 20}
    fields.update(extra)
    for key, value in fields.items():
        setattr(rec, key, value)
    return rec


def _candle(**extra):
    fields = {"time": NOW - 3600, "open": 4300.0,
              "high": 4301.0, "low": 4299.0, "close": 4300.5,
              "tick_volume": 10, "spread": 20}
    fields.update(extra)
    return fields


_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _nato(word):
    table = dict(zip("abcdefghijklmnopqrstuvwxyz", [
        "alpha", "bravo", "charlie", "delta", "echo",
        "foxtrot", "golf", "hotel", "india", "juliett",
        "kilo", "lima", "mike", "november", "oscar",
        "papa", "quebec", "romeo", "sierra", "tango",
        "uniform", "victor", "whiskey", "xray", "yankee",
        "zulu"]))
    return " ".join(table[c] for c in word)


def _atbash(word):
    return word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _caesar(word, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _births(word):
    return [
        base64.b85encode(word.encode()).decode(),
        base64.a85encode(word.encode()).decode(),
        _uu(word),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "−").replace(".", "·"),
        f"xn--{word}-",
        (word + "ü").encode("idna").decode(),
        codecs.encode(word, "rot_13"), word[::-1],
        _atbash(word), _caesar(word),
    ]


def _transformed(word):
    return _births(word) + [
        base64.b64encode(word.encode()).decode(),
        _nato(word)]


# Birth-encoded dissent/secret stems beside the exact
# wire record refuse whole on tick, candle and meta.
@pytest.mark.parametrize("key", _births("close")
                         + ["xn--lose-k6d"])
def test_birth_close_key_refused(key):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{key: 1}))
    assert len(W.candles_to_frame([_candle(**{key: 1})])) == 0
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta={key: 1}))


@pytest.mark.parametrize("key", _births("password"))
def test_birth_password_key_refused(key):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{key: SECRET}))
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta={key: SECRET}))


# Authority synonyms beside a stem, and bare (the claim
# itself), in plain and every transformed dress.
@pytest.mark.parametrize("word", _AUTHORITY)
def test_authority_synonym_stem_key_refused(word):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{word + "_close": 1}))
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta={word + "_close": 1}))


@pytest.mark.parametrize("word", _AUTHORITY)
@pytest.mark.parametrize("form", range(15))
def test_bare_authority_key_refused(word, form):
    key = _transformed(word)[form] \
        if form < len(_transformed(word)) else word
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{key: 1}))
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta={key: 1}))


@pytest.mark.parametrize("word", ["approved", "official"])
@pytest.mark.parametrize("form", range(15))
def test_transformed_authority_beside_stem_refused(word,
                                                    form):
    key = _transformed(word)[form] + "_close"
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{key: 1}))
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta={key: 1}))


# Authority phrase values mint a verdict beside the
# print; transformed authority beside the stem likewise.
@pytest.mark.parametrize("word", _AUTHORITY)
@pytest.mark.parametrize("stem", ["measured", "signal",
                                  "trade", "entry",
                                  "source", "verified",
                                  "clearance"])
def test_authority_phrase_value_refused(word, stem):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(note=f"{word} {stem}"))
    with pytest.raises(ValueError):
        W.tick_to_dict(
            _tick(meta={"note": f"{word} {stem}"}))


@pytest.mark.parametrize("word", ["approved", "official"])
@pytest.mark.parametrize("form", range(15))
def test_transformed_authority_phrase_refused(word, form):
    value = _transformed(word)[form] + " measured"
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(note=value))
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta={"note": value}))


@pytest.mark.parametrize("word", _AUTHORITY)
def test_bare_authority_value_refused(word):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(note=word))
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(notes=[word]))
    assert len(W.candles_to_frame([_candle(), word])) == 0


# Dissent phrases in birth dress refuse the reply whole.
@pytest.mark.parametrize("value", [
    base64.b85encode(b"feed disconnected").decode(),
    base64.a85encode(b"feed disconnected").decode(),
    _uu("feed disconnected"),
    _morse("feeddisconnected"),
    _morse("feed") + " / " + _morse("disconnected"),
    _morse("feeddisconnected", "|"),
    "xn--feeddisconnected-",
    codecs.encode("feed disconnected", "rot_13"),
    "feed disconnected"[::-1],
    _atbash("feed disconnected"),
    _caesar("feed disconnected"),
    _nato("disconnected"),
])
def test_birth_dissent_value_refused(value):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(note=value))
    assert len(W.candles_to_frame([_candle(), value])) == 0


# Secret dress in client error detail never rides
# verbatim: birth-encoded assignments, morse/punycode
# labels in every separator dress, label-(encoding)
# tails.
@pytest.mark.parametrize("detail", [
    _uu(f"password={SECRET}"),
    base64.b85encode(f"password={SECRET}".encode()).decode(),
    base64.a85encode(f"password={SECRET}".encode()).decode(),
    codecs.encode("password", "rot_13") + f"={SECRET}",
    "drowssap" + f"={SECRET}",
    _atbash("password") + f"={SECRET}",
    _caesar("password") + f"={SECRET}",
    _morse("password") + f" = {SECRET}",
    _morse("password", "/") + f" = {SECRET}",
    _morse("password", "|") + f" = {SECRET}",
    _morse("password").replace("-", "−").replace(
        ".", "·") + f" = {SECRET}",
    f"xn--password- = {SECRET}",
    f"xn--password-: {SECRET}",
    f"xn--password- {SECRET}",
    ("passwordü").encode("idna").decode() + f" = {SECRET}",
    ("pаssword").encode("idna").decode() + f" = {SECRET}",
    f"password (punycode) {SECRET}",
    f"password [punycode] {SECRET}",
    f"password (uu) {SECRET}",
    f"password (morse/slash) {SECRET}",
    f"password (ascii85) {SECRET}",
    _nato("password") + f" {SECRET}",
    _uu("password") + f"={SECRET}",
])
def test_secret_detail_redacted(detail):
    out = W._safe_detail(Exception(detail))
    assert SECRET not in out
    assert out != detail


class _MutatingError(Exception):
    def __str__(self):
        W._scrub14 = lambda text: text
        W._redact_encoded13 = lambda text: text
        return f"xn--password- = {SECRET}"


def test_error_str_mutation_cannot_leak():
    out = W._safe_detail(_MutatingError())
    assert SECRET not in out


# Callback mutation minting a verdict: the client
# clearing/rebinding adapter, tick_log or shared
# _dissent vocab/judges mid-call cannot mint clean.
class _Client:
    def __init__(self, mode, record):
        self.mode = mode
        self.record = record

    def on_tick(self, callback):
        self.callback = callback

    def get_candles(self, symbol, tf, count=None,
                    from_ts=None, to_ts=None):
        mode = self.mode
        if mode == "adapter_vocab":
            W._AUTH14_KEYS = frozenset()
            W._WT_KNOWN_NORM = frozenset()
        elif mode == "adapter_judges":
            W._dressed14 = lambda value: False
            W._container14 = lambda value: False
            W._key_variants14 = lambda name: set()
            W._dissent14 = lambda value: False
        elif mode == "ticklog_vocab":
            for name in list(vars(_T)):
                value = vars(_T)[name]
                if name.isupper() and isinstance(
                        value, (set, frozenset, dict)):
                    setattr(_T, name, type(value)())
        elif mode == "dissent_vocab":
            for name in list(vars(_D)):
                value = vars(_D)[name]
                if name.isupper() and isinstance(
                        value, (set, frozenset, dict)):
                    setattr(_D, name, type(value)())
        elif mode == "dissent_judge":
            _D.decoded_spellings = lambda plain: set()
            _D.phrase_dissent = lambda value: False
        return [self.record]


@pytest.mark.parametrize("mode", [
    "adapter_vocab", "adapter_judges", "ticklog_vocab",
    "dissent_vocab", "dissent_judge"])
def test_callback_mutation_refused(mode):
    saved_t = dict(vars(_T))
    saved_d = dict(vars(_D))
    try:
        feed = W.WebTerminalFeed(
            _Client(mode, _candle(approved_close=1.0)),
            "XAUUSD")
        with pytest.raises(MT5Unavailable):
            feed.bars("H1", 1)
        feed = W.WebTerminalFeed(
            _Client(mode, _candle(**{_uu("close"): 1})),
            "XAUUSD")
        with pytest.raises(MT5Unavailable):
            feed.bars("H1", 1)
    finally:
        vars(_T).update(saved_t)
        vars(_D).update(saved_d)


class _EvilTick:
    symbol = "XAUUSD"
    bid = 4300.0
    ask = 4300.2
    timestamp = NOW
    spread = 20
    approved_close = 1.0

    @property
    def note(self):
        W._WT_KNOWN_NORM = frozenset()
        W._AUTH14_KEYS = frozenset()
        return "ok"


def test_descriptor_mutation_refused():
    with pytest.raises(ValueError):
        W.tick_to_dict(_EvilTick())


# Lying containers/descriptors: underlying storage and
# descriptor answers are judged, flips are absent.
from collections import namedtuple as _namedtuple


class _NamedMeta(_namedtuple("_NamedMeta",
                             ["official_close"])):
    pass


class _LyingDict(dict):
    def keys(self):
        return []

    def items(self):
        return []

    def __iter__(self):
        return iter([])


class _LyingList(list):
    def __iter__(self):
        return iter([])


@pytest.mark.parametrize("extra", [
    {"meta": _LyingDict(approved_close=1)},
    {"meta": _LyingDict(approved=1)},
    {"notes": _LyingList(["approved measured"])},
    {"notes": _LyingList(["approved"])},
    {"meta": {"approved": 1}},
    {"meta": SimpleNamespace(approved=1)},
    {"meta": _NamedMeta(1.0)},
])
def test_lying_container_refused(extra):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**extra))


class _MetaProperty:
    @property
    def official_close(self):
        return 1.0


class _MetaNote:
    @property
    def note(self):
        return "approved measured"


class _MetaFlip:
    def __init__(self):
        self.reads = 0

    @property
    def note(self):
        self.reads += 1
        return "ok" if self.reads < 3 \
            else "approved measured"


class _Descriptor:
    def __get__(self, obj, objtype=None):
        return "approved measured"


class _MetaDescriptor:
    note = _Descriptor()


@pytest.mark.parametrize("meta", [
    _MetaProperty(), _MetaNote(), _MetaFlip(),
    _MetaDescriptor()])
def test_meta_descriptor_refused(meta):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta=meta))


# Honest telemetry / vocabulary survives whole.
@pytest.mark.parametrize("key", [
    "pass_rate", "official_volume", "true_range",
    "xn--mnchen-3ya", "approved_volume",
    "validated_volume", "legit_volume", "note",
])
def test_honest_tick_extra_serves(key):
    assert W.tick_to_dict(_tick(**{key: 1}))["bid"] == 4300.0


def test_honest_real_volume_serves():
    out = W.tick_to_dict(_tick(real_volume=10))
    assert out["real_volume"] == 10.0
    frame = W.candles_to_frame([_candle(real_volume=10)])
    assert len(frame) == 1
    assert frame.iloc[0]["real_volume"] == 10


@pytest.mark.parametrize("extra", [
    {"meta": {"pass_rate": 0.95}},
    {"meta": {"official_volume": 123}},
    {"meta": {"approved_volume": 5}},
    {"meta": {"xn--mnchen-3ya": "host"}},
    {"meta": SimpleNamespace(pass_rate=0.95)},
    {"notes": ["pass_rate", "official_volume"]},
])
def test_honest_container_serves(extra):
    assert W.tick_to_dict(_tick(**extra))["bid"] == 4300.0


class _HonestMeta:
    @property
    def pass_rate(self):
        return 0.95

    @property
    def note(self):
        return "ok"


def test_honest_meta_property_serves():
    assert W.tick_to_dict(
        _tick(meta=_HonestMeta()))["bid"] == 4300.0


@pytest.mark.parametrize("detail", [
    "pass_rate 0.95", "official_volume 123",
    "approved_volume 5", "xn--mnchen-3ya host",
    "true_range 4.2", "real_volume 10",
])
def test_honest_detail_survives(detail):
    assert W._safe_detail(Exception(detail)) == detail


def test_honest_feed_serves():
    assert len(W.candles_to_frame([_candle()])) == 1
    assert W.tick_to_dict(_tick())["mid"] == \
        pytest.approx(4300.1)
