"""GS command path (2026-12-04 live defect): engine RUNNING + polling
ON, zero replies after a clean restart.

Screenshot state: startup ping landed (senders + token live), then four
commands delivered (Status tap, /start, /help, /status) and NOTHING
came back. The trace found three silent paths, each proven from code:

A. Owner gate fails closed (OWNER_ID set-but-wrong, or both unset):
   the ONLY trace is the journal via on_denied — invisible in chat.
B. One bad tick kills the pump: TickPump.run catches ONLY
   StopIteration from on_tick; runner.run() has no except around
   pump.run; main() has no restart loop. A raise anywhere in _handle
   (or in feed.tick()) kills the engine with NOTHING sent to chat.
C. The running code version is unprovable from the screenshot: no
   version marker at startup, and _claim_getupdates_ownership prints
   only on killed/still_present.

Fix: the pump never dies on one bad tick (on_error hook +
_tick_error streak + alert after 3); an unexpected pump exit alerts
the owner in chat; the poller never raises out of the tick loop; the
startup ping names the gate ids + code version; a gated-out
command gets a
rate-limited notice on the owner channel (the stranger still gets NO
direct reply — dispatch itself stays silent).
"""
import os
import time
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig, TickPump
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.hierarchy import TimeframeStack
from tests.mt5_fakes import FakeMT5

OWNER = "12345"
OWNER_INT = 12345
ALERT_CHAT = "-1004381594376"


# ------------------------------------------------------------ fakes (mirror
# the existing telegram-control / startup-aftermath harnesses)


class _FakeExecutor:
    def __init__(self):
        self._positions = []
        self._pendings = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        from goldenswing.execution.risk import gold_spec
        return gold_spec()

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def account_state(self):
        return {"equity": 10000.0}

    def place_order(self, request):
        return OrderResult(True, ticket=9001,
                           price=request.entry_ref,
                           volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        return OrderResult(True, ticket=ticket)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def cancel_pending(self, ticket):
        return OrderResult(True, ticket=ticket)


class _FakeSender:
    """Records every text the runner sends to the owner channel."""

    def __init__(self):
        self.texts = []

    def send_text(self, text, silent=False, reply_markup=None):
        self.texts.append(text)
        return SimpleNamespace(delivered=True, detail="ok")

    def send_document(self, path, caption=None):
        return SimpleNamespace(delivered=True, detail="ok")


class _FakeApi:
    """Captures Bot API calls; serves one queued update per poll."""

    def __init__(self, updates):
        self.updates = list(updates)
        self.calls = []

    def __call__(self, method, payload):
        self.calls.append((method, payload))
        if method == "getUpdates":
            if self.updates:
                return {"result": [self.updates.pop(0)]}
            return {"result": []}
        return {"ok": True, "result": {}}


def _h1():
    idx = pd.date_range("2026-01-01", periods=40, freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": [2000.0] * 40, "high": [2001.0] * 40,
         "low": [1999.0] * 40, "close": [2000.0] * 40,
         "volume": [100.0] * 40, "spread": [30] * 40},
        index=idx)


def _runner(tmp_path, *, senders=None, tick_script=None, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        tick_interval=0.001,
        poll_commands=True,
        poll_interval_seconds=0,
        news_pause_enabled=False,
        execute_playbooks=("sweep_reversal",),
        **cfg_kw)
    feed = MT5Feed(
        MT5FeedConfig(tick_interval=0.001),
        mt5_module=FakeMT5(tick_script=tick_script or [
            (2000.0, 2000.30, 0), (2000.10, 2000.40, 1)]),
    )
    runner = MT5Runner(config=cfg, feed=feed,
                       executor=_FakeExecutor(),
                       senders=senders if senders is not None else [])
    runner._stack = TimeframeStack.from_frames({"H1": _h1()})
    return runner


def _stats():
    return {"ticks": 0, "bars": 0, "signals": 0, "executed": 0,
            "gated": 0, "hierarchy_blocked": 0, "tick_actions": 0,
            "reconciled_closed": 0, "triggers": 0, "invalidated": 0,
            "pending": 0, "pending_filled": 0, "pending_cancelled": 0,
            "qm_d1_signals": 0, "qm_m5_signals": 0}


def _tick(minutes=5):
    h1 = _h1()
    return {"bid": 1999.85, "ask": 2000.15, "mid": 2000.0,
            "spread": 0.3,
            "time": h1.index[-1] + pd.Timedelta(minutes=minutes)}


def _update_from(text, chat_id, from_id, update_id=1):
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        "chat": {"id": chat_id, "type": "group"},
                        "from": {"id": from_id},
                        "text": text}}


def _drain_command_workers(runner, timeout=30.0):
    """Wait until every typed-command worker has delivered.

    Typed commands dispatch on a worker thread and the poller
    returns after the ack window (0.25s) with the worker owning
    delivery — under battery CPU contention a /status render
    outlives that window, so asserting sender.texts right
    after a poll raced the worker and read [] (battery36).
    Acquiring every worker slot proves no worker is in flight;
    a worker stuck past the timeout leaves the asserts to
    fail honestly on the missing reply."""
    import time

    from goldenswing.execution.mt5_runner import (
        _MAX_COMMAND_WORKERS,
        _command_worker_sem,
    )
    sem = _command_worker_sem(runner)
    deadline = time.monotonic() + timeout
    acquired = 0
    try:
        while acquired < _MAX_COMMAND_WORKERS:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not sem.acquire(
                    timeout=remaining):
                break
            acquired += 1
    finally:
        for _ in range(acquired):
            sem.release()


def _poll_env(runner, api, *, synced=True):
    """Drive one _poll_telegram_commands with the owner gate set."""
    old_chat = os.environ.get("GS_TELEGRAM_CHAT_ID")
    old_owner = os.environ.get("GS_TELEGRAM_OWNER_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = ALERT_CHAT
    os.environ["GS_TELEGRAM_OWNER_ID"] = OWNER
    try:
        runner._command_router = None
        runner._tg_api = api
        runner._tg_synced = synced
        runner._tg_offset = 0
        runner._last_poll = 0.0
        # Class method, not the instance attribute: a test may
        # replace runner._poll_telegram_commands with a sequencing
        # stub that itself calls this helper — resolving through
        # the instance would recurse.
        MT5Runner._poll_telegram_commands(runner)
        _drain_command_workers(runner)
    finally:
        if old_chat is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old_chat
        if old_owner is None:
            os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
        else:
            os.environ["GS_TELEGRAM_OWNER_ID"] = old_owner


# ------------------------------------------------------- B: pump never dies


def test_pump_survives_raising_tick_handler():
    """One bad tick must not kill the pump: on main TickPump.run only
    catches StopIteration, so a raising on_tick propagates and the
    engine stops with nothing sent to chat (the Dec-4 screenshot
    shape). After the fix the pump reports the error via on_error
    and keeps delivering later ticks."""
    errors = []
    seen = []
    # Now-relative stamps: _valid_tick rejects prints older than
    # _MAX_TICK_AGE_S (14d), so a hardcoded epoch goes unsound and
    # the pump idles 10001 spins instead of delivering (battery30).
    base = int(time.time()) - 10

    def _on_tick(tick):
        if tick["time"] == base + 1:
            raise RuntimeError("boom in tick handling")
        seen.append(tick)

    class _Feed:
        cfg = SimpleNamespace(tick_interval=0.001)
        _n = 0

        def tick(self):
            self._n += 1
            return {"time": base + self._n, "bid": 2000.0, "ask": 2000.30,
                    "mid": 2000.15}

    pump = TickPump(_Feed(), interval=0.001)
    pump.run(_on_tick, max_ticks=2, on_error=errors.append)
    assert [str(e) for e in errors] == ["boom in tick handling"]
    assert [t["time"] for t in seen] == [base + 2, base + 3]


def test_pump_survives_raising_feed_tick():
    """A feed.tick() that raises (terminal disconnect) must not kill
    the pump either: on main it propagates out of pump.run. After
    the fix the pump reports each failure via on_error and resumes
    delivering ticks when the feed recovers."""
    errors = []
    seen = []
    base = int(time.time()) - 10  # see handler test: stale epoch = unsound

    class _FlakyFeed:
        cfg = SimpleNamespace(tick_interval=0.001)
        _n = 0

        def tick(self):
            self._n += 1
            if self._n <= 2:
                raise RuntimeError("terminal read failed")
            return {"time": base + self._n, "bid": 2000.0, "ask": 2000.30,
                    "mid": 2000.15}

    pump = TickPump(_FlakyFeed(), interval=0.001)
    pump.run(seen.append, max_ticks=1, on_error=errors.append)
    assert len(errors) == 2
    assert [t["time"] for t in seen] == [base + 3]


def test_tick_error_alerts_owner_after_threshold(tmp_path):
    """Three consecutive tick failures page the owner once (mirrors
    the poll-failure threshold); a good tick re-arms it."""
    runner = _runner(tmp_path, senders=[_FakeSender()])
    assert runner._tick_error_streak == 0
    runner._note_tick_error(RuntimeError("boom"))
    runner._note_tick_error(RuntimeError("boom"))
    assert not runner.senders[0].texts
    runner._note_tick_error(RuntimeError("boom"))
    assert runner.senders[0].texts
    assert "tick" in runner.senders[0].texts[0].lower()
    # A completed tick resets the streak and re-arms the alert.
    runner._tick_error_streak = 0
    runner._tick_error_alerted = False
    runner._note_tick_error(RuntimeError("boom"))
    assert len(runner.senders[0].texts) == 1


def test_bad_tick_does_not_kill_handler_or_lose_the_command(tmp_path):
    """The screenshot state, end to end: the tick handler's poll
    raises once (a bug in the command path), the pump must survive,
    and the owner's /status — delivered while the handler was broken
    — must still be answered on the next tick. On main the raise
    propagates out of _handle, so the first call raises and no reply
    ever lands."""
    runner = _runner(tmp_path, senders=[_FakeSender()])
    runner._last_tick = _tick()
    stats = _stats()
    handler = runner._on_tick(stats)
    calls = []

    def _raising_poll(stats=None):
        calls.append(1)
        raise RuntimeError("boom in command poll")

    runner._poll_telegram_commands = _raising_poll
    handler(_tick(minutes=5))  # must not raise after the fix
    assert runner._tick_error_streak == 1
    assert len(calls) == 1
    # The command arrives on the next ticks: the first poll drains
    # the backlog (sync), the second answers.
    api = _FakeApi([
        _update_from("/status", ALERT_CHAT, OWNER_INT, update_id=1),
        _update_from("/status", ALERT_CHAT, OWNER_INT, update_id=2),
    ])
    state = {"n": 0}

    def _poll_via_api(stats=None):
        state["n"] += 1
        _poll_env(runner, api, synced=(state["n"] > 1))

    runner._poll_telegram_commands = _poll_via_api
    handler(_tick(minutes=6))
    handler(_tick(minutes=7))
    assert runner.senders[0].texts, "no reply landed for /status"
    assert runner._tick_error_streak == 0


def test_unexpected_pump_exit_alerts_owner(tmp_path, monkeypatch):
    """If the pump itself dies unexpectedly, the owner hears it in
    chat — on main runner.run() only journals runner_stopped, so a
    dead engine looks exactly like a deaf one."""

    class _RaisingPump:
        def __init__(self, feed, interval=None):
            pass

        def run(self, on_tick, *, max_ticks=None, on_idle=None,
                on_error=None):
            raise RuntimeError("pump exploded")

    monkeypatch.setattr(
        "goldenswing.execution.mt5_runner.TickPump", _RaisingPump)
    monkeypatch.setattr(
        MT5Runner, "_tg_api",
        lambda self, method, payload: {})
    monkeypatch.setattr(MT5Runner, "_get_playbooks", lambda self: [])
    runner = _runner(tmp_path, senders=[_FakeSender()])
    with pytest.raises(RuntimeError, match="pump exploded"):
        runner.run(max_ticks=1)
    assert any("stopped unexpectedly" in t
               for t in runner.senders[0].texts)


# ------------------------------------------------------- A: gate visibility


def test_denied_command_notifies_owner_channel(tmp_path):
    """A gated-out command must leave a trace the owner can SEE: on
    main the denial is journal-only, so a mis-set GS_TELEGRAM_OWNER_ID
    reads as total silence. After the fix the owner channel gets one
    rate-limited notice naming sender + gate — while the stranger
    still gets NO direct reply."""
    runner = _runner(tmp_path, senders=[_FakeSender()])
    api = _FakeApi([
        _update_from("/status", ALERT_CHAT, 99999, update_id=1)])
    _poll_env(runner, api)
    assert len(runner.senders[0].texts) == 1
    notice = runner.senders[0].texts[0]
    assert "99999" in notice
    assert "owner" in notice.lower()
    # No direct reply to the stranger: no sendMessage via the API.
    assert not any(m == "sendMessage" for m, _ in api.calls)
    # A second denied tap from the same sender stays quiet (1h window).
    api2 = _FakeApi([
        _update_from("/status", ALERT_CHAT, 99999, update_id=2)])
    _poll_env(runner, api2)
    assert len(runner.senders[0].texts) == 1


def test_startup_ping_names_gate_and_code(tmp_path, monkeypatch):
    """The startup ping must name the gate ids + code version, so the
    next screenshot settles in one glance whether the box runs the
    self-heal code and which ids the gate checks. On main the ping
    carries neither."""
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", ALERT_CHAT)
    monkeypatch.setenv("GS_TELEGRAM_OWNER_ID", OWNER)
    runner = _runner(tmp_path, senders=[_FakeSender()])
    runner._send_startup_ping({"trade_mode": 0, "equity": 50.34})
    assert runner.senders[0].texts
    ping = runner.senders[0].texts[0]
    assert ALERT_CHAT in ping
    assert OWNER in ping
    assert "code:" in ping


def test_code_version_is_a_real_marker():
    """_code_version must name this checkout (or say unknown
    honestly) — never a static string: the static __version__ is
    0.1.0 on every checkout and proves nothing."""
    from goldenswing.execution import mt5_runner as _mr
    fn = getattr(_mr, "_code_version", None)
    assert fn is not None, "no _code_version helper on the runner"
    assert fn()
    assert fn() != "0.1.0"


def test_poller_never_raises_out_of_the_loop(tmp_path, monkeypatch):
    """_poll_telegram_commands must never raise: on main a bug in the
    command path (router/context construction) propagates out of the
    tick handler and kills the pump. After the fix it journals and
    returns, and the next tick polls again."""
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "test-token")
    runner = _runner(tmp_path, senders=[_FakeSender()])
    runner._tg_synced = True
    runner._last_poll = 0.0
    # One real update to dispatch: with no updates the router is
    # never built and the raising stub is never exercised.
    runner._tg_api = _FakeApi([
        _update_from("/status", ALERT_CHAT, OWNER_INT, update_id=1)])
    runner._get_command_router = lambda: (_ for _ in ()).throw(
        RuntimeError("router exploded"))
    runner._poll_telegram_commands()  # must not raise
    notes = [r.get("text", "") for r in runner.journal.records()
             if "command poll failed" in str(r.get("text", ""))]
    assert notes, "poll failure left no journal trace"


def test_drain_does_not_eat_the_next_command(tmp_path):
    """The drain's trailing getUpdates "confirm" call used to fetch
    the next batch and throw it away: getUpdates is stateless
    server-side (the offset lives client-side), so the call
    confirmed nothing and silently ate any command arriving in
    that window — delivered, zero replies, no trace. After the fix
    there is no trailing call and the next command is answered.

    Production-shaped fake: one getUpdates returns the WHOLE
    backlog at once, as Telegram does — the drain eats the backlog
    only, never the update that arrives right after it."""
    runner = _runner(tmp_path, senders=[_FakeSender()])

    class _ServeAll(_FakeApi):
        def __call__(self, method, payload):
            self.calls.append((method, payload))
            if method == "getUpdates":
                out, self.updates = self.updates, []
                return {"result": out}
            return {"ok": True, "result": {}}

    api = _ServeAll([
        _update_from("/status", ALERT_CHAT, OWNER_INT, update_id=1),
        _update_from("/status", ALERT_CHAT, OWNER_INT, update_id=2),
    ])
    _poll_env(runner, api, synced=False)  # drains both, answers none
    assert not runner.senders[0].texts
    # A command arrives right after the drain (it is already queued
    # before the next poll — exactly the window the confirm call ate).
    api.updates.append(
        _update_from("/status", ALERT_CHAT, OWNER_INT, update_id=3))
    _poll_env(runner, api, synced=True)
    assert runner.senders[0].texts, \
        "command after the drain went unanswered (eaten by the drain)"
