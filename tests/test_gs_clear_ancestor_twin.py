"""GS startup-clear FALSE LIVE TWIN — skipped rows are never twins
(2026-12-08, pid 6216).

Live: the owner started b5fdf914; first sight was supervisor pid
6216, an ANCESTOR of the start (venv launcher parent). The sweep
correctly skipped it — "ancestor of this start — never cleared" —
and then the final summary bannered it anyway as "LIVE TWIN
REMAINS — pid(s) 6216 still present after the startup clear".
A row the sweep never tried to kill cannot be a live twin: the
verify step recomputed `remaining` as every other same-copy row,
not the kill-refused set (`last_still`).

THE CONTRACT: LIVE TWIN names only a pid a kill method was
attempted on and refused. Skipped rows — ancestor, younger start,
age-unprovable — are never bannered. A genuine kill refusal still
banners (PIN, covered by test_gs_clear_kill.py).

Failing-first: both tests FAIL on base 7e78763f (LIVE TWIN in the
log for a row never attempted) and pass after.
"""
from tests.test_gs_clear_reason import _ReasonRun
from tests.test_gs_clear_selfkill import _supervisor_row
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _SELF_CREATED,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# Self (newest) at 03:01; the ancestor row at 03:00:30.
_YOUNGER = "20261206030100.000000+000"
_FRESH_OLDER = "20261206030030.000000+000"


def test_ancestor_never_bannered_as_live_twin(tmp_path):
    """FALSE TWIN (2026-12-08 pid 6216): an ancestor supervisor is
    skipped, survives, the start spawns — and the log carries NO
    LIVE TWIN line for it. Base: the verify step re-lists every
    other row as remaining, so the ancestor is bannered."""
    mod = _load_run_mt5()
    rows = _rows_for_self(
        extra=[_supervisor_row(4444, _FRESH_OLDER)],
        self_created=_YOUNGER)
    rows[0]["ParentProcessId"] = 4444
    run = _ReasonRun(rows)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in run.live, "the ancestor start must survive"
    assert len(spawn.calls) == 1, "the start must spawn"
    assert "ancestor of this start" in _supervisor_log(tmp_path), (
        "the skip line must still name the ancestor")
    assert "LIVE TWIN" not in _supervisor_log(tmp_path), (
        "a skipped ancestor is never a live twin")


def test_younger_start_never_bannered_as_live_twin(tmp_path):
    """Same false-twin shape for a YOUNGER supervisor row: the older
    start skips it (younger wins), it survives, the start spawns —
    and no LIVE TWIN line names it, because no kill was attempted.
    Base: the verify step re-lists it as remaining, so it banners."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _YOUNGER)],
        self_created=_SELF_CREATED))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in run.live, "the younger start must survive"
    assert len(spawn.calls) == 1, "the older start still spawns"
    assert "LIVE TWIN" not in _supervisor_log(tmp_path), (
        "a skipped younger start is never a live twin")
