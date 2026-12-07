"""GS engine death — THE DEATH ITSELF (2026-12-06).

Owner 2026-12-06 03:17 MST: "The death is what you should be
fixing." The owner pulled f65aa1e8 (supervisor takeover fix),
restarted, and the engine STILL died at warmup qm_d1 — attempt 1,
exit 1, phase startup, no traceback, ~48-60s in. The takeover
cleared the way in; it did not kill what's killing the engine.

The killer (WORKLOG.md, traced fresh from f65aa1e8): the STALE
engine (old supervisor 3624's child) taskkills each new attempt
in turn, through four proven shapes —
- Path A (PRIME): the yielded-standby stale-update peek is
  heartbeat-blind — a yielded stale engine's frozen-offset peek
  reads a >120s-old unconfirmed update (the new engine's normal
  claim/drain window) as "holder is deaf" and taskkills the new
  engine, whose fresh heartbeat never gets consulted.
- Path B: the deaf takeover judges by PROCESS age — the 120s
  grace is exhausted by warmup (minutes) before the engine ever
  polls, so a new engine whose heartbeat went stale during a slow
  startup claim is deaf-judgeable. polls==0 (never polled) is the
  honest discriminator.
- Path C: the supervisor field-clear runs from a STALE
  (pre-takeover) table, so an engine missed by the first
  enumeration — or respawned while the takeover ran — survives
  the whole startup and its startup claim kills the new engine
  as an "older poller". (A re-check re-clear was tried and
  REMOVED: it broke the pinned snapshot test
  test_death_snapshot_names_engine_alive_at_death, and the window
  it covers is already defused — an engine alive at the re-check
  started before the new engine, so its startup claim already
  ran; its only remaining kill paths are A/B, defused by F1/F2,
  and the new engine's own claim kills it as an older poller.
  The true post-loop respawn is stopped only by the takeover
  killing 3624, and named by the enriched snapshot.)
- Path D: sole_poller's enumeration trusts a returncode-0 CIM
  table and never consults wmic (the supervisor's copy merges
  both since the 19:39 UTC incident), so a partial CIM table
  blinds the new engine's own claim to the stale engine.

Failing-first: every [FF] test here fails on the f65aa1e8 base.
GUARD tests pin behaviour the fix must NOT change (they pass on
the base too).
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import goldenswing.execution.sole_poller as _sp
from tests.test_gs_oanda_dup import _heartbeat, _wmi_ts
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
    _DynamicRun,
    _supervise_with_run,
)
from tests.test_gs_supervisor_takeover import _CimWmicRun
from tests.test_mt5_telegram_control import (
    FakeApi,
    FakeSender,
    _runner,
)

GROUP = "-1004381594376"
OWNER_INT = 5478650254
_SELF_CREATED = "20261206030000.000000+000"  # 03:00 UTC — self's age
_OLD = "20261206020000.000000+000"  # 02:00 UTC — older than self


def _heartbeat_file(tmp_path, pid, *, polls, age_s, started_age_s,
                    code="f65aa1e8"):
    """A poll heartbeat file for ``pid`` (same shape as the
    runner's mt5_poll_<pid>.json), with an explicit polls count."""
    now = datetime.now(timezone.utc)
    data = {"pid": pid, "code": code,
            "started_at": datetime.fromtimestamp(
                now.timestamp() - started_age_s,
                tz=timezone.utc).isoformat(),
            "last_poll_at": datetime.fromtimestamp(
                now.timestamp() - age_s,
                tz=timezone.utc).isoformat(),
            "polls": polls}
    (tmp_path / f"mt5_poll_{pid}.json").write_text(json.dumps(data))
    return data


def _stale_update(age_s=300):
    return {"update_id": 7,
            "message": {"message_id": 1,
                        "date": int(time.time()) - age_s,
                        "chat": {"id": int(GROUP)},
                        "from": {"id": OWNER_INT},
                        "text": "/status"}}


def _yielded_runner(tmp_path, *, yielded_to):
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_yielded = True
    runner._tg_yielded_to = list(yielded_to)
    runner._tg_yielded_since = time.monotonic() - 200
    runner._tg_yielded_recheck_ts = 0.0
    return runner


def _consumer(pid, *, answering, started_age_s):
    """One claim-outcome consumer entry for a holder: ``answering``
    is the claim's fresh-heartbeat verdict, ``started`` the
    holder's start time (heartbeat started_at, else CreationDate).
    Mirrors sole_poller's _consumer_entry shape."""
    return {"pid": pid, "kind": "engine", "script": "run_mt5.py",
            "created": None,
            "started": (datetime.now(timezone.utc)
                        - timedelta(seconds=started_age_s)),
            "code": "f65aa1e8", "last_poll_at": None,
            "answering": answering, "polling": True,
            "relation": "newer"}


def _mock_claim_yield(monkeypatch, pids, consumers=None):
    monkeypatch.setattr(
        _sp, "claim_sole_poller",
        lambda *a, **k: {"killed": [], "still_present": [],
                         "checked": 1, "takeover": [],
                         "takeover_failed": [], "yield_to": list(pids),
                         "consumers": list(consumers or []),
                         "note": "sole-poller check: newer duplicate "
                                 "engine process(es) already polling"})


def _mock_terminate(monkeypatch):
    killed = {}

    def _terminate(pids, run=None):
        killed["pids"] = list(pids)
        return (list(pids), [])

    monkeypatch.setattr(_sp, "terminate_processes", _terminate)
    return killed


# ------------------------------------------------------- path D: the claim
# must see the stale engine (CIM + wmic merged)


def test_claim_merges_wmic_when_cim_misses_stale_engine():
    """[FF] THE LIVE 19:39 UTC SHAPE, claim-side: CIM shows only
    this engine but MISSES the older stale engine; wmic sees it.
    The claim must kill the stale engine — the enumeration is the
    union of both sources (as the supervisor's is since the 19:39
    fix). On the base the claim trusts the returncode-0 CIM table
    and never consults wmic, so it reports "only engine process"
    and kills nothing."""
    cim = [_cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD)]
    wmic = cim + [_cim_row(1111, "20261203110000.000000+000",
                           _ENGINE_CMD)]
    run = _CimWmicRun(cim, wmic)
    out = _sp.claim_sole_poller(own_pid=2222, run=run)
    assert out["killed"] == [1111]
    assert run.taskkills == [1111]
    assert set(run.cim_live) == {2222}


# ------------------------------------------------------- path B: never-polled
# is never deaf


def test_deaf_takeover_never_kills_never_polled_dateless_engine(
        tmp_path):
    """[FF] A newer poller that has NEVER polled (heartbeat polls
    == 0, last poll stale — its startup claim is still running)
    is NOT deaf, even dateless and even once the standby's grace
    has elapsed: it holds no poll yet, so it cannot be "holding
    the poll but never answering". On the base _is_deaf judges it
    by process age (None) + grace_elapsed and takes it over."""
    rows = [_cim_row(2222, "20261206120000.000000+000", _ENGINE_CMD),
            _cim_row(3333, None, _ENGINE_CMD)]
    fake = FakeRun(rows)
    _heartbeat_file(tmp_path, 3333, polls=0, age_s=300,
                    started_age_s=300)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path),
                                grace_elapsed=True)
    assert out["takeover"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


def test_deaf_takeover_never_kills_never_polled_dated_engine(
        tmp_path):
    """[FF] Same shape, DATED newer poller: its process age (300s)
    already exceeds the 120s grace — the grace is exhausted by
    warmup before the engine ever polls, so process age must not
    decide deafness for a never-polled engine either. On the base
    it is taken over."""
    now = datetime.now(timezone.utc)
    rows = [_cim_row(2222, "20261206120000.000000+000", _ENGINE_CMD),
            _cim_row(3333,
                     _wmi_ts((now - timedelta(seconds=300)).timestamp()),
                     _ENGINE_CMD)]
    fake = FakeRun(rows)
    _heartbeat_file(tmp_path, 3333, polls=0, age_s=300,
                    started_age_s=300)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path),
                                grace_elapsed=True)
    assert out["takeover"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


def test_deaf_takeover_still_kills_silent_polled_engine(tmp_path):
    """GUARD: a newer poller that POLLED (polls 42) and then went
    silent (no poll for 300s, started hours ago) IS deaf and is
    still taken over — the polls==0 rule must not neuter the
    takeover for a genuinely silent holder. Passes on the base."""
    now = datetime.now(timezone.utc)
    rows = [_cim_row(2222, "20261206120000.000000+000", _ENGINE_CMD),
            _cim_row(3333,
                     _wmi_ts((now - timedelta(hours=1)).timestamp()),
                     _ENGINE_CMD)]
    fake = FakeRun(rows)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                    started_age_s=3600)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path),
                                grace_elapsed=True)
    assert out["takeover"] == [3333]
    assert fake.taskkills == [3333]


# ------------------------------------------------------- path A: the peek
# must not kill a holder that proves it answers


def test_yielded_recheck_never_peek_kills_fresh_heartbeat_holder(
        tmp_path, monkeypatch):
    """[FF] THE DEATH: a yielded standby's peek finds a >120s-old
    unconfirmed update (the new holder's normal claim/drain
    window — it has not polled yet, or its first poll has not
    confirmed the backlog) and taskkills the holder — but the
    holder has a FRESH poll heartbeat: it proves it answers, and
    the peek is not evidence against it. The standby must stay
    yielded. On the base the peek never looks at the heartbeat
    and kills the new engine at ~48-60s, every time. (Differs
    from the pinned oanda_dup stale-update test only by the
    holder's fresh heartbeat file.)"""
    _mock_claim_yield(
        monkeypatch, [3333],
        [_consumer(3333, answering=True, started_age_s=3600)])
    killed = _mock_terminate(monkeypatch)
    _heartbeat(tmp_path, 3333, age_s=5, started_age_s=3600)
    runner = _yielded_runner(tmp_path, yielded_to=[3333])
    runner._tg_api = FakeApi([_stale_update(age_s=300)])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert killed.get("pids") in (None, [])
    assert getattr(runner, "_tg_yielded", False) is True


def test_yielded_recheck_peek_ignores_updates_before_holder_started(
        tmp_path, monkeypatch):
    """[FF] A stale update that PREDATES the holder cannot be
    evidence the holder ignores it: the holder drains
    pre-ownership backlog on its first poll. The peek counts only
    updates that arrived after the holder started. On the base
    the peek counts every update since the frozen offset and
    kills."""
    _mock_claim_yield(
        monkeypatch, [3333],
        [_consumer(3333, answering=False, started_age_s=300)])
    killed = _mock_terminate(monkeypatch)
    # Holder started 300s ago; its heartbeat is stale (it has not
    # polled in 300s — a real candidate) — but the stale update is
    # 400s old, i.e. it predates the holder.
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                    started_age_s=300)
    runner = _yielded_runner(tmp_path, yielded_to=[3333])
    runner._tg_api = FakeApi([_stale_update(age_s=400)])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert killed.get("pids") in (None, [])
    assert getattr(runner, "_tg_yielded", False) is True


def test_yielded_recheck_peek_still_kills_deaf_holder_on_live_update(
        tmp_path, monkeypatch):
    """GUARD: the peek still works when the evidence is real — a
    holder with a STALE heartbeat, started 300s ago, leaves an
    update that arrived 200s ago (after it started) unanswered
    for >120s: it is terminated. Passes on the base."""
    _mock_claim_yield(
        monkeypatch, [3333],
        [_consumer(3333, answering=False, started_age_s=300)])
    killed = _mock_terminate(monkeypatch)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                    started_age_s=300)
    runner = _yielded_runner(tmp_path, yielded_to=[3333])
    runner._tg_api = FakeApi([_stale_update(age_s=200)])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert killed.get("pids") == [3333]
    assert getattr(runner, "_tg_yielded", True) is False


def test_yielded_recheck_peek_kill_spares_fresh_holder_keeps_yield(
        tmp_path, monkeypatch):
    """[FF] Two holders: one proves it answers (fresh heartbeat),
    one is deaf (no heartbeat at all). The peek-kill terminates
    ONLY the deaf one, and the standby STAYS yielded to the fresh
    one instead of resuming into a poll race alongside it. On the
    base both are terminated and the engine resumes."""
    _mock_claim_yield(
        monkeypatch, [3333, 4444],
        [_consumer(3333, answering=True, started_age_s=3600),
         _consumer(4444, answering=False, started_age_s=3600)])
    killed = _mock_terminate(monkeypatch)
    _heartbeat(tmp_path, 3333, age_s=5, started_age_s=3600)
    runner = _yielded_runner(tmp_path, yielded_to=[3333, 4444])
    runner._tg_api = FakeApi([_stale_update(age_s=300)])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert killed.get("pids") == [4444]
    assert getattr(runner, "_tg_yielded", False) is True
    assert getattr(runner, "_tg_yielded_to", []) == [3333]


# ------------------------------------------------------- path C: the
# supervisor field-clear must use a fresh table and re-clear


def test_field_clear_uses_fresh_table_after_takeover(tmp_path):
    """[FF] The stale ENGINE is absent from the FIRST enumeration
    but present in the table after the stale supervisor is taken
    over. The field-clear must run from a FRESH enumeration (not
    the pre-takeover snapshot), or the engine survives the whole
    startup and its startup claim kills the new engine as an
    "older poller". On the base the clear uses the first table
    (no engine in it) and 1111 is never killed."""
    mod = _load_run_mt5()
    first = [_cim_row(os.getpid(), _SELF_CREATED, _SUP_CMD),
             _cim_row(3624, _OLD, _SUP_CMD)]
    later = [_cim_row(os.getpid(), _SELF_CREATED, _SUP_CMD),
             _cim_row(1111, _OLD, _CHILD_CMD)]
    run = _DynamicRun(first, later, switch_after=2)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert 3624 in run.taskkills
    assert 1111 in run.taskkills


# ------------------------------------------------------- step 3: the next
# death names its killer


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


def _journal_records(tmp_path, rtype):
    path = tmp_path / "mt5_journal.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("type") == rtype:
            out.append(rec)
    return out


def test_death_snapshot_names_poll_holder_and_child_heartbeat(
        tmp_path):
    """[FF] On a child death the supervisor snapshot must name WHO
    HOLDS THE POLL (poll heartbeat files: pid, code, last poll,
    polls), the dead child's last process heartbeat (phase) and
    the dead child's own poll heartbeat — in the supervisor log
    AND the supervisor_death_snapshot journal record. Exit 1 with
    no traceback must never again be the whole story. On the base
    the snapshot records only the process table."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5,
                    started_age_s=3600, code="135ffec2")
    _heartbeat_file(tmp_path, 7777, polls=3, age_s=10,
                    started_age_s=60, code="f65aa1e8")
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps({
        "pid": 7777, "run_id": "abc123", "code": "f65aa1e8",
        "started_at": (now - timedelta(seconds=60)).isoformat(),
        "last_beat_at": time.time(),
        "last_beat_iso": now.isoformat(),
        "phase": "warmup:qm_d1"}), encoding="utf-8")
    rows = [_cim_row(os.getpid(), _SELF_CREATED, _SUP_CMD)]
    run = FakeRun(rows)
    spawn = _FakeSpawn([1], proc_cls=_FakeProcWithPid)
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    log = (tmp_path / "mt5_SUPERVISOR.log").read_text(
        encoding="utf-8")
    assert "3333" in log
    assert "poll" in log.lower()
    snaps = _journal_records(tmp_path, "supervisor_death_snapshot")
    assert len(snaps) == 1
    snap = snaps[0]
    assert snap["attempt"] == 1
    assert "exit 1" in str(snap.get("death") or "")
    holders = snap.get("poll_holders") or []
    assert any(h.get("pid") == 3333 for h in holders)
    assert any(h.get("pid") == 7777 for h in holders)
    child_hb = snap.get("child_heartbeat") or {}
    assert child_hb.get("phase") == "warmup:qm_d1"
    child_poll = snap.get("child_poll_heartbeat") or {}
    assert child_poll.get("pid") == 7777
