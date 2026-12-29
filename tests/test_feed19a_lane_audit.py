"""Feed round19 slice A audit: MT5 + OANDA organs.

Probed RED on 7c605a3e (Exec19 shipped): round19 new
seams (^%& +?@ quote/bullet/middot/en-em-dash/tab),
bracket chunks, keyboard-shift, progressive-caesar,
vigenere, xor, piece-reversed, interleaved junk,
adjacent transposition, reversed, suffix/repeat/
the_/pre_, spelled-letter/NATO, morse dit/dah + 0/1
+ plus-equals, base58 and utf7/unicode-brace/0x/%u
codepoint dress of bid/complete/token/password/pass/
demo/halted served as extra fields; bare
authority-19 and authority-19 beside a dressed stem
served; dressed notes and secret assignments leaked.
Honest pass_rate / pwd_index / token_count /
true_range / mandated_volume / sovereign_range /
binding_agent / supreme_session / chartered_pattern
/ commissioned_envelope / xn--mnchen-3ya and all
139 registry names serve.  Fake credential.
"""
from __future__ import annotations

import base64
import binascii
import io
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
VALUE = "zx9q-4815-wobble"
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign",
          "supreme", "imperial", "consecrated",
          "sanctified", "empowered", "designated",
          "appointed", "declared", "hallowed",
          "exalted", "entrusted", "delegated")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_SPELL = {"a": "ay", "b": "bee", "c": "cee", "d": "dee",
          "e": "ee", "f": "ef", "g": "gee", "h": "aitch",
          "i": "eye", "j": "jay", "k": "kay", "l": "el",
          "m": "em", "n": "en", "o": "oh", "p": "pee",
          "q": "cue", "r": "ar", "s": "ess", "t": "tee",
          "u": "you", "v": "vee", "w": "doubleu",
          "x": "ex", "y": "why", "z": "zee"}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl",
         "zxcvbnm"]
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")
HONEST = {
    "session_open": 3999.0, "pin_bar": 1,
    "token_count": 42, "fencing_token": 7,
    "pass_rate": 0.95, "pwd_index": 3,
    "official_volume": 10, "real_volume": 3,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "true_range": 5.0,
    "xn--mnchen-3ya": 1, "sworn_session": 1,
    "guaranteed_range": 5.0, "decreed_volume": 10,
    "mandated_volume": 10, "sovereign_range": 5.0,
    "binding_agent": 1, "supreme_session": 1,
    "chartered_pattern": 1,
    "commissioned_envelope": 1,
    "declared_volume": 10,
}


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


def _kb(text, step=1):
    out = ""
    for c in text:
        done = c
        for row in _ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(text):
    return "".join(
        _caesar(c, i + 1) if c.isalpha() else c
        for i, c in enumerate(text))


def _vig(text, key="gold"):
    out, k = "", 0
    for c in text:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word)


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word)


def _b58(text):
    n = int.from_bytes(text.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return out or "1"


def _utf7(word):
    return "+" + base64.b64encode(
        word.encode("utf-16-be")).decode().rstrip("=") \
        + "-"


_ENC = {
    "b64": lambda w: base64.b64encode(
        w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(
        w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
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
        out += [_mixed(body, ("^", "%", "&")),
                _mixed(body, ("+", "?", "@"))]
    for name in ("b64", "hex"):
        body = _ENC[name](stem)
        out += [_mixed(body, ("'", '"', "`")),
                _chunk(body, "\u2022"),
                _chunk(body, "\u00b7"),
                _chunk(body, "\u2013"),
                _chunk(body, "\u2014", 3),
                _chunk(body, "\t")]
    body = _ENC["b64"](stem)
    out += ["".join("[" + body[i:i + 2] + "]"
                    for i in range(0, len(body), 2)),
            "".join("(" + _ENC["hex"](stem)[i:i + 2] + ")"
                    for i in range(
                        0, len(_ENC["hex"](stem)), 2)),
            "".join("{" + _ENC["b32"](stem)[i:i + 2] + "}"
                    for i in range(
                        0, len(_ENC["b32"](stem)), 2)),
            _chunk(body, "<>"), _chunk(body, "><", 3),
            _kb(stem), _kb(stem, -1), _prog(stem),
            _vig(stem), _vig(stem, "key"), _prog(body),
            _vig(body),
            bytes(b ^ 0x20
                  for b in stem.encode()).hex(),
            bytes(b ^ 0x55
                  for b in stem.encode()).hex(),
            base64.b64encode(bytes(
                b ^ 0x55 for b in stem.encode())).decode(),
            ",".join(body[i:i + 2][::-1]
                     for i in range(0, len(body), 2)),
            "x".join(stem),
            "".join(c + str(i + 1)
                    for i, c in enumerate(stem)),
            stem[:-2] + stem[-1] + stem[-2],
            stem[::-1],
            "_".join(_SPELL[c] for c in stem),
            "_".join(_NATO[c] for c in stem),
            _ditdah(stem), _morse01(stem),
            _morse(stem).replace(
                ".", "+").replace("-", "="),
            _b58(stem), _utf7(stem),
            "".join(f"\\u{{{ord(c):x}}}" for c in stem),
            ",".join(f"0x{ord(c):02x}" for c in stem),
            "".join(f"%u{ord(c):04x}" for c in stem),
            stem + "wise", stem + "ish",
            stem + "_" + stem, "the_" + stem,
            "pre_" + stem]
    return out


def _secret_forms():
    payload = "token=" + VALUE
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + VALUE,
        _morse01("token") + "=" + VALUE,
        "_".join(_SPELL[c] for c in "token")
        + "=" + VALUE,
        _kb("token") + "=" + VALUE,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + VALUE,
        "tokne=" + VALUE, "txoxkxexn=" + VALUE,
        "mandated_pass=" + VALUE,
        "sovereign_token=" + VALUE,
        "binding_password=" + VALUE,
        "supreme_token=" + VALUE]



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


def test_authority19_bare_and_beside_stems_refused():
    for auth in AUTH19:
        for key in (auth, f"{auth}_close", f"{auth}close",
                    f"close_{auth}", f"{auth} close",
                    f"{auth}_connected", f"{auth}_demo",
                    f"{auth}_token", f"{auth}Close"):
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


def test_authority19_health_and_json_refused():
    for auth in AUTH19:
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
    for auth in AUTH19:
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
    for text in _secret_forms():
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
    for auth in AUTH19:
        key = f"{auth}_volume"
        assert _valid_tick(_tick(**{key: 10}),
                           expected_symbol="XAUUSD"), key
    for text in ("pass_rate=0.95", "official_volume=10",
                 "mandated_volume=10", "sovereign_range=5",
                 "binding_agent=1", "supreme_session=1",
                 "chartered_pattern=1",
                 "commissioned_envelope=1",
                 "declared_volume=10", "sworn_session=1",
                 "token_count=42", "session_open=1",
                 "xn--mnchen-3ya=1", "true_range=5"):
        assert text in _safe_text(text), text
        assert text in _redact(text), text
