"""win5b: threading/concurrency/dispatch races (new holes).

Deterministic: barriers/events/condition waits, timeouts only as
fail-safes so a wedged pre-fix run fails instead of hanging.
"""
import threading
import time
from types import SimpleNamespace

import pytest


def _journal(log_open=None):
    notes = []
    return SimpleNamespace(
        notes=notes,
        log_note=lambda *a, **kw: notes.append(a[0] if a else kw),
        log_open=log_open or (lambda **kw: notes.append(("open", kw))),
        log_skip=lambda **kw: notes.append(("skip", kw)))


def _alert(alert_id="A1"):
    return SimpleNamespace(
        alert_id=alert_id, instrument="XAUUSD", mode="swing",
        direction=1, direction_label="LONG", entry_ref=2000.0,
        invalidation=1990.0, targets=[2030.0], atr=10.0,
        bar_index=5, kind="continuation", score=80.0, factors=[])


def _handler(executor, guards=None, journal=None):
    from goldenswing.execution.callbacks import ExecutionCallbackHandler
    from goldenswing.execution.risk import gold_spec
    if guards is None:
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


# ------------------------------------------------- composed rehearsal
def test_concurrent_execute_close_taps_halt_during_dispatch_one_order():
    """Duplicate Execute tap + a second alert's Execute + halt
    latching while the first order is in flight at the broker:
    exactly one order, the halt is honored for the second alert."""
    from goldenswing.alerts.callbacks import AlertAction
    from goldenswing.execution.executor import OrderResult

    entered = threading.Event()
    release = threading.Event()
    halted = threading.Event()

    def place(ex, req):
        entered.set()
        assert release.wait(10)
        ex.orders.append(req)          # fill lands only on release
        return OrderResult(True, ticket=1, price=2000.0,
                           volume=req.volume)

    def check(**kw):
        if halted.is_set():
            return SimpleNamespace(allowed=False, reason="halted")
        if kw["open_count"] >= 1:
            return SimpleNamespace(allowed=False,
                                   reason="max positions")
        return SimpleNamespace(allowed=True, reason="")

    ex = _Exec(place)
    h = _handler(ex, guards=SimpleNamespace(check_new_trade=check))
    results = {}
    t1 = threading.Thread(target=lambda: results.__setitem__(
        "first", h.handle(AlertAction.EXECUTE, _alert("A1"))))
    t1.start()
    assert entered.wait(10)
    # Duplicate tap on the SAME alert while in flight.
    dup = h.handle(AlertAction.EXECUTE, _alert("A1"))
    # A different alert's Execute arrives concurrently.
    t2 = threading.Thread(target=lambda: results.__setitem__(
        "second", h.handle(AlertAction.EXECUTE, _alert("A2"))))
    t2.start()
    halted.set()                       # halt latches mid-dispatch
    release.set()
    t1.join(10)
    t2.join(10)
    assert not t1.is_alive() and not t2.is_alive()
    assert len(ex.orders) == 1, results
    assert "already" in dup.lower()
    assert "refused" in results["second"].lower()


def test_journal_failure_after_fill_never_replaces_order():
    from goldenswing.alerts.callbacks import AlertAction
    from goldenswing.execution.executor import OrderResult

    def place(ex, req):
        ex.orders.append(req)
        return OrderResult(True, ticket=7, price=2000.0,
                           volume=req.volume)

    def bad_log_open(**kw):
        raise OSError("journal disk full")

    ex = _Exec(place)
    h = _handler(ex, journal=_journal(log_open=bad_log_open))
    first = h.handle(AlertAction.EXECUTE, _alert())
    second = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1
    assert "journal" in first.lower()
    assert "already" in second.lower()


def test_place_order_exception_is_ambiguous_never_retried():
    from goldenswing.alerts.callbacks import AlertAction
    attempts = []

    def place(ex, req):
        attempts.append(req)           # may have filled, then died
        raise ConnectionError("pipe broke after send")

    h = _handler(_Exec(place))
    first = h.handle(AlertAction.EXECUTE, _alert())
    second = h.handle(AlertAction.EXECUTE, _alert())
    assert len(attempts) == 1
    assert "unknown" in first.lower() or "unconfirmed" in first.lower()
    assert "already" in second.lower()


def test_register_context_concurrent_eviction_and_junk_id():
    ex = _Exec(lambda e, r: None)
    h = _handler(ex)
    errors = []

    def worker(n):
        try:
            for i in range(300):
                h.register_context(f"A{n}-{i}", phase="x")
                h._context_for(_alert(f"A{n}-{i}"))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,))
               for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not errors
    assert len(h._context) <= 256
    h.register_context(["unhashable"], phase="x")   # junk: no crash
    h.register_context("x" * 100_000, phase="x")    # bounded key


# ------------------------------------------------------- tick manager
def test_tick_manager_concurrent_add_layer_same_alert_books_once():
    from goldenswing.execution.executor import OrderRequest
    from goldenswing.execution.tick_manager import Layer, TickManager

    mgr = TickManager()
    mgr.open(ticket=101,
             request=OrderRequest(symbol="XAUUSD", direction=1,
                                  volume=1.0, stop_loss=1990.0,
                                  entry_ref=2000.0, targets=[2030.0],
                                  atr=10.0, bar_index=5, alert_id="T1"),
             fill_price=2000.0, entry_bar=6)
    mgr.add_layer(101, entry=2005.0, volume=0.5, sl=1995.0,
                  alert_id="seed")
    barrier = threading.Barrier(2)

    class BlockingLayer(Layer):
        @property
        def alert_id(self):  # type: ignore[override]
            try:
                barrier.wait(1.5)
            except threading.BrokenBarrierError:
                pass
            return "seed"

        @alert_id.setter
        def alert_id(self, value):
            pass

    st = mgr._states[101]
    st.layers[1] = BlockingLayer(entry=2005.0, volume=0.5, sl=1995.0)
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        mgr.add_layer(101, entry=2010.0, volume=0.25, sl=2000.0,
                      alert_id="L1"))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert mgr.position(101).volume == pytest.approx(1.75)
    assert len(mgr.layers(101)) == 3


# ------------------------------------------------------------- journal
def test_journal_snapshot_mutating_payload_stays_consistent(tmp_path):
    from goldenswing.engine.journal import (
        DeterministicJournal,
        FencedAuthority,
        fencing_token,
    )

    class Mutating(dict):
        def __init__(self):
            super().__init__(v=1)
            self.calls = 0

        def items(self):
            self.calls += 1
            if self.calls == 6:
                self["v"] = 2
            return super().items()

    auth = FencedAuthority(1, 1, "leader", 1, b"secret")
    path = str(tmp_path / "j.bin")
    journal = DeterministicJournal(path, auth)
    token = fencing_token(b"secret", 1, 1, "leader", 1)
    journal.append(epoch=1, term=1, leader_id="leader",
                   token_version=1, token=token, data=Mutating(),
                   idempotency_key="k1")
    # Reload must verify: stored hash matches stored data.
    again = DeterministicJournal(path, auth)
    assert again.verify() is True
    assert again.head == 1


# ------------------------------------------------------------ RW lock
def test_rw_lock_reader_upgrade_never_jumps_queued_writer():
    from goldenswing.execution.mt5_runner import _CommandRWLock

    lock = _CommandRWLock()
    writer_done = threading.Event()

    def writer():
        with lock.write():
            writer_done.set()

    with lock.read():
        t = threading.Thread(target=writer)
        t.start()
        with lock._cond:
            assert lock._cond.wait_for(
                lambda: bool(lock._writer_queue), timeout=10)
        with pytest.raises(RuntimeError), lock.write():
            pass
    t.join(10)
    assert writer_done.is_set()


def test_write_tap_claim_eviction_never_drops_the_new_claim():
    from goldenswing.execution.mt5_runner import MT5Runner

    runner = object.__new__(MT5Runner)
    # 128 claims stamped in the future (clock junk): pruning by
    # age keeps them all, and eviction must not pop the claim
    # just made (that re-armed the duplicate tap).
    runner._tg_write_tap_claims = {
        f"old{i}": "junk-ts" for i in range(128)}
    assert runner._claim_write_tap("mt5:cmd:/harvest") is True
    assert runner._claim_write_tap("mt5:cmd:/harvest") is False


def test_pause_command_not_dropped_when_workers_busy():
    """Queue overflow must not silently drop the halt/pause."""
    from goldenswing.execution import mt5_runner as mr

    runner = object.__new__(mr.MT5Runner)
    sem = threading.BoundedSemaphore(1)
    assert sem.acquire(blocking=False)     # all workers busy
    runner._command_worker_sem = sem
    runner._command_rw_lock = mr._CommandRWLock()
    runner.journal = _journal()
    runner._command_latency = None
    dispatched = []
    router = SimpleNamespace(
        owner_chat_id="12345", owner_user_id="12345",
        registry={"/pause": object()},
        dispatch=lambda upd, ctx: (dispatched.append(upd)
                                   or (SimpleNamespace(text="ok"),
                                       "12345")))
    runner._resolve_command_line = lambda upd, r: "/pause"
    runner._reply_command = lambda *a, **kw: None
    runner._stamp_live_page_build = lambda: None
    upd = {"message": {"chat": {"id": 12345}, "from": {"id": 12345},
                       "text": "/pause"}}
    runner._dispatch_command_with_ack(upd, SimpleNamespace(), router)
    deadline = time.monotonic() + 10
    while not dispatched and time.monotonic() < deadline:
        time.sleep(0.01)
    assert dispatched, "pause was dropped as busy"


# ------------------------------------------------------- worker death
def test_news_fetch_failure_never_wedges_fetching_flag():
    from goldenswing.live.news import NewsCalendar

    cal = NewsCalendar(fetcher=lambda url, timeout: None)
    cal._load_cache = lambda now, allow_expired=False: (
        (_ for _ in ()).throw(RuntimeError("cache read died")))
    events = cal.events()              # degrades, never raises
    assert isinstance(events, list)
    assert cal._fetching is False
    cal.events()                       # retry is possible
    assert cal._fetching is False


def test_news_revalidate_baseexception_clears_fetching():
    from datetime import datetime, timedelta, timezone

    from goldenswing.live.news import NewsCalendar, NewsEvent

    now = datetime.now(timezone.utc)

    def fetcher(url, timeout):
        raise SystemExit("worker died")

    cal = NewsCalendar(fetcher=fetcher, clock=lambda: now)
    cal._cached = [NewsEvent(
        time=now + timedelta(days=1), country="USD",
        impact="high", title="CPI")]
    cal._cached_mono = time.monotonic() - 10 ** 6   # stale
    cal._last_attempt_mono = -10 ** 18
    cal.events()                       # serves stale, spawns thread
    thread = cal._fetch_thread
    assert thread is not None
    thread.join(10)
    assert not thread.is_alive()
    assert cal._fetching is False


def test_forecast_train_baseexception_clears_training_flag(
        tmp_path, monkeypatch):
    from goldenswing.forecast import mt5 as fmt5

    monkeypatch.setattr(fmt5, "build_mtf_frame",
                        lambda frames: [0] * 600)
    monkeypatch.setattr(fmt5, "needs_training",
                        lambda *a, **kw: (True, "stale"))

    def die(frames, path):
        raise SystemExit("trainer died")

    monkeypatch.setattr(fmt5, "train_from_frames", die)
    forecaster = fmt5.MT5Forecaster(bundle_path=tmp_path / "b.pkl")
    thread, _note = forecaster.maybe_train({"H1": [0] * 600})
    assert thread is not None
    thread.join(10)
    assert not thread.is_alive()
    assert forecaster._training is False
    assert forecaster._train_result is not None
    assert forecaster._train_result[0] is False


def test_memory_watch_junk_interval_and_serialized_checks():
    from goldenswing.execution.gs_memory import MemoryWatch

    for junk in (float("inf"), float("nan"), "300", None, -5, 10 ** 9):
        watch = MemoryWatch(log_fn=lambda line: None, interval_s=junk)
        assert 1.0 <= watch._interval <= 86_400.0
    # Concurrent check_once (old thread finishing while a restart
    # checks) must not run the log callback simultaneously.
    inside = []
    overlap = []
    release = threading.Event()

    def log(line):
        if inside:
            overlap.append(line)
        inside.append(line)
        release.wait(5)
        inside.pop()

    watch = MemoryWatch(log_fn=log, interval_s=300)
    t1 = threading.Thread(target=watch.check_once)
    t2 = threading.Thread(target=watch.check_once)
    t1.start()
    deadline = time.monotonic() + 10
    while not inside and time.monotonic() < deadline:
        time.sleep(0.01)
    t2.start()
    time.sleep(0.2)
    release.set()
    t1.join(10)
    t2.join(10)
    assert not overlap


# ------------------------------------------------------------ desk
def test_desk_ledger_failure_leaves_no_active_slot():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk, DeskProposal

    desk = ConsolidatedDesk()
    proposal = DeskProposal(
        playbook="pb1", direction=1, entry=2000.0, stop=1990.0,
        tp1=2030.0, invalidation="close below 1990",
        invalidation_level=1990.0, lower_tf_measured=True,
        lower_tf_confirmed=True)

    def bad_record(*a, **kw):
        raise OSError("ledger disk full")

    desk.ledger.record = bad_record
    with pytest.raises(OSError):
        desk.evaluate(proposal)
    assert desk._active == {}


# --------------------------------------------------------- zone cache
def test_zone_cache_slow_swap_never_overwrites_newer_swap():
    from goldenswing.live.zones import StructuralZone, ZoneCache

    def zone(level):
        return StructuralZone(tf="H1", side="support", level=level,
                              top=level + 1, bottom=level - 1)

    cache = ZoneCache()
    entered = threading.Event()
    release = threading.Event()

    def slow_zones():
        yield zone(100.0)
        entered.set()
        assert release.wait(10)
        yield zone(101.0)

    t1 = threading.Thread(
        target=lambda: cache.swap(slow_zones(), (), "old"))
    t1.start()
    assert entered.wait(10)
    t2 = threading.Thread(
        target=lambda: cache.swap([zone(200.0)], (), "new"))
    t2.start()
    time.sleep(0.2)                    # let t2 try to publish
    release.set()
    t1.join(10)
    t2.join(10)
    assert cache.stats()["last_tick_id"] == "new"
    _v, zones = cache.nearby(200.0, 10.0)
    assert [z.level for z in zones] == [200.0]


# ----------------------------------------------------- isolated worker
def test_isolated_reader_full_queue_abandoned_on_death():
    import queue as queue_mod

    from goldenswing.execution.mt5_isolated import _WorkerClient

    client = _WorkerClient.__new__(_WorkerClient)
    client._lock = threading.Lock()
    client._proc = SimpleNamespace(pid=1, kill=lambda: None)
    client._lines = queue_mod.Queue(maxsize=1)
    client._lines.put("stray")
    client.on_native_kill = None
    client.marker_path = None
    client._reader_abandon = threading.Event()
    # Simulate the reader blocked putting into the full queue.
    put_done = threading.Event()

    def reader_put():
        client._put_line(client._lines, client._reader_abandon,
                         "reply")
        put_done.set()

    t = threading.Thread(target=reader_put)
    t.start()
    time.sleep(0.1)
    assert not put_done.is_set()
    with pytest.raises(RuntimeError):
        client._handle_death("executor.place_order", {}, 1, "timeout")
    t.join(10)
    assert put_done.is_set(), "reader wedged on a full queue"


def test_isolated_hello_failure_kills_and_clears_worker(monkeypatch):
    from goldenswing.execution import mt5_isolated as iso

    killed = []
    proc = SimpleNamespace(
        pid=2, stdout=None, stdin=None,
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
    # No stdout pipe: reader thread must not be the failure here;
    # make _request raise the worker-error shape.
    def bad_request(method, args, timeout, feed_cfg=None):
        raise RuntimeError("worker error in hello: boom")

    client._request = bad_request
    with pytest.raises(RuntimeError):
        client._spawn()
    assert killed and client._proc is None


# ---------------------------------------------------------- misc seams
def test_error_deduper_mutated_config_never_disables_guard():
    from goldenswing.alerts.telegram import ErrorDeduper

    deduper = ErrorDeduper(window_seconds=600)
    assert deduper.should_send("boom", now=1000.0) is True
    deduper.window_seconds = float("nan")
    deduper.key_len = -1
    deduper._MAX_KEYS = "junk"
    assert deduper.should_send("boom", now=1001.0) is False


def test_command_latency_junk_bounds_and_records():
    from goldenswing.execution.command_latency import CommandLatency

    for junk in (None, -1, 0, float("nan"), "x", 10 ** 9):
        rec = CommandLatency(max_records=junk)
        assert rec._records.maxlen is not None
        assert 1 <= rec._records.maxlen <= 100_000
    rec = CommandLatency()
    rec.record("/status", float("nan"), "answered")
    rec.record("/status", float("inf"), "answered")
    rec.record(123, 1.0, "answered")   # junk command name
    summary = rec.summary()            # must not crash / fabricate
    assert summary["/status"]["max_s"] < 1e9


def test_callback_registry_handler_snapshot():
    from goldenswing.alerts.callbacks import CallbackRegistry

    calls = []

    class Handler:
        def handle(self, action, alert):
            calls.append(action)
            return "ok"

    class Reg(CallbackRegistry):
        def __init__(self):
            self._h = None
            self.gets = 0
            self.armed = False

        @property
        def _handler(self):
            self.gets += 1
            if self.armed and self.gets > 1:
                return None     # swapped out mid-dispatch
            return self._h

        @_handler.setter
        def _handler(self, value):
            self._h = value

    registry = Reg()
    registry.register(Handler())
    registry.gets = 0
    registry.armed = True
    result = registry.dispatch("gs:execute:A1", {"A1": _alert()},
                               owner_ok=True)
    assert result.handled is True
    assert len(calls) == 1
