"""GS startup-clear STAND DOWN — RESOLUTION (2026-12-08, pid 5960).

The 05da148 stand-down is not enough. The owner ran the new code
with ONLY the python command — no pull, no Activate — and a competing
start (pid 5960, same parent 6492) still appeared seconds before his
start, so his start stood down. The pull/Activate were never the
trigger. The defect is the wait itself: the younger waits 60s, the
older is still in its slow clear (not dead, not spawned), so the
younger exits — and the older then dies without spawning, so NOBODY
runs an engine. The engine never starts.

THE FIX (resolution wait): the younger waits until the fresh older
supervisor RESOLVES — it spawns an engine, or it dies — and takes
over if the older is still stuck with no engine when the bound
(180s) expires. The true stand-down is now ONLY when the older
actually starts the engine. The wait prints progress, so the console
never looks dead while the younger stands by.

Failing-first: both tests FAIL on base 05da148 and pass after.
- test_younger_stands_down_when_fresh_older_spawns_engine: base
  stands down on timeout (log says "is already starting", never
  "started the engine") — the log wording is the tell.
- test_wait_prints_progress_not_silence: base prints nothing during
  the wait — no "waiting for" line at all.
"""
from tests.test_gs_clear_fallback_now import _taskkilled
from tests.test_gs_clear_reason import _ReasonRun
from tests.test_gs_clear_selfkill import _engine_row, _supervisor_row
from tests.test_gs_clear_standdown import _FRESH_OLDER, _YOUNGER
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _DynamicRun,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# The older supervisor spawns its engine 15s after it started —
# after the older (03:00:30), before this start (03:01).
_SPAWNED_ENGINE = "20261206030045.000000+000"


def test_younger_stands_down_when_fresh_older_spawns_engine(tmp_path):
    """The TRUE stand-down: the fresh older start spawns an engine
    during the wait (an engine row appears with the older as its
    parent). The younger stands down — it kills nothing, spawns
    nothing, and exits cleanly — because the engine IS up. Base: the
    younger also exits, but on timeout, never knowing the engine
    started (log says "is already starting"). Fixed: the stand-down
    names that the older started the engine."""
    mod = _load_run_mt5()
    first = _rows_for_self(
        extra=[_supervisor_row(4444, _FRESH_OLDER)],
        self_created=_YOUNGER)
    later = _rows_for_self(
        extra=[_supervisor_row(4444, _FRESH_OLDER),
               _engine_row(5555, _SPAWNED_ENGINE, parent=4444)],
        self_created=_YOUNGER)
    run = _DynamicRun(first=first, later=later, switch_after=2)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the younger must not kill the older start that spawned")
    assert 4444 in run.live, "the older start must survive"
    assert 5555 in run.live, (
        "the older start's engine must survive — the younger stood "
        "down for it, it did not clear it")
    assert len(spawn.calls) == 0, (
        "a stood-down start must not spawn a duplicate engine")
    assert rc == 0, "a stand-down is a clean exit, not a failure"
    assert "started the engine" in _supervisor_log(tmp_path), (
        "the stand-down must say the older started the engine, not "
        "merely that it was already starting")


def test_wait_prints_progress_not_silence(tmp_path):
    """The wait is not silent: while the younger stands by for the
    fresh older start to resolve, the console carries a progress line
    naming the older start — the window never looks dead for minutes
    with no output. Base: the 60s wait prints nothing at all."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _FRESH_OLDER)],
        self_created=_YOUNGER))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert ("waiting for supervisor pid 4444"
            in _supervisor_log(tmp_path)), (
        "the wait must print a progress line naming the older start")
    assert ("still waiting for supervisor pid 4444"
            in _supervisor_log(tmp_path)), (
        "the wait must keep printing progress, not go silent")
