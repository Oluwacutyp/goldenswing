"""Execution deep audit: simulated broker failures, failing-first.

Defects pinned (main f3fd50c): the MT5 order path failed OPEN on
non-finite / degenerate inputs — NaN/zero/negative volume, NaN or
zero (absent) stop-loss, NaN/inf take-profit, NaN or crossed tick,
pending orders placed with no tick to verify the side against,
modify_sl removing/inverting the stop, NaN close volume, an
order_send exception or malformed result crashing the caller
(outcome unknown, must never raise into a retry), DONE with no
ticket tracked as a phantom, cancel failures with no reason code,
and closing_deal reporting only the last partial leg's profit.
"""
import math
from types import SimpleNamespace

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor, build_ladder, select_order_type
from goldenswing.execution.paper import PaperExecutor

NAN = math.nan
INF = math.inf


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 1990.0, "entry_ref": 2000.0,
            "take_profit": 2020.0, "alert_id": "t1"}
    base.update(kw)
    return OrderRequest(**base)


def _pos(fake, ticket=42, type_=0):
    fake.positions_store.append(SimpleNamespace(
        ticket=ticket, symbol="XAUUSD", type=type_, volume=0.10,
        price_open=2000.0, sl=1990.0 if type_ == 0 else 2010.0,
        tp=2020.0 if type_ == 0 else 1980.0, magic=260101,
        comment="GS:t1", time=0))


@pytest.mark.parametrize("kw", [
    {"volume": NAN}, {"volume": 0.0}, {"volume": -0.10},
    {"volume": INF}, {"direction": 0}, {"direction": 2},
    {"stop_loss": NAN}, {"stop_loss": 0.0}, {"stop_loss": -1990.0},
    {"take_profit": NAN}, {"take_profit": INF},
    {"take_profit": -2020.0},
])
def test_market_degenerate_request_refused_pre_send(kw):
    fake = FakeMT5()
    res = MT5Executor(mt5_module=fake).place_order(_req(**kw))
    assert not res.ok and res.reason_code, res
    assert fake.sent == []


@pytest.mark.parametrize("bid,ask", [(NAN, NAN), (2010.0, 2000.0),
                                     (0.0, 0.0), (INF, INF)])
def test_market_bad_tick_refused_pre_send(bid, ask):
    fake = FakeMT5(tick_script=[(bid, ask, 0)] * 3)
    res = MT5Executor(mt5_module=fake).place_order(_req())
    assert not res.ok and res.reason_code, res
    assert fake.sent == []


def test_pending_no_tick_refused_not_sent_blind():
    fake = FakeMT5()
    fake.symbol_info_tick = lambda s: None
    res = MT5Executor(mt5_module=fake).place_order(_req(
        order_kind="limit", order_price=2010.0, stop_loss=2000.0,
        take_profit=2030.0))  # BUY_LIMIT above market: wrong-sided
    assert not res.ok and res.reason_code == "order.no_tick", res
    assert fake.sent == []


@pytest.mark.parametrize("kw", [
    {"order_price": NAN}, {"order_price": INF},
    {"volume": NAN}, {"stop_loss": NAN},
])
def test_pending_degenerate_refused_pre_send(kw):
    fake = FakeMT5()
    base = {"order_kind": "limit", "order_price": 1995.0}
    base.update(kw)
    res = MT5Executor(mt5_module=fake).place_order(_req(**base))
    assert not res.ok and res.reason_code, res
    assert fake.sent == []


@pytest.mark.parametrize("sl,tp", [(NAN, None), (0.0, None),
                                   (-1995.0, None), (INF, None),
                                   (1995.0, NAN), (1995.0, 1900.0)])
def test_modify_sl_degenerate_refused_stop_kept(sl, tp):
    fake = FakeMT5()
    _pos(fake)
    res = MT5Executor(mt5_module=fake).modify_sl(42, sl, tp)
    assert not res.ok and res.reason_code, res
    assert fake.sent == []
    assert fake.positions_store[0].sl == 1990.0


def test_modify_sl_profit_lock_still_allowed():
    # Trailing a long stop above entry is legitimate protection.
    fake = FakeMT5(tick_script=[(2010.0, 2010.30, 0)])
    _pos(fake)
    res = MT5Executor(mt5_module=fake).modify_sl(42, 2005.0)
    assert res.ok, res


@pytest.mark.parametrize("vol", [NAN, INF, 0.0, -0.05])
def test_close_degenerate_volume_refused(vol):
    fake = FakeMT5()
    _pos(fake)
    res = MT5Executor(mt5_module=fake).close_position(42, volume=vol)
    assert not res.ok and res.reason_code, res
    assert fake.sent == []


class _Boom(FakeMT5):
    def order_send(self, request):
        raise ConnectionError("terminal gone")


def test_order_send_exception_is_unknown_outcome_not_raise():
    res = MT5Executor(mt5_module=_Boom()).place_order(_req())
    assert not res.ok
    assert res.reason_code == "order.unknown_broker", res


class _NoRetcode(FakeMT5):
    def order_send(self, request):
        return SimpleNamespace(comment="malformed")


def test_malformed_result_is_unknown_outcome_not_raise():
    res = MT5Executor(mt5_module=_NoRetcode()).place_order(_req())
    assert not res.ok
    assert res.reason_code == "order.unknown_broker", res


class _NoTicket(FakeMT5):
    def order_send(self, request):
        return SimpleNamespace(retcode=10009, comment="done", order=0,
                               deal=0, price=2000.3, volume=0.10)


def test_done_without_ticket_not_tracked_as_phantom():
    res = MT5Executor(mt5_module=_NoTicket()).place_order(_req())
    assert not res.ok
    assert res.reason_code == "order.unknown_broker", res


def test_cancel_failure_carries_reason_code():
    fake = FakeMT5()
    res = MT5Executor(mt5_module=fake).cancel_pending(999)
    assert not res.ok and res.reason_code, res


def test_select_order_type_nonfinite_is_invalid():
    kind, level, _ = select_order_type(
        direction=1, price=NAN, entry_ref=2000.0, atr=10.0)
    assert kind == "invalid" and level == 0.0
    kind, _, _ = select_order_type(
        direction=0, price=2000.0, entry_ref=1990.0, atr=10.0)
    assert kind == "invalid"


def test_build_ladder_nonfinite_no_ladder():
    zone = {"bottom": 1990.0, "top": 2010.0}
    assert build_ladder(direction=1, entry_ref=2000.0, zone=zone,
                        lots=NAN) == []
    assert build_ladder(direction=1, entry_ref=NAN, zone=zone,
                        lots=0.3) == []


def test_closing_deal_aggregates_partial_legs():
    fake = FakeMT5()
    deals = [
        SimpleNamespace(entry=1, price=2010.0, profit=50.0, swap=-1.0,
                        commission=-2.0, volume=0.05, reason=5,
                        time=100, position_id=42),
        SimpleNamespace(entry=1, price=2020.0, profit=100.0, swap=-1.0,
                        commission=-2.0, volume=0.05, reason=5,
                        time=200, position_id=42),
    ]
    fake.history_deals_get = lambda position=None: deals
    deal = MT5Executor(mt5_module=fake).closing_deal(42)
    assert deal["profit"] == pytest.approx(144.0), deal
    assert deal["price"] == pytest.approx(2015.0), deal  # vol-weighted
    assert deal["reason"] == "tp" and deal["time"] == 200


def test_paper_degenerate_request_refused():
    ex = PaperExecutor()
    assert not ex.place_order(_req(volume=NAN)).ok
    assert not ex.place_order(_req(stop_loss=NAN)).ok
    assert not ex.place_order(_req(stop_loss=0.0)).ok
