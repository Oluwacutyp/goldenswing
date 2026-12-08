"""GoldenSwing SINGLE ENGINE (2026-12-07): the one started always runs.

Owner directive (2026-12-07 16:24-16:25 MST): a single engine should
always run and it is the one started — nothing about old supervisors
concerns him; the yield / takeover / confirmation machinery is crap
that does nothing. The supervisor log is NOT available and must not
be asked for; the mechanism behind pids 1236/3796 does not matter.

The failure this replaces: after pulling round 8 (5702e02), two
starts both printed "another supervisor is already running (pid
1236 / 3796, started 23:12 UTC, age 6-7s, within the 60s
simultaneous-start window) — this supervisor will NOT spawn a
competing engine; exiting". Both exited. Nothing is running.

The spec: a start NEVER exits because another supervisor is running.
The starter clears every other supervisor and engine out of the way
(any age, any token) and spawns its engine. Self is never a target
(own pid or own token — a row carrying this start's token IS this
start, whatever its pid). The engine-level sole-poller claim stays
as the only duplicate backstop.

Failing-first: every test marked [FF] fails on the 5702e02 base (the
starter yields with exit 2). Tests marked GUARD pin behaviour the
base already has and pass on both sides.
"""
import os
from datetime import datetime, timedelta, timezone

from goldenswing.execution.sole_poller import claim_sole_poller
from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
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
    _journal_records,
    _supervise_with_run,
    _supervisor_log,
)
from tests.test_gs_supervisor_takeover import (
    _SUP_CMD_TOK,
    _TOKEN,
    _supervise_with_token,
    _wmi_ts,
)

_OTHER_TOKEN = "0123456789ab"  # a DIFFERENT start's token


def _takeover_records(tmp_path):
    return [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_takeover"]


def _already_running_records(tmp_path):
    return [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_already_running"]


def test_young_other_supervisor_present_starter_proceeds_and_spawns(
        tmp_path):
    """[FF] THE OBSERVED 23:12 SHAPE: another supervisor 7s old,
    carrying a DIFFERENT token (a genuinely different start), is
    already running when this start checks. On the base the starter
    yields with exit 2 and no engine ever runs. After the fix the
    starter clears it out of the way and spawns: the started one
    always wins."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(4596, _wmi_ts(now - timedelta(seconds=7)),
                     _SUP_CMD + " --supervisor-token "
                     + _OTHER_TOKEN)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_token(mod, tmp_path, spawn, fake, _TOKEN,
                               max_attempts=1,
                               alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4596]
    assert 4596 not in fake.live
    assert os.getpid() not in fake.taskkills
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 4596
    assert takes[0]["terminated"] == [4596]
    assert _already_running_records(tmp_path) == []
    assert alerts and "4596" in alerts[0]
    assert "took over" in alerts[0].lower()
    log = _supervisor_log(tmp_path)
    assert "4596" in log
    assert "took over" in log.lower()


def test_same_token_row_is_self_never_blocks_or_dies(tmp_path):
    """[FF] A supervisor-shaped row carrying THIS start's token is
    THIS start (the execv handover), whatever its pid — even if it
    persists. It is never a kill candidate and never a reason to
    yield. On the base the round-8 confirmation treats a persisting
    same-token row as a genuine second supervisor and the start
    yields (exit 2). After the fix the start proceeds and the row
    is left alone."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(4596, _wmi_ts(now - timedelta(seconds=2)),
                     _SUP_CMD_TOK)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_token(mod, tmp_path, spawn, fake, _TOKEN,
                               max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == []
    assert 4596 in fake.live
    assert _already_running_records(tmp_path) == []
    assert _takeover_records(tmp_path) == []


def test_refusing_other_supervisor_does_not_block_start(tmp_path):
    """[FF] An other supervisor that REFUSES the taskkill (pid
    9999) is named LOUD (log + journal: still present) — but the
    spawn STILL happens, and its engine child is still cleared.
    Refusing to spawn would leave the owner with no engine at all;
    the engine-level sole-poller claim is the backstop for the
    survivor. On the base the refusal exits 2 with no spawn."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(minutes=10)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(9999, _wmi_ts(old), _SUP_CMD),
            _cim_row(1111, _wmi_ts(old), _ENGINE_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert 9999 in fake.taskkills  # the kill was attempted
    assert 9999 in fake.live  # and refused
    assert 1111 in fake.taskkills  # its engine child still cleared
    assert 1111 not in fake.live
    takes = _takeover_records(tmp_path)
    assert len(takes) == 1
    assert takes[0]["other_pid"] == 9999
    assert takes[0]["still_present"] == [9999]
    assert takes[0]["terminated"] == []
    log = _supervisor_log(tmp_path)
    assert "9999" in log
    assert "still present" in log


def test_two_starters_racing_converge_to_one_polling_engine(tmp_path):
    """[FF] Two starters racing at the same second: BOTH proceed
    and spawn — neither yields to the other (on the base the newer
    start yields with exit 2). Convergence to exactly ONE polling
    engine is the engine-level sole-poller claim's job, not the
    supervisor's: the older engine yields to the newer, the newer
    kills the older, one poller remains."""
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
    assert fake.taskkills == [5555]
    # Newer start (self 5s old, other 10s old = older): proceeds
    # too — on the base this yields (exit 2).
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
    # And the engine claim converges the two spawned engines to
    # exactly one poller.
    rows = [
        _cim_row(1111, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(2222, "20261203120030.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    older = claim_sole_poller(own_pid=1111, run=fake)
    assert older["yield_to"] == [2222]
    assert older["killed"] == []
    newer = claim_sole_poller(own_pid=2222, run=fake)
    assert newer["killed"] == [1111]
    assert newer["yield_to"] == []
    assert set(fake.live) == {2222}


def test_stale_other_supervisor_present_starter_clears_and_spawns(
        tmp_path):
    """GUARD: a stale supervisor (8h old) plus its engine child is
    cleared out of the way and the start spawns. Passes on the
    base (takeover already did this) and after the fix."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=8)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4596, _wmi_ts(old), _SUP_CMD),
            _cim_row(1111, _wmi_ts(old), _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4596, 1111]
    assert 4596 not in fake.live
    assert 1111 not in fake.live
    assert os.getpid() not in fake.taskkills


def test_no_other_supervisor_starter_spawns_unchanged(tmp_path):
    """GUARD: no other supervisor, no other engine — the start
    spawns unchanged, nothing killed. Passes on the base and
    after the fix."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == []
