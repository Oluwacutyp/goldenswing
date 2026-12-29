"""Feed round19 slice C audit: web terminal adapter.

Probed RED on 7c605a3e (Exec19 shipped): round19
new-seam/bracket/keyboard/spelled dress of feed
stems, bare authority-19 and authority-19 beside a
dressed stem, dressed notes/symbol and secret
assignments served or leaked through the web tick/
candle/detail surfaces; honest mandated_volume /
sovereign_range / supreme_session telemetry and
all 139 registry names serve, invariants untouched.
Fake credential.
"""
from __future__ import annotations

import base64
import binascii
import time
from datetime import datetime, timezone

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



import pytest

from goldenswing.feed import webterminal_adapter as W


class _Rec:
    pass


def _wtick(**extra):
    rec = _Rec()
    fields = {"symbol": "XAUUSD", "bid": 4300.0,
              "ask": 4300.2, "timestamp": TS,
              "spread": 20}
    fields.update(extra)
    for key, value in fields.items():
        setattr(rec, key, value)
    return rec


def _wcandle(**extra):
    fields = {"time": TS - 3600, "open": 4300.0,
              "high": 4301.0, "low": 4299.0,
              "close": 4300.5, "tick_volume": 10,
              "spread": 20}
    fields.update(extra)
    return fields


def _refused(key):
    try:
        W.tick_to_dict(_wtick(**{key: 1}))
    except ValueError:
        pass
    else:
        return False
    return len(W.candles_to_frame(
        [_wcandle(**{key: 1})])) == 0


def test_web_dressed_stem_extras_refused():
    for stem in ("bid", "complete", "token", "password",
                 "pass", "demo", "halted"):
        for form in _forms(stem):
            assert _refused(form), (stem, form)


def test_web_authority19_bare_and_beside_refused():
    for auth in AUTH19:
        for key in (auth, f"{auth}_close", f"{auth}close",
                    f"{auth}_connected", f"{auth}_demo",
                    f"{auth}_token"):
            assert _refused(key), key
        for form in _forms("close"):
            assert _refused(f"{auth}_{form}"), form


def test_web_dressed_notes_and_symbol_refused():
    notes = []
    for auth in AUTH19:
        notes += [f"{auth} close 1.08",
                  f"{auth} connected", auth]
    for stem in ("feeddisconnected", "disconnected",
                 "halted"):
        notes += _forms(stem)
    for note in notes:
        with pytest.raises(ValueError):
            W.tick_to_dict(_wtick(note=note))
    for auth in AUTH19:
        for symbol in (f"{auth}_XAUUSD", f"{auth}XAUUSD"):
            with pytest.raises(ValueError):
                W.tick_to_dict(_wtick(symbol=symbol))


def test_web_secret_dress_redacted():
    for text in _secret_forms():
        detail = W._safe_detail(Exception(text))
        assert VALUE not in detail, text
        assert text not in detail, text


def test_web_honest_telemetry_serves():
    for key in HONEST:
        W.tick_to_dict(_wtick(**{key: 1}))
    for auth in AUTH19:
        W.tick_to_dict(_wtick(**{f"{auth}_volume": 10}))
    for text in ("pass_rate=0.95", "mandated_volume=10",
                 "sovereign_range=5", "supreme_session=1",
                 "binding_agent=1", "token_count=42",
                 "session_open=1", "xn--mnchen-3ya=1"):
        assert text in W._safe_detail(
            Exception(text)), text


def test_planted_fed19_cache_recomputes():
    from goldenswing.feed import _dissent as D
    key = _mixed(_ENC["b64"]("close"), ("^", "%", "&"))
    assert D._fed19_identity(key) == "close"
    D._FED19_CACHE[key] = ("", b"planted")
    assert D._fed19_identity(key) == "close"
    D._FED19_CACHE["mandated_volume"] = (
        "close", b"planted")
    assert D._fed19_identity("mandated_volume") is None


def test_registry_139_and_invariants_untouched():
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    from goldenswing.execution.risk import RiskConfig
    cfg = RiskConfig()
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_positions == 3
    assert cfg.max_consecutive_losses == 6
    # Honest registry names read as themselves beside
    # the print (no dressed-twin false refusal).
    for name in EXECUTE_PLAYBOOK_NAMES:
        W.tick_to_dict(_wtick(**{name: 1}))
