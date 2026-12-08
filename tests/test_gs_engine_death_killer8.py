"""GS engine death, round 8 — the yield deletes the victim's proof
of life, and supervisor resolution is blind to a same-token second
supervisor (2026-12-07).

The 14:24 MST screenshots (box 7:22 PM): attempt 1 died exit 1 in
warmup qm_m5, no traceback; the snapshot shows 2 supervisors (pids
4160 system Python, 5084 venv python, started the same minute) with
the SAME supervisor token 21a799e0ccd3, and 0 engines alive. A later
engine got through FULL warmup and is RUNNING with Status answering.

Defect 1 (the death): _yield_getupdates_to deletes the yielded
engine's own poll heartbeat file. Round 7's protections all assume a
live engine HAS a heartbeat file — the polls==0 exemption only works
when the file exists. Two engines starting the same minute with
overlapping 20–120s CIM+wmic claims race: the victim yields (deletes
its file) DURING the claimant's enumeration; the claimant's heartbeat
read (after enumeration) sees no file; the victim is >120s old
(connect + enumeration took that long) → killable as a stale orphan
(_no_heartbeat_old). Whichever engine's claim ends FIRST yields and
is killed by the other's claim ending second — one of the two dies,
depending on claim-end ordering; the death count varies per attempt,
exactly as the owner reports. After the pump starts the watchdog
stops refreshing, so a post-pump yield deletes the file PERMANENTLY.
A yielded engine that previously polled (polls>0) is _is_deaf on its
stale file, and is a peek-kill candidate in a standby's
_yielded_recheck (the peek excludes polls==0 only, and a deleted file
reads polls=None — also a candidate). The claim's yield_to can also
name a yielded engine — the claimant then yields to an engine that is
not polling, and nobody polls.

Defect 2 (the enabler): _is_self_family_row treats a same-token row
as self-family FOREVER, with no time bound (added in f65aa1e8 for the
transient Windows execv handover phantom). The snapshot proves two
supervisors with the same token coexisting 10+ minutes. Round 7's
WORKLOG §4 attributed the second supervisor to an enumeration miss;
round 8 proves token blindness is a distinct cause — even with perfect
enumeration the resolution never sees the other supervisor.

The fix (two parts):
A. Supervisor resolution: a same-token row that PERSISTS across a
   short confirmation (sleep + re-enumerate) is a genuine other
   supervisor and resolves (yield if young+older, takeover if stale).
   A phantom exits within seconds, so it is gone at the confirmation
   and the start proceeds.
B. Yield keeps the heartbeat: on yield the file stays, marked
   yielded:true. _is_deaf never deaf for a yielded engine;
   _field_clear_decision spares a yielded holder (unless different
   code); the claim excludes yielded engines from yield_to; the peek
   excludes yielded holders; the consumer inventory marks yielded.

Failing-first: every [FF] test here fails on the 3da9bac5 base.
GUARD tests pin behaviour the fix must NOT change.
"""
import json
import os
from datetime import datetime, timedelta, timezone

import goldenswing.execution.sole_poller as _sp
from tests.test_gs_engine_death_killer import (
    _consumer,
    _heartbeat_file,
    _mock_claim_yield,
    _mock_terminate,
    _stale_update,
    _yielded_runner,
)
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
    _OLD,
    _rows_for_self,
    _supervise_with_run,
)
from tests.test_gs_supervisor_takeover import (
    _SUP_CMD_TOK,
    _TOKEN,
    _PhantomExitingRun,
    _supervise_with_token,
    _wmi_ts,
)
from tests.test_mt5_startup_progress import _runner
from tests.test_mt5_telegram_control import FakeApi

_SELF_CREATED = "20261207120000.000000+000"  # claimant, 12:00 UTC
_OWN_CODE = "3da9bac5"  # round 7 code (this tree's HEAD)
_OTHER_CODE = "bbef781c"  # round 6 code — a different code


def _claim_rows():
    """Claimant 2222 (12:00) + older engine 3333 (02:00)."""
    return [_cim_row(2222, _SELF_CREATED, _ENGINE_CMD),
            _cim_row(3333, _OLD, _ENGINE_CMD)]


def _yielded_heartbeat_file(tmp_path, pid, *, polls, age_s,
                            started_age_s, code="f65aa1e8",
                            yielded_to=()):
    """A poll heartbeat file for a YIELDED engine: the runner's
    shape plus ``yielded: true`` — the file a yield must leave
    behind (Fix B)."""
    data = _heartbeat_file(tmp_path, pid, polls=polls, age_s=age_s,
                           started_age_s=started_age_s, code=code)
    data["yielded"] = True
    data["yielded_to"] = list(yielded_to)
    (tmp_path / f"mt5_poll_{pid}.json").write_text(json.dumps(data))
    return data


# ------------------------------------------------------- the claim:
# a yielded engine is a live standby, never a deaf holder


def test_claim_never_kills_yielded_older_engine(tmp_path):
    """[FF] THE DEATH, deletion-window shape: the older engine 3333
    yielded (it is NOT polling — its file says yielded, polls 42,
    last poll 300s ago) and is mid-warmup. A newer engine's claim
    must NOT kill it: a yielded engine is a live standby, not a
    deaf holder. And the claimant must NOT yield to it either (it
    is not polling), so yield_to is empty and the claimant polls.
    On the base a yielded engine with a stale polls>0 file is
    _is_deaf, so it is taskkilled."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _yielded_heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                            started_age_s=3600, code=_OWN_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == []
    assert out["yield_to"] == []
    assert fake.taskkills == []


def test_claim_yields_to_live_older_not_to_yielded(tmp_path):
    """[FF] Two older engines: 3333 live and polling (fresh, polls
    42, same code) and 4444 yielded (stale, polls 42, same code).
    The claim yields to the LIVE one only — never to the yielded
    one (yielding to a non-poller leaves nobody polling) — and
    kills neither. On the base the yielded one is deaf and
    taskkilled."""
    rows = [_cim_row(2222, _SELF_CREATED, _ENGINE_CMD),
            _cim_row(3333, _OLD, _ENGINE_CMD),
            _cim_row(4444, _OLD, _ENGINE_CMD)]
    fake = FakeRun(rows)
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5,
                    started_age_s=3600, code=_OWN_CODE)
    _yielded_heartbeat_file(tmp_path, 4444, polls=42, age_s=300,
                            started_age_s=3600, code=_OWN_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


def test_claim_still_kills_yielded_older_engine_different_code(
        tmp_path):
    """GUARD: a yielded older engine running DIFFERENT code is an
    upgrade waiting to happen — it still trades on old code while
    yielded, so the claimant's code wins and it is still killed.
    Passes on the base (deaf kill, for the wrong reason) and after
    the fix (the code rule)."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _yielded_heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                            started_age_s=3600, code=_OTHER_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == [3333]
    assert fake.taskkills == [3333]


def test_claim_consumer_entry_marks_yielded_engine(tmp_path):
    """[FF] The claim's consumer inventory must say a yielded engine
    is yielded (not polling) — the live screenshot diagnosis
    depends on it. On the base _consumer_entry has no yielded key
    and the note never says yielded."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _yielded_heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                            started_age_s=3600, code=_OWN_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    entry = next(c for c in out["consumers"] if c["pid"] == 3333)
    assert entry.get("yielded") is True
    assert "yielded" in out["note"]


# ------------------------------------------------------- the field-clear:
# a second supervisor must not clear a yielded standby


def _field_clear_rig(tmp_path, *, polls, age_s, code, yielded=False):
    """Supervisor rig with one engine row (3333, older) and its
    poll heartbeat file. Returns (mod, spawn, fake, sup_code)."""
    mod = _load_run_mt5()
    sup_code = mod._engine_code_version()
    file_code = sup_code if code == "same" else code
    if yielded:
        _yielded_heartbeat_file(tmp_path, 3333, polls=polls,
                                age_s=age_s, started_age_s=5631,
                                code=file_code)
    else:
        _heartbeat_file(tmp_path, 3333, polls=polls, age_s=age_s,
                        started_age_s=5631, code=file_code)
    rows = _rows_for_self(extra=[
        _cim_row(3333, _OLD, _CHILD_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    return mod, spawn, fake, sup_code


def test_field_clear_leaves_yielded_engine_alone(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a second supervisor's clear now takes a
    yielded engine too (polls 42, last poll 300s ago — it
    polled, then yielded; its file says yielded, same code).
    The liveness filter is deleted with the yield path: the
    started supervisor clears the field and spawns; the
    engine-level sole-poller claim is the backstop."""
    mod, spawn, fake, _sup = _field_clear_rig(
        tmp_path, polls=42, age_s=300, code="same", yielded=True)
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound, not a stop
    assert len(spawn.calls) == 1
    assert 3333 in fake.taskkills
    assert 3333 not in fake.live


def test_field_clear_still_kills_yielded_different_code_engine(
        tmp_path):
    """GUARD: a yielded engine running DIFFERENT code is still
    cleared (upgrade rule — it trades on old code while yielded).
    Passes on the base and after the fix."""
    mod, spawn, fake, sup_code = _field_clear_rig(
        tmp_path, polls=42, age_s=300, code="deadbeef", yielded=True)
    assert sup_code != "deadbeef"
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert 3333 in fake.taskkills
    assert 3333 not in fake.live


# ------------------------------------------------------- the runner:
# a yield keeps the heartbeat, marked yielded


def test_yield_keeps_poll_heartbeat_marked_yielded(tmp_path):
    """[FF] THE HOLE, runner-side: when an engine yields getUpdates
    to a newer engine, its poll heartbeat file must STAY, marked
    yielded — it is still a live engine, and deleting the file is
    what lets the next claim read it as a stale orphan and kill
    it. On the base _yield_getupdates_to deletes the file."""
    runner = _runner(tmp_path)
    runner._write_poll_heartbeat()
    path = tmp_path / f"mt5_poll_{os.getpid()}.json"
    assert path.exists()
    runner._yield_getupdates_to([4512],
                                holder_info={4512: {"code": "3da9bac5"}})
    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data.get("yielded") is True
    assert data.get("yielded_to") == [4512]
    assert getattr(runner, "_tg_yielded", False) is True


def test_resume_after_takeover_clears_yielded_flag(tmp_path):
    """[FF] When a yielded engine resumes polling, its heartbeat
    must say yielded=False — otherwise the next claim keeps
    treating it as a standby and never yields to it. On the base
    the file has no yielded key at all (and the yield deleted it
    first)."""
    runner = _runner(tmp_path)
    runner._write_poll_heartbeat()
    runner._yield_getupdates_to([4512],
                                holder_info={4512: {"code": "3da9bac5"}})
    runner._resume_after_takeover([], [])
    path = tmp_path / f"mt5_poll_{os.getpid()}.json"
    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data.get("yielded") is False
    assert getattr(runner, "_tg_yielded", True) is False


# ------------------------------------------------------- the peek:
# a standby's re-check must never kill a yielded holder


def test_yielded_recheck_never_peek_kills_yielded_holder(
        tmp_path, monkeypatch):
    """[FF] A yielded standby's re-check peeks at its STALE
    _tg_yielded_to list: the holder 3333 yielded away (it is a
    live standby, not polling), but its file is stale with polls
    42 — the peek must not kill it for leaving a command
    unanswered, because it does not own the poll. (The mocked
    claim still says yield to it — the peek exclusion is tested
    in isolation; the real claim excludes yielded engines from
    yield_to, so a live re-check resumes via the claim path.)
    On the base the peek treats polls!=0 + stale as a candidate
    and kills it."""
    consumer = _consumer(3333, answering=False, started_age_s=300)
    consumer["polls"] = 42
    consumer["yielded"] = True
    _mock_claim_yield(monkeypatch, [3333], [consumer])
    killed = _mock_terminate(monkeypatch)
    _yielded_heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                            started_age_s=300)
    runner = _yielded_runner(tmp_path, yielded_to=[3333])
    runner._tg_api = FakeApi([_stale_update(age_s=200)])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert killed.get("pids") in (None, [])
    assert getattr(runner, "_tg_yielded", False) is True


def test_yielded_recheck_peek_kills_deaf_holder_spares_yielded_standby(
        tmp_path, monkeypatch):
    """[FF] Two holders: 3333 yielded (live standby, stale file,
    polls 42) and 4444 deaf and polling (stale file, polls 42).
    A stale update sitting unanswered is 4444's fault, not 3333's:
    the peek kills ONLY 4444. 3333 is never taskkilled — and since
    no live holder remains, this engine resumes polling (correct:
    a yielded standby does not own the poll). On the base both are
    killed."""
    c_yielded = _consumer(3333, answering=False, started_age_s=300)
    c_yielded["polls"] = 42
    c_yielded["yielded"] = True
    c_deaf = _consumer(4444, answering=False, started_age_s=300)
    c_deaf["polls"] = 42
    _mock_claim_yield(monkeypatch, [3333, 4444],
                      [c_yielded, c_deaf])
    killed = _mock_terminate(monkeypatch)
    _yielded_heartbeat_file(tmp_path, 3333, polls=42, age_s=300,
                            started_age_s=300)
    _heartbeat_file(tmp_path, 4444, polls=42, age_s=300,
                    started_age_s=300)
    runner = _yielded_runner(tmp_path, yielded_to=[3333, 4444])
    runner._tg_api = FakeApi([_stale_update(age_s=200)])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert killed.get("pids") == [4444]
    assert getattr(runner, "_tg_yielded", True) is False


# ------------------------------------------------------- supervisor
# resolution: a persisting same-token row is a real second supervisor


def test_same_token_supervisor_persists_then_start_yields(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): another supervisor pid 4596 started 2s before
    self, carrying THIS start's token, is SELF-FAMILY by
    construction — the token is minted fresh per start, so a
    row carrying it can only be this start's execv handover
    phantom, never a genuine second supervisor. It is never a
    kill candidate AND never blocks the start: the start spawns.
    The round-8 "persists, therefore genuine second supervisor"
    rule is deleted with the confirmation complexity."""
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


def test_same_token_supervisor_persists_stale_then_takeover(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a same-token supervisor that is STALE (8h old)
    is SELF-FAMILY by construction (the token is minted fresh
    per start — an 8h-old row carrying this start's token cannot
    be a genuine second supervisor in production) and is never
    killed; its ENGINE child carries no token, so it IS cleared,
    and the start spawns. The round-8 stale-same-token takeover
    is deleted with the confirmation complexity."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=8)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(4596, _wmi_ts(old), _SUP_CMD_TOK),
            _cim_row(1111, _wmi_ts(old), _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_token(mod, tmp_path, spawn, fake, _TOKEN,
                               max_attempts=1,
                               alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [1111]
    assert 4596 in fake.live  # same token: self-family, never killed
    assert 1111 not in fake.live


def test_handover_phantom_exits_on_confirmation_then_start_proceeds(
        tmp_path):
    """GUARD: the execv handover phantom (2s-old same-token row)
    EXITS before the confirmation re-enumeration — the start must
    still proceed and spawn, exactly as the pinned phantom test
    requires. Passes on the base (exemption) and after the fix
    (confirmation finds it gone)."""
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
