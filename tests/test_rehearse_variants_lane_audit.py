"""Placement rehearsal variants: requote, market closed,
digits/volume-step broker variant, wide spread.

Breaker audit follow-up (2026-12-25): the original rehearsal
proved one geometry point — XAUUSDm digits=3, spread 0.24,
volume step 0.01, broker always accepting.  Real MT5 refusal
classes (requote 10004, market closed 10018) and broker-spec
variants (digits=2, volume step 0.1, wide/blown spread) were
unrehearsed.  These tests drive the shared executor path
against the strict fake with scripted broker retcodes.

Honest scope: still fake-terminal proof.  A scripted retcode
proves the executor names the refusal, sends exactly once
(no blind retry beside a possible fill), and books no phantom
position/order — it does not prove a real terminal's requote
price, session calendar, or margin arithmetic.
"""
import re

from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor

_COMMENT_RE = re.compile(r"^[A-Za-z0-9_]{0,24}$")
_ENTRY, _STOP, _TARGET = 3733.88, 3741.01, 3707.33


def _fake(send_script=(), *, bid=_ENTRY - 0.12, ask=_ENTRY + 0.12,
          digits=3, point=0.001, **kw):
    return FakeMT5(symbols=["XAUUSDm"], digits=digits, point=point,
                   leverage=2000, base_price=_ENTRY,
                   tick_script=[(bid, ask, 0)],
                   send_script=list(send_script), **kw)


def _req(**kw):
    base = dict(symbol="XAUUSDm", direction=-1, volume=0.01,
                stop_loss=_STOP, entry_ref=_ENTRY - 0.12,
                targets=[_TARGET], take_profit=_TARGET, atr=5.0,
                alert_id="variants", magic=260101)
    base.update(kw)
    return OrderRequest(**base)


def _shape(request, digits, step):
    assert _COMMENT_RE.match(request.get("comment", "")), request
    for field in ("price", "sl", "tp"):
        value = request.get(field, 0.0)
        if value:
            assert value == round(value, digits), (field, value)
    steps = request["volume"] / step
    assert abs(steps - round(steps)) < 1e-9, request
    assert isinstance(request.get("magic", 0), int)


def test_requote_is_named_sent_once_and_books_nothing():
    fake = _fake([FakeMT5.TRADE_RETCODE_REQUOTE])
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req())
    assert not result.ok
    assert result.retcode == 10004
    assert result.reason_code == "order.requote", result
    # Exactly one send: a requote is never blind-retried beside
    # a possible fill, and no phantom position is booked.
    assert len(fake.sent) == 1
    assert fake.positions_store == []
    _shape(fake.sent[0], digits=3, step=0.01)


def test_requote_then_fresh_decision_fills_exactly_once():
    fake = _fake([FakeMT5.TRADE_RETCODE_REQUOTE])
    executor = MT5Executor(mt5_module=fake, magic=260101)
    first = executor.place_order(_req())
    assert first.reason_code == "order.requote"
    # Recovery is a fresh caller decision at a fresh tick, not
    # an executor-internal chase.
    second = executor.place_order(_req())
    assert second.ok, second.message
    assert len(fake.sent) == 2
    assert len(fake.positions_store) == 1
    position = fake.positions_store[0]
    assert position.sl > _ENTRY > position.tp


def test_market_closed_is_named_sent_once_and_books_nothing():
    fake = _fake([(FakeMT5.TRADE_RETCODE_MARKET_CLOSED,
                   "market closed")])
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req())
    assert not result.ok
    assert result.retcode == 10018
    assert result.reason_code == "path.market_closed", result
    assert len(fake.sent) == 1
    assert fake.positions_store == []


def test_market_closed_pending_rests_nothing():
    fake = _fake([FakeMT5.TRADE_RETCODE_MARKET_CLOSED])
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(order_kind="limit", order_price=3738.0,
             entry_ref=3738.0))
    assert not result.ok
    assert result.retcode == 10018
    assert result.reason_code == "path.market_closed", result
    assert len(fake.sent) == 1
    assert fake.orders_store == []
    assert fake.positions_store == []


def test_requote_on_close_keeps_the_position():
    fake = _fake()
    executor = MT5Executor(mt5_module=fake, magic=260101)
    filled = executor.place_order(_req())
    assert filled.ok, filled.message
    fake.send_script.append(FakeMT5.TRADE_RETCODE_REQUOTE)
    closed = executor.close_position(filled.ticket)
    assert not closed.ok
    assert closed.retcode == 10004
    assert closed.reason_code == "order.requote", closed
    # The position survives a requoted close untouched.
    assert len(fake.positions_store) == 1
    assert fake.positions_store[0].ticket == filled.ticket


def test_digits2_broker_rounds_every_price_to_its_grid():
    # 3-decimal geometry inputs on a digits=2 / point=0.01
    # broker: every sent price must land on the 2-digit grid.
    fake = _fake(bid=3733.876, ask=3734.116, digits=2, point=0.01)
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(entry_ref=3733.876, stop_loss=3741.014,
             take_profit=3707.326, targets=[3707.326]))
    assert result.ok, result.message
    assert len(fake.sent) == 1
    sent = fake.sent[0]
    assert sent["price"] == 3733.88
    assert sent["sl"] == 3741.01
    assert sent["tp"] == 3707.33
    _shape(sent, digits=2, step=0.01)
    assert len(fake.positions_store) == 1


def test_volume_step_variant_refuses_off_step_pre_send():
    # Broker variant: min/step 0.1, max 5.0 (not the assumed
    # 0.01 step).  On-step volume fills; off-step and below-min
    # volumes refuse named before anything reaches the broker.
    def attempt(volume):
        fake = _fake(digits=2, point=0.01, volume_min=0.1,
                     volume_step=0.1, volume_max=5.0)
        result = MT5Executor(
            mt5_module=fake, magic=260101).place_order(
                _req(volume=volume))
        return fake, result

    fake, result = attempt(0.1)
    assert result.ok, result.message
    _shape(fake.sent[0], digits=2, step=0.1)
    for volume in (0.15, 0.05):
        fake, result = attempt(volume)
        assert not result.ok
        assert result.reason_code == "order.invalid_volume", result
        assert "step 0.1" in result.message, result.message
        assert fake.sent == []
        assert fake.positions_store == []


def test_wide_spread_friction_refuses_pre_send_with_numbers():
    # Spread 2.40 (10x the rehearsed 0.24) against a ~7.13 stop
    # is 0.288 of stop distance: friction refuses before send,
    # setup stays alive, nothing reaches the broker.
    fake = _fake(bid=_ENTRY - 1.20, ask=_ENTRY + 1.20)
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(entry_ref=_ENTRY - 1.20))
    assert not result.ok
    assert result.reason_code == "risk.friction", result
    assert "spread 2.400" in result.message, result.message
    assert fake.sent == []
    assert fake.positions_store == []


def test_wide_spread_admissible_deviation_covers_spread():
    # Spread 1.20 with a 15.00 stop (0.080 of stop) is friction-
    # admissible; deviation must cover the spread in points
    # (a fixed 20 points = $0.02 would be a requote factory).
    fake = _fake(bid=_ENTRY - 0.60, ask=_ENTRY + 0.60)
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(entry_ref=_ENTRY - 0.60, stop_loss=_ENTRY + 15.0,
             take_profit=_ENTRY - 30.0, targets=[_ENTRY - 30.0]))
    assert result.ok, result.message
    deviation = fake.sent[0]["deviation"]
    assert deviation * 0.001 >= 1.20 - 0.001, deviation
    assert deviation <= 2000, deviation


def test_blown_spread_deviation_is_capped_not_a_chase():
    # Spread 5.00, friction-admissible only via a 60.00 stop:
    # deviation caps at $2.00 of tolerance (2000 points at
    # point 0.001), never the full 5000-point spread.
    fake = _fake(bid=_ENTRY - 2.50, ask=_ENTRY + 2.50)
    result = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _req(entry_ref=_ENTRY - 2.50, stop_loss=_ENTRY + 60.0,
             take_profit=_ENTRY - 120.0, targets=[_ENTRY - 120.0],
             atr=20.0))
    assert result.ok, result.message
    assert fake.sent[0]["deviation"] == 2000
