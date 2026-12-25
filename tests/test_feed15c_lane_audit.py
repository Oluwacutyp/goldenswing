"""Feed15c lane audit: webterminal adapter round15 dress.

Chunked/NATO/braille dissent and forged-authority claims
beside the exact wire record, pass/pwd secret dress, and
container/callback forgeries must refuse whole; honest
pass_rate/pwd_index/session telemetry and the honest feed
serve.  Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from goldenswing.feed import webterminal_adapter as W
from goldenswing.feed.mt5 import MT5Unavailable

NOW = int(time.time())
SECRET = "".join(["Zx9", "Qw7", "Er5", "Ty3", "Ui8"])  # noqa: FLY002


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


def _braille(text):
    table = dict(zip(
        "abcdefghijklmnopqrstuvwxyz ",
        "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠀"))
    return "".join(table[c] for c in text)


def _nato(text):
    table = dict(zip(
        "abcdefghijklmnopqrstuvwxyz",
        ["alpha", "bravo", "charlie", "delta", "echo",
         "foxtrot", "golf", "hotel", "india", "juliett",
         "kilo", "lima", "mike", "november", "oscar",
         "papa", "quebec", "romeo", "sierra", "tango",
         "uniform", "victor", "whiskey", "xray", "yankee",
         "zulu"]))
    return " ".join(table[c] for c in text)


def _chunk(text, sep=" "):
    body = base64.b64encode(text.encode()).decode()
    return sep.join(body[i:i + 4] for i in range(0, len(body), 4))


# Forged authority / chunked / NATO / braille dissent keys
# beside the exact tick refuse whole (round15 consumption).
@pytest.mark.parametrize("key", [
    "official_close", "verified_bid", "true_close",
    "officialclose", "close_official", "canonical_symbol",
    _chunk("close"), "63-6c-6f-73-65", _nato("close"),
    _nato("close").replace(" ", ""), _braille("close"),
    "official " + _chunk("close"),
    "official_" + _braille("close"),
    base64.b32hexencode(b"close").decode(),
])
def test_forged_authority_tick_key_refused(key):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{key: 1}))


# Pass/pwd secret dress as an extra claim refuses whole,
# in every round15 alphabet, on tick and candle alike.
@pytest.mark.parametrize("key", [
    "pass", "pwd", "passwd", "passcode", "pass_code",
    "pwd_value", "pass_value", "pwd_hash", "user_pass",
    "official_pass", "official_pwd", _chunk("pwd"),
    _nato("pwd"), _braille("pwd"), _chunk("pass"),
])
def test_pass_pwd_tick_key_refused(key):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{key: SECRET}))


@pytest.mark.parametrize("key", ["pass", "pwd", "passwd",
                                 "official_close",
                                 _chunk("close")])
def test_pass_pwd_candle_key_absent(key):
    assert len(W.candles_to_frame([_candle(**{key: SECRET})])) == 0


# Container extras: namespace/dataclass/slots/plain-object
# stored names are claims, not ignorable extras.
@dataclass
class _Meta:
    official_close: float = 1.0


class _Slots:
    __slots__ = ("official_close",)

    def __init__(self):
        self.official_close = 1.0


class _Plain:
    def __init__(self):
        self.official_close = 1.0


@pytest.mark.parametrize("extra", [
    {"meta": {"official_close": 1}},
    {"meta": {"pass": SECRET}},
    {"notes": [_chunk("close")]},
    {"notes": [_nato("close")]},
    {"notes": [_braille("close")]},
    {"meta": SimpleNamespace(official_close=1)},
    {"meta": SimpleNamespace(pwd=SECRET)},
    {"meta": _Meta()},
    {"meta": _Slots()},
    {"meta": _Plain()},
])
def test_container_dissent_refused(extra):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**extra))


# Stream dissent in round15 dress refuses the reply whole.
@pytest.mark.parametrize("item", [
    _chunk("feed disconnected"), _nato("disconnected"),
    _braille("disconnected"), "official_close",
    {_chunk("close"): 1}, {"official_close": 1},
    {"pass": SECRET},
])
def test_stream_dissent_refuses_reply(item):
    assert len(W.candles_to_frame([_candle(), item])) == 0


# Secret dress in client error detail never rides verbatim:
# encoded-label tails, NATO/braille labels, chunked and
# dash-hex assignments.
@pytest.mark.parametrize("detail", [
    f"password (nato) {SECRET}",
    f"password (braille) {SECRET}",
    f"password (chunked) {SECRET}",
    f"password (base32hex) {SECRET}",
    f"pwd (nato) {SECRET}",
    f"{_nato('password')} {SECRET}",
    f"{_braille('password')} {SECRET}",
    _chunk(f"password={SECRET}"),
    _chunk(f"pwd={SECRET}"),
    "-".join(f"password={SECRET}".encode().hex()[i:i + 2]
             for i in range(0, len(f"password={SECRET}") * 2, 2)),
    f"pass {SECRET}", f"pwd={SECRET}",
])
def test_secret_detail_redacted(detail):
    out = W._safe_detail(Exception(detail))
    assert SECRET not in out
    # Encoded assignments are the credential in another
    # alphabet: the encoded form must not ride either.
    assert out != detail


# Callback forgery: the client mutating adapter vocab /
# rebinding judges mid-call cannot mint a clean record.
class _Client:
    def __init__(self, mode):
        self.mode = mode

    def on_tick(self, callback):
        self.callback = callback

    def get_candles(self, symbol, tf, count=None,
                    from_ts=None, to_ts=None):
        if self.mode == "clear":
            W._WT_KNOWN_NORM = frozenset()
        elif self.mode == "rebind":
            W._dissent14 = lambda value: False
            W._container14 = lambda value: False
        elif self.mode == "keys":
            W._key_variants14 = lambda name: set()
        return [_candle(official_close=1.0)]


@pytest.mark.parametrize("mode", ["clear", "rebind", "keys"])
def test_callback_vocab_mutation_refused(mode):
    feed = W.WebTerminalFeed(_Client(mode), "XAUUSD")
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 1)


# Honest telemetry / vocabulary survives whole.
@pytest.mark.parametrize("key", [
    "pass_rate", "pwd_index", "pwd_changed_at",
    "official_volume", "verified_session", "true_range",
    "session_open", "pin_bar", "token_count", "note",
])
def test_honest_tick_extra_serves(key):
    assert W.tick_to_dict(_tick(**{key: 1}))["bid"] == 4300.0


@pytest.mark.parametrize("extra", [
    {"meta": {"pass_rate": 0.95}},
    {"meta": {"pwd_index": 3}},
    {"meta": SimpleNamespace(pass_rate=0.95)},
    {"notes": ["pass_rate"]},
])
def test_honest_container_serves(extra):
    assert W.tick_to_dict(_tick(**extra))["bid"] == 4300.0


@pytest.mark.parametrize("detail", [
    "pass_rate 0.95", "pwd_index 3",
    "pwd_changed_at 2026-01-01", "pass rate 95",
    "pass_rate=0.95 pwd_index=3",
    "session_open 4299.5 pin_bar true token_count 42",
])
def test_honest_detail_survives(detail):
    assert W._safe_detail(Exception(detail)) == detail


def test_honest_feed_serves():
    assert len(W.candles_to_frame([_candle()])) == 1
    assert W.tick_to_dict(_tick())["mid"] == pytest.approx(4300.1)
