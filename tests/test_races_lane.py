"""Concurrency-2 lane: shared-state races across runner threads.

Threads in production: pump (engine tick), command poller,
command workers (one per slow command), callback taps on the
poller, forecast/background threads, terminal HTTP handlers.
Each test drives a deterministic interleaving that lost or
corrupted state before the fix.
"""
from __future__ import annotations

import json
import threading
import time

from goldenswing.alerts.telegram import SendResult, TelegramSender
from goldenswing.execution.consolidated_desk import ConsolidatedDesk, DeskProposal
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.risk import RiskGuards


def test_concurrent_mirrored_sends_both_reach_recipient(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "999")
    sender = TelegramSender(bot_token="t", chat_id="111")
    sent = []
    entered = threading.Event()
    gate = threading.Event()

    def fake(text, silent=False, reply_markup=None, chat_id=None):
        sent.append((text, chat_id))
        if chat_id == "999" and text == "MT5 FILL A":
            entered.set()
            gate.wait(5)
        return SendResult("telegram", True, "live", "ok")

    sender._primary_send_text = fake
    t = threading.Thread(
        target=lambda: sender.send_text("MT5 FILL A", mirror=True))
    t.start()
    assert entered.wait(5)
    # Signal text: the sender enforces mirror scope by content
    # (tg4b), so placeholder text would rightly stay owner-only.
    # A second mirrored send while the first is fanning out must
    # still mirror — the recursion guard is per-thread, not global.
    sender.send_text("MT5 FILL B", mirror=True)
    gate.set()
    t.join(5)
    assert ("MT5 FILL A", "999") in sent
    assert ("MT5 FILL B", "999") in sent


def test_pending_snapshot_survives_concurrent_add():
    runner = object.__new__(MT5Runner)

    class State:
        validity = None
        ticket = 1
        kind = "k"
        direction = 1
        level = 1.0
        volume = 1.0
        sl = 1.0
        playbook = "p"
        alert_id = "a"
        ladder_levels = ()
        entry_clock = "M5"

        @property
        def last_verdict(self):
            # Engine thread inserts a pending mid-snapshot.
            runner._pending_orders[9999] = State()
            return {}

    runner._pending_orders = {i: State() for i in range(5)}
    out = runner.pending_orders_snapshot()
    assert len(out) == 5


def test_guards_concurrent_outcomes_persist_exact_total(
        tmp_path, monkeypatch):
    import goldenswing.execution.risk as risk_mod

    guards = RiskGuards(tmp_path / "s.json")
    guards.note_balance(10000.0)
    real = risk_mod.atomic_write_json
    entered = threading.Event()
    gate = threading.Event()
    calls = [0]

    def slow(path, obj, **kw):
        # Simulate the real window: content serialized, replace
        # not yet done, while another outcome books + saves.
        captured = json.loads(json.dumps(obj))
        calls[0] += 1
        if calls[0] == 1:
            entered.set()
            gate.wait(5)
        return real(path, captured, **kw)

    monkeypatch.setattr(risk_mod, "atomic_write_json", slow)
    t = threading.Thread(
        target=lambda: guards.record_outcome(-5.0, 10000.0))
    t.start()
    assert entered.wait(5)
    t2 = threading.Thread(
        target=lambda: guards.record_outcome(-7.0, 10000.0))
    t2.start()
    t2.join(1.0)
    gate.set()
    t.join(5)
    t2.join(5)
    monkeypatch.setattr(risk_mod, "atomic_write_json", real)
    reloaded = RiskGuards(tmp_path / "s.json")
    assert reloaded.state["day_realized"] == -12.0
    assert reloaded.state["trades_today"] == 2


def test_desk_concurrent_evaluate_one_propose(tmp_path):
    desk = ConsolidatedDesk(ledger_path=tmp_path / "desk.jsonl")
    decisions = []
    barrier = threading.Barrier(20)

    def ev(n):
        barrier.wait()
        d = desk.evaluate(DeskProposal(
            playbook=f"q{n}", direction=1, entry=100.0, stop=99.0,
            tp1=102.0, score=5, invalidation="close below"))
        decisions.append(d.decision)

    threads = [threading.Thread(target=ev, args=(n,))
               for n in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert decisions.count("PROPOSE") == 1
    assert desk.ledger.stats()["evaluated"] == 20


def test_mutating_command_workers_serialised():
    runner = object.__new__(MT5Runner)
    runner._command_ack_after_s = 0.01
    runner.journal = type("J", (), {
        "log_note": lambda self, *a, **k: None})()
    runner._reply_command = lambda *a, **k: None
    concurrency = [0]
    peak = [0]
    lock = threading.Lock()

    class Router:
        aliases = {}  # noqa: RUF012 - test fake

        def dispatch(self, upd, ctx):
            with lock:
                concurrency[0] += 1
                peak[0] = max(peak[0], concurrency[0])
            time.sleep(0.15)
            with lock:
                concurrency[0] -= 1
            from goldenswing.alerts.commands import CommandResult
            return CommandResult(text="ok"), 111

    def upd(n):
        return {"message": {"text": "/pause",
                            "chat": {"id": 111}, "date": n}}

    threads = [
        threading.Thread(
            target=runner._dispatch_command_with_ack,
            args=(upd(n), None, Router()))
        for n in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    time.sleep(0.6)  # workers deliver async after ack
    assert peak[0] == 1


def test_backtest_thread_start_failure_clears_job(monkeypatch):
    from goldenswing.alerts import commands

    commands.reset_backtest_jobs_for_tests()
    real_thread = commands.threading.Thread

    class BoomThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("no threads")

    monkeypatch.setattr(commands.threading, "Thread", BoomThread)
    ctx = type("C", (), {"reports_dir": None})()
    try:
        commands.start_backtest_job(
            ctx, days=7, playbook=None, drop_back=False,
            d1_stale=False)
    except RuntimeError:
        pass
    monkeypatch.setattr(commands.threading, "Thread", real_thread)
    # The failed start must not wedge /backtest as "already running".
    job, busy = commands.start_backtest_job(
        ctx, days=7, playbook=None, drop_back=False, d1_stale=False)
    assert busy is None
    assert job is not None
    job.thread.join(10)
    commands.reset_backtest_jobs_for_tests()


def test_journal_bad_lines_are_per_reader(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text('{"type":"note"}\nBAD\n{"type":"note"}\n')
    journal = TradeJournal(path)
    gen = journal.iter_records()
    next(gen)
    # Another reader on another thread reads a clean tail meanwhile.
    path.write_text('{"type":"note"}\n')
    other = {}

    def read_other():
        list(journal.iter_records())
        other["bad"] = journal.last_read_bad_lines

    t = threading.Thread(target=read_other)
    t.start()
    t.join(5)
    list(gen)  # exhaust first reader (saw the BAD line)
    assert journal.last_read_bad_lines == 1
    assert other["bad"] == 0


def test_confirm_token_single_use_under_double_tap():
    runner = object.__new__(MT5Runner)
    runner._confirm_tokens = {}
    runner._live_page_cache = {}
    token = runner.request_confirm("pause")
    runner.pause_engine = lambda: "paused"
    results = []
    barrier = threading.Barrier(2)

    def tap():
        barrier.wait()
        results.append(runner.confirm_pending(token))

    threads = [threading.Thread(target=tap) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert sorted(ok for ok, _ in results) == [False, True]


def test_every_registered_command_classified():
    from goldenswing.alerts.commands import COMMANDS
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    from goldenswing.execution.mt5_runner import _READ_COMMANDS, _WRITE_COMMANDS
    registered = set(MT5_COMMANDS) | set(COMMANDS)
    assert registered <= (_READ_COMMANDS | _WRITE_COMMANDS), (
        registered - _READ_COMMANDS - _WRITE_COMMANDS)
    assert not (_READ_COMMANDS & _WRITE_COMMANDS)
