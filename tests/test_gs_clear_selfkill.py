"""GS startup-clear SELF-KILL (2026-12-08, c06dea4).

Owner report: he pulled c06dea4 and started it; the engine that got
killed was the one he just started — as he pulled and started it, it
killed itself — and now it kills a ghost engine, because there was no
engine on it. His screenshot showed only the version line, then the
prompt came back — no clear result, no "starting engine (attempt 1)".

THE FINDING (settled from code at base c06dea4): now that kills actually
execute (c06dea4 fixed the None-runner bug that had made every kill a
no-op since 135ffec2), the clear kills without an age rule and without
re-verifying identity at the kill:
- the kill list takes EVERY other run_mt5.py row, whatever its age — so
  two concurrent starts kill EACH OTHER (mutual kill: each one's clear
  targets the other as "another supervisor", both die in their kill
  loops before any per-pid print, prompt back, no traceback). The old
  contract ("a newer supervisor is cleared too", pinned by
  test_second_supervisor_newer_is_cleared_too) IS the defect: the
  younger start must WIN, never be cleared by the older one.
- the kill itself never re-verifies the row: a pid that died and was
  reused between the sweep enumeration and the kill is killed blind
  (a ghost — the new holder is not a run_mt5.py process, or is a
  different run_mt5.py start). The presence check verifies identity,
  but the KILL does not.
- the killer has no self-guard: _terminate_pid_escalated will taskkill
  any pid it is handed, including the invoking process.
- a dateless row (no CreationDate) has no start time to prove age by,
  yet the old sort kills dateless rows FIRST.

Failing-first: every test here FAILS on base c06dea4 and passes after
(except the two PIN tests, which pass on both and guard against
over-correction).
"""
import os
from unittest import mock

from tests.test_gs_clear_reason import _ReasonRun, _supervisor_6140_rows
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _CHILD_CMD,
    _NEW,
    _OLD,
    _SUP_CMD,
    _cim_row,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)


def _supervisor_row(pid, created):
    return _cim_row(pid, created, _SUP_CMD)


def _engine_row(pid, created, parent=None):
    row = _cim_row(pid, created, _CHILD_CMD)
    if parent is not None:
        row["ParentProcessId"] = parent
    return row


def _taskkilled(run):
    return [p for p, _ in run.taskkills]


# ------------------------------------------------------- the self-guard


def test_killer_never_kills_invoking_process(tmp_path):
    """The killer NEVER kills the invoking process, no matter what list
    it was handed. Base: _terminate_pid_escalated taskkills os.getpid()
    itself (no self-guard — the ladder runs on any pid). Fixed: the
    guard returns early, no kill command runs, outcome.skipped ==
    'self'."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self())
    outcome = mod._terminate_pid_escalated(os.getpid(), run)
    assert os.getpid() not in _taskkilled(run), (
        "the killer taskkilled its own process")
    assert outcome.skipped == "self"
    assert outcome.dead is False


# ------------------------------------------------------- the age rule


def test_clear_never_kills_younger_supervisor(tmp_path):
    """A supervisor NEWER than self is NOT a target — the younger start
    wins. Base: the clear taskkills the newer supervisor (the old
    contract). Fixed: the newer supervisor is untouched, still live,
    and self spawns anyway."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _NEW)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the clear killed the newer supervisor")
    assert 4444 in run.live, "the newer supervisor must survive"
    assert len(spawn.calls) == 1, "self still spawns its engine"


def test_clear_never_kills_dateless_supervisor(tmp_path):
    """A supervisor row with NO CreationDate is never a target: its age
    is unprovable, so it may be a younger start. Base: the clear kills
    it (dateless rows sort first). Fixed: untouched, still live, self
    spawns."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, None)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the clear killed a dateless supervisor (age unprovable)")
    assert 4444 in run.live
    assert len(spawn.calls) == 1


def test_two_concurrent_starts_converge_to_younger(tmp_path):
    """THE MUTUAL KILL, reproduced: two supervisors A (older, 03:00)
    and B (younger, 04:00) run their clears in sequence — the race's
    outcome. Base: A's clear kills B, then B's clear (own row gone,
    PARTIAL table, deciding on the merged table) kills A — ZERO
    supervisors survive, nothing runs. Fixed: A's clear skips B
    (younger wins), B's clear kills A (older) — exactly one survivor,
    the younger."""
    mod = _load_run_mt5()
    rows = [_supervisor_row(5000, _OLD), _supervisor_row(6000, _NEW)]
    run = _ReasonRun(rows)
    journal_file = tmp_path / "mt5_journal.jsonl"
    alert = lambda t: None  # test-local alert sink
    with mock.patch.object(os, "getpid", return_value=5000):
        mod._startup_clear(tmp_path, journal_file, run, alert,
                           sleep_fn=lambda s: None)
    with mock.patch.object(os, "getpid", return_value=6000):
        mod._startup_clear(tmp_path, journal_file, run, alert,
                           sleep_fn=lambda s: None)
    assert 6000 not in _taskkilled(run), "the younger start was killed"
    assert 5000 in _taskkilled(run), "the older start was never killed"
    assert 6000 in run.live, "the younger start must survive"
    assert 5000 not in run.live, "the older start must be gone"


# ------------------------------------------------------- the identity gate


def test_clear_skips_pid_reused_by_non_run_mt5_process(tmp_path):
    """TOCTOU / ghost: pid 6140 is an old supervisor in the sweep
    enumeration, but by the time the kill runs the pid is held by a
    NON-run_mt5.py process (pid reuse). Base: the kill is issued for
    6140 anyway — the ghost is killed. Fixed: the gate re-verifies
    identity on a fresh enumeration, sees the cmdline mismatch, and
    skips — no kill command runs for 6140."""
    mod = _load_run_mt5()
    from tests.test_gs_supervisor_field_clear import _DynamicRun
    old = _supervisor_row(6140, "20261208090200.000000+000")
    reuse = _cim_row(6140, "20261208090200.000000+000",
                     "python.exe C:\\other\\tool.py")
    run = _DynamicRun(first=_rows_for_self(extra=[old]),
                      later=_rows_for_self(extra=[reuse]),
                      switch_after=1)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 6140 not in _taskkilled(run), (
        "the clear killed a pid reused by another process")
    assert 6140 in run.live, "the reuse process must survive"
    assert len(spawn.calls) == 1


def test_clear_skips_pid_reused_by_newer_run_mt5_start(tmp_path):
    """TOCTOU / ghost, second shape: pid 6140 is reused by a DIFFERENT
    run_mt5.py start (created 60s later — a new start, not the old
    twin). Base: the kill is issued. Fixed: the gate sees the start
    time mismatch and skips — the new start is never a target."""
    mod = _load_run_mt5()
    from tests.test_gs_supervisor_field_clear import _DynamicRun
    old = _supervisor_row(6140, "20261208090200.000000+000")
    reuse = _supervisor_row(6140, "20261208090300.000000+000")
    run = _DynamicRun(first=_rows_for_self(extra=[old]),
                      later=_rows_for_self(extra=[reuse]),
                      switch_after=1)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 6140 not in _taskkilled(run), (
        "the clear killed a pid reused by a newer run_mt5.py start")
    assert 6140 in run.live
    assert len(spawn.calls) == 1


def test_gate_skips_when_table_unreadable(tmp_path):
    """Never kill blind: when the process table goes unreadable between
    the sweep enumeration and the kill, the gate cannot verify identity
    — so no kill is issued, and the pid is reported still-present
    (LIVE TWIN), not declared dead. Base: the kill runs anyway (no
    gate). Fixed: zero taskkills for 6140, LIVE TWIN in the log."""
    mod = _load_run_mt5()
    run = _ReasonRun(_supervisor_6140_rows(), enum_fail_after=1)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 6140 not in _taskkilled(run), (
        "the clear killed a pid it could not re-verify")
    assert "LIVE TWIN" in _supervisor_log(tmp_path), (
        "an unverifiable pid must be reported as a live twin, "
        "never silently dropped")


# ------------------------------------------------------- the parent rule


def test_younger_supervisors_engine_is_not_killed(tmp_path):
    """A younger supervisor's engine is not a target either: its parent
    is the winning (younger) supervisor. Base: both the younger
    supervisor and its engine are killed. Fixed: both survive, self
    spawns."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(extra=[
        _supervisor_row(4444, _NEW),
        _engine_row(1111, _NEW, parent=4444)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run)
    assert 1111 not in _taskkilled(run), (
        "the clear killed the winning supervisor's engine")
    assert 4444 in run.live and 1111 in run.live
    assert len(spawn.calls) == 1


# ------------------------------------------------------- PINs (pass on base AND after)


def test_older_twin_and_engine_still_killed(tmp_path):
    """PIN: the normal case still works — an OLDER twin supervisor and
    its OLDER engine are still killed, and self spawns. The age rule
    must not over-correct into killing nothing."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(extra=[
        _supervisor_row(4444, _OLD),
        _engine_row(1111, _OLD, parent=4444)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run), "the older twin was not killed"
    assert 1111 in _taskkilled(run), "the older engine was not killed"
    assert 4444 not in run.live and 1111 not in run.live
    assert len(spawn.calls) == 1


def test_older_supervisors_younger_engine_is_killed(tmp_path):
    """PIN (orphan prevention): an OLDER supervisor's engine that is
    YOUNGER than self is still killed — its parent is being killed, so
    leaving it would orphan a live trader beside self's engine
    (double-trade)."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(extra=[
        _supervisor_row(4444, _OLD),
        _engine_row(1111, _NEW, parent=4444)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run)
    assert 1111 in _taskkilled(run), (
        "the older supervisor's younger engine must die with it — "
        "an orphan trader must not survive the clear")
    assert len(spawn.calls) == 1
