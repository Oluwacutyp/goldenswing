"""GS engine death, round 4 — a yielded standby's re-check kills the starting engine
(2026-12-07).

The 11:43 screenshot: the box IS on 5fcfbe2 (the version line works on every attempt),
yet attempts 1–4 die exit 1, phase startup, each reaching the MN1 history fetch — and
attempt 1 carries the first traceback ever: mt5_worker.py:249
``out.write(json.dumps(reply) + "\\n")`` -> ``OSError: [Errno 22] Invalid argument``.

Causal order (WORKLOG §1, proven): the ENGINE died first (external taskkill — no Python
event: no traceback, no "MT5 engine died:", no "FAILED to start"); the worker's write
failed because the engine's death closed its stdout pipe (EINVAL is the Windows
broken-pipe errno; dropping the Popen ref while the child lives leaves the write
succeeding — only the parent exiting breaks it). The killer is a YIELDED standby
engine's ``_yielded_recheck``: the starting engine's poll heartbeat goes stale during
its multi-minute warm start (poller stuck in the claim enumeration / blocked on the
shared client lock behind ``warm_start_all``), so the standby judges it deaf and
taskkills it. The claim path already exempts never-polled holders (polls==0); the peek
path does not.

The fix: (1) the watchdog refreshes the poll heartbeat during startup (pump not started),
so a starting engine proves it is alive; (2) the peek path never kills a polls==0 holder;
(3) a failed worker reply write exits cleanly instead of tracing back.

Failing-first: every [FF] test here fails on the 5fcfbe2 base. GUARD tests pin behaviour
the fix must NOT change.
"""
import io
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import goldenswing.execution.mt5_worker as _mw
import goldenswing.execution.sole_poller as _sp
from tests.test_mt5_startup_progress import _runner

_HOLDER_PID = 4242


def _stale_heartbeat(path, *, polls, age_s=300.0, pid=None):
    """A poll heartbeat file whose last poll is ``age_s`` old."""
    now = datetime.now(timezone.utc)
    data = {"pid": pid if pid is not None else os.getpid(),
            "code": "test",
            "started_at": (now - timedelta(seconds=600)).isoformat(),
            "last_poll_at": (now - timedelta(seconds=age_s)).isoformat(),
            "polls": polls}
    path = Path(path)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def _hb(tmp_path, pid=None):
    return _sp._read_heartbeat(str(tmp_path), pid if pid is not None
                               else os.getpid())


def test_watchdog_refreshes_poll_heartbeat_during_startup(tmp_path):
    """[FF] While the pump has not started, the watchdog refreshes the poll heartbeat
    even though no poll ever succeeded: a starting engine is alive, not deaf. On the
    base the watchdog never touches the poll heartbeat, so a stale one stays stale and
    the standby's re-check judges the engine deaf."""
    runner = _runner(tmp_path)
    runner._tg_pump_started = False
    _stale_heartbeat(runner._poll_heartbeat_path(), polls=0)
    assert _hb(tmp_path)["polls"] == 0
    runner._refresh_startup_poll_heartbeat()
    fresh = _hb(tmp_path)
    assert fresh is not None
    age = (datetime.now(timezone.utc)
           - fresh["last_poll_at"]).total_seconds()
    assert age < 10.0
    assert fresh["polls"] == 0


def test_watchdog_does_not_refresh_poll_heartbeat_once_live(tmp_path):
    """[FF] Once the pump has started, the poller owns the heartbeat — the watchdog
    must NOT refresh it, or a genuinely dead poller would look alive forever and the
    standby could never take over. On the base this fails with AttributeError (the
    method does not exist); after the fix it proves the bound."""
    runner = _runner(tmp_path)
    runner._tg_pump_started = True
    _stale_heartbeat(runner._poll_heartbeat_path(), polls=3)
    runner._refresh_startup_poll_heartbeat()
    stale = _hb(tmp_path)
    assert stale is not None
    age = (datetime.now(timezone.utc)
           - stale["last_poll_at"]).total_seconds()
    assert age >= 290.0


def test_watchdog_loop_refreshes_startup_heartbeat(tmp_path):
    """[FF] The real watchdog loop — not just the helper — refreshes the poll heartbeat
    while the engine is still starting up. This pins the wiring: the loop calls the
    refresh every second until the pump starts."""
    runner = _runner(tmp_path)
    runner._tg_pump_started = False
    runner._stopped = False
    _stale_heartbeat(runner._poll_heartbeat_path(), polls=0)
    thread = threading.Thread(target=runner._watchdog_loop, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10.0
        fresh = None
        while time.monotonic() < deadline:
            fresh = _hb(tmp_path)
            if fresh is not None and (datetime.now(timezone.utc)
                                      - fresh["last_poll_at"]
                                      ).total_seconds() < 10.0:
                break
            time.sleep(0.2)
        assert fresh is not None
        age = (datetime.now(timezone.utc)
               - fresh["last_poll_at"]).total_seconds()
        assert age < 10.0
    finally:
        runner._stopped = True
        thread.join(timeout=5.0)


def _yielded_runner(tmp_path, monkeypatch, *, polls):
    """A yielded runner facing a holder, with the claim + peek + kill stubbed.

    The holder is old enough to judge (started 300s ago), has no fresh heartbeat, and
    a command sent 200s ago (after the holder started) sits unanswered — the exact
    shape the standby's peek-kill fires on. ``polls`` is the holder's poll count:
    0 = never polled (still starting up), >=1 = polled, then went deaf.
    """
    runner = _runner(tmp_path)
    holder_started = datetime.now(timezone.utc) - timedelta(seconds=300)
    outcome = {"takeover": [], "yield_to": [_HOLDER_PID], "note": "",
               "consumers": [{"pid": _HOLDER_PID, "answering": False,
                              "started": holder_started, "polls": polls}]}
    monkeypatch.setattr(_sp, "claim_sole_poller",
                        lambda **kw: outcome)
    killed = []
    monkeypatch.setattr(
        _sp, "terminate_processes",
        lambda pids, run=None: (killed.extend(list(pids)) or list(pids),
                                []))
    stale_date = int((datetime.now(timezone.utc)
                      - timedelta(seconds=200)).timestamp())
    runner._tg_api = lambda method, params: {
        "result": [{"update_id": 7,
                    "message": {"date": stale_date}}]}
    runner._tg_offset = 0
    runner._send_alert = lambda *a, **k: None
    runner._tg_yielded = True
    runner._tg_yielded_to = [_HOLDER_PID]
    runner._tg_yielded_since = time.monotonic() - 200.0
    runner._tg_yielded_recheck_ts = 0.0
    return runner, killed


def test_yielded_recheck_never_peek_kills_never_polled_holder(
        tmp_path, monkeypatch):
    """[FF] A holder that never polled (polls==0) is still starting up — the standby's
    peek must never terminate it, whatever stale update sits unanswered. The claim
    path already exempts it (sole_poller._is_deaf); the peek path does not, and that
    is the hole that kills the starting engine mid-warm-start."""
    runner, killed = _yielded_runner(tmp_path, monkeypatch, polls=0)
    runner._yielded_recheck({})
    assert killed == []


def test_yielded_recheck_still_peek_kills_polled_deaf_holder(
        tmp_path, monkeypatch):
    """GUARD: a holder that polled and then went deaf IS still terminated — the
    polls==0 exemption must not neuter the real deaf-holder kill."""
    runner, killed = _yielded_runner(tmp_path, monkeypatch, polls=5)
    runner._yielded_recheck({})
    assert killed == [_HOLDER_PID]


def test_consumer_entry_carries_polls(tmp_path):
    """[FF] The claim's consumer inventory carries the holder's poll count, so the
    standby's re-check can tell 'never polled (still starting up)' from 'polled,
    then went deaf'. On the base the entry has no polls field at all."""
    now = datetime.now(timezone.utc)
    proc = _sp.EngineProcess(pid=_HOLDER_PID, command_line="run_mt5.py",
                             created=now - timedelta(seconds=300))
    hb = {"pid": _HOLDER_PID, "code": "test",
          "started_at": now - timedelta(seconds=300),
          "last_poll_at": now - timedelta(seconds=300),
          "polls": 0}
    entry = _sp._consumer_entry(proc, os.getpid(), now, set(), set(),
                                now=now, heartbeats={_HOLDER_PID: hb})
    assert entry["polls"] == 0


class _BrokenStdout:
    """A stdout whose write raises the Windows broken-pipe errno (EINVAL)."""

    def write(self, text):
        raise OSError(22, "Invalid argument")

    def flush(self):
        pass


def test_worker_reply_write_failure_exits_cleanly(monkeypatch):
    """[FF] The worker dies writing a reply to a closed pipe (its engine died first)
    with an uncaught OSError + exit 1. The worker's contract is 'reply, never die':
    a failed write must end the loop cleanly (return 0) so the engine — when alive —
    sees EOF and respawns it, instead of a traceback that reads as the killer."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        '{"id": 1, "method": "ping", "args": {}}\n'))
    monkeypatch.setattr(sys, "stdout", _BrokenStdout())
    assert _mw.main() == 0
