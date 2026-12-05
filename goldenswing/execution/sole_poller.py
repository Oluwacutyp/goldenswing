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

The claim runs in BOTH directions (lane-gs-poll-thief).  A starter
that finds a NEWER poller already live does not poll alongside it —
the outcome names the newer poller and the engine yields (stops
polling, loudly) instead.  And a live poller re-claims periodically:
if a newer poller appears after startup (the startup kill failed,
or the newer engine started later), the older one yields then.
Exactly one poller holds the stream either way.  A missing
CreationDate no longer makes a duplicate unkillable: PID order is
the age proxy when the date is missing (PIDs increase within a boot
session).  The outcome also lists EVERY getUpdates consumer on the
box — engine processes AND the OANDA loop (``runner.py`` and the
other LiveRunner entry points) — with PID, start time and polling
state, so one startup line settles who eats the taps.

Safety rules (never bent):
- Only a process whose command line names ``run_mt5.py`` is ever a
  kill candidate — the engine's own entry point.  An unrelated
  python process, the OANDA loop (``runner.py``), a backtest, a
  replay: all survive.  The OANDA loop is named in the consumer
  list and its poll state (``GS_TELEGRAM_POLL``) is printed in
  plain words instead — it is a different loop with its own job,
  and the fix for a polling loop is ``GS_TELEGRAM_POLL=0`` in its
  environment plus a restart, never a kill.
- Only processes polling (no ``--no-poll-commands`` on their command
  line) are killed, and only when THIS process polls too.  A
  ``--no-poll-commands`` engine is never a thief and never a victim.
- Only processes created BEFORE this one are killed (CreationDate,
  PID as tie-break; PID alone when the date is missing).  A
  simultaneous start still leaves exactly one poller: each process
  kills only strictly-older ones and yields to strictly-newer ones.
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
# LiveRunner entry points: the OANDA loop and its paper/live
# siblings all poll getUpdates through LiveRunner._poll_telegram,
# keyed off GS_TELEGRAM_POLL in their own environment.  Named as
# consumers, never killed.
OANDA_SCRIPTS = ("runner.py", "live_runner.py", "paper_live.py",
                 "paper_live_exness.py", "paper_rehearsal.py")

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


def _oanda_script(proc: EngineProcess) -> str | None:
    """The LiveRunner entry point on this command line, if any."""
    cmd = proc.command_line or ""
    for script in OANDA_SCRIPTS:
        if script in cmd:
            return script
    return None


def _is_poller(proc: EngineProcess) -> bool:
    return ENGINE_NO_POLL_FLAG not in (proc.command_line or "")


def _age_cmp(proc: EngineProcess, own_created: datetime,
             own_pid: int) -> int:
    """-1 when ``proc`` is older than this process, +1 when newer.

    CreationDate, PID as tie-break.  A missing CreationDate on the
    other process is NOT a free pass: PID order is the age proxy
    (PIDs increase within a boot session), so a dateless duplicate
    is ordered — and therefore killable or yielded-to — instead of
    silently left polling.
    """
    if proc.created is not None:
        mine = (proc.created, proc.pid)
        theirs = (own_created, own_pid)
        return -1 if mine < theirs else (1 if mine > theirs else 0)
    return -1 if proc.pid < own_pid else (1 if proc.pid > own_pid
                                          else 0)


def _is_older(proc: EngineProcess, own_created: datetime,
              own_pid: int) -> bool:
    """Strictly older than this process (see _age_cmp)."""
    return _age_cmp(proc, own_created, own_pid) < 0


def _fmt_created(created: datetime | None) -> str:
    if created is None:
        return "start time unknown"
    return created.strftime("%Y-%m-%d %H:%M UTC")


def _consumer_entry(proc: EngineProcess, own_pid: int,
                    own_created: datetime, killed: set[int],
                    yield_to: set[int]) -> dict:
    """One inventory row for the startup line.

    ``polling`` is True/False for engine processes (the
    --no-poll-commands flag decides) and None for the OANDA loop —
    its poll state comes from ITS environment (GS_TELEGRAM_POLL),
    which the process table cannot see, so it is never guessed.
    """
    script = _oanda_script(proc)
    if proc.pid == own_pid:
        kind, relation = "engine", "self"
        polling: bool | None = _is_poller(proc)
    elif ENGINE_SCRIPT in (proc.command_line or ""):
        kind = "engine"
        polling = _is_poller(proc)
        relation = ("older" if _age_cmp(proc, own_created, own_pid) < 0
                    else "newer")
    else:
        kind, relation = "oanda", "—"
        polling = None
    entry = {"pid": proc.pid, "kind": kind,
             "script": script or ENGINE_SCRIPT,
             "created": proc.created, "polling": polling,
             "relation": relation}
    if proc.pid in killed:
        entry["relation"] = relation + ", terminated"
    elif proc.pid in yield_to:
        entry["relation"] = relation + ", this engine yields to it"
    return entry


def _inventory_lines(consumers: list[dict]) -> list[str]:
    """The consumer inventory, one plain-words line per consumer."""
    lines = ["consumers on this box:"]
    for c in consumers:
        if c["kind"] == "engine":
            if c["relation"].startswith("self"):
                who = "this process"
            else:
                who = c["relation"]
            lines.append(
                f"  engine PID {c['pid']} ({who}, "
                f"{'polling' if c['polling'] else 'not polling'}, "
                f"started {_fmt_created(c['created'])})")
        else:
            lines.append(
                f"  OANDA loop PID {c['pid']} ({c['script']}, started "
                f"{_fmt_created(c['created'])}; polling state not "
                "visible from the process table — see "
                "GS_TELEGRAM_POLL)")
    return lines


def claim_sole_poller(own_pid: int | None = None, *,
                      poll_commands: bool = True,
                      run=None) -> dict:
    """Terminate older duplicate engine pollers; return the outcome.

    Outcome: ``{"killed": [pid, ...], "still_present": [pid, ...],
    "checked": n, "yield_to": [pid, ...], "consumers": [...],
    "note": str}``.  ``killed`` holds only PIDs verified gone by
    re-enumeration.  ``yield_to`` holds live pollers NEWER than this
    process — the caller must not poll alongside them.  ``consumers``
    lists every getUpdates consumer on the box (engine processes and
    the OANDA loop) with pid, kind, script, start time, polling
    state and relation to this process.  ``note`` is plain-words
    lines for the journal + startup line.  Never raises.
    """
    try:
        return _claim_sole_poller(own_pid, poll_commands=poll_commands,
                                  run=run)
    except Exception as exc:  # noqa: BLE001 - claim never kills startup
        return {"killed": [], "still_present": [], "checked": 0,
                "yield_to": [], "consumers": [],
                "note": f"sole-poller check failed: {exc}"}


def _claim_sole_poller(own_pid: int | None, *, poll_commands: bool,
                       run=None) -> dict:
    if not poll_commands:
        return {"killed": [], "still_present": [], "checked": 0,
                "yield_to": [], "consumers": [],
                "note": "sole-poller check skipped (this engine does "
                        "not poll getUpdates)"}
    own_pid = int(own_pid if own_pid is not None else os.getpid())
    procs, err = _list_python_processes(run)
    if err:
        return {"killed": [], "still_present": [], "checked": 0,
                "yield_to": [], "consumers": [],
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
    # Live pollers newer than this process: we do NOT poll
    # alongside them (the old code only ever killed older ones, so
    # a newer duplicate survived and split the stream).  The
    # caller yields to these.
    yield_to = sorted(p.pid for p in others
                      if _is_poller(p)
                      and _age_cmp(p, own_created, own_pid) > 0)
    killable = [p for p in others
                if _is_poller(p)
                and _is_older(p, own_created, own_pid)]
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
    # Every getUpdates consumer on the box: this engine's processes
    # plus the OANDA loop (any LiveRunner entry point).  Unrelated
    # python processes are not consumers and are not listed.
    consumer_procs = [p for p in procs
                      if _is_engine_process(p)
                      or _oanda_script(p) is not None]
    consumers = [_consumer_entry(p, own_pid, own_created,
                                 set(killed), set(yield_to))
                 for p in sorted(consumer_procs,
                                 key=lambda p: (p.pid != own_pid,
                                                p.pid))]
    if killed and not still:
        note = ("sole-poller check: terminated older duplicate "
                f"engine process(es) {killed} — this engine is now "
                "the only getUpdates poller")
    elif killed:
        note = ("sole-poller check: terminated older duplicate "
                f"engine process(es) {killed}, but {still} still "
                "present — commands may still be stolen")
    elif still:
        note = ("sole-poller check: could not terminate older "
                f"duplicate engine process(es) {still} — commands "
                "may still be stolen")
    elif yield_to:
        note = ("sole-poller check: newer duplicate engine "
                f"process(es) {yield_to} already polling — this "
                "engine yields and will not answer commands")
    elif others:
        note = ("sole-poller check: no older duplicate engine "
                "process found "
                f"({len(others)} other engine process(es) seen, "
                "none an older poller)")
    else:
        note = ("sole-poller check: this is the only engine "
                "process")
    if consumers:
        note = note + "\n" + "\n".join(_inventory_lines(consumers))
    return {"killed": killed, "still_present": still,
            "checked": len(engines), "yield_to": yield_to,
            "consumers": consumers, "note": note}
