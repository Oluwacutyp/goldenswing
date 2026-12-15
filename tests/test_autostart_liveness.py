"""Duplicate-start regression (owner, 2026-12-12, fourth time):
watchdog declared a live Devon dead and started another.
Liveness must match the entrypoint, not the directory spelling;
pid files cross-checked against process identity; ticks locked.
All process interaction simulated — no Windows."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_watchdog as wd


def _proc(pid, cmdline, created="2026-12-12T20:00:00Z"):
    return {"pid": pid, "cmdline": cmdline, "created": created}


def test_devon_live_without_dir_in_cmdline():
    # Manually started: venv python -m nomorals, no devon dir
    # anywhere in the command line. Old check: false dead.
    procs = [_proc(8140, r"C:\devon\nomorals-2.0\.venv\Scripts"
                         r"\python.exe -m nomorals")]
    procs[0]["cmdline"] = r".venv\Scripts\python.exe -m nomorals"
    v = wd.devon_verdict(procs)
    assert v.alive and v.pids == [8140]
    assert "8140" in v.evidence


def test_devon_entrypoint_spellings():
    for cmd in ("python -m nomorals",
                "python -m nomorals --serve",
                r"python C:\x\nomorals\__main__.py",
                "python /home/u/nomorals/__main__.py",
                r"C:\x\nomorals.exe run"):
        assert wd.devon_verdict([_proc(1, cmd)]).alive, cmd
    for cmd in ("python -m nomoralsfoo",
                "python autostart_watchdog.py --devon",
                r"python C:\devon\nomorals-2.0\scripts\other.py"):
        assert not wd.devon_verdict([_proc(1, cmd)]).alive, cmd


def test_gs_live_without_pid_file():
    procs = [_proc(99, r"python scripts\run_mt5.py --detach")]
    v = wd.gs_verdict(procs, pid_file=None)
    assert v.alive and v.pids == [99]


def test_gs_stale_pid_file_process_gone():
    v = wd.gs_verdict([], pid_file={"pid": 1234,
                                    "started_at":
                                    "2026-12-12T20:00:00+00:00"})
    assert not v.alive
    assert "1234" in v.evidence


def test_gs_pid_reuse_not_alive():
    # Pid file pid now belongs to an unrelated process.
    procs = [_proc(1234, "notepad.exe notes.txt")]
    v = wd.gs_verdict(procs, pid_file={"pid": 1234,
                                       "started_at":
                                       "2026-12-12T20:00:00+00:00"})
    assert not v.alive
    assert "reuse" in v.evidence or "not run_mt5" in v.evidence


def test_gs_pid_creation_mismatch_not_alive():
    # Same pid, run_mt5 cmdline, but created long after the pid
    # file's start: a different incarnation, pid file is stale
    # evidence — scan match still proves *a* GS is live though.
    procs = [_proc(1234, "python run_mt5.py",
                   created="2026-12-12T21:00:00Z")]
    v = wd.gs_verdict(procs, pid_file={"pid": 1234,
                                       "started_at":
                                       "2026-12-12T20:00:00+00:00"})
    assert v.alive  # scan is ground truth
    assert "stale" in v.evidence


def test_scan_parses_powershell_json():
    payload = json.dumps([
        {"ProcessId": 8140,
         "CommandLine": "python -m nomorals",
         "CreationDate": "2026-12-12T20:00:00.0000000Z"},
        {"ProcessId": 5, "CommandLine": None,
         "CreationDate": None},
        # Own pid present: partial-scan rule (modes4) — a scan
        # without this watchdog is UNKNOWN, never dead.
        {"ProcessId": os.getpid(),
         "CommandLine": "python autostart_watchdog.py",
         "CreationDate": None}])

    def runner(script):
        assert "Win32_Process" in script
        return subprocess.CompletedProcess(
            [], 0, stdout=payload, stderr="")

    procs = wd.scan_processes(runner=runner, platform="win32")
    assert procs[0]["pid"] == 8140
    assert wd.devon_verdict(procs).alive


def test_scan_failure_is_unknown_not_dead():
    def runner(script):
        return subprocess.CompletedProcess(
            [], 1, stdout="", stderr="boom")

    assert wd.scan_processes(runner=runner,
                             platform="win32") is None


def test_concurrent_ticks_cannot_both_start(tmp_path):
    calls = []
    with wd.tick_lock(tmp_path, "devon"):
        result = wd.check_and_start(
            "Devon", False, ["x"], tmp_path, tmp_path,
            now=1000.0, spawner=lambda *a: calls.append(a) or 1)
    assert result == "locked" and calls == []
    assert "locked" in (tmp_path / "autostart.log").read_text()


def test_alive_verdict_journaled_with_evidence(tmp_path):
    result = wd.check_and_start(
        "Devon", True, ["x"], tmp_path, tmp_path,
        evidence="scan: pid 8140 cmdline '-m nomorals'",
        spawner=lambda *a: 1)
    assert result == "alive"
    log = (tmp_path / "autostart.log").read_text()
    assert "alive" in log and "8140" in log


def test_dead_verdict_journaled_with_evidence(tmp_path):
    result = wd.check_and_start(
        "Devon", False, ["py", "-m", "nomorals"], tmp_path,
        tmp_path, now=1000.0,
        evidence="scan: 212 processes, no nomorals entrypoint",
        spawner=lambda *a: 4242)
    assert result == "started"
    log = (tmp_path / "autostart.log").read_text()
    assert "212 processes" in log
    assert "was dead — started detached (pid 4242)" in log
