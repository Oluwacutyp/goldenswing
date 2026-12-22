"""Exec3 slice A audit: MT5 broker payloads fail closed.

Probe-confirmed defects: post-rounding geometry never re-validated,
one shared DONE retcode set for every action, DONE with no fill
facts fabricating volume, close/modify trusting positions_get[0]
identity, modify silently removing TP on a corrupt existing TP,
string/bytes coercion + OverflowError crashes in the numeric
parsers, unknown pending types silently dropped, corrupt
position/pending/account/spec rows fabricated or blinding the book,
truthy-string booleans, corrupt sl_constraints licensing too-close
stops, tick time never checked, volume never checked against the
symbol spec, unbounded ticket/magic/deviation, closing_deal
coercions, raw broker raises, and a fake that accepted huge
deviation/order and crashed on a corrupt volume_step.

Every path: refusal / unknown-outcome / MT5Unavailable / None —
never a raise, never a fabricated fill, never a naked stop.
"""
import math
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor, MT5Unavailable

NAN = float("nan")
INF = float("inf")
HUGE = 10 ** 400


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
                "stop_loss": 1990.0, "take_profit": 2020.0,
                "entry_ref": 2000.15, "magic": 260101, "alert_id": "T1"}
    base.update(kw)
    return OrderRequest(**base)


def _res(retcode=10009, **kw):
    base = {"retcode": retcode, "order": 7001, "deal": 7001,
                "price": 2000.30, "volume": 0.10, "comment": "done"}
    base.update(kw)
    return NS(**base)


def _scripted(fake, res):
    """order_send returns res (or res(request)); records sends."""
    sent = []

    def send(request):
        sent.append(dict(request))
        return res(request) if callable(res) else res
    fake.order_send = send
    return sent


def _pos(**kw):
    base = {"ticket": 5001, "symbol": "XAUUSD", "type": 0, "volume": 0.10,
                "price_open": 2000.30, "sl": 1990.0, "tp": 2020.0,
                "magic": 260101, "comment": "GS_T1", "time": 1700000000}
    base.update(kw)
    return NS(**base)


def _pend(**kw):
    base = {"ticket": 6001, "symbol": "XAUUSD", "type": 2,
                "price_open": 1995.0, "volume_current": 0.10,
                "sl": 1985.0, "tp": 2020.0, "magic": 260101, "comment": "GS_T1"}
    base.update(kw)
    return NS(**base)


def _account(fake, **kw):
    base = {"balance": 10000.0, "equity": 10050.0, "margin_free": 9900.0,
                "currency": "USD", "login": 555001, "leverage": 500}
    base.update(kw)
    fake.account_info = lambda: NS(**base)
    return fake


def _spec_info(fake, **kw):
    base = {"trade_tick_value": 1.0, "trade_tick_size": 0.01,
                "volume_min": 0.01, "volume_max": 50.0, "volume_step": 0.01,
                "digits": 2, "point": 0.01, "filling_mode": 3,
                "trade_stops_level": 0, "trade_freeze_level": 0}
    base.update(kw)
    fake.symbol_info = lambda s: NS(**base)
    return fake


# ---------------------------------------------------------- sane anchors
def test_sane_market_pending_positions_close_account_spec():
    fake = FakeMT5()
    ex = MT5Executor(fake)
    out = ex.place_order(_req())
    assert out.ok and out.volume == pytest.approx(0.10)
    assert out.price == pytest.approx(2000.30)
    positions = ex.positions()
    assert len(positions) == 1 and positions[0].alert_id == "T1"
    assert positions[0].risk_money == pytest.approx(103.0)
    assert ex.close_position(positions[0].ticket).ok
    out = ex.place_order(_req(order_kind="limit", order_price=1995.0))
    assert out.ok and out.retcode == 10008
    pendings = ex.pending_orders()
    assert len(pendings) == 1 and pendings[0].kind == "limit"
    assert ex.cancel_pending(pendings[0].ticket).ok
    acct = ex.account_state()
    assert acct.balance == 10000.0 and acct.connected is True
    assert acct.leverage == 500.0 and acct.login == 123456
    spec = ex.symbol_spec("XAUUSD")
    assert spec.digits == 2 and spec.volume_max == 50.0


def test_sane_bid_str_and_ask_below_bid_no_tick():
    for tick in (NS(bid="2000", ask=2000.3, time=1700000000),
                 NS(bid=2000.3, ask=2000.0, time=1700000000)):
        fake = FakeMT5()
        fake.symbol_info_tick = lambda s, t=tick: t
        sent = _scripted(fake, _res())
        out = MT5Executor(fake).place_order(_req())
        assert not out.ok and out.reason_code == "order.no_tick"
        assert sent == []


def test_sane_filling_retry_ioc_fok_return_and_corrupt_mask():
    fake = FakeMT5()
    sent = []
    codes = iter([10030, 10030, 10009])

    def send(request):
        sent.append(dict(request))
        code = next(codes)
        # Honest invalid-fill answer: no order/deal/fill
        # facts and the terminal's own "invalid fill"
        # comment (exec12a: comment is a claim field, so
        # the _res default "done" beside 10030 is
        # contradictory wording = unknown, pinned in
        # test_order4b_lane_audit).
        return _res(code) if code == 10009 else _res(
            code, order=0, deal=0, price=0.0, volume=0.0,
            comment="invalid fill")
    fake.order_send = send
    assert MT5Executor(fake).place_order(_req()).ok
    assert [s["type_filling"] for s in sent] == [
        FakeMT5.ORDER_FILLING_IOC, FakeMT5.ORDER_FILLING_FOK,
        FakeMT5.ORDER_FILLING_RETURN]
    fake = FakeMT5()
    _spec_info(fake, filling_mode="junk")
    assert MT5Executor(fake)._filling_modes("XAUUSD") == [
        FakeMT5.ORDER_FILLING_RETURN]


def test_sane_missing_attrs_unavailable():
    ex = MT5Executor(NS())
    with pytest.raises(MT5Unavailable):
        ex.account_state()
    with pytest.raises(MT5Unavailable):
        ex.positions()
    with pytest.raises(MT5Unavailable):
        ex.pending_orders()
    with pytest.raises(MT5Unavailable):
        ex.symbol_spec("XAUUSD")


# ------------------------------------------- 1. post-rounding geometry
def test_rounded_sl_tp_crossing_entry_refused():
    for kw in ({"stop_loss": 2000.296},   # rounds to ask 2000.30
               {"take_profit": 2000.304}):  # rounds to ask
        fake = FakeMT5()                   # bid 2000.00 ask 2000.30
        sent = _scripted(fake, _res())
        out = MT5Executor(fake).place_order(_req(**kw))
        assert not out.ok, kw
        assert out.reason_code == "order.invalid_stops"
        assert sent == []


def test_rounded_sl_to_zero_refused_never_naked():
    fake = FakeMT5(digits=0, point=1.0)
    sent = _scripted(fake, _res(price=2000.0))
    out = MT5Executor(fake).place_order(
        _req(stop_loss=0.4, take_profit=2020.0))
    assert not out.ok and sent == []


def test_rounded_pending_price_wrong_sided_refused():
    fake = FakeMT5(tick_script=[(1999.70, 2000.00, 0)])
    sent = _scripted(fake, _res(10008, price=2000.0))
    out = MT5Executor(fake).place_order(_req(
        order_kind="limit", order_price=1999.999,
        stop_loss=1990.0))
    assert not out.ok
    assert out.reason_code == "order.wrong_sided_price"
    assert sent == []


def test_rounded_modify_sl_to_zero_refused():
    fake = FakeMT5(digits=0, point=1.0)
    fake.positions_store = [_pos(tp=0.0)]
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).modify_sl(5001, 0.4)
    assert not out.ok and sent == []


# ------------------------------------------------ 2. per-action retcodes
def test_market_placed_retcode_is_not_a_fill():
    fake = FakeMT5()
    sent = _scripted(fake, _res(10008))
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code == "order.unknown_broker"
    assert len(sent) == 1                  # never retried


@pytest.mark.parametrize("code", [10009, 10010])
def test_pending_done_retcode_is_filled_unknown(code):
    fake = FakeMT5()
    _scripted(fake, _res(code, price=1995.0))
    out = MT5Executor(fake).place_order(
        _req(order_kind="limit", order_price=1995.0))
    assert not out.ok and out.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("code", [10008, 10010])
def test_cancel_and_modify_only_done_is_ok(code):
    fake = FakeMT5()
    fake.orders_store = [_pend()]
    _scripted(fake, _res(code, price=0.0, volume=0.0))
    assert not MT5Executor(fake).cancel_pending(6001).ok
    fake = FakeMT5()
    fake.positions_store = [_pos()]
    _scripted(fake, _res(code, price=0.0, volume=0.0))
    assert not MT5Executor(fake).modify_sl(5001, 1995.0).ok


def test_close_placed_retcode_is_not_ok():
    fake = FakeMT5()
    fake.positions_store = [_pos()]
    _scripted(fake, _res(10008, price=2000.0))
    out = MT5Executor(fake).close_position(5001)
    assert not out.ok and out.reason_code == "order.unknown_broker"


# --------------------------------------------------- 3. DONE fill facts
@pytest.mark.parametrize("kw", [
    {"volume": 0.0}, {"volume": NAN}, {"volume": "0.1"},
    {"volume": HUGE}, {"volume": 5.0},     # > requested: no clamp
    {"price": 0.0}, {"price": NAN}, {"price": "2000.3"},
    {"price": HUGE}, {"price": -2000.3},
])
def test_done_without_sane_fill_facts_is_unknown(kw):
    fake = FakeMT5()
    _scripted(fake, _res(10009, **kw))
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code == "order.unknown_broker"


def test_partial_fill_facts_are_the_tracked_size():
    fake = FakeMT5()
    _scripted(fake, _res(10010, volume=0.04))
    out = MT5Executor(fake).place_order(_req())
    assert out.ok and out.volume == pytest.approx(0.04)


# --------------------------------------------------------- 4. identity
def test_close_wrong_row_identity_refused():
    fake = FakeMT5()
    fake.positions_get = lambda ticket=None, symbol=None: [
        _pos(ticket=9999, type=1, volume=0.05)]
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).close_position(5001)
    assert not out.ok and sent == []


def test_modify_wrong_row_identity_refused():
    fake = FakeMT5()
    fake.positions_get = lambda ticket=None, symbol=None: [
        _pos(ticket=9999)]
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).modify_sl(5001, 1995.0)
    assert not out.ok and sent == []


@pytest.mark.parametrize("symbol", [None, "", 123, b"XAUUSD"])
def test_close_corrupt_symbol_refused(symbol):
    fake = FakeMT5()
    fake.positions_store = [_pos(symbol=symbol)]
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).close_position(5001)
    assert not out.ok and sent == []


def _deal(**kw):
    base = {"entry": 1, "price": 2010.0, "profit": 50.0, "swap": 0.0,
                "commission": 0.0, "volume": 0.10, "reason": 5,
                "time": 1700000100, "position_id": 5001}
    base.update(kw)
    return NS(**base)


def test_closing_deal_position_mismatch_never_exit():
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: [_deal(position_id=9999)]
    assert MT5Executor(fake).closing_deal(5001) is None
    fake.history_deals_get = lambda *a, **k: [_deal()]
    deal = MT5Executor(fake).closing_deal(5001)
    assert deal["price"] == 2010.0 and deal["reason"] == "tp"


# ---------------------------------------------- 5. modify corrupt TP
@pytest.mark.parametrize("tp", [NAN, -5.0, INF, "2020", HUGE, True])
def test_modify_corrupt_existing_tp_refused_never_zero(tp):
    fake = FakeMT5()
    fake.positions_store = [_pos(tp=tp)]
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).modify_sl(5001, 1995.0)
    assert not out.ok and sent == []


def test_modify_absent_existing_tp_stays_zero():
    fake = FakeMT5()
    fake.positions_store = [_pos(tp=0.0)]
    sent = _scripted(fake, _res(price=0.0, volume=0.0))
    assert MT5Executor(fake).modify_sl(5001, 1995.0).ok
    assert sent[0]["tp"] == 0.0


# ------------------------------------------- 6. strict numeric parser
@pytest.mark.parametrize("kw", [{"balance": "10000"},
                                {"equity": b"10050"},
                                {"margin_free": HUGE},
                                {"balance": HUGE}])
def test_account_string_huge_numbers_unavailable(kw):
    fake = _account(FakeMT5(), **kw)
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()


@pytest.mark.parametrize("kw", [{"trade_tick_value": "1"},
                                {"volume_step": HUGE},
                                {"point": b"0.01"}])
def test_spec_string_huge_numbers_unavailable(kw):
    fake = _spec_info(FakeMT5(), **kw)
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


@pytest.mark.parametrize("sl", ["1990", HUGE, b"1990"])
def test_position_sl_string_huge_unavailable(sl):
    fake = FakeMT5()
    fake.positions_store = [_pos(sl=sl)]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()


# --------------------------------------------- 7. unknown pending type
@pytest.mark.parametrize("otype", [6, 99, 0, 1, -1])
def test_pending_unknown_type_loud_not_dropped(otype):
    fake = FakeMT5()
    fake.orders_store = [_pend(type=otype)]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()


# --------------------------------------- 8. positions/pending row shapes
@pytest.mark.parametrize("kw", [{"symbol": None}, {"symbol": ""},
                                {"symbol": 123},
                                {"magic": "260101"}, {"magic": -5},
                                {"magic": 2 ** 63}, {"magic": HUGE},
                                {"tp": "2020"}, {"volume": "0.1"}])
def test_position_corrupt_row_unavailable(kw):
    fake = FakeMT5()
    fake.positions_store = [_pos(**kw)]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()


def test_position_missing_symbol_attr_unavailable():
    row = _pos()
    del row.symbol
    fake = FakeMT5()
    fake.positions_store = [row]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()


def test_position_comment_bytes_identity_absent_row_kept():
    fake = FakeMT5()
    fake.positions_store = [_pos(comment=b"GS:T1", magic=0)]
    positions = MT5Executor(fake).positions()
    assert len(positions) == 1
    assert positions[0].alert_id == "" and positions[0].magic == 0


def test_duplicate_tickets_loud():
    fake = FakeMT5()
    fake.positions_store = [_pos(), _pos()]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()
    fake = FakeMT5()
    fake.orders_store = [_pend(), _pend()]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()


def test_foreign_unknown_symbol_risk_unknown_not_blind():
    fake = FakeMT5()
    fake.positions_store = [_pos(symbol="ZZZUNKNOWN", magic=777)]
    fake.symbol_info = lambda s: None
    positions = MT5Executor(fake).positions()
    assert len(positions) == 1
    assert math.isfinite(positions[0].risk_money)
    assert positions[0].risk_money > 0     # unknown, never zero


def test_risk_money_overflow_capped_finite():
    fake = FakeMT5()
    fake.positions_store = [_pos(volume=1e308)]
    positions = MT5Executor(fake).positions()
    assert math.isfinite(positions[0].risk_money)


@pytest.mark.parametrize("kw", [{"symbol": None}, {"magic": "1"},
                                {"magic": -5}, {"sl": NAN}])
def test_pending_corrupt_row_unavailable(kw):
    fake = FakeMT5()
    fake.orders_store = [_pend(**kw)]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()


# ------------------------------------------------------------- 9. account
@pytest.mark.parametrize("kw", [{"margin_free": NAN},
                                {"margin_free": "9900"},
                                {"currency": None},
                                {"currency": b"EUR"},
                                {"currency": ""}, {"currency": 123}])
def test_account_corrupt_margin_currency_unavailable(kw):
    fake = _account(FakeMT5(), **kw)
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()


@pytest.mark.parametrize("lev", [-500, "500", NAN, INF, HUGE, 0])
def test_account_corrupt_leverage_is_none_not_invented(lev):
    fake = _account(FakeMT5(), leverage=lev)
    assert MT5Executor(fake).account_state().leverage is None


@pytest.mark.parametrize("login", [-5, HUGE, "555001", 0, True])
def test_account_corrupt_login_is_none(login):
    fake = _account(FakeMT5(), login=login)
    assert MT5Executor(fake).account_state().login is None


def test_account_negative_balance_equity_finite_kept():
    fake = _account(FakeMT5(), balance=-100.0, equity=-250.0,
                    margin_free=-300.0)
    acct = MT5Executor(fake).account_state()
    assert acct.balance == -100.0 and acct.equity == -250.0
    assert acct.free_margin == -300.0


# --------------------------------------------------- 10. truthy booleans
def test_connected_string_false_is_not_connected():
    fake = FakeMT5()
    fake.terminal_info = lambda: NS(connected="False", build=1)
    assert MT5Executor(fake).account_state().connected is False
    assert MT5Executor(fake).ping()[0] is False
    ok, _ = MT5Executor(fake).connect()
    assert ok is False


def test_initialize_string_false_is_not_connected():
    fake = FakeMT5()
    fake.initialize = lambda **kw: "False"
    ok, _ = MT5Executor(fake).connect()
    assert ok is False


def test_symbol_select_string_false_sends_nothing():
    fake = FakeMT5()
    fake.symbol_select = lambda s, flag: "False"
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok
    assert out.reason_code == "order.symbol_unavailable"
    assert sent == []


# --------------------------------------------------------- 11. symbol spec
@pytest.mark.parametrize("digits", [2.5, NAN, -5, 999, "2", True])
def test_spec_corrupt_digits_unavailable(digits):
    fake = _spec_info(FakeMT5(), digits=digits)
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


@pytest.mark.parametrize("kw", [
    {"volume_min": 60.0},                 # min > max
    {"volume_step": 60.0},                # step > max
    {"trade_tick_value": 1e308, "trade_tick_size": 1e-308},  # ratio inf
])
def test_spec_incoherent_unavailable(kw):
    fake = _spec_info(FakeMT5(), **kw)
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


@pytest.mark.parametrize("symbol", [123, None, "", b"XAUUSD"])
def test_spec_symbol_must_be_string(symbol):
    with pytest.raises(MT5Unavailable):
        MT5Executor(FakeMT5()).symbol_spec(symbol)


# ----------------------------------------------------- 12. sl_constraints
@pytest.mark.parametrize("level", ["50", -50, HUGE, 1.5, NAN, True])
def test_sl_constraints_corrupt_level_none(level):
    fake = _spec_info(FakeMT5(), trade_stops_level=level)
    assert MT5Executor(fake).sl_constraints("XAUUSD") is None
    fake = _spec_info(FakeMT5(), trade_freeze_level=level)
    assert MT5Executor(fake).sl_constraints("XAUUSD") is None


def test_sl_constraints_sane():
    fake = _spec_info(FakeMT5(), trade_stops_level=50,
                      trade_freeze_level=10)
    out = MT5Executor(fake).sl_constraints("XAUUSD")
    assert out == {"stops_level_points": 50,
                   "freeze_level_points": 10, "point": 0.01}


# ------------------------------------------------------------ 13. tick time
@pytest.mark.parametrize("tick", [
    NS(bid=2000.0, ask=2000.3, time=0),
    NS(bid=2000.0, ask=2000.3, time=-5),
    NS(bid=2000.0, ask=2000.3, time="1700000000"),
    NS(bid=2000.0, ask=2000.3, time=1.5),
    NS(bid=2000.0, ask=2000.3, time=None),
    NS(bid=2000.0, ask=2000.3),            # missing
])
def test_tick_corrupt_time_no_tick(tick):
    fake = FakeMT5()
    fake.symbol_info_tick = lambda s: tick
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code == "order.no_tick"
    assert sent == []


# ------------------------------------------------- 14. volume vs spec
@pytest.mark.parametrize("volume", [100.0, 0.015, 0.001])
def test_volume_outside_spec_refused_pre_send(volume):
    fake = FakeMT5()
    sent = _scripted(fake, _res(volume=volume))
    out = MT5Executor(fake).place_order(_req(volume=volume))
    assert not out.ok
    assert out.reason_code == "order.invalid_volume"
    assert sent == []


def test_pending_volume_outside_spec_refused_pre_send():
    fake = FakeMT5()
    sent = _scripted(fake, _res(10008))
    out = MT5Executor(fake).place_order(_req(
        order_kind="limit", order_price=1995.0, volume=100.0))
    assert not out.ok
    assert out.reason_code == "order.invalid_volume"
    assert sent == []


# ------------------------------------------------------ 15. bounds
@pytest.mark.parametrize("ticket", [HUGE, 2 ** 63])
def test_cancel_huge_ticket_refused(ticket):
    fake = FakeMT5()
    sent = _scripted(fake, _res())
    out = MT5Executor(fake).cancel_pending(ticket)
    assert not out.ok and sent == []
    assert not MT5Executor(fake).modify_sl(ticket, 1995.0).ok
    assert not MT5Executor(fake).close_position(ticket).ok


def test_result_huge_order_ticket_unknown():
    fake = FakeMT5()
    # Even with a sane deal id beside it: a corrupt order ticket
    # is a corrupt payload, not a fallback invitation.
    _scripted(fake, _res(order=HUGE, deal=7001))
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code == "order.unknown_broker"


def test_ctor_deviation_magic_bounded():
    assert MT5Executor(FakeMT5(), deviation=HUGE).deviation == 20
    assert MT5Executor(FakeMT5(), deviation=100001).deviation == 20
    assert MT5Executor(FakeMT5(), magic=HUGE).magic == 260101
    assert MT5Executor(FakeMT5(), magic=-5).magic == 260101


@pytest.mark.parametrize("magic", [-5, HUGE, "260101", 2 ** 63])
def test_close_corrupt_magic_refused_never_substituted(magic):
    fake = FakeMT5()
    fake.positions_store = [_pos(magic=magic)]
    sent = _scripted(fake, _res(price=2000.0))
    out = MT5Executor(fake).close_position(5001)
    assert not out.ok and sent == []


def test_close_magic_zero_sent_verbatim():
    fake = FakeMT5()
    fake.positions_store = [_pos(magic=0)]
    sent = _scripted(fake, _res(price=2000.0))
    assert MT5Executor(fake).close_position(5001).ok
    assert sent[0]["magic"] == 0


# ------------------------------------------------------- 16. closing_deal
@pytest.mark.parametrize("entry", ["1", 1.9, True, NAN, 1.0])
def test_closing_deal_corrupt_entry_skipped(entry):
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: [_deal(entry=entry)]
    assert MT5Executor(fake).closing_deal(5001) is None


@pytest.mark.parametrize("kw", [{"profit": "50"}, {"profit": HUGE},
                                {"time": "1700000100"},
                                {"position_id": 5001.9},
                                {"price": "2010"}, {"volume": NAN}])
def test_closing_deal_corrupt_fields_skipped(kw):
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: [_deal(**kw)]
    assert MT5Executor(fake).closing_deal(5001) is None


@pytest.mark.parametrize("reason", ["5", 5.0, True, NAN])
def test_closing_deal_corrupt_reason_is_other(reason):
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: [_deal(reason=reason)]
    deal = MT5Executor(fake).closing_deal(5001)
    assert deal is not None and deal["reason"] == "other"


def test_closing_deal_junk_container_none():
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: 42
    assert MT5Executor(fake).closing_deal(5001) is None


# ---------------------------------------------------------- 17. raw raises
def _boom(*a, **k):
    raise RuntimeError("boom")


def test_broker_reads_raising_unavailable():
    fake = FakeMT5()
    fake.account_info = _boom
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()
    fake = FakeMT5()
    fake.terminal_info = _boom
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()
    fake = FakeMT5()
    fake.symbol_info = _boom
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")
    fake = FakeMT5()
    fake.positions_get = _boom
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()
    fake = FakeMT5()
    fake.orders_get = _boom
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()


@pytest.mark.parametrize("raw", [42, "junk", {"ticket": 1}])
def test_positions_junk_container_unavailable(raw):
    fake = FakeMT5()
    fake.positions_get = lambda symbol=None, ticket=None: raw
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()
    fake = FakeMT5()
    fake.orders_get = lambda symbol=None, ticket=None: raw
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()


def test_close_modify_generator_rows_refused():
    fake = FakeMT5()
    fake.positions_get = lambda ticket=None, symbol=None: (
        p for p in [_pos()])
    sent = _scripted(fake, _res())
    assert not MT5Executor(fake).close_position(5001).ok
    assert not MT5Executor(fake).modify_sl(5001, 1995.0).ok
    assert sent == []


def test_send_none_last_error_raising_is_unknown():
    fake = FakeMT5()
    fake.order_send = lambda req: None
    fake.last_error = _boom
    out = MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code == "order.unknown_broker"
    out = MT5Executor(fake).place_order(
        _req(order_kind="limit", order_price=1995.0))
    assert not out.ok and out.reason_code == "order.unknown_broker"
    out = MT5Executor(fake).cancel_pending(6001)
    assert not out.ok and out.reason_code == "order.unknown_broker"


# ------------------------------------------------------- 18. fake strictness
def _deal_req(**kw):
    base = {"action": FakeMT5.TRADE_ACTION_DEAL, "symbol": "XAUUSD",
                "volume": 0.10, "type": FakeMT5.ORDER_TYPE_BUY,
                "price": 2000.30, "sl": 1990.0, "tp": 2020.0, "deviation": 20,
                "magic": 260101, "comment": "GS_T1",
                "type_time": FakeMT5.ORDER_TIME_GTC,
                "type_filling": FakeMT5.ORDER_FILLING_IOC}
    base.update(kw)
    return base


@pytest.mark.parametrize("deviation", [HUGE, 100001, 2 ** 63])
def test_fake_huge_deviation_invalid(deviation):
    fake = FakeMT5()
    assert fake.order_send(_deal_req(deviation=deviation)) is None
    assert fake.last_error() == (-2, 'Invalid "deviation" argument')


def test_fake_huge_order_position_magic_invalid():
    fake = FakeMT5()
    assert fake.order_send({
        "action": FakeMT5.TRADE_ACTION_REMOVE, "order": HUGE}) is None
    assert fake.last_error() == (-2, 'Invalid "order" argument')
    assert fake.order_send(_deal_req(magic=2 ** 63)) is None
    assert fake.last_error() == (-2, 'Invalid "magic" argument')
    req = {"action": FakeMT5.TRADE_ACTION_SLTP, "position": HUGE,
               "symbol": "XAUUSD", "sl": 1995.0, "tp": 2020.0}
    assert fake.order_send(req) is None
    assert fake.last_error() == (-2, 'Invalid "position" argument')


@pytest.mark.parametrize("step", [0.0, NAN, "0.01", HUGE, -0.01])
def test_fake_corrupt_volume_step_invalid_not_crash(step):
    fake = FakeMT5()
    info = fake.symbol_info("XAUUSD")
    info.volume_step = step
    fake.symbol_info = lambda s: info
    assert fake.order_send(_deal_req()) is None
    assert fake.last_error() == (-2, 'Invalid "volume" argument')
