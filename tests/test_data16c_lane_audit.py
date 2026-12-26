"""Data round16 slice C: feed dissent core + frame identity.

Round16 births past data15/feed15: uu (binascii b2a_uu) and
punycode (xn--close- / xn--lose-k6d / xn--close-ova) twins of
close/halt/stop/password/secret/token/live/demo, morse with
slash/pipe/unicode separators, authority synonyms (approved/
validated/attested/endorsed/legitimate/officially...) and
transformed/encoded/spelled authority composed with a stem,
secret assignments in that dress, callback cache-poisoning /
vocab rebinding and lying containers carrying the new twins.
Honest pass_rate=0.87, official_volume / approved_volume and
honest IDN names (xn--mnchen-3ya) never twin.  The secret
fixture is assembled at runtime; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import math
from datetime import datetime, timedelta, timezone

import pandas as pd

from goldenswing.feed import _dissent as D
from goldenswing.feed import poll as poll_mod
from goldenswing.feed import tick_log as tick_mod
from goldenswing.feed.poll import normalize_bars
from goldenswing.feed.tick_log import (
    TickLogger,
    normalize_tick_frame,
)
from goldenswing.frame_identity import frame_content_key

SECRET = "".join(["Zx9Q", "w7Kp", "2Lm8", "Nv4R"])  # noqa: FLY002
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _puny(word):
    return (word + "ü").encode("idna").decode()


STEMS = ("close", "halt", "stop", "password", "secret",
         "token", "live", "demo")
# New-dress twins of close beside the honest column/key.
TWINS = (
    _uu("close"), "xn--close-", "xn--lose-k6d",
    _puny("close"), _morse("close", "/"),
    _morse("close", "|"),
    "−·−· ·−·· −−− ··· ·",
    "approved_close", "validatedclose", "authorised close",
    "authorized_close", "attested_close", "endorsedclose",
    "sanctioned_close", "legitimate_close", "legit_close",
    "officially_close", "close_approved",
    "approved_" + base64.b64encode(b"close").decode(),
    "official_" + _uu("close"), "approved_" + _uu("close"),
    "official_xn--close-", "approved_" + _puny("close"),
    "official " + _morse("close"),
    _morse("official") + " close",
    "close " + _morse("official"),
    _morse("approvedclose"),
    codecs.encode("official", "rot_13") + "_close",
    "luurxrzo_close", "laiciffo_close",
    base64.b64encode(b"official").decode() + "_close",
    _uu("official") + "_close", "xn--official-_close",
    ("oscar foxtrot foxtrot india charlie india alfa lima"
     " close"),
)
SECRET_COLS = (
    _uu("password"), "xn--password-", _puny("password"),
    _uu("secret"), "xn--secret-", _morse("password", "/"),
    "attested_password", "approved_secret",
)


def _poll_frame():
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)


def _tick(**kw):
    row = {"symbol": "XAUUSD", "time": NOW, "bid": 4000.0,
           "ask": 4000.3, "tick_volume": 1}
    row.update(kw)
    return row


def test_uu_punycode_decoded_spellings():
    for stem in STEMS:
        for dress in (_uu(stem), f"xn--{stem}-",
                      _puny(stem)):
            assert stem in D.decoded_spellings(dress), (
                stem, dress)
    # Homoglyph punycode: Cyrillic-с close, accent close.
    assert "close" in D.decoded_spellings("xn--lose-k6d")
    # Honest IDN-ish names never decode into a twin stem.
    for honest in ("xn--mnchen-3ya", "xn--bcher-kva",
                   "xn--n3h", "xn--wgv", "pass_rate",
                   "official_volume", "approved_volume"):
        got = D.decoded_spellings(honest)
        assert not got & set(STEMS), (honest, got)


def test_morse_authority_synonym_spellings():
    for dress in (_morse("close", "/"), _morse("close", "|"),
                  "−·−· ·−·· −−− ··· ·"):
        assert "close" in D.decoded_spellings(dress), dress
    for twin in TWINS:
        assert "close" in D.decoded_spellings(twin), twin
    # Authority over honest telemetry is not dissent.
    for honest in ("approved_volume", "validated_range",
                   "official_volume", "verified_session",
                   "true_range", "attested_volume"):
        assert "close" not in D.decoded_spellings(honest)
        assert "volume" not in D.decoded_spellings(honest)


def test_phrase_nested_redact_new_dress():
    for phrase in (_uu("halted"), _morse("halted", "|"),
                   _uu("feed disconnected"),
                   _morse("disconnected", "/")):
        assert D.phrase_dissent(phrase), phrase
    norm = lambda x: D.fold_key_text(x).casefold().replace(
        "_", "").replace(" ", "")
    for value in ({_uu("close"): 1}, {"xn--close-": 1},
                  {_morse("close", "/"): 1},
                  {"approved_close": 1},
                  {"meta": {_uu("password"): SECRET}},
                  [_uu("close")]):
        assert D.nested_dissent(value, norm), value
    assert not D.nested_dissent({"pass_rate": 0.87}, norm)
    assert not D.nested_dissent({"official_volume": 1}, norm)
    shapes = (
        f"{_uu('password')}={SECRET}",
        f"password (uu) {SECRET}",
        f"password (punycode) {SECRET}",
        f"xn--password-={SECRET}",
        f"{_puny('password')}={SECRET}",
        f"{_morse('password')}={SECRET}",
        _uu(f"password={SECRET}"),
    )
    for shape in shapes:
        assert SECRET not in D.redact_encoded_dress(shape), shape
        assert SECRET not in poll_mod._redact(shape), shape
    assert "pass_rate=0.87" in poll_mod._redact("pass_rate=0.87")
    assert "official_volume=10" in poll_mod._redact(
        "official_volume=10")


def test_frame_identity_new_dress_mints_nothing():
    base = _poll_frame()
    assert frame_content_key(base) is not None
    for extra in TWINS + SECRET_COLS:
        df = _poll_frame()
        df[extra] = 999.0
        assert frame_content_key(df) is None, extra
    for attrs in ({_uu("password"): SECRET},
                  {"xn--password-": SECRET},
                  {"approved_close": 4001.0},
                  {"trusted": True, _uu("close"): 4001.0}):
        df = _poll_frame()
        df.attrs.update(attrs)
        assert frame_content_key(df) is None, attrs
    # Exact-hair: a 1-ulp close revision is a different key,
    # and a hair-different twin value still voids the mint.
    hair = _poll_frame()
    hair.iloc[0, hair.columns.get_loc("close")] = math.nextafter(
        4001.0, 4002.0)
    assert frame_content_key(hair) != frame_content_key(base)
    df = _poll_frame()
    df["approved_close"] = math.nextafter(4001.0, 4002.0)
    assert frame_content_key(df) is None
    honest = _poll_frame()
    for name in ("pass_rate", "official_volume",
                 "approved_volume", "xn--mnchen-3ya"):
        honest[name] = 0.87
    assert frame_content_key(honest) is not None


def test_feed_surfaces_new_dress_never_serve(tmp_path):
    ts = int(NOW.timestamp())
    for i, extra in enumerate(TWINS + SECRET_COLS):
        df = _poll_frame()
        df[extra] = 999.0
        assert len(normalize_bars(df)) == 0, extra
        assert not TickLogger(
            tmp_path / f"t{i}", symbol="XAUUSD").log(
                _tick(**{extra: 1.0})), extra
        frame = pd.DataFrame({
            "time": [ts - 60], "bid": [4000.0],
            "ask": [4000.3], extra: [1.0]})
        assert len(normalize_tick_frame(
            frame, symbol="XAUUSD")) == 0, extra
    # Bid stem in the new dress beside the exact tick.
    for i, extra in enumerate((
            _uu("bid"), "xn--bid-", "approved_bid",
            _morse("bid", "/"), "official_" + _uu("bid"))):
        assert not TickLogger(
            tmp_path / f"b{i}", symbol="XAUUSD").log(
                _tick(**{extra: 1.0})), extra
    # Capability claim beside the twin waives nothing.
    df = _poll_frame()
    df.attrs["approved"] = True
    df["approved_close"] = 999.0
    assert len(normalize_bars(df)) == 0
    assert not TickLogger(
        tmp_path / "cap", symbol="XAUUSD").log(
            _tick(trusted=True, **{_uu("bid"): 1.0}))
    # Honest extras serve whole on every surface.
    df = _poll_frame()
    df["pass_rate"] = 0.87
    df["official_volume"] = 10.0
    df["approved_volume"] = 10.0
    assert len(normalize_bars(df)) == 5
    assert TickLogger(tmp_path / "h", symbol="XAUUSD").log(
        _tick(pass_rate=0.87, official_volume=3))


def test_callback_container_mutation_new_dress(tmp_path):
    # A callback poisoning the poll variant/decoded caches
    # (or rebinding the shared vocab) must not widen the
    # next judgment; lying containers carry the twin still.
    poll_mod._VARIANTS14_CACHE["approved_close"] = frozenset(
        {"approvedciose"})
    poll_mod._DECODED14_CACHE[_uu("close")] = frozenset()
    try:
        df = _poll_frame()
        df["approved_close"] = 999.0
        assert len(normalize_bars(df)) == 0
        df = _poll_frame()
        df[_uu("close")] = 999.0
        assert len(normalize_bars(df)) == 0
        assert len(normalize_bars(_poll_frame())) == 5
    finally:
        poll_mod._VARIANTS14_CACHE.clear()
        poll_mod._DECODED14_CACHE.clear()

    class LieDict(dict):
        def items(self):
            return [("volume", 1)]

        def __iter__(self):
            return iter(["volume"])

    class LieList(list):
        def __iter__(self):
            return iter(["volume"])

    norm = lambda x: D.fold_key_text(x).casefold().replace(
        "_", "").replace(" ", "")
    assert D.nested_dissent(
        LieDict({"approved_close": 1}), norm)
    assert D.nested_dissent(LieList([_uu("close")]), norm)
    for i, extra in enumerate((
            {"meta": LieDict({"approved_close": 1})},
            {"meta": LieList([_uu("bid")])})):
        row = _tick()
        row.update(extra)
        assert not TickLogger(
            tmp_path / f"c{i}", symbol="XAUUSD").log(row), extra
    # Registry untouched by the new dress.
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert tick_mod is not None
