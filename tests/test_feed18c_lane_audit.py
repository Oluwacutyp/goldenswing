"""Feed round18 slice C audit: webterminal + shared.

Same RED families as slice A on 59dc4b00 through
tick_to_dict / candles_to_frame, dressed symbols,
bare authority-18, secret detail redaction, honest
telemetry, the 139 registry and trading invariants
(untouched by this lane).
"""
from __future__ import annotations

import base64
import binascii
import codecs
import time
from datetime import datetime, timezone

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


import pytest

from goldenswing.feed import webterminal_adapter as W


class _Rec:
    pass


def _wtick(**extra):
    rec = _Rec()
    fields = {"symbol": "XAUUSD", "bid": 4300.0,
              "ask": 4300.2, "timestamp": TS, "spread": 20}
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


def test_web_authority18_bare_and_beside_refused():
    for auth in AUTH18:
        for key in (auth, f"{auth}_close", f"{auth}close",
                    f"{auth}_connected", f"{auth}_demo",
                    f"{auth}_token"):
            assert _refused(key), key
        for form in _forms("close"):
            assert _refused(f"{auth}_{form}"), form


def test_web_dressed_notes_and_symbol_refused():
    notes = []
    for auth in AUTH18:
        notes += [f"{auth} close 1.08",
                  f"{auth} connected", auth]
    for stem in ("feeddisconnected", "disconnected",
                 "halted"):
        notes += _forms(stem)
    for note in notes:
        with pytest.raises(ValueError):
            W.tick_to_dict(_wtick(note=note))
    for auth in AUTH18:
        for symbol in (f"{auth}_XAUUSD", f"{auth}XAUUSD"):
            with pytest.raises(ValueError):
                W.tick_to_dict(_wtick(symbol=symbol))


def test_web_secret_dress_redacted():
    payload = f"token={VALUE}"
    forms = [
        _mixed(_ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(_ENC["b64"](payload)).split(
            ",")[::-1]),
        _caesar(_ENC["b64"](payload)),
        _ENC["b64"](payload)[::-1],
        _rot47(_ENC["b64"](payload)),
        _morse("token", "*") + "=" + VALUE,
        _morse("password", "~") + "=" + VALUE,
        "ttookkeenn=" + VALUE, "tkn=" + VALUE,
        "decreed_pass=" + VALUE,
        "sworn_token=" + VALUE, "oken-tay=" + VALUE]
    for text in forms:
        detail = W._safe_detail(Exception(text))
        assert VALUE not in detail, text
        assert text not in detail, text


def test_web_honest_telemetry_serves():
    for key in HONEST:
        W.tick_to_dict(_wtick(**{key: 1}))
    for auth in AUTH18:
        W.tick_to_dict(_wtick(**{f"{auth}_volume": 10}))
    for text in ("pass_rate=0.95", "decreed_volume=10",
                 "sworn_session=1", "guaranteed_range=5",
                 "token_count=42", "session_open=1",
                 "xn--mnchen-3ya=1"):
        assert text in W._safe_detail(
            Exception(text)), text


def test_registry_139_and_invariants_untouched():
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    # Honest registry names read as themselves beside
    # the print (no dressed-twin false refusal).
    for name in EXECUTE_PLAYBOOK_NAMES:
        W.tick_to_dict(_wtick(**{name: 1}))
