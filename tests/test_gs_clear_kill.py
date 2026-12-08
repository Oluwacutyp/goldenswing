"""GS startup-clear KILL ESCALATION (2026-12-08, pid 5780 / pid 2268).

Live evidence: the owner pulled c4e1d892, restarted, and pid 5780 (started
2026-12-08 08:21 UTC, venv python run_mt5.py) refused taskkill /F three
times — once per startup sweep — and the supervisor spawned anyway. The
same wart recurred with pid 2268 on 2026-12-08 ~05:05 UTC. A clear that
reports refused and spawns anyway is not a clear: the started-one shape
exists so ONE engine runs, and a refused kill leaves a live twin.

The base clear has exactly ONE kill method (taskkill /PID {pid} /F) and no
escalation: a refusal is a still-present entry and the spawn proceeds on a
WARNING. The fix escalates per pid — taskkill /F, then taskkill /F /T
(tree kill), then a WMI terminate through PowerShell CIM — verifying by
re-enumeration after each method, and says LOUD (named pid, methods
tried, LIVE TWIN) when every method refuses.

Failing-first: every test here FAILS on base c4e1d892 (no escalation, no
WMI method, no LIVE TWIN line) and passes after.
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


class _EscalatingRun:
    """Fake Windows process table with per-method kill refusal.

    powershell enumeration returns the live CIM rows as JSON; wmic is
    unavailable (returncode 1) so presence is CIM-only. taskkill
    removes the pid unless the method is refused for it; the WMI
    terminate (a powershell call whose -Command contains
    ``.Terminate()``) removes the pid unless refused. ``refuse`` maps
    pid -> set of method names (``taskkill``, ``taskkill_tree``,
    ``wmi``). A method can also "succeed" without removing the pid
    (``no_take``: taskkill returns 0 but the process survives) to
    model a kill that reports success and does not take.
    """

    def __init__(self, rows, *, refuse=None, no_take=()):
        self.live = {r["ProcessId"]: dict(r) for r in rows}
        self.refuse = {p: set(m) for p, m in (refuse or {}).items()}
        self.no_take = set(no_take)
        self.taskkills: list[tuple[int, str]] = []
        self.wmi_kills: list[int] = []

    def __call__(self, argv):
        if argv[0] == "powershell":
            cmd = " ".join(argv)
            if ".Terminate()" in cmd:
                pid = int(re.search(r"ProcessId=(\d+)", cmd).group(1))
                self.wmi_kills.append(pid)
                if "wmi" in self.refuse.get(pid, set()):
                    return SimpleNamespace(returncode=1, stdout="")
                self.live.pop(pid, None)
                return SimpleNamespace(returncode=0, stdout="")
            rows = [dict(r) for r in self.live.values()]
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps(rows))
        if argv[0] == "taskkill":
            pid = int(argv[2])
            method = ("taskkill_tree" if "/T" in argv else "taskkill")
            self.taskkills.append((pid, method))
            if method in self.refuse.get(pid, set()):
                return SimpleNamespace(returncode=1, stdout="")
            if pid not in self.no_take:
                self.live.pop(pid, None)
            return SimpleNamespace(returncode=0, stdout="")
        if argv[0] == "wmic":
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout="")


_SELF_0904 = "20261208090400.000000+000"  # 09:04 UTC — the new start
# (the real incident: the owner started the new supervisor after 5780,
# so 5780 is an OLDER twin — the age rule, 2026-12-08 self-kill, only
# ever targets older rows).


def _supervisor_5780_rows():
    """Own row + pid 5780 as the other supervisor (the live shape:
    venv python, plain run_mt5.py, started 08:21 UTC). Self is the
    09:04 start, so 5780 is an older twin (see _SELF_0904)."""
    return _rows_for_self(extra=[
        _cim_row(5780, "20261208082100.000000+000", _CHILD_CMD.replace(
            " --engine-child", "")),
    ], self_created=_SELF_0904)


def test_refused_taskkill_escalates_to_tree_kill(tmp_path):
    """taskkill /F refused (returncode 1) -> the clear escalates to
    taskkill /F /T and the pid dies. Base: one method, still present."""
    mod = _load_run_mt5()
    run = _EscalatingRun(_supervisor_5780_rows(),
                         refuse={5780: {"taskkill"}})
    killed, still = mod._terminate_pids([5780], run)
    assert killed == [5780]
    assert still == []
    assert run.taskkills == [(5780, "taskkill"), (5780, "taskkill_tree")]
    assert 5780 not in run.live


def test_taskkill_success_but_still_present_escalates(tmp_path):
    """taskkill /F returns 0 but the pid survives the re-enumeration
    (the kill did not take) -> the clear escalates to /T and the pid
    dies. A zero returncode is not proof of death; only the table is."""
    mod = _load_run_mt5()
    run = _EscalatingRun(_supervisor_5780_rows(), no_take={5780})
    killed, still = mod._terminate_pids([5780], run)
    assert killed == [5780]
    assert still == []
    assert (5780, "taskkill_tree") in run.taskkills


def test_tree_kill_refused_escalates_to_wmi(tmp_path):
    """/F refused and /T refused -> the WMI terminate kills the pid.
    Base has no third method, so the pid survives."""
    mod = _load_run_mt5()
    run = _EscalatingRun(
        _supervisor_5780_rows(),
        refuse={5780: {"taskkill", "taskkill_tree"}})
    killed, still = mod._terminate_pids([5780], run)
    assert killed == [5780]
    assert still == []
    assert run.wmi_kills == [5780]
    assert 5780 not in run.live


def test_all_methods_refused_is_loud_and_still_spawns(tmp_path):
    """Every method refuses -> the pid is still present, the spawn
    still happens (started-one: never block on a survivor), but the
    log says LIVE TWIN with the pid and every method tried — never
    a quiet WARNING. Base: 'still present' with no LIVE TWIN line."""
    mod = _load_run_mt5()
    run = _EscalatingRun(
        _supervisor_5780_rows(),
        refuse={5780: {"taskkill", "taskkill_tree", "wmi"}})
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert 5780 in run.live
    log = _supervisor_log(tmp_path)
    assert "5780" in log
    assert "LIVE TWIN" in log
    assert "taskkill /F" in log
    assert "WMI terminate" in log
    assert "still present" in log
    recs = _clear_records(tmp_path)
    assert recs and recs[-1]["still_present"] == [5780]
    assert recs[-1]["refused_methods"]["5780"] == [
        "taskkill /F", "taskkill /F /T", "WMI terminate"]


def test_kill_method_is_journaled(tmp_path):
    """A pid killed by escalation records WHICH method killed it in
    the journal — the next refusal diagnosis starts from the method,
    not from a guess."""
    mod = _load_run_mt5()
    run = _EscalatingRun(_supervisor_5780_rows(),
                         refuse={5780: {"taskkill"}})
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    recs = _clear_records(tmp_path)
    assert recs and recs[0]["terminated"] == [5780]
    assert recs[0]["kill_methods"]["5780"] == "taskkill /F /T"
    log = _supervisor_log(tmp_path)
    assert "5780" in log
    assert "taskkill /F /T" in log
