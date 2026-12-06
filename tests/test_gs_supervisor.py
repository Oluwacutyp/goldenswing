"""GS supervisor FATE-SEPARATION (2026-12-05, new evidence 22:47 MST):
the owner pulled GS main 71d6a3d2, restarted, and the engine died at
warmup qm_d1 AGAIN — but the supervisor did NOT revive it: the console
shows "starting engine (attempt 1)" and NO attempt 2. The supervisor
process itself exited after the single child death. R5's skip logic
never ran because there was no restart at all.

Verified fate-sharing facts (from scripts/run_mt5.py as read):
- The supervisor ran IN-PROCESS: main() called _supervise in the
  very process the owner started as plain ``python scripts/run_mt5.py``,
  with NO distinguishing flag on its command line — to any
  process-matcher (including the sole-poller duplicate claim) it
  looked exactly like a plain engine run.
- The supervisor read mt5_DEATH / mt5_STOPPED after the child exited
  with NO check that the marker was written during THIS child's
  lifetime — a stale marker could misclassify the death, and the
  supervisor overwrote DEATH only when it read None, so a stale
  marker persisted and was re-read as every later death's marker.
- Give-up cannot explain attempt 1 (rapid 0->1, needs 5) — so the
  exit came from a stop/clean/deliberate return, a supervisor crash,
  or an external kill (e.g. the claim). The lane does not guess:
  every exit path is provably correct instead.

The fix (this file proves it): the restart loop lives in a MINIMAL
supervisor process that never imports engine code; main() re-execs
itself with --mt5-supervisor so its command line can NEVER match the
engine pattern; the claim excludes it by pid AND by flag; the
supervisor returns without restarting ONLY on owner Ctrl+C, a
deliberate-stop marker written during THIS child's lifetime, or a
real give-up after N consecutive rapid child deaths. Every other
child exit restarts — including exit 1, SIGKILL-equivalent, no
marker, and stale markers present.

Failing-first: every test here fails on the f638d377 base (no
_supervise, no flags, no lifetime check).
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from goldenswing.execution.sole_poller import claim_sole_poller
from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    FakeRun,
    _cim_row,
)


def _load_run_mt5():
    """scripts/run_mt5.py as a module (it is a script, not a package).

    Registered in sys.modules before exec: module-level dataclasses
    (and other annotation-resolving machinery) look their module up
    there — without it, exec_module alone leaves sys.modules without
    the name and dataclass creation fails (2026-12-06: _ProcRow)."""
    path = Path(__file__).resolve().parent.parent / "scripts" / "run_mt5.py"
    spec = importlib.util.spec_from_file_location("run_mt5", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_mt5"] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeProc:
    """A child process with a scripted exit code."""

    def __init__(self, returncode):
        self._rc = returncode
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


class _FakeProcAlive:
    """A live child: poll() is None until terminate(), then -15
    (SIGTERM).  ``raise_ki_on_poll`` makes poll() raise
    KeyboardInterrupt on the Nth call (the owner hitting Ctrl+C
    while the supervisor waits)."""

    def __init__(self, *, raise_ki_on_poll=None):
        self.terminated = False
        self.killed = False
        self._polls = 0
        self._raise_ki_on_poll = raise_ki_on_poll

    def poll(self):
        self._polls += 1
        if (self._raise_ki_on_poll is not None
                and self._polls >= self._raise_ki_on_poll):
            raise KeyboardInterrupt
        return -15 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return -15 if self.terminated else None


class _FakeSpawn:
    """Fake subprocess.Popen: returns scripted exit codes, records
    argv + env.  ``on_spawn(n, argv, env)`` runs before each spawn
    (a test uses it to plant a fresh marker, as the child would)."""

    def __init__(self, returncodes, *, on_spawn=None, proc_cls=None):
        self._rcs = list(returncodes)
        self.calls: list = []
        self._on_spawn = on_spawn
        self._proc_cls = proc_cls or _FakeProc
        self._n = 0

    def __call__(self, argv, env=None):
        self.calls.append((list(argv), dict(env or {})))
        if self._on_spawn is not None:
            self._on_spawn(self._n, argv, env)
        rc = self._rcs[min(self._n, len(self._rcs) - 1)]
        self._n += 1
        return self._proc_cls(rc)


def _supervise(mod, tmp_path, spawn, **kw):
    return mod._supervise(
        [], spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, **kw)


def _write_marker(tmp_path, name, text, *, age_s=0):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    if age_s:
        old = time.time() - age_s
        os.utime(p, (old, old))
    return p


# ------------------------------------------------------- the flags agree


def test_supervisor_flag_agrees_between_entry_and_claim():
    """The distinguishing flag is a literal in BOTH files (neither
    may import the other for it — run_mt5.py's top level is
    stdlib-only so the supervisor never imports engine code, and
    sole_poller.py is stdlib-only too).  A drift between the two
    literals would silently un-exclude the supervisor from the
    claim — so the agreement itself is pinned here."""
    from goldenswing.execution import sole_poller

    mod = _load_run_mt5()
    assert mod.SUPERVISOR_FLAG == sole_poller.SUPERVISOR_FLAG
    assert mod.ENGINE_CHILD_FLAG == sole_poller.ENGINE_CHILD_FLAG
    assert mod._SUPERVISOR_PID_FILE == sole_poller._SUPERVISOR_PID_FILE


def test_supervisor_module_load_imports_no_engine_code(tmp_path):
    """Loading run_mt5.py (the supervisor's own file) imports NO
    engine code: no runner, feed, executor, Telegram.  Proved in
    a clean interpreter, where no other test has imported them
    yet — the supervisor process starts from this state."""
    script = (
        "import importlib.util, sys\n"
        "p = r'%s'\n"
        "spec = importlib.util.spec_from_file_location('run_mt5', p)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules['run_mt5'] = mod\n"
        "spec.loader.exec_module(mod)\n"
        "bad = sorted(m for m in sys.modules\n"
        "             if m.startswith('goldenswing.execution.mt5')\n"
        "             or m.startswith('goldenswing.feed')\n"
        "             or m.startswith('goldenswing.alerts')\n"
        "             or m == 'goldenswing.execution.mt5_runner'\n"
        "             or 'MetaTrader5' in m)\n"
        "print('BAD:' + ','.join(bad))\n"
    ) % (Path(__file__).resolve().parent.parent
         / "scripts" / "run_mt5.py")
    out = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "BAD:", out.stdout


# ------------------------------------------------------- claim exclusion


def test_claim_never_matches_supervisor_by_flag(tmp_path, monkeypatch):
    """A claim scan with a supervisor present never matches it — by
    COMMAND-LINE FLAG alone: no env var, no PID file, the supervisor
    row is older and looks like a polling engine.  On the R3 shape
    the supervisor carried no flag and the claim matched it by its
    run_mt5.py command line."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000",
                 _ENGINE_CMD + " --mt5-supervisor"),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --engine-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.delenv("GS_MT5_SUPERVISOR_PID", raising=False)
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    pids = [c["pid"] for c in out["consumers"]]
    assert 4444 not in pids
    assert 4444 not in out["killed"]
    assert 4444 not in fake.taskkills
    assert 3333 in out["killed"]  # older duplicate still killed
    assert out["checked"] == 2  # only the two engines


def test_claim_never_matches_supervisor_by_pid(tmp_path, monkeypatch):
    """The pid leg still holds: a supervisor row WITHOUT the flag
    (an older build's command line) is excluded by pid alone."""
    rows = [
        _cim_row(4444, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203113000.000000+000", _ENGINE_CMD),
        _cim_row(5555, "20261203120000.000000+000",
                 _ENGINE_CMD + " --engine-child"),
    ]
    fake = FakeRun(rows)
    monkeypatch.setenv("GS_MT5_SUPERVISOR_PID", "4444")
    out = claim_sole_poller(own_pid=5555, run=fake,
                            heartbeat_dir=str(tmp_path))
    pids = [c["pid"] for c in out["consumers"]]
    assert 4444 not in pids
    assert 4444 not in out["killed"]
    assert 4444 not in fake.taskkills
    assert 3333 in out["killed"]
    assert out["checked"] == 2


# ------------------------------------------------------- restart: always


def test_supervisor_restarts_after_exit_1(tmp_path):
    """Exit 1, no marker: attempt 2 ALWAYS spawns.  (The 22:47
    evidence: attempt 1 died and no attempt 2 ever came.)"""
    mod = _load_run_mt5()
    spawn = _FakeSpawn([1, 1])
    rc = _supervise(mod, tmp_path, spawn, max_attempts=2)
    assert len(spawn.calls) == 2
    assert rc == 1  # max_attempts bound, not a stop
    assert "--engine-child" in spawn.calls[0][0]
    assert "--mt5-supervisor" not in " ".join(spawn.calls[0][0])


def test_supervisor_restarts_after_sigkill(tmp_path):
    """SIGKILL-equivalent (returncode -9, no marker, no Python
    unwinding): attempt 2 ALWAYS spawns."""
    mod = _load_run_mt5()
    spawn = _FakeSpawn([-9, -9])
    _supervise(mod, tmp_path, spawn, max_attempts=2)
    assert len(spawn.calls) == 2


def test_supervisor_restarts_with_stale_death_marker(tmp_path):
    """A STALE mt5_DEATH marker (written by an earlier run, mtime
    an hour old) is NEVER honored: attempt 2 spawns."""
    mod = _load_run_mt5()
    _write_marker(tmp_path, "mt5_DEATH",
                  "2026-12-05T20:18:23Z RuntimeError: boom\n",
                  age_s=3600)
    spawn = _FakeSpawn([1, 1])
    _supervise(mod, tmp_path, spawn, max_attempts=2)
    assert len(spawn.calls) == 2


def test_supervisor_restarts_with_stale_stopped_marker(tmp_path):
    """A STALE mt5_STOPPED marker (an earlier run's clean stop)
    is NEVER honored: attempt 2 spawns.  (The R3 supervisor
    returned 0 on any STOPPED file, stale or not.)"""
    mod = _load_run_mt5()
    _write_marker(tmp_path, "mt5_STOPPED",
                  "2026-12-05T20:18:23Z clean stop: 3 ticks\n",
                  age_s=3600)
    spawn = _FakeSpawn([1, 1])
    _supervise(mod, tmp_path, spawn, max_attempts=2)
    assert len(spawn.calls) == 2


def test_supervisor_restarts_on_fresh_crash_marker(tmp_path):
    """A FRESH mt5_DEATH marker naming a crash (not a deliberate
    stop) still restarts: attempt 2 spawns."""
    mod = _load_run_mt5()

    def _on_spawn(n, argv, env):
        _write_marker(tmp_path, "mt5_DEATH",
                      "2026-12-06T04:00:00Z RuntimeError: boom\n")

    spawn = _FakeSpawn([1, 1], on_spawn=_on_spawn)
    _supervise(mod, tmp_path, spawn, max_attempts=2)
    assert len(spawn.calls) == 2


def test_supervisor_names_death_from_heartbeat_phase(tmp_path, capsys):
    """The death is NAMED with the phase the child died in: a
    stale heartbeat naming warmup:qm_d1 rides the restart line —
    the next start never has to guess where the child died."""
    mod = _load_run_mt5()
    hb = {"pid": 99999, "run_id": "deadbeef0001",
          "code": "f638d377",
          "started_at": "2026-12-06T03:55:00+00:00",
          "last_beat_at": time.time() - 120,
          "last_beat_iso": "2026-12-06T03:55:30+00:00",
          "phase": "warmup:qm_d1"}
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps(hb))
    spawn = _FakeSpawn([1, 1])
    _supervise(mod, tmp_path, spawn, max_attempts=2)
    assert len(spawn.calls) == 2
    out = capsys.readouterr().out
    assert "warmup:qm_d1" in out


# ------------------------------------------------------- restart: never


def test_supervisor_stops_on_fresh_clean_stop(tmp_path):
    """A FRESH mt5_STOPPED (written during THIS child's life, as
    the child would on a normal return) returns 0 after ONE
    attempt — a deliberate stop is never restarted."""
    mod = _load_run_mt5()

    def _on_spawn(n, argv, env):
        _write_marker(tmp_path, "mt5_STOPPED",
                      "2026-12-06T04:00:00Z clean stop: 3 ticks\n")

    spawn = _FakeSpawn([0], on_spawn=_on_spawn)
    rc = _supervise(mod, tmp_path, spawn, max_attempts=5)
    assert rc == 0
    assert len(spawn.calls) == 1


def test_supervisor_stops_on_fresh_kill_switch_marker(tmp_path):
    """A FRESH mt5_DEATH naming the kill switch is a deliberate
    stop: no restart."""
    mod = _load_run_mt5()

    def _on_spawn(n, argv, env):
        _write_marker(tmp_path, "mt5_DEATH",
                      "2026-12-06T04:00:00Z KeyboardInterrupt: "
                      "kill switch\n")

    spawn = _FakeSpawn([1], on_spawn=_on_spawn)
    rc = _supervise(mod, tmp_path, spawn, max_attempts=5)
    assert rc == 0
    assert len(spawn.calls) == 1


def test_supervisor_gives_up_after_rapid_deaths(tmp_path, monkeypatch):
    """Five CONSECUTIVE rapid child deaths: give up LOUD — return
    1, a GIVING UP death marker, a Telegram alert, NO attempt 6.
    Counted ONLY on child exits (a spawn failure counts too)."""
    mod = _load_run_mt5()
    calls: list = []
    monkeypatch.setattr(
        mod, "_send_supervisor_alert",
        lambda text: calls.append(text))
    spawn = _FakeSpawn([1] * 10)
    rc = _supervise(mod, tmp_path, spawn, max_attempts=10)
    assert rc == 1
    assert len(spawn.calls) == 5
    assert len(calls) == 1
    assert "GIVING UP" in calls[0]
    marker = (tmp_path / "mt5_DEATH").read_text(encoding="utf-8")
    assert "GIVING UP" in marker


def test_supervisor_slow_death_resets_rapid_count(tmp_path):
    """A child that LIVED (slow death) resets the rapid counter:
    fast, slow, fast is rapid 1, not 2 — no give-up."""
    mod = _load_run_mt5()
    clock = iter([0.0, 10.0, 10.0, 300.0, 300.0, 310.0])
    spawn = _FakeSpawn([1, 1, 1])
    rc = _supervise(mod, tmp_path, spawn, max_attempts=3,
                    now_fn=lambda: next(clock))
    assert len(spawn.calls) == 3
    assert rc == 1  # max_attempts bound, not give-up
    assert not (tmp_path / "mt5_DEATH").exists()


def test_supervisor_ctrl_c_terminates_child_and_returns(tmp_path):
    """Owner Ctrl+C while waiting: the child is terminated and
    the supervisor returns WITHOUT restarting (130)."""
    mod = _load_run_mt5()
    spawn = _FakeSpawn([None], proc_cls=lambda rc: _FakeProcAlive(
        raise_ki_on_poll=2))
    rc = _supervise(mod, tmp_path, spawn, max_attempts=5)
    assert rc == 130
    assert len(spawn.calls) == 1


def test_supervisor_survives_spawn_failure(tmp_path, capsys):
    """A spawn that raises must never kill the supervisor
    silently — it counts as a rapid death, is named loudly,
    and the loop continues to attempt 2."""
    mod = _load_run_mt5()

    def _boom(argv, env=None):
        raise RuntimeError("boom: python binary gone")

    rc = _supervise(mod, tmp_path, _boom, max_attempts=2)
    assert rc == 1  # max_attempts bound
    out = capsys.readouterr().out
    assert "boom" in out


def test_supervisor_writes_pid_file(tmp_path):
    """The supervisor writes mt5_SUPERVISOR (its own pid) next to
    the journal before spawning, and removes it on a clean stop —
    so the claim can exclude it by pid even when the env var is
    lost."""
    mod = _load_run_mt5()
    seen_at_spawn: list = []

    def _on_spawn(n, argv, env):
        pid_file = tmp_path / "mt5_SUPERVISOR"
        seen_at_spawn.append(
            json.loads(pid_file.read_text(encoding="utf-8"))
            if pid_file.exists() else None)
        _write_marker(tmp_path, "mt5_STOPPED",
                      "2026-12-06T04:00:00Z clean stop: 0 ticks\n")

    spawn = _FakeSpawn([0], on_spawn=_on_spawn)
    rc = _supervise(mod, tmp_path, spawn, max_attempts=5)
    assert rc == 0
    assert len(seen_at_spawn) == 1
    assert seen_at_spawn[0] is not None
    assert seen_at_spawn[0]["pid"] == os.getpid()
    assert seen_at_spawn[0]["run_id"]
    assert seen_at_spawn[0]["started_at"]
    assert not (tmp_path / "mt5_SUPERVISOR").exists()


def test_supervisor_alert_posts_to_telegram(tmp_path, monkeypatch):
    """The give-up alert POSTs to the Telegram Bot API with the
    configured token + chat, and never raises (no token =
    no-op)."""
    mod = _load_run_mt5()
    posted: list = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def _fake_urlopen(req, timeout=None):
        posted.append((req.full_url, req.data))
        return _Resp()

    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "tok123")
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", "-1001")
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    mod._send_supervisor_alert("MT5 supervisor: GIVING UP")
    assert len(posted) == 1
    url, data = posted[0]
    assert "tok123" in url and "sendMessage" in url
    assert b"GIVING" in data and b"MT5" in data
    # No token: silent no-op, never raises.
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    mod._send_supervisor_alert("MT5 supervisor: GIVING UP")


# ------------------------------------------------------- main() routing


def test_main_reexecs_plain_invocation_into_supervisor(monkeypatch):
    """The plain command the owner runs (``python scripts/run_mt5.py``)
    re-execs itself with --mt5-supervisor: the supervisor process's
    command line carries the distinguishing flag from birth.

    The isolated_pair guard is load-bearing: on the OLD code main()
    runs the engine directly (spawning a worker and running the
    tick loop forever) — the guard makes that fail fast instead of
    hanging the suite."""
    mod = _load_run_mt5()
    seen = {}

    def _fake_execv(path, argv):
        seen["path"] = path
        seen["argv"] = list(argv)
        raise OSError("execv stubbed in test")

    def _no_engine(*a, **k):
        raise AssertionError("engine ran — plain invocation must "
                             "re-exec into the supervisor")

    monkeypatch.setattr(os, "execv", _fake_execv)
    monkeypatch.setattr(mod, "isolated_pair", _no_engine,
                        raising=False)
    assert mod.main([]) == 1
    assert seen["path"] == sys.executable
    assert seen["argv"][0] == sys.executable
    assert seen["argv"][1].endswith("run_mt5.py")
    assert seen["argv"][2] == "--mt5-supervisor"


def test_main_supervisor_flag_runs_supervise_loop(monkeypatch):
    """main() with --mt5-supervisor runs the supervise loop with
    the remaining args as the child argv (the flag itself is
    stripped — the child never sees it)."""
    mod = _load_run_mt5()
    seen = {}

    def _fake_supervise(argv, **kw):
        seen["argv"] = list(argv)
        return 0

    def _no_engine(*a, **k):
        raise AssertionError("engine ran — --mt5-supervisor must "
                             "run the supervise loop")

    monkeypatch.setattr(mod, "_supervise", _fake_supervise)
    monkeypatch.setattr(mod, "isolated_pair", _no_engine,
                        raising=False)
    assert mod.main(["--mt5-supervisor", "--journal",
                     "/tmp/x/mt5_journal.jsonl"]) == 0
    assert seen["argv"] == ["--journal", "/tmp/x/mt5_journal.jsonl"]


def test_main_engine_flag_runs_engine_directly(monkeypatch):
    """main() with --engine-child runs the engine directly — no
    re-exec, no supervise loop."""
    mod = _load_run_mt5()
    seen = {}

    def _fake_run_engine(argv):
        seen["argv"] = list(argv)
        return 0

    def _no_engine(*a, **k):
        raise AssertionError("engine body ran directly — "
                             "--engine-child must route through "
                             "_run_engine")

    monkeypatch.setattr(mod, "_run_engine", _fake_run_engine,
                        raising=False)
    monkeypatch.setattr(mod, "isolated_pair", _no_engine,
                        raising=False)
    assert mod.main(["--engine-child", "--symbol", "XAUUSD"]) == 0
    assert seen["argv"] == ["--symbol", "XAUUSD"]


def test_main_with_no_argv_forwards_engine_args(monkeypatch):
    """The LIVE path: argv=None reads sys.argv, and the plain
    command forwards the engine args into the supervisor re-exec
    (the 2026-12-05 E2E: the old code dropped --journal/--symbol/
    --risk-pct when the supervisor spawned the child)."""
    mod = _load_run_mt5()
    seen = {}

    def _fake_execv(path, argv):
        seen["argv"] = list(argv)
        raise OSError("execv stubbed in test")

    def _no_engine(*a, **k):
        raise AssertionError("engine ran — plain invocation must "
                             "re-exec into the supervisor")

    monkeypatch.setattr(os, "execv", _fake_execv)
    monkeypatch.setattr(mod, "isolated_pair", _no_engine,
                        raising=False)
    monkeypatch.setattr(
        sys, "argv",
        ["run_mt5.py", "--journal", "/tmp/x/mt5_journal.jsonl",
         "--symbol", "XAUUSD"])
    assert mod.main() == 1
    # (2026-12-06 19:39 UTC fix: the execv argv now also carries
    # --supervisor-token <12 hex> between the flag and the engine
    # args — the exact-equality pin below is updated for the new
    # intended shape, not weakened: the engine args must still
    # arrive in order, and the token must be present and hex.)
    assert seen["argv"][:2] == [sys.executable, seen["argv"][1]]
    assert seen["argv"][2] == "--mt5-supervisor"
    assert seen["argv"][3] == "--supervisor-token"
    token = seen["argv"][4]
    assert len(token) == 12
    int(token, 16)  # hex
    assert seen["argv"][5:] == [
        "--journal", "/tmp/x/mt5_journal.jsonl",
        "--symbol", "XAUUSD"]
    assert seen["argv"][1].endswith("run_mt5.py")
