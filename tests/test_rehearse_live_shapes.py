"""Rehearsal live-shape expansion (fake terminal, named scope).

Variants proved requote/market-closed and broker-spec shapes for
one SHORT geometry.  Live shapes still unrehearsed: LONG market,
pending buy-stop, plain-symbol digits=2 broker, and the wider
MT5 refusal retcode classes.  Every scripted refusal must be
named, sent exactly once, and book nothing — no blind retry
beside a possible fill, whatever the retcode.
"""
import re

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor

_COMMENT_RE = re.compile(r"^[A-Za-z0-9_]{0,24}$")
_ENTRY, _STOP, _TARGET = 3733.88, 3741.01, 3707.33


def _fake(send_script=(), *, symbol="XAUUSDm", digits=3,
          point=0.001, bid=_ENTRY - 0.12, ask=_ENTRY + 0.12, **kw):
    return FakeMT5(symbols=[symbol], digits=digits, point=point,
                   leverage=2000, base_price=_ENTRY,
                   tick_script=[(bid, ask, 0)],
                   send_script=list(send_script), **kw)


def _req(**kw):
    base = dict(symbol="XAUUSDm", direction=-1, volume=0.01,
                stop_loss=_STOP, entry_ref=_ENTRY - 0.12,
                targets=[_TARGET], take_profit=_TARGET, atr=5.0,
                alert_id="shapes", magic=260101)
    base.update(kw)
    return OrderRequest(**base)


def _shape(request, digits):
    assert _COMMENT_RE.match(request.get("comment", "")), request
    for field in ("price", "sl", "tp"):
        value = request.get(field, 0.0)
        if value:
            assert value == round(value, digits), (field, value)
    assert isinstance(request.get("magic", 0), int)
    assert "type_filling" in request, request


def test_long_market_shape_fills_with_bracket():
    fake = _fake()
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(direction=1, entry_ref=_ENTRY + 0.12,
             stop_loss=_ENTRY - 7.13, take_profit=_ENTRY + 26.55,
             targets=[_ENTRY + 26.55]))
    assert result.ok, result.message
    _shape(fake.sent[0], digits=3)
    assert len(fake.positions_store) == 1
    position = fake.positions_store[0]
    assert position.sl < _ENTRY < position.tp


def test_pending_buy_stop_rests_with_shape():
    fake = _fake()
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(direction=1, order_kind="stop", order_price=3745.0,
             entry_ref=3745.0, stop_loss=3738.0,
             take_profit=3770.0, targets=[3770.0]))
    assert result.ok, result.message
    _shape(fake.sent[0], digits=3)
    assert len(fake.orders_store) == 1
    assert fake.positions_store == []


def test_plain_symbol_digits2_broker_shape():
    fake = _fake(symbol="XAUUSD", digits=2, point=0.01,
                 bid=3733.88, ask=3734.12)
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(symbol="XAUUSD", entry_ref=3733.88))
    assert result.ok, result.message
    _shape(fake.sent[0], digits=2)
    assert len(fake.positions_store) == 1


# MT5 refusal classes beyond requote/market-closed: invalid
# request/volume/price/stops, trade disabled, no money, price
# off.  Scripted at the fake; the executor must name each,
# send once, and book no phantom state.  Invalid filling
# (10030) is NOT a refusal of intent: the executor retries
# the next filling mode (see below).
_REFUSALS = [10013, 10014, 10015, 10016, 10017, 10019, 10021]


@pytest.mark.parametrize("retcode", _REFUSALS)
def test_refusal_retcode_named_sent_once_books_nothing(retcode):
    fake = _fake([retcode])
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req())
    assert not result.ok
    assert result.retcode == retcode, result
    assert result.reason_code, result
    assert len(fake.sent) == 1
    assert fake.positions_store == []
    assert fake.orders_store == []


def test_invalid_filling_retries_next_mode_fills_once():
    fake = _fake([10030])
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req())
    assert result.ok, result.message
    assert len(fake.sent) == 2
    assert fake.sent[0]["type_filling"] != \
        fake.sent[1]["type_filling"]
    assert len(fake.positions_store) == 1


def test_refusal_then_fresh_decision_fills_once():
    fake = _fake([10019])
    executor = MT5Executor(mt5_module=fake, magic=260101)
    assert not executor.place_order(_req()).ok
    second = executor.place_order(_req())
    assert second.ok, second.message
    assert len(fake.sent) == 2
    assert len(fake.positions_store) == 1
