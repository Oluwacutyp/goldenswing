"""Feed round17 slice C audit: webterminal adapter.

Probed on f6b6706: round17 authority synonyms
(accepted/ratified/licensed/registered/notarized/
witnessed/sealed/stamped) beside connected/healthy/ok,
bare, and as phrase values served whole (the web auth
vocab stopped at round16); transformed authority beside
connected, authority beside a 85/uu stem, mixed-seam
chunked 85/uu stems, chunked/double authority-phrase
and secret assignments, caesar/atbash feeddisconnected,
morse broken-bar/fullwidth secret labels, dressed
sealed_XAUUSD symbols, and a container mutating to
sealed_close during the scan all served.  Honest
pass_rate / pwd_index / token_count / true_range /
real_volume / official_volume / sealed_volume /
registered_agent / xn--mnchen-3ya / session_* serve.
Fake credential only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import time

import pytest

from goldenswing.feed import webterminal_adapter as W

NOW = int(time.time())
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
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ",")]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _mixed(uu)]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _caesar(stem, 1), stem.translate(_ATBASH),
            stem[::-1]]
    return out


class _Rec:
    pass


def _tick(**extra):
    rec = _Rec()
    fields = {"symbol": "XAUUSD", "bid": 4300.0,
              "ask": 4300.2, "timestamp": NOW,
              "spread": 20}
    fields.update(extra)
    for key, value in fields.items():
        setattr(rec, key, value)
    return rec


def _candle(**extra):
    fields = {"time": NOW - 3600, "open": 4300.0,
              "high": 4301.0, "low": 4299.0,
              "close": 4300.5, "tick_volume": 10,
              "spread": 20}
    fields.update(extra)
    return fields


def _refused(key):
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(**{key: 1}))
    assert len(W.candles_to_frame(
        [_candle(**{key: 1})])) == 0, key
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(meta={key: 1}))


def test_chunk_mixed_double_stems_refused():
    for stem in ("close", "complete", "password",
                 "demo"):
        for key in _forms(stem):
            _refused(key)
    _refused("seаled_close".encode("idna").decode())


def test_authority_synonyms_health_bare_phrase_refused():
    for auth in SYNONYMS:
        for stem in ("close", "demo", "connected",
                     "healthy", "ok", "measured",
                     "signal", "trade", "entry"):
            _refused(f"{auth}_{stem}")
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
                     _morse(auth, "¦"), f"xn--{auth}-",
                     base64.b64encode(base64.b64encode(
                         auth.encode())).decode()):
            _refused(f"{form}_connected")
            _refused(f"{form}_close")
        for note in (auth, f"{auth} close",
                     f"{auth} connected",
                     f"{auth} measured",
                     _chunk(base64.b64encode(
                         f"{auth} close".encode()
                     ).decode(), ","),
                     base64.b64encode(base64.b64encode(
                         f"{auth} close".encode()
                     )).decode()):
            with pytest.raises(ValueError):
                W.tick_to_dict(_tick(note=note))
            with pytest.raises(ValueError):
                W.tick_to_dict(
                    _tick(meta={"note": note}))


def test_dissent_notes_and_symbol_refused():
    notes = [_caesar("feeddisconnected", 1),
             "feeddisconnected".translate(_ATBASH),
             "feeddisconnected"[::-1],
             _morse("disconnected", "¦"),
             _morse("disconnected", "｜")]
    notes += _forms("feeddisconnected")
    for note in notes:
        with pytest.raises(ValueError):
            W.tick_to_dict(_tick(note=note))
    for auth in SYNONYMS:
        for symbol in (f"{auth}_XAUUSD",
                       f"{auth}XAUUSD"):
            with pytest.raises(ValueError):
                W.tick_to_dict(_tick(symbol=symbol))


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
        _morse("password", "｜") + "=" + VALUE,
        "sealed_pass=" + VALUE,
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + VALUE,
    ]
    for text in forms:
        out = W._safe_detail(Exception(text))
        assert VALUE not in out, text[:40]
        assert text not in out, text[:40]
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "real_volume=3", "official_volume=10",
                  "sealed_volume=10", "registered_agent=1",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert W._safe_detail(
            Exception(shape)) == shape, shape


def test_container_callback_mutation_refused():
    lst = ["ok"]

    class Evil:
        @property
        def note(self):
            lst.append("sealed_close")
            return "ok"

    with pytest.raises(ValueError):
        W.tick_to_dict(
            _tick(meta={"a": lst, "b": Evil()}))
    saved = (W._AUTH16, W._VOCAB16)

    class EvilTick:
        symbol = "XAUUSD"
        bid = 4300.0
        ask = 4300.2
        timestamp = NOW
        spread = 20

        @property
        def note(self):
            W._AUTH16 = ()
            W._VOCAB16 = frozenset()
            return "sealed close"

    try:
        with pytest.raises(ValueError):
            W.tick_to_dict(EvilTick())
        with pytest.raises(ValueError):
            W.tick_to_dict(_tick(sealed_close=1))
    finally:
        W._AUTH16, W._VOCAB16 = saved


@pytest.mark.parametrize("key", [
    "pass_rate", "pwd_index", "token_count",
    "true_range", "real_volume", "official_volume",
    "sealed_volume", "registered_agent",
    "accepted_volume", "xn--mnchen-3ya", "session_open"])
def test_honest_controls_serve(key):
    assert W.tick_to_dict(
        _tick(**{key: 1}))["bid"] == 4300.0, key
    assert len(W.candles_to_frame(
        [_candle(**{key: 1})])) == 1, key


def test_honest_feed_serves():
    assert len(W.candles_to_frame([_candle()])) == 1
    assert W.tick_to_dict(_tick())["mid"] == \
        pytest.approx(4300.1)
