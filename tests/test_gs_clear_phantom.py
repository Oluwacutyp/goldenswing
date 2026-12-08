"""GS startup-clear PHANTOM STARTER (2026-12-08, ce989c97).

Owner screenshots (c06dea4 09:49, ce989c9 11:13): each start printed ONLY
the version line, then the prompt came back — no traceback, no clear
output, no engine output. No internal path exits silently (every path
prints or raises; Ctrl+C prints owner-stopped), so the process was killed
EXTERNALLY during its first enumeration, before the clear printed
anything. The killer is another supervisor running a clear at the same
moment.

The repo names the phantom starter: docs/EC2_MT5_RUNBOOK.md §5 — a Windows
Task Scheduler task runs run_mt5.py on system startup, "run whether user
is logged on or not", RESTART ON FAILURE. Every death fires a new start,
which races the owner's manual start. The task may point at a STALE SECOND
COPY of the checkout (the version line prints the resolved script path
precisely because a second copy was found 2026-12-07 round 3; the repo
itself carries a standby copy shape, goldenswing2) running code WITHOUT
the age rule — a mutual kill that survives ce989c97.

THE FIX (this file, failing-first): the clear only ever targets rows
from THIS copy of the checkout (same resolved script path). A row from a
different copy is NEVER killed — it is named as a different copy, with
its path, and the start proceeds. And the clear prints the first
enumeration result BEFORE any kill, so a silent death leaves evidence
on the console (the journal already had it — the console did not).

Failing-first: tests 1, 2, 4, 5, 6 FAIL on base ce989c97 (base kills the
foreign row, prints no first sight) and pass after. Test 3 is a PIN:
the same-copy older twin is still killed on both.
"""

from tests.test_gs_clear_reason import _ReasonRun
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _OLD,
    _SUP_CMD,
    _cim_row,
    _clear_records,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# A second copy of the checkout (the repo's own standby shape:
# goldenswing2). Same script name, different resolved path.
_FOREIGN_SUP_CMD = ("python.exe C:\\Users\\Administrator\\goldenswing2\\"
                    "scripts\\run_mt5.py")
_FOREIGN_CHILD_CMD = _FOREIGN_SUP_CMD + " --engine-child"


def _foreign_supervisor_row(pid, created):
    return _cim_row(pid, created, _FOREIGN_SUP_CMD)


def _foreign_engine_row(pid, created, parent=None):
    row = _cim_row(pid, created, _FOREIGN_CHILD_CMD)
    if parent is not None:
        row["ParentProcessId"] = parent
    return row


def _taskkilled(run):
    return [p for p, _ in run.taskkills]


# ------------------------------------------------------- the same-path rule


def test_clear_never_kills_different_copy_supervisor(tmp_path):
    """A supervisor from a DIFFERENT copy of the checkout is NEVER a
    target — even when older. Base: the clear taskkills it (no path
    rule — any older supervisor row is a target). Fixed: untouched,
    still live, self spawns, and the log names it as a different
    copy with its path."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_foreign_supervisor_row(4444, _OLD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the clear killed a supervisor from a different copy")
    assert 4444 in run.live, "the foreign supervisor must survive"
    assert len(spawn.calls) == 1, "self still spawns its engine"
    log = _supervisor_log(tmp_path)
    assert "different copy" in log, "the foreign copy must be named"
    assert "goldenswing2" in log, "the foreign path must be named"


def test_clear_never_kills_different_copy_engine(tmp_path):
    """An engine from a DIFFERENT copy is NEVER a target — even when
    older with an unknown parent (the old behaviour targets those).
    Base: taskkilled. Fixed: untouched, still live, self spawns."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_foreign_engine_row(4444, _OLD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the clear killed an engine from a different copy")
    assert 4444 in run.live
    assert len(spawn.calls) == 1


def test_clear_still_kills_same_copy_older_twin(tmp_path):
    """PIN: a same-copy OLDER supervisor IS still killed. The path
    rule must not over-correct into never killing anything."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_cim_row(4444, _OLD, _SUP_CMD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run), (
        "the clear stopped killing a same-copy older twin")
    assert 4444 not in run.live
    assert len(spawn.calls) == 1


def test_bare_relative_start_from_other_dir_is_foreign(tmp_path):
    """A row started as bare ``run_mt5.py`` from another directory
    resolves to a different script path — it is a different copy and
    is never killed. Base: taskkilled (path-blind). Fixed: spared."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_cim_row(4444, _OLD, "python.exe run_mt5.py")]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the clear killed a bare-relative start from another dir")
    assert 4444 in run.live


# ------------------------------------------------------- evidence first


def test_first_sight_printed_before_any_kill(tmp_path, capsys):
    """The clear prints the first enumeration result BEFORE any kill
    runs: the clear-started line and the first-sight table appear on
    the console ahead of any 'cleared other' line. Base: no such
    print exists at all — a death during enumeration leaves nothing.
    Fixed: the console shows who was alive when this start began."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_cim_row(4444, _OLD, _SUP_CMD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    out = capsys.readouterr().out
    assert "startup clear" in out
    first = out.find("first sight")
    assert first != -1, "the first-sight table must be printed"
    cleared = out.find("cleared other")
    assert cleared != -1, "the twin must still be cleared"
    assert first < cleared, (
        "first sight must print BEFORE any kill runs")
    assert "4444" in out[:cleared], (
        "the first-sight table must name the other process")


def test_foreign_copy_named_in_journal(tmp_path):
    """The supervisor_startup_clear journal record names foreign
    copies (pid -> script path + reason) and never lists them under
    terminated. Base: no foreign_copies key. Fixed: present."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_foreign_supervisor_row(4444, _OLD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    recs = _clear_records(tmp_path)
    assert recs, "a clear record must exist"
    foreign = recs[-1].get("foreign_copies", {})
    assert "4444" in foreign, "the foreign copy must be journaled"
    assert "goldenswing2" in foreign["4444"].get("script", ""), (
        "the foreign script path must be journaled")
    assert 4444 not in recs[-1].get("terminated", []), (
        "a foreign copy must never be listed as terminated")
