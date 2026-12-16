"""Concurrency round4 slice B audit: queues, dispatch, telegram
sending, runner command handling, duplicate dispatch, ordering,
backpressure.  Degenerate shapes only: double-submit, out-of-order
completion, queue full/empty, shutdown with pending, exception in
worker, duplicate callbacks."""
import io
import json
import threading
import time
from types import SimpleNamespace

import pytest


def _journal():
    notes = []
    return SimpleNamespace(
        notes=notes,
        log_note=lambda *a, **kw: notes.append(a[0] if a else kw),
        log_open=lambda **kw: notes.append(("open", kw)),
        log_skip=lambda **kw: notes.append(("skip", kw)))


def _upd(text="/status", update_id=1):
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        "chat": {"id": 12345, "type": "private"},
                        "from": {"id": 12345}, "text": text}}


# ------------------------------------------------------------ poll dedupe
def _mt5_poller(batch, offset=10):
    from goldenswing.execution.mt5_runner import MT5Runner
    r = object.__new__(MT5Runner)
    r.cfg = SimpleNamespace(poll_commands=True,
                            poll_interval_seconds=0)
    r._last_poll = 0.0
    r._tg_offset = offset
    r._tg_synced = True
    r.journal = _journal()
    r._telegram_available = lambda: True
    r._tg_api = lambda m, p: {"ok": True, "result": batch}
    r._record_poll_success = lambda: None
    r._record_poll_failure = lambda e: None
    r._count_poll = lambda n: None
    r._report_first_poll = lambda n=0: None
    r._get_command_router = lambda: object()
    r._command_context = lambda: object()
    dispatched = []
    r._dispatch_command_with_ack = \
        lambda upd, ctx, router: dispatched.append(upd["update_id"])
    r._handle_callback_query = \
        lambda upd, stats: dispatched.append(upd["update_id"])
    return r, dispatched


def test_poll_duplicate_and_out_of_order_updates_dispatch_once():
    # Duplicate id in one batch + an id already confirmed by the
    # offset + out-of-order ids: the offset must never rewind
    # (redelivery = duplicate dispatch of a mutating command).
    batch = [_upd(update_id=12), _upd(update_id=11),
             _upd(update_id=12), _upd(update_id=9)]
    r, dispatched = _mt5_poller(batch, offset=10)
    r._poll_telegram_commands_inner()
    assert dispatched == [11, 12]
    assert r._tg_offset == 13


def test_poll_batch_is_bounded_backpressure():
    # getUpdates contract is <=100; a proxy/fake handing back a
    # huge batch must not spawn unbounded command workers in one
    # poll — the rest stays unconfirmed for the next poll.
    batch = [_upd(update_id=i) for i in range(20, 20 + 151)]
    r, dispatched = _mt5_poller(batch, offset=20)
    r._poll_telegram_commands_inner()
    assert len(dispatched) == 100
    assert dispatched == list(range(20, 120))
    assert r._tg_offset == 120


def test_oanda_poll_duplicate_and_out_of_order(monkeypatch):
    import requests

    from goldenswing.execution.runner import LiveRunner
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("GS_TELEGRAM_POLL", "1")
    batch = [_upd(update_id=12), _upd(update_id=11),
             _upd(update_id=12), _upd(update_id=9)]
    monkeypatch.setattr(
        requests, "get",
        lambda url, params=None, timeout=None: SimpleNamespace(
            json=lambda: {"ok": True, "result": batch}))
    r = object.__new__(LiveRunner)
    r._tg_offset = 10
    r.journal = _journal()
    dispatched = []
    r._dispatch_command = lambda upd: dispatched.append(
        upd["update_id"])
    r._poll_telegram()
    assert dispatched == [11, 12]
    assert r._tg_offset == 13


# ------------------------------------------------------- command workers
def _dispatch_runner(router):
    from goldenswing.execution.mt5_runner import MT5Runner
    r = object.__new__(MT5Runner)
    r.journal = _journal()
    r._command_ack_after_s = 0.01
    r._command_latency = None
    r._tg_api = lambda m, p: {"ok": True}
    replies = []
    r._reply_command = lambda result, command=None, chat_id=None: \
        replies.append(getattr(result, "text", None))
    return r, replies


def test_command_workers_bounded_busy_reply_not_unbounded_threads():
    entered = []
    release = threading.Event()

    class Router:
        aliases = {}  # noqa: RUF012 - test fake
        # Busy replies are owner-only (tg4b): the fake router must
        # carry the owner ids _upd sends from, as the real one does.
        owner_chat_id = 12345
        owner_user_id = 12345

        def dispatch(self, upd, ctx):
            entered.append(upd["update_id"])
            release.wait(5)
            return SimpleNamespace(text="ok"), 12345

    r, replies = _dispatch_runner(Router())
    ctx = SimpleNamespace(feed_status=None, last_price=None,
                          last_bar_time=None, live_positions=[],
                          pending_orders=[])
    try:
        for i in range(12):
            r._dispatch_command_with_ack(
                _upd(update_id=i), ctx, Router())
        # Bounded: at most 8 handlers in flight; the rest got an
        # honest busy reply instead of a 9th..12th thread.
        assert len(entered) <= 8
        busy = [t for t in replies if t and "busy" in t.lower()]
        assert len(busy) == 12 - len(entered)
    finally:
        release.set()
    deadline = time.time() + 5
    while time.time() < deadline and len(replies) < 12:
        time.sleep(0.02)
    assert len(replies) == 12


def test_command_worker_reply_exception_is_not_silent_thread_death():
    class Router:
        aliases = {}  # noqa: RUF012 - test fake

        def dispatch(self, upd, ctx):
            return SimpleNamespace(text="ok"), 12345

    r, _replies = _dispatch_runner(Router())

    def boom(result, command=None, chat_id=None):
        raise RuntimeError("reply exploded")

    r._reply_command = boom
    errors = []
    old_hook = threading.excepthook
    threading.excepthook = lambda args: errors.append(args)
    try:
        r._dispatch_command_with_ack(_upd(), SimpleNamespace(),
                                     Router())
        time.sleep(0.3)
    finally:
        threading.excepthook = old_hook
    assert errors == []
    assert any("reply" in str(n) for n in r.journal.notes)


# ------------------------------------------------- duplicate sender retry
def test_send_alert_internal_typeerror_does_not_resend():
    from goldenswing.execution.mt5_runner import MT5Runner
    calls = []

    class Sender:
        mode = "live"

        def send_text(self, text, silent=False, reply_markup=None,
                      mirror=False):
            calls.append(text)
            # Delivered, THEN an internal TypeError: the legacy
            # fallback used to send the whole alert a second time.
            raise TypeError("internal sender bug")

    r = object.__new__(MT5Runner)
    r.senders = [Sender()]
    r.journal = _journal()
    failures = []
    r._note_tg_failure = failures.append
    r._send_alert("MT5 FILL x")
    assert calls == ["MT5 FILL x"]
    assert failures


def test_sender_call_internal_typeerror_does_not_resend():
    from goldenswing.execution.mt5_runner import MT5Runner
    calls = []

    class Sender:
        chat_id = "12345"

        def send_text(self, text, silent=False, reply_markup=None,
                      chat_id=None):
            calls.append(text)
            raise TypeError("internal sender bug")

    with pytest.raises(TypeError):
        MT5Runner._sender_call(
            Sender(), "send_text", ("hi",),
            {"silent": True, "reply_markup": None}, chat_id=12345)
    assert calls == ["hi"]


def test_sender_call_legacy_signature_filtered_once():
    from goldenswing.execution.mt5_runner import MT5Runner
    calls = []

    class Legacy:
        chat_id = "12345"

        def send_text(self, text, reply_markup=None):
            calls.append((text, reply_markup))
            return SimpleNamespace(delivered=True, detail="ok")

    res = MT5Runner._sender_call(
        Legacy(), "send_text", ("hi",),
        {"silent": True, "reply_markup": {"k": 1}}, chat_id=12345)
    assert res.delivered
    assert calls == [("hi", {"k": 1})]


# ---------------------------------------------------- duplicate callbacks
def _callback_handler(place):
    from goldenswing.execution.callbacks import ExecutionCallbackHandler
    from goldenswing.execution.executor import OrderResult
    from goldenswing.execution.risk import gold_spec

    class Exec:
        def account_state(self):
            return SimpleNamespace(balance=10_000.0, currency="USD")

        def open_risk(self, spec):
            return 0.0, 0

        def positions(self, symbol=None):
            return []

        def place_order(self, request):
            return place(request)

    guards = SimpleNamespace(
        check_new_trade=lambda **kw: SimpleNamespace(
            allowed=True, reason=""))
    h = ExecutionCallbackHandler(
        executor=Exec(), paper_executor=Exec(), guards=guards,
        spec=gold_spec(), journal=_journal(), risk_pct=0.01)
    alert = SimpleNamespace(
        alert_id="A1", instrument="XAUUSD", mode="swing",
        direction=1, direction_label="LONG", entry_ref=2000.0,
        invalidation=1990.0, targets=[2030.0], atr=10.0,
        bar_index=5, kind="continuation", score=80.0, factors=[])
    return h, alert, OrderResult


def test_duplicate_execute_tap_places_one_order():
    from goldenswing.alerts.callbacks import AlertAction
    orders = []

    def place(req):
        orders.append(req)
        from goldenswing.execution.executor import OrderResult
        return OrderResult(True, ticket=1, price=2000.0,
                           volume=req.volume)

    h, alert, _ = _callback_handler(place)
    first = h.handle(AlertAction.EXECUTE, alert)
    second = h.handle(AlertAction.EXECUTE, alert)
    assert "EXECUTE" in first
    assert len(orders) == 1
    assert "already" in second.lower()


def test_concurrent_execute_taps_place_one_order():
    from goldenswing.alerts.callbacks import AlertAction
    from goldenswing.execution.executor import OrderResult
    orders = []
    release = threading.Event()

    def place(req):
        orders.append(req)
        release.wait(5)
        return OrderResult(True, ticket=1, price=2000.0,
                           volume=req.volume)

    h, alert, _ = _callback_handler(place)
    results = []
    t = threading.Thread(
        target=lambda: results.append(
            h.handle(AlertAction.EXECUTE, alert)))
    t.start()
    deadline = time.time() + 5
    while not orders and time.time() < deadline:
        time.sleep(0.01)
    second = h.handle(AlertAction.EXECUTE, alert)
    release.set()
    t.join(5)
    assert len(orders) == 1
    assert "already" in second.lower()


def test_execute_retry_after_refusal_still_places():
    from goldenswing.alerts.callbacks import AlertAction
    from goldenswing.execution.executor import OrderResult
    attempts = []

    def place(req):
        attempts.append(req)
        if len(attempts) == 1:
            return OrderResult(False, message="broker refused")
        return OrderResult(True, ticket=2, price=2000.0,
                           volume=req.volume)

    h, alert, _ = _callback_handler(place)
    assert "refused" in h.handle(AlertAction.EXECUTE, alert)
    assert "EXECUTE" in h.handle(AlertAction.EXECUTE, alert)
    assert len(attempts) == 2


# ------------------------------------------------------- alert dispatch
def test_alert_sender_baseexception_does_not_block_other_senders():
    from goldenswing.alerts.service import AlertService
    from goldenswing.golden.detector import GoldenSignal
    sent = []

    class Bad:
        channel = "bad"
        mode = "live"

        def send(self, alert):
            raise SystemExit("sender died")

    class Good:
        channel = "good"
        mode = "live"

        def send(self, alert):
            sent.append(alert.alert_id)
            return SimpleNamespace(delivered=True, detail="ok",
                                   mode="live", channel="good")

    svc = AlertService([Bad(), Good()], cooldown_bars=24,
                       chart_renderer=lambda *a, **kw: b"png")
    signal = GoldenSignal(
        index=5, timestamp="2026-10-10T05:00:00Z", direction=1,
        score=80.0, kind="continuation", factors=[],
        entry_zone=(1995.0, 2005.0), entry_ref=2000.0,
        invalidation=1990.0, targets=[2030.0], atr=10.0)
    alert = svc.process(None, None, signal)
    assert alert is not None
    assert len(sent) == 1
    assert [r.delivered for r in alert.send_results] == [False, True]


# --------------------------------------------------------- mt5 isolated
def test_worker_client_junk_timeout_sanitized():
    from goldenswing.execution.mt5_isolated import _WorkerClient
    client = _WorkerClient()
    seen = {}
    client._ensure_worker = lambda: None
    client._request = lambda m, a, timeout, feed_cfg=None: \
        seen.setdefault("timeout", timeout)
    for junk in (float("nan"), float("inf"), -5, True, "5", 0):
        seen.clear()
        client.call("feed.tick", {}, timeout=junk)
        assert seen["timeout"] == 10.0  # per-method default


def test_worker_client_line_queue_bounded(monkeypatch):
    import goldenswing.execution.mt5_isolated as iso
    hello = json.dumps({"id": 1, "ok": True, "result": {}}) + "\n"
    release = threading.Event()

    class Stdout:
        def __init__(self):
            self.n = 0

        def readline(self, size=-1):
            # Mirror BufferedReader.readline(size): the reader
            # thread passes the exec6a line cap (_MAX_LINE + 1);
            # a no-arg fake raised TypeError there, which the
            # reader reported as EOF and hello died as
            # NativeCallKilled before the queue ever filled.
            self.n += 1
            if self.n == 1:
                line = hello.encode()
            elif self.n <= 5001:
                line = b"stray worker print\n"
            else:
                release.wait(5)
                line = b""
            return line[:size] if size >= 0 else line

    proc = SimpleNamespace(
        stdout=Stdout(), stdin=io.BytesIO(), pid=4242,
        poll=lambda: None, kill=lambda: None,
        terminate=lambda: None)
    monkeypatch.setattr(iso.subprocess, "Popen",
                        lambda *a, **kw: proc)
    client = iso._WorkerClient()
    client._spawn()
    deadline = time.time() + 5
    while time.time() < deadline and client._lines.qsize() < 1024:
        time.sleep(0.02)
    time.sleep(0.2)  # let the reader try to overfill
    try:
        assert client._lines.maxsize > 0
        assert client._lines.qsize() <= client._lines.maxsize
    finally:
        release.set()
        client.stop()  # abandon the blocked reader; no leak


def test_worker_client_stop_unblocks_pending_call():
    from goldenswing.execution.mt5_isolated import _WorkerClient
    client = _WorkerClient()
    terminated = threading.Event()
    proc = SimpleNamespace(
        pid=4242, poll=lambda: None,
        terminate=lambda: terminated.set(),
        kill=lambda: terminated.set(),
        wait=lambda timeout=None: 0)
    client._proc = proc

    def pending_call():
        with client._lock:  # an in-flight call holds the lock
            terminated.wait(10)

    holder = threading.Thread(target=pending_call)
    holder.start()
    time.sleep(0.1)
    stopper = threading.Thread(target=client.stop)
    stopper.start()
    stopper.join(3)
    try:
        assert not stopper.is_alive(), "stop wedged behind pending call"
        assert terminated.is_set()
    finally:
        terminated.set()
        holder.join(3)
        stopper.join(3)


# ------------------------------------------------------------ backtest
def test_backtest_deliver_before_next_job_can_start(tmp_path):
    from goldenswing.alerts import commands as cmd
    cmd.reset_backtest_jobs_for_tests()
    cmd.set_backtest_runner_for_tests(lambda job: {})
    seen = {}

    def deliver(result):
        if "busy" in seen:
            return  # pre-fix the second job delivers too: once only
        job, busy = cmd.start_backtest_job(
            ctx, days=1, playbook=None, drop_back=False,
            d1_stale=False)
        seen["busy"] = busy
        seen["job"] = job

    ctx = SimpleNamespace(reports_dir=tmp_path, deliver=deliver)
    try:
        job, busy = cmd.start_backtest_job(
            ctx, days=1, playbook=None, drop_back=False,
            d1_stale=False)
        assert busy is None
        job.thread.join(5)
        # During delivery the finished job still owns the slot:
        # a new run cannot start and deliver out of order.
        assert seen["busy"] == "already running"
        assert seen["job"] is None
    finally:
        cmd.set_backtest_runner_for_tests(None)
        cmd.reset_backtest_jobs_for_tests()


def test_backtest_worker_baseexception_reports_failure(tmp_path):
    from goldenswing.alerts import commands as cmd
    cmd.reset_backtest_jobs_for_tests()

    def runner(job):
        raise SystemExit("worker died")

    cmd.set_backtest_runner_for_tests(runner)
    delivered = []
    ctx = SimpleNamespace(reports_dir=tmp_path,
                          deliver=delivered.append)
    try:
        job, busy = cmd.start_backtest_job(
            ctx, days=1, playbook=None, drop_back=False,
            d1_stale=False)
        assert busy is None
        job.thread.join(5)
        assert job.status == "failed"
        assert delivered and "failed" in delivered[0].text.lower()
    finally:
        cmd.set_backtest_runner_for_tests(None)
        cmd.reset_backtest_jobs_for_tests()


# ------------------------------------------------------------- RW lock
def _writer_acquires(lock, timeout=2.0):
    got = threading.Event()

    def run():
        with lock.write():
            got.set()

    t = threading.Thread(target=run)
    t.start()
    t.join(timeout)
    return got.is_set()


def test_rwlock_ctx_reuse_no_phantom_readers():
    from goldenswing.execution.mt5_runner import _CommandRWLock
    lock = _CommandRWLock()
    read_ctx = lock.read()
    write_ctx = lock.write()
    with read_ctx, write_ctx:  # reader->writer upgrade
        pass
    with write_ctx:  # reused ctx, plain writer this time
        pass
    assert _writer_acquires(lock)


def test_rwlock_double_exit_no_phantom():
    from goldenswing.execution.mt5_runner import _CommandRWLock
    lock = _CommandRWLock()
    ctx = lock.read()
    ctx.__enter__()
    ctx.__exit__()
    ctx.__exit__()  # degenerate double-exit must not corrupt counts
    assert _writer_acquires(lock)


def test_rwlock_writers_fifo_order():
    from goldenswing.execution.mt5_runner import _CommandRWLock
    lock = _CommandRWLock()
    order = []
    with lock.read():
        threads = []
        for i in range(4):
            def run(i=i):
                with lock.write():
                    order.append(i)
            t = threading.Thread(target=run)
            t.start()
            threads.append(t)
            time.sleep(0.05)  # queue in order 0,1,2,3
    for t in threads:
        t.join(5)
    assert order == [0, 1, 2, 3]


# -------------------------------------------------------- alerts bound
def test_live_runner_alerts_dict_bounded():
    from goldenswing.execution.runner import LiveRunner
    r = object.__new__(LiveRunner)
    r.cfg = SimpleNamespace(instrument="XAUUSD", mode="swing",
                            auto_execute=False)
    r._alerts = {f"old{i}": object() for i in range(300)}
    alert = SimpleNamespace(alert_id="new")
    r.service = SimpleNamespace(
        process=lambda *a, **kw: alert)
    r.handler = SimpleNamespace(register_context=lambda *a, **kw: None)
    r._emit_alert(None, SimpleNamespace(
                      last_structure_event=None),
                  SimpleNamespace(kind='continuation'), None, None)
    assert len(r._alerts) <= 256
    assert "new" in r._alerts
