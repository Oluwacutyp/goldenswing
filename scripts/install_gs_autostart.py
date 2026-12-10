"""Install GoldenSwing as a Windows Scheduled Task (OOM +
RDP-survival fix, 2026-12-10).

The owner watched the engine die whenever RDP went down — the
engine (and its supervisor) ran inside the RDP session, so a
session teardown killed both and nothing restarted until he got
back in and started it by hand. This script registers a task
that starts the engine automatically and keeps it alive outside
the RDP session:

- Task name: ``GoldenSwing``.
- Logon type S4U ("run whether user is logged on or not") —
  the task runs as the current user WITHOUT storing a password,
  and survives the user logging off / RDP going down.
- Triggers: at system startup (1-minute delay, so the MT5
  terminal is up first) and at logon.
- Action: the repo venv's python + ``scripts/run_mt5.py
  --detach`` (the supervisor re-spawns itself detached and
  the engine child is detached too — see run_mt5.py).
- Run level Highest; restart on failure (3 attempts, 1 minute
  apart); start as soon as possible after a missed start.

Usage (run once, from any console on the box)::

    .\\.venv\\Scripts\\python.exe scripts\\install_gs_autostart.py
    .\\.venv\\Scripts\\python.exe scripts\\install_gs_autostart.py --status
    .\\.venv\\Scripts\\python.exe scripts\\install_gs_autostart.py --uninstall

Honest limits (read before relying on it):
- A full user LOGOFF also stops the MT5 terminal itself (it is
  a GUI app in the session), so the engine cannot trade while
  the user is logged off — but the task restarts it at the next
  logon, and the --detach supervisor survives an RDP
  DISCONNECT (the common "RDP goes down" case) while the
  session — and the terminal — stay alive.
- On non-Windows this script prints the PowerShell it WOULD
  run and exits 0 (so it is testable and reviewable anywhere);
  it only registers the task on Windows.
"""
from __future__ import annotations

import argparse
import getpass
import subprocess
import sys
from pathlib import Path

TASK_NAME = "GoldenSwing"


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _venv_python(repo: Path) -> Path:
    """The repo venv's python (Windows layout first)."""
    for cand in (repo / ".venv" / "Scripts" / "python.exe",
                 repo / ".venv" / "bin" / "python"):
        if cand.exists():
            return cand
    return Path(sys.executable)


def _task_ps(repo: Path, python: Path, user: str) -> str:
    """The PowerShell that registers the task (S4U, startup +
    logon triggers, highest run level, restart on failure)."""
    action = (
        f"$action = New-ScheduledTaskAction -Execute "
        f"'{python}' -Argument "
        f"'\"{repo / 'scripts' / 'run_mt5.py'}\" --detach' "
        f"-WorkingDirectory '{repo}'")
    triggers = (
        "$t1 = New-ScheduledTaskTrigger -AtStartup; "
        "$t1.Delay = 'PT1M'; "
        "$t2 = New-ScheduledTaskTrigger -AtLogOn; "
        "$triggers = @($t1, $t2)")
    principal = (
        f"$principal = New-ScheduledTaskPrincipal -UserId "
        f"'{user}' -LogonType S4U -RunLevel Highest")
    settings = (
        "$settings = New-ScheduledTaskSettingsSet "
        "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -RestartCount 3 "
        "-RestartInterval (New-TimeSpan -Minutes 1)")
    register = (
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' "
        f"-Action $action -Trigger $triggers "
        f"-Principal $principal -Settings $settings -Force")
    return (f"{action}\n{triggers}\n{principal}\n{settings}\n"
            f"{register}")


def _run_ps(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive",
         "-Command", script],
        capture_output=True, text=True, check=False)


def install() -> int:
    repo = _repo_root()
    python = _venv_python(repo)
    user = getpass.getuser()
    script = _task_ps(repo, python, user)
    if sys.platform != "win32":
        print("Not Windows — the task is NOT registered. "
              "PowerShell that would run on the box:")
        print(script)
        return 0
    res = _run_ps(script)
    print(res.stdout, end="")
    if res.stderr:
        print(res.stderr, end="", file=sys.stderr)
    if res.returncode != 0:
        print(f"FAILED to register task '{TASK_NAME}' "
              f"(exit {res.returncode})", file=sys.stderr)
        return 1
    print(f"Installed task '{TASK_NAME}': the engine starts at "
          f"startup/logon and survives RDP going down. "
          f"Console output now lives in "
          f"data/mt5_supervisor_console.log and "
          f"data/mt5_engine.log.")
    return 0


def uninstall() -> int:
    if sys.platform != "win32":
        print("Not Windows — nothing to uninstall. "
              "PowerShell that would run on the box:")
        print(f"Unregister-ScheduledTask -TaskName "
              f"'{TASK_NAME}' -Confirm:$false")
        return 0
    res = _run_ps(
        f"Unregister-ScheduledTask -TaskName '{TASK_NAME}' "
        f"-Confirm:$false")
    print(res.stdout, end="")
    if res.stderr:
        print(res.stderr, end="", file=sys.stderr)
    return res.returncode


def status() -> int:
    if sys.platform != "win32":
        print("Not Windows — cannot query the task. "
              "PowerShell that would run on the box:")
        print(f"Get-ScheduledTask -TaskName '{TASK_NAME}' "
              f"| Select-Object TaskName, State")
        return 0
    res = _run_ps(
        f"Get-ScheduledTask -TaskName '{TASK_NAME}' "
        f"| Select-Object TaskName, State")
    print(res.stdout, end="")
    if res.stderr:
        print(res.stderr, end="", file=sys.stderr)
    return res.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--uninstall", action="store_true",
                       help="remove the GoldenSwing task")
    group.add_argument("--status", action="store_true",
                       help="show whether the task exists")
    args = ap.parse_args(argv)
    if args.uninstall:
        return uninstall()
    if args.status:
        return status()
    return install()


if __name__ == "__main__":
    raise SystemExit(main())
