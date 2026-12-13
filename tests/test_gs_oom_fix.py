"""GS OOM + RDP-survival fix (2026-12-10).

Symptom (owner): whenever RDP goes down, the ENGINE goes down
too. Nothing runs until he gets back into RDP and starts it all
up. The last crash happened right in the moment he sent /status.

Confirmed in code (base 1faa8f27):
- The supervisor spawns the engine child with a bare
  subprocess.Popen (no creationflags, no start_new_session, no
  stdout redirect) — the child shares the supervisor's console
  and RDP session, so a session teardown kills both.
- The command fallbacks call journal.records() (full scan) when
  the incremental index is not ready — a ~2GB journal as Python
  dicts is the OOM kill, and /status during the ~30s build
  window is the trigger.
- No memory reporting anywhere — the next crash goes silent.

Failing-first: these tests fail on base 1faa8f27.
"""
import json
import os
import resource
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests.test_gs_supervisor import _load_run_mt5


def _write_journal(path: Path, n: int, *, start: int = 0) -> None:
    """A journal with n records in a realistic mix: mostly
    evaluations/notes, a few opens/closes. (A journal of all
    opens is not realistic — the live journal is dominated by
    evaluations — and would make any fold retain every open.)"""
    with open(path, "w", encoding="utf-8") as fh:
        for i in range(start, start + n):
            kind = i % 40
            if kind < 36:
                fh.write(json.dumps({
                    "type": "evaluation", "kind": "playbook_eval",
                    "playbook": f"pb{i % 5}",
                    "ts": f"2026-12-10T00:{i % 60:02d}:00Z",
                    "score": 0.5,
                }) + "\n")
            elif kind < 38:
                fh.write(json.dumps({
                    "type": "note",
                    "text": f"note {i}",
                    "ts": f"2026-12-10T00:{i % 60:02d}:00Z",
                }) + "\n")
            elif kind == 38:
                fh.write(json.dumps({
                    "type": "open", "alert_id": f"a{i}",
                    "playbook": f"pb{i % 5}",
                    "ts": f"2026-12-10T00:{i % 60:02d}:00Z",
                    "direction": 1, "entry": 3800.0 + i,
                    "stop": 3790.0 + i,
                }) + "\n")
            else:
                fh.write(json.dumps({
                    "type": "close", "alert_id": f"a{i - 1}",
                    "exit": 3801.0 + i, "r_net": 0.1,
                    "closed_ts": f"2026-12-10T01:{i % 60:02d}:00Z",
                }) + "\n")


def _no_full_scan(journal):
    """Make journal.records()/records_with_health() raise if called."""
    def _boom(*a, **k):
        raise AssertionError("full journal scan — must not happen")
    journal.records = _boom
    journal.records_with_health = _boom
    return journal


# ---------------------------------------------------------- 1. detached spawn

def test_spawn_is_detached(tmp_path, monkeypatch):
    """The engine child is spawned detached from the supervisor's
    console/session, with stdout/stderr to a log file."""
    mod = _load_run_mt5()
    seen = {}

    class FakePopen:
        def __init__(self, argv, **kw):
            seen.update(kw)
            seen["argv"] = argv
            self.pid = 1234

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    log_path = tmp_path / "mt5_engine.log"
    mod._default_spawn(["python", "x.py"], env={"A": "1"},
                       log_path=log_path)
    if os.name == "nt":
        flags = seen.get("creationflags", 0)
        assert flags & subprocess.DETACHED_PROCESS
        assert flags & subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        assert seen.get("start_new_session") is True
    assert seen.get("stdout") is not None
    assert seen.get("stderr") == subprocess.STDOUT


# ------------------------------------------------- 2. survives session death

_LAUNCHER = '''\
import importlib.util
import sys
from pathlib import Path

repo = Path(r"{repo}")
spec = importlib.util.spec_from_file_location(
    "run_mt5", repo / "scripts" / "run_mt5.py")
mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
sys.modules["run_mt5"] = mod
spec.loader.exec_module(mod)

pidfile = Path(r"{pidfile}")
logfile = Path(r"{logfile}")
child_argv = [sys.executable, "-c",
              "import os, time; "
              "open(r'{pidfile}', 'w').write(str(os.getpid())); "
              "time.sleep(60)"]
try:
    proc = mod._default_spawn(child_argv, env=None, log_path=logfile)
except TypeError:
    # base shape: no log_path, no detach
    proc = mod._default_spawn(child_argv, env=None)
print("spawned", proc.pid, flush=True)
'''


def test_detached_child_survives_launching_group_kill(tmp_path):
    """A detached engine child survives its launching process
    group being killed (the RDP session going down, simulated).
    On base the child shares the launcher's group and dies with
    it."""
    if os.name == "nt":
        pytest.skip("process-group kill is a POSIX simulation")
    repo = Path(__file__).resolve().parent.parent
    pidfile = tmp_path / "child.pid"
    logfile = tmp_path / "engine.log"
    launcher = tmp_path / "launcher.py"
    launcher.write_text(
        _LAUNCHER.format(repo=repo, pidfile=pidfile, logfile=logfile),
        encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(launcher)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True)
    try:
        # wait for the child to record its pid
        deadline = time.time() + 15
        while not pidfile.exists() and time.time() < deadline:
            time.sleep(0.1)
        assert pidfile.exists(), "launcher never spawned the child"
        child_pid = int(pidfile.read_text().strip())
        # kill the LAUNCHER's whole process group (the RDP
        # session going down) — the detached child must survive
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
        time.sleep(0.5)
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            pytest.fail("detached child died with its launching "
                        "process group (not detached)")
    finally:
        try:
            os.kill(child_pid, signal.SIGKILL)
        except (ProcessLookupError, NameError):
            pass
        try:
            proc.kill()
        except Exception:  # noqa: BLE001, S110 - already dead
            pass


# ------------------------------------------- 3. memory bounded on a journal

def test_status_fallback_never_loads_whole_journal(tmp_path):
    """With the index NOT ready, /status and the open-position
    lines answer from a bounded tail read — records() is never
    called, so a ~2GB journal cannot OOM the box."""
    from goldenswing.alerts.commands import (
        CommandContext,
        _open_position_lines,
        _status,
    )
    from goldenswing.execution.learning import TradeJournal

    path = tmp_path / "mt5_journal.jsonl"
    _write_journal(path, 5000)
    journal = _no_full_scan(TradeJournal(path))
    # the index builds in a background thread at startup; a /status
    # during that window sees it NOT ready — simulate that by
    # making refresh() report "another thread is building"
    journal.refresh_index = lambda wait_s=2.0: False
    assert journal.index_ready is False
    ctx = CommandContext(journal=journal, journal_path=path)
    lines = _open_position_lines(ctx)
    assert lines, "open-position lines must still answer"
    res = _status(ctx, [])
    assert "last signal" in res.text
    assert "last signal: pb" in res.text


def test_journal_summary_refuses_full_scan_on_large_journal(
        tmp_path, monkeypatch):
    """read_journal_records / journal_summary refuse a full scan
    of a large journal while the index builds, and say so
    honestly — instead of loading the whole file into RAM."""
    from goldenswing.alerts import commands as cmd
    from goldenswing.alerts.commands import CommandContext, journal_summary
    from goldenswing.execution.learning import TradeJournal

    path = tmp_path / "mt5_journal.jsonl"
    _write_journal(path, 5000)
    journal = _no_full_scan(TradeJournal(path))
    journal.refresh_index = lambda wait_s=2.0: False
    # shrink the guard so a small test journal trips it
    monkeypatch.setattr(cmd, "_JOURNAL_FULL_SCAN_MAX_BYTES", 1024)
    ctx = CommandContext(journal=journal, journal_path=path)
    count, _bad, _last, error = journal_summary(ctx)
    assert error is not None
    assert "building" in error.lower()
    assert count is None


def test_status_peak_rss_bounded_on_large_journal(tmp_path):
    """Peak RSS of the /status path on a large journal (index
    not ready) stays bounded — the whole file is never held."""
    from goldenswing.alerts.commands import CommandContext, _status
    from goldenswing.execution.learning import TradeJournal

    path = tmp_path / "mt5_journal.jsonl"
    _write_journal(path, 300_000)
    assert path.stat().st_size > 30_000_000
    journal = TradeJournal(path)
    journal.refresh_index = lambda wait_s=2.0: False
    assert journal.index_ready is False
    ctx = CommandContext(journal=journal, journal_path=path)
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    res = _status(ctx, [])
    after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    assert "last signal" in res.text
    # ru_maxrss is KB on Linux; the whole 30MB+ journal as dicts
    # would add hundreds of MB — the tail read adds almost none
    assert (after - before) < 150_000, (
        f"peak RSS grew {(after - before) / 1024:.0f} MB on a "
        f"{path.stat().st_size / 1e6:.0f} MB journal")


# ------------------------------------------------------- 4. OOM signal logged

def test_oom_signal_logged_when_memory_tight(monkeypatch):
    """When memory is tight the watch logs a clear, plain line
    naming it — the next crash names OOM (or rules it out)
    instead of going silent."""
    from goldenswing.execution import gs_memory as mem

    monkeypatch.setattr(
        mem, "system_memory", lambda: (2 * 1024**3, 100 * 1024**2))
    assert mem.memory_tight() is True
    lines = []
    watch = mem.MemoryWatch(log_fn=lines.append, interval_s=3600)
    watch.check_once()
    assert any("tight" in line.lower() for line in lines), lines
    assert any("memory" in line.lower() for line in lines), lines


def test_memory_line_names_rss_and_free(monkeypatch):
    """The memory line names RSS, peak and system free space."""
    from goldenswing.execution import gs_memory as mem

    monkeypatch.setattr(mem, "rss_bytes", lambda: 412 * 1024**2)
    monkeypatch.setattr(mem, "peak_rss_bytes", lambda: 480 * 1024**2)
    monkeypatch.setattr(
        mem, "system_memory", lambda: (2 * 1024**3, 310 * 1024**2))
    line = mem.memory_line("startup")
    assert "412" in line and "480" in line and "310" in line


# ------------------------------------------------------------ 5. --detach flag

def test_detach_flag_respawns_supervisor(monkeypatch):
    """--detach re-spawns the supervisor detached and the parent
    exits immediately — it does not run the supervisor loop
    itself."""
    mod = _load_run_mt5()
    spawned = []
    supervise_calls = []

    class FakeProc:
        pid = 99999

        def poll(self):
            return 0

    def fake_spawn(argv, env=None, log_path=None):
        spawned.append((list(argv), dict(env or {}), log_path))
        return FakeProc()

    monkeypatch.setattr(mod, "_default_spawn", fake_spawn)
    monkeypatch.setattr(
        mod, "_supervise",
        lambda argv, **kw: supervise_calls.append(list(argv)) or 0)
    rc = mod.main(["--detach"])
    assert rc == 0
    assert spawned, "expected the supervisor to re-spawn itself detached"
    argv, env, _log = spawned[0]
    assert "--detach" not in argv, "respawn must not re-detach in a loop"
    assert env.get("GS_MT5_DETACHED") == "1"
    assert not supervise_calls, (
        "the parent must exit, not run the supervisor loop")


# ------------------------------------------------------------ 6. Windows: no `resource`

def test_gs_memory_imports_without_resource_module(tmp_path):
    """Live outage (2026-12-10): the owner pulled b90a23e7 and
    the engine died 5 times at startup — the engine log shows
    ``ModuleNotFoundError: No module named 'resource'`` from
    ``goldenswing/execution/gs_memory.py`` line 32. ``resource``
    is POSIX-only; it does not exist on the Windows box. The
    module's own promise is "a memory probe must never be the
    thing that kills the engine" — the unguarded top-level
    import broke it. This test proves the module imports and
    reports with ``resource`` unavailable (the Windows shape):
    a subprocess with ``resource`` blocked must exit 0 and
    print a memory line."""
    repo_root = Path(__file__).resolve().parent.parent
    probe = tmp_path / "probe_no_resource.py"
    probe.write_text(
        "import sys\n"
        "sys.modules['resource'] = None  # Windows: no resource\n"
        "sys.path.insert(0, r'" + str(repo_root) + "')\n"
        "from goldenswing.execution import gs_memory as mem\n"
        "assert mem.rss_bytes() >= 0\n"
        "assert mem.peak_rss_bytes() >= 0\n"
        "assert isinstance(mem.memory_tight(), bool)\n"
        "print(mem.memory_line('probe'), flush=True)\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(probe)],
        capture_output=True, text=True, timeout=60, check=False,
        env={**os.environ, "PYTHONNOUSERSITE": "1"})
    assert proc.returncode == 0, (
        f"gs_memory must import with resource blocked "
        f"(Windows): {proc.stderr.strip()[-500:]}")
    assert "MT5 memory:" in proc.stdout
