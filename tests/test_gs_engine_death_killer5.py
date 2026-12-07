"""GS engine death, round 5: the death snapshot goes on the CONSOLE.

Round 4 FAILED live (2026-12-07 12:42 screenshot): the box IS on
40de717 and all five attempts still die exit 1, phase startup, no
traceback. The re-derivation (WORKLOG.md §1) proves the killer's
CLASS — an external taskkill, and the only remaining in-system
killer a yielded standby's re-check via a heartbeat stale as the
standby reads it — but cannot name which of R1/R3/R4/R5 defeats
round 4's watchdog refresh. No guessed killer-fix ships. What
ships is the diagnostic: the death snapshot (round 1) already
records the process table, poll holders, child heartbeat and child
poll heartbeat — but only in the log file, which the owner has not
sent in four rounds. The console is the evidence channel that
works (he screenshots it). The snapshot must print to the console
on every child death.

Failing-first: on the 40de717 base the snapshot goes to the log +
journal only, so the console assertions fail with the right reason
(no snapshot lines on stdout). The log/journal assertions are
guards (they already pass on the base) — the refactor must not
drop the log channel while adding the console one.
"""
import json
import time
from datetime import datetime, timedelta, timezone

from tests.test_gs_engine_death_killer import (
    _FakeProcWithPid,
    _heartbeat_file,
    _journal_records,
)
from tests.test_gs_race_selfheal import _cim_row
from tests.test_gs_supervisor import (
    _FakeSpawn,
    _load_run_mt5,
)
from tests.test_gs_supervisor_field_clear import (
    _OLD,
    _DynamicRun,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# A standby engine from a SECOND copy of the checkout (round 3
# listed this as POSSIBLE for the box): its command line names the
# other path, so the console snapshot must show the path — it is
# the evidence for R4 (journal-dir mismatch: the standby reads a
# different data/ dir, so round 4's refresh writes a file nobody
# reads).
_STANDBY_CMD = ("python.exe C:\\Users\\Administrator\\goldenswing2\\"
                "scripts\\run_mt5.py --engine-child")


def _rig(tmp_path, *, child_poll_file=True):
    """Journal dir with a standby holder (3333, second checkout),
    the dead child (7777, never polled, phase startup), and a fake
    table where the standby appears AFTER the field-clear (so the
    clear does not kill it first) and is alive when the child dies.
    Returns (mod, spawn, run)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5,
                    started_age_s=3600, code="135ffec2")
    if child_poll_file:
        _heartbeat_file(tmp_path, 7777, polls=0, age_s=10,
                        started_age_s=60, code="40de717")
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
    its full command line (the second-checkout path), the poll
    holders with last-poll age + polls, the dead child's last
    heartbeat (phase startup) and the dead child's own poll
    heartbeat (0 polls — never polled, still starting up). On the
    base the snapshot goes to the log + journal only, so stdout
    has none of it."""
    mod, spawn, run = _rig(tmp_path)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    out = capsys.readouterr().out
    assert "death snapshot" in out
    assert "3333" in out
    assert "goldenswing2" in out
    assert "poll held by pid 3333" in out
    assert "42 polls" in out
    assert "child last heartbeat" in out
    assert "startup" in out
    assert "child poll heartbeat" in out
    assert "7777" in out
    assert "0 polls" in out
    # Guard: the log channel is unchanged by the refactor.
    log = _supervisor_log(tmp_path)
    assert "death snapshot" in log
    assert "3333" in log
    assert "goldenswing2" in log
    assert "child poll heartbeat" in log


def test_death_snapshot_console_names_missing_child_poll_heartbeat(
        tmp_path, capsys):
    """[FF] When the dead child's poll heartbeat file is ABSENT the
    console snapshot must say so explicitly ("none for pid N") —
    never written, removed on yield, or the write failing are three
    different killers, so the absence is evidence, not a skipped
    detail. On the base nothing is logged or printed for a missing
    child heartbeat, so the assertion fails."""
    mod, spawn, run = _rig(tmp_path, child_poll_file=False)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    out = capsys.readouterr().out
    assert "child poll heartbeat: none for pid 7777" in out
    # Guard: the log names the absence too.
    log = _supervisor_log(tmp_path)
    assert "child poll heartbeat: none for pid 7777" in log


def test_death_snapshot_log_and_journal_unchanged(tmp_path, capsys):
    """GUARD (passes on the base too): the console mirror must not
    drop or change the log + journal record — the snapshot's
    supervisor_death_snapshot record still carries the processes,
    the poll holders and the child's heartbeats."""
    mod, spawn, run = _rig(tmp_path)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    log = _supervisor_log(tmp_path)
    assert "death snapshot" in log
    assert "snapshot" in log.lower()
    snaps = _journal_records(tmp_path, "supervisor_death_snapshot")
    assert len(snaps) == 1
    snap = snaps[0]
    assert snap["attempt"] == 1
    assert "exit 1" in str(snap.get("death") or "")
    holders = snap.get("poll_holders") or []
    assert any(h.get("pid") == 3333 for h in holders)
    assert any(h.get("pid") == 7777 for h in holders)
    child_hb = snap.get("child_heartbeat") or {}
    assert child_hb.get("phase") == "startup"
    child_poll = snap.get("child_poll_heartbeat") or {}
    assert child_poll.get("pid") == 7777
    assert child_poll.get("polls") == 0
