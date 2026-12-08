"""GS startup-clear ANCESTOR helper — unit tests (2026-12-08, pid 1372).

The stand-down resolution wait is gone (see
test_gs_clear_standdown.py — newest wins, no waiting). This file pins
the ancestor helper that the sweep uses: `_ancestor_pids` walks
ParentProcessId up from the self row and returns the ancestor pids.
A row in that set is never a kill target.

These are pure-function tests on _ProcRow objects (no supervisor
run). The integration pin — an ancestor supervisor survives the
clear and this start still spawns — is
test_ancestor_supervisor_never_killed in test_gs_clear_standdown.py.
"""
from datetime import datetime, timezone

from tests.test_gs_supervisor import _load_run_mt5


def _row(pid, parent=None):
    mod = _load_run_mt5()
    return mod._ProcRow(
        pid=pid,
        command_line="python.exe scripts\\run_mt5.py",
        created=datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc),
        session_id=2,
        parent_pid=parent)


def test_ancestor_chain_parent_and_grandparent():
    """The walk follows the chain: self -> parent -> grandparent,
    and stops when the chain leaves the table."""
    mod = _load_run_mt5()
    rows = [_row(100, parent=200), _row(200, parent=300),
            _row(300, parent=6492), _row(400, parent=6492)]
    assert mod._ancestor_pids(rows, 100) == {200, 300, 6492}


def test_ancestor_empty_when_no_parent():
    """No parent on the self row means no ancestors (the chain is
    unknown, not an error)."""
    mod = _load_run_mt5()
    rows = [_row(100), _row(200, parent=6492)]
    assert mod._ancestor_pids(rows, 100) == set()


def test_ancestor_empty_when_self_row_missing():
    """No self row in the table means no ancestors can be found."""
    mod = _load_run_mt5()
    rows = [_row(200, parent=6492)]
    assert mod._ancestor_pids(rows, 100) == set()


def test_ancestor_cycle_does_not_loop():
    """A parent cycle (A's parent is B, B's parent is A) terminates
    instead of looping forever."""
    mod = _load_run_mt5()
    rows = [_row(100, parent=200), _row(200, parent=100)]
    assert mod._ancestor_pids(rows, 100) == {200}
