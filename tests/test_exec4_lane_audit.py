"""Exec4 audit: strict broker + owner live shapes."""
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor


def _req(**kw):
    b={"symbol":"XAUUSD","direction":1,"volume":0.10,"stop_loss":1990.0,
       "take_profit":2020.0,"entry_ref":2000.15,"magic":260101,"alert_id":"T1"}
    b.update(kw); return OrderRequest(**b)
def _res(code=10009,**kw):
    b={"retcode":code,"order":7001,"deal":7001,"price":2000.30,"volume":0.10,"comment":"done"}
    b.update(kw); return NS(**b)
def _script(fake,res):
    sent=[]
    def send(r):
        sent.append(dict(r)); return res(r) if callable(res) else res
    fake.order_send=send; return sent
def _pos(**kw):
    b={"ticket":5001,"symbol":"XAUUSD","type":0,"volume":0.10,"price_open":2000.30,
       "sl":1990.0,"tp":2020.0,"magic":260101,"comment":"GS_T1","time":1700000000}
    b.update(kw); return NS(**b)

def test_deviation_cap_two_dollars():
    fake=FakeMT5(point=0.001,digits=3,tick_script=[(2099.0,2100.0,0)])
    sent=_script(fake,_res(price=2100.0))
    MT5Executor(fake).place_order(_req(stop_loss=1900.0,take_profit=2200.0,entry_ref=2100.0))
    assert sent and sent[0]["deviation"]<=2000

def test_stale_invalid_comment_no_resend():
    fake=FakeMT5(); fake._last_error=(0,'Invalid "comment" argument')
    sent=_script(fake,None)
    out=MT5Executor(fake).place_order(_req())
    assert len(sent)==1 and not out.ok and out.reason_code=="order.unknown_broker"

def test_fill_price_beyond_deviation_unknown():
    fake=FakeMT5(); _script(fake,_res(price=2100.0))
    out=MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code=="order.unknown_broker"

def test_fill_below_sl_unknown():
    fake=FakeMT5(); _script(fake,_res(price=1980.0))
    out=MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code=="order.unknown_broker"

def test_partial_fill_off_step_unknown():
    fake=FakeMT5(); _script(fake,_res(10010,volume=0.001))
    out=MT5Executor(fake).place_order(_req())
    assert not out.ok and out.reason_code=="order.unknown_broker"

def test_pending_placed_zero_facts_unknown():
    fake=FakeMT5(); _script(fake,_res(10008,price=0.0,volume=0.0))
    out=MT5Executor(fake).place_order(_req(order_kind="limit",order_price=1995.0))
    assert not out.ok and out.reason_code=="order.unknown_broker"

def test_pending_inside_stops_level_of_market_refused():
    fake=FakeMT5(stops_level_points=100)  # $1
    sent=_script(fake,_res(10008,price=1999.80))
    out=MT5Executor(fake).place_order(_req(order_kind="limit",order_price=1999.80))
    assert not out.ok and sent==[]

def test_market_sl_stops_from_exit_side():
    fake=FakeMT5(stops_level_points=100)
    sent=_script(fake,_res())
    out=MT5Executor(fake).place_order(_req(stop_loss=1999.20))
    assert not out.ok and sent==[]

def test_modify_huge_tp_refused_presend():
    fake=FakeMT5(); fake.positions_store=[_pos()]; sent=_script(fake,_res())
    out=MT5Executor(fake).modify_sl(5001,1995.0,1e308)
    assert not out.ok and sent==[]

def test_close_volume_above_held_refused():
    fake=FakeMT5(); fake.positions_store=[_pos()]; sent=_script(fake,_res())
    out=MT5Executor(fake).close_position(5001,volume=1e308)
    assert not out.ok and sent==[]

def test_close_partial_off_step_remainder_refused():
    fake=FakeMT5(); fake.positions_store=[_pos(volume=0.025)]; sent=_script(fake,_res(volume=0.01))
    out=MT5Executor(fake).close_position(5001,volume=0.01)
    assert not out.ok and sent==[]

def test_magic_zero_executor_close_all_refuses_foreign():
    fake=FakeMT5(); fake.positions_store=[_pos(magic=0)]
    sent=_script(fake,_res())
    outs=MT5Executor(fake,magic=0).close_all()
    assert outs==[] and sent==[]

def test_open_risk_distance_not_price():
    from goldenswing.execution.mt5_runner import MT5Runner
    from goldenswing.execution.risk import gold_spec
    r=object.__new__(MT5Runner)
    pos=NS(risk_price=30.0,entry_price=3700.0,volume=0.10)
    r.tick_manager=NS(tickets=lambda:[1],position=lambda t:pos)
    r._foreign_positions=[]
    risk,unstopped=r._open_risk_state(gold_spec())
    assert unstopped==0 and risk==pytest.approx(300.0)

def test_valid_level_strict():
    from goldenswing.execution.mt5_runner import MT5Runner
    assert MT5Runner._valid_level(True) is None
    assert MT5Runner._valid_level("3700") is None
    assert MT5Runner._valid_level(10**400) is None
    assert MT5Runner._valid_level(3700.0)==3700.0

def test_needs_protection_only_missing_sl():
    from goldenswing.execution.mt5_runner import MT5Runner
    r=object.__new__(MT5Runner)
    assert r._position_needs_protection(NS(sl=3690.0,tp=None)) is False
    assert r._position_needs_protection(NS(sl=None,tp=3715.0)) is True
    assert r._position_needs_protection(NS(sl=0.0,tp=0.0)) is True

def test_runner_partial_respects_no_partial():
    from goldenswing.execution.mt5_runner import MT5Runner
    r=object.__new__(MT5Runner)
    pos=NS(volume=0.02,no_partial=True,manual_adopted=True)
    assert r._runner_partial(1,pos,0.5,"progress_trim",{},3700.0) is False

def test_equity_uncorroborated_no_fake_halt_or_clear(tmp_path):
    from goldenswing.execution.risk import RiskGuards
    g=RiskGuards(tmp_path/"s.json")
    assert g.check_new_trade(balance=10000,open_risk_money=0,new_risk_money=10,open_count=0,equity=10000).allowed
    assert not g.check_new_trade(balance=10000,open_risk_money=0,new_risk_money=10,open_count=0,equity=0.01).allowed  # collapse fail-closed
    g2=RiskGuards(tmp_path/"s2.json")
    g2.check_new_trade(balance=10000,open_risk_money=0,new_risk_money=10,open_count=0,equity=10000)
    assert not g2.check_new_trade(balance=8400,open_risk_money=0,new_risk_money=10,open_count=0,equity=8400).allowed
    assert not g2.check_new_trade(balance=8400,open_risk_money=0,new_risk_money=10,open_count=0,equity=840000).allowed
