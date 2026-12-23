"""Order4 slice B audit: MT5 executor / isolated / worker seams.

Local-invalid resend discipline, canonical enum constants,
isolated hello sanitization, non-JSON request types, symbol-spec
coherence, symbol identity, degenerate ticks, magic-0 identity.
"""
import json
import time
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor, MT5Unavailable


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 1990.0, "take_profit": 2020.0,
            "entry_ref": 2000.15, "magic": 260101, "alert_id": "T1"}
    base.update(kw)
    return OrderRequest(**base)


def _res(code=10009, **kw):
    base = {"retcode": code, "order": 7001, "deal": 7001,
            "price": 2000.30, "volume": 0.10, "comment": "done"}
    base.update(kw)
    return NS(**base)


def _script(fake, fn):
    sent = []

    def send(request):
        sent.append(dict(request))
        return fn(request, len(sent))

    fake.order_send = send
    return sent


def _pos(**kw):
    base = {"ticket": 5001, "symbol": "XAUUSD", "type": 0,
            "volume": 0.10, "price_open": 2000.30, "sl": 1990.0,
            "tp": 2020.0, "magic": 260101, "comment": "GS_T1",
            "time": int(time.time())}
    base.update(kw)
    return NS(**base)


def _pend(**kw):
    base = {"ticket": 6001, "symbol": "XAUUSD", "type": 2,
            "volume_current": 0.10, "price_open": 1995.0,
            "sl": 1990.0, "tp": 2020.0, "magic": 260101,
            "comment": "GS_T1"}
    base.update(kw)
    return NS(**base)


# ------------------------------------------------- 1. local-invalid
def test_non_none_corrupt_retcode_never_resends_or_classifies():
    fake = FakeMT5()
    fake._last_error = (-2, 'Invalid "comment" argument')
    sent = _script(fake, lambda r, n: _res(retcode="x"))
    out = MT5Executor(fake).place_order(_req())
    assert len(sent) == 1
    assert not out.ok and out.reason_code == "order.unknown_broker"


def test_non_none_corrupt_retcode_pending_unknown_one_send():
    fake = FakeMT5()
    fake._last_error = (-2, 'Invalid "comment" argument')
    sent = _script(fake, lambda r, n: _res(retcode=None))
    out = MT5Executor(fake).place_order(
        _req(order_kind="limit", order_price=1995.0))
    assert len(sent) == 1
    assert not out.ok and out.reason_code == "order.unknown_broker"


def test_none_field_not_in_request_is_unknown_cancel():
    fake = FakeMT5()
    fake._last_error = (-2, 'Invalid "comment" argument')
    sent = _script(fake, lambda r, n: None)
    out = MT5Executor(fake).cancel_pending(6001)
    assert len(sent) == 1 and "comment" not in sent[0]
    assert not out.ok and out.reason_code == "order.unknown_broker"


def test_none_field_not_in_request_is_unknown_modify():
    fake = FakeMT5()
    fake.positions_store = [_pos()]
    fake._last_error = (-2, 'Invalid "comment" argument')
    sent = _script(fake, lambda r, n: None)
    out = MT5Executor(fake).modify_sl(5001, 1995.0)
    assert len(sent) == 1 and "comment" not in sent[0]
    assert not out.ok and out.reason_code == "order.unknown_broker"


def test_none_field_in_request_named_not_unknown():
    fake = FakeMT5()
    fake._last_error = (-2, 'Invalid "volume" argument')
    sent = _script(fake, lambda r, n: None)
    out = MT5Executor(fake).place_order(_req())
    assert len(sent) == 1
    assert not out.ok and out.reason_code == "order.invalid_volume"


def test_legit_comment_retry_once_on_none_minus2():
    fake = FakeMT5()

    def fn(request, n):
        if n == 1:
            fake._last_error = (-2, 'Invalid "comment" argument')
            return None
        return _res()

    sent = _script(fake, fn)
    out = MT5Executor(fake).place_order(_req())
    assert out.ok, out.message
    assert len(sent) == 2 and sent[1]["comment"] == "GS"


def test_legit_filling_retry_on_10030():
    fake = FakeMT5()
    # Honest invalid-fill answer carries no order/deal/fill
    # facts; a 10030 carrying a deal is unknown-outcome and
    # never retries (exec10a).
    sent = _script(
        fake, lambda r, n: _res(10030, order=0, deal=0,
                                price=0.0, volume=0.0,
                                comment="invalid fill")
        if n == 1 else _res())
    out = MT5Executor(fake).place_order(_req())
    assert out.ok, out.message
    assert len(sent) == 2
    assert sent[0]["type_filling"] != sent[1]["type_filling"]
    # Other half (exec12a): the same 10030 wearing a "done"
    # comment is contradictory wording — unknown, no retry.
    fake = FakeMT5()
    sent = _script(
        fake, lambda r, n: _res(10030, order=0, deal=0,
                                price=0.0, volume=0.0,
                                comment="done"))
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok
    assert out.reason_code == "order.unknown_broker"
    assert len(sent) == 1


# ------------------------------------------------- 2. enum constants
@pytest.mark.parametrize("name,value", [
    ("ORDER_TYPE_BUY", 99), ("ORDER_TYPE_BUY", 0.0),
    ("TRADE_ACTION_DEAL", 2), ("ORDER_FILLING_IOC", 99),
    ("ORDER_FILLING_RETURN", 0), ("ORDER_TIME_GTC", 1),
    ("ORDER_TYPE_SELL", 0),
])
def test_corrupt_enum_constant_unavailable_pre_send(name, value):
    fake = FakeMT5()
    setattr(fake, name, value)
    sent = _script(fake, lambda r, n: _res())
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).place_order(_req())
    assert sent == []


def test_corrupt_unused_buy_constant_blocks_sell_pre_send():
    fake = FakeMT5()
    fake.ORDER_TYPE_BUY = 99
    sent = _script(fake, lambda r, n: _res(price=2000.0))
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).place_order(_req(
            direction=-1, stop_loss=2010.0, take_profit=1980.0))
    assert sent == []


@pytest.mark.parametrize("name,value,call", [
    ("POSITION_TYPE_BUY", 1, "positions"),
    ("ORDER_TYPE_BUY_LIMIT", 3, "pending_orders"),
    ("TRADE_ACTION_REMOVE", 9, "cancel"),
    ("TRADE_ACTION_SLTP", 7, "modify"),
    ("TRADE_ACTION_PENDING", 1, "pending_place"),
])
def test_corrupt_enum_other_paths(name, value, call):
    fake = FakeMT5()
    fake.positions_store = [_pos()]
    setattr(fake, name, value)
    sent = _script(fake, lambda r, n: _res())
    ex = MT5Executor(fake)
    with pytest.raises(MT5Unavailable):
        if call == "positions":
            ex.positions()
        elif call == "pending_orders":
            ex.pending_orders()
        elif call == "cancel":
            ex.cancel_pending(6001)
        elif call == "modify":
            ex.modify_sl(5001, 1995.0)
        else:
            ex.place_order(_req(order_kind="limit",
                                order_price=1995.0))
    assert sent == []


# ------------------------------------------- 3. isolated/worker hello
@pytest.mark.parametrize("deviation,magic,want", [
    ("30", "999", (20, 260101)),
    (True, True, (20, 260101)),
    (200000, 2 ** 63, (20, 260101)),
    (-5, -5, (20, 260101)),
    (20.5, 1.5, (20, 260101)),
    (None, {"x": 1}, (20, 260101)),
    (0, 0, (0, 0)),
    (50, 123, (50, 123)),
    (50.0, 123.0, (50, 123)),
])
def test_isolated_pair_single_sanitized_value(deviation, magic, want):
    from goldenswing.execution.mt5_isolated import isolated_pair

    _feed, executor = isolated_pair(deviation=deviation, magic=magic)
    assert (executor.deviation, executor.magic) == want
    # allow_live wiring (upstream hello): the pair defaults
    # demo-only in BOTH halves — proxy and worker kwargs.
    assert executor.allow_live is False
    assert executor.client._executor_kwargs == {
        "deviation": want[0], "magic": want[1],
        "allow_live": False}


@pytest.mark.parametrize("deviation,magic,want", [
    ("30", "999", (20, 260101)),
    (None, {"x": 1}, (20, 260101)),
    (True, 2 ** 63, (20, 260101)),
    (0, 0, (0, 0)),
    (50, 123, (50, 123)),
])
def test_worker_hello_junk_defaults_no_raise(deviation, magic, want):
    from goldenswing.execution.mt5_worker import _Worker

    worker = _Worker()
    out = worker.hello({
        "feed": {}, "mt5_module": "mt5_fakes:FakeMT5",
        "mt5_kwargs": {},
        "executor": {"deviation": deviation, "magic": magic}})
    assert out["executor_connect"][0] is True
    assert (worker.executor.deviation,
            worker.executor.magic) == want


# --------------------------------------- 4. isolated non-JSON types
class _WireClient:
    def __init__(self):
        self._executor_kwargs = {}
        self.calls = []

    def call(self, method, args=None, timeout=None, feed_cfg=None):
        json.dumps(args)  # the real wire: must not raise
        self.calls.append((method, args))
        return {"ok": True, "ticket": 7001, "price": 2000.3,
                "volume": 0.1, "message": "done", "retcode": 10009,
                "reason_code": "", "bid": None, "ask": None}


def test_isolated_place_order_converts_decimal_and_numpy():
    from goldenswing.execution.mt5_isolated import IsolatedMT5Executor

    client = _WireClient()
    ex = IsolatedMT5Executor(client=client)
    out = ex.place_order(_req(
        direction=np.int64(1), volume=Decimal("0.10"),
        stop_loss=Decimal(1990), take_profit=np.float64(2020.0),
        magic=np.int64(260101), targets=[Decimal(2020)],
        bar_index=np.int32(3)))
    assert out.ok, out.message
    wire = client.calls[0][1]["request"]
    assert wire["volume"] == 0.10 and wire["direction"] == 1
    assert wire["magic"] == 260101 and wire["targets"] == [2020.0]
    assert type(wire["stop_loss"]) is float


@pytest.mark.parametrize("kw", [
    {"alert_id": b"T1"}, {"volume": b"0.1"},
    {"volume": Decimal("NaN")}, {"symbol": b"XAUUSD"},
    {"targets": [b"2020"]}, {"magic": Decimal("1.5")},
])
def test_isolated_place_order_junk_named_refusal_no_raise(kw):
    from goldenswing.execution.mt5_isolated import IsolatedMT5Executor

    client = _WireClient()
    ex = IsolatedMT5Executor(client=client)
    out = ex.place_order(_req(**kw))
    assert not out.ok and out.reason_code
    assert client.calls == []


def test_isolated_place_order_none_request_refusal():
    from goldenswing.execution.mt5_isolated import IsolatedMT5Executor

    client = _WireClient()
    out = IsolatedMT5Executor(client=client).place_order(None)
    assert not out.ok and out.reason_code
    assert client.calls == []


# ------------------------------------------------- 5. symbol spec
def _spec_fake(**over):
    fake = FakeMT5()
    info = fake.symbol_info("XAUUSD")
    for key, value in over.items():
        setattr(info, key, value)
    fake.symbol_info = lambda s: info
    return fake


@pytest.mark.parametrize("over", [
    {"point": 0.001},                    # digits=2 wants 0.01
    {"digits": 3},                       # point=0.01 wants digits=2
    {"trade_tick_size": 0.0001},         # below point
    {"trade_tick_size": 0.015},          # not a point multiple
    {"trade_tick_size": 1e9},            # absurd tick grid
    {"point": 0.0100001},                # outside tolerance
])
def test_symbol_spec_incoherent_unavailable(over):
    with pytest.raises(MT5Unavailable):
        MT5Executor(_spec_fake(**over)).symbol_spec("XAUUSD")


def test_symbol_spec_tick_multiple_of_point_ok():
    spec = MT5Executor(
        _spec_fake(trade_tick_size=0.05)).symbol_spec("XAUUSD")
    assert spec.tick_size == 0.05 and spec.point == 0.01


def test_sl_constraints_incoherent_point_none():
    fake = _spec_fake(point=0.001, trade_stops_level=50,
                      trade_freeze_level=10)
    assert MT5Executor(fake).sl_constraints("XAUUSD") is None


def test_corrupt_spec_refused_pre_send():
    fake = _spec_fake(point=0.001)
    sent = _script(fake, lambda r, n: _res())
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok and sent == []


@pytest.mark.parametrize("field,value,fill", [
    ("point", "x", {"price": 2005.0}),
    ("volume_step", "x", {}),
    ("volume_min", None, {}),
    ("digits", 5, {"price": 2005.0}),
])
def test_fill_checks_not_skipped_on_corrupt_spec(field, value, fill):
    fake = FakeMT5()
    orig = fake.symbol_info
    state = {"sent": False}

    def info(symbol):
        out = orig(symbol)
        if state["sent"]:
            setattr(out, field, value)
        return out

    fake.symbol_info = info

    def fn(request, n):
        state["sent"] = True
        return _res(**fill)

    _script(fake, fn)
    out = MT5Executor(fake).place_order(_req(
        stop_loss=1900.0, take_profit=2200.0, entry_ref=2000.3))
    assert not out.ok
    assert out.reason_code == "order.unknown_broker"


# ------------------------------------------------- 6. symbol identity
def test_positions_filter_symbol_identity_verified():
    fake = FakeMT5()
    fake.positions_get = lambda symbol=None, ticket=None: [
        _pos(symbol="EURUSD")]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions("XAUUSD")


def test_pending_filter_symbol_identity_verified():
    fake = FakeMT5()
    fake.orders_get = lambda symbol=None, ticket=None: [
        _pend(symbol="EURUSD")]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders("XAUUSD")


def test_close_all_never_closes_other_symbol():
    fake = FakeMT5()
    fake.positions_get = lambda symbol=None, ticket=None: [
        _pos(symbol="EURUSD")]
    sent = _script(fake, lambda r, n: _res())
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).close_all("XAUUSD")
    assert sent == []


@pytest.mark.parametrize("symbol", ["XAU USD", "XAUUSD\n", "X" * 100,
                                    " XAUUSD", ""])
def test_close_symbol_shape_refused_pre_send(symbol):
    fake = FakeMT5()
    fake.positions_store = [_pos(symbol=symbol)]
    sent = _script(fake, lambda r, n: _res())
    out = MT5Executor(fake).close_position(5001)
    assert not out.ok and sent == []


# ------------------------------------------------- 7. degenerate tick
def _tick_fake(bid, ask, when):
    fake = FakeMT5()
    fake.symbol_info_tick = lambda s: NS(bid=bid, ask=ask, time=when)
    return fake


def test_absurd_relative_spread_no_tick():
    fake = _tick_fake(2000.0, 2100.0, int(time.time()))
    sent = _script(fake, lambda r, n: _res(price=2100.0))
    out = MT5Executor(fake).place_order(_req(
        stop_loss=1900.0, take_profit=2200.0, entry_ref=2100.0))
    assert not out.ok and out.reason_code == "order.no_tick"
    assert sent == []


@pytest.mark.parametrize("when", [
    int(time.time()) - 30 * 86400,
    int(time.time()) + 30 * 86400,
    1700000000,
])
def test_ancient_or_future_tick_no_tick(when):
    fake = _tick_fake(2000.0, 2000.3, when)
    sent = _script(fake, lambda r, n: _res())
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code == "order.no_tick"
    assert sent == []


def test_server_offset_tick_and_wide_legit_spread_place():
    # Server clock +3h is the normal MT5 shape; 0.5% spread is wide
    # but not degenerate.
    fake = _tick_fake(2000.0, 2010.0, int(time.time()) + 3 * 3600)
    sent = _script(fake, lambda r, n: _res(price=2010.0))
    out = MT5Executor(fake).place_order(_req(
        stop_loss=1900.0, take_profit=2200.0, entry_ref=2010.0))
    assert out.ok, out.message
    assert len(sent) == 1


def test_magic_zero_identity_refused_market_and_pending():
    for kw in ({}, {"order_kind": "limit", "order_price": 1995.0}):
        fake = FakeMT5()
        sent = _script(fake, lambda r, n: _res())
        out = MT5Executor(fake, magic=0).place_order(
            _req(magic=0, **kw))
        assert not out.ok and out.reason_code and sent == []


def test_magic_zero_request_substitutes_executor_magic():
    fake = FakeMT5()
    sent = _script(fake, lambda r, n: _res())
    out = MT5Executor(fake, magic=12345).place_order(_req(magic=0))
    assert out.ok, out.message
    assert sent[0]["magic"] == 12345


def test_magic_zero_executor_uses_request_magic():
    fake = FakeMT5()
    sent = _script(fake, lambda r, n: _res())
    out = MT5Executor(fake, magic=0).place_order(_req(magic=777))
    assert out.ok, out.message
    assert sent[0]["magic"] == 777
