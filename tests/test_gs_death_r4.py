"""GS live defect ROUND 4 (2026-12-05): the supervisor revived the
engine once, then the second attempt died at the SAME step (warmup
qm_d1, ~36s, exit code 1, hard kill, no death marker) and the
supervisor itself vanished — no attempt 3, no give-up message.

Two defects, both proven from the code (see
~/workspace/gs-engine-death-r4-verify/WORKLOG.md):

1. THE DETERMINISTIC LOOP.  ``_mark_instance_seen(key, "terminal")``
   runs only AFTER ``_execute_qm_d1_candidate`` returns — and that
   call is wrapped in try/except, so a Python exception is caught
   and journaled, but a HARD death inside the order leg (native
   crash / os._exit / external kill: no Python unwinding, no
   ``_warmup_step`` "done" line, no marker) leaves the touch
   UNMARKED.  Every restart re-evaluates the SAME touch and dies
   at the same step.  The fix: mark the touch ``dispatch_attempted``
   (persisted) BEFORE the order leg runs; a restart skips it and
   gets past warmup.  The terminal mark after the execute overwrites
   the sentinel, so a clean run keeps its real disposition.

2. THE VANISHING SUPERVISOR.  ``_supervisor_pid()`` reads ONLY the
   ``GS_MT5_SUPERVISOR_PID`` env var.  Lose that var and the
   supervisor looks exactly like an older duplicate engine (same
   ``run_mt5.py`` cmdline, no ``--supervised-child``, never polls,
   never writes a poll heartbeat) — the claim taskkills it, exit
   code 1, no cleanup, prompt back.  The fix: the supervisor also
   writes a PID file (``mt5_SUPERVISOR`` next to the journal) and
   the claim reads env first, the file second.  The supervise loop
   itself is hardened (a spawn failure or marker/heartbeat error
   must never kill the supervisor silently) and the give-up path
   alerts to Telegram, not just the console.

Failing-first: the new-behaviour tests here fail on the 094482fd
base.

AFRESH (2026-12-05): the supervisor-hardening tests and the
qm_d1 pre-mark tests are GONE with the machinery they pinned
(R3 supervisor removed, R4/R5 marks removed — the rebuild
isolates the native calls in a worker instead).  What stays
here: the sole-poller PID-file claim tests and the heartbeat-
phase death report (test_gs_engine_afresh.py proves the
isolation itself).
"""
import json
from pathlib import Path

# ROUND 5 fix (2026-12-05): the driver subprocess used to hardcode
# the R4 lane-tree path (/home/hatch/workspace/gs-engine-death-r4-tree),
# which was deleted when R4 shipped — the three driver tests then
# failed on EVERY checkout (ModuleNotFoundError at import, exit 1,
# which the hardkill test even mistook for the designed death).
# The repo root is resolved from this file instead, so the driver
# always runs against the tree the tests run in.
REPO_ROOT = str(Path(__file__).resolve().parents[1])

from goldenswing.execution.sole_poller import (
    _supervisor_pid,
    claim_sole_poller,
)
from tests.test_gs_death_r3 import _heartbeat
from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    FakeRun,
    _cim_row,
)
from tests.test_mt5_startup_progress import RecordingSender, _runner

# ------------------------------------------------------- supervisor PID file


def _write_pid_file(tmp_path, pid, *, run_id="testrun0001"):
    """The mt5_SUPERVISOR file, in the shape the supervisor writes."""
    data = {"pid": pid, "run_id": run_id,
            "started_at": "2026-12-05T20:18:00Z"}
    (tmp_path / "mt5_SUPERVISOR").write_text(json.dumps(data))
    return data


def test_claim_kills_supervisor_when_env_unset_and_no_pid_file(
        tmp_path, monkeypatch):
    """R4-0 (hole, documented): with NO protection at all — env unset,
    no PID file — the supervisor IS an older duplicate engine to the
    claim and gets terminated.  This passes on base and after the
    fix; the protection is the env var or the PID file, never
    nothing."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert 4444 in out["killed"]


def test_claim_never_kills_supervisor_when_pid_file_names_it(
        tmp_path, monkeypatch):
    """R4-1: env LOST, but the supervisor PID file names the
    supervisor — the claim must never list it, yield to it, or kill
    it.  On base the file is ignored and the supervisor is killed."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    _write_pid_file(tmp_path, 4444)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    pids = [c["pid"] for c in out["consumers"]]
    assert 4444 not in pids
    assert 4444 not in out["killed"]
    assert 4444 not in fake.taskkills
    assert 3333 in out["killed"]  # older duplicate still killed
    assert out["checked"] == 2


def test_stale_pid_file_ignored(tmp_path, monkeypatch):
    """R4-2: a PID file naming a pid that is not a live engine
    process must not break the claim or shield anything."""
    rows = [
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --supervised-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    _write_pid_file(tmp_path, 9999)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert 3333 in out["killed"]
    # "checked" counts every engine process in the table including
    # own (R3-10 proves the same count with this shape), not just
    # the others.
    assert out["checked"] == 2


def test_supervisor_pid_prefers_env_over_file(tmp_path, monkeypatch):
    """R4-3: the env var wins when both name a pid (the file is the
    fallback, never the override)."""
    monkeypatch.setenv("GS_MT5_SUPERVISOR_PID", "4444")
    _write_pid_file(tmp_path, 7777)
    assert _supervisor_pid(str(tmp_path)) == 4444
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    assert _supervisor_pid(str(tmp_path)) == 7777
    assert _supervisor_pid() is None


# ------------------------------------------------------- heartbeat phase survives


def test_previous_death_report_names_heartbeat_phase(tmp_path):
    """R4-9: when the previous run left BOTH a death marker and a
    stale heartbeat, the report names the marker AND the phase the
    engine died in (warmup:qm_d1) — on base the heartbeat is dropped
    silently and the phase is lost."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    (tmp_path / "mt5_DEATH").write_text(
        "2026-12-05T20:18:23Z hard kill: no death marker left, "
        "exit code 1, lived 36s\n", encoding="utf-8")
    _heartbeat(tmp_path, age_s=120, phase="warmup:qm_d1")
    runner._report_previous_death()
    assert any("previous run died —" in t
               and "warmup:qm_d1" in t for t in sender.texts), \
        sender.texts


