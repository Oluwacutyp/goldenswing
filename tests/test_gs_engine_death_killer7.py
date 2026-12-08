"""GS engine death, round 7 — the claim kills a LIVE older engine (2026-12-07).

The 15:28 UTC screenshot (round 6 live on the box, bbef781): the dead child
3536 has a poll heartbeat file — round 6's run-start write worked — but it
was written ONCE, 5631s (~94 min) ago, and NEVER refreshed. And a second
live engine, pid 4524 (run 7d12a7706b3a, phase startup), overwrote the shared
heartbeat file: a second spawner is live on the box.

Causal order (WORKLOG §1-4, proven from bbef781c):
- The refresh never ran: the ONLY refresher during startup is
  _refresh_startup_poll_heartbeat(), called only from _watchdog_loop() — and
  the watchdog thread starts only AFTER feed.connect() + executor.connect().
  3536 reached warm_start_all (the MN1 line), so the start line was reached;
  whether the thread actually started/ran is not provable from the
  screenshot (a start failure is debug-only silent). The poll file proves
  no refresh LANDED in 94 min.
- The killer is the startup claim's UNCONDITIONAL older-kill:
  killable = [older pollers], terminated with no _is_deaf check, no
  freshness check, no polls==0 exemption. The polls==0 exemption lives only
  in _is_deaf, consulted ONLY for NEWER pollers. 4524 (the newer engine)
  claimed and killed 3536 (the older, live, starting-up engine). The
  standby peek and claim-takeover both exempt polls==0, so neither killed
  it. A second supervisor's field-clear is the same second spawner by
  another path (_clear_stale_engines kills every live engine row not in its
  own family) — the fix must stop both.
- Even a WORKING refresh would not have saved 3536 from 4524's claim: the
  older-kill has no freshness check. The claim fix is the death fix; the
  watchdog fix is the proof-of-life fix.

The fix (three parts):
1. Claim: an older poller is killable only if deaf (_is_deaf) OR its
   heartbeat code differs from the claimant's own code (an upgrade — the
   new code wins) OR it never wrote a heartbeat and is past the 120s
   grace (stale orphan — round 1's no-file kill preserved). A live older
   poller with the same code (fresh heartbeat, polls==0, or too young)
   joins yield_to instead of being killed.
2. Field-clear: skip engine rows whose poll file shows polls==0 (starting
   up) or a fresh heartbeat with the same code; kill only deaf ones or
   different-code ones.
3. Watchdog: start the thread at run start (before feed.connect()), and
   print a loud WARNING when it fails to start.

Failing-first: every [FF] test here fails on the bbef781c base.
GUARD tests pin behaviour the fix must NOT change.
"""
from datetime import datetime, timedelta, timezone

import pytest

import goldenswing.execution.sole_poller as _sp
from tests.test_gs_engine_death_killer import _heartbeat_file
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
    _supervisor_log,
)
from tests.test_mt5_startup_progress import _runner

_SELF_CREATED = "20261207120000.000000+000"  # claimant, 12:00 UTC
_OWN_CODE = "bbef781c"  # the claimant's / supervisor's code (round 6)
_OTHER_CODE = "3ca02a31"  # a different code (round 5) — an upgrade


def _claim_rows():
    """Claimant 2222 (12:00) + older engine 3333 (02:00)."""
    return [_cim_row(2222, _SELF_CREATED, _ENGINE_CMD),
            _cim_row(3333, _OLD, _ENGINE_CMD)]


# ------------------------------------------------------- the claim:
# a live older engine is never killed


def test_claim_never_kills_starting_older_engine(tmp_path):
    """[FF] THE DEATH, exactly as screenshotted: the older engine 3333
    (pid 3536 live) has a poll file written ONCE at run start, 5631s ago,
    polls==0 — it never polled, it is still starting up. A newer engine's
    claim must NOT kill it: it joins yield_to instead. On the base the
    older-kill is unconditional, so 3333 is taskkilled."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _heartbeat_file(tmp_path, 3333, polls=0, age_s=5631,
                    started_age_s=5631, code=_OWN_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


def test_claim_yields_to_live_older_engine_same_code(tmp_path):
    """[FF] An older engine that PROVES it answers (fresh heartbeat, 5s
    ago, polls 42) with the SAME code is live, not a stale duplicate: the
    claim must yield to it, not kill it. On the base the older-kill is
    unconditional, so it is taskkilled."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5,
                    started_age_s=3600, code=_OWN_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


def test_claim_still_kills_deaf_older_engine(tmp_path):
    """GUARD: an older engine that POLLED (polls 42) and then went silent
    (no poll for 5631s) IS deaf and is still killed — the live-older rule
    must not neuter the takeover for a genuinely silent holder. Passes on
    the base (unconditional kill) and after the fix (deafness rule)."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5631,
                    started_age_s=10000, code=_OWN_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == [3333]
    assert fake.taskkills == [3333]


def test_claim_never_kills_young_engine_with_no_heartbeat(tmp_path):
    """[FF] An older engine with NO poll heartbeat file YET but only
    seconds old is still starting up — its run-start write has not
    landed — so the claim must yield to it, not kill it. On the base
    the older-kill is unconditional, so it is taskkilled. The twin
    case (no file, past the grace) stays killable: it is the stale
    orphan, pinned by round 1's test_claim_merges_wmic_when_cim_
    misses_stale_engine."""
    now = datetime.now(timezone.utc)
    _fmt = "%Y%m%d%H%M%S.%f+000"
    rows = [_cim_row(2222, now.strftime(_fmt), _ENGINE_CMD),
            _cim_row(3333, (now - timedelta(seconds=60)).strftime(_fmt),
                     _ENGINE_CMD)]
    fake = FakeRun(rows)
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


def test_claim_still_kills_live_older_engine_different_code(tmp_path):
    """GUARD: an older engine that proves it answers (fresh heartbeat)
    but runs DIFFERENT code is an upgrade waiting to happen: the
    claimant's code wins and the older engine is still killed. Passes
    on the base (unconditional kill, for the wrong reason) and after
    the fix (the code rule). The claimant's own code rides its own
    poll file (round 6 writes it at run start)."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 2222, polls=0, age_s=5,
                    started_age_s=60, code=_OWN_CODE)
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5,
                    started_age_s=3600, code=_OTHER_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path))
    assert out["killed"] == [3333]
    assert fake.taskkills == [3333]


def test_claim_own_code_parameter_kills_different_code_older(tmp_path):
    """[FF] The explicit own_code parameter: the claimant passes its own
    code (no own heartbeat file present), the older engine runs
    different code with a fresh heartbeat — killed by the code rule.
    On the base claim_sole_poller takes no own_code, so the call fails
    outright (the failure dict) and nothing is killed."""
    fake = FakeRun(_claim_rows())
    _heartbeat_file(tmp_path, 3333, polls=42, age_s=5,
                    started_age_s=3600, code=_OTHER_CODE)
    out = _sp.claim_sole_poller(own_pid=2222, run=fake,
                                heartbeat_dir=str(tmp_path),
                                own_code=_OWN_CODE)
    assert out["killed"] == [3333]
    assert fake.taskkills == [3333]


# ------------------------------------------------------- the watchdog:
# the refresh must exist before connect


def test_run_starts_watchdog_before_feed_connect(tmp_path):
    """[FF] The watchdog thread — the ONLY refresher of the poll
    heartbeat during startup — must already be running when
    feed.connect() executes: on the base it starts only AFTER connect
    returns, so an engine stuck in connect (or in warm start with a
    hung claim) never refreshes its file and goes stale. The feed
    here records the watchdog's state at connect time, then fails."""
    runner = _runner(tmp_path)
    seen = {}

    def fake_connect():
        thread = getattr(runner, "_tg_watchdog_thread", None)
        seen["watchdog_started"] = thread is not None
        seen["watchdog_alive"] = bool(
            thread is not None and thread.is_alive())
        return False, "boom"

    runner.feed.connect = fake_connect
    with pytest.raises(RuntimeError, match="feed connect failed"):
        runner.run(max_ticks=1)
    assert seen["watchdog_started"] is True
    assert seen["watchdog_alive"] is True


# ------------------------------------------------------- the field-clear:
# a second supervisor must not kill a live engine


def _field_clear_rig(tmp_path, *, polls, age_s, code):
    """Supervisor rig with one live engine row (3333, older) and its
    poll heartbeat file. Returns (mod, spawn, fake, sup_code)."""
    mod = _load_run_mt5()
    sup_code = mod._engine_code_version()
    file_code = sup_code if code == "same" else code
    _heartbeat_file(tmp_path, 3333, polls=polls, age_s=age_s,
                    started_age_s=5631, code=file_code)
    rows = _rows_for_self(extra=[
        _cim_row(3333, _OLD, _CHILD_CMD),
    ])
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    return mod, spawn, fake, sup_code


def test_field_clear_leaves_starting_engine_alone(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a second supervisor's clear now takes EVERY
    other engine, including one still starting up (polls==0,
    5631s since its one run-start write — pid 3536's exact
    shape). The liveness filter is deleted with the yield path:
    sparing a live engine would leave the old engine holding
    the poll while the started supervisor's child yields at the
    claim forever. The started supervisor clears the field and
    spawns; the engine-level sole-poller claim is the backstop."""
    mod, spawn, fake, _sup = _field_clear_rig(
        tmp_path, polls=0, age_s=5631, code="same")
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1  # max_attempts bound, not a stop
    assert len(spawn.calls) == 1
    assert 3333 in fake.taskkills
    assert 3333 not in fake.live
    log = _supervisor_log(tmp_path)
    assert "3333" in log


def test_field_clear_leaves_live_same_code_engine_alone(tmp_path):
    """UPDATED (owner directive 2026-12-07 — the started one
    always wins): a second supervisor's clear now takes a live
    engine that proves it answers (fresh heartbeat, 5s ago,
    polls 42) with the SAME code — pid 4524's shape. The
    liveness filter is deleted with the yield path (see
    test_field_clear_leaves_starting_engine_alone)."""
    mod, spawn, fake, _sup = _field_clear_rig(
        tmp_path, polls=42, age_s=5, code="same")
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert 3333 in fake.taskkills
    assert 3333 not in fake.live


def test_field_clear_still_kills_deaf_engine(tmp_path):
    """GUARD: a stale engine that POLLED (polls 42) and then went
    silent (no poll for 5631s) IS deaf and is still cleared — the
    live-engine rule must not leave a dead holder standing. Passes
    on the base and after the fix."""
    mod, spawn, fake, _sup = _field_clear_rig(
        tmp_path, polls=42, age_s=5631, code="same")
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert 3333 in fake.taskkills
    assert 3333 not in fake.live


def test_field_clear_still_kills_live_different_code_engine(tmp_path):
    """GUARD: a live engine (fresh heartbeat, polls 42) running
    DIFFERENT code is an upgrade waiting to happen: the field-clear
    still kills it. Passes on the base (kills everything) and after
    the fix (the code rule)."""
    mod, spawn, fake, sup_code = _field_clear_rig(
        tmp_path, polls=42, age_s=5, code="deadbeef")
    assert sup_code != "deadbeef"
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert 3333 in fake.taskkills
    assert 3333 not in fake.live
