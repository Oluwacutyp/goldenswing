"""win7b: threading/dispatch/concurrency races (new variants).

Deterministic: events/barriers, timeouts only as fail-safes.
Scratch only: tmp_path, fake executors/workers, loopback port 0.
"""
import threading
import time
from types import SimpleNamespace

import pytest


def _journal(log_open=None, log_skip=None):
    notes = []
    return SimpleNamespace(
        notes=notes,
        log_note=lambda *a, **kw: notes.append(a[0] if a else kw),
        log_open=log_open or (lambda **kw: notes.append(("open", kw))),
        log_skip=log_skip or (lambda **kw: notes.append(("skip", kw))))


def _alert(alert_id="A1"):
    return SimpleNamespace(
        alert_id=alert_id, instrument="XAUUSD", mode="swing",
        direction=1, direction_label="LONG", entry_ref=2000.0,
        invalidation=1990.0, targets=[2030.0], atr=10.0,
        bar_index=5, kind="continuation", score=80.0, factors=[])


def _handler(executor, journal=None, guards=None):
    from goldenswing.execution.callbacks import ExecutionCallbackHandler
    from goldenswing.execution.risk import gold_spec
    guards = guards or SimpleNamespace(
        check_new_trade=lambda **kw: SimpleNamespace(
            allowed=True, reason=""))
    return ExecutionCallbackHandler(
        executor=executor, paper_executor=executor, guards=guards,
        spec=gold_spec(), journal=journal or _journal(), risk_pct=0.01)


class _Exec:
    def __init__(self, place=None):
        self._place = place
        self.orders = []

    def account_state(self):
        return SimpleNamespace(balance=10_000.0, currency="USD")

    def open_risk(self, spec):
        return 0.0, 0

    def positions(self, symbol=None):
        return list(self.orders)

    def place_order(self, request):
        if self._place is not None:
            return self._place(self, request)
        return _fill(self, request)


def _fill(ex, req):
    from goldenswing.execution.executor import OrderResult
    ex.orders.append(req)
    return OrderResult(True, ticket=1, price=2000.0, volume=req.volume)


# ------------------------------------------ forged snapshot marker (lying)
def test_forged_snapshot_marker_flipping_alert_places_once():
    """An alert carrying _gs_snapshot=True bypassed snapshotting:
    flipping alert_id/instrument minted a fresh claim key per tap
    and the order carried a different identity than the claim."""
    from goldenswing.alerts.callbacks import AlertAction

    class Flipping:
        _gs_snapshot = True

        def __init__(self):
            self.reads = 0
            self.mode = "swing"
            self.direction = 1
            self.direction_label = "LONG"
            self.entry_ref = 2000.0
            self.invalidation = 1990.0
            self.targets = [2030.0]
            self.atr = 10.0
            self.bar_index = 5
            self.kind = "continuation"
            self.score = 80.0
            self.factors = []

        @property
        def alert_id(self):
            self.reads += 1
            return f"A{self.reads}"

        @property
        def instrument(self):
            return "XAUUSD" if self.reads <= 1 else "EURUSD"

    ex = _Exec()
    handler = _handler(ex)
    alert = Flipping()
    first = handler.handle(AlertAction.EXECUTE, alert)
    second = handler.handle(AlertAction.EXECUTE, alert)
    assert len(ex.orders) == 1, (first, second)
    assert ex.orders[0].symbol == "XAUUSD"
    assert "duplicate" in second


# --------------------------------- pre-send collaborator exception paths
def test_account_state_raise_is_refusal_and_retry_places():
    """account_state raising propagated out of handle() — no reply
    text for the tap. Pre-send: honest refusal, claim released."""
    from goldenswing.alerts.callbacks import AlertAction

    ex = _Exec()
    calls = [0]
    real = ex.account_state

    def flaky():
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("mt5 pipe down")
        return real()

    ex.account_state = flaky
    handler = _handler(ex)
    text = handler.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in text and not ex.orders
    text2 = handler.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, text2


def test_open_risk_raise_is_refusal_and_retry_places():
    from goldenswing.alerts.callbacks import AlertAction

    ex = _Exec()
    calls = [0]

    def flaky(spec):
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("positions read died")
        return 0.0, 0

    ex.open_risk = flaky
    handler = _handler(ex)
    text = handler.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in text and not ex.orders
    handler.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1


def test_guard_raise_is_refusal_and_retry_places():
    from goldenswing.alerts.callbacks import AlertAction

    ex = _Exec()
    calls = [0]

    def check(**kw):
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("guard store unreadable")
        return SimpleNamespace(allowed=True, reason="")

    handler = _handler(ex, guards=SimpleNamespace(check_new_trade=check))
    text = handler.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in text and not ex.orders
    handler.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1


def test_flipping_journal_property_refusal_still_answers():
    """_refuse re-read self.journal: a journal property flipping to
    a raising second read crashed the refusal path itself."""
    from goldenswing.alerts.callbacks import AlertAction
    from goldenswing.execution.callbacks import ExecutionCallbackHandler
    from goldenswing.execution.risk import gold_spec

    good = _journal()
    reads = [0]

    class Handler(ExecutionCallbackHandler):
        @property
        def journal(self):
            reads[0] += 1
            if reads[0] > 1:
                raise RuntimeError("journal swapped mid-placement")
            return good

        @journal.setter
        def journal(self, value):
            self._journal_value = value

    ex = _Exec()
    handler = Handler(
        executor=ex, paper_executor=ex,
        guards=SimpleNamespace(check_new_trade=lambda **kw:
                               SimpleNamespace(allowed=True, reason="")),
        spec=gold_spec(), journal=good, risk_pct=0.01)
    bad = _alert()
    bad.direction = 0
    text = handler.handle(AlertAction.EXECUTE, bad)
    assert "refused" in text and not ex.orders
    assert good.notes, "refusal note must land in the snapshot journal"


def test_mutated_risk_pct_unprintable_refuses_named():
    """Mutated risk_pct whose __str__ raises crashed the refusal
    f-string instead of refusing named."""
    from goldenswing.alerts.callbacks import AlertAction

    class Unprintable:
        def __str__(self):
            raise RuntimeError("no str for you")

    ex = _Exec()
    handler = _handler(ex)
    handler.risk_pct = Unprintable()
    text = handler.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in text and "risk_pct" in text and not ex.orders


# ------------------------------------------------------- router dispatch
def _router(handler, **kw):
    from goldenswing.alerts.commands import CommandRouter
    return CommandRouter(owner_chat_id="12345", owner_user_id="12345",
                         registry={"/status": ("s", handler)}, **kw)


def _upd(text="/status"):
    return {"message": {"chat": {"id": 12345}, "from": {"id": 12345},
                        "text": text}}


def test_handler_baseexception_is_failed_reply_not_crash():
    """A handler raising SystemExit (collaborator death shape)
    propagated through dispatch and killed the poll/worker loop."""
    from goldenswing.alerts.commands import CommandContext

    def handler(ctx, args):
        raise SystemExit(3)

    result, chat = _router(handler).dispatch(_upd(), CommandContext())
    assert result is not None and "failed" in result.text
    assert chat == "12345"


def test_on_denied_baseexception_never_raises_into_dispatch():
    from goldenswing.alerts.commands import CommandContext, CommandResult

    def denied(chat_id, sender, text):
        raise SystemExit(3)

    router = _router(lambda ctx, args: CommandResult(text="ok"),
                     on_denied=denied)
    stranger = {"message": {"chat": {"id": 999}, "from": {"id": 999},
                            "text": "/status"}}
    assert router.dispatch(stranger, CommandContext()) == (None, None)


def test_call_sender_once_signature_baseexception_calls_once():
    """inspect.signature raising SystemExit via a lying
    __signature__ propagated and the sender never ran; an
    unreadable signature must call full, exactly once."""
    from goldenswing.alerts.commands import call_sender_once

    sent = []

    class Sender:
        @property
        def __signature__(self):
            raise SystemExit(3)

        def __call__(self, **kw):
            sent.append(kw)
            return "sent"

    out = call_sender_once(Sender(), (), {"chat_id": "12345", "text": "hi"},
                           required=("chat_id",))
    assert out == "sent"
    assert sent == [{"chat_id": "12345", "text": "hi"}]


def test_call_sender_once_str_args_never_unpack_chars():
    """args as a bare string unpacked into per-char arguments."""
    from goldenswing.alerts.commands import call_sender_once

    sent = []
    with pytest.raises(TypeError):
        call_sender_once(lambda *a: sent.append(a), "abc", {})
    assert sent == []


def test_concurrent_duplicate_registration_one_wins(monkeypatch):
    """command() check-then-set raced: two threads registering the
    same name both passed `in` and the second shadowed the first."""
    from goldenswing.alerts import commands

    entered = [0]
    both_in = threading.Event()
    count_lock = threading.Lock()

    class SlowContains(dict):
        def __contains__(self, key):
            # Model the race window deterministically: both
            # registrants observe "absent" before either stores.
            # Capture the observed state at entry: in the racy
            # interleaving both observe "absent"; serialized, the
            # second entrant observes the first registration.
            observed = dict.__contains__(self, key)
            with count_lock:
                entered[0] += 1
                if entered[0] >= 2:
                    both_in.set()
            both_in.wait(1.0)
            return observed

    monkeypatch.setattr(commands, "COMMANDS", SlowContains())
    outcomes = []

    def register(tag):
        try:
            commands.command("/win7b_probe", tag)(lambda ctx, a: None)
            outcomes.append("ok")
        except ValueError:
            outcomes.append("dup")

    threads = [threading.Thread(target=register, args=(t,))
               for t in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(outcomes) == ["dup", "ok"], outcomes
    assert len(commands.COMMANDS) == 1


# ------------------------------------------------------------- backtest
def _bt_ctx(tmp_path, **kw):
    from goldenswing.alerts.commands import CommandContext
    return CommandContext(reports_dir=tmp_path, **kw)


def test_backtest_thread_start_failure_honest_reply(tmp_path,
                                                     monkeypatch):
    """thread.start() raising freed the slot (win6b) but still
    propagated — the /backtest tap got no reply at all."""
    from goldenswing.alerts import commands

    commands.reset_backtest_jobs_for_tests()
    commands.set_backtest_runner_for_tests(lambda job: {})
    real_thread = threading.Thread

    class DeadThread(real_thread):
        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(commands.threading, "Thread", DeadThread)
    try:
        result = commands.start_backtest_from_args(
            _bt_ctx(tmp_path), ["5"], drop_back=False)
        assert "failed" in result.text.lower() \
            or "could not start" in result.text.lower(), result.text
        assert not commands._BACKTEST_JOBS, "slot must be freed"
    finally:
        commands.set_backtest_runner_for_tests(None)
        commands.reset_backtest_jobs_for_tests()


def test_backtest_reports_dir_is_file_honest_reply(tmp_path):
    """reports_dir pointing at a file: mkdir raised out of the
    command instead of an honest refusal."""
    from goldenswing.alerts import commands

    commands.reset_backtest_jobs_for_tests()
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    ctx = _bt_ctx(blocker)
    result = commands.start_backtest_from_args(ctx, ["5"],
                                               drop_back=False)
    assert "failed" in result.text.lower() \
        or "could not" in result.text.lower(), result.text
    assert not commands._BACKTEST_JOBS


def test_backtest_reports_dir_read_once(tmp_path):
    """ctx.reports_dir read twice (bool, then Path): a flipping
    property sent the job to the second directory."""
    from goldenswing.alerts import commands
    from goldenswing.alerts.commands import CommandContext

    first = tmp_path / "first"
    second = tmp_path / "second"
    reads = [0]

    class Ctx(CommandContext):
        @property
        def reports_dir(self):
            reads[0] += 1
            return first if reads[0] == 1 else second

        @reports_dir.setter
        def reports_dir(self, value):
            pass

    commands.reset_backtest_jobs_for_tests()
    done = threading.Event()
    commands.set_backtest_runner_for_tests(
        lambda job: (done.set(), {})[1])
    try:
        job, busy = commands.start_backtest_job(
            Ctx(), days=5, playbook=None, drop_back=False,
            d1_stale=False)
        assert busy is None and job is not None
        assert job.out_dir == first, job.out_dir
        assert done.wait(10)
    finally:
        commands.set_backtest_runner_for_tests(None)
        commands.reset_backtest_jobs_for_tests()


def test_backtest_deliver_baseexception_contained(tmp_path):
    """deliver raising SystemExit killed the worker thread after
    the report was written; delivery failure must be contained
    and the slot still released."""
    from goldenswing.alerts import commands

    commands.reset_backtest_jobs_for_tests()
    commands.set_backtest_runner_for_tests(lambda job: {})

    def deliver(result):
        raise SystemExit(3)

    ctx = _bt_ctx(tmp_path, deliver=deliver)
    thread_errors = []
    real_hook = threading.excepthook
    threading.excepthook = lambda args: thread_errors.append(args)
    try:
        job, busy = commands.start_backtest_job(
            ctx, days=5, playbook=None, drop_back=False,
            d1_stale=False)
        assert busy is None
        job.thread.join(10)
        assert not job.thread.is_alive()
        deadline = time.monotonic() + 10
        while commands._BACKTEST_JOBS and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not commands._BACKTEST_JOBS
        assert job.status == "done"
        assert not thread_errors, thread_errors
    finally:
        threading.excepthook = real_hook
        commands.set_backtest_runner_for_tests(None)
        commands.reset_backtest_jobs_for_tests()


# ---------------------------------------------------------- terminal srv
def _terminal():
    from goldenswing.charts.terminal_server import TerminalServer
    return TerminalServer(provider=object(), host="127.0.0.1", port=0)


def test_terminal_thread_start_failure_stop_never_hangs(monkeypatch):
    """Thread.start() raising left _thread set: stop() then called
    shutdown() on a serve_forever that never ran — blocked forever
    holding the lifecycle lock."""
    from goldenswing.charts import terminal_server as ts

    server = _terminal()
    real_thread = ts.Thread

    class DeadThread(real_thread):
        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(ts, "Thread", DeadThread)
    with pytest.raises(RuntimeError):
        server.start()
    monkeypatch.setattr(ts, "Thread", real_thread)
    stopper = threading.Thread(target=server.stop, daemon=True)
    stopper.start()
    stopper.join(5)
    assert not stopper.is_alive(), "stop() hung on never-started serve"
    # And the server can still start cleanly afterwards.
    server.start()
    try:
        assert server.running
    finally:
        server.stop()


def test_terminal_slots_are_per_server_not_class_shared():
    """_slots was a class attribute: saturating one terminal
    starved every other terminal in the process."""
    one, two = _terminal(), _terminal()
    try:
        held = 0
        while one._httpd._slots.acquire(blocking=False):
            held += 1
        assert held == 32
        served = threading.Event()
        two._httpd.process_request_thread = \
            lambda req, addr: served.set()
        request = SimpleNamespace(close=lambda: None)
        two._httpd.process_request(request, ("127.0.0.1", 1))
        assert served.wait(5), \
            "second server dropped a connection: slots class-shared"
    finally:
        one.stop()
        two.stop()


def test_terminal_process_request_baseexception_releases_slot(
        monkeypatch):
    """super().process_request raising BaseException leaked the
    handler slot (only Exception released it) — 32 leaks and the
    terminal refuses every connection for process life."""
    from goldenswing.charts import terminal_server as ts

    server = _terminal()
    try:
        server._httpd._slots = threading.BoundedSemaphore(1)

        def boom(self, request, client_address):
            raise KeyboardInterrupt

        monkeypatch.setattr(ts.ThreadingHTTPServer, "process_request",
                            boom)
        with pytest.raises(KeyboardInterrupt):
            server._httpd.process_request(
                SimpleNamespace(close=lambda: None), ("127.0.0.1", 1))
        assert server._httpd._slots.acquire(blocking=False), \
            "slot leaked on BaseException"
    finally:
        server.stop()


def test_terminal_stop_shutdown_failure_still_closes_and_restarts():
    """httpd.shutdown() raising left the socket unclosed and the
    thread reference set; restart then rebinds against a live
    socket. stop() must finish the lifecycle regardless."""
    server = _terminal()
    server.start()
    assert server.running
    closed = []
    real_close = server._httpd.server_close

    def bad_shutdown():
        raise RuntimeError("shutdown wedged")

    def spy_close():
        closed.append(1)
        real_close()

    server._httpd.shutdown = bad_shutdown
    server._httpd.server_close = spy_close
    server.stop()  # must not raise / wedge
    assert closed, "server_close never ran after shutdown failure"
    assert not server.running
    server.start()
    try:
        assert server.running
    finally:
        server.stop()


# ------------------------------------------------------ composed rehearsal
def test_composed_concurrent_taps_cancel_under_saturation():
    """Concurrent Execute/Skip/Paper/duplicate on a flipping alert
    + /cancel_pending while command workers are saturated:
    exactly one order, control dispatched."""
    from goldenswing.alerts.callbacks import AlertAction
    from goldenswing.execution import mt5_runner as mr

    entered = threading.Event()
    release = threading.Event()

    def slow_fill(ex, req):
        entered.set()
        assert release.wait(10)
        return _fill(ex, req)

    ex = _Exec(place=slow_fill)
    handler = _handler(ex)
    class Flipping:
        _gs_snapshot = True

        def __init__(self):
            self.reads = 0
            self.instrument = "XAUUSD"
            self.mode = "swing"
            self.direction = 1
            self.direction_label = "LONG"
            self.entry_ref = 2000.0
            self.invalidation = 1990.0
            self.targets = [2030.0]
            self.atr = 10.0
            self.bar_index = 5
            self.kind = "continuation"
            self.score = 80.0
            self.factors = []

        @property
        def alert_id(self):
            self.reads += 1
            return f"C{self.reads}"

    alert = Flipping()

    results = {}

    def tap(name, action):
        results[name] = handler.handle(action, alert)

    threads = [
        threading.Thread(target=tap, args=("execute",
                                           AlertAction.EXECUTE)),
    ]
    threads[0].start()
    assert entered.wait(10)
    others = [
        threading.Thread(target=tap, args=("skip", AlertAction.SKIP)),
        threading.Thread(target=tap, args=("paper", AlertAction.PAPER)),
        threading.Thread(target=tap, args=("dup", AlertAction.EXECUTE)),
    ]
    for t in others:
        t.start()

    # /cancel_pending under saturated command workers (read-only
    # use of the runner dispatch seam; no mt5_runner edits).
    runner = object.__new__(mr.MT5Runner)
    sem = threading.BoundedSemaphore(1)
    assert sem.acquire(blocking=False)
    runner._command_worker_sem = sem
    runner._command_rw_lock = mr._CommandRWLock()
    runner.journal = _journal()
    runner._command_latency = None
    dispatched = []
    router = SimpleNamespace(
        owner_chat_id="12345", owner_user_id="12345",
        registry={"/cancel_pending": object()},
        dispatch=lambda upd, ctx: (dispatched.append(upd)
                                   or (SimpleNamespace(text="ok"),
                                       "12345")))
    runner._resolve_command_line = lambda upd, r: "/cancel_pending"
    runner._reply_command = lambda *a, **kw: None
    runner._stamp_live_page_build = lambda: None
    upd = {"message": {"chat": {"id": 12345}, "from": {"id": 12345},
                       "text": "/cancel_pending"}}
    runner._dispatch_command_with_ack(upd, SimpleNamespace(), router)

    release.set()
    for t in threads + others:
        t.join(10)
        assert not t.is_alive()
    deadline = time.monotonic() + 10
    while not dispatched and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(ex.orders) == 1, results
    assert dispatched, "/cancel_pending dropped under saturation"
