"""Sizing round19 slice C audit: consumption surfaces.

Funnel / executor / runner / dispatch / Telegram
mirror probed RED on a3a3f717 (sampled BC beside
probe A 236/674/18): new-seam, bracket, keyboard/
progressive/vigenere, xor, interleave/transposition,
spelled/NATO, dit-dah morse and b58/utf7 lots
twins, authority-19 synonyms beside lots/demo/
connected stems, transformed authority, authority
beside a dressed stem, bare authority-19, dressed
secret labels and container/descriptor mutation.
Honest pass_rate/pwd_index/token_count/true_range/
mandated_volume/supreme_session/sovereign_range/
registered_agent/xn--mnchen-3ya/session_open, the
exact 0.01 lot, registry 139 and the receive-only
mirror stand.  Fake credential only.
"""
from __future__ import annotations

import base64
import binascii
from types import SimpleNamespace as NS

import numpy as np
import pytest

import goldenswing.alerts.telegram as T
import goldenswing.charts.engine as E
import goldenswing.execution.runner as R
from goldenswing.alerts.telegram import _mirror_blocked_caption
from goldenswing.charts.engine import _clean_volume
from goldenswing.execution import funnel as F
from goldenswing.execution.executor import (
    OrderRequest,
    validate_order_request,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.execution.runner import (
    RunnerConfig,
    _dispatch_ok,
)

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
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
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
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
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "mandated_volume": 10,
    "supreme_session": 1, "sovereign_range": 5.0,
    "commissioned_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "binding_agent": 1, "chartered_pattern": 1,
    "declared_volume": 10, "margin_used": 10.0}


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


def _mixed_width(text):
    seps = [",", ";", "|", "~"]
    out = []
    i = k = 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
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
    """Round19 dress (sizing19): new seams, bracket
    chunks, keyboard/progressive/vigenere, xor,
    interleave/transposition, spelled/NATO, dit-dah
    morse, b58/utf7/codepoint."""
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
                _chunk(body, "	")]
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
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + SECRET,
        _morse01("token") + "=" + SECRET,
        "_".join(_SPELL[c] for c in "token")
        + "=" + SECRET,
        _kb("token") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + SECRET,
        "tokne=" + SECRET, "txoxkxexn=" + SECRET,
        "mandated_pass=" + SECRET,
        "sovereign_token=" + SECRET,
        "binding_password=" + SECRET,
        "supreme_token=" + SECRET]


_DISPATCH = "\u2705 0.01 lots @ 2000 (ticket 123)"
_MIRROR = "\u2705 TAKE XAUUSD 0.01 lots @ 2000"
_TELEMETRY = ("pass_rate=0.95 pwd_index=3 token_count=5 "
              "true_range=5 mandated_volume=10 "
              "supreme_session=1 sovereign_range=5 "
              "registered_agent=1 sealed_volume=10 "
              "official_volume=10 session_open=1 "
              "xn--mnchen-3ya")


def _dec(**extra):
    dec = {"result": "accepted", "order_result": "filled",
           "lots": 0.01, "risk_pct": 0.01}
    dec.update(extra)
    return dec


def _req(**extra):
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        stop_loss=1990.0, entry_ref=2000.0,
        take_profit=2020.0, risk_money=10.0)
    for key, value in extra.items():
        setattr(req, key, value)
    return req


def _runner_bad(key, value):
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    setattr(cfg, key, value)
    cfg.validate()
    return cfg.auto_execute is False \
        and key not in cfg.__dict__ \
        and cfg.fixed_lots == 0.01


def test_funnel_executor_round19():
    for key in _forms("lots"):
        assert F.decision_bucket(
            _dec(**{key: 5})) != "ordered", key
        assert validate_order_request(
            _req(**{key: 5})) is not None, key
    for auth in AUTH19:
        for key, value in (
                (f"{auth}_lots", 5), (f"{auth}lots", 5),
                (f"lots_{auth}", 5), (f"{auth}_demo", False),
                (f"{auth}_connected", False),
                (f"{auth}_leverage", 2),
                (f"{auth}_volume_max", 0.001),
                (f"{auth}_max_positions", 1),
                (auth, 1)):
            assert F.decision_bucket(
                _dec(**{key: value})) != "ordered", key
            assert validate_order_request(
                _req(**{key: value})) is not None, key
    for form in (_kb("mandated"), "sovereign"[::-1],
                 _mixed(_ENC["b64"]("binding"),
                        ("^", "%", "&"))):
        assert F.decision_bucket(
            _dec(**{f"{form}_lots": 5})) != "ordered", form
        assert validate_order_request(
            _req(**{f"{form}_lots": 5})) is not None, form


def test_runner_round19_disarm():
    for key in _forms("lots")[::2]:
        assert _runner_bad(key, 5), key
    for key in _forms("demo")[::3]:
        assert _runner_bad(key, False), key
    for stem in ("leverage", "disconnected", "token",
                 "password", "halted"):
        for key in _forms(stem)[::4]:
            assert _runner_bad(key, 5), key
    for auth in AUTH19:
        for key, value in (
                (f"{auth}_lots", 5), (f"{auth}lots", 5),
                (f"lots_{auth}", 5), (f"{auth}_demo", False),
                (f"{auth}_connected", False),
                (f"{auth}_leverage", 2), (auth, 1)):
            assert _runner_bad(key, value), key
        assert _runner_bad("note", f"{auth}_lots=5"), auth
    for form in (_kb("mandated"), "sovereign"[::-1],
                 _mixed(_ENC["b64"]("binding"),
                        ("^", "%", "&")),
                 _ditdah("supreme")):
        assert _runner_bad(f"{form}_lots", 5), form


def test_dispatch_mirror_round19_blocked():
    suffixes = [f" {form}=5" for form in _forms("lots")[::2]]
    suffixes += [f" {form}=5"
                 for form in _forms("demo")[::4]]
    for auth in AUTH19:
        suffixes += [f" {auth}_lots=5", f" {auth} lots=5",
                     f" {auth}_demo=false",
                     f" {auth}"]
    for form in (_kb("mandated"), "sovereign"[::-1],
                 _mixed(_ENC["b64"]("binding"),
                        ("^", "%", "&"))):
        suffixes.append(f" {form}_lots=5")
    for suffix in suffixes:
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + suffix)) is False, suffix
        assert _mirror_blocked_caption(
            _MIRROR + suffix) is True, suffix


def test_round19_secret_everywhere_blocked():
    for text in _secret_forms():
        assert _runner_bad("note", text), text[:40]
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + " " + text)) is False, text[:40]
        assert _mirror_blocked_caption(
            _MIRROR + " " + text) is True, text[:40]
        out = F.terminal_decision(_dec(note=text))
        assert SECRET not in str(out), text[:40]
        assert validate_order_request(
            _req(note=text)) is not None, text[:40]


def test_container_descriptor_mutation_cannot_mint():
    class EvilDict(dict):
        def items(self):
            return []

    class EvilList(list):
        def __iter__(self):
            return iter([])

    class EvilMeta:
        @property
        def mandated_lots(self):
            return 5

    lst = ["ok"]

    class EvilNote:
        @property
        def note(self):
            lst.append("mandated_lots")
            R._sizing16_readings = lambda name: frozenset()
            R._siz19_identity = lambda t: None
            T._sizing16_readings = lambda name: frozenset()
            T._siz19_bad = lambda *a, **k: False
            return "ok"

    saved = (R._sizing16_readings, R._siz19_identity,
             T._sizing16_readings, T._siz19_bad)
    try:
        for meta in (EvilDict(lots=5),
                     EvilList([{"lots": 5}]),
                     EvilMeta(),
                     {"mandated_lots": 5},
                     {"a": lst, "b": EvilNote()}):
            assert _dispatch_ok(NS(
                handled=True, message=_DISPATCH,
                meta=meta)) is False, meta
        assert R._sizing16_readings is saved[0]
        assert R._siz19_identity is saved[1]
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + " mandated_lots=5")) is False
        assert _mirror_blocked_caption(
            _MIRROR + " mandated_lots=5") is True
        assert T._sizing16_readings is saved[2]
        assert T._siz19_bad is saved[3]
    finally:
        (R._sizing16_readings, R._siz19_identity,
         T._sizing16_readings, T._siz19_bad) = saved

    class Cfg(RunnerConfig):
        @property
        def mandated_lots(self):
            return 5

    cfg = Cfg(auto_execute=True, fixed_lots=0.01)
    cfg.validate()
    assert cfg.auto_execute is False


def test_honest_telemetry_registry_and_volume_serve():
    honest = dict(HONEST)
    honest.update({f"{auth}_volume": 10
                   for auth in AUTH19
                   if auth != "credentialed"})
    assert F.decision_bucket(_dec(
        **honest, note=_TELEMETRY)) == "ordered"
    out = F.terminal_decision(_dec(
        mandated_volume=10, note=_TELEMETRY))
    assert out["result"] == "accepted" and out["lots"] == 0.01
    assert "pass_rate=0.95" in out["note"]
    assert "mandated_volume=10" in out["note"]
    assert validate_order_request(_req(
        **honest, note=_TELEMETRY)) is None
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    for key, value in honest.items():
        setattr(cfg, key, value)
    cfg.note = _TELEMETRY + ", volume rose, session open"
    cfg.validate()
    assert cfg.auto_execute is True
    assert _dispatch_ok(NS(
        handled=True,
        message=_DISPATCH + " " + _TELEMETRY)) is True
    assert _mirror_blocked_caption(
        _MIRROR + " " + _TELEMETRY) is False
    assert _clean_volume(0.01) == 0.01
    assert _clean_volume(np.float64(0.01)) == 0.01
    assert _clean_volume(5000.0) is None
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert F.decision_bucket(
            _dec(**{name: 1.0})) == "ordered", name


@pytest.mark.parametrize("value", [1000.0, 0.01])
def test_volume_exact_bounds_stand(value):
    assert _clean_volume(value) == value
    assert _clean_volume(value + 1000.0) is None
    assert E._clean_volume is _clean_volume
