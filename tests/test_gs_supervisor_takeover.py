"""GS supervisor TAKEOVER (2026-12-06).

Live incident 04:39 MST: the owner pulled main 135ffec2 (field
clear), closed the old PowerShell window, restarted — and the new
supervisor printed "another supervisor is already running (pid
3624, started 2026-12-06 11:38 UTC)" and exited. The old
supervisor survived closing its window, so the field-clear rule
"older wins, newer yields" now deadlocks every restart: the new
supervisor always yields to a stale one that never goes away.

The trace (WORKLOG.md, read fresh from 135ffec2) settles the two
open questions with evidence, not assumption:
- The "started" stamp is the process's own WMI CreationDate
  (`_report_other_supervisor` formats `row.created`) — NOT the
  pid file's `started_at`, which the field check never reads.
  pid 3624 was therefore created at 11:38 UTC: NOT the 03:28
  MST (10:28 UTC) supervisor. Shape (a) as stated is refuted.
- Pure self-detection (b) is IMPOSSIBLE in the current code:
  `_find_older_supervisor` filters `r.pid != own_pid` and the
  entry process carries no supervisor flag. The shape consistent
  with all the evidence is a supervisor created at 11:38 UTC —
  a same-minute second start whose first start's enumeration
  missed the old supervisor (a successful but partial CIM table
  returns no error, so the fail-safe "proceed" path never
  fires). The full-enumeration journal this lane adds is the
  instrument that discriminates next time.
- Nothing in the repo detaches anything (no creationflags, no
  SetConsoleCtrlHandler, no DETACHED_PROCESS anywhere): closing
  the window SHOULD terminate the console-attached supervisor
  (CTRL_CLOSE_EVENT, default handler terminates). The survival
  is therefore an external fact about how it was closed/started,
  not a code path — so the TAKEOVER is the documented restart
  path: a restart no longer depends on the old supervisor dying
  with its window.

The fix (this file proves it): the other supervisor's age is
measured against NOW, not against self. Age > 60s (a previous
session — clearly stale) -> terminate it, let the field-clear
take its engine child, journal both kills, alert LOUD, spawn.
Age <= 60s (a genuine simultaneous start) -> older-wins /
newer-yields (exit 2) — the deadlock guard stays. Age unknown
(dateless row) -> yield, never take over blind.

Failing-first: every test marked [FF] fails on the 135ffec2 base
(no takeover, no enumeration journal, no _find_other_supervisor).
Tests marked GUARD pin behaviour the base already has (the
simultaneous-start convergence, the dateless yield, the real-shape
self-enumeration) and pass on both sides.
"""
import json
import os
from datetime import datetime, timedelta, timezone

from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    _OTHER_CMD,
    FakeRun,
    _cim_row,
)
from tests.test_gs_supervisor import (
    _FakeSpawn,
    _load_run_mt5,
)
from tests.test_gs_supervisor_field_clear import (
    _CHILD_CMD,
    _SUP_CMD,
    _DynamicRun,
    _journal_records,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)


def _wmi_ts(dt: datetime) -> str:
    """WMI CreationDate string for a datetime (the wmic shape)."""
    return dt.strftime("%Y%m%d%H%M%S") + ".000000+000"


def _date_ms(dt: datetime) -> str:
    """PowerShell ConvertTo-Json CreationDate for a datetime: the
    /Date(<ms>)/ shape the real CIM enumeration emits."""
    return f"/Date({int(dt.timestamp() * 1000)})/"


def _takeover_records(tmp_path):
    return [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_takeover"]


def _enumeration_records(tmp_path):
    return [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_field_enumeration"]


def _already_running_records(tmp_path):
    return [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_already_running"]


# ------------------------------------------------------- enumeration journal


def test_field_enumeration_journaled_on_startup(tmp_path):
    """[FF] Every field check journals the FULL enumeration: all
    run_mt5.py processes (pid, cmdline, started + its source),
    the supervisor's OWN pid, and the source of its own started
    time — supervisor log + a supervisor_field_enumeration
    journal record, for BOTH checks (startup + re-check). The
    next 11:38-vs-10:28 question is answerable from this record,
    not guessed."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(1111, _wmi_ts(now - timedelta(hours=9)),
                     _ENGINE_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    recs = _enumeration_records(tmp_path)
    assert len(recs) == 2  # startup + re-check
    assert {r["label"] for r in recs} == {"startup", "re-check"}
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
    # The re-check runs after the field-clear killed 1111.
    assert {p["pid"] for p in recs[1]["processes"]} == {os.getpid()}
    log = _supervisor_log(tmp_path)
    assert "enumeration" in log.lower()
    assert "1111" in log


def test_field_enumeration_marks_self_row_missing(tmp_path):
    """[FF] When the supervisor's own row is MISSING from the
    table (the enumeration raced its own start), the record says
    so: self_row_in_table False, own_started_source
    "fallback-now" — the age comparisons that follow ran on a
    guessed own start time, and the journal must show it."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(1111, _wmi_ts(now - timedelta(hours=9)),
                     _ENGINE_CMD)]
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


def test_self_enumeration_real_cim_shape_finds_no_other(tmp_path):
    """[FF] The REAL enumeration shape: CIM JSON text exactly as
    PowerShell emits it — /Date(<ms>)/ CreationDate — holding
    ONLY this supervisor's own row (real os.getpid()). Parsed
    through the real parser, the decision finds ZERO other
    supervisors. A fixture row alone would not prove this: the
    live failure mode, if any, lives in the parse + decide
    path, not in a hand-built _ProcRow."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    text = json.dumps([_cim_row(os.getpid(), _date_ms(now),
                                _SUP_CMD)])
    rows = mod._parse_cim_json_rows(text)
    assert len(rows) == 1
    assert rows[0].pid == os.getpid()
    assert rows[0].created is not None
    other = mod._find_other_supervisor(rows, os.getpid())
    assert other is None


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


def test_self_enumeration_wmic_shape_finds_no_other(tmp_path):
    """[FF] The wmic CSV fallback shape, parsed through the real
    parser: a table holding only this supervisor's own row finds
    ZERO other supervisors."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    csv_text = (
        "Node,CommandLine,CreationDate,ProcessId\n"
        f"EC2AMAZ-TEST,{_SUP_CMD},{_wmi_ts(now)},{os.getpid()}\n")
    rows = mod._parse_wmic_csv_rows(csv_text)
    assert len(rows) == 1
    assert rows[0].pid == os.getpid()
    assert rows[0].created is not None
    assert mod._find_other_supervisor(rows, os.getpid()) is None


def test_self_enumeration_dateless_self_finds_no_other(tmp_path):
    """GUARD: a self row with NO CreationDate (dateless — the
    live box has produced dateless rows) still finds zero other
    supervisors: the pid exclusion does not depend on the date."""
    mod = _load_run_mt5()
    rows = [_cim_row(os.getpid(), None, _SUP_CMD)]
    fake = FakeRun(rows)
    parsed = mod._parse_cim_json_rows(json.dumps(rows))
    assert parsed[0].created is None
    assert mod._find_other_supervisor(parsed, os.getpid()) is None
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1


# ------------------------------------------------------- takeover


def test_takeover_stale_supervisor_and_its_engine(tmp_path):
    """[FF] THE REPORTED SHAPE: another supervisor from a
    previous session (10 minutes old) plus its engine child.
    The new supervisor terminates the stale supervisor AND the
    field-clear takes the engine child, journals BOTH kills,
    alerts LOUD, and spawns — it does NOT exit 2 forever."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(minutes=10)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4444, _wmi_ts(old), _SUP_CMD),
            _cim_row(1111, _wmi_ts(old), _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    # Supervisor first (so it cannot respawn), then its engine.
    assert fake.taskkills == [4444, 1111]
    assert 4444 not in fake.live
    assert 1111 not in fake.live
    assert os.getpid() not in fake.taskkills
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 4444
    assert takes[0]["terminated"] == [4444]
    assert takes[0]["still_present"] == []
    clears = [r for r in _journal_records(tmp_path)
              if r.get("type") == "supervisor_field_clear"]
    assert clears and clears[0]["terminated"] == [1111]
    assert len(alerts) == 1
    assert "4444" in alerts[0]
    assert "took over" in alerts[0].lower()
    log = _supervisor_log(tmp_path)
    assert "took over" in log.lower()
    assert "4444" in log


def test_takeover_refused_exits_without_spawning(tmp_path):
    """[FF] A stale supervisor that REFUSES the taskkill (pid
    9999) is NOT papered over: exit 2, no spawn, no engine
    kill — proceeding would spawn the competing engine the
    whole rule exists to prevent. The refusal is journaled +
    alerted LOUD."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(minutes=10)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(9999, _wmi_ts(old), _SUP_CMD),
            _cim_row(1111, _wmi_ts(old), _ENGINE_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=5,
                             alert_fn=alerts.append)
    assert rc == 2
    assert spawn.calls == []
    assert fake.taskkills == [9999]  # attempted, once
    assert 1111 in fake.live  # field-clear never ran
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 9999
    assert takes[0]["still_present"] == [9999]
    assert takes[0]["terminated"] == []
    assert alerts and "9999" in alerts[0]


def test_takeover_never_kills_self_or_non_run_mt5(tmp_path):
    """[FF] The takeover kills ONLY the stale supervisor and
    run_mt5.py engines: never self, never a non-run_mt5.py
    python process sitting next to it."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(minutes=10)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4444, _wmi_ts(old), _SUP_CMD),
            _cim_row(1111, _wmi_ts(old), _ENGINE_CMD),
            _cim_row(2222, _wmi_ts(old), _OTHER_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert fake.taskkills == [4444, 1111]
    assert 2222 in fake.live
    assert os.getpid() not in fake.taskkills


def test_takeover_age_boundary(tmp_path):
    """[FF] The 60s line, both sides: 59s old yields (within the
    simultaneous-start window — older-wins still applies), 61s
    old is taken over. The one-second margins keep the test off
    the wall-clock edge."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    # 59s old, older than self (self 30s old) -> yield, exit 2.
    rows = [_cim_row(os.getpid(),
                     _wmi_ts(now - timedelta(seconds=30)), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=59)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=5)
    assert rc == 2
    assert spawn.calls == []
    assert fake.taskkills == []
    # 61s old -> takeover, spawn.
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=61)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [5555]
    assert len(_takeover_records(tmp_path)) == 1


def test_young_other_supervisor_yields_no_kill(tmp_path):
    """[FF] A supervisor 50s old — a genuine simultaneous start,
    older than self (self 45s old) — still yields with exit 2
    and NO kill: the deadlock guard stays for the young case.
    (On the base this PROCEEDS: the base compares the other
    against self's fixture age, not against now.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(),
                     _wmi_ts(now - timedelta(seconds=45)), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=50)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=5,
                             alert_fn=alerts.append)
    assert rc == 2
    assert spawn.calls == []
    assert fake.taskkills == []
    assert len(alerts) == 1
    assert "5555" in alerts[0]
    recs = _already_running_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["other_pid"] == 5555
    assert recs[0]["other_age_seconds"] is not None
    assert recs[0]["other_age_seconds"] <= 60
    assert _takeover_records(tmp_path) == []


def test_simultaneous_starts_converge_to_one_engine(tmp_path):
    """GUARD: two supervisors starting seconds apart converge to
    exactly ONE engine: the newer start sees the older as older
    and yields (exit 2, no spawn); the older start sees the
    newer as newer and proceeds (spawns once)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    # Older start (self 10s old, other 5s old = newer): proceeds.
    rows = [_cim_row(os.getpid(),
                     _wmi_ts(now - timedelta(seconds=10)), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=5)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == []
    # Newer start (self 5s old, other 10s old = older): yields.
    rows = [_cim_row(os.getpid(),
                     _wmi_ts(now - timedelta(seconds=5)), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=10)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=5)
    assert rc == 2
    assert spawn.calls == []
    assert fake.taskkills == []


def test_takeover_dateless_other_yields(tmp_path):
    """[FF] A dateless other supervisor (no CreationDate — the
    live box has produced dateless rows) is NEVER taken over
    blind: its age is unprovable, so it yields with exit 2 and
    the journal names the reason (age unknown)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4444, None, _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=5)
    assert rc == 2
    assert spawn.calls == []
    assert fake.taskkills == []
    assert _takeover_records(tmp_path) == []
    recs = _already_running_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["other_pid"] == 4444
    assert recs[0]["other_age_seconds"] is None


def test_takeover_second_check_catches_late_stale_supervisor(tmp_path):
    """[FF] THE CASCADE SHAPE: check 1's table MISSES the stale
    supervisor (the first start's enumeration was partial), so
    check 1 passes — but the re-check after the field-clear sees
    it (hours old) and takes it over before the spawn. The
    double-start deadlock cannot hide in the check-then-spawn
    window."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=9)
    first = _rows_for_self()
    later = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
             _cim_row(4444, _wmi_ts(old), _SUP_CMD)]
    run = _DynamicRun(first, later, switch_after=1)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert 4444 in run.taskkills
    assert 4444 not in run.live
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 4444
