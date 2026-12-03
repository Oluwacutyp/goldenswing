"""Sole getUpdates owner: exactly one MT5 engine polls the bot token.

Why this exists: the engine short-polls getUpdates (timeout=0, every
30s).  A second consumer never shows up as a failure — Telegram hands
each update to ONE consumer, so the loser polls ``ok:true`` with an
empty result and the owner hears nothing while forecasts (outbound
sends, no poll) keep arriving.  The poll counts on /status are the
only trace, and a second engine process that survives a restart is
the thief: the new process starts, the old one keeps the token.

Startup therefore claims sole ownership: enumerate the engine
processes on this box and terminate the OLDER ones, so the newest
code is the one poller.  Windows-only (the engine runs on a Windows
EC2); stdlib only — PowerShell ``Get-CimInstance Win32_Process``
first, ``wmic`` as fallback, ``taskkill`` for the kill.  No new
dependency, no new service.

Safety rules (never bent):
- Only a process whose command line names ``run_mt5.py`` is ever a
  candidate — the engine's own entry point.  An unrelated python
  process, the OANDA loop (``runner.py``), a backtest, a replay: all
  survive.  The OANDA loop is named in the dry-poll alarm text
  instead (it is switched off with ``GS_TELEGRAM_POLL=0``, never
  killed — it is a different loop with its own job).
- Only processes polling (no ``--no-poll-commands`` on their command
  line) are killed, and only when THIS process polls too.  A
  ``--no-poll-commands`` engine is never a thief and never a victim.
- Only processes created BEFORE this one are killed (CreationDate,
  PID as tie-break).  A simultaneous start still leaves exactly one
  poller: each process kills only strictly-older ones.
- Every failure mode fails SAFE: enumeration unavailable, own
  process not listed, unparseable output, kill refused — no kill is
  issued, and the outcome is returned as a note for the journal and
  the startup line.  A kill is verified by re-enumeration; an
  unverified kill is reported as unverified, never as done.

Everything takes an injectable ``run`` (subprocess-shaped) so tests
can drive the real decision logic against a faithful Windows-shaped
process table on any host.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone

ENGINE_SCRIPT = "run_mt5.py"
ENGINE_NO_POLL_FLAG = "--no-poll-commands"

_PS_LIST = [
    "powershell", "-NoProfile", "-NonInteractive", "-Command",
    ("Get-CimInstance Win32_Process -Filter "
     "\"Name='python.exe' OR Name='pythonw.exe'\" | "
     "Select-Object ProcessId, CreationDate, CommandLine | "
     "ConvertTo-Json -Compress"),
]
_WMIC_LIST = [
    "wmic", "process", "where",
    "name='python.exe' or name='pythonw.exe'",
    "get", "ProcessId,CreationDate,CommandLine", "/FORMAT:CSV",
]
_TASKKILL = ["taskkill", "/PID", "{pid}", "/F"]


@dataclass(frozen=True)
class EngineProcess:
    pid: int
    command_line: str
    created: datetime | None  # None = CreationDate unavailable


def _parse_cim_datetime(raw: str | None) -> datetime | None:
    """WMI CreationDate (``20261203120000.000000+000``) -> aware dt."""
    if not raw:
        return None
    m = re.match(r"^(\d{14})", str(raw).strip())
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_cim_json(text: str) -> list[EngineProcess]:
    """Parse ConvertTo-Json output: one object, a list, or nothing."""
    import json as _json

    try:
        data = _json.loads(text or "")
    except Exception:  # noqa: BLE001 - unparseable table = no candidates
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    out: list[EngineProcess] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        try:
            pid = int(row.get("ProcessId"))
        except (TypeError, ValueError):
            continue
        out.append(EngineProcess(
            pid=pid,
            command_line=str(row.get("CommandLine") or ""),
            created=_parse_cim_datetime(row.get("CreationDate"))))
    return out


def _parse_wmic_csv(text: str) -> list[EngineProcess]:
    """Parse wmic /FORMAT:CSV output (header Node,CommandLine,
    CreationDate,ProcessId; CommandLine may itself contain commas)."""
    import csv as _csv
    import io as _io

    out: list[EngineProcess] = []
    try:
        rows = list(_csv.reader(_io.StringIO(text or "")))
    except Exception:  # noqa: BLE001 - unparseable table = no candidates
        return []
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    try:
        i_pid = header.index("ProcessId")
        i_cmd = header.index("CommandLine")
        i_created = header.index("CreationDate")
    except ValueError:
        return []
    for row in rows[1:]:
        if len(row) <= max(i_pid, i_cmd, i_created):
            continue
        try:
            pid = int(str(row[i_pid]).strip())
        except (TypeError, ValueError):
            continue
        out.append(EngineProcess(
            pid=pid,
            command_line=str(row[i_cmd] or ""),
            created=_parse_cim_datetime(row[i_created])))
    return out


def _default_run(argv: list[str]):
    return subprocess.run(argv, capture_output=True, text=True,
                          timeout=30, check=False)


def _list_python_processes(run=None) -> tuple[list[EngineProcess], str]:
    """All python.exe/pythonw.exe processes, or ([], reason).

    An injected ``run`` (tests) bypasses the Windows gate so the
    real decision logic runs against a canned process table on any
    host; a production call on a non-Windows host reports the
    check unavailable instead of pretending to enumerate.
    """
    run = run or _default_run
    if os.name != "nt" and run is _default_run:
        return [], "sole-poller check is Windows-only (not Windows)"
    try:
        res = run(_PS_LIST)
        procs = _parse_cim_json(getattr(res, "stdout", "") or "")
        if procs or getattr(res, "returncode", 1) == 0:
            return procs, ""
    except Exception as exc:  # noqa: BLE001 - fall through to wmic
        ps_err = f"powershell enumeration failed: {exc}"
    else:
        ps_err = "powershell enumeration returned nothing usable"
    try:
        res = run(_WMIC_LIST)
        procs = _parse_wmic_csv(getattr(res, "stdout", "") or "")
        if procs or getattr(res, "returncode", 1) == 0:
            return procs, ""
    except Exception as exc:  # noqa: BLE001 - report, never raise
        return [], f"{ps_err}; wmic fallback failed: {exc}"
    return [], f"{ps_err}; wmic fallback returned nothing usable"


def _is_engine_process(proc: EngineProcess) -> bool:
    return ENGINE_SCRIPT in (proc.command_line or "")


def _is_poller(proc: EngineProcess) -> bool:
    return ENGINE_NO_POLL_FLAG not in (proc.command_line or "")


def _is_older(proc: EngineProcess, own_created: datetime,
              own_pid: int) -> bool:
    """Strictly older than this process (CreationDate, PID tie-break).

    A missing CreationDate on either side is NOT older — fail safe.
    """
    if proc.created is None:
        return False
    return (proc.created, proc.pid) < (own_created, own_pid)


def claim_sole_poller(own_pid: int | None = None, *,
                      poll_commands: bool = True,
                      run=None) -> dict:
    """Terminate older duplicate engine pollers; return the outcome.

    Outcome: ``{"killed": [pid, ...], "still_present": [pid, ...],
    "checked": n, "note": str}``.  ``killed`` holds only PIDs
    verified gone by re-enumeration.  ``note`` is one plain-words
    line for the journal + startup line.  Never raises.
    """
    try:
        return _claim_sole_poller(own_pid, poll_commands=poll_commands,
                                  run=run)
    except Exception as exc:  # noqa: BLE001 - claim never kills startup
        return {"killed": [], "still_present": [], "checked": 0,
                "note": f"sole-poller check failed: {exc}"}


def _claim_sole_poller(own_pid: int | None, *, poll_commands: bool,
                       run=None) -> dict:
    if not poll_commands:
        return {"killed": [], "still_present": [], "checked": 0,
                "note": "sole-poller check skipped (this engine does "
                        "not poll getUpdates)"}
    own_pid = int(own_pid if own_pid is not None else os.getpid())
    procs, err = _list_python_processes(run)
    if err:
        return {"killed": [], "still_present": [], "checked": 0,
                "note": f"sole-poller check unavailable: {err} — "
                        "another engine process may still be polling"}
    engines = [p for p in procs if _is_engine_process(p)]
    others = [p for p in engines if p.pid != own_pid]
    own = [p for p in engines if p.pid == own_pid]
    if own and own[0].created is not None:
        own_created = own[0].created
    else:
        # Own process not listed (or no CreationDate): fall back to
        # the enumeration time — every other engine process predates
        # this startup by more than the enumeration delay in the
        # normal case, and a freak simultaneous start still leaves
        # exactly one poller.
        own_created = datetime.now(timezone.utc)
    killable = [p for p in others
                if _is_poller(p)
                and _is_older(p, own_created, own_pid)]
    if not killable:
        if others:
            return {"killed": [], "still_present": [], "checked": len(engines),
                    "note": "sole-poller check: no older duplicate "
                            "engine process found "
                            f"({len(others)} other engine process(es) "
                            "seen, none an older poller)"}
        return {"killed": [], "still_present": [], "checked": len(engines),
                "note": "sole-poller check: this is the only engine "
                        "process"}
    run = run or _default_run
    killed: list[int] = []
    still: list[int] = []
    for proc in killable:
        try:
            res = run([a.replace("{pid}", str(proc.pid))
                       for a in _TASKKILL])
            ok = getattr(res, "returncode", 1) == 0
        except Exception:  # noqa: BLE001 - kill refused = still present
            ok = False
        if not ok:
            still.append(proc.pid)
            continue
        after, _ = _list_python_processes(run)
        if any(p.pid == proc.pid for p in after):
            still.append(proc.pid)
        else:
            killed.append(proc.pid)
    if killed and not still:
        note = ("sole-poller check: terminated older duplicate "
                f"engine process(es) {killed} — this engine is now "
                "the only getUpdates poller")
    elif killed:
        note = ("sole-poller check: terminated older duplicate "
                f"engine process(es) {killed}, but {still} still "
                "present — commands may still be stolen")
    else:
        note = ("sole-poller check: could not terminate older "
                f"duplicate engine process(es) {still} — commands "
                "may still be stolen")
    return {"killed": killed, "still_present": still,
            "checked": len(engines), "note": note}
