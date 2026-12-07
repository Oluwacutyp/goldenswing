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
and ``wmic`` MERGED (a successful CIM call can still return a
PARTIAL table — the 19:39 UTC incident — so a row either source
sees is in the table), ``taskkill`` for the kill.  No new
dependency, no new service.

The claim runs in BOTH directions.  A starter that finds a NEWER
poller already live does not poll alongside it — the outcome names
the newer poller and the engine yields (stops polling, loudly)
instead.  And a live poller re-claims periodically: if a newer
poller appears after startup (the startup kill failed, or the
newer engine started later), the older one yields then.  Exactly
one poller holds the stream either way.

Yielding is PROVISIONAL, never terminal (2026-12-05: the fresh
e9f2944a engine yielded to a newer duplicate that held the poll
but never answered, and both engines went silent).  A newer
poller is yielded to only while it PROVES it answers — a fresh
poll heartbeat (see below) — or while it is too young to judge.
A newer poller with no heartbeat past its grace is DEAF: the
claim terminates it and the fresh engine takes over.  A yielded
engine keeps watching (the runner's standby re-check) and takes
over the moment the holder goes deaf.  A polling-but-deaf
duplicate is worse than no duplicate — it blocks the good engine
and answers nothing.

Liveness evidence: each engine leaves a poll heartbeat file
(``mt5_poll_<pid>.json`` in the journal dir — pid, code version,
start time, last poll time) that the next starter reads.  An
engine that provides no heartbeat past its grace is presumed
deaf: old code never writes one, so the newest code always wins
the poll.  Without a heartbeat dir the claim cannot judge and
falls back to the old rules (yield to newer, kill older only).

A missing CreationDate no longer makes a duplicate unkillable:
PID order is the age proxy when the date is missing (PIDs
increase within a boot session).  The outcome also lists EVERY
engine process on the box — with PID, code version, start time
and polling state — so one startup line settles who eats the
taps.  Live is MT5 ONLY (owner 2026-12-03, re-ruled 2026-12-05):
no other loop is ever listed, named, or killed here.

Safety rules (never bent):
- Only a process whose command line names ``run_mt5.py`` is ever a
  kill candidate — the engine's own entry point.  An unrelated
  python process, a backtest, a replay: all survive.
- The supervisor process is never a candidate — it never
  polls getUpdates, and killing it would orphan the engine it
  supervises.  Excluded by pid (env ``GS_MT5_SUPERVISOR_PID``
  or the ``mt5_SUPERVISOR`` pid file) AND by command line
  (``--mt5-supervisor`` — the flag it re-execs itself with;
  2026-12-05 22:47 MST: the R3 supervisor carried no flag and
  ran as plain ``python scripts/run_mt5.py``, matching the
  engine pattern exactly, so the flag leg is what keeps the
  claim from ever matching it).
- Only processes polling (no ``--no-poll-commands`` on their command
  line) are killed, and only when THIS process polls too.  A
  ``--no-poll-commands`` engine is never a thief and never a victim.
- Only processes created BEFORE this one are killed (CreationDate,
  PID as tie-break; PID alone when the date is missing) — EXCEPT a
  newer poller PROVEN deaf (no fresh heartbeat past its grace),
  which is terminated on takeover.  A simultaneous start still
  leaves exactly one poller: each process kills only strictly-older
  ones and yields to strictly-newer ones.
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

import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ENGINE_SCRIPT = "run_mt5.py"
ENGINE_NO_POLL_FLAG = "--no-poll-commands"
# The fate-separated supervisor's distinguishing flags
# (2026-12-05 22:47 MST redesign): the supervisor re-execs
# scripts/run_mt5.py with --mt5-supervisor and spawns engine
# children with --engine-child.  These are LITERALS here (and
# literals in run_mt5.py too — neither file imports the other
# for them, because run_mt5.py's top level is stdlib-only so
# the supervisor process never imports engine code); their
# agreement is pinned by
# tests/test_gs_supervisor.py::test_supervisor_flag_agrees_between_entry_and_claim.
SUPERVISOR_FLAG = "--mt5-supervisor"
ENGINE_CHILD_FLAG = "--engine-child"
# Env var the supervisor sets when it spawns the engine child:
# the supervisor runs the same script but never polls, so it is
# NOT an engine process — the claim must never list it, yield to
# it, or kill it (killing it would orphan the child and kill the
# restart loop).
_SUPERVISOR_PID_ENV = "GS_MT5_SUPERVISOR_PID"
#: The supervisor PID file (next to the journal, i.e. in the
#: heartbeat dir): the supervisor writes its pid here at startup so
#: the claim can exclude it even when the env var is lost (2026-12-05
#: round 4: env-only exclusion let a claim taskkill the supervisor
#: itself — exit code 1, no cleanup, no attempt 3, prompt back).
#: A stale file (pid not a live run_mt5.py process) is ignored: the
#: exclusion only ever applies to pids in the enumerated table.
_SUPERVISOR_PID_FILE = "mt5_SUPERVISOR"
# A poll heartbeat is fresh while the holder polled this recently;
# a newer poller gets this long from its start before it must prove
# it answers (or before a yielded engine's grace has elapsed).
HEARTBEAT_MAX_AGE_S = 120.0
TAKEOVER_GRACE_S = 120.0
_HEARTBEAT_PREFIX = "mt5_poll_"
_HEARTBEAT_SUFFIX = ".json"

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
    """WMI CreationDate (``20261203120000.000000+000``) -> aware dt.

    Two shapes: the WMI string, and PowerShell's ConvertTo-Json
    DateTime (``/Date(<ms>)/`` — milliseconds since epoch).  The
    old parser only accepted the first, so every process
    enumerated via the JSON path came back dateless ("start time
    unknown") and age order fell back to PID order (2026-12-05:
    both engines dateless on the live box).
    """
    if not raw:
        return None
    text = str(raw).strip()
    m = re.match(r"^/Date\((-?\d+)([+-]\d{4})?\)/$", text)
    if m:
        try:
            return datetime.fromtimestamp(int(m.group(1)) / 1000,
                                          tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    m = re.match(r"^(\d{14})", text)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _heartbeat_path(heartbeat_dir, pid: int) -> str:
    return os.path.join(str(heartbeat_dir),
                        f"{_HEARTBEAT_PREFIX}{int(pid)}"
                        f"{_HEARTBEAT_SUFFIX}")


def _parse_hb_ts(value) -> datetime | None:
    """A heartbeat timestamp: ISO string or epoch seconds."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value),
                                          tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _read_heartbeat(heartbeat_dir, pid: int) -> dict | None:
    """One engine's poll heartbeat, or None.

    ``{pid, code, started_at, last_poll_at, polls, yielded,
    yielded_to}``.  Missing, torn, unparseable, or for another pid
    = no evidence — never a guess.  The runner writes it (see
    MT5Runner._write_poll_heartbeat); the claim only reads it.
    ``yielded`` is True while the engine has yielded getUpdates to
    another engine (round 8: the yield keeps the file, marked
    yielded, instead of deleting it) — a yielded engine is a live
    standby, not a deaf holder.
    """
    if not heartbeat_dir:
        return None
    try:
        import json as _json

        with open(_heartbeat_path(heartbeat_dir, pid),
                  encoding="utf-8") as fh:
            data = _json.load(fh)
    except Exception:  # noqa: BLE001 - no heartbeat = no evidence
        return None
    if not isinstance(data, dict):
        return None
    try:
        if int(data.get("pid")) != int(pid):
            return None
    except (TypeError, ValueError):
        return None
    return {"pid": int(pid),
            "code": str(data.get("code") or "unknown"),
            "started_at": _parse_hb_ts(data.get("started_at")),
            "last_poll_at": _parse_hb_ts(data.get("last_poll_at")),
            "polls": data.get("polls"),
            "yielded": bool(data.get("yielded")),
            "yielded_to": data.get("yielded_to") or []}


def terminate_processes(pids, run=None) -> tuple[list[int], list[int]]:
    """taskkill each pid, verified gone by re-enumeration.

    Returns (killed, still_present).  Never raises: a refused
    kill is a still-present entry, never an exception.  Shared by
    the claim and the standby re-check's stale-update takeover.
    """
    run = run or _default_run
    killed: list[int] = []
    still: list[int] = []
    for pid in sorted(int(p) for p in pids):
        try:
            res = run([a.replace("{pid}", str(pid))
                       for a in _TASKKILL])
            ok = getattr(res, "returncode", 1) == 0
        except Exception:  # noqa: BLE001 - kill refused = still
            ok = False
        if not ok:
            still.append(pid)
            continue
        after, _ = _list_python_processes(run)
        if any(p.pid == pid for p in after):
            still.append(pid)
        else:
            killed.append(pid)
    return killed, still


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


def _merge_engine_processes(primary, secondary):
    """Union of two process tables by pid: primary wins on
    conflicts; a row only in secondary still counts. A row a
    source MISSES is not a row that does not exist — the 19:39
    UTC incident's CIM table missed an 8h-old supervisor wmic
    saw, so the union is the table every decision runs on (same
    shape as the supervisor's _merge_proc_rows)."""
    by_pid = {p.pid: p for p in primary}
    for p in secondary:
        if p.pid not in by_pid:
            by_pid[p.pid] = p
    return sorted(by_pid.values(), key=lambda p: p.pid)


def _list_wmic_processes(run):
    """wmic CSV rows only, or ([], reason). Best-effort: a dead
    wmic is an empty table, never an exception."""
    try:
        res = run(_WMIC_LIST)
        procs = _parse_wmic_csv(getattr(res, "stdout", "") or "")
        if procs or getattr(res, "returncode", 1) == 0:
            return procs, ""
    except Exception as exc:  # noqa: BLE001 - report, never raise
        return [], f"wmic enumeration failed: {exc}"
    return [], "wmic enumeration returned nothing usable"


def _list_python_processes(run=None) -> tuple[list[EngineProcess], str]:
    """All python.exe/pythonw.exe processes, or ([], reason).

    An injected ``run`` (tests) bypasses the Windows gate so the
    real decision logic runs against a canned process table on any
    host; a production call on a non-Windows host reports the
    check unavailable instead of pretending to enumerate.
    PowerShell CIM JSON AND wmic CSV, merged: a successful CIM
    call can still return a PARTIAL table (the 19:39 UTC incident
    — returncode 0, stale supervisor missing), so wmic is
    consulted every time, not only when CIM fails outright. Each
    source is best-effort; a row either source sees is in the
    table. A kill is verified gone only when NEITHER source shows
    it (see terminate_processes) — a CIM-only absence is not
    proof of death.
    """
    run = run or _default_run
    if os.name != "nt" and run is _default_run:
        return [], "sole-poller check is Windows-only (not Windows)"
    rows: list[EngineProcess] = []
    errors: list[str] = []
    try:
        res = run(_PS_LIST)
        cim = _parse_cim_json(getattr(res, "stdout", "") or "")
        if cim or getattr(res, "returncode", 1) == 0:
            rows = cim
        else:
            errors.append(
                "powershell enumeration returned nothing usable")
    except Exception as exc:  # noqa: BLE001 - fall through to wmic
        errors.append(f"powershell enumeration failed: {exc}")
    wmic_rows, wmic_err = _list_wmic_processes(run)
    rows = _merge_engine_processes(rows, wmic_rows)
    if rows:
        return rows, ""
    if wmic_err:
        errors.append(wmic_err)
    if errors:
        return [], "; ".join(errors)
    return [], ("powershell enumeration returned nothing usable; "
                "wmic fallback returned nothing usable")


def _read_supervisor_pid_file(heartbeat_dir) -> int | None:
    """The supervisor's pid from its PID file (``mt5_SUPERVISOR``,
    JSON ``{"pid", "run_id", "started_at"}`` next to the journal),
    or None when the file is missing / torn / names no positive
    int.  Never raises."""
    if not heartbeat_dir:
        return None
    try:
        data = json.loads(
            (Path(heartbeat_dir) / _SUPERVISOR_PID_FILE).read_text(
                encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a torn file reads as missing
        return None
    if not isinstance(data, dict):
        return None
    try:
        pid = int(data.get("pid") or 0)
    except (TypeError, ValueError):
        return None
    return pid or None


def _supervisor_pid(heartbeat_dir=None) -> int | None:
    """The supervisor's PID (env, set by the supervisor when it
    spawns the engine child; else the supervisor PID file in the
    heartbeat dir), or None when this process was not spawned by a
    supervisor and no PID file names one."""
    try:
        pid = int(os.environ.get(_SUPERVISOR_PID_ENV) or 0)
    except (TypeError, ValueError):
        return None
    if pid:
        return pid
    return _read_supervisor_pid_file(heartbeat_dir)


def _is_engine_process(proc: EngineProcess) -> bool:
    return ENGINE_SCRIPT in (proc.command_line or "")


def _is_supervisor(proc: EngineProcess) -> bool:
    """Row from the process table is the fate-separated
    supervisor (2026-12-05 22:47 MST redesign): its command
    line carries --mt5-supervisor (the flag it re-execs itself
    with) and can NEVER be an engine run.  The supervisor is
    excluded from the claim by pid AND by this flag — the flag
    leg holds even when the supervisor pid file / env var is
    lost.  (The R3 supervisor carried no flag: it ran as plain
    ``python scripts/run_mt5.py`` and matched the engine
    pattern exactly.)"""
    return SUPERVISOR_FLAG in (proc.command_line or "").split()


def _is_poller(proc: EngineProcess) -> bool:
    return ENGINE_NO_POLL_FLAG not in (proc.command_line or "")


def _fmt_created(created: datetime | None) -> str:
    if created is None:
        return "start time unknown"
    return created.strftime("%Y-%m-%d %H:%M UTC")


def _fmt_age(last_poll_at: datetime | None,
             now: datetime) -> str:
    if last_poll_at is None:
        return "no poll heartbeat"
    secs = max(0, int((now - last_poll_at).total_seconds()))
    if secs < 60:
        return f"last poll {secs}s ago"
    return f"last poll {secs // 60}m ago"


def _consumer_entry(proc: EngineProcess, own_pid: int,
                    own_created: datetime, killed: set[int],
                    yield_to: set[int], *, now: datetime,
                    heartbeats: dict | None = None,
                    takeover: set[int] | None = None) -> dict:
    """One inventory row for the startup line.

    ``code`` is the engine's own version from its poll
    heartbeat ("unknown" when it writes none — old code never
    does); ``started`` is the heartbeat's start time, else the
    process CreationDate, else None; ``answering`` is True only
    while the heartbeat is fresh; ``polls`` is the heartbeat's
    successful-poll count (0 = never polled, still starting up;
    None = no heartbeat at all); ``yielded`` is True while the
    engine has yielded getUpdates to another engine (round 8).
    """
    hb = (heartbeats or {}).get(proc.pid)
    code = hb["code"] if hb else "unknown"
    started = hb["started_at"] if hb and hb.get("started_at") \
        else proc.created
    last_poll_at = hb["last_poll_at"] if hb else None
    answering = (last_poll_at is not None
                 and (now - last_poll_at).total_seconds()
                 <= HEARTBEAT_MAX_AGE_S)
    polls = hb["polls"] if hb else None
    if proc.pid == own_pid:
        relation = "self"
    else:
        relation = ("older" if _age_cmp(proc, own_created, own_pid) < 0
                    else "newer")
    entry = {"pid": proc.pid, "kind": "engine",
             "script": ENGINE_SCRIPT,
             "created": proc.created, "started": started,
             "code": code, "last_poll_at": last_poll_at,
             "answering": answering, "polls": polls,
             "yielded": bool(hb.get("yielded")) if hb else False,
             "polling": _is_poller(proc),
             "relation": relation}
    if proc.pid in killed:
        entry["relation"] = relation + ", terminated"
    elif takeover and proc.pid in takeover:
        entry["relation"] = relation + ", terminated on takeover"
    elif proc.pid in yield_to:
        entry["relation"] = relation + ", this engine yields to it"
    return entry


def _inventory_lines(consumers: list[dict],
                     now: datetime) -> list[str]:
    """The consumer inventory, one plain-words line per consumer."""
    lines = ["consumers on this box:"]
    for c in consumers:
        if c["relation"].startswith("self"):
            who = "this process"
        else:
            who = c["relation"]
        # Round 8: a yielded engine is live but not polling — the
        # inventory must say so, or the next screenshot diagnosis
        # reads it as a deaf holder.
        state = ("yielded — not polling" if c.get("yielded")
                 else ("polling" if c["polling"] else "not polling"))
        lines.append(
            f"  engine PID {c['pid']} ({who}, {state}, "
            f"code {c['code']}, "
            f"started {_fmt_created(c['started'])}, "
            f"{_fmt_age(c['last_poll_at'], now)})")
    return lines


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


def claim_sole_poller(own_pid: int | None = None, *,
                      poll_commands: bool = True,
                      run=None, heartbeat_dir=None,
                      heartbeat_max_age_s: float = HEARTBEAT_MAX_AGE_S,
                      grace_elapsed: bool = False,
                      own_code: str | None = None) -> dict:
    """Terminate older duplicate engine pollers; return the outcome.

    Outcome: ``{"killed": [pid, ...], "still_present": [pid, ...],
    "checked": n, "yield_to": [pid, ...], "takeover": [pid, ...],
    "takeover_failed": [pid, ...], "consumers": [...],
    "note": str}``.  ``killed`` holds only PIDs verified gone by
    re-enumeration (older duplicates + deaf newer ones taken over).
    ``takeover`` is the subset of ``killed`` that was a NEWER
    poller terminated for being deaf; ``takeover_failed`` is a
    newer poller that stayed alive despite being deaf.
    ``yield_to`` holds live pollers NEWER than this process that
    are proven answering (fresh heartbeat) or too young to judge
    — the caller must not poll alongside them — and, since round 7,
    live pollers OLDER than this process with the same code (a
    fresh heartbeat, or polls==0 still starting up): an older
    engine that proves it answers is not a stale duplicate, and
    killing it aborts a live engine mid-startup.  ``consumers``
    lists every engine process on the box with pid, kind, script,
    code version, start time, last poll age, polling state and
    relation to this process.  ``note`` is plain-words lines for
    the journal + startup line.  Never raises.

    ``heartbeat_dir`` is the directory holding the poll heartbeat
    files (``mt5_poll_<pid>.json``); without it the claim cannot
    judge whether a newer poller answers and falls back to the
    old rules (yield to newer, kill older only).  ``grace_elapsed``
    is True once the caller has waited out the takeover grace
    since it yielded — only then may a newer poller with an
    unknown age be judged deaf.  ``own_code`` is this engine's
    code version (its poll heartbeat's ``code`` when None): an
    older poller running DIFFERENT code is killed even when it
    proves it answers — an upgrade (or a rollback), the
    claimant's code wins.  An older poller is therefore killable
    only when it is deaf or runs different code; a live older
    poller with the same code is yielded to, never killed.
    """
    try:
        return _claim_sole_poller(
            own_pid, poll_commands=poll_commands, run=run,
            heartbeat_dir=heartbeat_dir,
            heartbeat_max_age_s=heartbeat_max_age_s,
            grace_elapsed=grace_elapsed,
            own_code=own_code)
    except Exception as exc:  # noqa: BLE001 - claim never kills startup
        return {"killed": [], "still_present": [], "checked": 0,
                "yield_to": [], "takeover": [],
                "takeover_failed": [], "consumers": [],
                "note": f"sole-poller check failed: {exc}"}


def _claim_sole_poller(own_pid: int | None, *, poll_commands: bool,
                       run=None, heartbeat_dir=None,
                       heartbeat_max_age_s: float = HEARTBEAT_MAX_AGE_S,
                       grace_elapsed: bool = False,
                       own_code: str | None = None) -> dict:
    if not poll_commands:
        return {"killed": [], "still_present": [], "checked": 0,
                "yield_to": [], "takeover": [],
                "takeover_failed": [], "consumers": [],
                "note": "sole-poller check skipped (this engine does "
                        "not poll getUpdates)"}
    own_pid = int(own_pid if own_pid is not None else os.getpid())
    procs, err = _list_python_processes(run)
    if err:
        return {"killed": [], "still_present": [], "checked": 0,
                "yield_to": [], "takeover": [],
                "takeover_failed": [], "consumers": [],
                "note": f"sole-poller check unavailable: {err} — "
                        "another engine process may still be polling"}
    now = datetime.now(timezone.utc)
    # The supervisor (same script, never polls) is not an engine
    # process: it is never listed, yielded to, or killed — a child
    # killing its own supervisor would orphan itself and kill the
    # restart loop (2026-12-05).  The pid comes from the env first,
    # the supervisor PID file second (round 4: env-only exclusion
    # let a claim taskkill the supervisor when the var was lost).
    _sup_pid = _supervisor_pid(heartbeat_dir)
    engines = [p for p in procs
               if _is_engine_process(p) and not _is_supervisor(p)
               and p.pid != _sup_pid]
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
    # Poll heartbeats: the only evidence a duplicate answers.
    # No heartbeat dir = no evidence = old rules (never deaf).
    heartbeats: dict[int, dict | None] = {}
    if heartbeat_dir is not None:
        for p in others:
            heartbeats[p.pid] = _read_heartbeat(heartbeat_dir, p.pid)

    # The claimant's own code: the explicit parameter wins;
    # otherwise the claimant's own poll heartbeat file (round 6
    # writes it at run start, with the code) — a caller that never
    # passes it still gets the upgrade rule when its file exists.
    # A missing/torn file means deafness alone decides.
    if own_code is None and heartbeat_dir is not None:
        _own_hb = _read_heartbeat(heartbeat_dir, own_pid)
        if _own_hb:
            _own_code = _own_hb.get("code")
            if _own_code and _own_code != "unknown":
                own_code = _own_code

    def _heartbeat_fresh(pid: int) -> bool:
        hb = heartbeats.get(pid)
        if not hb or hb.get("last_poll_at") is None:
            return False
        return ((now - hb["last_poll_at"]).total_seconds()
                <= heartbeat_max_age_s)

    def _proc_age_s(proc: EngineProcess) -> float | None:
        if proc.created is None:
            return None
        return (now - proc.created).total_seconds()

    def _is_deaf(proc: EngineProcess) -> bool:
        """A newer poller with no proof it answers, past grace.

        No heartbeat dir means the claim cannot judge — never deaf
        on no evidence.  A fresh heartbeat means answering.  A
        poller younger than the grace may still be starting up.
        A poller of unknown age gets the grace only once the
        caller says it has elapsed (the standby re-check after a
        yield); a fresh starter yields provisionally instead.
        """
        if heartbeat_dir is None:
            return False
        if _heartbeat_fresh(proc.pid):
            return False
        hb = heartbeats.get(proc.pid)
        if hb is not None and hb.get("yielded"):
            # Round 8: a yielded engine does not own the poll — it
            # never answers commands by design, so its stale or
            # missing polls are not deafness. It is a live standby,
            # not a holder that holds the poll but never answers.
            # (Its file exists: the yield keeps it, marked yielded
            # — see MT5Runner._yield_getupdates_to.)
            return False
        if hb is not None and hb.get("polls") == 0:
            # Never polled: its heartbeat was written at poller
            # start and no poll has succeeded since — it is still
            # starting up (its startup claim is running, or its
            # first poll has not landed), so it cannot be
            # "holding the poll but never answering".  Process age
            # cannot decide this: warmup (minutes) exhausts the
            # 120s grace before the engine ever polls (2026-12-06:
            # the death at qm_d1).  A heartbeat with no "polls"
            # key (None) is not a 0 — it falls through to the age
            # rules below.
            return False
        age = _proc_age_s(proc)
        if age is not None and age <= TAKEOVER_GRACE_S:
            return False
        return not (age is None and not grace_elapsed)

    def _code_differs(proc: EngineProcess) -> bool:
        """This holder runs different code than the claimant: an
        upgrade (or a rollback) — the claimant's code wins. Unknown
        code (no heartbeat, or a heartbeat with no code) never
        counts as differing: a code-less holder is judged by
        deafness alone."""
        if own_code is None:
            return False
        hb = heartbeats.get(proc.pid)
        if not hb:
            return False
        code = hb.get("code")
        if not code or code == "unknown":
            return False
        return code != own_code

    def _no_heartbeat_old(proc: EngineProcess) -> bool:
        """No poll heartbeat file at all, and past the grace — or
        dateless: a stale orphan that never wrote one (the round-6
        gap — every earlier protection requires a file to exist).
        A live engine writes its run-start heartbeat in its first
        second, so a no-file engine past 120s is not starting up.
        A dateless no-file engine is killable too: PID order is
        the age proxy when the date is missing (round 1:
        test_claim_kills_dateless_duplicate_with_lower_pid), and
        with no file there is no evidence it is starting up — a
        dateless engine WITH a polls==0 file is still spared by
        _is_deaf. This also covers the no-evidence case (no
        heartbeat dir passed): the old rule killed older
        duplicates there, and the age bound keeps that while
        still sparing a young no-file starter. A no-file engine
        inside the grace is spared by age alone.
        """
        if heartbeats.get(proc.pid) is not None:
            return False
        age = _proc_age_s(proc)
        return age is None or age > TAKEOVER_GRACE_S

    def _is_yielded(proc: EngineProcess) -> bool:
        """This holder has yielded getUpdates to another engine
        (round 8: its heartbeat file says yielded). It is not
        polling — the claimant must never yield TO it (yielding to
        a non-poller leaves NOBODY answering) and must never kill
        it for deafness (see _is_deaf)."""
        hb = heartbeats.get(proc.pid)
        return bool(hb is not None and hb.get("yielded"))

    # Newer pollers: yield only to the ones proven answering or
    # too young to judge; a deaf newer poller is taken over
    # (terminated) instead of yielded to — yielding to a deaf
    # poller leaves NOBODY answering (2026-12-05: the fresh
    # engine yielded to 5844, which held the poll but never
    # answered, and both engines went silent).
    newer = [p for p in others
             if _is_poller(p)
             and _age_cmp(p, own_created, own_pid) > 0]
    older = [p for p in others
             if _is_poller(p)
             and _is_older(p, own_created, own_pid)]
    yield_to = sorted(p.pid for p in newer
                      if not _is_deaf(p) and not _is_yielded(p))
    deaf_newer = [p for p in newer if _is_deaf(p)]
    # Round 7 (2026-12-07): an older poller is killable ONLY when
    # it is deaf, runs different code, or never wrote a heartbeat
    # and is past the grace (stale orphan). The old rule killed
    # every older poller unconditionally — and a newer engine's
    # claim killed a LIVE older engine mid-startup (pid 3536, poll
    # file written once at run start with polls==0, 5631s stale,
    # killed by 4524's claim after 94 min in startup). A live
    # older poller with the same code (fresh heartbeat, polls==0
    # still starting up, or too young to judge) is not a stale
    # duplicate: it joins yield_to, so the claimant yields to it
    # instead of polling alongside it. A different-code older
    # poller is still killed even when it proves it answers — an
    # upgrade, the claimant's code wins — so a pull + restart
    # still takes over from a live old-code orphan.
    killable = [p for p in older
                if _is_deaf(p) or _code_differs(p)
                or _no_heartbeat_old(p)]
    _killable_pids = {p.pid for p in killable}
    # Round 8: a live older poller with the same code joins
    # yield_to — unless it has yielded (it is not polling, so the
    # claimant polls instead of yielding to a non-poller). A
    # yielded older engine is never killable for deafness (see
    # _is_deaf) and never has no heartbeat (the yield keeps its
    # file) — only the different-code rule can still kill it.
    yield_to = sorted(set(yield_to)
                      | {p.pid for p in older
                         if p.pid not in _killable_pids
                         and not _is_yielded(p)})
    yielded_others = sorted(p.pid for p in others
                            if _is_yielded(p))
    killed, still = terminate_processes(
        [p.pid for p in killable] + [p.pid for p in deaf_newer],
        run=run)
    killed_set = set(killed)
    still_set = set(still)
    takeover = sorted(p.pid for p in deaf_newer
                      if p.pid in killed_set)
    takeover_failed = sorted(p.pid for p in deaf_newer
                             if p.pid in still_set)
    # Every engine process on the box is a consumer candidate —
    # live is MT5 only, no other loop is listed, named or killed.
    consumers = [_consumer_entry(p, own_pid, own_created,
                                 killed_set, set(yield_to),
                                 now=now, heartbeats=heartbeats,
                                 takeover=set(takeover))
                 for p in sorted(engines,
                                 key=lambda p: (p.pid != own_pid,
                                                p.pid))]
    if takeover:
        note = ("sole-poller check: took over from deaf duplicate "
                f"engine process(es) {takeover} (no poll heartbeat "
                "— it held the poll but never answered) — "
                "terminated; this engine is now the only "
                "getUpdates poller")
    elif takeover_failed:
        note = ("sole-poller check: deaf duplicate engine "
                f"process(es) {takeover_failed} hold the poll but "
                "never answer, and could not be terminated — "
                "commands may still be stolen")
    elif killed and not still:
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
        holders = ", ".join(
            f"{c['pid']} (code {c['code']}, "
            f"started {_fmt_created(c['started'])}, "
            f"{_fmt_age(c['last_poll_at'], now)})"
            for c in consumers if c["pid"] in set(yield_to))
        # Round 7: yield_to can now hold an OLDER live poller too
        # (same code, proving it answers) — the note must not call
        # it "newer". The all-newer wording stays pinned by the
        # existing tests.
        _any_older = any(
            (c.get("relation") or "").startswith("older")
            for c in consumers if c["pid"] in set(yield_to))
        _kind = ("duplicate engine process(es)"
                 if _any_older
                 else "newer duplicate engine process(es)")
        note = (f"sole-poller check: {_kind} {holders} already "
                "polling — this engine yields and will not answer "
                "commands")
    elif yielded_others:
        # Round 8: the only other engine(s) are yielded standbys —
        # live, but not polling. This engine polls; nobody is
        # killed and nobody is yielded to.
        note = ("sole-poller check: duplicate engine process(es) "
                f"{yielded_others} already running but yielded "
                "(not polling) — this engine polls")
    elif others:
        note = ("sole-poller check: no older duplicate engine "
                "process found "
                f"({len(others)} other engine process(es) seen, "
                "none an older poller)")
    else:
        note = ("sole-poller check: this is the only engine "
                "process")
    if consumers:
        note = note + "\n" + "\n".join(_inventory_lines(consumers,
                                                        now))
    return {"killed": killed, "still_present": still,
            "checked": len(engines), "yield_to": yield_to,
            "takeover": takeover, "takeover_failed": takeover_failed,
            "consumers": consumers, "note": note}
