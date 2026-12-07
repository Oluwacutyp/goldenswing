"""GS engine death, round 6 — the dead engine never wrote a heartbeat (2026-12-07).

The 13:13 screenshot (round 5's snapshot, live on the box): ~30 poll holders, ALL
"0 polls"; the dead child 5508 has NO poll heartbeat file; the "child last heartbeat"
line shows pid 3836's fresh heartbeat — a LIVE engine, not the dead child (the shared
single mt5_HEARTBEAT file, last writer wins, printed as "child" without a pid check).

Causal order (WORKLOG §1-2, proven): run() writes the poll heartbeat ONLY at
_start_command_poller, which runs AFTER feed.connect() + executor.connect() — and
connect() has NO overall timeout (5 unbounded initialize() retries). An engine that
sits >120s in connect is heartbeat-less and >120s old, so a live engine's yielded
re-check judges it deaf (_is_deaf: no file -> the polls==0 exemption never engages)
and taskkills it — claim-takeover path and/or peek path (both need the missing file).
Round 4's protections require a FILE to exist; round 6 writes the file at run start.

Failing-first: every [FF] test here fails on the 3ca02a31 base. GUARD tests pin
behaviour the fix must NOT change.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

import goldenswing.execution.sole_poller as _sp
from tests.test_gs_engine_death_killer import (
    _FakeProcWithPid,
    _heartbeat_file,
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
from tests.test_mt5_startup_progress import _runner

# A standby engine from a SECOND copy of the checkout (round 5): its command line
# names the other path, so the console snapshot must show the path.
_STANDBY_CMD = ("python.exe C:\\\\Users\\\\Administrator\\\\goldenswing2\\\\"
                "scripts\\\\run_mt5.py --engine-child")


def _rig6(tmp_path, *, child_poll_file=True, heartbeat_pid=7777,
          extra_holder_pid=None):
    """Journal dir with a standby holder (3333, second checkout), the dead child
    (7777, never polled, phase startup), and a fake table where the standby appears
    AFTER the field-clear (so the clear does not kill it first) and is alive when
    the child dies. ``heartbeat_pid`` is the pid the shared mt5_HEARTBEAT file
    names (7777 = the dead child itself; 3333 = another live engine).
    ``extra_holder_pid`` adds a file-only holder with no live process.
    Returns (mod, spawn, run)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5,
                    started_age_s=3600, code="135ffec2")
    if extra_holder_pid is not None:
        _heartbeat_file(tmp_path, extra_holder_pid, polls=0, age_s=5000,
                        started_age_s=150000, code="40de717")
    if child_poll_file:
        _heartbeat_file(tmp_path, 7777, polls=0, age_s=10,
                        started_age_s=60, code="3ca02a31")
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps({
        "pid": heartbeat_pid, "run_id": "abc123", "code": "3ca02a31",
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


def test_run_writes_poll_heartbeat_before_feed_connect(tmp_path):
    """[FF] run() must write the poll heartbeat (polls==0) AND the process
    heartbeat BEFORE feed.connect() runs: the first write today is at poller
    start, after an unbounded connect, so an engine that sits >120s in connect
    is heartbeat-less and a yielded standby's re-check judges it deaf and
    taskkills it (round 5's screenshot: pid 5508 died with NO poll heartbeat
    file). The feed here records the files' state at connect time, then fails
    — on the base neither file exists yet, so the assertions fail."""
    runner = _runner(tmp_path)
    seen = {}

    def fake_connect():
        seen["poll_exists"] = os.path.exists(
            runner._poll_heartbeat_path())
        seen["proc_exists"] = os.path.exists(runner._heartbeat_path())
        if seen["poll_exists"]:
            hb = _sp._read_heartbeat(str(tmp_path), os.getpid())
            seen["polls"] = hb["polls"] if hb else None
        return False, "boom"

    runner.feed.connect = fake_connect
    with pytest.raises(RuntimeError, match="feed connect failed"):
        runner.run(max_ticks=1)
    assert seen["poll_exists"] is True
    assert seen["polls"] == 0
    assert seen["proc_exists"] is True


def test_death_snapshot_names_other_engine_heartbeat_not_child(
        tmp_path, capsys):
    """[FF] When the shared mt5_HEARTBEAT file belongs to ANOTHER live engine
    (pid 3333) and the dead child is 7777, the snapshot must NOT print 3333's
    heartbeat as the child's: it must say "child last heartbeat: none for pid
    7777" and name the other engine. On the base it misattributes 3333's fresh
    heartbeat to the dead child — the exact misreading that shaped this round."""
    mod, spawn, run = _rig6(tmp_path, child_poll_file=False,
                            heartbeat_pid=3333)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    out = capsys.readouterr().out
    assert "child last heartbeat: none for pid 7777" in out
    assert "shared mt5_HEARTBEAT shows pid 3333" in out
    assert "run abc123" in out
    # Guard: the log names the mismatch too.
    log = _supervisor_log(tmp_path)
    assert "child last heartbeat: none for pid 7777" in log


def test_death_snapshot_marks_holders_live_or_stale(tmp_path, capsys):
    """[FF] A holder line must say whether the pid is a LIVE process or a STALE
    record (file only), and show when the holder started: the round-5 screenshot
    listed ~30 files and the snapshot could not tell a live engine from a dead
    record. Here 3333 is in the live table and 4444 is file-only. On the base
    the holder lines carry no live/stale marking and no started time."""
    mod, spawn, run = _rig6(tmp_path, extra_holder_pid=4444)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    out = capsys.readouterr().out
    assert "poll held by pid 3333" in out
    assert "poll held by pid 4444" in out
    # The live holder is marked live; the file-only holder is marked stale.
    live_line = next(l for l in out.splitlines()
                     if "poll held by pid 3333" in l)
    stale_line = next(l for l in out.splitlines()
                      if "poll held by pid 4444" in l)
    assert "live" in live_line
    assert "stale" in stale_line
    assert "started" in live_line
    assert "started" in stale_line
    # Head line names the supervisor/engine split.
    assert "supervisor(s)" in out
    assert "engine(s)" in out


def test_snapshot_matched_child_heartbeat_prints_as_before(
        tmp_path, capsys):
    """GUARD (passes on the base too): when the mt5_HEARTBEAT pid IS the dead
    child, the line prints as before (phase / run / pid / last beat) — the pid
    check must not rename a genuine child heartbeat."""
    mod, spawn, run = _rig6(tmp_path, heartbeat_pid=7777)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    out = capsys.readouterr().out
    assert ("child last heartbeat: phase startup, run abc123, "
            "pid 7777") in out
    assert "none for pid 7777" not in out
