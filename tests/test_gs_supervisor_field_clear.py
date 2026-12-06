"""GS supervisor FIELD-CLEAR + DEATH SNAPSHOTS (2026-12-06).

The owner pulled 46dae80f, restarted, and the engine died at warmup
qm_d1 AGAIN — attempts 4 and 5 in the 03:33 screenshot, exit 1,
phase startup, no traceback, no death marker. The parent traced the
code live: the death bypasses Python entirely (every Python-raised
death writes a marker), exit 1 is taskkill's signature on this box,
and the engine cannot kill itself — the only in-system terminator
is ANOTHER engine process's sole-poller claim / yielded-standby
re-check (taskkill /F).

The trace (WORKLOG.md, read fresh from 46dae80f) proves the shape:
- The new engine's claim runs on the poller thread concurrent with
  warmup — and the synchronous fallback runs only AFTER all warmup
  evaluations. A death at warmup qm_d1 happens before any claim can
  clear the stale engine.
- Kill path A (stale-update peek, heartbeat-blind): a yielded older
  engine's `_tg_offset` is frozen at yield time; its peek returns
  every update since the yield, and any update >120s old makes it
  taskkill the holder — the new engine — within 60s of its start.
- Kill path B (deaf takeover): a dateless new engine with no fresh
  heartbeat is terminated once the standby's grace elapsed (both
  engines were dateless on the live box, 2026-12-05).

The fix: the supervisor clears the field BEFORE spawning attempt 1
(no warmup, no claim race, no new engine yet to kill) and snapshots
the run_mt5.py process table on EVERY child death — so the next
death names its killer instead of guessing. A second supervisor
never spawns a competing engine: the older supervisor wins, the
newer exits loudly (age rule — the same policy as the claim; a
plain "any other supervisor -> exit" fails on simultaneous start,
both exiting and no engine running at all).

Failing-first: every test here fails on the 46dae80f base (no
field-clear, no second-supervisor exit, no snapshot, no _PS_LIST).
The two age-rule / fail-safe guard tests are marked as guards, not
failing-first: they pin the design against a naive implementation.
"""
import json
import os
from types import SimpleNamespace

from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    FakeRun,
    _cim_row,
)
from tests.test_gs_supervisor import (
    _FakeSpawn,
    _load_run_mt5,
    _write_marker,
)

_SUP_CMD = _ENGINE_CMD + " --mt5-supervisor"
_CHILD_CMD = _ENGINE_CMD + " --engine-child"
_OLD = "20261206020000.000000+000"   # 02:00 UTC — older than self
_NEW = "20261206040000.000000+000"   # 04:00 UTC — newer than self
_SELF_CREATED = "20261206030000.000000+000"  # 03:00 UTC — self's age


def _rows_for_self(*, extra=()):
    """Fake table with the supervisor's own row (own pid, supervisor
    flag, 03:00) plus ``extra`` rows."""
    return [_cim_row(os.getpid(), _SELF_CREATED, _SUP_CMD),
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


# ------------------------------------------------------- field-clear


def test_field_clear_kills_stale_engine_before_attempt_1(tmp_path):
    """A stale engine (older, plain run_mt5.py cmdline) is
    taskkilled BEFORE attempt 1 spawns — journaled (pid, cmdline,
    start time) in the supervisor log + journal, and the spawned
    child is unaffected."""
    mod = _load_run_mt5()
    rows = _rows_for_self(extra=[
        _cim_row(1111, _OLD, _ENGINE_CMD),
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
    recs = [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_field_clear"]
    assert len(recs) == 1
    assert recs[0]["terminated"] == [1111]
    assert "run_mt5.py" in recs[0]["processes"][0]["cmdline"]


def test_field_clear_never_kills_supervisor_or_self(tmp_path):
    """A stale --engine-child engine is cleared, but the supervisor
    row (own pid, --mt5-supervisor flag) is never a kill candidate
    — neither by pid nor by flag."""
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
        _cim_row(9999, _OLD, _ENGINE_CMD),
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
    recs = [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_field_clear"]
    assert recs and recs[0]["still_present"] == [9999]


# ------------------------------------------------------- second supervisor


def test_second_supervisor_older_is_taken_over(tmp_path):
    """Another supervisor OLDER than self is alive — and hours
    old, i.e. from a previous session: it is TAKEN OVER (the
    2026-12-06 incident: blanket older-wins deadlocked every
    restart against a stale supervisor that never went away).
    The stale supervisor is taskkilled, a Telegram alert names
    the takeover (pid, start time), the log + journal name it,
    and the spawn proceeds. (Was
    test_second_supervisor_older_exits_with_distinct_code on the
    field-clear lane: exit 2 was the old rule; the takeover
    policy replaces it for stale supervisors. The exit-2 case
    now lives in test_gs_supervisor_takeover.py, young-other.)"""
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
    assert "took over" in alerts[0].lower()
    log = _supervisor_log(tmp_path)
    assert "4444" in log
    assert "took over" in log.lower()
    recs = [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_takeover"]
    assert len(recs) == 1
    assert recs[0]["other_pid"] == 4444
    assert recs[0]["terminated"] == [4444]


def test_second_supervisor_newer_than_self_proceeds(tmp_path):
    """GUARD (not failing-first — the base also spawns): the age
    rule's other direction. A supervisor NEWER than self is alive
    AND young (seconds old — a genuine simultaneous start): self
    proceeds and spawns — the newer one will see self as older
    and exit when IT runs its check. A naive 'any other
    supervisor -> exit' implementation fails this test (and would
    fail on simultaneous start, both exiting with no engine).
    NOTE: the other supervisor's age is measured against NOW,
    not against self — the old _NEW fixture (04:00 UTC, hours
    old at test time) is a TAKEOVER case under the takeover
    policy, so this guard uses fresh timestamps."""
    from datetime import datetime, timedelta, timezone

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
    assert fake.taskkills == []


def test_takeover_never_terminates_self(tmp_path):
    """The takeover terminates the STALE other supervisor and the
    stale engine sitting next to it — but NEVER this supervisor's
    own pid. (Was test_second_supervisor_never_terminates_itself
    on the field-clear lane: under the old older-wins rule the
    exit taskkilled nothing; under the takeover policy the old
    other IS terminated — the pinned property is that self is
    never a kill candidate.)"""
    mod = _load_run_mt5()
    rows = _rows_for_self(extra=[
        _cim_row(4444, _OLD, _SUP_CMD),
        _cim_row(1111, _OLD, _ENGINE_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4444, 1111]
    assert os.getpid() not in fake.taskkills
    recs = [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_takeover"]
    assert len(recs) == 1
    assert recs[0]["other_pid"] == 4444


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


# ------------------------------------------------------- fail-safe + agreement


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


def test_supervisor_command_shapes_agree_with_claim():
    """The supervisor's enumeration commands are the claim's
    commands: PowerShell CIM JSON first, wmic CSV fallback,
    taskkill /F for the kill, run_mt5.py as the engine script.
    A drift would silently un-match the field the claim sees —
    so the agreement itself is pinned here (same pattern as the
    flag agreement test)."""
    from goldenswing.execution import sole_poller

    mod = _load_run_mt5()
    assert mod._PS_LIST == sole_poller._PS_LIST
    assert mod._WMIC_LIST == sole_poller._WMIC_LIST
    assert mod._TASKKILL == sole_poller._TASKKILL
    assert mod._ENGINE_SCRIPT == sole_poller.ENGINE_SCRIPT
