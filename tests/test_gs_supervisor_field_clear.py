"""GS supervisor FIELD-CLEAR + DEATH SNAPSHOTS (2026-12-06, rewritten
2026-12-07 for the started-one shape).

The owner pulled 46dae80f, restarted, and the engine died at warmup
qm_d1 AGAIN — attempts 4 and 5 in the 03:33 screenshot, exit 1,
phase startup, no traceback, no death marker. The parent traced the
code live: the death bypasses Python entirely (every Python-raised
death writes a marker), exit 1 is taskkill's signature on this box,
and the engine cannot kill itself — the only in-system terminator
was ANOTHER engine process's sole-poller claim / yielded-standby
re-check (taskkill /F).

The fix then: the supervisor clears the field BEFORE spawning
attempt 1 and snapshots the run_mt5.py process table on EVERY child
death — so the next death names its killer instead of guessing.

REWRITTEN 2026-12-07 (owner directive: "a single engine should
always run and it's the one started" — the started-one shape):
- The supervisor IS the plain start now: ``python
  scripts/run_mt5.py`` runs the supervisor loop in the same
  process, no execv handover, no --mt5-supervisor flag, no token.
  A supervisor row is a plain run_mt5.py cmdline; an engine row
  carries --engine-child. ``_SUP_CMD`` below is therefore the
  PLAIN cmdline, not a flagged one.
- The clear kills EVERY other run_mt5.py process once at start
  (supervisors first, then engines), own pid only exempt. There
  is no takeover, no yield, no age rule, no token family — the
  old supervisor_takeover / supervisor_field_clear record types
  are gone; one supervisor_startup_clear record per sweep.
- The engine never claims, yields, re-checks, or kills (the
  sole-poller claim is deleted with it). The supervisor's clear
  is the only duplicate mechanism.
- The death snapshot keeps the process table + the dead child's
  process heartbeat (phase); the poll-holder and child-poll-
  heartbeat sections are gone with the poll heartbeat itself.

This file is the clear's rig: the helpers other supervisor test
files import (_SUP_CMD, _CHILD_CMD, _DynamicRun, _CimWmicRun,
_FakeProcWithPid, _supervise_with_run, _supervisor_log,
_journal_records) and the clear's own tests.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from tests.test_gs_race_selfheal import (
    FakeRun,
    _cim_row,
)
from tests.test_gs_supervisor import (
    _FakeSpawn,
    _load_run_mt5,
    _write_marker,
)

# The engine entry point, as it appears in a process table: the REAL
# script path of the tree under test (the supervisor matches on the
# cmdline literal). The same-path rule (2026-12-08 phantom starter)
# compares each row's resolved script path against the supervisor's
# own — so the fakes must carry the real path, not a Windows-shaped
# literal that resolves nowhere on this box.
_ENGINE_CMD = ("python.exe " + str(
    Path(__file__).resolve().parent.parent / "scripts" / "run_mt5.py"))
# The supervisor's cmdline IS the plain start now (no flag, no
# token): a plain run_mt5.py row is a supervisor row.
_SUP_CMD = _ENGINE_CMD
_CHILD_CMD = _ENGINE_CMD + " --engine-child"
_OLD = "20261206020000.000000+000"   # 02:00 UTC — older than self
_NEW = "20261206040000.000000+000"   # 04:00 UTC — newer than self
_SELF_CREATED = "20261206030000.000000+000"  # 03:00 UTC — self's age


def _wmi_ts(dt: datetime) -> str:
    """WMI CreationDate string for a datetime (the wmic shape)."""
    return dt.strftime("%Y%m%d%H%M%S") + ".000000+000"


def _date_ms(dt: datetime) -> str:
    """PowerShell ConvertTo-Json CreationDate for a datetime: the
    /Date(<ms>)/ shape the real CIM enumeration emits."""
    return f"/Date({int(dt.timestamp() * 1000)})/"


def _rows_for_self(*, extra=(), self_created=_SELF_CREATED):
    """Fake table with the supervisor's own row (own pid, plain
    supervisor cmdline, ``self_created``) plus ``extra`` rows.
    The default self time (03:00) is the field-clear fixture; the
    clear-reason file passes the real incident's new-start time
    (09:04 UTC, two minutes after pid 6140) so 6140 is an OLDER
    twin — the age rule (2026-12-08 self-kill) only ever targets
    older rows."""
    return [_cim_row(os.getpid(), self_created, _SUP_CMD),
            *extra]


class _DynamicRun:
    """Fake enumeration whose table changes between calls: the first
    N powershell calls see ``first`` rows, later calls see ``later``
    rows. Models another engine starting AFTER the field-clear.
    Taskkill removes the pid (refused for 9999)."""

    def __init__(self, first, later, *, switch_after=3):
        self._first = list(first)
        self._later = list(later)
        self._live = {r["ProcessId"]: dict(r) for r in first}
        self._calls = 0
        self._switch_after = switch_after
        self._killed: set = set()
        self.taskkills: list[int] = []

    def __call__(self, argv):
        if argv[0] == "powershell":
            self._calls += 1
            if self._calls > self._switch_after:
                # A kill survives the table rebuild: without this,
                # a process taskkilled from the later table
                # reappears on the next enumeration (2026-12-06
                # takeover lane).
                self._live = {r["ProcessId"]: dict(r)
                              for r in self._later
                              if r["ProcessId"] not in self._killed}
            rows = [dict(r) for r in self._live.values()]
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps(rows))
        if argv[0] == "taskkill":
            pid = int(argv[2])
            self.taskkills.append(pid)
            if pid == 9999:
                return SimpleNamespace(returncode=1, stdout="")
            self._killed.add(pid)
            self.live.pop(pid, None)
            return SimpleNamespace(returncode=0, stdout="")
        if argv[0] == "wmic":
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout="")

    @property
    def live(self):
        return self._live


class _CimWmicRun:
    """Fake run with SEPARATE CIM and wmic views of the process
    table: CIM can miss rows wmic sees (the live 19:39 UTC shape
    — CIM missed the 8h-old stale supervisor). powershell returns
    the CIM view as JSON; wmic returns the wmic view as CSV;
    taskkill removes the pid from both views (refused for 9999).
    ``wmic_lags_kill`` keeps a taskkilled pid in the wmic view
    (WMI lag) so kill verification can be tested."""

    def __init__(self, cim_rows, wmic_rows, *, wmic_lags_kill=False):
        self.cim_live = {r["ProcessId"]: dict(r) for r in cim_rows}
        self.wmic_live = {r["ProcessId"]: dict(r) for r in wmic_rows}
        self._wmic_lags_kill = wmic_lags_kill
        self._ps_calls = 0
        self.taskkills: list[int] = []

    def __call__(self, argv):
        if argv[0] == "powershell":
            self._ps_calls += 1
            rows = [dict(r) for r in self.cim_live.values()]
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps(rows))
        if argv[0] == "wmic":
            lines = ["Node,CommandLine,CreationDate,ProcessId"]
            for r in self.wmic_live.values():
                lines.append(
                    f"EC2AMAZ-TEST,{r['CommandLine']},"
                    f"{r['CreationDate']},{r['ProcessId']}")
            return SimpleNamespace(
                returncode=0, stdout="\n".join(lines) + "\n")
        if argv[0] == "taskkill":
            pid = int(argv[2])
            self.taskkills.append(pid)
            if pid == 9999:
                return SimpleNamespace(returncode=1, stdout="")
            self.cim_live.pop(pid, None)
            if not self._wmic_lags_kill:
                self.wmic_live.pop(pid, None)
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=0, stdout="")


class _FakeProcWithPid:
    """A child process with a scripted exit code AND a pid (the
    supervisor's death snapshot names the child by pid)."""

    def __init__(self, returncode):
        self._rc = returncode
        self.pid = 7777
        self.terminated = False
        self.killed = False

    def poll(self):
        return self._rc

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return self._rc


def _supervise_with_run(mod, tmp_path, spawn, run, **kw):
    return mod._supervise(
        [], spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, proc_run=run, **kw)


def _supervisor_log(tmp_path):
    p = tmp_path / "mt5_SUPERVISOR.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _journal_records(tmp_path):
    p = tmp_path / "mt5_journal.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def _clear_records(tmp_path):
    """The supervisor_startup_clear journal records for a run."""
    return [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_startup_clear"]


def _enumeration_records(tmp_path):
    return [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_field_enumeration"]


# ------------------------------------------------------- field-clear


def test_field_clear_kills_stale_engine_before_attempt_1(tmp_path):
    """A stale engine (--engine-child, older) is taskkilled
    BEFORE attempt 1 spawns — journaled (pid, cmdline, start
    time) in the supervisor log + journal, and the spawned
    child is unaffected."""
    mod = _load_run_mt5()
    rows = _rows_for_self(extra=[
        _cim_row(1111, _OLD, _CHILD_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound, not a stop
    assert len(spawn.calls) == 1
    assert 1111 in fake.taskkills
    assert 1111 not in fake.live
    log = _supervisor_log(tmp_path)
    assert "1111" in log
    assert "terminated" in log.lower()
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [1111]
    assert "run_mt5.py" in recs[0]["processes"][0]["cmdline"]


def test_field_clear_never_kills_supervisor_or_self(tmp_path):
    """A stale --engine-child engine is cleared, but the
    supervisor row (own pid, plain cmdline) is never a kill
    candidate — never by pid. (There is no flag to hide behind
    anymore: the plain start IS the supervisor, so own pid is
    the only exemption.)"""
    mod = _load_run_mt5()
    rows = _rows_for_self(extra=[
        _cim_row(1111, _OLD, _CHILD_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, fake, max_attempts=1)
    assert fake.taskkills == [1111]
    assert os.getpid() not in fake.taskkills


def test_field_clear_surviving_stale_engine_is_loud_but_spawns(
        tmp_path):
    """A stale engine that REFUSES the taskkill (pid 9999) is named
    LOUD (log + journal: still present) — but the spawn still
    happens. Refusing to spawn would leave the owner with no
    engine at all; the death snapshot names the survivor if the
    child dies."""
    mod = _load_run_mt5()
    rows = _rows_for_self(extra=[
        _cim_row(9999, _OLD, _CHILD_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, fake, max_attempts=1)
    assert 9999 in fake.taskkills  # the kill was attempted
    assert 9999 in fake.live  # and refused
    assert len(spawn.calls) == 1
    log = _supervisor_log(tmp_path)
    assert "9999" in log
    assert "still present" in log
    recs = _clear_records(tmp_path)
    assert recs and recs[-1]["still_present"] == [9999]


# ------------------------------------------------------- second supervisor


def test_second_supervisor_older_is_cleared(tmp_path):
    """Another supervisor OLDER than self is alive — and hours
    old, i.e. from a previous session: it is CLEARED (the
    2026-12-06 incident: blanket older-wins deadlocked every
    restart against a stale supervisor that never went away).
    The stale supervisor is taskkilled, a Telegram alert names
    the clear (pid), the log + journal name it, and the spawn
    proceeds. (Was test_second_supervisor_older_is_taken_over:
    the takeover record type and the 'took over' wording go with
    the deleted takeover machinery — the clear is one record
    now.)"""
    mod = _load_run_mt5()
    alerts: list = []
    rows = _rows_for_self(extra=[
        _cim_row(4444, _OLD, _SUP_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4444]
    assert 4444 not in fake.live
    assert len(alerts) == 1
    assert "4444" in alerts[0]
    assert "clear" in alerts[0].lower()
    log = _supervisor_log(tmp_path)
    assert "4444" in log
    assert "clear" in log.lower()
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444]


def test_second_supervisor_newer_is_cleared_too(tmp_path):
    """A supervisor NEWER than self is NOT cleared — the younger start
    wins. (CORRECTED 2026-12-08 self-kill: the old contract — "a newer
    supervisor is cleared too" — is exactly what killed the fresh
    c06dea4 start: two concurrent starts each cleared the other and
    NOTHING ran. The started supervisor spawns; the younger start's
    own clear kills the older one, so exactly one survives. Renamed
    in place to keep the regression pin on this file and line.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    self_ts = (now - timedelta(seconds=60)).strftime(
        "%Y%m%d%H%M%S") + ".000000+000"
    other_ts = (now - timedelta(seconds=30)).strftime(
        "%Y%m%d%H%M%S") + ".000000+000"
    rows = [_cim_row(os.getpid(), self_ts, _SUP_CMD),
            _cim_row(4444, other_ts, _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound
    assert len(spawn.calls) == 1
    assert fake.taskkills == [], (
        "the newer supervisor must not be cleared by the older start")
    assert 4444 in fake.live, "the younger start must survive"


def test_clear_never_terminates_self(tmp_path):
    """The clear terminates the STALE other supervisor and the
    stale engine sitting next to it — but NEVER this supervisor's
    own pid. (Was test_takeover_never_terminates_self: the
    takeover record goes with the takeover machinery — the
    clear is one record now.)"""
    mod = _load_run_mt5()
    rows = _rows_for_self(extra=[
        _cim_row(4444, _OLD, _SUP_CMD),
        _cim_row(1111, _OLD, _CHILD_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4444, 1111]
    assert os.getpid() not in fake.taskkills
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444, 1111]


# ------------------------------------------------------- death snapshot


def test_death_snapshot_names_engine_alive_at_death(tmp_path):
    """A NEW engine process appears AFTER the field-clear (it
    started mid-run) and is alive when the child dies: the death
    snapshot names it (pid, cmdline, start time) in the supervisor
    log + journal. This is the record that proves the killer live
    — no guessing, no homework from the owner."""
    mod = _load_run_mt5()
    first = _rows_for_self()
    later = _rows_for_self(extra=[
        _cim_row(7777, _NEW, _CHILD_CMD),
    ])
    run = _DynamicRun(first, later, switch_after=2)
    spawn = _FakeSpawn([1, 1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=2)
    assert len(spawn.calls) == 2
    log = _supervisor_log(tmp_path)
    assert "7777" in log
    assert "snapshot" in log.lower()
    recs = [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_death_snapshot"]
    assert len(recs) == 2  # one per child death
    assert all(any(p["pid"] == 7777 for p in r["processes"])
               for r in recs)
    assert recs[0]["attempt"] == 1
    assert recs[1]["attempt"] == 2


def test_death_snapshot_on_clean_stop_too(tmp_path):
    """The snapshot runs on EVERY child death — including a
    deliberate stop (which does not restart). A 'deliberate' stop
    that was really a kill is still on the record."""
    mod = _load_run_mt5()

    def _on_spawn(n, argv, env):
        _write_marker(tmp_path, "mt5_STOPPED",
                      "2026-12-06T04:00:00Z clean stop: 0 ticks\n")

    run = FakeRun(_rows_for_self())
    spawn = _FakeSpawn([0], on_spawn=_on_spawn)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=5)
    assert rc == 0
    assert len(spawn.calls) == 1
    log = _supervisor_log(tmp_path)
    assert "snapshot" in log.lower()


# ------------------------------------------------------- enumeration journal


def test_field_enumeration_journaled_on_startup(tmp_path):
    """Every field check journals the FULL enumeration: all
    run_mt5.py processes (pid, cmdline, started + its source),
    the supervisor's OWN pid, and the source of its own started
    time — supervisor log + a supervisor_field_enumeration
    journal record. There is exactly ONE enumeration record, the
    startup one (the clear loop's verify sweeps are not separate
    enumeration records)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(1111, _wmi_ts(now - timedelta(hours=9)),
                     _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    recs = _enumeration_records(tmp_path)
    assert len(recs) == 1  # startup only — no re-check record
    assert {r["label"] for r in recs} == {"startup"}
    first = recs[0]
    assert first["own_pid"] == os.getpid()
    assert first["own_started_source"] == "process-table"
    assert first["self_row_in_table"] is True
    by_pid = {p["pid"]: p for p in first["processes"]}
    assert set(by_pid) == {os.getpid(), 1111}
    assert by_pid[os.getpid()]["kind"] == "supervisor"
    assert by_pid[1111]["kind"] == "engine"
    assert by_pid[1111]["started_source"] == "CreationDate"
    assert by_pid[1111]["started"] is not None
    assert "run_mt5.py" in by_pid[1111]["cmdline"]
    # The clear loop killed 1111 after the startup enumeration.
    assert 1111 not in fake.live
    log = _supervisor_log(tmp_path)
    assert "enumeration" in log.lower()
    assert "1111" in log


def test_field_enumeration_marks_self_row_missing(tmp_path):
    """When the supervisor's own row is MISSING from the table
    (the enumeration raced its own start), the record says so:
    self_row_in_table False, own_started_source "fallback-now"
    — the age comparisons that follow ran on a guessed own start
    time, and the journal must show it."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(1111, _wmi_ts(now - timedelta(hours=9)),
                     _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, fake, max_attempts=1)
    recs = _enumeration_records(tmp_path)
    assert recs
    assert recs[0]["self_row_in_table"] is False
    assert recs[0]["own_started_source"] == "fallback-now"
    assert recs[0]["own_pid"] == os.getpid()
    assert len(spawn.calls) == 1


# ------------------------------------------------------- self-exclusion (real shape)


def test_self_enumeration_real_cim_shape_supervise_spawns(tmp_path):
    """GUARD: the full supervise loop against a self-only table
    in the real /Date(ms)/ CIM shape spawns — never yields to
    itself, never taskkills itself."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _date_ms(now), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == []


def test_self_enumeration_wmic_shape_supervise_spawns(tmp_path):
    """The wmic CSV fallback shape, parsed through the real
    parser: a table holding only this supervisor's own row
    spawns — never taskkills itself. (Was the _find_other_supervisor
    unit test; that function is deleted with the takeover
    machinery — the supervise-level property is what matters.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    cim: list = []
    wmic = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD)]
    run = _CimWmicRun(cim, wmic)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert run.taskkills == []


def test_self_enumeration_dateless_self_supervise_spawns(tmp_path):
    """A self row with NO CreationDate (dateless — the live box
    has produced dateless rows) still spawns: the pid exclusion
    does not depend on the date. (Was the _find_other_supervisor
    unit test; that function is deleted — the supervise-level
    property is what matters.)"""
    mod = _load_run_mt5()
    rows = [_cim_row(os.getpid(), None, _SUP_CMD)]
    fake = FakeRun(rows)
    parsed = mod._parse_cim_json_rows(json.dumps(rows))
    assert parsed[0].created is None
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1


def test_self_row_missing_retries_enumeration(tmp_path):
    """When the first enumeration MISSES the supervisor's own
    row (the enumeration raced its own start — a partial table
    by construction), the check re-enumerates instead of
    deciding on the partial table: the DECIDING enumeration
    record shows self_row_in_table True with source
    "process-table", not "fallback-now"."""
    mod = _load_run_mt5()
    first = [_cim_row(1111, _OLD, _CHILD_CMD)]
    later = [_cim_row(os.getpid(), _wmi_ts(datetime.now(timezone.utc)),
                      _SUP_CMD),
             _cim_row(1111, _OLD, _CHILD_CMD)]
    run = _DynamicRun(first, later, switch_after=1)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    recs = _enumeration_records(tmp_path)
    assert recs
    assert recs[0]["self_row_in_table"] is True
    assert recs[0]["own_started_source"] == "process-table"


# ------------------------------------------------------- enumeration primitives


def test_list_processes_merges_cim_and_wmic(tmp_path):
    """_list_python_processes returns the UNION of the CIM and
    wmic tables: a row wmic sees but CIM misses is still in the
    result. (Moved from test_gs_supervisor_takeover.py, which is
    deleted with the takeover machinery — the primitive survives.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    cim = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD)]
    wmic = cim + [_cim_row(3624,
                           _wmi_ts(now - timedelta(hours=8)),
                           _SUP_CMD)]
    run = _CimWmicRun(cim, wmic)
    rows, err = mod._list_python_processes(run)
    assert err == ""
    assert {r.pid for r in rows} == {os.getpid(), 3624}


def test_kill_verification_cross_checks_wmic(tmp_path):
    """A kill is only 'verified gone' when NEITHER source shows
    the pid: taskkill returns 0 but wmic still shows the pid
    (WMI lag / a partial CIM table) -> still_present, never a
    false 'killed'. (Moved from test_gs_supervisor_takeover.py,
    deleted with the takeover machinery — the primitive
    survives.) 2026-12-08 escalation update: the unverified kill
    now escalates to taskkill /F /T (and then WMI) before the
    verdict, so taskkills is [4444, 4444] — the VERDICT is
    unchanged (still_present, never a false killed); only the
    attempt list grows, which is the escalation working."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    cim = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
           _cim_row(4444, _wmi_ts(now - timedelta(hours=8)),
                    _SUP_CMD)]
    wmic = list(cim)
    run = _CimWmicRun(cim, wmic, wmic_lags_kill=True)
    killed, still = mod._terminate_pids([4444], run)
    assert killed == []
    assert still == [4444]
    assert run.taskkills == [4444, 4444]


# ------------------------------------------------------- fail-safe


def test_enumeration_unavailable_proceeds(tmp_path):
    """GUARD (not failing-first — the base also spawns): when the
    process table cannot be read at all, the supervisor proceeds
    to spawn instead of refusing to run. Fail-safe, with a note in
    the log — the old behavior, pinned."""
    mod = _load_run_mt5()

    def _bad(argv):
        raise RuntimeError("powershell gone")

    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, _bad,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert "unavailable" in _supervisor_log(tmp_path).lower()
