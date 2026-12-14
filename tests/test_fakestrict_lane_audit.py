"""Fake-MT5 strictness audit: the fake enforces real terminal rules.

Live lesson 2026-12-13: an invalid order comment (spaces/plus, >31
chars) reached the real terminal because FakeMT5 accepted anything;
order_send returned None with last_error (-2, 'Invalid "comment"
argument') and every such order died as order.unknown_broker.
The fake must refuse what the terminal refuses, the same way:
None + last_error (-2, 'Invalid "<arg>" argument').
"""
import time
from types import SimpleNamespace

import pytest
from mt5_fakes import FakeMT5


def _deal(**kw):
    req = {
        "action": FakeMT5.TRADE_ACTION_DEAL,
        "symbol": "XAUUSD",
        "volume": 0.10,
        "type": FakeMT5.ORDER_TYPE_BUY,
        "price": 2000.30,
        "sl": 1990.00,
        "tp": 2030.00,
        "deviation": 20,
        "magic": 260101,
        "comment": "GS_T1",
        "type_time": FakeMT5.ORDER_TIME_GTC,
        "type_filling": FakeMT5.ORDER_FILLING_IOC,
    }
    req.update(kw)
    return req


def _pending(**kw):
    req = _deal(action=FakeMT5.TRADE_ACTION_PENDING,
                type=FakeMT5.ORDER_TYPE_BUY_LIMIT, price=1995.00,
                type_filling=FakeMT5.ORDER_FILLING_RETURN)
    req.pop("deviation")
    req.update(kw)
    return req


def _assert_invalid(fake, req, arg):
    assert fake.order_send(req) is None
    assert fake.last_error() == (-2, f'Invalid "{arg}" argument')


def test_valid_deal_and_pending_still_accepted():
    fake = FakeMT5()
    res = fake.order_send(_deal())
    assert res is not None and res.retcode == 10009
    assert fake.last_error() == (0, "ok")
    res = fake.order_send(_pending())
    assert res is not None and res.retcode == 10008


@pytest.mark.parametrize("comment", [
    "MT5-qm_m5_hier-2026-12-13 23:25:00+00:00",  # live root cause
    "has space", "plus+sign", "dot.name", "slash/name",
    "x" * 25, 123, None, "emoji-\U0001f7e2",
    "GS:MT5-bpr_hier_m1-2026-12-14-1",  # 2026-12-14 live root
])
def test_invalid_comment_refused_like_terminal(comment):
    _assert_invalid(FakeMT5(), _deal(comment=comment), "comment")


def test_comment_at_limit_accepted():
    fake = FakeMT5()
    assert fake.order_send(_deal(comment="A" * 24)) is not None


@pytest.mark.parametrize("filling", [
    FakeMT5.ORDER_FILLING_FOK, FakeMT5.ORDER_FILLING_IOC, 3, -1, "IOC",
])
def test_pending_filling_must_be_return(filling):
    _assert_invalid(FakeMT5(), _pending(type_filling=filling),
                    "type_filling")


def test_pending_without_filling_refused():
    req = _pending()
    del req["type_filling"]
    _assert_invalid(FakeMT5(), req, "type_filling")


@pytest.mark.parametrize("filling", [3, -1, 1.5, "FOK", True, None])
def test_deal_filling_must_be_known_enum(filling):
    _assert_invalid(FakeMT5(), _deal(type_filling=filling),
                    "type_filling")


@pytest.mark.parametrize("volume", [
    0, -0.01, 0.001, 0.015, 50.01, float("nan"), float("inf"),
    "0.10", None, True,
])
def test_volume_min_max_step_enforced(volume):
    _assert_invalid(FakeMT5(), _deal(volume=volume), "volume")


@pytest.mark.parametrize("field,value", [
    ("price", 2000.305), ("price", 0), ("price", -1),
    ("price", float("nan")), ("price", "2000.30"),
    ("sl", 1990.005), ("sl", -5), ("tp", 2030.001),
    ("sl", float("inf")),
])
def test_price_digits_enforced(field, value):
    _assert_invalid(FakeMT5(), _deal(**{field: value}), field)


def test_stops_level_distance_enforced():
    fake = FakeMT5(stops_level_points=100)  # 100 * 0.01 = 1.00
    _assert_invalid(fake, _deal(sl=1999.80), "sl")
    _assert_invalid(fake, _deal(tp=2000.80), "tp")
    assert fake.order_send(_deal(sl=1999.30, tp=2001.30)) is not None


@pytest.mark.parametrize("deviation", [-1, 1.5, "20", float("nan"), True])
def test_deviation_must_be_nonnegative_int(deviation):
    _assert_invalid(FakeMT5(), _deal(deviation=deviation), "deviation")


@pytest.mark.parametrize("magic", [-1, 1.5, "260101", float("nan"), True,
                                   2 ** 64])
def test_magic_must_be_uint(magic):
    _assert_invalid(FakeMT5(), _deal(magic=magic), "magic")


@pytest.mark.parametrize("symbol", ["NOPE", "", None, 123])
def test_symbol_must_exist(symbol):
    _assert_invalid(FakeMT5(), _deal(symbol=symbol), "symbol")


@pytest.mark.parametrize("action", [0, 2, 3, 4, 99, "DEAL", None, True])
def test_action_enum_enforced(action):
    _assert_invalid(FakeMT5(), _deal(action=action), "action")


@pytest.mark.parametrize("otype", [2, 3, 4, 5, 6, -1, "BUY", None])
def test_deal_type_must_be_buy_or_sell(otype):
    _assert_invalid(FakeMT5(), _deal(type=otype), "type")


@pytest.mark.parametrize("otype", [0, 1, 6, -1, "BUY_LIMIT", None])
def test_pending_type_must_be_pending_enum(otype):
    _assert_invalid(FakeMT5(), _pending(type=otype), "type")


@pytest.mark.parametrize("type_time,expiration", [
    (99, None), (-1, None), ("GTC", None),
    (FakeMT5.ORDER_TIME_SPECIFIED, None),
    (FakeMT5.ORDER_TIME_SPECIFIED, 0),
    (FakeMT5.ORDER_TIME_SPECIFIED, int(time.time()) - 3600),
    (FakeMT5.ORDER_TIME_GTC, int(time.time()) + 3600),
])
def test_expiration_validity(type_time, expiration):
    req = _pending(type_time=type_time)
    if expiration is not None:
        req["expiration"] = expiration
    _assert_invalid(FakeMT5(), req, "expiration"
                    if type_time in (0, 2) else "type_time")


def test_specified_future_expiration_accepted():
    fake = FakeMT5()
    req = _pending(type_time=FakeMT5.ORDER_TIME_SPECIFIED,
                   expiration=int(time.time()) + 3600)
    assert fake.order_send(req) is not None


def test_unknown_request_key_refused():
    _assert_invalid(FakeMT5(), _deal(bogus_key=1), "bogus_key")


def test_non_dict_request_refused():
    fake = FakeMT5()
    assert fake.order_send("not-a-dict") is None
    assert fake.last_error() == (-2, 'Invalid "request" argument')


def _seed_position(fake):
    fake.positions_store.append(SimpleNamespace(
        ticket=777, symbol="XAUUSD", type=FakeMT5.POSITION_TYPE_BUY,
        volume=0.10, price_open=2000.30, sl=1990.0, tp=2030.0,
        magic=260101, comment="GS_T1", time=0))


def test_modify_sltp_validated():
    fake = FakeMT5(stops_level_points=100)
    _seed_position(fake)
    ok = {"action": FakeMT5.TRADE_ACTION_SLTP, "position": 777,
          "symbol": "XAUUSD", "sl": 1995.00, "tp": 2030.00}
    assert fake.order_send(ok) is not None
    _assert_invalid(fake, dict(ok, sl=1995.005), "sl")
    _assert_invalid(fake, dict(ok, position="777"), "position")
    _assert_invalid(fake, dict(ok, symbol="NOPE"), "symbol")
    _assert_invalid(fake, dict(ok, comment="bad comment"), "comment")


def test_close_deal_validated():
    fake = FakeMT5()
    _seed_position(fake)
    ok = _deal(type=FakeMT5.ORDER_TYPE_SELL, price=2000.00,
               position=777)
    ok.pop("sl"); ok.pop("tp")
    assert fake.order_send(ok) is not None
    fake2 = FakeMT5()
    _seed_position(fake2)
    _assert_invalid(fake2, dict(ok, volume=0.015), "volume")
    _assert_invalid(fake2, dict(ok, position=-1), "position")


def test_remove_validated():
    fake = FakeMT5()
    assert fake.order_send(_pending()) is not None
    ticket = fake.orders_store[0].ticket
    _assert_invalid(fake, {"action": FakeMT5.TRADE_ACTION_REMOVE,
                           "order": "x"}, "order")
    res = fake.order_send({"action": FakeMT5.TRADE_ACTION_REMOVE,
                           "order": ticket})
    assert res is not None and res.retcode == 10009


def test_order_check_mirrors_send_validation():
    fake = FakeMT5()
    bad = fake.order_check(_deal(comment="bad comment"))
    assert bad is None
    assert fake.last_error() == (-2, 'Invalid "comment" argument')
    good = fake.order_check(_deal())
    assert good is not None and good.retcode == 0
    assert fake.positions_store == []  # check never executes


def test_last_error_clears_after_success():
    fake = FakeMT5()
    _assert_invalid(fake, _deal(comment="bad comment"), "comment")
    assert fake.order_send(_deal()) is not None
    assert fake.last_error() == (0, "ok")


def test_real_terminal_constants():
    # Real ENUM_TRADE_REQUEST_ACTIONS values.
    assert FakeMT5.TRADE_ACTION_DEAL == 1
    assert FakeMT5.TRADE_ACTION_PENDING == 5
    assert FakeMT5.TRADE_ACTION_SLTP == 6
    assert FakeMT5.TRADE_ACTION_MODIFY == 7
    assert FakeMT5.TRADE_ACTION_REMOVE == 8
