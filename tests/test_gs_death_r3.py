"""GS live defect ROUND 3 (2026-12-05): the engine died AGAIN after a
clean start, on a9ec8966 — the 12:10 restart exited mid-warmup qm_d1
looking clean (prompt back, no traceback), and the in-process restart
loop never relaunched it.

The deduction: ``_warmup_step``'s finally ALWAYS prints "warmup qm_d1
done" on any Python exception — the console shows no "done" line, so
the finally never ran: the process died WITHOUT Python unwinding (a
hard kill: native crash, os._exit, external termination).  No
in-process loop can relaunch that.  The fix is the loop OUTSIDE the
process (a supervisor in scripts/run_mt5.py), plus a process
heartbeat so the next start can name a hard kill, plus a clean-stop
file so the supervisor never restarts a deliberate stop.

Failing-first: every test here fails on the a9ec8966 base.

AFRESH (2026-12-05): the R3 supervisor + its tests are GONE —
the rebuild (test_gs_engine_afresh.py) isolates the native
calls in a worker instead of restarting the process.  What
stays here: _run_with_restart, the sole-poller claim, the
heartbeat report, the clean-stop file, the watchdog thread.
"""
import importlib.util
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from goldenswing.execution.sole_poller import claim_sole_poller
from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    FakeRun,
    _cim_row,
)
from tests.test_mt5_startup_progress import RecordingSender, _runner


def _load_run_mt5():
    """scripts/run_mt5.py as a module (it is a script, not a package)."""
    path = Path(__file__).resolve().parent.parent / "scripts" / "run_mt5.py"
    spec = importlib.util.spec_from_file_location("run_mt5", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------- in-process loop: SystemExit


def test_run_with_restart_restarts_on_system_exit():
    """R3-9: a SystemExit out of run() is a bug (code calling
    sys.exit()), not a stop — the in-process loop restarts it.
    KeyboardInterrupt still re-raises (D4 in test_gs_engine_death)."""
    mod = _load_run_mt5()
    calls = []

    class _FakeRunner:
        def __init__(self):
            self.journal = _FakeJournal()
            self._last_death = None

        def run(self, max_ticks=None):
            calls.append(1)
            if len(calls) == 1:
                raise SystemExit(1)
            return {"ticks": 3}

    class _FakeJournal:
        def log_note(self, text):
            pass

    stats = mod._run_with_restart(
        _FakeRunner(), None, sleep_fn=lambda s: None, max_restarts=3)
    assert stats == {"ticks": 3}
    assert len(calls) == 2


# ------------------------------------------- supervisor never a victim


def test_claim_never_lists_or_kills_supervisor(tmp_path, monkeypatch):
    """R3-10: the supervisor runs the same run_mt5.py script but
    never polls — the claim must never list it, yield to it, or
    kill it (a child killing its own supervisor would orphan
    itself and kill the restart loop).  On base the supervisor pid
    is treated as an older duplicate engine and terminated."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.setenv("GS_MT5_SUPERVISOR_PID", "4444")
    out = claim_sole_poller(own_pid=5555, run=fake)
    pids = [c["pid"] for c in out["consumers"]]
    assert 4444 not in pids
    assert 4444 not in out["killed"]
    assert 4444 not in fake.taskkills
    assert 3333 in out["killed"]  # older duplicate still killed
    assert out["checked"] == 2


# ------------------------------------------------------- heartbeat


def _heartbeat(tmp_path, *, age_s, phase="warmup:qm_d1"):
    now = time.time()
    data = {"pid": 99999, "run_id": "deadbeef0001",
            "code": "a9ec8966",
            "started_at": datetime.fromtimestamp(
                now - 3600, tz=timezone.utc).isoformat(),
            "last_beat_at": now - age_s,
            "last_beat_iso": datetime.fromtimestamp(
                now - age_s, tz=timezone.utc).isoformat(),
            "phase": phase}
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps(data))
    return data


def test_stale_heartbeat_reported_as_hard_kill(tmp_path):
    """R3-11: a stale heartbeat with NO marker means the previous
    run died without Python unwinding — the next start names it
    (last beat time + phase) instead of guessing."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    _heartbeat(tmp_path, age_s=120)
    runner._report_previous_death()
    assert any("died without a clean stop" in t
               and "warmup:qm_d1" in t for t in sender.texts), \
        sender.texts
    assert not (tmp_path / "mt5_HEARTBEAT").exists()


def test_fresh_heartbeat_left_alone(tmp_path):
    """R3-12: a FRESH heartbeat belongs to a live engine (another
    copy running) — never reported, never deleted.  The read API
    itself is new (base has no heartbeat to read at all)."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    _heartbeat(tmp_path, age_s=2)
    assert runner._read_process_heartbeat()["phase"] == "warmup:qm_d1"
    runner._report_previous_death()
    assert sender.texts == []
    assert (tmp_path / "mt5_HEARTBEAT").exists()


def test_marker_takes_precedence_over_heartbeat(tmp_path):
    """R3-13: a named death supersedes the heartbeat — one death is
    never reported twice."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    (tmp_path / "mt5_DEATH").write_text(
        "2026-12-05T19:08:48Z RuntimeError: boom\n",
        encoding="utf-8")
    _heartbeat(tmp_path, age_s=120)
    runner._report_previous_death()
    assert any("previous run died —" in t and "boom" in t
               for t in sender.texts), sender.texts
    assert not any("without a clean stop" in t
                   for t in sender.texts), sender.texts
    assert not (tmp_path / "mt5_HEARTBEAT").exists()


def test_heartbeat_write_shape(tmp_path):
    """R3-14: the heartbeat names the run, the code, and the phase
    it died in — the next start's evidence, not a guess."""
    runner = _runner(tmp_path)
    runner._run_id = "testrun123"
    runner._tg_warmup_step = "qm_d1"
    runner._tg_process_started_ts = int(time.time())
    runner._write_process_heartbeat()
    data = json.loads(
        (tmp_path / "mt5_HEARTBEAT").read_text(encoding="utf-8"))
    assert data["pid"] == os.getpid()
    assert data["run_id"] == "testrun123"
    assert data["phase"] == "warmup:qm_d1"


def test_clean_stop_writes_stopped_file(tmp_path):
    """R3-15: a normal run() return (kill switch / stop() /
    max-ticks) leaves a clean-stop file and NO heartbeat — the
    supervisor reads the file and does not restart."""
    runner = _runner(tmp_path)
    stats = runner.run(max_ticks=1)
    assert stats["ticks"] == 1
    assert (tmp_path / "mt5_STOPPED").exists()
    assert not (tmp_path / "mt5_HEARTBEAT").exists()


def test_watchdog_thread_restarts_after_run(tmp_path):
    """R3-16: run()'s finally ends the watchdog thread — after an
    in-process restart the old code kept the dead thread object
    and never started a new one, so the second run had no stuck-
    warmup page and no heartbeat.  The thread must restart."""
    runner = _runner(tmp_path)
    try:
        runner._start_watchdog_thread()
        first = runner._tg_watchdog_thread
        assert first.is_alive()
        runner._stopped = True
        first.join(timeout=5)
        assert not first.is_alive()
        runner._stopped = False
        runner._start_watchdog_thread()
        second = runner._tg_watchdog_thread
        assert second is not first
        assert second.is_alive()
    finally:
        runner._stopped = True
        thread = getattr(runner, "_tg_watchdog_thread", None)
        if thread is not None:
            thread.join(timeout=5)
