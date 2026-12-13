"""Self-provisioning autostart for GoldenSwing + Devon (Windows).

Owner order: autostart survival through restart / RDP disconnect,
installed by the systems themselves, owner's hand only at a
genuine wall.  Design:

- Two Scheduled Tasks, ``GoldenSwing`` and ``Devon``, S4U logon
  type (run whether logged on or not, no stored password),
  Highest run level, triggers at startup (1 min delay), at
  logon, and a 5-minute repetition watchdog trigger.
- The task action is NOT the engine directly.  It is
  ``scripts/autostart_watchdog.py``: check liveness first
  (entrypoint process scan for both; GS pid file
  cross-checked against process identity),
  start the supervisor detached only when dead, journal every
  decision, exit.  A blind repetition trigger on the engine
  itself would invoke the single-engine field-clear every
  5 minutes and restart a healthy engine — the watchdog check
  is what makes repetition safe.
- ``ensure_installed`` is idempotent: query the task, register
  only when missing or drifted from the spec, journal the
  outcome.  The GS supervisor calls it on every start (opt out
  with ``GS_AUTOSTART_SELF_INSTALL=0``), so the first manual
  start after a pull provisions survival for every later
  restart — no separate install step for the owner.
- Restart backoff lives in the supervisor loop (run_mt5.py);
  the task adds RestartCount/Interval for the watchdog itself
  and StartWhenAvailable for missed starts.

Stdlib only: the supervisor imports this module and must never
import engine code.  All PowerShell goes through an injectable
runner so logic is testable off-Windows.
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

import getpass
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

WATCHDOG_MINUTES = 5


@dataclass(frozen=True)
class TaskSpec:
    name: str
    python: Path
    arguments: str
    working_dir: Path
    user: str
    description: str


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def venv_python(repo: Path) -> Path:
    for cand in (repo / ".venv" / "Scripts" / "python.exe",
                 repo / ".venv" / "bin" / "python"):
        if cand.exists():
            return cand
    return Path(sys.executable)


def gs_spec(user: str | None = None,
            repo: Path | None = None) -> TaskSpec:
    repo = repo or repo_root()
    return TaskSpec(
        name="GoldenSwing",
        python=venv_python(repo),
        arguments=(f'"{repo / "scripts" / "autostart_watchdog.py"}"'
                   f' --gs'),
        working_dir=repo,
        user=user or getpass.getuser(),
        description=("GoldenSwing engine supervisor watchdog: "
                     "starts the engine at boot/logon and after "
                     "any death; survives RDP disconnect."))


def devon_dir() -> Path:
    return Path(os.environ.get("GS_DEVON_DIR",
                               r"C:\devon\nomorals-2.0"))


def devon_spec(user: str | None = None) -> TaskSpec:
    d = devon_dir()
    return TaskSpec(
        name="Devon",
        python=venv_python(d),
        arguments=(f'"{repo_root() / "scripts" / "autostart_watchdog.py"}"'
                   f' --devon'),
        working_dir=d,
        user=user or getpass.getuser(),
        description=("Devon watchdog: starts Devon at "
                     "boot/logon and after any death; survives "
                     "RDP disconnect."))


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def register_ps(spec: TaskSpec) -> str:
    """PowerShell registering one task exactly per spec."""
    action = (
        "$action = New-ScheduledTaskAction -Execute "
        f"{_ps_quote(str(spec.python))} -Argument "
        f"{_ps_quote(spec.arguments)} -WorkingDirectory "
        f"{_ps_quote(str(spec.working_dir))}")
    startup = ("$t1 = New-ScheduledTaskTrigger -AtStartup; "
               "$t1.Delay = 'PT1M'")
    logon = "$t2 = New-ScheduledTaskTrigger -AtLogOn"
    watchdog = (
        "$t3 = New-ScheduledTaskTrigger -Once -At (Get-Date) "
        "-RepetitionInterval (New-TimeSpan -Minutes "
        f"{WATCHDOG_MINUTES}) -RepetitionDuration "
        "(New-TimeSpan -Days 3650)")
    triggers = "$triggers = @($t1, $t2, $t3)"
    principal = (
        "$principal = New-ScheduledTaskPrincipal -UserId "
        f"{_ps_quote(spec.user)} -LogonType S4U "
        "-RunLevel Highest")
    settings = (
        "$settings = New-ScheduledTaskSettingsSet "
        "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -MultipleInstances IgnoreNew "
        "-RestartCount 3 -RestartInterval "
        "(New-TimeSpan -Minutes 1) -ExecutionTimeLimit "
        "(New-TimeSpan -Minutes 4)")
    register = (
        "Register-ScheduledTask -TaskName "
        f"{_ps_quote(spec.name)} -Action $action -Trigger "
        "$triggers -Principal $principal -Settings $settings "
        f"-Description {_ps_quote(spec.description)} -Force "
        "| Out-Null")
    lines = [action, startup, logon, watchdog, triggers,
             principal, settings, register]
    return "\n".join(lines)


def query_ps(spec: TaskSpec) -> str:
    """PowerShell printing the installed task shape, or MISSING.

    Drift detection compares action execute+arguments AND the
    trigger count, principal logon/run level, and multiple-
    instance policy against the spec — a task that kept the
    watchdog action but lost its 5-minute repetition trigger
    (or S4U principal) reads as drifted and gets re-registered,
    instead of passing as present while never firing again.
    """
    return (
        "$t = Get-ScheduledTask -TaskName "
        f"{_ps_quote(spec.name)} -ErrorAction SilentlyContinue; "
        "if ($null -eq $t) { 'MISSING' } else { "
        '$a = $t.Actions[0]; '
        '"$($a.Execute)|$($a.Arguments)'
        '|triggers=$(@($t.Triggers).Count)'
        '|logon=$($t.Principal.LogonType)'
        '|runlevel=$($t.Principal.RunLevel)'
        '|instances=$($t.Settings.MultipleInstances)" }')


def expected_action_line(spec: TaskSpec) -> str:
    return (f"{spec.python}|{spec.arguments}"
            "|triggers=3|logon=S4U|runlevel=Highest"
            "|instances=IgnoreNew")


PS_TIMEOUT_S = 60


def run_ps(script: str) -> subprocess.CompletedProcess:
    """PowerShell with a hard timeout: a hung CIM/task query on
    the shared t3.small must never block supervisor startup or
    a watchdog tick forever.  Timeout reads as a failed call
    (rc 124), which callers already handle as unknown/failed."""
    try:
        # PowerShell 5.1 redirected output defaults to the OEM
        # console codepage, not UTF-8 and not the ANSI locale
        # text=True would decode with: a non-ASCII path/user in
        # the task query or process scan arrived mangled and
        # drift/liveness comparisons silently mismatched.  Pin
        # the console to UTF-8 and decode bytes explicitly.
        script = ("[Console]::OutputEncoding="
                  "[Text.Encoding]::UTF8; "
                  "$OutputEncoding=[Text.Encoding]::UTF8; "
                  + script)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-Command", script],
            capture_output=True, check=False,
            timeout=PS_TIMEOUT_S)
        return subprocess.CompletedProcess(
            res.args, res.returncode,
            stdout=(res.stdout or b"").decode(
                "utf-8", errors="replace"),
            stderr=(res.stderr or b"").decode(
                "utf-8", errors="replace"))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            ["powershell"], 124, stdout="",
            stderr=f"powershell timed out after {PS_TIMEOUT_S}s")


def journal(journal_dir: Path, text: str) -> None:
    try:
        journal_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat()
        with open(journal_dir / "autostart.log", "a",
                  encoding="utf-8") as fh:
            fh.write(f"{stamp} {text}\n")
    except OSError:
        pass  # journaling never blocks a start


def ensure_installed(spec: TaskSpec, journal_dir: Path, *,
                     runner=run_ps,
                     platform: str | None = None) -> str:
    """Register the task iff missing/drifted.  Returns one of
    'present', 'installed', 'repaired', 'skipped-nonwindows',
    'failed'.  Idempotent: a conforming task is left untouched.
    Never raises — autostart provisioning must not kill a start.
    """
    if (platform or sys.platform) != "win32":
        return "skipped-nonwindows"
    try:
        res = runner(query_ps(spec))
        current = (res.stdout or "").strip()
        if current == expected_action_line(spec):
            return "present"
        res = runner(register_ps(spec))
        if res.returncode != 0:
            journal(journal_dir,
                    (f"{spec.name}: register FAILED " f"(exit {res.returncode}): " f"{(res.stderr or '').strip()[:300]}")),
            return "failed"
        state = "installed" if current == "MISSING" else "repaired"
        journal(journal_dir,
                (f"{spec.name}: task {state} " f"(was: {current[:160] or 'unreadable'})")),
        return state
    except Exception as exc:  # noqa: BLE001 - never block start
        journal(journal_dir,
                f"{spec.name}: ensure raised {exc!r}")
        return "failed"


def self_install(journal_dir: Path, *, runner=run_ps,
                 platform: str | None = None,
                 env: dict | None = None) -> dict[str, str]:
    """Provision both tasks from inside a running system.

    Opt out with GS_AUTOSTART_SELF_INSTALL=0.  Devon is skipped
    (journaled) when its directory does not exist on this box.
    """
    env = os.environ if env is None else env
    if env.get("GS_AUTOSTART_SELF_INSTALL") == "0":
        return {"GoldenSwing": "opted-out", "Devon": "opted-out"}
    results = {"GoldenSwing": ensure_installed(
        gs_spec(), journal_dir, runner=runner, platform=platform)}
    if devon_dir().exists() or (platform or sys.platform) != "win32":
        results["Devon"] = ensure_installed(
            devon_spec(), journal_dir, runner=runner,
            platform=platform)
    else:
        journal(journal_dir,
                f"Devon: skipped, {devon_dir()} not on this box")
        results["Devon"] = "skipped-absent"
    return results
