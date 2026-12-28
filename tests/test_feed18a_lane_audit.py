"""Feed round18 slice A audit: MT5 + OANDA organs.

Probed RED on 59dc4b00 (Exec18 shipped): round18 mixed/
varying seams, chunk-reversed, transform-of-encoded,
codepoint, doubled/skeleton/pig-latin/letter-spaced and
morse-new-separator dress of bid/complete/token/
password/pass/demo/halted served as extra fields;
authority-18 beside a dressed stem and bare
authority-18 served; dressed notes and secret
assignments leaked; sworn_session=1 redacted.  Honest
pass_rate / pwd_index / token_count / true_range /
official/sealed/decreed volume / sworn_session /
guaranteed_range / registered_agent / xn--mnchen-3ya
and all 139 registry names serve.  Fake credential.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import io
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
VALUE = "zx9q-4815-wobble"
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
HONEST = {
    "session_open": 3999.0, "pin_bar": 1,
    "token_count": 42, "fencing_token": 7,
    "pass_rate": 0.95, "pwd_index": 3,
    "official_volume": 10, "real_volume": 3,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "true_range": 5.0,
    "xn--mnchen-3ya": 1, "sworn_session": 1,
    "guaranteed_range": 5.0, "decreed_volume": 10,
}


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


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


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_ENC = {
    "b64": lambda w: base64.b64encode(
        w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(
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
        out += [_mixed(body), _mixed(body, width=3),
                _mixed(body, ("~", "*", "#")),
                _mixed(body, ("/", ":", ".")),
                ",".join(_chunk(body).split(",")[::-1])]
        out += [_chunk(body, sep) for sep in "~*#"]
    body = _ENC["b64"](stem)
    out += [_caesar(body), body.translate(_ATB),
            body[::-1],
            codecs.encode(_ENC["b85"](stem), "rot_13"),
            _rot47(body), _caesar(_ENC["hex"](stem)),
            "".join(f"={ord(c):02x}" for c in stem),
            ":".join(f"{ord(c):02x}" for c in stem),
            "0x" + _ENC["hex"](stem),
            " ".join(str(ord(c)) for c in stem),
            ",".join(str(ord(c)) for c in stem),
            " ".join(f"{ord(c):08b}" for c in stem),
            " ".join(f"{ord(c):o}" for c in stem),
            "".join(c * 2 for c in stem),
            stem[1:] + stem[0] + "ay",
            "_".join(stem), ".".join(stem)]
    out += [_morse(stem, sep) for sep in ("~", "*", "#", ":")]
    out.append(_morse(stem, "~").replace("-", "_"))
    return out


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
    for key, value in extra.items():
        df[key] = value
    return df


def _candle(i, **extra):
    candle = {
        "time": (HOUR - timedelta(hours=5 - i)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "mid": {"o": "4000.0", "h": "4005.0",
                "l": "3995.0", "c": "4001.0"},
        "volume": 10, "complete": True}
    candle.update(extra)
    return candle


def _payload(**extra):
    payload = {"instrument": "XAU_USD",
               "granularity": "H1",
               "candles": [_candle(i) for i in range(5)]}
    payload.update(extra)
    return payload


def test_mt5_dressed_stem_extras_refused():
    for stem in ("bid", "complete", "token", "password",
                 "pass", "demo", "halted"):
        for form in _forms(stem):
            assert not _valid_tick(
                _tick(**{form: 1.08}),
                expected_symbol="XAUUSD"), (stem, form)
            assert len(MT5Feed._clean_bars(
                _frame(**{form: 1.08}))) == 0, (stem, form)


def test_oanda_dressed_stem_extras_refused():
    for stem in ("bid", "complete", "token", "password",
                 "pass", "demo", "halted"):
        for form in _forms(stem):
            payload = _payload()
            payload["candles"] = [
                _candle(i, **{form: "1.08"})
                for i in range(5)]
            assert len(normalize_oanda_candles(
                payload)) == 0, (stem, form)
            assert len(normalize_oanda_candles(
                _payload(**{form: "1.08"}))) == 0
            assert len(sanity_gate(
                _frame(**{form: 1.08}), None,
                OandaFeedConfig())[0]) == 0, (stem, form)


def test_authority18_bare_and_beside_stems_refused():
    for auth in AUTH18:
        for key in (auth, f"{auth}_close", f"{auth}close",
                    f"close_{auth}", f"{auth} close",
                    f"{auth}_connected", f"{auth}_demo",
                    f"{auth}_token"):
            assert not _valid_tick(
                _tick(**{key: 1.08}),
                expected_symbol="XAUUSD"), key
            assert len(normalize_oanda_candles(
                _payload(**{key: "1"}))) == 0, key
        for form in _forms("close"):
            key = f"{auth}_{form}"
            assert not _valid_tick(
                _tick(**{key: 1.08}),
                expected_symbol="XAUUSD"), key


def test_authority18_health_and_json_refused():
    for auth in AUTH18:
        for key in (f"{auth}_connected", f"{auth}_healthy",
                    f"{auth}_ok", f"{auth}_demo"):
            assert not _connected(
                NS(connected=True, **{key: True})), key
            acct = NS(balance=1000.0, trade_mode=2,
                      **{key: 1})
            assert _respelled_attr(acct, {
                "balance", "equity", "margin",
                "margin_free", "currency", "login",
                "leverage", "trade_mode", "server",
                "trade_allowed", "trade_expert"}) is not None
            try:
                _strict_json_load(io.StringIO(
                    '{"connected": false, "'
                    + key + '": true}'))
            except ValueError:
                pass
            else:
                raise AssertionError(key)


def test_dressed_notes_refused():
    notes = []
    for auth in AUTH18:
        notes += [f"{auth} close 1.08",
                  f"{auth} connected", auth]
    for stem in ("feeddisconnected", "disconnected",
                 "halted"):
        notes += _forms(stem)
    for note in notes:
        assert not _valid_tick(
            _tick(note=note),
            expected_symbol="XAUUSD"), note
        assert len(normalize_oanda_candles(
            _payload(note=note))) == 0, note


def test_secret_dress_redacted():
    payload = f"token={VALUE}"
    forms = [
        _mixed(_ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(_ENC["b64"](payload)).split(
            ",")[::-1]),
        _mixed(_ENC["hex"](payload), ("~", "*", "#")),
        _caesar(_ENC["b64"](payload)),
        _ENC["b64"](payload)[::-1],
        _rot47(_ENC["b64"](payload)),
        _morse("token", "*") + "=" + VALUE,
        _morse("password", "~") + "=" + VALUE,
        _mixed(_ENC["b64"]("token"),
               ("~", "*", "#")) + "=" + VALUE,
        "ttookkeenn=" + VALUE, "tkn=" + VALUE,
        ",".join(str(ord(c)) for c in "token")
        + "=" + VALUE,
        "".join(f"={ord(c):02x}" for c in payload),
        "decreed_pass=" + VALUE,
        "sworn_token=" + VALUE,
        "oken-tay=" + VALUE, "t_o_k_e_n=" + VALUE]
    for text in forms:
        assert VALUE not in _safe_text(text), text
        assert text not in _safe_text(text), text
        assert VALUE not in _redact(text), text
        assert text not in _redact(text), text


def test_honest_telemetry_serves():
    for key, value in HONEST.items():
        assert _valid_tick(_tick(**{key: value}),
                           expected_symbol="XAUUSD"), key
        assert len(MT5Feed._clean_bars(
            _frame(**{key: value}))) > 0, key
        assert len(normalize_oanda_candles(
            _payload(**{key: "1"}))) > 0, key
    for auth in AUTH18:
        key = f"{auth}_volume"
        assert _valid_tick(_tick(**{key: 10}),
                           expected_symbol="XAUUSD"), key
    for text in ("pass_rate=0.95", "official_volume=10",
                 "sealed_volume=10", "decreed_volume=10",
                 "sworn_session=1", "guaranteed_range=5",
                 "token_count=42", "session_open=1",
                 "xn--mnchen-3ya=1", "true_range=5"):
        assert text in _safe_text(text), text
        assert text in _redact(text), text
