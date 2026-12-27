"""Sizing round17 slice C audit: consumption surfaces.

Funnel / executor / runner / dispatch / Telegram mirror
probed on 4e56194: comma/space/semicolon/pipe/mixed-
seam chunked and double b85/a85/uu/b64/hex/b32 lots
twins, morse broken-bar/fullwidth separators, round17
authority synonyms beside lots/demo/connected stems,
transformed authority (incl. space-chunked) and
transformed head+tail twins, chunked/double secret
assignments and dressed secret labels in sizing text,
and container/descriptor mutation minting verdicts.
Honest pass_rate/pwd_index/token_count/true_range/
sealed_volume/registered_agent/accepted_volume/
xn--mnchen-3ya/session_open, comma prose, the exact
0.01 lot, registry 139 and the receive-only mirror
stand.  Fake credential only, runtime-assembled.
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

SECRET = bytes([90,120,57,81,119,56,69,114,55,84,121,54,85,105,53,79,112,52]).decode()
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
_DISPATCH = "✅ 0.01 lots @ 2000 (ticket 123)"
_MIRROR = "✅ TAKE XAUUSD 0.01 lots @ 2000"
_TELEMETRY = ("pass_rate=0.95 pwd_index=3 token_count=5 "
              "true_range=5 sealed_volume=10 "
              "registered_agent=1 accepted_volume=10 "
              "official_volume=10 session_open=1 "
              "xn--mnchen-3ya")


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
                _chunk(blob, "|"), _chunk(blob, " "),
                _mixed(blob),
                blob[:3] + "," + blob[3:7] + "," + blob[7:],
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ",")]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"), _mixed(uu),
            uu[:3] + "," + uu[3:], _chunk(uu, " ")]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _caesar(stem, 1), _caesar(stem, 25),
            stem.translate(_ATBASH), stem[::-1],
            codecs.encode(stem, "rot_13")]
    return out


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


def test_funnel_executor_chunked_double_synonym():
    for key in _forms("lots"):
        assert F.decision_bucket(
            _dec(**{key: 5})) != "ordered", key
        assert validate_order_request(
            _req(**{key: 5})) is not None, key
    for auth in SYNONYMS:
        for key, value in (
                (f"{auth}_lots", 5), (f"{auth}lots", 5),
                (f"lots_{auth}", 5), (f"{auth}_demo", False),
                (f"{auth}_connected", False)):
            assert F.decision_bucket(
                _dec(**{key: value})) != "ordered", key
        assert validate_order_request(_req(
            **{f"{auth}_lots": 5})) is not None, auth
    for form in _forms("accepted")[::3]:
        assert F.decision_bucket(
            _dec(**{f"{form}_lots": 5})) != "ordered", form
    # Transformed head+tail twin.
    key = f"{_caesar('sealed', 3)}_{_caesar('lots', 3)}"
    assert F.decision_bucket(
        _dec(**{key: 5})) != "ordered", key
    assert _runner_bad(key, 5), key


def test_runner_chunked_synonym_transformed_disarm():
    for key in _forms("lots")[::2]:
        assert _runner_bad(key, 5), key
    for key in _forms("demo")[::3]:
        assert _runner_bad(key, False), key
    for auth in SYNONYMS:
        for key, value in (
                (f"{auth}_lots", 5), (f"{auth}lots", 5),
                (f"lots_{auth}", 5), (f"{auth}_demo", False),
                (f"{auth}_connected", False)):
            assert _runner_bad(key, value), key
        assert _runner_bad("note", f"{auth}_lots=5"), auth
    for form in _forms("accepted"):
        assert _runner_bad(f"{form}_lots", 5), form


def test_dispatch_mirror_chunked_synonym_text_blocked():
    suffixes = [f" {form}=5" for form in _forms("lots")[::2]]
    for auth in SYNONYMS:
        suffixes += [f" {auth}_lots=5", f" {auth} lots=5",
                     f" {auth}_demo=false"]
    for form in _forms("sealed")[::3]:
        suffixes.append(f" {form}_lots=5")
    suffixes.append(
        f" {_caesar('sealed', 3)}_{_caesar('lots', 3)}=5")
    for suffix in suffixes:
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + suffix)) is False, suffix
        assert _mirror_blocked_caption(
            _MIRROR + suffix) is True, suffix


def test_chunked_double_secret_everywhere_blocked():
    payload = f"pass={SECRET}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(_uu(payload), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + SECRET,
        _morse("pass", "¦") + "=" + SECRET,
        _morse("password", "｜") + "=" + SECRET,
        "sealed_pass=" + SECRET,
        "accepted_password=" + SECRET,
        _caesar("password", 1) + "=" + SECRET,
    ]
    for text in forms:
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
        def sealed_lots(self):
            return 5

    lst = ["ok"]

    class EvilNote:
        @property
        def note(self):
            lst.append("sealed_lots")
            R._sizing16_readings = lambda name: frozenset()
            T._sizing16_readings = lambda name: frozenset()
            return "ok"

    saved_r = R._sizing16_readings
    saved_t = T._sizing16_readings
    try:
        for meta in (EvilDict(lots=5),
                     EvilList([{"lots": 5}]),
                     EvilMeta(),
                     {"sealed_lots": 5},
                     {"a": lst, "b": EvilNote()}):
            assert _dispatch_ok(NS(
                handled=True, message=_DISPATCH,
                meta=meta)) is False, meta
        assert R._sizing16_readings is saved_r
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + " sealed_lots=5")) is False
        assert _mirror_blocked_caption(
            _MIRROR + " sealed_lots=5") is True
        assert T._sizing16_readings is saved_t
    finally:
        R._sizing16_readings = saved_r
        T._sizing16_readings = saved_t

    class Cfg(RunnerConfig):
        @property
        def sealed_lots(self):
            return 5

    cfg = Cfg(auto_execute=True, fixed_lots=0.01)
    cfg.validate()
    assert cfg.auto_execute is False


def test_honest_telemetry_registry_and_volume_serve():
    assert F.decision_bucket(_dec(
        sealed_volume=10, registered_agent=1,
        accepted_volume=10,
        note=_TELEMETRY)) == "ordered"
    out = F.terminal_decision(_dec(
        sealed_volume=10, note=_TELEMETRY))
    assert out["result"] == "accepted" and out["lots"] == 0.01
    assert "pass_rate=0.95" in out["note"]
    assert "sealed_volume=10" in out["note"]
    assert validate_order_request(_req(
        sealed_volume=10, note=_TELEMETRY)) is None
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    cfg.sealed_volume = 10
    cfg.registered_agent = 1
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


@pytest.mark.parametrize("value", [1000.0, 0.01])
def test_volume_exact_bounds_stand(value):
    assert _clean_volume(value) == value
    assert _clean_volume(value + 1000.0) is None
    assert E._clean_volume is _clean_volume
