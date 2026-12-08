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

The fix (this file proves it): the started supervisor always
wins — it terminates EVERY other supervisor (any age, any
token) and clears every other engine, then spawns. Age is no
longer a decision input: a young other is cleared, not yielded
to (the 2026-12-07 23:12 incident: two starts each yielded to
the other's young supervisor and both exited, nothing running).
A dateless row is cleared too. A kill that refuses is LOUD
(log + journal + alert) but never blocks the spawn — the
engine-level sole-poller claim is the backstop. Owner
directive 2026-12-07.

Failing-first: every test marked [FF] fails on the 135ffec2 base
(no takeover, no enumeration journal, no _find_other_supervisor).
Tests marked GUARD pin behaviour the base already has (the
simultaneous-start convergence, the dateless yield, the real-shape
self-enumeration) and pass on both sides.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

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
    _OLD,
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
    journal record. UPDATED (owner directive 2026-12-07): the
    second check is gone — the clear loop re-enumerates as it
    works — so there is exactly ONE enumeration record, the
    startup one."""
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
    assert len(recs) == 1  # startup only — no re-check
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
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a stale supervisor that REFUSES the taskkill
    (pid 9999) does NOT block the start. The refusal is
    journaled + alerted LOUD, the engine next to it is still
    cleared, and the start spawns anyway — the engine-level
    sole-poller claim is the backstop for the refused
    supervisor. Under the old contract this exited 2 with no
    spawn; that refusal-exit is deleted."""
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
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [9999, 1111]  # 9999 attempted once
    assert 1111 not in fake.live  # engine still cleared
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 9999
    assert takes[0]["still_present"] == [9999]
    assert takes[0]["terminated"] == []
    assert alerts and "9999" in alerts[0]
    assert "refused" in alerts[0].lower()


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
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): the 60s line is GONE. Age no longer decides
    anything: a 59s-old other and a 61s-old other are BOTH
    cleared and the start spawns. The one-second margins keep
    the test off the wall-clock edge; both sides of the old
    line now behave identically."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    # 59s old, older than self (self 30s old) -> cleared, spawn.
    rows = [_cim_row(os.getpid(),
                     _wmi_ts(now - timedelta(seconds=30)), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=59)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [5555]
    # 61s old -> cleared, spawn.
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
    assert len(_takeover_records(tmp_path)) == 2


def test_young_other_supervisor_yields_no_kill(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a supervisor 50s old — a genuine simultaneous
    start, older than self (self 45s old) — is CLEARED and the
    start spawns. The young-yield deadlock guard is deleted:
    yielding to a young other is what left nothing running on
    2026-12-07 23:12. No supervisor_already_running record is
    written anymore (that record type goes with the yield
    path)."""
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
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [5555]
    assert len(alerts) == 1
    assert "5555" in alerts[0]
    assert "took over" in alerts[0].lower()
    assert _already_running_records(tmp_path) == []
    recs = _takeover_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["other_pid"] == 5555


def test_simultaneous_starts_converge_to_one_engine(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): two supervisors starting seconds apart BOTH
    clear the other and spawn — neither yields. Convergence to
    one engine now comes from the engine-level sole-poller
    claim (the second engine to claim the poll yields), not
    from a supervisor yield that could leave nothing running."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    # Older start (self 10s old, other 5s old = newer): clears
    # the newer one and proceeds.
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
    assert fake.taskkills == [5555]
    # Newer start (self 5s old, other 10s old = older): clears
    # the older one and proceeds too.
    rows = [_cim_row(os.getpid(),
                     _wmi_ts(now - timedelta(seconds=5)), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=10)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [5555]


def test_takeover_dateless_other_yields(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a dateless other supervisor (no CreationDate
    — the live box has produced dateless rows) is CLEARED like
    any other: an unprovable age is no veto and no yield. The
    takeover record names the unknown age (other_age_seconds
    None)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4444, None, _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4444]
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 4444
    assert takes[0]["other_age_seconds"] is None
    assert _already_running_records(tmp_path) == []


def test_takeover_second_check_catches_late_stale_supervisor(tmp_path):
    """[FF] THE CASCADE SHAPE: check 1's table MISSES the stale
    supervisor (the first start's enumeration was partial), so
    the startup enumeration passes — but the clear loop's
    re-enumeration after the (empty) first pass sees it (hours
    old) and takes it over before the spawn. The double-start
    deadlock cannot hide in the check-then-spawn window. The
    old second check is gone; the sweep loop does the catching
    now."""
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


# ------------------------------------------------------- 2026-12-06 19:39 UTC
# incident: the takeover build yielded to a 2s-old phantom while
# the genuinely stale supervisor (8h old) was missing from the
# CIM table. The start never converged to one running engine.
#
# Two failure modes, pinned here:
# (a) PARTIAL TABLE — CIM misses a supervisor wmic sees. The
#     check decided on the partial table and never found the
#     stale one.
# (b) HANDOVER PHANTOM — a supervisor-shaped row 2s old, born
#     with this very start (Windows os.execv handover). Pid-only
#     self-exclusion cannot see it; only a start token can.
#
# The fix: the supervisor carries a unique start token in its
# command line (--supervisor-token <hex>, minted at execv);
# enumeration is the UNION of CIM + wmic, retried until the
# self row is in the table; the decision considers ALL other
# supervisors (take over every stale one, oldest first) and a
# dateless row can no longer veto a stale takeover.


_TOKEN = "a1b2c3d4e5f6"
_SUP_CMD_TOK = _SUP_CMD + " --supervisor-token " + _TOKEN


class _CimWmicRun:
    """Fake run with SEPARATE CIM and wmic views of the process
    table: CIM can miss rows wmic sees (the live 19:39 UTC shape
    — CIM missed the 8h-old stale supervisor). powershell returns
    the CIM view as JSON; wmic returns the wmic view as CSV;
    taskkill removes the pid from both views (refused for 9999).
    ``wmic_lags_kill`` keeps a taskkilled pid in the wmic view
    (WMI lag) so kill verification can be tested. ``exit_pids``
    are pids that exit after the first powershell enumeration
    (round 8: the execv handover phantom — the pre-execv process
    exits within seconds, so a fake that keeps it forever models
    a second supervisor, not a phantom)."""

    def __init__(self, cim_rows, wmic_rows, *, wmic_lags_kill=False,
                 exit_pids=()):
        self.cim_live = {r["ProcessId"]: dict(r) for r in cim_rows}
        self.wmic_live = {r["ProcessId"]: dict(r) for r in wmic_rows}
        self._wmic_lags_kill = wmic_lags_kill
        self._exit_pids = set(exit_pids)
        self._ps_calls = 0
        self.taskkills: list[int] = []

    def __call__(self, argv):
        if argv[0] == "powershell":
            self._ps_calls += 1
            if self._ps_calls >= 2:
                for pid in self._exit_pids:
                    self.cim_live.pop(pid, None)
                    self.wmic_live.pop(pid, None)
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


def _supervise_with_token(mod, tmp_path, spawn, run, token, **kw):
    """_supervise as the supervisor fate runs it: argv carries
    --supervisor-token <token> (main() puts it there at execv).
    The literal flag (not mod.SUPERVISOR_TOKEN_FLAG) so the
    failing-first run reaches the DECISION on the base instead
    of AttributeErroring in the helper."""
    return mod._supervise(
        ["--supervisor-token", token],
        spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, proc_run=run, **kw)


class _PhantomExitingRun:
    """FakeRun whose phantom pid exits after the first powershell
    enumeration — the real execv handover: the old pid is gone by
    the time the start re-enumerates (round 8: persistence is
    what distinguishes the phantom from a genuine second
    supervisor, so the fake must model the exit)."""

    def __init__(self, rows, *, phantom_pid):
        self.live = {r["ProcessId"]: dict(r) for r in rows}
        self.taskkills: list[int] = []
        self._phantom_pid = phantom_pid
        self._calls = 0

    def __call__(self, argv):
        if argv[0] == "powershell":
            self._calls += 1
            if self._calls >= 2:
                self.live.pop(self._phantom_pid, None)
            rows = [dict(r) for r in self.live.values()]
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps(rows))
        if argv[0] == "taskkill":
            pid = int(argv[2])
            self.taskkills.append(pid)
            self.live.pop(pid, None)
            return SimpleNamespace(returncode=0, stdout="")
        if argv[0] == "wmic":
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout="")


def test_handover_phantom_with_own_token_does_not_block_start(
        tmp_path):
    """[FF] THE PHANTOM SHAPE: a supervisor-shaped row 2s old,
    carrying THIS start's token (the Windows execv handover —
    one start briefly shows two supervisor-flagged rows under
    different pids), must never count as "another supervisor":
    the start spawns, the phantom is never killed, never yielded
    to. On the base the phantom is older than self by 2s, so the
    60s window yields (exit 2) and no engine ever runs. Round 8:
    the fake models the real phantom — it EXITS before the
    confirmation re-enumeration (a fake that keeps it forever
    models a second supervisor, not a phantom, and persistence
    is exactly what distinguishes the two)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(4596, _wmi_ts(now - timedelta(seconds=2)),
                     _SUP_CMD_TOK)]
    fake = _PhantomExitingRun(rows, phantom_pid=4596)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_token(mod, tmp_path, spawn, fake, _TOKEN,
                               max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == []
    assert _already_running_records(tmp_path) == []
    assert _takeover_records(tmp_path) == []
    # The token never leaks to the engine child.
    assert "--supervisor-token" not in spawn.calls[0][0]
    assert _TOKEN not in spawn.calls[0][0]


def test_partial_table_missing_stale_supervisor_still_converges(
        tmp_path):
    """[FF] THE LIVE 19:39 UTC SHAPE: CIM shows self + the 2s-old
    phantom but MISSES the 8h-old stale supervisor (and its
    engine); wmic sees all four. The start must still converge:
    the stale supervisor is taken over, its engine cleared, the
    engine spawns — the phantom is ignored (own token). On the
    base the enumeration is CIM-only, so the stale supervisor is
    invisible and the start yields to the phantom (exit 2).
    Round 8: the phantom EXITS after the first enumeration (the
    real handover phantom is gone within seconds) — a fake that
    keeps it forever models a second supervisor, not a phantom."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=8)
    cim = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
           _cim_row(4596, _wmi_ts(now - timedelta(seconds=2)),
                    _SUP_CMD_TOK)]
    wmic = cim + [_cim_row(3624, _wmi_ts(old), _SUP_CMD),
                  _cim_row(1111, _wmi_ts(old), _CHILD_CMD)]
    run = _CimWmicRun(cim, wmic, exit_pids={4596})
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_token(mod, tmp_path, spawn, run, _TOKEN,
                               max_attempts=1,
                               alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert run.taskkills == [3624, 1111]
    assert 4596 not in run.taskkills
    assert 3624 not in run.wmic_live
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 3624
    assert takes[0]["terminated"] == [3624]
    assert _already_running_records(tmp_path) == []
    assert len(alerts) == 1
    assert "3624" in alerts[0]


def test_dateless_row_does_not_veto_stale_takeover(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a dateless other supervisor (no CreationDate)
    vetoes NOTHING anymore — it is cleared in the same sweep
    as the genuinely stale dated one (dateless sorts first, so
    it goes first), and the start spawns. The old pinned rule
    (never take over blind, yield to the dateless row) is
    deleted with the yield path."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=8)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(4444, None, _SUP_CMD),
            _cim_row(5555, _wmi_ts(old), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_token(mod, tmp_path, spawn, fake, _TOKEN,
                               max_attempts=1)
    takes = _takeover_records(tmp_path)
    assert [t["other_pid"] for t in takes] == [4444, 5555]
    assert all(t["terminated"] == [t["other_pid"]] for t in takes)
    assert 4444 not in fake.live
    assert 5555 not in fake.live
    assert fake.taskkills == [4444, 5555]
    assert rc == 1
    assert len(spawn.calls) == 1


def test_three_stale_supervisors_all_taken_over(tmp_path):
    """[FF] THREE stale supervisors (10h, 5h and 2h old) plus
    their engines: the start takes over ALL THREE (oldest first,
    re-enumerating after each kill), clears all three engines,
    and spawns — at spawn time NO stale supervisor remains. On
    the base only two are taken over (startup check + the single
    re-check); the third survives and the start spawns a
    competing engine next to it."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(4444, _wmi_ts(now - timedelta(hours=10)),
                     _SUP_CMD),
            _cim_row(5555, _wmi_ts(now - timedelta(hours=5)),
                     _SUP_CMD),
            _cim_row(6666, _wmi_ts(now - timedelta(hours=2)),
                     _SUP_CMD),
            _cim_row(1111, _wmi_ts(now - timedelta(hours=10)),
                     _CHILD_CMD),
            _cim_row(2222, _wmi_ts(now - timedelta(hours=5)),
                     _CHILD_CMD),
            _cim_row(3333, _wmi_ts(now - timedelta(hours=2)),
                     _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_token(mod, tmp_path, spawn, fake, _TOKEN,
                               max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    takes = _takeover_records(tmp_path)
    assert [t["other_pid"] for t in takes] == [4444, 5555, 6666]
    assert fake.taskkills == [4444, 5555, 6666, 1111, 2222, 3333]
    assert 4444 not in fake.live
    assert 5555 not in fake.live
    assert 6666 not in fake.live


def test_self_row_missing_retries_enumeration(tmp_path):
    """[FF] When the first enumeration MISSES the supervisor's
    own row (the enumeration raced its own start — a partial
    table by construction), the check re-enumerates instead of
    deciding on the partial table: the DECIDING enumeration
    record shows self_row_in_table True with source
    "process-table", not "fallback-now". On the base the single
    enumeration decides on the partial table and journals False."""
    mod = _load_run_mt5()
    first = [_cim_row(1111, _OLD, _ENGINE_CMD)]
    later = [_cim_row(os.getpid(), _wmi_ts(datetime.now(timezone.utc)),
                      _SUP_CMD_TOK),
             _cim_row(1111, _OLD, _ENGINE_CMD)]
    run = _DynamicRun(first, later, switch_after=1)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_token(mod, tmp_path, spawn, run, _TOKEN,
                               max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    recs = _enumeration_records(tmp_path)
    assert recs
    assert recs[0]["self_row_in_table"] is True
    assert recs[0]["own_started_source"] == "process-table"


def test_list_processes_merges_cim_and_wmic(tmp_path):
    """[FF] _list_python_processes returns the UNION of the CIM
    and wmic tables: a row wmic sees but CIM misses is still in
    the result. On the base it is CIM-only (wmic is only a
    fallback when CIM fails outright), so the row is missing."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    cim = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK)]
    wmic = cim + [_cim_row(3624,
                           _wmi_ts(now - timedelta(hours=8)),
                           _SUP_CMD)]
    run = _CimWmicRun(cim, wmic)
    rows, err = mod._list_python_processes(run)
    assert err == ""
    assert {r.pid for r in rows} == {os.getpid(), 3624}


def test_supervisor_execv_argv_carries_token(tmp_path):
    """[FF] main()'s execv argv carries the supervisor flag AND
    a fresh --supervisor-token <12 hex> AND forwards the engine
    args in order. The token is what lets a later start tell its
    own handover apart from a genuinely different supervisor."""
    mod = _load_run_mt5()
    argv = mod._supervisor_execv_argv(["--max-ticks", "5"])
    assert mod.SUPERVISOR_FLAG in argv
    assert mod.SUPERVISOR_TOKEN_FLAG in argv
    i = argv.index(mod.SUPERVISOR_TOKEN_FLAG)
    token = argv[i + 1]
    assert len(token) == 12
    int(token, 16)  # hex
    assert argv[-2:] == ["--max-ticks", "5"]
    # Two calls mint different tokens.
    assert (mod._supervisor_execv_argv([])[i + 1]
            != token)


def test_supervisor_token_stripped_from_engine_child(tmp_path):
    """[FF] The engine child never sees the supervisor token:
    _supervise strips --supervisor-token <hex> from the argv it
    forwards, so the child's command line stays the plain engine
    shape (and a token can never leak into an engine row the
    field-clear would misread). On the base the token rides
    through to the child."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_token(mod, tmp_path, spawn, fake, _TOKEN,
                               max_attempts=1)
    assert rc == 1
    child_argv = spawn.calls[0][0]
    assert mod.ENGINE_CHILD_FLAG in child_argv
    assert mod.SUPERVISOR_TOKEN_FLAG not in child_argv
    assert _TOKEN not in child_argv


def test_takeover_guard_refuses_own_token_family(tmp_path):
    """[FF] The clear guard refuses a row carrying THIS
    start's token even under a different pid (the handover
    phantom): it must never be a kill candidate. Direct unit
    test on the guard — the end-to-end shape is covered by
    test_handover_phantom_with_own_token_does_not_block_start.
    UPDATED: the guard now lives in _clear_one_supervisor (the
    old _takeover_supervisor is deleted with the yield path)."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    phantom = mod._ProcRow(
        pid=4596,
        command_line=_SUP_CMD_TOK,
        created=now - timedelta(seconds=2))
    fake = FakeRun([])
    journal_file = tmp_path / "mt5_journal.jsonl"
    alerts: list = []
    ok = mod._clear_one_supervisor(
        phantom, fake, tmp_path, journal_file, alerts.append,
        os.getpid(), 2.0, own_token=_TOKEN)
    assert ok is False
    assert fake.taskkills == []


def test_kill_verification_cross_checks_wmic(tmp_path):
    """[FF] A kill is only 'verified gone' when NEITHER source
    shows the pid: taskkill returns 0 but wmic still shows the
    pid (WMI lag / a partial CIM table) -> still_present, never
    a false 'killed'. On the base the verification is CIM-only,
    so the pid reads as killed."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    cim = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
           _cim_row(4444, _wmi_ts(now - timedelta(hours=8)),
                    _SUP_CMD)]
    wmic = list(cim)
    run = _CimWmicRun(cim, wmic, wmic_lags_kill=True)
    killed, still = mod._terminate_pids([4444], run)
    assert killed == []
    assert still == [4444]
    assert run.taskkills == [4444]
