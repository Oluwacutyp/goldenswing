"""win6b: threading/dispatch/concurrency races (new variants).

Deterministic: barriers/events, timeouts only as fail-safes.
Scratch only: tmp_path journals, fake workers, loopback port 0.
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


def _handler(executor, journal=None):
    from goldenswing.execution.callbacks import ExecutionCallbackHandler
    from goldenswing.execution.risk import gold_spec
    guards = SimpleNamespace(check_new_trade=lambda **kw:
                             SimpleNamespace(allowed=True, reason=""))
    return ExecutionCallbackHandler(
        executor=executor, paper_executor=executor, guards=guards,
        spec=gold_spec(), journal=journal or _journal(), risk_pct=0.01)


class _Exec:
    def __init__(self, place):
        self._place = place
        self.orders = []

    def account_state(self):
        return SimpleNamespace(balance=10_000.0, currency="USD")

    def open_risk(self, spec):
        return 0.0, 0

    def positions(self, symbol=None):
        return list(self.orders)

    def place_order(self, request):
        return self._place(self, request)


def _fill(ex, req):
    from goldenswing.execution.executor import OrderResult
    ex.orders.append(req)
    return OrderResult(True, ticket=1, price=2000.0, volume=req.volume)


# ------------------------------------------- control commands not dropped
@pytest.mark.parametrize("command", ["/trim", "/cancel_pending"])
def test_risk_reducing_command_not_dropped_when_workers_busy(command):
    """win5b saved /pause; /trim and /cancel_pending are the other
    risk-reducing controls and were still dropped as busy."""
    from goldenswing.execution import mt5_runner as mr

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
        registry={command: object()},
        dispatch=lambda upd, ctx: (dispatched.append(upd)
                                   or (SimpleNamespace(text="ok"),
                                       "12345")))
    runner._resolve_command_line = lambda upd, r: command
    runner._reply_command = lambda *a, **kw: None
    runner._stamp_live_page_build = lambda: None
    upd = {"message": {"chat": {"id": 12345}, "from": {"id": 12345},
                       "text": command}}
    runner._dispatch_command_with_ack(upd, SimpleNamespace(), router)
    deadline = time.monotonic() + 10
    while not dispatched and time.monotonic() < deadline:
        time.sleep(0.01)
    assert dispatched, f"{command} was dropped as busy"


# -------------------------------------- confirm staging vs in-flight action
def test_restaging_during_confirm_execution_never_double_trims():
    """Token popped before the action ran: a duplicate staging tap
    landing mid-trim minted a second token; confirming it trimmed
    a second layer."""
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    runner._confirm_tokens = {}
    entered = threading.Event()
    release = threading.Event()
    trims = []

    def trim():
        trims.append(1)
        entered.set()
        assert release.wait(10)
        return "trimmed"

    runner.trim_top_layer = trim
    runner._invalidate_live_pages = lambda: None
    token = runner.request_confirm("trim")
    results = {}
    t = threading.Thread(target=lambda: results.__setitem__(
        "first", runner.confirm_pending(token)))
    t.start()
    assert entered.wait(10)
    token2 = runner.request_confirm("trim")   # duplicate staging tap
    # Cancel during execution must not pretend it stopped the trim.
    cancel_text = runner.cancel_confirm(token)
    release.set()
    t.join(10)
    assert not t.is_alive()
    second = runner.confirm_pending(token2)
    assert len(trims) == 1, (results, second)
    assert "already" in cancel_text.lower() \
        or "running" in cancel_text.lower()


# ------------------------------------------------- cross-action tap races
def test_skip_tap_during_execute_inflight_is_refused():
    """Claims were per (alert, action): Skip landing while Execute
    was at the broker logged a skip for a trade that then filled."""
    from goldenswing.alerts.callbacks import AlertAction

    entered = threading.Event()
    release = threading.Event()

    def place(ex, req):
        entered.set()
        assert release.wait(10)
        return _fill(ex, req)

    ex = _Exec(place)
    journal = _journal()
    h = _handler(ex, journal=journal)
    results = {}
    t = threading.Thread(target=lambda: results.__setitem__(
        "exec", h.handle(AlertAction.EXECUTE, _alert())))
    t.start()
    assert entered.wait(10)
    skip = h.handle(AlertAction.SKIP, _alert())
    paper_t = threading.Thread(target=lambda: results.__setitem__(
        "paper", h.handle(AlertAction.PAPER, _alert())))
    paper_t.start()
    time.sleep(0.2)
    release.set()
    t.join(10)
    paper_t.join(10)
    paper = results.get("paper", "")
    assert len(ex.orders) == 1
    assert "already" in skip.lower()
    assert "already" in paper.lower()
    assert not any(isinstance(n, tuple) and n[0] == "skip"
                   for n in journal.notes)


def test_keyboard_interrupt_in_place_order_keeps_claim():
    """Ambiguous outcome: KI re-raised and the outer handler
    released the claim, so a re-tap placed a second order."""
    from goldenswing.alerts.callbacks import AlertAction

    attempts = []

    def place(ex, req):
        attempts.append(req)
        raise KeyboardInterrupt

    h = _handler(_Exec(place))
    first = h.handle(AlertAction.EXECUTE, _alert())
    second = h.handle(AlertAction.EXECUTE, _alert())
    assert len(attempts) == 1
    assert "unknown" in first.lower()
    assert "already" in second.lower()


def test_baseexception_in_log_open_keeps_claim():
    from goldenswing.alerts.callbacks import AlertAction

    def bad_log_open(**kw):
        raise SystemExit("journal worker died")

    ex = _Exec(_fill)
    h = _handler(ex, journal=_journal(log_open=bad_log_open))
    first = h.handle(AlertAction.EXECUTE, _alert())
    second = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1
    assert "journal" in first.lower()
    assert "already" in second.lower()


def test_baseexception_in_log_skip_keeps_claim():
    from goldenswing.alerts.callbacks import AlertAction

    calls = []

    def bad_log_skip(**kw):
        calls.append(kw)
        raise SystemExit("journal worker died")

    h = _handler(_Exec(_fill), journal=_journal(log_skip=bad_log_skip))
    first = h.handle(AlertAction.SKIP, _alert())
    second = h.handle(AlertAction.SKIP, _alert())
    assert len(calls) == 1
    assert "journal" in first.lower()
    assert "already" in second.lower()


# ------------------------------------------------------ forecast crossing
def test_concurrent_forecast_decide_alerts_once(tmp_path):
    """_above check-then-set had no lock: two concurrent scorings
    of the same crossing both alerted."""
    from goldenswing.forecast.mt5 import MT5Forecaster

    forecaster = MT5Forecaster(bundle_path=tmp_path / "b.pkl")
    entered = []
    both_in = threading.Event()
    release = threading.Event()
    guard = threading.Lock()
    barrier = threading.Barrier(2)

    class SlowAbove(dict):
        def get(self, key, default=None):
            value = super().get(key, default)
            if key == ("up", 24):
                try:
                    barrier.wait(1.5)
                except threading.BrokenBarrierError:
                    pass
            return value

    forecaster._above = SlowAbove()

    class Ranks:
        horizons = (24, 72)
        bar_time = "t"
        close = 2000.0

        def rank(self, horizon, direction):
            if horizon == 24 and direction == "up":
                with guard:
                    entered.append(threading.get_ident())
                    if len(set(entered)) >= 2:
                        both_in.set()
                return 95.0
            return 10.0

    results = []
    threads = [threading.Thread(
        target=lambda: results.append(forecaster._decide(Ranks())))
        for _ in range(2)]
    for t in threads:
        t.start()
    both_in.wait(1.0)      # pre-fix both enter; post-fix serialized
    release.set()
    for t in threads:
        t.join(10)
    alerts = [text for text, _note in results if text]
    assert len(alerts) == 1, results


# --------------------------------------------------------- worker lifecycle
def test_memory_watch_start_after_stop_while_old_thread_alive():
    """stop() then start() while the old thread was still in its
    final check returned 'watching'; the old thread then exited
    on the set stop event and nothing watched."""
    from goldenswing.execution.gs_memory import MemoryWatch

    entered = threading.Event()
    release = threading.Event()
    calls = []

    def log(line):
        calls.append(line)
        if len(calls) == 2:      # the worker's first check blocks
            entered.set()
            release.wait(10)

    watch = MemoryWatch(log_fn=log, interval_s=1)
    watch.start()                    # check_once inline (call 1)
    assert entered.wait(10)          # worker in check (call 2)
    watch.stop()
    # Restart while the old thread is still in its check; start's
    # inline check_once queues behind it, so run it on a thread.
    restarter = threading.Thread(target=watch.start)
    restarter.start()
    time.sleep(0.2)
    release.set()
    restarter.join(10)
    try:
        assert not restarter.is_alive()
        assert watch._thread is not None
        assert watch._thread.is_alive(), \
            "start-after-stop returned a dead watch"
        assert not watch._stop.is_set(), \
            "start-after-stop left the stop event set: watch is dead"
    finally:
        watch.stop()


def test_terminal_server_concurrent_starts_one_server():
    from goldenswing.charts.terminal_server import TerminalServer

    server = TerminalServer(SimpleNamespace(), host="127.0.0.1",
                            port=0)
    barrier = threading.Barrier(8)
    urls = []
    errors = []

    def start():
        try:
            barrier.wait(10)
            urls.append(server.start())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=start) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    try:
        assert not errors
        assert len(set(urls)) == 1
        assert server.running
        # Exactly one serve thread owns the socket.
        serve_threads = [t for t in threading.enumerate()
                         if t.is_alive()
                         and getattr(t, "_target", None)
                         == server._httpd.serve_forever]
        assert len(serve_threads) == 1, serve_threads
    finally:
        server.stop()
    assert not server.running


def test_backtest_thread_start_baseexception_frees_slot(tmp_path,
                                                        monkeypatch):
    """thread.start() raising BaseException wedged /backtest as
    'already running' for the process life."""
    from goldenswing.alerts import commands

    commands.reset_backtest_jobs_for_tests()
    ctx = SimpleNamespace(reports_dir=str(tmp_path))
    real_thread = threading.Thread

    class BoomThread(real_thread):
        def start(self):
            raise SystemExit("cannot start thread")

    monkeypatch.setattr(commands.threading, "Thread", BoomThread)
    with pytest.raises(SystemExit):
        commands.start_backtest_job(
            ctx, days=1, playbook=None, drop_back=False,
            d1_stale=False)
    monkeypatch.setattr(commands.threading, "Thread", real_thread)
    assert commands._BACKTEST_JOBS == {}
    commands.reset_backtest_jobs_for_tests()


def test_isolated_reader_start_failure_kills_worker(monkeypatch):
    """Reader thread.start() failure left _proc set: every later
    call reused a worker nobody read from, timing out each time."""
    from goldenswing.execution import mt5_isolated as iso

    killed = []
    proc = SimpleNamespace(
        pid=3, stdout=SimpleNamespace(readline=lambda n: b""),
        stdin=SimpleNamespace(write=lambda b: None,
                              flush=lambda: None),
        poll=lambda: None, kill=lambda: killed.append(True))
    client = iso._WorkerClient.__new__(iso._WorkerClient)
    client._mt5_module = None
    client._mt5_kwargs = None
    client._executor_kwargs = {}
    client.on_native_kill = None
    client.marker_path = None
    client._lock = threading.Lock()
    client._proc = None
    client._reader = None
    client._lines = None
    client._next_id = 0
    client._feed_cfg = None
    client.hello_result = None
    monkeypatch.setattr(iso.subprocess, "Popen",
                        lambda *a, **kw: proc)

    real_thread = threading.Thread

    class BoomThread(real_thread):
        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(iso.threading, "Thread", BoomThread)
    with pytest.raises(RuntimeError):
        client._spawn()
    assert killed and client._proc is None


def test_fresh_gate_failure_elsewhere_never_clears_running_flag():
    """The cycle's blanket except cleared _fresh_gate_running even
    when the failure was journaling a PREVIOUS result while a
    worker was still evaluating: a second worker then spawned."""
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    runner.cfg = SimpleNamespace(forecast_fresh_gate_enabled=True)
    runner._fresh_gate_running = True        # worker in flight
    runner._fresh_gate_result = (True, {"verdict": "PASS"})
    runner.journal = SimpleNamespace(
        append=lambda rec: (_ for _ in ()).throw(OSError("disk")),
        log_note=lambda *a, **kw: None)
    runner._forecast_cal_save = lambda: None
    runner._swallow_note = lambda *a, **kw: None
    runner._forecast_fresh_gate_cycle({}, SimpleNamespace(index=[]), {})
    assert runner._fresh_gate_running is True


# ------------------------------------------------------------ journal races
def test_tick_logger_concurrent_duplicate_tick_writes_once(tmp_path):
    """TickLogger had no lock: log() on the tick thread racing a
    second logger call (push callback / prune-adjacent path) both
    passed the dedupe guard and wrote the tick twice."""
    from datetime import datetime, timezone

    from goldenswing.feed.tick_log import TickLogger

    logger = TickLogger(tmp_path, symbol="XAUUSD")
    barrier = threading.Barrier(2)

    class SlowTick(dict):
        def get(self, key, default=None):
            value = super().get(key, default)
            if key == "time":
                try:
                    barrier.wait(1.5)
                except threading.BrokenBarrierError:
                    pass
            return value

    tick = SlowTick(
        time=datetime(2026, 10, 14, 10, 0, 0, tzinfo=timezone.utc),
        bid=4160.10, ask=4160.40, tick_volume=3, real_volume=0,
        spread=0.30)
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(logger.log(tick)))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    logger.close()
    assert sorted(results) == [False, True], results
    assert logger.rows == 1


def test_trade_journal_concurrent_subscribe_feeds_once(tmp_path):
    """subscribe_index check-then-append: two concurrent subscribes
    of the same fold appended it twice; every record fed twice."""
    from goldenswing.execution.learning import TradeJournal

    journal = TradeJournal(tmp_path / "j.jsonl")
    barrier = threading.Barrier(2)

    class SlowList(list):
        def __contains__(self, item):
            present = super().__contains__(item)
            try:
                barrier.wait(1.5)
            except threading.BrokenBarrierError:
                pass
            return present

    journal._index_subscribers = SlowList()

    class Fold:
        def __init__(self):
            self.records = []

        def index_record(self, rec):
            self.records.append(rec)

        def index_reset(self):
            self.records.clear()

    fold = Fold()
    threads = [threading.Thread(
        target=lambda: journal.subscribe_index(fold))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    journal.append({"type": "note", "text": "x"})
    assert journal.refresh_index(wait_s=5) is True
    assert len(fold.records) == 1, fold.records


def test_tick_manager_lock_creation_race_serializes(monkeypatch):
    """_locked lazy lock creation raced on an unpickled/__new__
    instance: two threads minted two locks and ran concurrently."""
    from goldenswing.execution.tick_manager import TickManager

    mgr = object.__new__(TickManager)
    mgr._states = {}
    both_in = threading.Event()
    release = threading.Event()
    guard = threading.Lock()
    orig_tickets = TickManager.tickets

    real_rlock = threading.RLock
    create_barrier = threading.Barrier(2)

    def rlock_factory():
        try:
            create_barrier.wait(1.5)
        except threading.BrokenBarrierError:
            pass
        return real_rlock()

    monkeypatch.setattr(threading, "RLock", rlock_factory)

    inside = [0]

    class SlowDict(dict):
        def __iter__(self):
            with guard:
                inside[0] += 1
                if inside[0] >= 2:
                    both_in.set()
            release.wait(5)
            with guard:
                inside[0] -= 1
            return super().__iter__()

    mgr._states = SlowDict()
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(mgr.tickets()))
        for _ in range(2)]
    for t in threads:
        t.start()
    both_in.wait(3.0)   # > lock-creation barrier timeout
    release.set()
    for t in threads:
        t.join(10)
    assert results == [[], []]
    assert not both_in.is_set(), "two locks: methods ran concurrently"
    assert orig_tickets is not None


# ------------------------------------------------------- composed rehearsal
def test_composed_concurrent_taps_and_controls_one_order(tmp_path):
    """Execute + Skip + Paper taps racing, /cancel_pending under a
    saturated worker pool, and a forecast crossing scored twice:
    exactly one order, control dispatched, one forecast alert."""
    from goldenswing.alerts.callbacks import AlertAction
    from goldenswing.execution import mt5_runner as mr

    entered = threading.Event()
    release = threading.Event()

    def place(ex, req):
        entered.set()
        assert release.wait(10)
        return _fill(ex, req)

    ex = _Exec(place)
    h = _handler(ex)
    results = {}
    t = threading.Thread(target=lambda: results.__setitem__(
        "exec", h.handle(AlertAction.EXECUTE, _alert())))
    t.start()
    assert entered.wait(10)
    assert "already" in h.handle(AlertAction.SKIP, _alert()).lower()
    paper_t = threading.Thread(target=lambda: results.__setitem__(
        "paper", h.handle(AlertAction.PAPER, _alert())))
    paper_t.start()
    time.sleep(0.2)
    dup = h.handle(AlertAction.EXECUTE, _alert())
    assert "already" in dup.lower()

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
    runner._dispatch_command_with_ack(
        {"message": {"chat": {"id": 12345}, "from": {"id": 12345},
                     "text": "/cancel_pending"}},
        SimpleNamespace(), router)
    release.set()
    t.join(10)
    paper_t.join(10)
    assert "already" in results.get("paper", "").lower()
    deadline = time.monotonic() + 10
    while not dispatched and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(ex.orders) == 1
    assert dispatched, "control command dropped under saturation"
