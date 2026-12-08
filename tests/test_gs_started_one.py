"""GoldenSwing STARTED ONE runs (2026-12-07): the simple shape.

Owner directive (2026-12-07 16:24 MST, re-asserted 21:15 MST): "a
single engine should always run and it's the one started".

The ce8936f5 single-engine ship failed live (19:17 MST): two
supervisors sharing one token (b907c0ec063e) each spawned an
engine, neither wrote its proof-of-life file, and after two
minutes each judged the other dead and they killed each other —
at trend_momentum, exit 1, no traceback. The killer was the
ship's own machinery: the token exemption (a same-token row is
"self family", never killed), the sole-poller claim (an engine
yields, then its standby re-check taskkills the other engine),
the poll-heartbeat files (the absence of a file is read as
death).

The fix is the SIMPLE shape, not more machinery:
1. No execv handover, no flags, no token: plain
   ``python scripts/run_mt5.py`` runs the supervisor loop in the
   same process. The started supervisor IS the process the owner
   started.
2. The supervisor kills EVERY other run_mt5.py process once at
   start, own pid only exempt — supervisors and engines alike,
   any age, any token string in the cmdline. A row carrying a
   token is just another row now.
3. The engine never yields, claims, re-checks, or kills: the
   sole-poller claim, yield, re-check, peek-kill, and poll-
   heartbeat machinery is deleted from the engine path. The
   supervisor's clear is the only duplicate mechanism.
4. The restart loop + death snapshot stay (process table + child
   process heartbeat).

Failing-first: every test marked [FF] fails on the ce8936f5 base.
Tests marked GUARD pin behaviour the base already has and pass
on both sides. Ground moved here from the deleted
test_gs_single_engine.py and test_gs_supervisor_takeover.py —
the takeover / yield / token concepts those files pinned are
gone; what survives is the started-one behaviour, re-pinned
against the single supervisor_startup_clear record.
"""
import os
from datetime import datetime, timedelta, timezone

from tests.test_gs_race_selfheal import (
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
    _clear_records,
    _journal_records,
    _supervise_with_run,
    _supervisor_log,
    _wmi_ts,
)

# The 02:12 UTC token from the live failure (2026-12-07 19:17
# MST): two supervisors, pids 516 and 5900, SAME token
# b907c0ec063e. On the ce8936f5 base a row carrying this token is
# "self family" and is never killed — that exemption is the hole
# this lane deletes.
_TOKEN_0212 = "b907c0ec063e"
_SUP_CMD_TOK = _SUP_CMD + " --supervisor-token " + _TOKEN_0212


def _supervise_with_token_argv(mod, tmp_path, spawn, run, token,
                               **kw):
    """_supervise as an old supervisor fate would call it: argv
    carries --supervisor-token <token>. After the fix the token
    is inert text — the clear must treat the row like any other.
    On the base the token is this start's identity, so the
    same-token row survives: the failing-first shape."""
    return mod._supervise(
        ["--supervisor-token", token],
        spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, proc_run=run, **kw)


# ------------------------------------------------------- plain start


def test_plain_start_runs_supervise_in_process(monkeypatch):
    """[FF] The plain command the owner runs (``python
    scripts/run_mt5.py``) runs the supervisor loop IN THE SAME
    PROCESS: main() calls _supervise with the engine args — no
    execv, no second pid, no handover. On the base main()
    re-execs itself with --mt5-supervisor and _supervise is
    never called in this process."""
    mod = _load_run_mt5()
    seen = {}

    def _fake_supervise(argv, **kw):
        seen["argv"] = list(argv)
        return 0

    def _no_execv(path, argv):
        raise AssertionError(
            "execv ran — the plain start must supervise "
            "in-process, not re-exec")

    def _no_engine(*a, **k):
        raise AssertionError("engine ran — the plain start must "
                             "run the supervise loop")

    monkeypatch.setattr(mod, "_supervise", _fake_supervise)
    monkeypatch.setattr(os, "execv", _no_execv)
    monkeypatch.setattr(mod, "isolated_pair", _no_engine,
                        raising=False)
    assert mod.main(["--journal", "/tmp/x/mt5_journal.jsonl",
                     "--symbol", "XAUUSD"]) == 0
    assert seen["argv"] == ["--journal", "/tmp/x/mt5_journal.jsonl",
                            "--symbol", "XAUUSD"]


def test_no_execv_or_token_machinery_exists():
    """[FF] The handover machinery is GONE from run_mt5.py: no
    execv argv builder, no supervisor flag, no supervisor token
    flag, no token extraction, no self-family predicate. On the
    base every one of these attributes exists."""
    mod = _load_run_mt5()
    for name in ("_supervisor_execv_argv",
                 "SUPERVISOR_FLAG",
                 "SUPERVISOR_TOKEN_FLAG",
                 "_supervisor_token_of",
                 "_is_self_family_row",
                 "_extract_supervisor_token",
                 "_find_other_supervisor",
                 "_find_other_supervisors",
                 "_clear_one_supervisor",
                 "_startup_field_check",
                 "_clear_other_processes",
                 "_clear_limit_loud"):
        assert not hasattr(mod, name), f"{name} still exists"


def test_spawn_argv_carries_engine_child_only(tmp_path):
    """GUARD: the engine child is spawned with --engine-child
    only — never --mt5-supervisor, never --supervisor-token.
    (Passes on the base too: the base strips the flag in main()
    and the token in _supervise. The pin is that the deletion
    must not leak either into the child.)"""
    mod = _load_run_mt5()
    rows = [_cim_row(os.getpid(), _wmi_ts(datetime.now(timezone.utc)),
                     _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, fake, max_attempts=1)
    assert len(spawn.calls) == 1
    child_argv = spawn.calls[0][0]
    assert "--engine-child" in child_argv
    assert "--mt5-supervisor" not in child_argv
    assert "--supervisor-token" not in child_argv


def test_legacy_supervisor_flags_stripped_from_child_argv(
        tmp_path, monkeypatch):
    """[FF] An old autostart line re-running the deleted shape
    (``--mt5-supervisor --supervisor-token <hex>`` + engine
    args) still starts: main() routes it to the supervisor loop
    WITHOUT stripping anything (the flag is not a fate anymore),
    and _supervise strips the legacy flags (token value
    included) so they never reach the engine child's argparse.
    On the base main() strips the flag itself, so the routing
    half fails there; the child-argv half passes on the base too
    (it strips the token in _supervise, the flag in main) and is
    the guard that the end state stays clean."""
    mod = _load_run_mt5()
    seen = {}
    real_supervise = mod._supervise

    def _fake_supervise(argv, **kw):
        seen["argv"] = list(argv)
        return 0

    monkeypatch.setattr(mod, "_supervise", _fake_supervise)
    # Routing only here: main() hands the argv to _supervise
    # (the strip happens INSIDE _supervise, pinned below).
    assert mod.main(["--mt5-supervisor", "--supervisor-token",
                     "a1b2c3d4e5f6", "--journal",
                     "/tmp/x/mt5_journal.jsonl"]) == 0
    assert seen["argv"] == ["--mt5-supervisor", "--supervisor-token",
                            "a1b2c3d4e5f6", "--journal",
                            "/tmp/x/mt5_journal.jsonl"]
    # And through the real _supervise: the child argv is clean.
    # (The monkeypatched fake above never spawns, so the real
    # loop is called directly — saved before the patch.)
    rows = [_cim_row(os.getpid(), _wmi_ts(datetime.now(timezone.utc)),
                     _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    real_supervise(
        ["--mt5-supervisor", "--supervisor-token", "a1b2c3d4e5f6",
         "--journal", "/tmp/x/mt5_journal.jsonl"],
        spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, proc_run=fake, max_attempts=1)
    child_argv = spawn.calls[0][0]
    assert "--engine-child" in child_argv
    assert "--mt5-supervisor" not in child_argv
    assert "--supervisor-token" not in child_argv
    assert "a1b2c3d4e5f6" not in child_argv


# ------------------------------------------------------- the clear


def test_same_token_row_is_killed_like_any_other(tmp_path):
    """[FF] THE LIVE 02:12 SHAPE: a second supervisor row
    carrying THIS start's token (b907c0ec063e — the token the
    19:17 MST failure's two supervisors shared) is killed like
    any other row. There is no token family anymore: the token
    string in a cmdline is inert text, and the only exemption
    is own pid. On the base the same-token row is self-family
    and survives, so the start spawns a competing engine next
    to it."""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(5900, _wmi_ts(now), _SUP_CMD_TOK),
            _cim_row(5816, _wmi_ts(now), _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_token_argv(mod, tmp_path, spawn, fake,
                                    _TOKEN_0212, max_attempts=1)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [5900, 5816]
    assert 5900 not in fake.live
    assert 5816 not in fake.live
    assert os.getpid() not in fake.taskkills
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [5900, 5816]


def test_stale_supervisor_and_its_engine_are_cleared(tmp_path):
    """[FF] THE REPORTED SHAPE: another supervisor from a
    previous session (10 minutes old) plus its engine child.
    The new supervisor clears BOTH (supervisor first, so it
    cannot respawn), journals ONE clear record, alerts LOUD,
    and spawns — it does not exit, yield, or leave a competing
    engine. (Was test_takeover_stale_supervisor_and_its_engine:
    the takeover + field-clear records go with the deleted
    machinery — one supervisor_startup_clear record now.)"""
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
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444, 1111]
    assert recs[0]["still_present"] == []
    assert len(alerts) == 1
    assert "4444" in alerts[0]
    assert "clear" in alerts[0].lower()
    log = _supervisor_log(tmp_path)
    assert "clear" in log.lower()
    assert "4444" in log


def test_refusing_supervisor_is_loud_but_does_not_block_start(
        tmp_path):
    """[FF] A stale supervisor that REFUSES the taskkill (pid
    9999) is named LOUD (log + journal: still present, + one
    alert) — but the spawn STILL happens, and its engine child
    is still cleared. Refusing to spawn would leave the owner
    with no engine at all. (Was
    test_takeover_refused_exits_without_spawning: the takeover
    record goes with the machinery — the clear record carries
    the refusal now. The kill is re-attempted on later sweeps,
    so the exact taskkill list is not pinned — membership is.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(minutes=10)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(9999, _wmi_ts(old), _SUP_CMD),
            _cim_row(1111, _wmi_ts(old), _CHILD_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert 9999 in fake.taskkills  # the kill was attempted
    assert 9999 in fake.live  # and refused
    assert 1111 in fake.taskkills  # its engine child still cleared
    assert 1111 not in fake.live
    recs = _clear_records(tmp_path)
    assert recs
    terminated = sorted({p for r in recs for p in r["terminated"]})
    assert terminated == [1111]
    assert recs[-1]["still_present"] == [9999]
    assert alerts and "9999" in alerts[0]
    assert "still present" in alerts[0].lower()
    log = _supervisor_log(tmp_path)
    assert "9999" in log
    assert "still present" in log


def test_clear_never_kills_self_or_non_run_mt5(tmp_path):
    """[FF] The clear kills ONLY the stale supervisor and
    run_mt5.py engines: never self, never a non-run_mt5.py
    python process sitting next to it. (Was
    test_takeover_never_kills_self_or_non_run_mt5 — same
    property, one clear record now.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(minutes=10)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4444, _wmi_ts(old), _SUP_CMD),
            _cim_row(1111, _wmi_ts(old), _CHILD_CMD),
            _cim_row(2222, _wmi_ts(old),
                     "python.exe C:\\tools\\helper.py")]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert fake.taskkills == [4444, 1111]
    assert 2222 in fake.live
    assert os.getpid() not in fake.taskkills
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444, 1111]


def test_clear_ignores_age_young_and_old(tmp_path):
    """[FF] Age decides NOTHING: a 59s-old other, a 61s-old
    other, and a 50s-old other (a genuine simultaneous start)
    are ALL cleared and the start spawns. The 60s line is gone
    with the yield path. (Was test_takeover_age_boundary +
    test_young_other_supervisor_yields_no_kill: one clear
    record per start now, no supervisor_already_running record
    ever.)"""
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
    # 50s old, simultaneous start -> cleared, spawn.
    rows = [_cim_row(os.getpid(),
                     _wmi_ts(now - timedelta(seconds=45)), _SUP_CMD),
            _cim_row(5555,
                     _wmi_ts(now - timedelta(seconds=50)), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [5555]
    assert len(_clear_records(tmp_path)) == 3
    assert [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_already_running"] == []


def test_two_starts_both_clear_the_other_and_spawn(tmp_path):
    """[FF] Two supervisors starting seconds apart BOTH clear
    the other and spawn — neither yields. (Was
    test_simultaneous_starts_converge_to_one_engine: the
    engine-claim convergence half is DELETED with the claim —
    there is no second mechanism anymore. The known edge,
    named not hidden: two starts in the SAME instant could
    clear each other and leave nothing running; starting again
    recovers. No machinery is built for it.)"""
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
    assert len(_clear_records(tmp_path)) == 2


def test_dateless_other_is_cleared(tmp_path):
    """[FF] A dateless other supervisor (no CreationDate — the
    live box has produced dateless rows) is CLEARED like any
    other: an unprovable age is no veto and no yield. (Was
    test_takeover_dateless_other_yields: the takeover record's
    other_age_seconds goes with the machinery — the clear
    record just names the kill.)"""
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
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444]
    assert [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_already_running"] == []


def test_second_sweep_catches_late_stale_supervisor(tmp_path):
    """[FF] THE CASCADE SHAPE: the first enumeration MISSES the
    stale supervisor (a partial table), so the startup pass
    finds nothing — but the clear's verify re-enumeration sees
    it (hours old) and clears it before the spawn. The
    double-start deadlock cannot hide in the check-then-spawn
    window. (Was
    test_takeover_second_check_catches_late_stale_supervisor:
    the sweep does the catching now.)"""
    from tests.test_gs_supervisor_field_clear import _DynamicRun

    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=9)
    first = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD)]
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
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444]


def test_partial_table_missing_stale_supervisor_still_converges(
        tmp_path):
    """[FF] THE LIVE 19:39 UTC SHAPE: CIM shows self + a 2s-old
    supervisor row but MISSES the 8h-old stale supervisor (and
    its engine); wmic sees all four. The start must still
    converge: every other row is cleared and the engine spawns
    — the 2s-old row is cleared too (there is no handover
    phantom anymore: without execv, a second supervisor row is
    a second start, not this start). (Was
    test_partial_table_missing_stale_supervisor_still_converges:
    the phantom exemption goes with the token.)"""
    from tests.test_gs_supervisor_field_clear import _CimWmicRun

    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=8)
    cim = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
           _cim_row(4596, _wmi_ts(now - timedelta(seconds=2)),
                    _SUP_CMD)]
    wmic = cim + [_cim_row(3624, _wmi_ts(old), _SUP_CMD),
                  _cim_row(1111, _wmi_ts(old), _CHILD_CMD)]
    run = _CimWmicRun(cim, wmic)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_run(mod, tmp_path, spawn, run,
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    # Supervisors first (oldest first), then the engine.
    assert run.taskkills == [3624, 4596, 1111]
    assert 3624 not in run.wmic_live
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [3624, 4596, 1111]
    assert len(alerts) == 1
    assert "3624" in alerts[0]


def test_dateless_and_dated_supervisors_both_cleared(tmp_path):
    """[FF] A dateless other supervisor vetoes NOTHING anymore
    — it is cleared in the same sweep as the genuinely stale
    dated one (dateless sorts first, so it goes first), and
    the start spawns. (Was
    test_dateless_row_does_not_veto_stale_takeover: one clear
    record now, not one takeover record per supervisor.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=8)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4444, None, _SUP_CMD),
            _cim_row(5555, _wmi_ts(old), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4444, 5555]
    assert 4444 not in fake.live
    assert 5555 not in fake.live
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444, 5555]


def test_three_stale_supervisors_all_cleared(tmp_path):
    """[FF] THREE stale supervisors (10h, 5h and 2h old) plus
    their engines: the start clears ALL THREE (oldest first)
    and all three engines, and spawns — at spawn time NO stale
    supervisor remains. (Was
    test_three_stale_supervisors_all_taken_over: one clear
    record now, not one takeover record per supervisor.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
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
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1)
    assert rc == 1
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4444, 5555, 6666, 1111, 2222, 3333]
    assert 4444 not in fake.live
    assert 5555 not in fake.live
    assert 6666 not in fake.live
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4444, 5555, 6666,
                                     1111, 2222, 3333]


def test_young_other_supervisor_present_starter_proceeds_and_spawns(
        tmp_path):
    """[FF] THE OBSERVED 23:12 SHAPE: another supervisor 7s old
    is already running when this start checks. The starter
    clears it out of the way and spawns: the started one always
    wins. (Moved from test_gs_single_engine.py, token removed —
    a different start's token string is inert text now.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD),
            _cim_row(4596, _wmi_ts(now - timedelta(seconds=7)),
                     _SUP_CMD + " --supervisor-token 0123456789ab")]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == [4596]
    assert 4596 not in fake.live
    assert os.getpid() not in fake.taskkills
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4596]
    assert [r for r in _journal_records(tmp_path)
            if r.get("type") == "supervisor_already_running"] == []
    assert alerts and "4596" in alerts[0]
    assert "clear" in alerts[0].lower()
    log = _supervisor_log(tmp_path)
    assert "4596" in log
    assert "clear" in log.lower()


def test_stale_other_supervisor_present_starter_clears_and_spawns(
        tmp_path):
    """GUARD: a stale supervisor (8h old) plus its engine child
    is cleared out of the way and the start spawns. (Moved from
    test_gs_single_engine.py — passes on the base too, except
    the record type, which is the failing-first half.)"""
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
    recs = _clear_records(tmp_path)
    assert len(recs) == 1
    assert recs[0]["terminated"] == [4596, 1111]


def test_no_other_supervisor_starter_spawns_unchanged(tmp_path):
    """GUARD: no other supervisor, no other engine — the start
    spawns unchanged, nothing killed, no clear record, no alert.
    (Moved from test_gs_single_engine.py.)"""
    mod = _load_run_mt5()
    now = datetime.now(timezone.utc)
    rows = [_cim_row(os.getpid(), _wmi_ts(now), _SUP_CMD)]
    fake = FakeRun(rows)
    spawn = _FakeSpawn([1])
    alerts: list = []
    rc = _supervise_with_run(mod, tmp_path, spawn, fake,
                             max_attempts=1,
                             alert_fn=alerts.append)
    assert rc == 1  # max_attempts bound — it SPAWNED
    assert len(spawn.calls) == 1
    assert fake.taskkills == []
    assert _clear_records(tmp_path) == []
    assert alerts == []


# ------------------------------------------------------- the engine


def test_engine_never_yields_claims_or_kills(tmp_path):
    """[FF] The engine has NO yield / claim / re-check / peek /
    poll-heartbeat machinery left: no claim or yield methods on
    the runner, no claim or yield state, no poll-heartbeat
    helpers, and goldenswing.execution.sole_poller is
    unimportable. On the base every one of these exists."""
    from goldenswing.execution.mt5_runner import MT5Runner
    from tests.test_mt5_startup_progress import _runner

    runner = _runner(tmp_path)
    # Methods live on the class: their absence is the pin.
    for name in ("_claim_getupdates_ownership",
                 "_claim_once_guarded",
                 "_wait_for_startup_claim",
                 "_yield_getupdates_to",
                 "_resume_after_takeover",
                 "_peek_stale_update",
                 "_yielded_recheck",
                 "_reclaim_getupdates_ownership",
                 "_poll_heartbeat_dir",
                 "_poll_heartbeat_path",
                 "_write_poll_heartbeat",
                 "_refresh_startup_poll_heartbeat",
                 "_check_claim_watchdog"):
        assert not hasattr(MT5Runner, name), f"runner.{name} exists"
    # State lives on the instance (__init__ sets these on base).
    for name in ("_tg_yielded",
                 "_tg_last_reclaim_ts",
                 "_tg_reclaim_every_s",
                 "_tg_claim_lock",
                 "_tg_claim_done",
                 "_tg_claim_pending",
                 "_tg_claim_started_ts",
                 "_tg_claim_paged",
                 "_tg_claim_watchdog_s",
                 "_tg_heartbeat_last_write"):
        assert not hasattr(runner, name), f"runner.{name} exists"
    import goldenswing.execution.mt5_runner as _mr

    assert not hasattr(_mr, "_own_code_or_unknown")
    try:
        import goldenswing.execution.sole_poller  # noqa: F401
    except ImportError:
        pass
    else:
        raise AssertionError(
            "goldenswing.execution.sole_poller still importable")


def test_no_claim_or_kill_path_in_runner_source():
    """[FF] The runner's own source carries no claim or kill
    path: no claim_sole_poller, no terminate_processes, no
    taskkill anywhere — not in code, not in comments. On the
    base the claim methods and their comments are all there."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent
           / "goldenswing" / "execution" / "mt5_runner.py"
           ).read_text(encoding="utf-8")
    lowered = src.lower()
    for needle in ("claim_sole_poller", "terminate_processes",
                   "taskkill", "sole_poller", "sole-poller"):
        assert needle not in lowered, f"{needle!r} in runner source"
