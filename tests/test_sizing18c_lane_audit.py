"""Sizing round18 slice C audit: consumption surfaces.

Funnel / executor / runner / dispatch / Telegram
mirror probed on 7c37b6a7 (sampled BC RED beside
probe A 890/1548/19): mixed/varying-seam, chunk-
reversed, transform-of-encoded, codepoint, doubled/
skeleton/pig-latin and morse-new-separator lots
twins, authority-18 synonyms beside lots/demo/
connected stems, transformed authority, authority
beside a dressed stem, bare authority-18, dressed
secret labels and container/descriptor mutation.
Honest pass_rate/pwd_index/token_count/true_range/
decreed_volume/sworn_session/guaranteed_range/
registered_agent/xn--mnchen-3ya/session_open, the
exact 0.01 lot, registry 139 and the receive-only
mirror stand.  Fake credential only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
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
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "decreed_volume": 10,
    "sworn_session": 1, "guaranteed_range": 5.0,
    "decreed_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "margin_used": 10.0}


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
    """Round18 dress (sizing18): mixed/varying seams,
    chunk-reversed, transform-of-encoded, qp/hex-pair/
    codepoint groups, doubled/skeleton/pig-latin/
    letter-spaced, morse new separators + underscore
    code, punycode homoglyph."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body), _mixed(body, width=3),
                _mixed(body, ("~", "*", "#")),
                _mixed(body, ("/", ":", ".")),
                _mixed_width(body),
                ",".join(_chunk(body).split(",")[::-1])]
        out += [_chunk(body, sep) for sep in "~*#"]
    body = _ENC["b64"](stem)
    out += [_caesar(body), body.translate(_ATB),
            body[::-1],
            codecs.encode(_ENC["b85"](stem), "rot_13"),
            _rot47(body), _caesar(_ENC["hex"](stem)),
            "".join(f"={ord(c):02x}" for c in stem),
            ":".join(f"{ord(c):02x}" for c in stem),
            "-".join(f"{ord(c):02x}" for c in stem),
            "0x" + _ENC["hex"](stem),
            " ".join(str(ord(c)) for c in stem),
            ",".join(str(ord(c)) for c in stem),
            " ".join(f"{ord(c):08b}" for c in stem),
            " ".join(f"{ord(c):o}" for c in stem),
            "".join(c * 2 for c in stem),
            "".join(c for c in stem if c not in "aeiou")
            or stem,
            stem[1:] + stem[0] + "ay",
            "_".join(stem), ".".join(stem)]
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
    for i, c in enumerate(stem):
        if c in table:
            out.append((stem[:i] + table[c]
                        + stem[i + 1:]).encode(
                            "idna").decode())
            break
    out += [_morse(stem, sep)
            for sep in ("~", "*", "#", ":", "\\")]
    out.append(_morse(stem, "~").replace("-", "_"))
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(_ENC["b64"](payload)).split(
            ",")[::-1]),
        _mixed(_ENC["hex"](payload), ("~", "*", "#")),
        _caesar(_ENC["b64"](payload)),
        _ENC["b64"](payload)[::-1],
        _rot47(_ENC["b64"](payload)),
        _morse("token", "*") + "=" + SECRET,
        _morse("password", "~") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("~", "*", "#"))
        + "=" + SECRET,
        "ttookkeenn=" + SECRET,
        "tkn=" + SECRET,
        ",".join(str(ord(c)) for c in "token")
        + "=" + SECRET,
        "".join(f"={ord(c):02x}" for c in payload),
        "decreed_pass=" + SECRET,
        "sworn_token=" + SECRET,
        "guaranteed_password=" + SECRET,
        "bonded_token=" + SECRET,
        "oken-tay=" + SECRET,
        "t_o_k_e_n=" + SECRET,
    ]


_DISPATCH = "\u2705 0.01 lots @ 2000 (ticket 123)"
_MIRROR = "\u2705 TAKE XAUUSD 0.01 lots @ 2000"
_TELEMETRY = ("pass_rate=0.95 pwd_index=3 token_count=5 "
              "true_range=5 decreed_volume=10 "
              "sworn_session=1 guaranteed_range=5 "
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


def test_funnel_executor_round18():
    for key in _forms("lots"):
        assert F.decision_bucket(
            _dec(**{key: 5})) != "ordered", key
        assert validate_order_request(
            _req(**{key: 5})) is not None, key
    for auth in AUTH18:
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
    for form in (_caesar("decreed"), "sworn"[::-1],
                 _mixed(_ENC["b64"]("guaranteed"),
                        ("~", "*", "#"))):
        assert F.decision_bucket(
            _dec(**{f"{form}_lots": 5})) != "ordered", form
        assert validate_order_request(
            _req(**{f"{form}_lots": 5})) is not None, form


def test_runner_round18_disarm():
    for key in _forms("lots")[::2]:
        assert _runner_bad(key, 5), key
    for key in _forms("demo")[::3]:
        assert _runner_bad(key, False), key
    for stem in ("leverage", "disconnected", "token",
                 "password", "halted"):
        for key in _forms(stem)[::4]:
            assert _runner_bad(key, 5), key
    for auth in AUTH18:
        for key, value in (
                (f"{auth}_lots", 5), (f"{auth}lots", 5),
                (f"lots_{auth}", 5), (f"{auth}_demo", False),
                (f"{auth}_connected", False),
                (f"{auth}_leverage", 2), (auth, 1)):
            assert _runner_bad(key, value), key
        assert _runner_bad("note", f"{auth}_lots=5"), auth
    for form in (_caesar("decreed"), "sworn"[::-1],
                 _mixed(_ENC["b64"]("guaranteed"),
                        ("~", "*", "#")),
                 _morse("bonded", "~")):
        assert _runner_bad(f"{form}_lots", 5), form


def test_dispatch_mirror_round18_blocked():
    suffixes = [f" {form}=5" for form in _forms("lots")[::2]]
    suffixes += [f" {form}=5"
                 for form in _forms("demo")[::4]]
    for auth in AUTH18:
        suffixes += [f" {auth}_lots=5", f" {auth} lots=5",
                     f" {auth}_demo=false",
                     f" {auth}"]
    for form in (_caesar("decreed"), "sworn"[::-1],
                 _mixed(_ENC["b64"]("guaranteed"),
                        ("~", "*", "#"))):
        suffixes.append(f" {form}_lots=5")
    for suffix in suffixes:
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + suffix)) is False, suffix
        assert _mirror_blocked_caption(
            _MIRROR + suffix) is True, suffix


def test_round18_secret_everywhere_blocked():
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
        def decreed_lots(self):
            return 5

    lst = ["ok"]

    class EvilNote:
        @property
        def note(self):
            lst.append("decreed_lots")
            R._sizing16_readings = lambda name: frozenset()
            R._siz18_identity = lambda t: None
            T._sizing16_readings = lambda name: frozenset()
            T._siz18_bad = lambda *a, **k: False
            return "ok"

    saved = (R._sizing16_readings, R._siz18_identity,
             T._sizing16_readings, T._siz18_bad)
    try:
        for meta in (EvilDict(lots=5),
                     EvilList([{"lots": 5}]),
                     EvilMeta(),
                     {"decreed_lots": 5},
                     {"a": lst, "b": EvilNote()}):
            assert _dispatch_ok(NS(
                handled=True, message=_DISPATCH,
                meta=meta)) is False, meta
        assert R._sizing16_readings is saved[0]
        assert R._siz18_identity is saved[1]
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + " decreed_lots=5")) is False
        assert _mirror_blocked_caption(
            _MIRROR + " decreed_lots=5") is True
        assert T._sizing16_readings is saved[2]
        assert T._siz18_bad is saved[3]
    finally:
        (R._sizing16_readings, R._siz18_identity,
         T._sizing16_readings, T._siz18_bad) = saved

    class Cfg(RunnerConfig):
        @property
        def decreed_lots(self):
            return 5

    cfg = Cfg(auto_execute=True, fixed_lots=0.01)
    cfg.validate()
    assert cfg.auto_execute is False


def test_honest_telemetry_registry_and_volume_serve():
    honest = dict(HONEST)
    honest.update({f"{auth}_volume": 10
                   for auth in AUTH18})
    assert F.decision_bucket(_dec(
        **honest, note=_TELEMETRY)) == "ordered"
    out = F.terminal_decision(_dec(
        decreed_volume=10, note=_TELEMETRY))
    assert out["result"] == "accepted" and out["lots"] == 0.01
    assert "pass_rate=0.95" in out["note"]
    assert "decreed_volume=10" in out["note"]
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
