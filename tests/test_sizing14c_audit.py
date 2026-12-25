"""Sizing14c lane audit (sizing consumption surfaces).

NEW shapes past size13c: synonym sizing twins (lot_size /
position_size / qty / risk_percent / account_equity ...) and
dotted/spaced lot keys beside an exact 0.01-lot fill in the
funnel record; single (non-duplicate) JSON / assignment sizing
notes contradicting the exact lots/risk; generator/set sizing
rows dropped unread; totp/pwd secret tails in sizing text;
synonym/container/JSON sizing extras on an OrderRequest
validating clean at 0.01 lots; RunnerConfig retaining
lot_size/qty/meta sizing twins armed; dispatch text counting
a second/exponent/comma lot fact as placed; mirror captions
carrying pwd/access-key/ssh-key secrets or a second inflated
lot assignment; chart lot labels drawing 500k lots and a
Fraction/Decimal hair past the cap rounded onto it.  Honest
0.01 min lot, coherent twins, margin_used/token_count and
producer risk-money text still stand.
"""
from __future__ import annotations

from collections import deque
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS
from typing import ClassVar

import pytest

from goldenswing.alerts.telegram import _mirror_blocked_caption, mirror_worthy
from goldenswing.charts.engine import _clean_volume
from goldenswing.charts.signal_model import LifecycleStudy, PartialExit
from goldenswing.execution import funnel as F
from goldenswing.execution.executor import (
    OrderRequest,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.runner import RunnerConfig, _dispatch_ok

SECRET = "hunter2x9"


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


# ---------------------------------------------------------- honest
def test_honest_min_lot_everywhere():
    assert F.decision_bucket(_dec()) == "ordered"
    out = F.terminal_decision(_dec(note="lots=0.01 risk 1%"))
    assert out["result"] == "accepted" and out["lots"] == 0.01
    assert validate_order_request(_req()) is None
    snap = snapshot_order_request(
        _req(volume=Fraction(1, 100)))
    assert isinstance(snap, OrderRequest)
    assert snap.volume == 0.01
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    cfg.validate()
    assert cfg.auto_execute is True and cfg.fixed_lots == 0.01
    assert _dispatch_ok(NS(
        handled=True,
        message="✅ 0.01 lots @ 2000 (ticket 123)")) is True
    text = "✅ TAKE XAUUSD 0.01 lots @ 2000 risk 10 USD"
    assert mirror_worthy(text) is True
    assert _mirror_blocked_caption(text) is False
    assert _mirror_blocked_caption(
        text + " margin_used=10 token_count=5") is False
    assert _clean_volume(0.01) == 0.01
    lc = LifecycleStudy(
        direction=1, entry_ref=2000.0, structural_stop=1990.0,
        state="open", ticket=1, volume=0.01,
        fill_price=2000.0, fill_ts=1700000000.0)
    assert lc.volume == 0.01


# ---------------------------------------------------------- funnel
@pytest.mark.parametrize("key", [
    "lot_size", "position_size", "qty", "quantity", "vol",
    "lotSize", "positionSize", "risk_percent",
    "risk_percentage", "riskPercent", "l.o.t.s", "l o t s",
    "l-o-t-s", "r.i.s.k._.p.c.t",
])
def test_funnel_synonym_sizing_twin_never_orders(key):
    dec = _dec(**{key: 5})
    assert F.decision_bucket(dec) != "ordered", key
    out = F.terminal_decision(dec)
    assert out["result"] is None, key
    assert out.get(key) is None, key


@pytest.mark.parametrize("key", [
    "account_equity", "equity_usd", "balance_usd",
    "margin_used", "used_margin", "risk_money_usd",
])
def test_funnel_account_synonym_not_recorded(key):
    out = F.terminal_decision(_dec(**{key: 123456}))
    assert out.get(key) is None, key
    assert out["lots"] == 0.01


@pytest.mark.parametrize("extra", [
    {"sizing": {"lot_size": 5}},
    {"sizing": {"risk_percent": 50}},
    {"rows": [{"qty": 5}]},
    {"rows": [{"lots": 5}]},
    {"rows": (x for x in [{"lots": 5}])},
    {"rows": deque([{"lot_size": 5}])},
])
def test_funnel_nested_container_sizing_dissent(extra):
    dec = _dec(**extra)
    assert F.decision_bucket(dec) != "ordered", extra
    out = F.terminal_decision(dec)
    assert "5" not in str(out.get("sizing", ""))
    assert out["result"] is None


@pytest.mark.parametrize("note", [
    '{"lots": 5}', "{'lots': 5}", "lots=5", "lots: 5",
    "lot_size=5", "qty=5", "risk_pct=0.5",
    "risk_percent=50", "risk 50%",
    '{"lots": 0.01, "lots": 5}',
    '{"risk_pct": 0.01, "risk_pct": 0.5}',
])
def test_funnel_sizing_note_contradiction(note):
    dec = _dec(note=note)
    assert F.decision_bucket(dec) != "ordered", note
    assert F.terminal_decision(dec)["result"] is None


@pytest.mark.parametrize("note", [
    "totp 123456 lots 0.01", f"pwd {SECRET}",
    f"access-key {SECRET}", f"ssh-key {SECRET}",
])
def test_funnel_secret_shapes_in_sizing_text(note):
    out = F.terminal_decision(_dec(note=note))
    assert SECRET not in str(out)
    assert "123456" not in str(out)


# -------------------------------------------------------- executor
@pytest.mark.parametrize("key,value", [
    ("lot_size", 5), ("position_size", 5), ("qty", 5),
    ("quantity", 5), ("lots", 5), ("fixed_lots", 5),
    ("risk_pct", 0.5), ("risk_percent", 50),
    ("equity", 123456), ("account_equity", 123456),
    ("balance", 123456), ("meta", {"lot_size": 5}),
    ("meta", [{"qty": 5}]),
    ("meta", (x for x in [{"lot_size": 5}])),
    ("note", "lot_size=5"),
    ("note", '{"lot_size": 5}'),
    ("note", '{"volume": 0.01, "volume": 5}'),
    ("note", f"pwd {SECRET}"),
])
def test_executor_synonym_sizing_extra_refuses(key, value):
    req = _req(**{key: value})
    assert validate_order_request(req) is not None, key
    snap = snapshot_order_request(_req(**{key: value}))
    assert not isinstance(snap, OrderRequest), key


def test_executor_coherent_synonym_and_fraction_hairs():
    assert validate_order_request(
        _req(lot_size=0.01, risk_pct=0.01)) is None
    hair_over = Fraction(100) + Fraction(1, 10 ** 18)
    assert validate_order_request(
        _req(volume=hair_over)) is not None
    hair_under = Fraction(1, 1000) - Fraction(1, 10 ** 18)
    assert validate_order_request(
        _req(volume=hair_under)) is not None
    assert validate_order_request(
        _req(volume=Decimal("0.01"))) is None


def test_executor_flipping_synonym_descriptor_refuses():
    class Flip(OrderRequest):
        reads: ClassVar = [0]

        @property
        def lot_size(self):
            self.reads[0] += 1
            return 0.01 if self.reads[0] <= 1 else 5

    req = Flip(symbol="XAUUSD", direction=1, volume=0.01,
               stop_loss=1990.0, entry_ref=2000.0,
               take_profit=2020.0)
    assert validate_order_request(req) is not None


# ---------------------------------------------------------- runner
@pytest.mark.parametrize("key,value", [
    ("lot_size", 5), ("qty", 5), ("lots", 5),
    ("fixed_lot", 5), ("position_size", 5),
    ("equity", 123456), ("meta", {"lot_size": 5}),
    ("meta", (x for x in [{"lot_size": 5}])),
    ("note", "lot_size=5"),
    ("note", '{"fixed_lots": 0.01, "fixed_lots": 5}'),
])
def test_runner_config_sizing_twin_stripped_disarmed(
        key, value):
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    setattr(cfg, key, value)
    cfg.validate()
    assert key not in cfg.__dict__, key
    assert cfg.auto_execute is False, key
    assert cfg.fixed_lots == 0.01
    assert cfg.risk_pct == 0.01


@pytest.mark.parametrize("message", [
    "✅ 0.01 lots @ 2000 (ticket 123) lots=5",
    "✅ 0.01 lots @ 2000 (ticket 123) 5 lots @ 2000",
    "✅ 5 lots @ 2000 (ticket 123) 0.01 lots @ 2000",
    "✅ 1e2 lots @ 2000 (ticket 123)",
    "✅ 5,000 lots @ 2000 (ticket 123)",
    "✅ 0.01 lots @ 2000 (ticket 123) risk_pct=0.5",
])
def test_dispatch_second_or_dressed_lot_fact(message):
    assert _dispatch_ok(NS(
        handled=True, message=message)) is False


# -------------------------------------------------------- telegram
@pytest.mark.parametrize("suffix", [
    f" pwd {SECRET}", f" access-key {SECRET}",
    f" ssh-key {SECRET}", " lots=5", " lot_size=5",
    " qty=5", " volume=5", " position_size=5",
    " lots=5000", " risk_pct=0.5", " risk_percent=50",
    " equity 123456", " account equity 123456",
])
def test_mirror_sizing_secret_or_inflated_lot_blocked(suffix):
    text = "✅ TAKE XAUUSD 0.01 lots @ 2000" + suffix
    assert mirror_worthy(text) is True
    assert _mirror_blocked_caption(text) is True, suffix


# ---------------------------------------------------------- charts
@pytest.mark.parametrize("value", [
    500000, 1001, Fraction(1000) + Fraction(1, 10 ** 18),
    Decimal("1000.0000000000000001"),
])
def test_chart_lot_label_cap_and_hair(value):
    assert _clean_volume(value) is None
    lc = LifecycleStudy(
        direction=1, entry_ref=2000.0, structural_stop=1990.0,
        state="open", ticket=1, volume=value,
        fill_price=2000.0, fill_ts=1700000000.0)
    assert lc.volume is None


def test_chart_partial_lot_cap():
    lc = LifecycleStudy(
        direction=1, entry_ref=2000.0, structural_stop=1990.0,
        state="open", ticket=1, volume=0.01,
        fill_price=2000.0, fill_ts=1700000000.0,
        partials=(PartialExit(
            1700000100.0, 2010.0, 500000.0),))
    assert lc.partials == ()
