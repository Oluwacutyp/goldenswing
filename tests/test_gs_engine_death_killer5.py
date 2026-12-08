"""GS engine death, round 5: the death snapshot goes on the CONSOLE.

Round 4 FAILED live (2026-12-07 12:42 screenshot): the box IS on
40de717 and all five attempts still die exit 1, phase startup, no
traceback. The re-derivation (WORKLOG.md §1) proves the killer's
CLASS — an external taskkill, and the only remaining in-system
killer a yielded standby's re-check via a heartbeat stale as the
standby reads it — but cannot name which of R1/R3/R4/R5 defeats
round 4's watchdog refresh. No guessed killer-fix ships. What
ships is the diagnostic: the death snapshot (round 1) already
records the process table and the child heartbeat — but only in
the log file, which the owner has not sent in four rounds. The
console is the evidence channel that works (he screenshots it).
The snapshot must print to the console on every child death.

STARTED-ONE (2026-12-07): the poll-holder and child-poll-heartbeat
sections are deleted with the claim machinery — the snapshot is
the process table + the dead child's process heartbeat only.
The missing-child-poll-heartbeat test is deleted with them.

Failing-first: on the 40de717 base the snapshot goes to the log +
journal only, so the console assertions fail with the right reason
(no snapshot lines on stdout). The log/journal assertions are
guards (they already pass on the base) — the refactor must not
drop the log channel while adding the console one.
"""
import json
import time
from datetime import datetime, timedelta, timezone

from tests.test_gs_race_selfheal import _cim_row
from tests.test_gs_supervisor import (
    _FakeSpawn,
    _load_run_mt5,
)
from tests.test_gs_supervisor_field_clear import (
    _OLD,
    _DynamicRun,
    _FakeProcWithPid,
    _journal_records,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# A standby engine from a SECOND copy of the checkout (round 3
# listed this as POSSIBLE for the box): its command line names the
# other path, so the console snapshot must show the path — it is
# the evidence for R4 (journal-dir mismatch: the standby reads a
# different data/ dir).
_STANDBY_CMD = ("python.exe C:\\Users\\Administrator\\goldenswing2\\"
                "scripts\\run_mt5.py --engine-child")


def _rig(tmp_path):
    """Journal dir with a standby engine (3333, second checkout),
    the dead child (7777, phase startup), and a fake table where
    the standby appears AFTER the field-clear (so the clear does
    not kill it first) and is alive when the child dies.
    Returns (mod, spawn, run)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps({
        "pid": 7777, "run_id": "abc123", "code": "40de717",
        "started_at": (now - timedelta(seconds=60)).isoformat(),
        "last_beat_at": time.time(),
        "last_beat_iso": now.isoformat(),
        "phase": "startup"}), encoding="utf-8")
    first = _rows_for_self()
    later = _rows_for_self(extra=[
        _cim_row(3333, _OLD, _STANDBY_CMD),
    ])
    run = _DynamicRun(first, later, switch_after=2)
    spawn = _FakeSpawn([1], proc_cls=_FakeProcWithPid)
    return mod, spawn, run


def test_death_snapshot_prints_to_console(tmp_path, capsys):
    """[FF] On a child death the supervisor snapshot must print to
    the CONSOLE (not just the log): the standby engine row with
    its full command line (the second-checkout path) and the dead
    child's last heartbeat (phase startup). On the base the
    snapshot goes to the log + journal only, so stdout has none
    of it."""
    mod, spawn, run = _rig(tmp_path)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    out = capsys.readouterr().out
    assert "death snapshot" in out
    assert "3333" in out
    assert "goldenswing2" in out
    assert "child last heartbeat" in out
    assert "startup" in out
    assert "7777" in out
    # Guard: the log channel is unchanged by the refactor.
    log = _supervisor_log(tmp_path)
    assert "death snapshot" in log
    assert "3333" in log
    assert "goldenswing2" in log


def test_death_snapshot_log_and_journal_unchanged(tmp_path, capsys):
    """GUARD (passes on the base too): the console mirror must not
    drop or change the log + journal record — the snapshot's
    supervisor_death_snapshot record still carries the processes
    and the child's process heartbeat, and no poll-holder keys."""
    mod, spawn, run = _rig(tmp_path)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    log = _supervisor_log(tmp_path)
    assert "death snapshot" in log
    assert "snapshot" in log.lower()
    snaps = [r for r in _journal_records(tmp_path)
             if r.get("type") == "supervisor_death_snapshot"]
    assert len(snaps) == 1
    snap = snaps[0]
    assert snap["attempt"] == 1
    assert "exit 1" in str(snap.get("death") or "")
    procs = snap.get("processes") or []
    assert any(p.get("pid") == 3333 for p in procs)
    child_hb = snap.get("child_heartbeat") or {}
    assert child_hb.get("phase") == "startup"
    assert "poll_holders" not in snap
    assert "child_poll_heartbeat" not in snap
