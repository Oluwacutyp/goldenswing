"""GS engine afresh (2026-12-05, owner order "start afresh"): the
execution core rebuilt around ONE stdio JSON-lines worker owning
all MetaTrader5 imports.

Failing-first prove:
  (a) an injected native hard-kill (SIGKILL mid-call) kills ONLY
      that call — the parent names the exact method + args in
      journal + console + mt5_NATIVE_KILL marker, continues, and
      the next call works after respawn.
  (b) a warmup eval whose native call hard-dies is skipped-by-name
      and the pump still starts.
  (c) full warmup -> Status -> order path on FakeMT5, through the
      isolated proxies (real MT5Executor in the worker, real risk
      path in the parent).

The worker is testable on Linux: the parent passes
GS_MT5_WORKER_MT5_MODULE="mt5_fakes:FakeMT5" and the worker imports
that module instead of the real MetaTrader5 package.  Real MT5 is
Windows-only and cannot run here — live proof stays owed after
pull + restart.
"""
import io
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import goldenswing.execution.mt5_worker as _mw
from goldenswing.alerts.commands import CommandContext
from goldenswing.execution.mt5_commands import _mt5_status
from goldenswing.execution.mt5_isolated import (
    IsolatedMT5Executor,
    IsolatedMT5Feed,
    NativeCallKilled,
    isolated_pair,
)
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.feed.mt5 import MT5FeedConfig, TickPump
from goldenswing.live.hierarchy import TimeframeStack

REPO_ROOT = str(Path(__file__).resolve().parent.parent)


def _fake_env(monkeypatch):
    """Point the worker at FakeMT5 (Linux-testable seam)."""
    monkeypatch.setenv("GS_MT5_WORKER_MT5_MODULE", "mt5_fakes:FakeMT5")


def _notes_sink():
    """(notes, callback): the journal stand-in for the kill report."""
    notes: list[str] = []

    def _cb(exc):
        notes.append(str(exc))

    return notes, _cb


def _open_floor(monkeypatch):
    """Let crafted-frame touches reach the native order leg: the
    frame's touches score ~44, below the live MACRO_SWING_OPEN
    floor — the isolation prove is about the native leg, not the
    scoring (the floor itself is covered by the battery's scoring
    tests).  Only the floor row is overridden; every other gate
    (hard lines, posture, journey, solvency, RiskGuards, margin,
    friction) still runs for real."""
    import goldenswing.execution.mt5_runner as _runner_mod

    monkeypatch.setattr(
        _runner_mod, "floor_for",
        lambda path: {"floor": 0.0})


def _pair(tmp_path, monkeypatch, *, feed_cfg=None):
    """Isolated (feed, executor) sharing one FakeMT5 worker."""
    _fake_env(monkeypatch)
    notes, cb = _notes_sink()
    feed, executor = isolated_pair(
        feed_cfg or MT5FeedConfig(tick_interval=0.001),
        on_native_kill=cb,
        marker_path=tmp_path / "mt5_NATIVE_KILL")
    return feed, executor, notes


def _runner(tmp_path, monkeypatch, *, feed=None, executor=None,
            sender=None, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False,
        **cfg_kw)
    return MT5Runner(cfg, feed=feed, executor=executor,
                      senders=[sender] if sender is not None else [])


def _journal_text(tmp_path):
    p = tmp_path / "mt5_journal.jsonl"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def make_d1_frame(n=1999, seed=7):
    """A D1 frame with real QM touches (same shape as the R4
    driver's — the FakeMT5 gentle uptrend has none)."""
    rng = np.random.default_rng(seed)
    rets = rng.normal(0, 15.0, size=n)
    close = 3700.0 + np.cumsum(rets)
    open_ = np.empty(n)
    open_[0] = 3700.0
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + rng.uniform(0, 6, size=n)
    low = np.minimum(open_, close) - rng.uniform(0, 6, size=n)
    idx = pd.date_range(end=pd.Timestamp("2026-12-04", tz="UTC"),
                        periods=n, freq="D")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close}, index=idx)


# ------------------------------------------------------------------ (a)
def test_native_hard_kill_kills_only_that_call(tmp_path, monkeypatch,
                                               capsys):
    """(a) SIGKILL mid-call: only that call dies; the parent names
    the exact method + args (journal + console + marker), continues,
    and the next call works after respawn."""
    feed, executor, notes = _pair(tmp_path, monkeypatch)
    try:
        tick = feed.tick()
        assert tick is not None and tick["bid"] > 0
        # Arm the kill: the NEXT worker call dies mid-call.
        feed.client.call("die_next", {})
        with pytest.raises(NativeCallKilled) as ei:
            feed.tick()
        exc = ei.value
        assert exc.method == "feed.tick"
        assert exc.pid and exc.pid > 0
        # Named three ways: journal callback, console, marker file.
        assert notes and "feed.tick" in notes[-1]
        assert str(exc.pid) in notes[-1]
        assert "feed.tick" in capsys.readouterr().out
        marker = (tmp_path / "mt5_NATIVE_KILL").read_text(
            encoding="utf-8")
        assert "feed.tick" in marker
        assert str(exc.pid) in marker
        # The next call works — the worker respawned lazily.
        tick2 = feed.tick()
        assert tick2 is not None and tick2["bid"] > 0
        # And the executor half shares the respawned worker: its
        # connection survived the feed-side death (one worker).
        assert executor.positions() == []
    finally:
        feed.client.stop()


def test_worker_python_error_is_a_reply_not_a_death(tmp_path,
                                                    monkeypatch):
    """A Python error inside the worker replies {"ok": false} — the
    pipe stays open and the next call still works.  Only a hard
    death closes the pipe."""
    feed, _executor, _notes = _pair(tmp_path, monkeypatch)
    try:
        with pytest.raises(RuntimeError, match="no_such_method"):
            feed.client.call("feed.no_such_method", {})
        assert feed.tick() is not None
    finally:
        feed.client.stop()


# ------------------------------------------------------------------ (b)
def test_warmup_eval_hard_dies_is_skipped_and_pump_starts(
        tmp_path, monkeypatch, capsys):
    """(b) A warmup eval whose native call hard-dies is skipped BY
    NAME (the killed method + args in journal + console + marker)
    and the tick pump still starts afterwards."""
    feed, executor, notes = _pair(tmp_path, monkeypatch)
    runner = _runner(tmp_path, monkeypatch, feed=feed,
                     executor=executor)
    _open_floor(monkeypatch)
    # The eval must reach the native order leg: warmup_scan
    # provenance is observation-only since the audit hard
    # refusal (no native call to kill), so drive it as a live
    # close with judgment shadow + market open isolated.
    runner.cfg.judgment_mode = "shadow"
    import goldenswing.live.market_hours as _mh
    monkeypatch.setattr(_mh, "xauusd_market_open", lambda dt: True)
    try:
        # The stack the eval + order path need, fetched through
        # the worker (history fetch through the proxy).
        runner._stack = TimeframeStack.from_frames(
            feed.warm_start_all())
        # Freshest QM touch sits at index 1793 (seed 7); slice so
        # it is inside the 1-bar validity window — an aged touch
        # is observation-only (execution isolation) and never
        # reaches the native leg this prove kills.
        frame = make_d1_frame().iloc[:1795]
        stats: dict = {}
        feed.client.call("die_next", {})
        # The step must NOT raise: skipped-by-name, continue.
        runner._warmup_step("qm_d1", runner._run_qm_d1, frame, stats,
                            source="live_close")
        journal = _journal_text(tmp_path)
        assert "warmup qm_d1 skipped" in journal, journal[-2000:]
        # The kill itself was named (method + args) by the proxy.
        assert notes and ("executor.symbol_spec" in notes[-1]
                          or "feed.account_state" in notes[-1]), notes
        out = capsys.readouterr().out
        assert "warmup qm_d1 skipped" in out, out[-2000:]
        marker = (tmp_path / "mt5_NATIVE_KILL").read_text(
            encoding="utf-8")
        assert "executor.symbol_spec" in marker \
            or "feed.account_state" in marker, marker
        # The pump still starts on the respawned worker.
        pump = TickPump(feed, interval=0.001)
        delivered = pump.run(lambda tick: None, max_ticks=2)
        assert delivered == 2
    finally:
        feed.client.stop()


# ------------------------------------------------------------------ (c)
def test_full_warmup_status_order_on_fake_mt5(tmp_path, monkeypatch,
                                              capsys):
    """(c) Full warmup -> Status -> order path on FakeMT5, all
    through the isolated proxies: the runner defaults to the
    worker-backed feed + executor, warmup completes, /status
    renders, and a QM touch reaches the broker through the same
    executor + risk path."""
    from tests.test_mt5_startup_progress import RecordingSender

    _fake_env(monkeypatch)
    sender = RecordingSender()
    runner = _runner(tmp_path, monkeypatch, sender=sender)
    # Judgment in shadow for this prove: the crafted frame's
    # touch is a genuine judgment abstention (LONG fights the
    # measured direction) — judgment's own verdicts are covered
    # by its own tests.  The afresh prove is the execution core:
    # warmup -> Status -> order through the worker.  Shadow is
    # the documented pre-promotion posture (judgment_mode
    # config, runner 3765); every other gate (hard lines,
    # posture, journey, floor, solvency, RiskGuards, margin,
    # friction) still runs for real.
    runner.cfg.judgment_mode = "shadow"
    # Full run: defaults become the isolated proxies; warmup runs;
    # the pump delivers ticks.  (No feed/executor injected — the
    # run() defaults are the prove target.)
    stats = runner.run(max_ticks=2)
    assert stats["ticks"] == 2
    assert runner.feed is not None and runner.executor is not None
    assert isinstance(runner.feed, IsolatedMT5Feed)
    assert isinstance(runner.executor, IsolatedMT5Executor)
    assert any(t.startswith("MT5 engine started")
               for t in sender.texts)
    # Warmup "done" lines ride the Telegram progress sender, not
    # the journal (the journal carries the eval records).
    assert any("warmup qm_d1 done" in t for t in sender.texts)
    assert any("warmup qm_m5 done" in t for t in sender.texts)
    journal = _journal_text(tmp_path)
    assert "qm_d1" in journal

    def _pull_fresh_tick():
        # Fresh tick before a live-feed prove: FakeMT5's tick
        # clock advances 1s per tick call while warmup advances
        # the wall clock in real seconds — under CPU contention
        # the last noted tick goes stale (>120s) and /status
        # rightly reads STALE / the audit-P0 feed gate rightly
        # refuses the order (battery36 order-leg red, battery38
        # status red at tick 122s ago).  The prove is status +
        # order path on a live feed: pull ticks through the
        # worker until the tick clock is fresh against the
        # wall, then note it exactly as _on_tick does.  The
        # stale readings themselves still run for real.
        from datetime import datetime, timedelta, timezone

        for _ in range(20000):
            tick = runner.feed.tick()
            if tick is None:
                break
            runner._last_tick = tick
            runner._health.note_tick(tick.get("time"))
            tick_time = tick.get("time")
            if tick_time is not None and tick_time >= (
                    datetime.now(timezone.utc)
                    - timedelta(seconds=30)):
                break

    _pull_fresh_tick()
    # Status renders from the live runner state.
    ctx = CommandContext(
        journal=runner.journal,
        journal_path=runner.cfg.journal_path,
        mt5_control=runner,
        feed_status=runner.feed.poll_status())
    res = _mt5_status(ctx, [])
    assert "MT5 ENGINE STATUS" in res.text
    assert "🟢 LIVE" in res.text
    assert "timeframe" in res.text and "last bar" in res.text
    # Order path: a crafted D1 frame with real touches, through
    # the SAME executor + risk path (no injected FakeExecutor).
    # The floor is opened so the touches reach the order leg.
    _open_floor(monkeypatch)
    # The bounded prove run returned, so run()'s finally latched
    # _stopped — a deliberate stop, and since risk11b a stopped
    # runner rightly refuses at broker send (path.paused).  The
    # order leg proves the LIVE engine's path, so it runs in the
    # state run() itself restores at start (restart loop reuses
    # this object); the stopped-send refusal stays risk11b's.
    runner._stopped = False
    # Market-hours override: the eval runs on the real wall
    # clock (today is a weekend — the weekly calendar is
    # closed).  The prove is the order path through the worker,
    # not market hours (covered by the calendar's own tests);
    # the broker flag (FakeMT5 via the worker) still runs.
    import goldenswing.live.market_hours as _mh

    monkeypatch.setattr(_mh, "xauusd_market_open",
                        lambda dt: True)
    # The Friday-close gate reads the same weekend wall clock
    # (battery58: regime.session refusal) — same override,
    # same reason; the gate itself is covered by
    # test_entry_gates.
    import goldenswing.execution.mt5_runner as _mr

    monkeypatch.setattr(_mr, "is_friday_close",
                        lambda now, hour=None: False)
    feed, executor = runner.feed, runner.executor
    # Fresh tick again before the order leg (see _pull_fresh_tick
    # above): status rendering may itself have aged the tick.
    _pull_fresh_tick()
    # Same fresh-touch slice as (b); reset the qm_d1 cursor so the
    # crafted frame's touch is evaluated, not deduped against the
    # warmup frame's cursor.
    frame = make_d1_frame().iloc[:1795]
    runner._qm_d1_last_logged = None  # ts cursor
    stats2: dict = {}
    # Live-close provenance: warmup_scan is observation-only
    # since the audit hard refusal and never reaches the broker.
    runner._warmup_step("qm_d1", runner._run_qm_d1, frame, stats2,
                        source="live_close")
    journal2 = _journal_text(tmp_path)
    assert "qm_d1" in journal2 and "touch" in journal2
    # The order reached the broker: a market fill is a position,
    # a limit/stop is a resting pending — either way the worker's
    # FakeMT5 holds it.
    positions = executor.positions()
    pendings = executor.pending_orders()
    assert positions or pendings, (
        "no order reached the broker: "
        f"positions={positions} pendings={pendings}\n"
        f"{journal2[-3000:]}")
    try:
        feed.client.stop()
    except Exception:  # noqa: BLE001, S110 - test teardown never
        # fails the test (the worker is already dead or stopped).
        pass


class _BrokenStdout:
    """A stdout whose write raises the Windows broken-pipe errno (EINVAL)."""


    def write(self, text):
        raise OSError(22, "Invalid argument")

    def flush(self):
        pass


def test_worker_reply_write_failure_exits_cleanly(monkeypatch):
    """Moved from tests/test_gs_engine_death_killer4.py (round 4,
    deleted with the claim machinery 2026-12-07): the worker dies
    writing a reply to a closed pipe (its engine died first) with
    an uncaught OSError + exit 1. The worker's contract is 'reply,
    never die': a failed write must end the loop cleanly (return 0)
    so the engine — when alive — sees EOF and respawns it, instead
    of a traceback that reads as the killer."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        '{"id": 1, "method": "ping", "args": {}}\n'))
    monkeypatch.setattr(sys, "stdout", _BrokenStdout())
    assert _mw.main() == 0
