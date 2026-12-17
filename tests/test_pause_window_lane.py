"""Pause-window lane: check-then-place race at the broker seam.

The order path checks cfg.paused early (bar-close scan), then
places minutes of evaluation later outside _mutation_lock.  A
Confirm-pause landing between check and broker send still
placed that one order, and the pause ack returned before the
send.  The seam now re-checks paused/regime inside the
mutation lock held only across the broker send: pause either
lands first (placement refused at the seam) or waits out the
one in-flight send (order legitimately preceded the pause).
The scan itself never holds the lock — pause latency is one
broker send, not one evaluation.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.mt5_runner import MT5Runner


class _Journal:
    def __init__(self):
        self.notes = []

    def log_note(self, msg, **kw):
        self.notes.append(msg)


def _runner(executor):
    runner = object.__new__(MT5Runner)
    runner.cfg = SimpleNamespace(paused=False, symbol="XAUUSDm",
                                 magic=260101)
    runner._regime_pause = None
    runner._mutation_lock = threading.RLock()
    # Real shape: the send seam re-checks the risk halt inside
    # the mutation lock (risk6b) — exact False halted/kill only;
    # a fixture with no guards reads UNKNOWN and is refused
    # before the executor (battery43), which is the gate working.
    runner.guards = SimpleNamespace(
        halted=False, kill_switch_active=lambda: False)
    runner.executor = executor
    # Proven demo account read (exec8c): with no account read
    # at all the send seam refuses before the executor, so
    # the in-flight send this lane pauses around never starts.
    runner.feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0,
                               "balance": 10000.0,
                               "free_margin": 10000.0,
                               "trade_mode": 0, "login": 123456,
                               "connected": True})
    runner.journal = _Journal()
    runner._health = SimpleNamespace(
        note_order=lambda dt: None)
    runner._journal_new_breaches = lambda: None
    runner._record_broker_refusal = lambda *a, **k: None
    runner._record_blocked = lambda *a, **k: None
    runner._persist_live_config = lambda: None
    return runner


def _place_pending(runner):
    pb = SimpleNamespace(name="probe_pb")
    sig = SimpleNamespace(atr=0.0, direction=1, invalidation=90.0)
    # A real request carrying the configured symbol/magic
    # exactly (order6a send identity refuses a bare namespace
    # with no direction/symbol/magic before the broker seam).
    request = OrderRequest(
        symbol="XAUUSDm", direction=1, volume=0.01,
        stop_loss=90.0, entry_ref=100.0, take_profit=110.0,
        alert_id="MT5-probe-1", magic=260101,
        order_kind="limit", order_price=100.0)
    return runner._place_pending_order(
        pb, sig, None, "limit", 100.0, request, request, {},
        entry_bar=1)


def test_paused_at_send_refuses_pending_at_seam():
    calls = []
    executor = SimpleNamespace(
        place_order=lambda req: calls.append(req) or OrderResult(
            False, message="no", reason_code="probe"))
    runner = _runner(executor)
    # Caller checked paused=False during the scan; the pause
    # landed before the broker send.
    runner.cfg.paused = True
    assert _place_pending(runner) is False
    assert calls == []
    assert any("paused" in n for n in runner.journal.notes)


def test_regime_paused_at_send_refuses_pending_at_seam():
    calls = []
    executor = SimpleNamespace(
        place_order=lambda req: calls.append(req) or OrderResult(
            False, message="no", reason_code="probe"))
    runner = _runner(executor)
    runner._regime_pause = "paused_new"
    assert _place_pending(runner) is False
    assert calls == []


def test_pause_ack_waits_out_inflight_send_only():
    entered = threading.Event()
    gate = threading.Event()

    def slow_place(req):
        entered.set()
        gate.wait(5)
        return OrderResult(False, message="no",
                           reason_code="probe")

    runner = _runner(SimpleNamespace(place_order=slow_place))
    placed = threading.Thread(
        target=lambda: _place_pending(runner))
    placed.start()
    assert entered.wait(5)
    acked = threading.Event()

    def pause():
        runner.pause_engine()
        acked.set()

    pauser = threading.Thread(target=pause)
    pauser.start()
    # Pause must not ack while the send it would have blocked
    # is still in flight — after the ack, no order may land.
    assert not acked.wait(0.5)
    gate.set()
    placed.join(5)
    pauser.join(5)
    assert acked.is_set()
    assert runner.cfg.paused is True
