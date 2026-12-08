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

2. THE VANISHING SUPERVISOR.  The supervisor looked exactly
   like an older duplicate engine (same ``run_mt5.py`` cmdline, no
   ``--supervised-child``, never polls, never writes a poll
   heartbeat) — the claim taskkilled it, exit code 1, no cleanup,
   prompt back.  The claim is deleted now (2026-12-07 started-one
   shape: the supervisor's startup clear is the only duplicate
   mechanism, and it exempts only its own pid), so the supervisor
   cannot be killed by an engine's arbitration.  The PID-file claim
   tests that pinned the old protection are deleted with it.

Failing-first: the new-behaviour tests here fail on the 094482fd
base.

AFRESH (2026-12-05): the supervisor-hardening tests and the
qm_d1 pre-mark tests are GONE with the machinery they pinned
(R3 supervisor removed, R4/R5 marks removed — the rebuild
isolates the native calls in a worker instead).  STARTED-ONE
(2026-12-07): the sole-poller PID-file claim tests are GONE with
the claim.  What stays here: the heartbeat-phase death report
(test_gs_engine_afresh.py proves the isolation itself).
"""
from pathlib import Path

# ROUND 5 fix (2026-12-05): the driver subprocess used to hardcode
# the R4 lane-tree path (/home/hatch/workspace/gs-engine-death-r4-tree),
# which was deleted when R4 shipped — the three driver tests then
# failed on EVERY checkout (ModuleNotFoundError at import, exit 1,
# which the hardkill test even mistook for the designed death).
# The repo root is resolved from this file instead, so the driver
# always runs against the tree the tests run in.
REPO_ROOT = str(Path(__file__).resolve().parents[1])

from tests.test_gs_death_r3 import _heartbeat
from tests.test_mt5_startup_progress import RecordingSender, _runner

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


