"""Sizing15c lane audit (sizing consumption surfaces).

NEW shapes past sizing14c: chunked separators (_ . / : ; |)
inside lot/risk keys and notes, NATO (alfa/whisky) and
braille sizing/secret labels, forged-authority twins
(official/verified/genuine/actual lot, demo and connected
claims) beside an exact 0.01-lot fill, deque/mappingproxy/
ChainMap stored sizing dissent, callback and descriptor
dissent, and bare pass/pwd secret dress in dispatch, mirror
and funnel text.  Honest pass_rate/pwd_index/margin_used/
token_count, coherent authority restatements and the exact
0.01 min lot still stand; Decimal/Fraction hairs past a lot
cap or beside the exact lot never round onto it.
"""
from __future__ import annotations

from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from types import SimpleNamespace as NS
from typing import ClassVar

import pytest

from goldenswing.alerts.telegram import _mirror_blocked_caption
from goldenswing.charts.engine import _clean_volume
from goldenswing.execution import funnel as F
from goldenswing.execution.executor import (
    OrderRequest,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.runner import RunnerConfig, _dispatch_ok

SECRET = "hunt" + "er2x9"
SECRET2 = "ab12" + "cd34"
_BRAILLE = {
    c: chr(0x2800 + o) for c, o in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}


def _br(word):
    return "".join(_BRAILLE[c] for c in word)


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


class _StoredDescriptor:
    def __init__(self):
        self.note = "ok"

    @property
    def lot_size(self):
        return 5


class _AuthorityDescriptor:
    @property
    def official_lots(self):
        return 5


# ---------------------------------------------------------- honest
def test_honest_min_lot_and_telemetry_everywhere():
    assert F.decision_bucket(_dec(
        official_lots=0.01, demo=True, connected=True)) \
        == "ordered"
    out = F.terminal_decision(_dec(
        note="pass_rate=0.95 pwd_index=3 "
             "margin_used=10 token_count=5"))
    assert out["result"] == "accepted" and out["lots"] == 0.01
    assert "pass_rate=0.95" in out["note"]
    assert "pwd_index=3" in out["note"]
    assert validate_order_request(_req(
        official_lots=0.01, official_demo=True,
        connected=True,
        note="pass_rate=0.95 pwd_index=3 "
             "margin_used=10 token_count=5")) is None
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    cfg.official_lots = 0.01
    cfg.note = "pass_rate=0.95 pwd_index=3"
    cfg.validate()
    assert cfg.auto_execute is True
    assert "official_lots" not in cfg.__dict__
    base = "✅ 0.01 lots @ 2000 (ticket 123)"
    assert _dispatch_ok(NS(
        handled=True,
        message=base + " official lots=0.01 demo=true "
                       "pass_rate=0.95 pwd_index=3 "
                       "margin_used=10 token_count=5")) is True
    text = ("✅ TAKE XAUUSD 0.01 lots @ 2000 "
            "official lots=0.01 demo=true pass_rate=0.95 "
            "pwd_index=3 margin_used=10 token_count=5")
    assert _mirror_blocked_caption(text) is False
    assert _clean_volume(0.01) == 0.01
    assert _clean_volume(Decimal("0.01")) == 0.01
    assert len(PLAYBOOK_NAMES) == 139


# ---------------------------------------------------------- funnel
@pytest.mark.parametrize("sep", ["_", ".", "/", ":", ";", "|"])
def test_funnel_chunked_sizing_keys(sep):
    for key, value in (
            (sep.join("lots"), 5),
            (f"lot{sep}size", 5),
            (f"risk{sep}pct", 0.5) if sep != "_"
            else (f"risk{sep}percent", 50)):
        dec = _dec(**{key: value})
        assert F.decision_bucket(dec) != "ordered", key
        out = F.terminal_decision(dec)
        assert out["result"] is None, key
        assert out.get(key) is None, key


@pytest.mark.parametrize("key,value", [
    ("lima oscar tango sierra", 5),
    ("lima-oscar-tango-sierra", 5),
    ("quebec uniform alfa november tango india tango yankee", 5),
    ("victor oscar lima uniform mike echo", 5),
    (_br("lots"), 5),
    (_br("volume"), 5),
    ("official_lots", 5),
    ("verified_lot_size", 5),
    ("genuine_qty", 5),
    ("actual_volume", 5),
    ("verified_risk_pct", 0.5),
    ("actual_risk_percent", 50),
    ("official_demo", False),
    ("verified_connected", False),
    ("genuine_demo", False),
    ("actual_connected", False),
    ("official_connected", "disconnected"),
    ("demo", "live"),
    ("connected", False),
])
def test_funnel_encoded_authority_twin(key, value):
    dec = _dec(**{key: value})
    assert F.decision_bucket(dec) != "ordered", key
    assert F.terminal_decision(dec)["result"] is None, key


@pytest.mark.parametrize("extra", [
    {"meta": MappingProxyType({"lots": 5})},
    {"meta": ChainMap({"official_lots": 5}, {})},
    {"meta": deque([{"official_lots": 5}])},
    {"meta": _StoredDescriptor()},
    {"meta": _AuthorityDescriptor()},
    {"meta": lambda: {"lots": 5}},
])
def test_funnel_container_callback_descriptor(extra):
    assert F.decision_bucket(_dec(**extra)) != "ordered"
    assert F.terminal_decision(
        _dec(**extra))["result"] is None


@pytest.mark.parametrize("note", [
    "l/o/t/s=5", "lot|size=5", "risk;pct=0.5",
    "lima oscar tango sierra = 5", _br("lots") + "=5",
    "official_demo=false", "connected=false",
    "lots=0.010000000000000001",
])
def test_funnel_encoded_sizing_note(note):
    dec = _dec(note=note)
    assert F.decision_bucket(dec) != "ordered", note
    assert F.terminal_decision(dec)["result"] is None


@pytest.mark.parametrize("note", [
    "papa alfa sierra sierra whisky oscar romeo delta = "
    + SECRET,
    _br("password") + " " + SECRET,
    _br("pass") + " " + SECRET,
    _br("pwd") + " " + SECRET2,
    "pass " + SECRET2,
    "pwd " + SECRET2,
    "pass_rate=" + SECRET2,
    "pass rate " + SECRET2,
    "pwd index " + SECRET2,
])
def test_funnel_secret_dress_redacted(note):
    out = F.terminal_decision(_dec(note=note))
    assert SECRET not in str(out), note
    assert SECRET2 not in str(out), note


def test_funnel_exact_hair_beside_min_lot():
    for value in (Fraction(1, 100) + Fraction(1, 10 ** 18),
                  Decimal("0.010000000000000001")):
        dec = _dec(lot_size=value)
        assert F.decision_bucket(dec) != "ordered"
        assert F.terminal_decision(dec)["result"] is None


# -------------------------------------------------------- executor
@pytest.mark.parametrize("sep", ["_", ".", "/", ":", ";", "|"])
def test_executor_chunked_sizing_keys(sep):
    for key, value in ((sep.join("lots"), 5),
                       (f"lot{sep}size", 5),
                       (f"risk{sep}pct", 0.5)):
        assert validate_order_request(
            _req(**{key: value})) is not None, key


@pytest.mark.parametrize("key,value", [
    ("lima oscar tango sierra", 5),
    ("quebec uniform alfa november tango india tango yankee", 5),
    (_br("lots"), 5),
    ("official_lots", 5),
    ("verified_lot_size", 5),
    ("genuine_qty", 5),
    ("actual_volume", 5),
    ("official_demo", False),
    ("verified_connected", False),
    ("genuine_demo", False),
    ("connected", False),
    ("actual_demo", "live"),
    ("meta", MappingProxyType({"lots": 5})),
    ("meta", ChainMap({"official_lots": 5}, {})),
    ("meta", deque([{"official_lots": 5}])),
    ("meta", _StoredDescriptor()),
    ("meta", _AuthorityDescriptor()),
    ("meta", lambda: {"lots": 5}),
    ("note", "l/o/t/s=5"),
    ("note", "lot|size=5"),
    ("note", "risk;pct=0.5"),
    ("note", "lima oscar tango sierra = 5"),
    ("note", _br("lots") + "=5"),
    ("note", "official_demo=false"),
    ("note", "pass " + SECRET2),
    ("note", "pwd " + SECRET2),
    ("note", "papa alfa sierra sierra whisky oscar "
             "romeo delta = " + SECRET),
    ("note", _br("pass") + " " + SECRET),
    ("note", "lots=0.010000000000000001"),
    ("official_lots", Decimal("0.010000000000000001")),
])
def test_executor_encoded_authority_extra(key, value):
    assert validate_order_request(
        _req(**{key: value})) is not None, key
    snap = snapshot_order_request(_req(**{key: value}))
    assert not isinstance(snap, OrderRequest), key


def test_executor_flipping_authority_descriptor():
    class Flip(OrderRequest):
        reads: ClassVar = [0]

        @property
        def official_lots(self):
            self.reads[0] += 1
            return 0.01 if self.reads[0] <= 1 else 5

    req = Flip(symbol="XAUUSD", direction=1, volume=0.01,
               stop_loss=1990.0, entry_ref=2000.0,
               take_profit=2020.0)
    assert validate_order_request(req) is not None


# ---------------------------------------------------------- runner
@pytest.mark.parametrize("key,value", [
    ("l/o/t/s", 5), ("lot|size", 5), ("risk;pct", 0.5),
    ("lima oscar tango sierra", 5),
    (_br("lots"), 5),
    ("official_lots", 5),
    ("verified_lot_size", 5),
    ("genuine_qty", 5),
    ("actual_lots", 5),
    ("official_demo", False),
    ("verified_connected", False),
    ("connected", False),
    ("meta", MappingProxyType({"lots": 5})),
    ("meta", ChainMap({"lots": 5}, {})),
    ("meta", deque([{"official_lots": 5}])),
    ("meta", _StoredDescriptor()),
    ("meta", _AuthorityDescriptor()),
    ("meta", lambda: {"lots": 5}),
    ("note", "l/o/t/s=5"),
    ("note", "lima oscar tango sierra = 5"),
    ("note", _br("lots") + "=5"),
    ("note", "official_demo=false"),
    ("note", "pass " + SECRET2),
    ("official_lots", Decimal("0.010000000000000001")),
])
def test_runner_encoded_authority_extra(key, value):
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    setattr(cfg, key, value)
    cfg.validate()
    assert key not in cfg.__dict__, key
    assert cfg.auto_execute is False, key
    assert cfg.fixed_lots == 0.01


def test_runner_class_descriptor_sizing_dissent():
    class Cfg(RunnerConfig):
        @property
        def official_lots(self):
            return 5

    cfg = Cfg(auto_execute=True, fixed_lots=0.01)
    cfg.validate()
    assert cfg.auto_execute is False

    class Cfg2(RunnerConfig):
        lot_size = 5

    cfg = Cfg2(auto_execute=True, fixed_lots=0.01)
    cfg.validate()
    assert cfg.auto_execute is False


# -------------------------------------------------------- dispatch
@pytest.mark.parametrize("suffix", [
    " l/o/t/s=5", " lot|size=5", " risk;pct=0.5",
    " lima oscar tango sierra = 5",
    " " + _br("lots") + "=5",
    " demo=false", " connected=false",
    " official_demo=false",
    " pass " + SECRET2, " pwd " + SECRET2,
    " pass=" + SECRET2,
    " papa alfa sierra sierra whisky oscar romeo delta = "
    + SECRET,
    " " + _br("pass") + " " + SECRET,
    " lots=0.010000000000000001",
    " risk_pct=0.10000000000000001",
])
def test_dispatch_encoded_secret_or_sizing(suffix):
    message = "✅ 0.01 lots @ 2000 (ticket 123)" + suffix
    assert _dispatch_ok(NS(
        handled=True, message=message)) is False, suffix


def test_dispatch_container_and_flipping_message():
    base = "✅ 0.01 lots @ 2000 (ticket 123)"
    assert _dispatch_ok(NS(
        handled=True, message=base,
        meta=MappingProxyType({"lots": 5}))) is False
    assert _dispatch_ok(NS(
        handled=True, message=base,
        meta=ChainMap({"official_lots": 5}, {}))) is False
    assert _dispatch_ok(NS(
        handled=True, message=base,
        meta=lambda: {"lots": 5})) is False

    class Flip:
        handled = True
        reads: ClassVar = [0]

        @property
        def message(self):
            type(self).reads[0] += 1
            return base if type(self).reads[0] <= 1 else \
                "✅ 5 lots @ 2000 (ticket 123)"

    assert _dispatch_ok(Flip()) is False


# ---------------------------------------------------------- mirror
@pytest.mark.parametrize("suffix", [
    " l/o/t/s=5", " lot|size=5", " risk;pct=0.5",
    " lima oscar tango sierra = 5",
    " " + _br("lots") + "=5",
    " demo=false", " connected=false",
    " official_demo=false",
    " pass " + SECRET2, " pwd " + SECRET2,
    " pass=" + SECRET2,
    " pass_rate=" + SECRET2,
    " papa alfa sierra sierra whisky oscar romeo delta = "
    + SECRET,
    " " + _br("pass") + " " + SECRET,
    " lots=0.010000000000000001",
    " risk_pct=0.10000000000000001",
])
def test_mirror_encoded_secret_or_sizing(suffix):
    text = "✅ TAKE XAUUSD 0.01 lots @ 2000" + suffix
    assert _mirror_blocked_caption(text) is True, suffix


# ---------------------------------------------------------- charts
def test_chart_exact_hair_past_lot_cap():
    class DecimalSub(Decimal):
        pass

    class FractionSub(Fraction):
        pass

    for value in (
            Decimal("1000.0000000000000001"),
            Fraction(1000) + Fraction(1, 10 ** 18),
            DecimalSub("1000.0000000000000001"),
            FractionSub(1000) + Fraction(1, 10 ** 18),
            1000.0000000000002):
        assert _clean_volume(value) is None, value
    assert _clean_volume(1000) == 1000
