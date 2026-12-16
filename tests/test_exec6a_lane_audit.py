"""Exec round6 slice A — broker adapter / wire audit.

Degenerate/forged broker shapes beyond exec5/order5: DONE answers
naming a different ticket, symbol_info for a foreign symbol,
account money that cannot exist (free margin above equity,
1e308 magnitudes, junk trade_mode reading as absent at the demo
gate), book rows outside the price/volume envelope, isolated-wire
phantom successes (ok=True with no fill facts / wrong ticket /
failure retcode), junk wire rows for positions/account/spec,
worker reply ok="false"/id=True, worker main dying on a non-dict
request line, and worker-error replies after a send raising into
a caller retry instead of unknown-outcome.
"""
from __future__ import annotations

import json
import queue
import re
import time
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.mt5 import MT5Executor, MT5Unavailable
from goldenswing.execution.mt5_isolated import (
    IsolatedMT5Executor,
    IsolatedMT5Feed,
    NativeCallKilled,
    _WorkerClient,
)


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def pos(ticket=5001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 0,
         "volume": 0.01, "price_open": 2000.0, "sl": 1990.0,
         "tp": 2020.0, "magic": 260101, "comment": "GS_t1",
         "time": int(time.time())}
    d.update(kw)
    return NS(**d)


def pend(ticket=5001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 2,
         "volume_current": 0.01, "price_open": 1995.0,
         "sl": 1985.0, "tp": 2015.0, "magic": 260101,
         "comment": "GS_t1"}
    d.update(kw)
    return NS(**d)


def _done(order=9999, deal=9999, price=2000.0, volume=0.01):
    return lambda r: NS(retcode=10009, comment="done", order=order,
                        deal=deal, price=price, volume=volume)


# ------------------------------------------------- DONE identity (mt5)
def test_cancel_done_naming_other_ticket_is_unknown():
    fake = FakeMT5()
    fake.orders_store.append(pend())
    fake.order_send = _done()
    res = MT5Executor(fake).cancel_pending(5001)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 5001




def test_close_result_ticket_is_the_position_acted_on():
    fake = FakeMT5()
    fake.positions_store.append(pos())
    fake.order_send = _done()   # closing deal/order id != position
    res = MT5Executor(fake).close_position(5001)
    assert res.ok is True
    assert res.ticket == 5001


# ------------------------------------------------------- symbol_info
def test_symbol_spec_foreign_info_name_refused():
    fake = FakeMT5()
    info = fake.symbol_info("XAUUSD")
    info.name = "EURUSD"
    fake.symbol_info = lambda s: info
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


@pytest.mark.parametrize("over", [
    {"volume_max": 1e308}, {"volume_step": 1e-300},
    {"volume_min": 1e-300}, {"trade_tick_value": 1e9},
])
def test_symbol_spec_absurd_magnitudes_refused(over):
    fake = FakeMT5()
    info = fake.symbol_info("XAUUSD")
    for k, v in over.items():
        setattr(info, k, v)
    fake.symbol_info = lambda s: info
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


# ----------------------------------------------------------- account
@pytest.mark.parametrize("over", [
    {"margin_free": 99999.0},                    # free > equity
    {"balance": 1e308, "equity": 1e308, "margin_free": 1e308},
    {"balance": -1e308},
    {"currency": "USD\nEVIL" * 50},
    {"currency": "U S D"},
])
def test_account_impossible_money_refused(over):
    fake = FakeMT5()
    acct = fake.account_info()
    for k, v in over.items():
        setattr(acct, k, v)
    fake.account_info = lambda: acct
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()


@pytest.mark.parametrize("mode", ["0", 99, -5, None, 0.0, True])
def test_account_junk_trade_mode_is_unknown_sentinel(mode):
    # None would be SKIPPED by the runner demo-gate re-check;
    # an unclassifiable account must read as a mode that is
    # provably not demo.
    fake = FakeMT5()
    acct = fake.account_info()
    acct.trade_mode = mode
    fake.account_info = lambda: acct
    state = MT5Executor(fake).account_state()
    assert state.trade_mode == -1


def test_account_demo_trade_mode_preserved():
    assert MT5Executor(FakeMT5()).account_state().trade_mode == 0


# -------------------------------------------------------------- book
@pytest.mark.parametrize("over", [
    {"price_open": 1e308}, {"sl": 1e308},
    {"tp": 1e308}, {"tp": 1500.0},       # long TP below entry
    {"price_open": 1e-9},
])
def test_position_row_outside_envelope_is_loud(over):
    fake = FakeMT5()
    fake.positions_store.append(pos(**over))
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()


@pytest.mark.parametrize("over", [
    {"price_open": 1e308}, {"volume_current": 1e308},
    {"sl": 1999.0},                      # buy-limit SL above price
    {"tp": 1990.0},                      # buy-limit TP below price
])
def test_pending_row_outside_envelope_is_loud(over):
    fake = FakeMT5()
    fake.orders_store.append(pend(**over))
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()


def test_close_all_mutated_magic_true_never_sweeps():
    fake = FakeMT5()
    fake.positions_store.append(pos(magic=1))
    ex = MT5Executor(fake)
    ex.magic = True        # True == 1 matched a foreign position
    assert ex.close_all() == []
    assert fake.sent == []


# --------------------------------------------------------- copy_rates
@pytest.mark.parametrize("rates", [{"a": 1}, "junk", [NS(x=1)]])
def test_copy_rates_junk_shape_is_unavailable(rates):
    fake = FakeMT5()
    fake.copy_rates_from_pos = lambda *a, **k: rates
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).copy_rates_h1("XAUUSD", 3)


def test_copy_rates_absurd_count_refused():
    fake = FakeMT5()
    calls = []
    fake.copy_rates_from_pos = lambda *a, **k: calls.append(a)
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).copy_rates_h1("XAUUSD", 10 ** 9)
    assert calls == []      # refused before the terminal allocates


# -------------------------------------------------------- closing_deal
def _deal(**kw):
    d = {"ticket": 9001, "position_id": 5001, "entry": 1,
         "time": int(time.time()), "price": 2010.0,
         "profit": 10.0, "swap": 0.0, "commission": 0.0,
         "volume": 0.01, "reason": 5, "symbol": "XAUUSD",
         "type": 1}
    d.update(kw)
    return NS(**d)


@pytest.mark.parametrize("rows", [
    [_deal(time=int(time.time()) + 10 * 365 * 86400)],
    [_deal(price=1e308, profit=1e308)],
    [_deal(symbol="XAU USD\n")],
    [_deal(type=99)],
    [_deal(), _deal(price=1500.0, profit=-999.0)],  # conflicting dup
])
def test_closing_deal_corrupt_rows_never_price_exit(rows):
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: rows
    assert MT5Executor(fake).closing_deal(5001) is None


def test_closing_deal_identical_duplicate_still_dedups():
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: [_deal(), _deal()]
    out = MT5Executor(fake).closing_deal(5001)
    assert out["price"] == 2010.0 and out["profit"] == 10.0


# ------------------------------------------------------------- connect
@pytest.mark.parametrize("kw", [
    {"path": 123}, {"login": 123, "password": {"x": 1},
     "server": "s"}, {"login": 123, "password": "p",
                     "server": ["s"]},
])
def test_connect_junk_args_never_reach_initialize(kw):
    fake = FakeMT5()
    calls = []
    fake.initialize = lambda **k: calls.append(k) or True
    ok, _msg = MT5Executor(fake).connect(**kw)
    assert ok is False
    assert calls == []


# ------------------------------------------------------ OrderResult cap
def test_order_result_absurd_facts_sanitized():
    res = OrderResult(True, ticket=2 ** 70, price=1e308,
                      volume=1e308, retcode=2 ** 40,
                      bid=1e308, ask=-5.0)
    assert res.ticket is None
    assert res.price == 0.0 and res.volume == 0.0
    assert res.retcode is None
    assert res.bid is None and res.ask is None


# ------------------------------------------------------ isolated wire
def _iso(reply):
    return IsolatedMT5Executor(
        client=NS(_executor_kwargs={}, call=lambda *a, **k: reply))


def _iso_raise(exc):
    def call(*a, **k):
        raise exc
    return IsolatedMT5Executor(
        client=NS(_executor_kwargs={}, call=call))


@pytest.mark.parametrize("reply", [
    {"ok": True},
    {"ok": True, "ticket": 7001, "price": 0.0, "volume": 0.01,
     "retcode": 10009},
    {"ok": True, "ticket": 7001, "price": 2000.3, "volume": 5.0,
     "retcode": 10009},                      # volume > requested
    {"ok": True, "ticket": 7001, "price": 2000.3, "volume": 0.01,
     "retcode": 10006},                      # failure retcode
    {"ok": True, "ticket": 7001, "price": 2000.3, "volume": 0.01},
])
def test_wire_place_phantom_success_is_unknown(reply):
    res = _iso(reply).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_wire_place_real_success_passes():
    res = _iso({"ok": True, "ticket": 7001, "price": 2000.3,
                "volume": 0.01, "retcode": 10009,
                "message": "done"}).place_order(req())
    assert res.ok is True and res.ticket == 7001


@pytest.mark.parametrize("method,args,reply", [
    ("cancel_pending", (5001,), {"ok": True, "ticket": 9999,
                                 "retcode": 10009}),
    ("cancel_pending", (5001,), {"ok": True, "retcode": 10009}),
    ("modify_sl", (5001, 1995.0), {"ok": True, "ticket": 9999,
                                   "retcode": 10009}),
    ("close_position", (5001,), {"ok": True, "ticket": 5001,
                                 "price": 2000.0, "volume": 0.0,
                                 "retcode": 10009}),
    ("close_position", (5001,), {"ok": True, "ticket": 9999,
                                 "price": 2000.0, "volume": 0.01,
                                 "retcode": 10009}),
])
def test_wire_management_phantom_success_is_unknown(method, args,
                                                   reply):
    res = getattr(_iso(reply), method)(*args)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_wire_refusal_without_code_gets_unknown_code():
    res = _iso({"ok": False, "message": "nope"}).cancel_pending(5001)
    assert res.ok is False and res.reason_code


@pytest.mark.parametrize("method,args", [
    ("place_order", (req(),)), ("cancel_pending", (5001,)),
    ("modify_sl", (5001, 1995.0)), ("close_position", (5001,)),
])
def test_wire_worker_error_after_send_is_unknown_not_raise(method,
                                                           args):
    # A worker Python error may land AFTER order_send executed
    # (result conversion); raising invites a duplicate retry.
    res = getattr(_iso_raise(
        RuntimeError("worker error: boom")), method)(*args)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_wire_native_kill_still_propagates_named():
    with pytest.raises(NativeCallKilled):
        _iso_raise(NativeCallKilled(
            "executor.place_order", {}, 123, "EOF")).place_order(req())


@pytest.mark.parametrize("rows", [
    [{"ticket": "x", "symbol": "XAUUSD", "direction": 1,
      "volume": 0.01, "entry_price": 2000.0}],
    [{"ticket": 5001, "symbol": 123, "direction": 1,
      "volume": 0.01, "entry_price": 2000.0}],
    [{"ticket": 5001, "symbol": "XAUUSD", "direction": 99,
      "volume": 0.01, "entry_price": 2000.0}],
    [{"ticket": 5001, "symbol": "XAUUSD", "direction": 1,
      "volume": -5, "entry_price": 2000.0}],
    [{"ticket": 5001, "symbol": "XAUUSD", "direction": 1,
      "volume": 0.01, "entry_price": float("nan")}],
    [{"ticket": 5001, "symbol": "EURUSD", "direction": 1,
      "volume": 0.01, "entry_price": 2000.0}],   # foreign vs filter
    [{"ticket": 5001, "symbol": "XAUUSD", "direction": 1,
      "volume": 0.01, "entry_price": 2000.0}] * 2,  # duplicate
])
def test_wire_positions_junk_rows_are_loud(rows):
    with pytest.raises(RuntimeError):
        _iso(rows).positions("XAUUSD")


def test_wire_positions_real_rows_pass():
    rows = [{"ticket": 5001, "symbol": "XAUUSD", "direction": 1,
             "volume": 0.01, "entry_price": 2000.0, "sl": 1990.0,
             "tp": 2020.0, "magic": 260101, "alert_id": "t1",
             "open_time": int(time.time()), "risk_money": 10.0}]
    out = _iso(rows).positions("XAUUSD")
    assert out[0].ticket == 5001 and out[0].direction == 1


@pytest.mark.parametrize("rows", [
    [{"ticket": 5001, "symbol": "XAUUSD", "kind": "market",
      "direction": 1, "price": 1995.0, "volume": 0.01}],
    [{"ticket": 5001, "symbol": "XAUUSD", "kind": "limit",
      "direction": 99, "price": 1995.0, "volume": 0.01}],
    [{"ticket": 5001, "symbol": "XAUUSD", "kind": "limit",
      "direction": 1, "price": -1, "volume": 0.01}],
])
def test_wire_pending_junk_rows_are_loud(rows):
    with pytest.raises(RuntimeError):
        _iso(rows).pending_orders()


def test_wire_account_junk_money_is_loud_and_mode_sentinel():
    with pytest.raises((RuntimeError, TypeError)):
        _iso({"balance": "x", "equity": float("nan")}).account_state()
    state = _iso({"balance": 10000.0, "equity": 10000.0,
                  "free_margin": 10000.0, "currency": "USD",
                  "connected": "false",
                  "trade_mode": "0"}).account_state()
    assert state.connected is False
    assert state.trade_mode == -1


def test_wire_spec_junk_is_loud():
    with pytest.raises((RuntimeError, TypeError)):
        _iso({"name": "EURUSD", "tick_value": float("nan"),
              "tick_size": 0, "volume_step": 0}).symbol_spec("XAUUSD")


def test_wire_sl_constraints_junk_is_none():
    assert _iso({"stops_level_points": "x",
                 "freeze_level_points": -5,
                 "point": float("nan")}).sl_constraints(
                     "XAUUSD") is None
    good = {"stops_level_points": 50, "freeze_level_points": 0,
            "point": 0.01}
    assert _iso(good).sl_constraints("XAUUSD") == good


def test_wire_closing_deal_junk_is_none():
    assert _iso({"price": "x", "profit": float("inf"),
                 "reason": 123, "time": "y"}).closing_deal(
                     5001) is None


# ------------------------------------------------------------ feed wire
def _feed(reply):
    from goldenswing.feed.mt5 import MT5FeedConfig
    f = IsolatedMT5Feed.__new__(IsolatedMT5Feed)
    f.cfg = MT5FeedConfig()
    f.client = NS(call=lambda *a, **k: reply, last_symbol=None)
    f._connected = False
    return f


def test_feed_wire_strict_bools_and_tuple_shape():
    assert _feed("false").available() is False
    assert _feed(True).available() is True
    assert _feed(["false", "closed"]).market_open()[0] is False
    assert _feed([True]).connect()[0] is False
    assert _feed([True, "ok", "extra"]).connect()[0] is False


def test_feed_wire_order_margin_junk_is_none():
    f = _feed(float("nan"))
    assert f.order_margin(volume=0.01, price=2000.0,
                          direction=1) is None
    assert _feed("5").order_margin(
        volume=0.01, price=2000.0, direction=1) is None
    assert _feed(-3.0).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_wire_tick_junk_is_none():
    assert _feed({"bid": "x", "ask": None,
                  "time": "not-a-date"}).tick() is None
    assert _feed({"bid": 2000.3, "ask": 2000.0,
                  "time": None}).tick() is None


def test_feed_wire_account_junk_mode_is_sentinel():
    acct = _feed({"trade_mode": "0", "equity": "x"}).account_state()
    assert acct["trade_mode"] == -1


def test_feed_wire_open_positions_junk_is_loud():
    with pytest.raises(RuntimeError):
        _feed([{"ticket": "x"}, 42]).open_positions()


# ------------------------------------------------------ worker protocol
def _client_with_lines(lines):
    c = _WorkerClient.__new__(_WorkerClient)
    c._next_id = 0
    c._feed_cfg = None
    c._lines = queue.Queue()
    for line in lines:
        c._lines.put(line)
    c._proc = NS(pid=123, stdin=NS(write=lambda b: len(b),
                                   flush=lambda: None),
                 kill=lambda: None)
    c._reader_abandon = NS(set=lambda: None)
    c.on_native_kill = None
    c.marker_path = None
    return c


def test_worker_reply_id_true_and_ok_string_never_accepted():
    bad = json.dumps({"id": True, "ok": "false",
                      "result": {"ok": True}}).encode()
    good = json.dumps({"id": 1, "ok": True,
                       "result": {"ok": True}}).encode()
    c = _client_with_lines([bad, good])
    assert c._request("executor.place_order", {},
                      timeout=5) == {"ok": True}


def test_worker_reply_ok_junk_is_corrupt_not_success():
    bad = json.dumps({"id": 1, "ok": "false",
                      "result": {"ok": True}}).encode()
    c = _client_with_lines([bad])
    with pytest.raises(RuntimeError):
        c._request("executor.place_order", {}, timeout=5)


def test_worker_main_survives_non_dict_request_line():
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, "-m", "goldenswing.execution.mt5_worker"],
        input='[1,2]\n{"id": 7, "method": "ping", "args": {}}\n'
              '{"id": 8, "method": "executor.__init__", "args": {}}\n'
              '{"id": 9, "method": "ping", "args": {}}\n',
        capture_output=True, text=True, timeout=60,
        cwd=str(root), check=False)
    replies = [json.loads(line)
               for line in proc.stdout.splitlines() if line.strip()]
    assert proc.returncode == 0, proc.stderr
    assert replies[0]["ok"] is False
    assert replies[1] == {"id": 7, "ok": True,
                          "result": {"pong": True}, "symbol": None}
    assert replies[2]["ok"] is False       # private method refused
    assert replies[3]["ok"] is True


# ------------------------------------------- composed live-shape rehearsal
class _StrictFake(FakeMT5):
    """Terminal-strict fake: comment charset/length, filling mode,
    volume step/min/max and stops level enforced by FakeMT5's
    _validate; scripted retcodes inject a filling rejection, a
    partial fill, and a modify rejected invalid-stops."""

    def __init__(self):
        super().__init__(stops_level_points=50)
        self.script = []

    def order_send(self, request):
        comment = request.get("comment", "")
        assert re.fullmatch(r"[A-Za-z0-9_]{0,24}", comment), comment
        if self.script:
            action = self.script.pop(0)
            if action == "invalid_fill":
                self.sent.append(dict(request))
                return NS(retcode=10030, comment="invalid fill",
                           order=0, deal=0, price=0.0, volume=0.0)
            if action == "partial":
                self.sent.append(dict(request))
                self._ticket += 1
                self.positions_store.append(NS(
                    ticket=self._ticket, symbol=request["symbol"],
                    type=request["type"], volume=0.01,
                    price_open=request["price"],
                    sl=request.get("sl", 0.0),
                    tp=request.get("tp", 0.0),
                    magic=request.get("magic", 0),
                    comment=request.get("comment", ""), time=0))
                return NS(retcode=10010, comment="partial",
                          order=self._ticket, deal=self._ticket,
                          price=request["price"], volume=0.01)
            if action == "invalid_stops":
                self.sent.append(dict(request))
                return NS(retcode=10016, comment="invalid stops",
                          order=0, deal=0, price=0.0, volume=0.0)
        return super().order_send(request)


def test_composed_place_partial_modify_close_with_failures():
    fake = _StrictFake()
    ex = MT5Executor(fake)
    fake.script = ["invalid_fill", "partial"]
    res = ex.place_order(req(volume=0.02))
    # INVALID_FILL retried on the next filling mode; the partial
    # fill is booked at its FILLED volume, never the requested.
    assert res.ok is True and res.volume == 0.01
    assert res.retcode == 10010
    ticket = res.ticket
    assert [s["type_filling"] for s in fake.sent] == [1, 0]
    # Modify rejected by the broker: named, and the real stop
    # is untouched in the book.
    fake.script = ["invalid_stops"]
    bad = ex.modify_sl(ticket, 1995.0)
    assert bad.ok is False
    assert bad.reason_code == "order.invalid_stops"
    assert ex.positions()[0].sl == 1990.0
    # Honest modify then close through the strict fake.
    good = ex.modify_sl(ticket, 1995.0)
    assert good.ok is True and good.ticket == ticket
    assert ex.positions()[0].sl == 1995.0
    closed = ex.close_position(ticket)
    assert closed.ok is True and closed.ticket == ticket
    assert ex.positions() == []
