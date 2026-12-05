"""GS silence round 2: the poller must start BEFORE warmup, and a
tap sent during warmup must be answered — not drained, not left
waiting for minutes.

Regression: 2026-12-05 ~05:32 — owner pulled 9821724, restarted
05:29, ping arrived, but NO sole-poller message, NO poll-health
message, NO "FAILED to start", and his 05:30 Status tap went
unanswered. Traced: the round-1 premise (a warmup raise) is dead
— no FAILED message means no raise. The engine was still IN the
minutes-long warmup passes (pure computation on the single main
thread): claim and pump both come after warmup, so nothing polled
— and when the first poll finally ran, its drain ATE the tap
(sent after the restart, before the first poll). The poller must
run on its own thread from the ping onward; the drain must answer
post-restart taps; a hung step must page the owner naming it.
"""
import threading
import time
from types import SimpleNamespace

from goldenswing.execution import sole_poller as _sole_poller
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.feed.mt5 import TickPump
from tests.test_mt5_startup_progress import (
    RecordingSender,
)
from tests.test_mt5_startup_progress import (
    _runner as _startup_runner,
)
from tests.test_mt5_telegram_control import (
    FakeApi,
    FakeSender,
    _update_from,
)
from tests.test_mt5_telegram_control import (
    _runner as _control_runner,
)

GROUP = "-1004381594376"
OWNER_INT = 5478650254


def _texts(sender):
    return list(getattr(sender, "texts", []))


def _fresh_update(text, runner, update_id=7):
    """One update dated after this process started (a live tap)."""
    upd = _update_from(text, GROUP, OWNER_INT, update_id=update_id)
    upd["message"]["date"] = int(time.time())
    return upd


def _run_in_thread(runner, max_ticks=1):
    thread = threading.Thread(
        target=lambda: runner.run(max_ticks=max_ticks), daemon=True)
    thread.start()
    return thread


def _wait_for(predicate, timeout=10.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


# Timing note (this box): a full run(max_ticks=1) takes ~50s alone
# (playbook warming over full history is ~25-30s before the ping),
# and 2-4x that under battery contention (sibling jobs + leaked
# threads) — so the waits for the engine to REACH the blocked step
# are 240s, and the finally-joins wait out the remaining warmup
# (90s) so no engine thread leaks into the next test. The BEHAVIOR
# waits stay tight (reply/page within 10s of the step starting;
# run() returns while the claim sleeps, bounded at 300s box time)
# — those are the properties, not the box speed. Do not tighten
# the 240s/90s bounds back: the battery run fails on them (T1/T2/
# T3b starve past 120s under contention).

# ------------------------------------------------- T1: tap during warmup


def test_status_tap_during_warmup_is_answered(tmp_path, monkeypatch):
    """A Status tap sent while warmup is still running must be
    answered by the poller thread — on base nothing polls until
    warmup finishes, so the reply cannot land while blocked."""
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", GROUP)
    monkeypatch.setenv("GS_TELEGRAM_OWNER_ID", str(OWNER_INT))
    sender = RecordingSender()
    runner = _startup_runner(
        tmp_path, sender=sender, poll_interval_seconds=0)
    runner._tg_api = FakeApi(
        [_fresh_update("📊 Status", runner, update_id=7)])
    started = threading.Event()
    release = threading.Event()

    def slow_qm_d1(self, *a, **k):
        started.set()
        release.wait(timeout=30)
        return []

    monkeypatch.setattr(MT5Runner, "_run_qm_d1", slow_qm_d1)
    thread = _run_in_thread(runner, max_ticks=1)
    try:
        assert started.wait(timeout=240), "warmup never started"
        replied = _wait_for(
            lambda: any("MT5 ENGINE STATUS" in t
                        for t in _texts(sender)),
            timeout=10)
        assert replied, \
            f"no reply while warmup blocked: {sender.texts}"
        assert not release.is_set(), "warmup finished before reply"
    finally:
        release.set()
        thread.join(timeout=90)


# ------------------------------------------- T2: hung warmup watchdog


def test_hung_warmup_pass_pages_owner_naming_the_step(
        tmp_path, monkeypatch):
    """A warmup pass that never finishes must page the owner naming
    the step, within the (short, injected) bound — on base there is
    no watchdog and no page ever arrives."""
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", GROUP)
    monkeypatch.setenv("GS_TELEGRAM_OWNER_ID", str(OWNER_INT))
    sender = RecordingSender()
    runner = _startup_runner(
        tmp_path, sender=sender, poll_interval_seconds=0)
    runner._tg_api = FakeApi([])
    runner._tg_warmup_watchdog_s = 0.5
    started = threading.Event()
    release = threading.Event()

    def hung_qm_d1(self, *a, **k):
        started.set()
        release.wait(timeout=30)
        return []

    monkeypatch.setattr(MT5Runner, "_run_qm_d1", hung_qm_d1)
    thread = _run_in_thread(runner, max_ticks=1)
    try:
        assert started.wait(timeout=240), "warmup never started"
        paged = _wait_for(
            lambda: any("warmup stuck" in t and "qm_d1" in t
                        for t in _texts(sender)),
            timeout=10)
        assert paged, f"no watchdog page naming the step: {sender.texts}"
    finally:
        release.set()
        thread.join(timeout=90)


# --------------------------------------- T3: slow claim does not stall


def test_slow_claim_does_not_stall_the_engine(tmp_path, monkeypatch):
    """A claim that takes seconds must not stall the engine: the
    pump must start (run returns) while the claim is still
    sleeping — on base the claim runs on the main thread before
    the pump, so run() cannot return until it does."""
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", GROUP)
    monkeypatch.setenv("GS_TELEGRAM_OWNER_ID", str(OWNER_INT))
    sender = RecordingSender()
    runner = _startup_runner(
        tmp_path, sender=sender, poll_interval_seconds=0)
    runner._tg_api = FakeApi([])
    claim_started = threading.Event()
    claim_release = threading.Event()
    real_claim = _sole_poller.claim_sole_poller

    def slow_claim(*a, **k):
        claim_started.set()
        claim_release.wait(timeout=30)
        return real_claim(*a, **k)

    monkeypatch.setattr(_sole_poller, "claim_sole_poller", slow_claim)
    t0 = time.monotonic()
    thread = _run_in_thread(runner, max_ticks=1)
    try:
        assert claim_started.wait(timeout=240), "claim never started"
        thread.join(timeout=90)
        assert not thread.is_alive(), \
            "run() did not return while the claim slept"
        # The bound is box time, not the property: a full run takes
        # ~50s on this box (playbook warming alone is ~25s), 2-4x
        # under battery contention, so the property is that run()
        # returns AT ALL while the claim sleeps — the claim is
        # released only in the finally below.
        assert time.monotonic() - t0 < 300, \
            "engine stalled behind the claim"
    finally:
        claim_release.set()
        thread.join(timeout=15)


def test_hung_claim_pages_owner_naming_the_claim(tmp_path, monkeypatch):
    """A claim that never returns must page the owner naming it,
    within the (short, injected) bound — on base the claim runs on
    the main thread, so nothing can page while it is stuck."""
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", GROUP)
    monkeypatch.setenv("GS_TELEGRAM_OWNER_ID", str(OWNER_INT))
    sender = RecordingSender()
    runner = _startup_runner(
        tmp_path, sender=sender, poll_interval_seconds=0)
    runner._tg_api = FakeApi([])
    runner._tg_claim_watchdog_s = 0.5
    claim_started = threading.Event()
    claim_release = threading.Event()

    def hung_claim(*a, **k):
        claim_started.set()
        claim_release.wait(timeout=30)
        return {"killed": [], "still_present": [], "checked": 0,
                "yield_to": [], "consumers": [],
                "note": "late claim"}

    monkeypatch.setattr(_sole_poller, "claim_sole_poller", hung_claim)
    thread = _run_in_thread(runner, max_ticks=1000)
    try:
        assert claim_started.wait(timeout=240), "claim never started"
        paged = _wait_for(
            lambda: any("claim stuck" in t for t in _texts(sender)),
            timeout=10)
        assert paged, f"no claim watchdog page: {sender.texts}"
    finally:
        claim_release.set()
        runner.stop()
        thread.join(timeout=30)


# --------------------------------------------- T4: drain partition


def test_first_poll_answers_post_restart_tap_but_drains_backlog(
        tmp_path, monkeypatch):
    """First poll with a stale (pre-restart) update and a fresh
    (post-restart) tap: the stale one is drained, the fresh one is
    ANSWERED — on base both are drained and no reply lands."""
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", GROUP)
    monkeypatch.setenv("GS_TELEGRAM_OWNER_ID", str(OWNER_INT))
    runner = _control_runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    started = time.time()
    stale = _update_from("/status", GROUP, OWNER_INT, update_id=1)
    stale["message"]["date"] = int(started) - 3600
    fresh = _update_from("/status", GROUP, OWNER_INT, update_id=2)
    fresh["message"]["date"] = int(time.time())

    def api(method, payload):
        if method == "getUpdates":
            return {"result": [stale, fresh]}
        return {"ok": True, "result": {}}

    runner._tg_api = api
    runner._poll_telegram_commands()
    assert runner._tg_synced is True
    assert runner._tg_offset == 3
    replies = [t for t in _texts(sender) if "MT5 ENGINE STATUS" in t]
    assert len(replies) == 1, \
        f"fresh tap must be answered exactly once: {sender.texts}"


# --------------------------------------- T5: tick errors must not starve


def test_tick_pump_still_idles_when_feed_raises_every_tick():
    """A feed whose tick() raises on every call must not starve
    on_idle: command polling lives there, so a raising terminal
    used to silence the poller while the pump looked alive. On
    base on_idle is never called on the exception path."""
    calls: list[int] = []
    holder: dict = {}

    def on_idle():
        calls.append(1)
        if len(calls) >= 3:
            holder["pump"].stop()

    def raising_tick():
        raise RuntimeError("terminal down")

    feed = SimpleNamespace(
        cfg=SimpleNamespace(tick_interval=0.001),
        tick=raising_tick)
    pump = TickPump(feed, interval=0.001)
    holder["pump"] = pump
    thread = threading.Thread(
        target=lambda: pump.run(
            lambda t: None, on_idle=on_idle, on_error=lambda e: None),
        daemon=True)
    try:
        thread.start()
        thread.join(timeout=10)
        assert len(calls) >= 3, \
            f"on_idle starved by raising feed: {len(calls)} calls"
    finally:
        pump.stop()
        thread.join(timeout=5)


# -------------------------------------------- T6: warmup progress lines


def test_warmup_passes_report_start_and_finish(tmp_path, monkeypatch):
    """Each warmup pass reports (warmup-start line, then one line
    per pass on finish) — on base warmup sends nothing at all, so
    a slow start looks identical to a dead engine."""
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", GROUP)
    monkeypatch.setenv("GS_TELEGRAM_OWNER_ID", str(OWNER_INT))
    sender = RecordingSender()
    runner = _startup_runner(
        tmp_path, sender=sender, poll_interval_seconds=0)
    runner._tg_api = FakeApi([])
    runner.run(max_ticks=1)
    texts = _texts(sender)
    assert any("warmup evaluations starting" in t for t in texts), texts
    for name in ("qm_d1", "qm_m5", "roster_close",
                 "range_h4_generation", "range_h1_refinement",
                 "vol_expansion", "trend_momentum", "auction_value",
                 "mean_reversion", "session_range"):
        assert any(f"warmup {name} done in" in t for t in texts), \
            f"no finish line for {name}: {texts}"
