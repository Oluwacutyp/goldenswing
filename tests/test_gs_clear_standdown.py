"""GS startup-clear NEWEST WINS — no stand-down (2026-12-08, pid 1372).

The 05da148 stand-down and the 3f4d968 resolution wait are REMOVED.
Both left nobody running an engine: the younger exited (or waited
180s, took over, and then died without spawning) while the older
died without spawning. The owner is right — when he starts it, it
starts. There is no waiting for an older pid.

THE CONTRACT NOW: the NEWEST start wins. It clears every other
same-copy run_mt5.py process — fresh or stale — and spawns
immediately. The older start never clears the newer one (the age
rule: a younger start is never a kill target, so two concurrent
starts converge to the newest). A row that is an ANCESTOR of this
start (its parent, grandparent, ...) is never a target — a venv
launcher parent is self-family, not a competitor.

Failing-first: the newest-wins tests FAIL on base 3f4d968 (the
younger waits 180s and stands down / takes over) and pass after.
The PINs (older never kills younger, stale older killed, foreign
row untouched) pass on base AND after.
"""
from tests.test_gs_clear_fallback_now import _taskkilled
from tests.test_gs_clear_phantom import _foreign_supervisor_row
from tests.test_gs_clear_reason import _ReasonRun
from tests.test_gs_clear_selfkill import _supervisor_row
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _OLD,
    _SELF_CREATED,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# Self (younger/newest) at 03:01; the fresh older start at 03:00:30.
_YOUNGER = "20261206030100.000000+000"
_FRESH_OLDER = "20261206030030.000000+000"


def test_younger_kills_fresh_older_immediately(tmp_path):
    """NEWEST WINS (2026-12-08, pid 1372): a start that arrives while
    an OLDER supervisor is still FRESH (30s old) kills it at once
    and spawns — no waiting, no standing down. Base (3f4d968): the
    younger waits 180s, takes over, and dies without spawning.
    Fixed: the older is cleared and this start spawns."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _FRESH_OLDER)],
        self_created=_YOUNGER))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run), (
        "the newest start must clear the fresh older start at once")
    assert 4444 not in run.live, "the fresh older start must be gone"
    assert len(spawn.calls) == 1, (
        "the newest start must spawn immediately")
    assert "standing down" not in _supervisor_log(tmp_path), (
        "there is no stand-down anymore")
    assert "waiting for supervisor" not in _supervisor_log(tmp_path), (
        "the start never waits for an older supervisor")


def test_ancestor_supervisor_never_killed(tmp_path):
    """ANCESTOR RULE (2026-12-08 pid 1372): a supervisor row that is
    an ANCESTOR of this start — this start's own parent — is never
    a kill target, even though it is older. A venv launcher parent
    is self-family. The start proceeds and spawns with the ancestor
    still alive."""
    mod = _load_run_mt5()
    rows = _rows_for_self(
        extra=[_supervisor_row(4444, _FRESH_OLDER)],
        self_created=_YOUNGER)
    rows[0]["ParentProcessId"] = 4444
    run = _ReasonRun(rows)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "an ancestor of this start must never be killed")
    assert 4444 in run.live, "the ancestor start must survive"
    assert len(spawn.calls) == 1, (
        "the start spawns with its ancestor still alive")


# ------------------------------------------------------- PINs (pass on base AND after)


def test_younger_kills_stale_older(tmp_path):
    """PIN: a STALE older supervisor (61 minutes old) is still a kill
    target — the newest start clears it and spawns, on base and
    after."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _OLD)], self_created=_YOUNGER))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run), (
        "a stale older supervisor must still be killed")
    assert 4444 not in run.live
    assert len(spawn.calls) == 1


def test_older_does_not_kill_younger(tmp_path):
    """PIN: the OLDER start never kills a younger row — it skips the
    younger (the age rule) and spawns. Newest wins is one-way: the
    older never clears the newer one."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _YOUNGER)],
        self_created=_SELF_CREATED))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "a younger start is never a kill target")
    assert 4444 in run.live
    assert len(spawn.calls) == 1, "the older start still spawns"
    assert "standing down" not in _supervisor_log(tmp_path), (
        "the older start must not stand down for a younger row")


def test_foreign_fresh_older_does_not_block(tmp_path):
    """PIN: a fresh older supervisor from a DIFFERENT copy neither
    gets killed nor blocks this start — different copies do not
    interfere. Self spawns, on base and after."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_foreign_supervisor_row(4444, _FRESH_OLDER)],
        self_created=_YOUNGER))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "a different-copy row is never killed")
    assert 4444 in run.live
    assert len(spawn.calls) == 1, (
        "a foreign row must not block this start")
    assert "standing down" not in _supervisor_log(tmp_path)
