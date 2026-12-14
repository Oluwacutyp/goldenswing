"""Orderpath lane audit: degenerate placement/retry/retcode paths.

Probe-confirmed on base c820d7b: corrupt retcode/ticket/price
raised int()/float() into the caller AFTER the send, bool
direction/volume/stop passed validation, NaN close volume and
junk position type (read as SHORT) reached the broker, partial
fill with no volume fell back to requested lots (phantom size),
ladder splits minted negative/NaN lots, corrupt account/spec
reads entered sizing.  Every path is total now: refusal or
unknown-outcome, never a raise, never a fabricated fill.
"""
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest, validate_order_request
from goldenswing.execution.mt5 import (
    MT5Executor,
    MT5Unavailable,
    broker_reason_code,
    build_ladder,
    select_order_type,
)

REQ = OrderRequest(symbol="XAUUSD", direction=1, volume=0.1,
                   stop_loss=1990.0, take_profit=2020.0)
NAN = float("nan")
INF = float("inf")


def _ex(res):
    f = FakeMT5()
    f.order_send = lambda req: res
    return MT5Executor(f)


def test_broker_reason_code_total():
    for junk in ("abc", NAN, INF, True, 10009.9, "10030", None):
        assert broker_reason_code(junk) == "order.unknown_broker"
    assert broker_reason_code(10030) == "order.invalid_fill"
    assert broker_reason_code(99999) == "order.broker_rejected"


def test_validate_refuses_bool_and_junk_magic():
    for kw in ({"direction": True}, {"volume": True},
               {"stop_loss": True}, {"take_profit": True},
               {"magic": NAN}, {"magic": -1}, {"symbol": ""},
               {"symbol": None}):
        base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.1,
                    "stop_loss": 1990.0}
        base.update(kw)
        assert validate_order_request(OrderRequest(**base)) is not None
    assert validate_order_request(REQ) is None


def test_corrupt_send_result_is_unknown_never_raise():
    for res in (NS(retcode="10009", order=1, price=2000.0,
                   volume=0.1, comment=""),
                NS(retcode=NAN, order=1, price=2000.0,
                   volume=0.1, comment=""),
                NS(retcode=True, order=1, price=2000.0,
                   volume=0.1, comment=""),
                NS(retcode=10009, order="abc", deal=0,
                   price=2000.0, volume=0.1, comment="")):
        out = _ex(res).place_order(REQ)
        assert not out.ok
        assert out.reason_code == "order.unknown_broker"


def test_done_junk_price_volume_capped_not_raised():
    # exec3: DONE with junk price / over-requested volume is an
    # unknown outcome, never a fabricated fill at requested lots.
    out = _ex(NS(retcode=10009, order=1, price="abc",
                 volume=5.0, comment="")).place_order(REQ)
    assert not out.ok and out.reason_code == "order.unknown_broker"
    out = _ex(NS(retcode=10006, order=0, price="abc",
                 volume=0.0, comment="no")).place_order(REQ)
    assert not out.ok and out.price == 0.0


def test_partial_without_volume_is_unknown_not_phantom():
    out = _ex(NS(retcode=10010, order=1, price=2000.0,
                 volume=0.0, comment="")).place_order(REQ)
    assert not out.ok
    assert out.reason_code == "order.unknown_broker"
    out = _ex(NS(retcode=10010, order=1, price=2000.0,
                 volume=0.04, comment="")).place_order(REQ)
    assert out.ok and out.volume == 0.04


def test_filling_retry_only_exact_invalid_fill():
    sends = []
    f = FakeMT5()

    def send(req):
        sends.append(req)
        return NS(retcode=10030 if len(sends) == 1 else 10009,
                  order=7, price=2000.0, volume=0.1, comment="")
    f.order_send = send
    assert MT5Executor(f).place_order(REQ).ok
    assert len(sends) == 2
    # Corrupt retcode never retries (outcome unknown).
    sends.clear()
    f.order_send = lambda req: (sends.append(req),
                                NS(retcode=NAN, order=0,
                                   price=0.0, volume=0.0,
                                   comment=""))[1]
    assert not MT5Executor(f).place_order(REQ).ok
    assert len(sends) == 1


def test_select_tick_raising_is_refusal():
    f = FakeMT5()
    f.symbol_select = lambda s, fl: (_ for _ in ()).throw(
        RuntimeError("boom"))
    out = MT5Executor(f).place_order(REQ)
    assert not out.ok
    assert out.reason_code == "order.symbol_unavailable"
    f = FakeMT5()
    f.symbol_info_tick = lambda s: (_ for _ in ()).throw(
        RuntimeError("boom"))
    out = MT5Executor(f).place_order(REQ)
    assert not out.ok and out.reason_code == "order.no_tick"


def test_filling_modes_and_config_degenerate():
    f = FakeMT5()
    f.symbol_info = lambda s: NS(filling_mode=NAN)
    assert MT5Executor(f)._filling_modes("XAUUSD") == [2]
    f.symbol_info = lambda s: (_ for _ in ()).throw(RuntimeError())
    assert MT5Executor(f)._filling_modes("XAUUSD") == [2]
    assert MT5Executor(FakeMT5(), deviation=-50).deviation == 20
    assert MT5Executor(FakeMT5(), deviation=NAN).deviation == 20
    assert MT5Executor(FakeMT5(), magic=NAN).magic == 260101


def test_ticket_paths_total():
    ex = MT5Executor(FakeMT5())
    for junk in (NAN, "abc", None, True, -5, 0):
        assert not ex.cancel_pending(junk).ok
        assert not ex.modify_sl(junk, 1990.0).ok
        assert not ex.close_position(junk).ok


def _pos(**kw):
    base = {"ticket": 1, "symbol": "XAUUSD", "type": 0,
            "volume": 0.1, "price_open": 2000.0, "sl": 1990.0,
            "tp": 0, "magic": 260101, "comment": "", "time": 0}
    base.update(kw)
    return NS(**base)


def test_close_corrupt_position_refused_nothing_sent():
    for pos in (_pos(volume=NAN), _pos(volume=0.0),
                _pos(volume=-1.0), _pos(type=7), _pos(type=NAN)):
        f = FakeMT5()
        f.positions_store = [pos]
        sent = []
        f.order_send = lambda req, sent=sent: sent.append(req)
        out = MT5Executor(f).close_position(1)
        assert not out.ok and sent == []
        with pytest.raises(MT5Unavailable):
            MT5Executor(f).positions()


def test_pending_orders_corrupt_row_loud():
    f = FakeMT5()
    f.orders_store = [NS(ticket=1, symbol="XAUUSD", type=NAN,
                         price_open=1990.0, volume_current=0.1,
                         sl=1980.0, tp=0, magic=1, comment="")]
    with pytest.raises(MT5Unavailable):
        MT5Executor(f).pending_orders()
    f.orders_store = [NS(ticket=1, symbol="XAUUSD", type=2,
                         price_open=NAN, volume_current=INF,
                         sl=NAN, tp=0, magic=1, comment="")]
    with pytest.raises(MT5Unavailable):
        MT5Executor(f).pending_orders()


def test_select_and_ladder_degenerate():
    assert select_order_type(
        direction=1, price=2000.0, entry_ref=1995.0,
        zone="junk")[0] == "invalid"
    assert select_order_type(
        direction=True, price=2000.0, entry_ref=1995.0)[0] == "invalid"
    # inf ATR is absent tolerance, not an infinite at-level band
    kind, _, _ = select_order_type(
        direction=1, price=2100.0, entry_ref=1995.0, atr=INF)
    assert kind == "limit"
    assert select_order_type(
        direction=1, price=1995.0, entry_ref=1995.0, atr=10,
        urgency="low", profile="junk")[0] == "market"
    zone = {"bottom": 1980.0, "top": 2000.0}
    assert build_ladder(direction=0, entry_ref=1995.0,
                        zone=zone, lots=0.3) == []
    assert build_ladder(direction=1, entry_ref=1995.0, zone=zone,
                        lots=0.3, split=(NAN, 0.3, 0.2)) == []
    assert build_ladder(direction=1, entry_ref=1995.0, zone=zone,
                        lots=0.3, split=(1.5, -0.5, 0.2)) == []
    assert build_ladder(direction=1, entry_ref=1995.0, zone=zone,
                        lots=0.3, rungs=2.5) == []
    ladder = build_ladder(direction=1, entry_ref=1995.0, zone=zone,
                          lots=0.3, rungs=10 ** 7)
    assert 2 <= len(ladder) <= 20
    assert all(lots > 0 for _, lots in ladder)


def test_account_and_spec_corrupt_loud():
    f = FakeMT5()
    f.account_info = lambda: NS(balance=NAN, equity=INF,
                                margin_free=0, currency="USD",
                                login=1, leverage=500)
    with pytest.raises(MT5Unavailable):
        MT5Executor(f).account_state()
    f = FakeMT5()
    f.symbol_info = lambda s: NS(
        trade_tick_value=NAN, trade_tick_size=0, volume_min=0.01,
        volume_max=50, volume_step=0.01, digits=2, point=0.01,
        filling_mode=3)
    with pytest.raises(MT5Unavailable):
        MT5Executor(f).symbol_spec("XAUUSD")
    # A genuinely empty account is real, not corrupt.
    f = FakeMT5()
    f.account_info = lambda: NS(balance=0.0, equity=0.0,
                                margin_free=0.0, currency="USD",
                                login=1, leverage=500)
    assert MT5Executor(f).account_state().balance == 0.0
