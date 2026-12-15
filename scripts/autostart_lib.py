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
    # is_file, not exists: a directory named python.exe (torn
    # venv, placeholder) registered as the task action would
    # never run and never repair.
    try:
        repo = Path(repo)
    except (TypeError, ValueError):
        return Path(sys.executable)
    for cand in (repo / ".venv" / "Scripts" / "python.exe",
                 repo / ".venv" / "bin" / "python"):
        if cand.is_file():
            return cand
    return Path(sys.executable)


def _task_user(user: str | None) -> str:
    if isinstance(user, str) and user.strip():
        return user.strip()
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - no USERNAME/LOGNAME set
        return os.environ.get("USERNAME") or "SYSTEM"


def gs_spec(user: str | None = None,
            repo: Path | None = None) -> TaskSpec:
    # Junk repo (int/object/blank) is absent, never a crash in
    # the supervisor's self-install path.
    if isinstance(repo, (str, Path)) and str(repo).strip() \
            and str(repo).strip() != ".":
        repo = Path(repo)
    else:
        repo = repo_root()
    return TaskSpec(
        name="GoldenSwing",
        python=venv_python(repo),
        arguments=(f'"{repo / "scripts" / "autostart_watchdog.py"}"'
                   f' --gs'),
        working_dir=repo,
        user=_task_user(user),
        description=("GoldenSwing engine supervisor watchdog: "
                     "starts the engine at boot/logon and after "
                     "any death; survives RDP disconnect."))


def devon_dir() -> Path:
    # An empty/blank override is absent, not "." — Path("")
    # exists (the cwd), so self_install would register a Devon
    # task whose working directory is wherever the supervisor
    # happened to start.
    override = os.environ.get("GS_DEVON_DIR", "").strip()
    return Path(override) if override else Path(
        r"C:\devon\nomorals-2.0")


def devon_spec(user: str | None = None) -> TaskSpec:
    d = devon_dir()
    return TaskSpec(
        name="Devon",
        python=venv_python(d),
        arguments=(f'"{repo_root() / "scripts" / "autostart_watchdog.py"}"'
                   f' --devon'),
        working_dir=d,
        user=_task_user(user),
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
        "$rep = ($t.Triggers | Where-Object "
        "{ $_.Repetition.Interval } | Select-Object -First 1)"
        ".Repetition.Interval; "
        '"$($a.Execute)|$($a.Arguments)'
        '|wd=$($a.WorkingDirectory)'
        '|triggers=$(@($t.Triggers).Count)'
        '|rep=$rep'
        '|logon=$($t.Principal.LogonType)'
        '|runlevel=$($t.Principal.RunLevel)'
        '|instances=$($t.Settings.MultipleInstances)" }')


def expected_action_line(spec: TaskSpec) -> str:
    return (f"{spec.python}|{spec.arguments}"
            f"|wd={spec.working_dir}"
            f"|triggers=3|rep=PT{WATCHDOG_MINUTES}M"
            "|logon=S4U|runlevel=Highest"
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
    except OSError as exc:
        # powershell missing from PATH / not executable: a
        # failed call (rc 127), never a traceback out of the
        # supervisor start or the install/status surface.
        return subprocess.CompletedProcess(
            ["powershell"], 127, stdout="",
            stderr=f"powershell unavailable: {exc}")


def journal(journal_dir: Path, text: str) -> None:
    try:
        journal_dir = Path(journal_dir)
        journal_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat()
        # One decision, one line: embedded newlines in evidence
        # (cmdlines, stderr) must not forge journal entries.
        line = " ".join(str(text).splitlines())[:2000]
        with open(journal_dir / "autostart.log", "a",
                  encoding="utf-8") as fh:
            fh.write(f"{stamp} {line}\n")
    except (OSError, TypeError, ValueError):
        pass  # journaling never blocks a start


def _result_text(res, attr: str) -> str:
    value = getattr(res, attr, "")
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) else ""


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
        if getattr(res, "returncode", 1) != 0:
            # Query failure is UNKNOWN, not drift: registering
            # blind on a broken CIM/task service fabricates an
            # install that may never have happened.
            journal(journal_dir,
                    f"{spec.name}: query FAILED "
                    f"(exit {getattr(res, 'returncode', '?')}): "
                    f"{_result_text(res, 'stderr').strip()[:300]} "
                    f"— task state unknown, not registering")
            return "failed"
        current = _result_text(res, "stdout").strip()
        if current == expected_action_line(spec):
            return "present"
        if not current:
            journal(journal_dir,
                    f"{spec.name}: query returned nothing — "
                    f"task state unknown, not registering")
            return "failed"
        res = runner(register_ps(spec))
        if getattr(res, "returncode", 1) != 0:
            journal(journal_dir,
                    f"{spec.name}: register FAILED "
                    f"(exit {getattr(res, 'returncode', '?')}): "
                    f"{_result_text(res, 'stderr').strip()[:300]}")
            return "failed"
        # Verify, never trust the register exit code alone: a
        # task that is still missing/drifted on re-query was
        # NOT installed, whatever Register-ScheduledTask said.
        verify = runner(query_ps(spec))
        verified = _result_text(verify, "stdout").strip()
        if getattr(verify, "returncode", 1) != 0 \
                or verified != expected_action_line(spec):
            journal(journal_dir,
                    f"{spec.name}: register unverified — "
                    f"re-query exit "
                    f"{getattr(verify, 'returncode', '?')}, "
                    f"task reads {verified[:160] or 'unreadable'}")
            return "failed"
        state = "installed" if current == "MISSING" else "repaired"
        journal(journal_dir,
                f"{spec.name}: task {state} "
                f"(was: {current[:160] or 'unreadable'})")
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
    opt_out = str(env.get("GS_AUTOSTART_SELF_INSTALL", "")
                  ).strip().lower()
    if opt_out in ("0", "false", "no", "off"):
        return {"GoldenSwing": "opted-out", "Devon": "opted-out"}
    results = {"GoldenSwing": ensure_installed(
        gs_spec(), journal_dir, runner=runner, platform=platform)}
    d = devon_dir()
    if (d.exists() or d.is_symlink()) and not d.is_dir():
        # A FILE at the Devon path is a misconfiguration, not a
        # Devon install: registering a task whose working
        # directory is a file can never start anything.
        journal(journal_dir,
                f"Devon: refused, {d} exists but is not a "
                f"directory")
        results["Devon"] = "skipped-absent"
    elif d.is_dir() or (platform or sys.platform) != "win32":
        results["Devon"] = ensure_installed(
            devon_spec(), journal_dir, runner=runner,
            platform=platform)
    else:
        journal(journal_dir,
                f"Devon: skipped, {devon_dir()} not on this box")
        results["Devon"] = "skipped-absent"
    return results
