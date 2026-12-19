"""Execution-quality audit (2026-12-12): simulated broker scenarios.

Defects pinned here, each failing-first on main 1c38b0e:

1. DONE_PARTIAL (10010) was not in _DONE, so a partial fill read
   as failure and _send_with_fillings RETRIED with the next filling
   mode — a second order beside the partial fill.
2. _send_with_fillings retried on ANY retcode (timeout, no
   connection, None) — outcome unknown, retry can duplicate.
   Only invalid_fill (10030) is a filling-mode problem.
3. Deviation fixed at 20 points; XAUUSDm point=0.001, so tolerance
   $0.02 vs $0.24 median spread — requote factory. Deviation must
   cover at least the live spread in points.
4. close_position volume not rounded to volume_step / below
   volume_min partials sent raw to the broker.
5. Market/pending SL/TP on the wrong side sent to broker instead
   of refused pre-send with order.invalid_stops.
"""
from types import SimpleNamespace

from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor


class ScriptedMT5(FakeMT5):
    """order_send returns scripted retcodes in order."""

    def __init__(self, retcodes, **kw):
        super().__init__(**kw)
        self.retcodes = list(retcodes)
        self.send_calls = []

    def order_send(self, request):
        self.send_calls.append(dict(request))
        rc = self.retcodes.pop(0) if self.retcodes else 10009
        if rc is None:
            return None
        # Broker truth (exec10a): a deal ticket rides only a
        # DONE fill (10009/10010).  A timeout / invalid-fill
        # answer carrying a deal is execution evidence
        # contradicting the retcode — outcome unknown, never
        # a clean timeout or a filling retry (the retry
        # duplicates the dealt order).  This fake used to
        # stamp deal=7002 on every retcode.
        return SimpleNamespace(
            retcode=rc, comment=f"rc{rc}", order=7001,
            deal=7002 if rc in (10009, 10010) else 0,
            price=float(request.get("price", 0.0)),
            volume=float(request.get("volume", 0.0)))


def _executor(fake):
    return MT5Executor(mt5_module=fake)


def _market(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 1990.0, "entry_ref": 2000.0,
            "take_profit": 2020.0, "alert_id": "t1"}
    base.update(kw)
    return OrderRequest(**base)


def test_partial_fill_is_success_and_never_retried():
    fake = ScriptedMT5([10010, 10009])
    res = _executor(fake).place_order(_market())
    assert res.ok, res
    assert res.retcode == 10010
    assert len(fake.send_calls) == 1, "partial fill retried = double order"


def test_timeout_never_retried_outcome_unknown():
    fake = ScriptedMT5([10012, 10009])
    res = _executor(fake).place_order(_market())
    assert not res.ok
    assert res.reason_code == "order.timeout"
    assert len(fake.send_calls) == 1


def test_none_result_never_retried():
    fake = ScriptedMT5([None, 10009])
    res = _executor(fake).place_order(_market())
    assert not res.ok
    assert len(fake.send_calls) == 1


def test_invalid_fill_retries_next_filling_mode():
    fake = ScriptedMT5([10030, 10009])
    res = _executor(fake).place_order(_market())
    assert res.ok, res
    assert len(fake.send_calls) == 2
    assert (fake.send_calls[0]["type_filling"]
            != fake.send_calls[1]["type_filling"])


def test_deviation_covers_live_spread_in_points():
    # Fake tick: bid/ask around base 2000; spread from symbol_info
    # point. Deviation sent must be >= spread/point.
    fake = ScriptedMT5([10009])
    ex = _executor(fake)
    tick = fake.symbol_info_tick("XAUUSD")
    info = fake.symbol_info("XAUUSD")
    spread_pts = (float(tick.ask) - float(tick.bid)) / float(info.point)
    res = ex.place_order(_market(stop_loss=float(tick.bid) - 10,
                                 take_profit=float(tick.ask) + 20))
    assert res.ok, res
    assert fake.send_calls[0]["deviation"] >= spread_pts


def test_close_partial_volume_rounded_to_step():
    fake = ScriptedMT5([10009])
    fake.positions_store.append(SimpleNamespace(
        ticket=42, symbol="XAUUSD", type=0, volume=0.10,
        price_open=2000.0, sl=1990.0, tp=2020.0, magic=260101,
        comment="GS:t1", time=0))
    res = _executor(fake).close_position(42, volume=0.033)
    assert res.ok, res
    step = float(fake.symbol_info("XAUUSD").volume_step)
    vol = fake.send_calls[0]["volume"]
    assert abs(vol / step - round(vol / step)) < 1e-9, vol
    assert vol <= 0.033


def test_market_sl_wrong_side_refused_pre_send():
    fake = ScriptedMT5([10009])
    tick = fake.symbol_info_tick("XAUUSD")
    res = _executor(fake).place_order(
        _market(stop_loss=float(tick.ask) + 5))  # long SL above ask
    assert not res.ok
    assert res.reason_code == "order.invalid_stops"
    assert fake.send_calls == []


def test_pending_sl_wrong_side_refused_pre_send():
    fake = ScriptedMT5([10008])
    tick = fake.symbol_info_tick("XAUUSD")
    req = _market(order_kind="limit",
                  order_price=float(tick.bid) - 10,
                  stop_loss=float(tick.bid) - 5,  # SL above limit price
                  take_profit=float(tick.bid) + 20)
    res = _executor(fake).place_order(req)
    assert not res.ok
    assert res.reason_code == "order.invalid_stops"
    assert fake.send_calls == []
