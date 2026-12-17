"""Supervisor/watchdog/autostart degenerate audit (2026-12-13).

Every defect reproduced on base 4eaa943 first (probe in
gs-supervisor2-verify): NaN staleness limit fail-open, future
bars disabling the halt, junk stamps/paths raising into the
loop, editor/pytest cmdlines reading as a live engine, junk
scan rows crashing the tick, future-mtime lock blocking every
start, lock release deleting another tick's lock, NaN start
times resetting crash-loop backoff, stale markers honored on
a NaN child-start, kill-switch substring stopping restarts,
and a junk spawn/wait crashing the supervisor unsupervised.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import autostart_watchdog as aw

from goldenswing.execution.watchdog import FeedWatchdog, WatchdogConfig


def _load_run_mt5():
    path = Path(__file__).resolve().parent.parent / "scripts" / "run_mt5.py"
    spec = importlib.util.spec_from_file_location("run_mt5", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_watchdog_degenerate_config_never_fail_open():
    now = datetime.now(timezone.utc)
    for cfg in (WatchdogConfig(staleness_bars=float("nan")),
                WatchdogConfig(staleness_bars=float("inf")),
                WatchdogConfig(staleness_bars=0),
                WatchdogConfig(timeframe_seconds=-3600),
                WatchdogConfig(staleness_bars="3")):
        wd = FeedWatchdog(cfg)
        wd.note_bar(now - timedelta(days=30))
        assert wd.check_staleness(now) is False
        assert wd.entries_allowed is False
    # Mutation after construction cannot re-arm the fail-open.
    wd = FeedWatchdog(WatchdogConfig())
    wd.cfg.staleness_bars = float("nan")
    wd.note_bar(now - timedelta(days=30))
    assert wd.check_staleness(now) is False


def test_watchdog_future_and_junk_bars():
    now = datetime.now(timezone.utc)
    wd = FeedWatchdog(WatchdogConfig())
    wd.note_bar(now + timedelta(days=365))  # clock poison
    assert wd.check_staleness(now) is False
    assert wd.entries_allowed is False
    wd.note_bar(now)  # sane bar clears the poison
    assert wd.check_staleness(now) is True
    # Junk / naive stamps never raise into the loop.
    wd.note_bar("2026-01-01")
    wd.note_bar(None)
    wd.note_bar(datetime.now())  # naive reads as UTC
    assert wd.check_staleness("now") in (True, False)
    assert wd.check_staleness(datetime.now()) in (True, False)


def test_watchdog_recovery_needs_fresh_bar():
    now = datetime.now(timezone.utc)
    wd = FeedWatchdog(WatchdogConfig())
    wd.note_bar(now - timedelta(hours=10))
    assert wd.check_staleness(now) is False
    # Lagging feed resumes with a newer but still stale bar:
    # entries stay halted.
    wd.note_bar(now - timedelta(hours=5))
    assert wd.entries_allowed is False
    wd.note_bar(now)
    assert wd.entries_allowed is True


def test_watchdog_paths_never_raise(tmp_path):
    (tmp_path / "hb").mkdir()
    wd = FeedWatchdog(WatchdogConfig(
        heartbeat_path=tmp_path / "hb",
        deadman_outbox=tmp_path / "o.log"))
    wd.beat()  # path is a directory
    (tmp_path / "o.log.armed").mkdir()
    wd.arm_deadman()
    wd.disarm_deadman("test")  # marker is a directory
    assert wd.check_previous_death() is True
    # Future heartbeat is unknown, never fresh.
    hb = tmp_path / "hb2"
    hb.write_text((datetime.now(timezone.utc)
                   + timedelta(days=365)).isoformat())
    assert FeedWatchdog.heartbeat_age_s(hb) is None
    assert FeedWatchdog.heartbeat_age_s(None) is None
    assert FeedWatchdog.heartbeat_age_s(123) is None


def test_autostart_lib_degenerate(monkeypatch, tmp_path):
    monkeypatch.setenv("GS_DEVON_DIR", "  ")
    assert lib.devon_dir() != Path(".")
    repo = tmp_path / "repo"
    (repo / ".venv" / "Scripts" / "python.exe").mkdir(parents=True)
    assert lib.venv_python(repo) == Path(sys.executable)
    # Missing powershell is a failed call, never a traceback.
    monkeypatch.setattr(
        lib.subprocess, "run",
        lambda *a, **k: (_ for _ in ()).throw(
            FileNotFoundError("powershell")))
    assert lib.run_ps("Get-Date").returncode == 127
    # Junk runner results journal as failed, never raise.
    result = lib.ensure_installed(
        lib.gs_spec(user="u", repo=tmp_path), tmp_path,
        runner=lambda script: None, platform="win32")
    assert result == "failed"
    # Opt-out spellings.
    for value in ("0", " false ", "OFF", "no"):
        out = lib.self_install(
            tmp_path, runner=lambda s: None, platform="win32",
            env={"GS_AUTOSTART_SELF_INSTALL": value})
        assert out == {"GoldenSwing": "opted-out",
                       "Devon": "opted-out"}


def test_watchdog_entrypoint_matching():
    assert aw.is_gs_cmdline(r"python scripts\run_mt5.py --detach")
    # Engine-child alone is NOT a live supervisor (modes4).
    assert not aw.is_gs_cmdline(
        r"C:\goldenswing\.venv\Scripts\python.exe "
        r"C:\goldenswing\scripts\run_mt5.py --engine-child")
    for cmd in (r"notepad.exe C:\goldenswing\scripts\run_mt5.py",
                r"python -m pytest tests\test_run_mt5.py",
                r"python C:\x\run_mt5.py.bak",
                "python autostart_watchdog.py --gs"):
        assert not aw.is_gs_cmdline(cmd), cmd
    assert aw.is_devon_cmdline(r".venv\Scripts\python.exe -m nomorals")
    assert not aw.is_devon_cmdline(
        r"notepad.exe C:\devon\nomorals\__main__.py")


def test_watchdog_scan_and_verdict_junk():
    def runner(script):
        return subprocess.CompletedProcess(
            [], 0, stderr="", stdout=json.dumps([
                {"ProcessId": "abc", "CommandLine": "x"},
                "junk", None,
                {"ProcessId": 5, "CommandLine": None},
                {"ProcessId": True, "CommandLine": "python run_mt5.py"},
                {"ProcessId": __import__("os").getpid(),
                 "CommandLine": "python autostart_watchdog.py"},
            ]))

    procs = aw.scan_processes(runner=runner, platform="win32")
    # Own pid present (partial-scan rule, modes4); junk dropped.
    assert procs[0] == {"pid": 5, "cmdline": "", "created": None}
    assert len(procs) == 2
    # A valid-pid row with an unreadable (non-string) cmdline
    # could BE the supervisor: whole scan unknown, never a
    # blank row reading as dead (battery46 truing).
    bad = lambda script: subprocess.CompletedProcess(
        [], 0, stderr="", stdout=json.dumps([
            {"ProcessId": 5, "CommandLine": 123},
            {"ProcessId": __import__("os").getpid(),
             "CommandLine": "python autostart_watchdog.py"}]))
    assert aw.scan_processes(runner=bad, platform="win32") is None
    # Empty table is unknown, never proof of death.
    empty = lambda script: subprocess.CompletedProcess(
        [], 0, stdout="[]", stderr="")
    assert aw.scan_processes(runner=empty, platform="win32") is None
    assert aw.gs_verdict([{"pid": "x"}], None).alive is False
    assert aw.gs_verdict("junk", None).alive is False
    assert "scan FAILED" in aw.gs_verdict("junk", None).evidence
    assert aw.devon_verdict(None).alive is False


def test_watchdog_pid_record_exact(tmp_path):
    for payload in ({"pid": True}, {"pid": -5}, {"pid": 1.9},
                    {"pid": "1234"}, {"pid": 0}, [1, 2]):
        (tmp_path / "mt5_SUPERVISOR").write_text(json.dumps(payload))
        assert aw.gs_pid_record(tmp_path) is None, payload
    (tmp_path / "mt5_SUPERVISOR").write_text(
        json.dumps({"pid": 1234, "run_id": "a"}))
    assert aw.gs_supervisor_pid(tmp_path) == 1234


def test_tick_lock_future_mtime_and_ownership(tmp_path):
    lock = tmp_path / "autostart_goldenswing.lock"
    lock.write_text("1 0")
    future = time.time() + 86400 * 365
    os.utime(lock, (future, future))
    with aw.tick_lock(tmp_path, "GoldenSwing") as held:
        assert held is True  # future lock broken, start proceeds
    # Release deletes only our lock.
    with aw.tick_lock(tmp_path, "GoldenSwing") as held:
        assert held is True
        lock.unlink()
        lock.write_text("999 other-tick")
    assert lock.exists()
    assert lock.read_text() == "999 other-tick"


def test_check_and_start_junk_inputs(tmp_path):
    # Junk verdict / junk alive: unknown, never a start.
    for alive in (lambda: True, lambda: None, "false", 1, None):
        result = aw.check_and_start(
            "GoldenSwing", alive, ["x"], tmp_path, tmp_path,
            spawner=lambda *a: 1)
        assert result == "unknown", alive
    # NaN now sanitizes to wall time; starts file stays valid
    # JSON with finite stamps (backoff cannot be reset by it).
    result = aw.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, tmp_path,
        now=float("nan"), spawner=lambda *a: 4242)
    assert result == "started"
    starts = json.loads(
        (tmp_path / "autostart_goldenswing_starts.json").read_text())
    assert starts and all(isinstance(t, float) and t > 0
                          for t in starts)
    # Unreadable argv is a journaled spawn failure with backoff.
    result = aw.check_and_start(
        "Devon", False, [], tmp_path, tmp_path, now=1000.0,
        spawner=lambda *a: 1)
    assert result == "spawn-failed"


def test_supervisor_marker_and_code_junk(tmp_path):
    mod = _load_run_mt5()
    assert "unknown" in mod._describe_returncode("1")
    assert "unknown" in mod._describe_returncode(1.5)
    assert "unknown" in mod._describe_returncode(True)
    assert mod._journal_dir_from_argv(["--journal="]).name == "data"
    assert mod._journal_dir_from_argv([None, 5]).name == "data"
    assert mod._journal_dir_from_argv(
        ["--journal", "--detach"]).name == "data"
    # Stale marker + NaN child-start: never honored.
    marker = tmp_path / "mt5_STOPPED"
    marker.write_text("old stop")
    old = time.time() - 10000
    os.utime(marker, (old, old))
    assert mod._deliberate_stop_reason(
        tmp_path, float("nan")) is None
    # Kill-switch substring in a crash message is not deliberate.
    (tmp_path / "mt5_DEATH").write_text(
        "2026-12-13T00:00:00Z RuntimeError: kill switch check "
        "passed then segfault\n")
    assert mod._deliberate_stop_reason(
        tmp_path, time.time() - 10) is None
    # The real shapes still stop.
    (tmp_path / "mt5_DEATH").write_text(
        "2026-12-13T00:00:00Z RuntimeError: MT5 runner: kill "
        "switch present at C:\\x\\KILL — refusing to start.\n")
    assert mod._deliberate_stop_reason(
        tmp_path, time.time() - 10) is not None
    (tmp_path / "mt5_DEATH").write_text(
        "2026-12-13T00:00:00Z KeyboardInterrupt: \n")
    assert mod._deliberate_stop_reason(
        tmp_path, time.time() - 10) is not None


def test_supervisor_junk_spawn_and_wait(tmp_path, monkeypatch):
    mod = _load_run_mt5()
    monkeypatch.setattr(mod, "_startup_clear",
                        lambda *a, **k: False)
    # Spawn returning no handle: rapid deaths, give-up, no crash.
    rc = mod._supervise(
        [], spawn=lambda *a, **k: None, sleep_fn=lambda s: None,
        journal_dir=tmp_path, max_attempts=10,
        alert_fn=lambda t: None)
    assert rc == 1
    # Wait raising: death, restart bounded, no crash.
    class BadProc:
        pid = 7

        def poll(self):
            raise RuntimeError("handle gone")

        def terminate(self):
            pass

        def kill(self):
            pass

    rc = mod._supervise(
        [], spawn=lambda *a, **k: BadProc(),
        sleep_fn=lambda s: None, journal_dir=tmp_path,
        max_attempts=2, alert_fn=lambda t: None)
    assert rc == 1
    # Ctrl+C during backoff: deliberate stop 130.
    class DeadProc:
        pid = 8

        def poll(self):
            return 1

    def ctrl_c_sleep(_s):
        raise KeyboardInterrupt

    rc = mod._supervise(
        [], spawn=lambda *a, **k: DeadProc(),
        sleep_fn=ctrl_c_sleep, journal_dir=tmp_path,
        max_attempts=5, alert_fn=lambda t: None)
    assert rc == 130
