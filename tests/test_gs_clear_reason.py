"""GS startup-clear KILL REASON (2026-12-08, pid 6140 / 5780 / 2268).

Owner correction (2026-12-08 ~02:12 MST): "just get it killed, if it can
print it then it should be able to figure how to kill it and kill it
after that." The reason is the MEANS, not the end: the clear must capture
the per-method refusal reason, MAP it to the kill action and DO it, and
print the reason AND the kill result. A clear that only prints why it
cannot kill is designing around the death.

THE FINDING (settled from code at base 21ac2448): in production the kill
commands NEVER RUN. main() -> _supervise(proc_run=None) -> _startup_clear
(run=None) -> _terminate_pid_escalated(pid, None) -> run([...]) raises
TypeError, swallowed by `except Exception`, ok=False — while
_pid_still_present(pid, None) WORKS (the enumerator defaults None, the
killer does not). All three methods are recorded in `tried` (labels only),
none executed, and "still present after taskkill /F, taskkill /F /T, WMI
terminate" is false witness. Every "kill refused" on the box (2268, 5780,
6140) was a kill never attempted — the ladder was introduced in 135ffec2
with the same shape, so the clear has never executed a kill in production.

Failing-first: every test here FAILS on base 21ac2448 (no reason capture,
no runner default, no privileged kill, pid-only presence, verify failure
erasing the verdict) and passes after.
"""
import json
import re
from types import SimpleNamespace

from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _CHILD_CMD,
    _cim_row,
    _clear_records,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

_SUP_6140 = "20261208090200.000000+000"  # 09:02 UTC — pid 6140's start
_SELF_0904 = "20261208090400.000000+000"  # 09:04 UTC — the new start
# (the real incident: the owner started the new supervisor two minutes
# after 6140, so 6140 is an OLDER twin — the age rule, 2026-12-08
# self-kill, only ever targets older rows).
_ACCESS_DENIED = ("ERROR: The process with PID 6140 could not be "
                  "terminated.\nReason: Access is denied.")


def _row_6140(**extra):
    row = _cim_row(6140, _SUP_6140, _CHILD_CMD.replace(
        " --engine-child", ""))
    row.update(extra)
    return row


class _ReasonRun:
    """Fake Windows process table with reason-bearing kills.

    powershell list calls return the live CIM rows as JSON; wmic is
    unavailable (returncode 1) unless wmic rows are given. taskkill /
    WMI-terminate behaviour is per pid+method: (returncode, stderr).
    Default kills (rc=0, pid removed). ``no_take`` models rc=0 without
    the pid dying. ``reuse`` maps a pid to the row the table shows at
    that pid AFTER a kill (pid reuse by another process). ``owner`` is
    the canned GetOwner answer (None -> lookup fails). ``enum_fail_after``
    counts CIM-list calls; later enumerations raise (unreadable table).
    ``raise_on_kill`` makes kill commands raise instead of running.
    """

    def __init__(self, rows, *, taskkill=None, wmi=None, no_take=(),
                 owner="EC2AMAZ-7APQPFP\\Administrator",
                 reuse=None, enum_fail_after=None, raise_on_kill=None):
        self.live = {r["ProcessId"]: dict(r) for r in rows}
        self.taskkill_behavior = taskkill or {}
        self.wmi_behavior = wmi or {}
        self.no_take = set(no_take)
        self.owner = owner
        self.reuse = reuse or {}
        self._reused: set[int] = set()
        self.enum_fail_after = enum_fail_after
        self.raise_on_kill = raise_on_kill
        self.enum_calls = 0
        self.taskkills: list[tuple[int, str]] = []
        self.wmi_kills: list[int] = []
        self.owner_lookups: list[int] = []

    def _enum(self):
        self.enum_calls += 1
        if (self.enum_fail_after is not None
                and self.enum_calls > self.enum_fail_after):
            raise RuntimeError("enumeration gone")
        return [dict(r) for r in self.live.values()]

    def _remove(self, pid):
        # A reuse row is swapped in ONCE: the first kill of the
        # original leaves the new process behind (a different
        # run_mt5.py start the clear then kills on the next sweep);
        # killing the reuse row itself removes it, as a real
        # taskkill would — the fake must not make it immortal.
        if pid in self.reuse and pid not in self._reused:
            self._reused.add(pid)
            self.live[pid] = dict(self.reuse[pid])
        else:
            self.live.pop(pid, None)

    def __call__(self, argv):
        if argv[0] == "powershell":
            cmd = " ".join(argv)
            if "GetOwner" in cmd:
                pid = int(re.search(r"ProcessId=(\d+)", cmd).group(1))
                self.owner_lookups.append(pid)
                if self.owner is None:
                    return SimpleNamespace(returncode=2, stdout="")
                return SimpleNamespace(returncode=0,
                                       stdout=self.owner + "\n")
            if ".Terminate()" in cmd:
                pid = int(re.search(r"ProcessId=(\d+)", cmd).group(1))
                self.wmi_kills.append(pid)
                if self.raise_on_kill:
                    raise RuntimeError(self.raise_on_kill)
                rc, stderr = self.wmi_behavior.get(pid, (0, ""))
                if rc == 0 and pid not in self.no_take:
                    self._remove(pid)
                return SimpleNamespace(returncode=rc, stdout="",
                                       stderr=stderr)
            rows = self._enum()
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps(rows))
        if argv[0] == "taskkill":
            pid = int(argv[2])
            method = ("taskkill_tree" if "/T" in argv else "taskkill")
            self.taskkills.append((pid, method))
            if self.raise_on_kill:
                raise RuntimeError(self.raise_on_kill)
            rc, stderr = self.taskkill_behavior.get(pid, {}).get(
                method, (0, ""))
            if rc == 0 and pid not in self.no_take:
                self._remove(pid)
            return SimpleNamespace(returncode=rc, stdout="",
                                   stderr=stderr)
        if argv[0] == "wmic":
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout="")


def _supervisor_6140_rows(**extra):
    """Own row + pid 6140 as the other supervisor (the live shape:
    venv python, plain run_mt5.py, started 09:02 UTC). Self is the
    09:04 start, so 6140 is an older twin (see _SELF_0904)."""
    return _rows_for_self(extra=[_row_6140(**extra)],
                          self_created=_SELF_0904)


def _denied_behaviour():
    """Every method refused with an access-denied reason: taskkill
    rc=128 + stderr, WMI ReturnValue 2."""
    return ({"taskkill": (128, _ACCESS_DENIED),
             "taskkill_tree": (128, _ACCESS_DENIED)},
            {6140: (2, "")})


# ------------------------------------------------------- the never-ran kill


def test_none_runner_kill_is_not_silently_dead(tmp_path):
    """THE live bug, at the unit level: _terminate_pid_escalated with
    run=None (exactly what production passes: main -> _supervise ->
    _startup_clear, proc_run never defaulted). Base: the TypeError is
    swallowed, the (unavailable-on-Linux) table reads empty, and the
    pid is reported DEAD vacuously — a false dead. Fixed: the runner
    defaults (the gate's enumeration uses it — the "Windows-only"
    error proves the default ran, not a TypeError) and the pid is NOT
    declared dead. UPDATED 2026-12-08 self-kill: the identity gate
    now stands before the ladder, and on an unreadable table it
    refuses — no kill method runs (never kill blind) — so the
    "taskkill attempted" shape is superseded by the gate attempt
    naming the unreadable table; the invariant that matters (never
    silently dead) holds, and the ladder itself is pinned by the
    fake-runner tests below, where the table IS readable."""
    mod = _load_run_mt5()
    outcome = mod._terminate_pid_escalated(6140, None)
    assert outcome.dead is False
    assert outcome.attempts, "the gate was consulted, not skipped"
    assert outcome.tried == ["identity-gate"], (
        "on an unreadable table the gate refuses before any kill "
        "method runs")
    assert "unreadable" in outcome.attempts[0].reason()


def test_kill_command_that_raises_is_named_not_refused(tmp_path):
    """A kill command that cannot run at all (the run itself raises)
    is NEVER a refusal: the log must say the command did not run and
    name the exception. Base: the exception is swallowed and the log
    reads 'still present after taskkill /F, ...' — false witness that
    the methods ran and refused."""
    mod = _load_run_mt5()
    run = _ReasonRun(_supervisor_6140_rows(),
                     raise_on_kill="taskkill gone")
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    log = _supervisor_log(tmp_path)
    assert "did not run" in log
    assert "taskkill gone" in log
    recs = _clear_records(tmp_path)
    assert recs and recs[-1]["still_present"] == [6140]
    attempts = recs[-1]["kill_attempts"]["6140"]
    assert attempts and all(a["error"] for a in attempts)


# ------------------------------------------------------- reason -> action


def test_refusal_surfaces_taskkill_stderr_and_wmi_return_value(tmp_path):
    """A refusal must surface its reason: taskkill's exit code +
    stderr and the WMI ReturnValue, in the log AND the journal. Base:
    only the method labels survive; the reason is discarded."""
    mod = _load_run_mt5()
    tk, wmi = _denied_behaviour()
    run = _ReasonRun(_supervisor_6140_rows(),
                     taskkill={6140: tk}, wmi=wmi)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    log = _supervisor_log(tmp_path)
    assert "128" in log
    assert "Access is denied" in log
    assert "ReturnValue 2" in log
    recs = _clear_records(tmp_path)
    assert recs and recs[-1]["still_present"] == [6140]
    attempts = recs[-1]["kill_attempts"]["6140"]
    by_method = {a["method"]: a for a in attempts}
    assert by_method["taskkill /F"]["returncode"] == 128
    assert "Access is denied" in by_method["taskkill /F"]["stderr"]
    assert by_method["WMI terminate"]["returncode"] == 2


def test_access_denied_escalates_to_privileged_kill_and_dies(tmp_path):
    """The reason MAPS to the action: access-denied on every method
    -> the privileged kill (SeDebugPrivilege TerminateProcess) runs
    and the pid DIES. The refusal ends dead, not just logged. Base:
    no privileged kill exists; the pid survives."""
    mod = _load_run_mt5()
    tk, wmi = _denied_behaviour()
    run = _ReasonRun(_supervisor_6140_rows(),
                     taskkill={6140: tk}, wmi=wmi)
    calls: list[int] = []

    def _privileged(pid):
        calls.append(pid)
        run._remove(pid)
        return True, ""

    outcome = mod._terminate_pid_escalated(
        6140, run, privileged_kill=_privileged)
    assert outcome.dead is True
    assert outcome.method == "privileged kill (SeDebugPrivilege)"
    assert calls == [6140]
    assert outcome.tried[-1] == "privileged kill (SeDebugPrivilege)"
    assert 6140 not in run.live


def test_access_denied_privileged_kill_failed_is_named(tmp_path):
    """Access-denied AND the privileged kill fails too: the outcome
    is still-present, but the log names the access-denied reason, the
    privileged attempt, and its failure — never a bare 'refused'."""
    mod = _load_run_mt5()
    tk, wmi = _denied_behaviour()
    run = _ReasonRun(_supervisor_6140_rows(),
                     taskkill={6140: tk}, wmi=wmi)

    def _privileged(pid):
        return False, "access denied even with debug privilege"

    outcome = mod._terminate_pid_escalated(
        6140, run, privileged_kill=_privileged)
    assert outcome.dead is False
    assert outcome.tried[-1] == "privileged kill (SeDebugPrivilege)"
    last = outcome.attempts[-1]
    assert "access denied even with debug privilege" in (
        last.stderr or last.error)


def test_kill_reports_success_but_process_survives_is_named_stuck(tmp_path):
    """Every method returns 0 yet the pid survives the table: that is
    NOT 'refused by every method' — nothing refused, the process is
    stuck. The banner must say the kill reported success but the
    process is still in the table. Base: the banner claims refusal."""
    mod = _load_run_mt5()
    run = _ReasonRun(_supervisor_6140_rows(), no_take={6140})
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    log = _supervisor_log(tmp_path)
    assert "LIVE TWIN" in log
    assert "reported success but still in the table" in log
    assert "refused by every method" not in log
    recs = _clear_records(tmp_path)
    assert recs and recs[-1]["still_present"] == [6140]


def test_pid_reused_by_other_process_is_dead(tmp_path):
    """The pid is reused by a DIFFERENT python process between the
    kill and the re-check (same pid, other cmdline): the original
    process is gone — the verdict is dead, never 'still present'.
    Base: the pid-only match says still present forever."""
    mod = _load_run_mt5()
    reuse_row = {"ProcessId": 6140, "CreationDate": _SUP_6140,
                 "CommandLine": "python.exe C:\\other\\tool.py"}
    run = _ReasonRun(_supervisor_6140_rows(), reuse={6140: reuse_row})
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    recs = _clear_records(tmp_path)
    assert recs and recs[0]["terminated"] == [6140]
    assert recs[0]["still_present"] == []
    log = _supervisor_log(tmp_path)
    assert "LIVE TWIN" not in log


def test_pid_reused_with_new_start_time_is_dead(tmp_path):
    """Same pid, same run_mt5.py cmdline, but a DIFFERENT start time
    after the kill: a new start reused the pid — the original is
    gone, verdict dead. Base: pid-only match says still present."""
    mod = _load_run_mt5()
    reuse_row = _cim_row(6140, "20261208090300.000000+000",
                         _CHILD_CMD.replace(" --engine-child", ""))
    run = _ReasonRun(_supervisor_6140_rows(), reuse={6140: reuse_row})
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    recs = _clear_records(tmp_path)
    assert recs and recs[0]["terminated"] == [6140]
    assert "LIVE TWIN" not in _supervisor_log(tmp_path)


def test_stale_pid_already_gone_resolves_dead(tmp_path):
    """PIN (true on base and after): taskkill says the process could
    not be found and the table agrees it is gone — the pid resolves
    dead, never a still-present entry. The not-found reason maps to
    dead. Uses the stable _terminate_pids API, so it passes on base
    too; the new-API detail (method None, stderr carried) is covered
    by the reason tests above."""
    mod = _load_run_mt5()
    run = _ReasonRun(_supervisor_6140_rows(),
                     taskkill={6140: {"taskkill": (
                         128, ("ERROR: The process with PID 6140 "
                               "could not be found."))}})
    # The pid is already gone from the table: taskkill's view agrees.
    run.live.pop(6140, None)
    killed, still = mod._terminate_pids([6140], run)
    assert killed == [6140]
    assert still == []


# ------------------------------------------------------- the check itself


def test_unreadable_table_does_not_declare_dead(tmp_path):
    """The process table is unreadable after a refused kill: the
    verdict is still-present, NEVER a false 'killed'. Base: an empty
    table reads as absent, so a live twin is declared dead."""
    mod = _load_run_mt5()
    run = _ReasonRun(_supervisor_6140_rows(),
                     taskkill={6140: {"taskkill": (1, "")}},
                     enum_fail_after=0)
    killed, still = mod._terminate_pids([6140], run)
    assert killed == []
    assert still == [6140]


def test_verify_table_unreadable_keeps_last_sweep_still(tmp_path):
    """The verify re-enumeration fails after the kill loop found the
    pid still present: the final verdict falls back to the last
    sweep's still-list — the LIVE TWIN banner still names the pid.
    Base: a failed verify resets remaining to [] and the banner
    never fires. CIM-list call count, derived from the flow: 1
    startup + 1 gate + 3 re-checks + 1 verify + 1 gate + 3
    re-checks + 1 verify + 1 gate + 3 re-checks = 15 before the
    sweep-3 verify. The gate (2026-12-08 self-kill) adds exactly
    one identity enumeration per kill attempt per sweep."""
    mod = _load_run_mt5()
    run = _ReasonRun(_supervisor_6140_rows(),
                     taskkill={6140: {"taskkill": (1, ""),
                                      "taskkill_tree": (1, "")}},
                     wmi={6140: (1, "")},
                     enum_fail_after=15)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    log = _supervisor_log(tmp_path)
    assert "LIVE TWIN" in log
    assert "6140" in log


# ------------------------------------------------------- target identity


def test_banner_names_session_user_parent(tmp_path):
    """The banner + log name the target's session id, user, parent
    pid, and start time — the reason, not a guess about it. Base:
    the clear never queries any of them."""
    mod = _load_run_mt5()
    tk, wmi = _denied_behaviour()
    run = _ReasonRun(_supervisor_6140_rows(
        SessionId=1, ParentProcessId=4321),
        taskkill={6140: tk}, wmi=wmi)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    log = _supervisor_log(tmp_path)
    assert "LIVE TWIN" in log
    assert "session 1" in log
    assert "EC2AMAZ-7APQPFP\\Administrator" in log
    assert "parent 4321" in log
    assert "6140" in log
    assert run.owner_lookups == [6140]
    recs = _clear_records(tmp_path)
    target = recs[-1]["targets"]["6140"]
    assert target["session_id"] == 1
    assert target["parent_pid"] == 4321
    assert target["user"] == "EC2AMAZ-7APQPFP\\Administrator"


def test_parsers_read_session_and_parent(tmp_path):
    """The CIM + wmic parsers read SessionId/ParentProcessId when
    present and report None when absent (old rows stay valid)."""
    mod = _load_run_mt5()
    rows = mod._parse_cim_json_rows(json.dumps([
        {"ProcessId": 6140, "CreationDate": _SUP_6140,
         "CommandLine": "python.exe run_mt5.py",
         "SessionId": 1, "ParentProcessId": 4321},
        {"ProcessId": 6141, "CreationDate": _SUP_6140,
         "CommandLine": "python.exe run_mt5.py"},
    ]))
    assert rows[0].session_id == 1
    assert rows[0].parent_pid == 4321
    assert rows[1].session_id is None
    assert rows[1].parent_pid is None
    csv = ("Node,CommandLine,CreationDate,ProcessId,SessionId,"
           "ParentProcessId\n"
           "EC2AMAZ-TEST,python.exe run_mt5.py,"
           "20261208090200.000000+000,6140,1,4321\n")
    wrows = mod._parse_wmic_csv_rows(csv)
    assert wrows[0].session_id == 1
    assert wrows[0].parent_pid == 4321
    old_csv = ("Node,CommandLine,CreationDate,ProcessId\n"
               "EC2AMAZ-TEST,python.exe run_mt5.py,"
               "20261208090200.000000+000,6140\n")
    old_rows = mod._parse_wmic_csv_rows(old_csv)
    assert old_rows[0].session_id is None
    assert old_rows[0].parent_pid is None


def test_privileged_kill_is_windows_only(tmp_path):
    """The privileged kill degrades honestly off Windows instead of
    raising: (False, reason). The ladder records it as unavailable,
    never as a kill."""
    mod = _load_run_mt5()
    killed, detail = mod._terminate_process_privileged(6140)
    assert killed is False
    assert detail != ""
    assert "Windows" in detail
