"""Concurrency lane: thread/lock/race defects in runner, pump
neighbours and telegram, each reproduced on the base first
(~/workspace/gs-concurrency-verify/probe.py)."""
from __future__ import annotations

import threading
import time

import pytest


def _run_concurrent(fn, n=4):
    barrier = threading.Barrier(n)
    errors = []

    def wrap(i):
        barrier.wait()
        try:
            fn(i)
        except Exception as exc:  # noqa: BLE001 - collected
            errors.append(exc)

    threads = [threading.Thread(target=wrap, args=(i,))
               for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not any(t.is_alive() for t in threads)
    assert errors == []


def test_error_deduper_concurrent_prune_no_crash_one_send():
    from goldenswing.alerts.telegram import ErrorDeduper

    deduper = ErrorDeduper(window_seconds=600)
    for i in range(600):
        deduper._last[f"k{i}"] = 1000.0
    sends = []

    def work(n):
        for j in range(50):
            if deduper.should_send(f"new{n}-{j} xxxxxxxx",
                                   now=1000.0):
                sends.append((n, j))
        # Same key from every thread: exactly one send.
        if deduper.should_send("shared error text", now=1000.0):
            sends.append(("shared", n))

    _run_concurrent(work, n=8)
    assert len([s for s in sends if s[0] == "shared"]) == 1


def test_forecast_maybe_train_single_claim_and_start_failure(
        monkeypatch):
    import pandas as pd

    import goldenswing.forecast.mt5 as fmt5

    frames = {"H1": pd.DataFrame({"close": [1.0] * 10})}
    monkeypatch.setattr(
        fmt5, "build_mtf_frame",
        lambda f: [0] * (fmt5.MIN_USABLE_ROWS_TRAIN + 1))

    def slow_need(*a, **k):
        time.sleep(0.15)
        return True, "stale"

    monkeypatch.setattr(fmt5, "needs_training", slow_need)
    started = []
    gate = threading.Event()

    def slow_train(frames_copy, path):
        started.append(1)
        gate.wait(5)
        return {"trained_through": "x"}

    monkeypatch.setattr(fmt5, "train_from_frames", slow_train)
    forecaster = fmt5.MT5Forecaster(bundle_path="/tmp/nope.joblib")
    notes = []
    _run_concurrent(
        lambda i: notes.append(forecaster.maybe_train(frames)[1]),
        n=2)
    assert len(started) == 1
    assert sorted(notes) == [
        "training already running", "training started: stale"]
    gate.set()
    for _ in range(100):
        if not forecaster._training:
            break
        time.sleep(0.05)
    assert forecaster._train_result[0] is True

    # A thread that never starts releases the claim.
    class Boom:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(fmt5.threading, "Thread", Boom)
    thread, note = forecaster.maybe_train(frames)
    assert thread is None
    assert "failed to start" in note
    assert forecaster._training is False
    assert forecaster._train_result[0] is False


def test_mt5_isolated_feed_cfg_rides_its_own_call():
    from goldenswing.execution.mt5_isolated import _WorkerClient

    client = _WorkerClient.__new__(_WorkerClient)
    client._lock = threading.Lock()
    client._feed_cfg = None
    client._proc = None
    seen = []
    client._ensure_worker = lambda: None

    def fake_request(method, args, timeout, feed_cfg=None):
        seen.append((args["who"], dict(feed_cfg or {})))
        time.sleep(0.05)
        return "ok"

    client._request = fake_request

    def call(who, cfg):
        client.call("feed.tick", {"who": who}, feed_cfg=cfg)

    ta = threading.Thread(target=call, args=("A", {"sym": "A"}))
    ta.start()
    time.sleep(0.01)
    tb = threading.Thread(target=call, args=("B", {"sym": "B"}))
    tb.start()
    time.sleep(0.01)
    tc = threading.Thread(target=call, args=("C", {"sym": "C"}))
    tc.start()
    for t in (ta, tb, tc):
        t.join(5)
    assert dict(seen) == {
        "A": {"sym": "A"}, "B": {"sym": "B"}, "C": {"sym": "C"}}


def test_journal_lock_torn_line_over_window_keeps_journal(tmp_path):
    from goldenswing.live.journal_lock import journal_transaction

    path = tmp_path / "j.jsonl"
    path.write_bytes(b'{"a":1}\n' + b'{"big":"' + b"x" * 200000)
    with journal_transaction(str(path)):
        pass
    assert path.read_bytes() == b'{"a":1}\n'


def test_journal_lock_relative_absolute_nested_no_deadlock(
        tmp_path, monkeypatch):
    from goldenswing.live.journal_lock import journal_transaction

    monkeypatch.chdir(tmp_path)
    done = []

    def nested():
        with journal_transaction("j.jsonl"), \
                journal_transaction(str(tmp_path / "j.jsonl")):
            done.append(True)

    t = threading.Thread(target=nested, daemon=True)
    t.start()
    t.join(5)
    assert done == [True]


def test_call_with_timeout_rejects_degenerate_timeout():
    from goldenswing.live.journal_lock import call_with_timeout

    for bad in (float("nan"), float("inf"), 0, -1, "x", None):
        with pytest.raises(ValueError):
            call_with_timeout(lambda: 1, bad, label="probe")
    assert call_with_timeout(lambda: 7, 1.0, label="probe") == 7


def test_memory_watch_restart_and_single_thread():
    from goldenswing.execution.gs_memory import MemoryWatch

    watch = MemoryWatch(log_fn=lambda s: None, interval_s=0.05)
    watch.start()
    first = watch._thread
    watch.stop()
    first.join(5)
    watch.start()
    try:
        assert watch._thread is not first
        assert watch._thread.is_alive()
    finally:
        watch.stop()

    watch2 = MemoryWatch(log_fn=lambda s: None, interval_s=0.05)
    try:
        _run_concurrent(lambda i: watch2.start(), n=4)
        alive = [t for t in threading.enumerate()
                 if t is watch2._thread and t.is_alive()]
        assert len(alive) == 1
    finally:
        watch2.stop()


def test_live_page_store_after_invalidate_rejected():
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    runner._stamp_live_page_build()       # render starts
    runner._invalidate_live_pages()       # mutation lands mid-render
    runner._store_live_pages("/status", ["pre-mutation"])
    assert runner._cached_live_pages("/status") is None
    runner._stamp_live_page_build()       # fresh render
    runner._store_live_pages("/status", ["fresh"])
    assert runner._cached_live_pages("/status") == ["fresh"]


def test_rw_lock_reader_upgrade_and_refusal():
    from goldenswing.execution.mt5_runner import _CommandRWLock

    rw = _CommandRWLock()
    with rw.read():
        with rw.write():                  # sole reader upgrades
            pass
        # Outer read still balanced after the upgrade.
        with rw.read():
            pass
    with rw.read():
        pass                              # lock usable afterwards

    rw2 = _CommandRWLock()
    held = threading.Event()
    release = threading.Event()

    def other_reader():
        with rw2.read():
            held.set()
            release.wait(5)

    t = threading.Thread(target=other_reader, daemon=True)
    t.start()
    assert held.wait(5)
    with rw2.read(), pytest.raises(RuntimeError), rw2.write():
        pass
    release.set()
    t.join(5)


def test_callback_mutations_take_writer_lock():
    from goldenswing.execution.mt5_runner import MT5Runner, _CommandRWLock

    runner = object.__new__(MT5Runner)
    runner._command_rw_lock = _CommandRWLock()
    ran = []
    orig = MT5Runner._MT5Runner__handle_callback_query_locked
    MT5Runner._MT5Runner__handle_callback_query_locked = (
        lambda self, upd, stats=None: ran.append(
            upd["callback_query"]["data"]))
    try:
        with runner._command_rw_lock.read():
            # Reader first: writer-preference would (rightly)
            # queue it behind the waiting writers.
            for data in ("mt5:page:/status:0",
                         "mt5:forecast_train",
                         "mt5:page:/pause:0"):
                ran.clear()
                t = threading.Thread(
                    target=lambda d=data: runner._handle_callback_query(
                        {"callback_query": {"data": d}}),
                    daemon=True)
                t.start()
                t.join(1.0)
                if data.endswith("/status:0"):
                    assert ran == [data]      # read: proceeds
                else:
                    assert ran == []          # writer: blocked
        time.sleep(0.3)                       # writers drain
    finally:
        MT5Runner._MT5Runner__handle_callback_query_locked = orig


def test_poller_and_watchdog_single_start():
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)

    class Cfg:
        poll_commands = True

    runner.cfg = Cfg()
    runner._stopped = False
    runner.journal = None
    runner.start_journal_index_build = lambda: None
    loops = []

    def fake_loop(stats=None):
        loops.append(1)
        time.sleep(0.3)

    runner._poll_loop = fake_loop
    runner._watchdog_loop = lambda: fake_loop()
    _run_concurrent(lambda i: runner._start_command_poller(None))
    _run_concurrent(lambda i: runner._start_watchdog_thread())
    time.sleep(0.1)
    assert len(loops) == 2                    # one poller + one watchdog


def test_confirm_and_signal_ctx_concurrent_no_keyerror():
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    runner._signal_ctx = {}
    runner._confirm_tokens = {}

    def work(n):
        for j in range(300):
            runner._park_signal_ctx(f"a{n}-{j}", {"x": j})
            runner._signal_ctx.pop(f"a{n}-{j}", None)
            token = runner.request_confirm("pause")
            runner.cancel_confirm(token)

    _run_concurrent(work, n=8)
    assert len(runner._signal_ctx) <= 256
    assert len(runner._confirm_tokens) <= 64


def test_dispatch_worker_start_failure_answers(monkeypatch):
    from goldenswing.execution import mt5_runner as mr
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    runner._command_ack_after_s = float("inf")
    replies = []
    runner._reply_command = (
        lambda result, command=None, chat_id=None:
        replies.append(result.text))

    class Journal:
        def log_note(self, text):
            pass

    runner.journal = Journal()
    runner._resolve_command_line = lambda upd, router: "/status"

    class Boom:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(mr.threading, "Thread", Boom)

    class Router:
        aliases = {}  # noqa: RUF012 - test fake
        owner_chat_id = 12345
        owner_user_id = 12345

    # Owner update: ack/busy/error replies are owner-only (tg4b);
    # a stranger (or unconfigured router) gets silence by design.
    upd = {"message": {"chat": {"id": 12345, "type": "private"},
                       "from": {"id": 12345}, "text": "/status"}}
    runner._dispatch_command_with_ack(upd, None, Router())
    assert replies and "could not start" in replies[0]
