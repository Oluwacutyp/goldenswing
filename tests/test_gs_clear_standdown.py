"""GS startup-clear STAND DOWN (2026-12-08, pid 5700).

Owner screenshot (11:55 UTC): he pulled 6f308d9 and started it. The
first sight named ANOTHER start — supervisor pid 5700, same copy,
started 2026-12-08 11:55 UTC, parent 6492 (the task) — and then his
window died again, after the first-sight print, before any kill
print. The fallback-now fix did not stop his window dying, because
the killer is not the fallback: pid 5700 is a YOUNGER start, and the
age rule says the younger wins — so the task's later start kills his
manual start. One survivor by design, but it is never HIS window.

THE FIX: a start never kills a FRESH older supervisor. A supervisor
row that started within _SUPERVISOR_FRESH_SECONDS of this start is a
start still in progress — the one he started — not a stale twin. The
younger start STANDS DOWN: it waits (bounded) for the older to die,
and if it is still there, this start exits cleanly (code 0, a printed
reason) WITHOUT spawning. Only a STALE older supervisor (older than
the fresh window) is a kill target. The older start never stands down
for a younger row — it kills it, as before.

Failing-first: tests 1 and 3 FAIL on base 6f308d9 and pass after.
Tests 2, 4, 5 are PINs: stale older still killed, older still kills
younger, foreign fresh older neither killed nor stood down for.
"""
from tests.test_gs_clear_fallback_now import _taskkilled
from tests.test_gs_clear_phantom import _foreign_supervisor_row
from tests.test_gs_clear_reason import _ReasonRun
from tests.test_gs_clear_selfkill import _supervisor_row
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _OLD,
    _SELF_CREATED,
    _DynamicRun,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# Self (younger) at 03:01; the fresh older start at 03:00:30 — 30s
# older, inside the fresh window.
_YOUNGER = "20261206030100.000000+000"
_FRESH_OLDER = "20261206030030.000000+000"


def test_younger_stands_down_for_fresh_older(tmp_path):
    """A start that arrives while an OLDER supervisor is still FRESH
    (30s old) stands down: it kills nothing, spawns nothing, and
    exits cleanly with a printed reason. Base: the younger kills the
    older (age rule) and spawns — his window dies. Fixed: the older
    start survives, this one stands down."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _FRESH_OLDER)],
        self_created=_YOUNGER))
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the younger start killed a fresh older start")
    assert 4444 in run.live, "the fresh older start must survive"
    assert len(spawn.calls) == 0, (
        "a stood-down start must not spawn an engine")
    assert rc == 0, "a stand-down is a clean exit, not a failure"
    assert "standing down" in _supervisor_log(tmp_path), (
        "the stand-down must say so on the console and in the log")


def test_younger_takes_over_when_fresh_older_dies_during_wait(tmp_path):
    """The WAIT: the fresh older start dies while this start waits.
    This start proceeds as the winner and spawns — it never killed
    the older one (it died on its own). Base: the younger kills the
    older immediately. Fixed: no taskkill for it, but the engine
    still spawns."""
    mod = _load_run_mt5()
    first = _rows_for_self(extra=[_supervisor_row(4444, _FRESH_OLDER)],
                           self_created=_YOUNGER)
    later = _rows_for_self(self_created=_YOUNGER)
    run = _DynamicRun(first=first, later=later, switch_after=2)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the older start died on its own — the younger must not "
        "have killed it")
    assert 4444 not in run.live
    assert len(spawn.calls) == 1, (
        "the younger must take over and spawn once the older is gone")


# ------------------------------------------------------- PINs (pass on base AND after)


def test_younger_kills_stale_older(tmp_path):
    """PIN: a STALE older supervisor (61 minutes old) is still a kill
    target — freshness is a 60-second window, not a blanket older
    exemption. The younger kills it and spawns, on base and after."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _OLD)], self_created=_YOUNGER))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run), (
        "a stale older supervisor must still be killed")
    assert 4444 not in run.live
    assert len(spawn.calls) == 1


def test_older_does_not_stand_down_for_younger(tmp_path):
    """PIN: the OLDER start never stands down for a younger row — it
    skips the younger (the age rule: a younger start is never a kill
    target) and spawns. The stand-down is one-way: only the younger
    yields to a fresh older. The younger, on its own side, kills the
    older or stands down — never this start's problem."""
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


def test_foreign_fresh_older_does_not_trigger_stand_down(tmp_path):
    """PIN: a fresh older supervisor from a DIFFERENT copy neither
    triggers a stand-down nor gets killed — different copies do not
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
        "a foreign row must not make this start stand down")
    assert "standing down" not in _supervisor_log(tmp_path)
