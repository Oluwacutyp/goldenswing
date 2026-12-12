"""Watchdog entry point for the GoldenSwing / Devon tasks.

Run by Task Scheduler at startup, logon, and every 5 minutes.
Checks liveness FIRST and starts the system detached only when
dead — a healthy engine is never touched (the single-engine
field-clear in run_mt5.py would otherwise restart it on every
watchdog tick).  Every decision is journaled to
data/autostart.log.  Crash-loop guard: repeated starts inside
30 minutes back off exponentially (5, 10, 20, 40, 60 min cap)
instead of hammering a broken install every tick.

Usage:
    python scripts/autostart_watchdog.py --gs
    python scripts/autostart_watchdog.py --devon

Devon start command: GS_DEVON_START_CMD env override, else the
Devon venv python with ``-m nomorals`` in GS_DEVON_DIR
(default C:\\devon\\nomorals-2.0).  Devon liveness: a process
whose command line references the Devon directory.
"""
from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

_os.environ.setdefault("PYTHONUTF8", "1")
_os.environ.setdefault("PYTHONIOENCODING", "utf-8:replace")
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autostart_lib as lib

CRASH_WINDOW_S = 30 * 60
CRASH_FREE_STARTS = 2


def pid_alive(pid: int, *, killer=os.kill) -> bool:
    if pid <= 0:
        return False
    try:
        killer(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    except OSError:
        return False
    return True


def gs_supervisor_pid(journal_dir: Path) -> int | None:
    try:
        text = (journal_dir / "mt5_SUPERVISOR").read_text(
            encoding="utf-8")
    except OSError:
        return None
    try:
        pid = json.loads(text).get("pid")
        return int(pid) if pid else None
    except (ValueError, TypeError, AttributeError):
        return None


def devon_running(runner=lib.run_ps,
                  platform: str | None = None) -> bool:
    if (platform or sys.platform) != "win32":
        return False
    d = str(lib.devon_dir()).replace("'", "''")
    script = (
        "Get-CimInstance Win32_Process | Where-Object { "
        f"$_.CommandLine -like '*{d}*' -and "
        "$_.CommandLine -notlike '*autostart_watchdog*' } | "
        "Select-Object -First 1 -ExpandProperty ProcessId")
    res = runner(script)
    return bool((res.stdout or "").strip().isdigit())


def backoff_wait_s(starts: list[float], now: float) -> float:
    """Seconds to wait before another start, given recent start
    timestamps.  First CRASH_FREE_STARTS in the window are free;
    then 5/10/20/40 min, capped 60."""
    recent = [t for t in starts if now - t < CRASH_WINDOW_S]
    extra = len(recent) - CRASH_FREE_STARTS
    if extra <= 0:
        return 0.0
    wait = min(5 * 60 * (2 ** (extra - 1)), 60 * 60)
    return max(0.0, wait - (now - max(recent)))


def _load_starts(state: Path) -> list[float]:
    try:
        return [float(t) for t in
                json.loads(state.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []


def _save_starts(state: Path, starts: list[float]) -> None:
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps(starts[-20:]),
                         encoding="utf-8")
    except OSError:
        pass


def spawn_detached(argv: list[str], cwd: Path,
                   log_path: Path) -> int:
    kwargs: dict = {"cwd": str(cwd)}
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        kwargs["stdout"] = fh
        kwargs["stderr"] = subprocess.STDOUT
        return subprocess.Popen(argv, **kwargs).pid


def check_and_start(name: str, alive: bool, argv: list[str],
                    cwd: Path, journal_dir: Path, *,
                    now: float | None = None,
                    spawner=spawn_detached) -> str:
    """One watchdog decision.  Returns 'alive', 'started', or
    'backoff'.  Journaled either way when it acts."""
    if alive:
        return "alive"
    now = time.time() if now is None else now
    state = journal_dir / f"autostart_{name.lower()}_starts.json"
    starts = _load_starts(state)
    wait = backoff_wait_s(starts, now)
    if wait > 0:
        lib.journal(journal_dir,
                    f"{name}: dead but crash-loop backoff "
                    f"({wait:.0f}s left, {len(starts)} recent "
                    f"starts) — not starting this tick")
        return "backoff"
    pid = spawner(argv, cwd, journal_dir / "autostart_spawn.log")
    starts.append(now)
    _save_starts(state, starts)
    lib.journal(journal_dir,
                f"{name}: was dead — started detached "
                f"(pid {pid}): {' '.join(argv)}")
    return "started"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--gs", action="store_true")
    group.add_argument("--devon", action="store_true")
    args = ap.parse_args(argv)
    repo = lib.repo_root()
    journal_dir = repo / "data"
    if args.gs:
        pid = gs_supervisor_pid(journal_dir)
        alive = pid is not None and pid_alive(pid)
        result = check_and_start(
            "GoldenSwing", alive,
            [str(lib.venv_python(repo)),
             str(repo / "scripts" / "run_mt5.py"), "--detach"],
            repo, journal_dir)
    else:
        d = lib.devon_dir()
        cmd = os.environ.get("GS_DEVON_START_CMD")
        start = (cmd.split() if cmd else
                 [str(lib.venv_python(d)), "-m", "nomorals"])
        result = check_and_start(
            "Devon", devon_running(), start, d, journal_dir)
    print(f"autostart watchdog: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
