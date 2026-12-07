"""Start the GoldenSwing MT5 engine (MT5 = source of truth).

Windows EC2: MT5 terminal installed, logged in (demo), active.
The engine attaches to the terminal as-is — no credentials needed
when the terminal is already logged in.  Pass MT5 credentials only
when the terminal is NOT logged in (env GS_MT5_LOGIN /
GS_MT5_PASSWORD / GS_MT5_SERVER; never on the command line).

DEMO-ONLY by default: the runner refuses a REAL MT5 account unless
--allow-live is passed explicitly.

Telegram: this engine OWNS getUpdates by default (command polling
ON) — /status /report /db /trades /harvest /ticks are answered from
the MT5 journal/state.  The OANDA loop's poller must be OFF at
cutover (GS_TELEGRAM_POLL=0) — one getUpdates consumer only.  While
the OANDA loop still polls (overlap window), start with
--no-poll-commands.

Every processed tick is logged to per-day CSVs
(data/mt5_ticks_YYYYMMDD.csv) exactly as seen; every signal and fill
gets a chart PNG (data/mt5_charts/) attached to its Telegram alert.

Examples:
  python scripts/run_mt5.py                 # demo, runs forever
  python scripts/run_mt5.py --max-ticks 1000  # rehearsal: 1000 ticks
  python scripts/run_mt5.py --risk-pct 0.01   # dynamic risk sizing rule
  python scripts/run_mt5.py --no-poll-commands  # overlap: OANDA still polls
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Fate flags (2026-12-05 22:47 MST redesign): the plain command
# re-execs itself with --mt5-supervisor; the supervisor spawns
# engine children with --engine-child.  LITERALS here (and
# literals in goldenswing/execution/sole_poller.py too — neither
# file imports the other for them, because this module's top
# level is stdlib-only so the supervisor process never imports
# engine code); their agreement is pinned by
# tests/test_gs_supervisor.py::test_supervisor_flag_agrees_between_entry_and_claim.
SUPERVISOR_FLAG = "--mt5-supervisor"
ENGINE_CHILD_FLAG = "--engine-child"
# Supervisor start token (2026-12-06 19:39 UTC incident): main()
# mints a fresh token per start and the supervisor carries it on
# its command line as `--supervisor-token <12 hex>`. A supervisor
# row carrying THIS start's token is this start's own process
# family (the Windows os.execv handover briefly shows two
# supervisor-flagged rows under different pids); pid-equality
# alone cannot see the second one, the token can. A row with a
# DIFFERENT token is a genuinely different start; a row with NO
# token is an older build (pre-token) — also a different start,
# never self-family.
SUPERVISOR_TOKEN_FLAG = "--supervisor-token"
# Enumeration retry: a table without our own row raced our own
# start and is partial by construction — re-enumerate this many
# times (0.5s apart) before deciding on it.
_SUPERVISOR_ENUM_ATTEMPTS = 3
_SUPERVISOR_ENUM_RETRY_DELAY = 0.5
# Takeover bound: after this many takeovers in one check
# something is respawning supervisors — stop taking over and
# yield LOUD instead of spinning.
_MAX_TAKEOVERS_PER_CHECK = 5
# Supervisor pid file name (same literal in sole_poller.py).
_SUPERVISOR_PID_FILE = "mt5_SUPERVISOR"
_SUPERVISOR_PID_ENV = "GS_MT5_SUPERVISOR_PID"
_SUPERVISOR_GIVE_UP_RAPID = 5
_SUPERVISOR_RAPID_SECONDS = 120.0

#: Cached short git HEAD for _engine_code_version (None = unlooked).
_ENGINE_CODE_VERSION_CACHE: str | None = None


def _resolve_symbol(args_symbol: str | None, environ) -> tuple[str, bool]:
    """CLI/env -> (symbol, explicit).

    Explicit = passed on the command line OR set via GS_SYMBOL.
    Only a non-explicit (default) symbol gets auto-detect fallback.
    """
    explicit = args_symbol is not None or "GS_SYMBOL" in environ
    symbol = args_symbol or environ.get("GS_SYMBOL") or "XAUUSD"
    return symbol, explicit


def _engine_code_version() -> str:
    """Short git HEAD of this checkout, or "unknown".

    Stdlib-only mirror of goldenswing.execution.mt5_runner
    ._code_version: this module's top level must never import
    engine code (the supervisor process must not import the
    runner/feed/executor — see the note at the top), so the lookup
    lives here too. Their agreement is pinned by
    tests/test_gs_engine_death_killer3.py. Best-effort, cached,
    never raises (a missing git binary or a non-checkout install
    says "unknown").

    Why it exists (2026-12-07 round 3): the box ran stale code
    after a ship and nothing on screen could say which code it
    WAS on — the claim line and the gate warning were both absent
    before warmup qm_d1, which is impossible on daa2ab01 with
    polling on. The version line makes the next screenshot settle
    it in one glance.
    """
    global _ENGINE_CODE_VERSION_CACHE
    if _ENGINE_CODE_VERSION_CACHE is not None:
        return _ENGINE_CODE_VERSION_CACHE
    head = "unknown"
    try:
        root = Path(__file__).resolve().parent.parent
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=root, capture_output=True, text=True,
                             timeout=5, check=False)
        if res.returncode == 0 and res.stdout.strip():
            head = res.stdout.strip()
    except Exception:  # noqa: BLE001 - best-effort marker
        head = "unknown"
    _ENGINE_CODE_VERSION_CACHE = head
    return head


def _dotenv_path() -> Path:
    """Repo-root .env path (computed from __file__ at call time so
    tests can monkeypatch __file__)."""
    return Path(__file__).resolve().parent.parent / ".env"


def _load_dotenv() -> int:
    """Load GoldenSwing env vars from a repo-root .env (if present).

    Fresh PowerShell sessions lose $env:GS_* exports — without them
    the engine starts with NO Telegram sender and every ping +
    command reply is silently dropped.  A .env next to the repo
    restores them.  Never overrides vars already in the environment
    (explicit env wins); only GS_*/MT5_* keys are loaded, nothing
    else from the file is trusted.  Returns the number loaded.
    """
    env_path = _dotenv_path()
    if not env_path.is_file():
        return 0
    loaded = 0
    try:
        # utf-8-sig: Windows Notepad saves .env as UTF-8 WITH BOM by
        # default — a bare utf-8 read leaves "\ufeff" on the first
        # line's key, which then fails the GS_/MT5_ prefix check and
        # is silently skipped.  The BOM bug meant a .env whose FIRST
        # line held a Telegram key loaded nothing for that key, and
        # the engine reported "not configured" even though .env had
        # it.  utf-8-sig strips the BOM when present and behaves
        # like utf-8 otherwise.
        text = env_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, _, val = line.partition("=")
        key = key.strip()
        if not key.startswith(("GS_", "MT5_")):
            continue
        if key in os.environ:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        os.environ[key] = val
        loaded += 1
    if loaded:
        print(f"MT5 startup: loaded {loaded} var(s) from {env_path} "
              "(explicit env wins)", flush=True)
    return loaded


def _missing_telegram_vars(environ=None) -> list[str]:
    """Which Telegram vars are absent from the process environment."""
    env = os.environ if environ is None else environ
    return [v for v in ("GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID")
            if not env.get(v)]


def _telegram_not_configured_text(*, dotenv_path: Path,
                                  dotenv_existed: bool,
                                  dotenv_loaded: int,
                                  missing: list[str]) -> str:
    """Accurate 'not configured' warning.

    The old message stated a flat persistent fact ("not configured")
    which contradicted the owner's evidence: notifications + commands
    worked yesterday.  The truth is session-scoped — $env: exports
    live only in the PowerShell session that set them — so the
    message must say WHERE it looked, WHAT is missing, and WHY
    yesterday worked while today does not.  Never used when a
    sender exists (callers check that first).
    """
    if dotenv_existed:
        dotenv_status = (
            f"found, loaded {dotenv_loaded} var(s), but the Telegram "
            "keys are still missing"
            if dotenv_loaded else
            "found, but it holds no loadable GS_TELEGRAM_* keys")
    else:
        dotenv_status = "not found"
    return (
        "MT5 startup: WARNING: Telegram sender NOT configured in "
        "THIS session — startup pings + command replies will NOT "
        "reach Telegram.\n"
        "MT5 startup: checked process environment + repo-root .env "
        f"at {dotenv_path} ({dotenv_status}).\n"
        "MT5 startup: missing: " + ", ".join(missing) + ".\n"
        "MT5 startup: why yesterday worked: $env:GS_TELEGRAM_* "
        "exports live only in the PowerShell session that set "
        "them — a fresh PowerShell starts without them. "
        "Yesterday's session had them exported; this session "
        "does not.\n"
        "MT5 startup: fix: put GS_TELEGRAM_BOT_TOKEN and "
        f"GS_TELEGRAM_CHAT_ID in {dotenv_path} and restart — "
        ".env persists across sessions.")


def _telegram_outbox_text() -> str:
    """Sender exists but cannot reach Telegram (outbox-only).

    Happens when GS_TELEGRAM_CHAT_ID is set but the bot token is
    missing: a sender IS built, so no 'not configured' warning
    fires, yet every send reports delivered=False.  Without this
    the engine looks configured while staying mute — the opposite
    false claim to the not-configured one.
    """
    return (
        "MT5 startup: WARNING: Telegram sender is outbox-only "
        "(GS_TELEGRAM_CHAT_ID is set but GS_TELEGRAM_BOT_TOKEN "
        "is missing) — pings will NOT reach Telegram. Set "
        "GS_TELEGRAM_BOT_TOKEN in the environment (or a "
        "repo-root .env) and restart.")


def _run_with_restart(runner, max_ticks, *, sleep_fn=None,
                      max_restarts=None):
    """Run the engine until it stops cleanly, restarting it after
    any crash (2026-12-05 death fix: the engine must not die and
    STAY dead — a Python-exception death restarts the engine by
    itself, with a growing backoff).

    The death is named for the next run's startup ping
    (``runner._last_death``) and journaled, so the owner hears the
    cause in chat when the engine comes back.  A deliberate stop
    (KeyboardInterrupt — BaseException, not Exception)
    is NOT restarted: the owner stopping the engine stays stopped.
    A SystemExit out of run() IS restarted: nothing in the engine
    path raises it deliberately, so a code path calling sys.exit()
    is a bug, not a stop — and the old loop treated it as a clean
    exit (2026-12-05: the engine exited mid-warmup looking clean,
    prompt back, no relaunch).  ``max_restarts`` bounds the loop
    (test hook; None = unbounded in production).  Returns the
    clean-stop stats.
    """
    if sleep_fn is None:
        sleep_fn = time.sleep
    backoff = 5.0
    restarts = 0
    while True:
        try:
            return runner.run(max_ticks=max_ticks)
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # restart, not swallow
            # SystemExit lands here (KeyboardInterrupt is re-raised
            # above).  A SystemExit from inside run() is code
            # calling sys.exit() — a bug, never a deliberate stop.
            death = f"{type(exc).__name__}: {exc}"
            print(f"MT5 engine died: {death} — restarting in "
                  f"{backoff:.0f}s", flush=True)
            try:
                runner.journal.log_note(
                    f"mt5: engine died, restarting: {death}")
            except Exception:  # noqa: BLE001, S110 - best-effort
                pass
            runner._last_death = death
            restarts += 1
            if max_restarts is not None and restarts > max_restarts:
                raise
            sleep_fn(backoff)
            backoff = min(backoff * 2, 60.0)


def _enable_faulthandler(journal_dir: Path) -> None:
    """Dump a Python traceback to mt5_FAULT.log on a native
    segfault (faulthandler): the next hard kill then arrives with
    evidence instead of a mystery.  Best-effort, never raises;
    the file stays open for the process lifetime (module ref)."""
    with contextlib.suppress(Exception):  # best-effort, never raises
        import faulthandler

        fh = open(journal_dir / "mt5_FAULT.log", "a",  # noqa: SIM115
                  encoding="utf-8")
        faulthandler.enable(file=fh)
        globals()["_FAULT_LOG_HANDLE"] = fh


# ---------------------------------------------------------------
# Fate-separated supervisor (2026-12-05 22:47 MST redesign).
#
# The owner pulled GS main 71d6a3d2, restarted, and the engine
# died at warmup qm_d1 AGAIN — but the supervisor did NOT revive
# it: the console shows "starting engine (attempt 1)" and NO
# attempt 2.  The supervisor process itself exited after the
# single child death.  Verified fate-sharing facts:
# - The R3 supervisor ran IN-PROCESS as plain
#   ``python scripts/run_mt5.py`` with NO distinguishing flag —
#   to any process-matcher it looked exactly like a plain
#   engine run.
# - It read mt5_DEATH / mt5_STOPPED after the child exited with
#   NO check that the marker was written during THIS child's
#   lifetime — a stale marker could misclassify the death, and
#   it overwrote DEATH only when it read None, so a stale
#   marker persisted and was re-read as every later death's
#   marker.
# - Give-up cannot explain attempt 1 (rapid 0->1, needs 5) —
#   so the exit came from a stop/clean/deliberate return, a
#   supervisor crash, or an external kill.  This loop does not
#   guess: every exit path is provably correct instead.
#
# The supervisor is a MINIMAL process: stdlib only, never
# imports engine code (no runner, feed, executor, Telegram,
# claim participation).  Spawn -> wait -> name the death ->
# restart.  It returns without restarting ONLY on (a) owner
# Ctrl+C, (b) a deliberate-stop marker written during THIS
# child's lifetime, or (c) real give-up after N consecutive
# rapid child deaths, counted only on child exits, LOUD.
# Every other child exit restarts.
# ---------------------------------------------------------------


def _default_spawn(argv, env=None):
    """Thin subprocess.Popen wrapper (injection seam for tests)."""
    return subprocess.Popen(argv, env=env)


def _journal_dir_from_argv(argv) -> Path:
    """Journal dir from the engine argv (--journal), else the
    repo-root data/ dir."""
    for i, arg in enumerate(argv):
        if arg == "--journal" and i + 1 < len(argv):
            return Path(argv[i + 1]).expanduser().resolve().parent
        if arg.startswith("--journal="):
            return Path(arg.split("=", 1)[1]).expanduser().resolve().parent
    return Path(__file__).resolve().parent.parent / "data"


def _write_supervisor_pid_file(pid_file: Path, run_id: str,
                               started_iso: str) -> None:
    """Write mt5_SUPERVISOR (the supervisor's own pid) atomically
    next to the journal, so the claim can exclude it by pid even
    when the env var is lost.  Best-effort: on failure the env
    var still carries the pid — print LOUD and continue."""
    try:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"pid": os.getpid(), "run_id": run_id,
                              "started_at": started_iso})
        tmp = pid_file.with_suffix(".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, pid_file)
    except OSError as exc:
        print(f"MT5 supervisor: WARNING: could not write "
              f"{pid_file}: {exc}", flush=True)


def _remove_supervisor_pid_file(pid_file: Path) -> None:
    with contextlib.suppress(OSError):
        pid_file.unlink(missing_ok=True)


def _append_supervisor_log(journal_dir: Path, text: str) -> None:
    """One line in mt5_SUPERVISOR.log (the restart history).
    Best-effort, never raises."""
    with contextlib.suppress(OSError):
        stamp = datetime.now(timezone.utc).isoformat()
        with open(journal_dir / "mt5_SUPERVISOR.log", "a",
                  encoding="utf-8") as fh:
            fh.write(f"{stamp} {text}\n")


def _describe_returncode(rc) -> str:
    """Name a child exit: exit code, POSIX signal, or Windows
    NTSTATUS — never a bare number."""
    if rc is None:
        return "still running (no exit code)"
    if rc == 0:
        return "exit 0 (clean — but no deliberate-stop marker)"
    if rc in (-1073741819, -1073740791, -1073741571):
        names = {-1073741819: "segfault (STATUS_ACCESS_VIOLATION)",
                 -1073740791: "stack buffer overrun "
                             "(STATUS_STACK_BUFFER_OVERRUN)",
                 -1073741571: "stack overflow (STATUS_STACK_OVERFLOW)"}
        return f"exit {rc} {names[rc]}"
    if rc < 0:
        try:
            return f"signal {-rc} ({signal.Signals(-rc).name})"
        except ValueError:
            return f"signal {-rc} (unknown signal)"
    return f"exit {rc}"


def _read_process_heartbeat(journal_dir: Path) -> dict | None:
    """mt5_HEARTBEAT as a dict (pid, run_id, code, phase, ...),
    or None when missing/torn. Best-effort, never raises."""
    try:
        data = json.loads(
            (Path(journal_dir) / "mt5_HEARTBEAT").read_text(
                encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_heartbeat_phase(journal_dir: Path) -> str | None:
    """The phase the child died in, from mt5_HEARTBEAT
    (best-effort — a missing/torn heartbeat is no phase)."""
    data = _read_process_heartbeat(journal_dir)
    if isinstance(data, dict):
        phase = data.get("phase")
        return str(phase) if phase else None
    return None


def _read_poll_heartbeat_files(journal_dir: Path) -> list[dict]:
    """Every mt5_poll_<pid>.json in the journal dir, parsed
    best-effort: {pid, code, started_at, last_poll_at,
    last_poll_age_s, polls, yielded} — who holds the poll, and how
    recently each holder proved it answers. A torn file reads as
    missing. Sorted by pid. Never raises."""
    try:
        paths = sorted(Path(journal_dir).glob("mt5_poll_*.json"))
    except OSError:
        return []
    now = time.time()
    holders: list[dict] = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        try:
            pid = int(data.get("pid") or 0)
        except (TypeError, ValueError):
            continue
        if not pid:
            continue
        last_poll_at = data.get("last_poll_at")
        age = None
        if isinstance(last_poll_at, (int, float)):
            age = now - float(last_poll_at)
        elif isinstance(last_poll_at, str):
            try:
                parsed = datetime.fromisoformat(last_poll_at)
            except ValueError:
                parsed = None
            if parsed is not None:
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                age = now - parsed.timestamp()
        holders.append({
            "pid": pid,
            "code": str(data.get("code") or "unknown"),
            "started_at": data.get("started_at"),
            "last_poll_at": last_poll_at,
            "last_poll_age_s": (round(age, 1)
                                if age is not None else None),
            "polls": data.get("polls"),
            "yielded": bool(data.get("yielded"))})
    return sorted(holders, key=lambda h: h["pid"])


def _read_fresh_marker(journal_dir: Path, name: str,
                       since_wall_ts: float) -> str | None:
    """A marker file's text, ONLY when it was written during
    this child's lifetime (mtime >= child start, STRICT — a
    stale marker is NEVER honored: the R3 supervisor read
    mt5_DEATH / mt5_STOPPED with no lifetime check)."""
    path = journal_dir / name
    try:
        if path.stat().st_mtime < since_wall_ts:
            return None
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _deliberate_stop_reason(journal_dir: Path,
                            child_start: float) -> str | None:
    """Why this child's exit is a DELIBERATE stop (never
    restarted), or None.  Only markers written during THIS
    child's lifetime count — a stale marker is never honored."""
    stopped = _read_fresh_marker(journal_dir, "mt5_STOPPED",
                                 child_start)
    if stopped is not None:
        return f"clean stop (mt5_STOPPED): {stopped.strip()}"
    death = _read_fresh_marker(journal_dir, "mt5_DEATH", child_start)
    if death is not None:
        lowered = death.lower()
        if "kill switch" in lowered or "keyboardinterrupt" in lowered:
            return f"deliberate stop (mt5_DEATH): {death.strip()}"
    return None


def _send_supervisor_alert(text: str) -> None:
    """Telegram alert for the give-up (stdlib urllib POST).
    Best-effort: no token/chat configured = silent no-op;
    any failure is swallowed — the alert must never kill the
    supervisor."""
    token = os.environ.get("GS_TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("GS_TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return
    try:
        import urllib.parse
        import urllib.request

        data = urllib.parse.urlencode(
            {"chat_id": chat_id, "text": text}).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=data)
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception:  # noqa: BLE001, S110 - best-effort
        pass


def _supervisor_give_up(journal_dir: Path, named: str,
                        alert_fn) -> int:
    """Real give-up after N consecutive rapid child deaths:
    LOUD on every channel (death marker + console + Telegram
    alert), then return 1.  The marker is overwritten with the
    give-up text (a stale marker never survives as the next
    death's story)."""
    stamp = datetime.now(timezone.utc).isoformat()
    text = (f"MT5 supervisor: GIVING UP after "
            f"{_SUPERVISOR_GIVE_UP_RAPID} consecutive rapid "
            f"engine deaths: {named}")
    print(f"MT5 supervisor: {text}", flush=True)
    with contextlib.suppress(OSError):
        (journal_dir / "mt5_DEATH").write_text(
            f"{stamp} {text}\n", encoding="utf-8")
    with contextlib.suppress(Exception):  # never raises
        alert_fn(text)
    return 1


def _wait_interruptible(proc, sleep_fn):
    """Wait for the child, polling in sleep_fn slices so owner
    Ctrl+C (KeyboardInterrupt) propagates instead of being
    swallowed by a blocking wait."""
    while True:
        rc = proc.poll()
        if rc is not None:
            return rc
        sleep_fn(0.25)


def _terminate_proc(proc) -> None:
    """SIGTERM, brief poll-wait, SIGKILL if lingering.
    Never raises — including on KeyboardInterrupt: this runs
    while the supervisor is already handling the owner's
    Ctrl+C, and a second interrupt in the child must not
    escape as an uncaught supervisor crash (a KeyboardInterrupt
    is a BaseException, not an Exception, so the guards here
    catch BaseException)."""
    with contextlib.suppress(BaseException):  # best-effort
        proc.terminate()
    for _ in range(20):
        try:
            if proc.poll() is not None:
                return
        except BaseException:  # noqa: BLE001 - never raises
            return
        time.sleep(0.05)
    with contextlib.suppress(BaseException):  # best-effort
        proc.kill()


# ---------------------------------------------------------------
# Supervisor field-clear + death snapshots (2026-12-06).
#
# The owner pulled 46dae80f, restarted, and the engine died at
# warmup qm_d1 AGAIN — attempts 4 and 5, exit 1, phase startup, no
# traceback, no death marker. The trace proves the shape: the death
# bypasses Python (taskkill from ANOTHER engine process); the new
# engine's claim runs on the poller thread concurrent with warmup,
# and its synchronous fallback runs only AFTER warmup — so a death
# at warmup qm_d1 happens before any claim can clear the stale
# engine. The stale engine kills each attempt in turn, via the
# yielded-standby stale-update peek (frozen offset — heartbeat
# blind) or the deaf takeover of a dateless engine.
#
# The supervisor therefore clears the field BEFORE spawning
# attempt 1 and snapshots the run_mt5.py process table on EVERY
# child death. Same enumeration approach as sole_poller.py
# (PowerShell CIM JSON, wmic CSV fallback, taskkill /F) — kept as
# a compact supervisor-scoped copy because the supervisor must
# never import engine code (importing goldenswing.execution pulls
# the whole layer in via its package __init__); the command shapes
# and the engine-script literal are pinned equal to sole_poller's
# by tests/test_gs_supervisor_field_clear.py.
# ---------------------------------------------------------------

_ENGINE_SCRIPT = "run_mt5.py"
_SUPERVISOR_ALREADY_RUNNING = 2
# Supervisor TAKEOVER (2026-12-06 incident): a supervisor older
# than this many seconds is a PREVIOUS session — clearly stale —
# and the new supervisor terminates it instead of yielding to it
# forever. Within the window it is a genuine simultaneous start
# and the older-wins rule still decides. See
# _decide_other_supervisor.
_SUPERVISOR_TAKEOVER_STALE_SECONDS = 60.0
#: Seconds a same-token supervisor row must persist across a
#: re-enumeration before it counts as a genuine second supervisor
#: (round 8, 2026-12-07): the Windows execv handover phantom exits
#: within seconds, so a row still present after this sleep is not
#: our own handover — it is a real second supervisor sharing our
#: token (the snapshot: two supervisors, same token, 10+ minutes).
#: See _resolve_other_supervisor.
_SUPERVISOR_HANDOVER_CONFIRM_S = 5.0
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
class _ProcRow:
    """One python.exe row from the process table (supervisor view)."""
    pid: int
    command_line: str
    created: datetime | None  # None = CreationDate unavailable


def _parse_sup_cim_datetime(raw: str | None) -> datetime | None:
    """WMI CreationDate -> aware dt (same two shapes as sole_poller:
    the WMI string ``20261203120000.000000+000`` and PowerShell's
    ``/Date(<ms>)/``). None when missing/unparseable — a dateless
    row is still orderable by pid (see _age_cmp_row)."""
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


def _parse_cim_json_rows(text: str) -> list[_ProcRow]:
    """Parse ConvertTo-Json output: one object, a list, or nothing."""
    try:
        data = json.loads(text or "")
    except Exception:  # noqa: BLE001 - unparseable table = no rows
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    out: list[_ProcRow] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        try:
            pid = int(row.get("ProcessId"))
        except (TypeError, ValueError):
            continue
        out.append(_ProcRow(
            pid=pid,
            command_line=str(row.get("CommandLine") or ""),
            created=_parse_sup_cim_datetime(row.get("CreationDate"))))
    return out


def _parse_wmic_csv_rows(text: str) -> list[_ProcRow]:
    """Parse wmic /FORMAT:CSV output (header Node,CommandLine,
    CreationDate,ProcessId; CommandLine may itself contain commas)."""
    import csv as _csv
    import io as _io

    out: list[_ProcRow] = []
    try:
        rows = list(_csv.reader(_io.StringIO(text or "")))
    except Exception:  # noqa: BLE001 - unparseable table = no rows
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
        out.append(_ProcRow(
            pid=pid,
            command_line=str(row[i_cmd] or ""),
            created=_parse_sup_cim_datetime(row[i_created])))
    return out


def _default_proc_run(argv: list[str]):
    return subprocess.run(argv, capture_output=True, text=True,
                          timeout=30, check=False)


def _merge_proc_rows(primary, secondary):
    """Union of two process tables by pid: primary wins on
    conflicts; a row only in secondary still counts. A row a
    source MISSES is not a row that does not exist — the 19:39
    UTC incident's CIM table missed an 8h-old supervisor wmic
    saw, so the union is the table every decision runs on."""
    by_pid = {r.pid: r for r in primary}
    for r in secondary:
        if r.pid not in by_pid:
            by_pid[r.pid] = r
    return sorted(by_pid.values(), key=lambda r: r.pid)


def _list_wmic_processes(run):
    """wmic CSV rows only, or ([], reason). Best-effort: a dead
    wmic is an empty table, never an exception."""
    try:
        res = run(_WMIC_LIST)
        procs = _parse_wmic_csv_rows(getattr(res, "stdout", "") or "")
        if procs or getattr(res, "returncode", 1) == 0:
            return procs, ""
    except Exception as exc:  # noqa: BLE001 - report, never raise
        return [], f"wmic enumeration failed: {exc}"
    return [], "wmic enumeration returned nothing usable"


def _list_python_processes(run=None) -> tuple[list[_ProcRow], str]:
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
    table."""
    run = run or _default_proc_run
    if os.name != "nt" and run is _default_proc_run:
        return [], "process table is Windows-only (not Windows)"
    rows: list[_ProcRow] = []
    errors: list[str] = []
    try:
        res = run(_PS_LIST)
        cim = _parse_cim_json_rows(getattr(res, "stdout", "") or "")
        if cim or getattr(res, "returncode", 1) == 0:
            rows = cim
        else:
            errors.append(
                "powershell enumeration returned nothing usable")
    except Exception as exc:  # noqa: BLE001 - fall through to wmic
        errors.append(f"powershell enumeration failed: {exc}")
    wmic_rows, wmic_err = _list_wmic_processes(run)
    rows = _merge_proc_rows(rows, wmic_rows)
    if rows:
        return rows, ""
    if wmic_err:
        errors.append(wmic_err)
    if errors:
        return [], "; ".join(errors)
    return [], ("powershell enumeration returned nothing usable; "
                "wmic fallback returned nothing usable")


def _pid_still_present(pid, run) -> bool:
    """True when the pid is in the CIM table OR the wmic table —
    a kill is only 'verified gone' when NEITHER source shows it.
    One source can miss a live process (the 19:39 UTC partial
    table), so a CIM-only absence is not proof of death."""
    rows, _ = _list_python_processes(run)
    return any(r.pid == pid for r in rows)


def _terminate_pids(pids, run) -> tuple[list[int], list[int]]:
    """taskkill each pid, verified gone by re-enumeration.
    Returns (killed, still_present). Never raises: a refused kill
    is a still-present entry, never an exception."""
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
        if _pid_still_present(pid, run):
            still.append(pid)
        else:
            killed.append(pid)
    return killed, still


def _is_supervisor_row(row: _ProcRow) -> bool:
    return SUPERVISOR_FLAG in (row.command_line or "").split()


def _is_engine_row(row: _ProcRow) -> bool:
    return _ENGINE_SCRIPT in (row.command_line or "")


def _fmt_row_started(created: datetime | None) -> str:
    if created is None:
        return "start time unknown"
    return created.strftime("%Y-%m-%d %H:%M UTC")


def _fmt_proc_row(row: _ProcRow) -> str:
    return (f"pid {row.pid} (started "
            f"{_fmt_row_started(row.created)}; "
            f"{row.command_line})")


def _age_cmp_row(row: _ProcRow, own_created: datetime,
                 own_pid: int) -> int:
    """-1 when ``row`` is older than this process, +1 when newer.
    CreationDate, PID as tie-break; a missing CreationDate falls
    back to PID order (PIDs increase within a boot session) — the
    same rule as sole_poller._age_cmp, so a dateless process is
    ordered instead of silently left alone."""
    if row.created is not None:
        mine = (row.created, row.pid)
        theirs = (own_created, own_pid)
        return -1 if mine < theirs else (1 if mine > theirs else 0)
    return -1 if row.pid < own_pid else (1 if row.pid > own_pid
                                         else 0)


def _journal_file_from_argv(argv, journal_dir: Path) -> Path:
    """The journal FILE: the --journal argv value when present,
    else <journal_dir>/mt5_journal.jsonl (MT5RunnerConfig default).
    Mirrors _journal_dir_from_argv."""
    for i, arg in enumerate(argv):
        if arg == "--journal" and i + 1 < len(argv):
            return Path(argv[i + 1]).expanduser().resolve()
        if arg.startswith("--journal="):
            return Path(arg.split("=", 1)[1]).expanduser().resolve()
    return Path(journal_dir) / "mt5_journal.jsonl"


def _append_journal_record(journal_file: Path, record: dict) -> None:
    """One JSON line in the journal file (best-effort, never
    raises). Consumers filter by record type, so the supervisor's
    types are ignored by existing readers; a torn line reads as
    missing, never as a crash."""
    with contextlib.suppress(OSError):
        stamp = datetime.now(timezone.utc).isoformat()
        payload = {"ts": stamp, **record}
        with open(journal_file, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload) + "\n")


def _snapshot_process_table(journal_dir: Path, journal_file: Path,
                            *, run, attempt: int | None = None,
                            death: str | None = None,
                            child_pid: int | None = None
                            ) -> list[_ProcRow]:
    """Snapshot the run_mt5.py process table into the supervisor
    log + journal AND the console. Best-effort, never raises: an
    unreadable table is one log line, never a broken restart.
    Returns the rows (the test seam — production ignores them).
    The snapshot also names WHO HOLDS THE POLL (the poll heartbeat
    files), the dead child's last process heartbeat (phase / run
    id) and the dead child's own poll heartbeat — so an exit 1 with
    no traceback names its killer instead of staying a mystery
    (2026-12-06: the death at qm_d1). The console mirror is the
    point (2026-12-07 round 5): the log alone was never read — the
    owner screenshots the console, so the snapshot must be on the
    console too, same text both places. Round 6: the process
    heartbeat is pid-checked against the child (mt5_HEARTBEAT is a
    single shared file, last writer wins — a mismatch names the
    other engine instead of misattributing its heartbeat to the
    dead child), and holder lines mark live vs stale (a holder is
    a file, not a process)."""
    def _emit(text: str) -> None:
        """One snapshot line to the supervisor log AND the console.

        Same text both places, so log and console agree line for
        line. Best-effort: a failed print never breaks the restart
        loop.
        """
        _append_supervisor_log(journal_dir, text)
        try:
            print(f"MT5 supervisor: {text}", flush=True)
        except Exception:  # noqa: BLE001, S110 - console is best-effort
            pass

    rows, err = _list_python_processes(run)
    if err:
        _emit(f"death snapshot unavailable: {err}")
        return []
    field = [r for r in rows
             if _is_engine_row(r) or _is_supervisor_row(r)]
    head = "death snapshot"
    if attempt is not None:
        head += f" (attempt {attempt}"
        if death is not None:
            head += f", {death}"
        head += ")"
    head += f": {len(field)} run_mt5.py process(es)"
    n_sup = sum(1 for r in field if _is_supervisor_row(r))
    head += (f" ({n_sup} supervisor(s), "
             f"{len(field) - n_sup} engine(s))")
    _emit(head)
    for row in sorted(field, key=lambda r: r.pid):
        kind = ("supervisor" if _is_supervisor_row(row)
                else "engine")
        _emit(f"  snapshot: {kind} {_fmt_proc_row(row)}")
    holders = _read_poll_heartbeat_files(journal_dir)
    live_pids = {r.pid for r in field}
    if holders:
        for h in holders:
            age = h["last_poll_age_s"]
            age_txt = (f"last poll {age:.0f}s ago"
                       if age is not None else "last poll unknown")
            # Round 6: a holder is a FILE, not a process — say whether
            # the pid is a live process or a stale record, and when the
            # holder started, so the next screenshot can tell a live
            # engine from a dead record (2026-12-07: ~30 files, no way
            # to tell which were alive).
            state = ("live" if h["pid"] in live_pids
                     else "stale — pid not in process table")
            started = h.get("started_at")
            started_txt = (f", started {started}"
                           if started else "")
            _emit(f"  snapshot: poll held by pid {h['pid']} "
                  f"(code {h['code']}, {age_txt}, "
                  f"{h['polls']} polls, {state}{started_txt})")
    else:
        _emit("  snapshot: no poll heartbeat files "
              "(nobody holds the poll)")
    child_hb = _read_process_heartbeat(journal_dir)
    try:
        hb_pid_matches = (child_hb is not None
                          and child_pid is not None
                          and int(child_hb.get("pid")) == int(child_pid))
    except (TypeError, ValueError):
        hb_pid_matches = False
    if child_hb is not None and (child_pid is None or hb_pid_matches):
        _emit(f"  snapshot: child last heartbeat: phase "
              f"{child_hb.get('phase')}, run "
              f"{child_hb.get('run_id')}, pid "
              f"{child_hb.get('pid')}, last beat "
              f"{child_hb.get('last_beat_iso')}")
    elif child_hb is not None:
        # Round 6: mt5_HEARTBEAT is a SINGLE shared file (last writer
        # wins) — when it belongs to another live engine, printing it
        # as the child's misattributes a live engine's heartbeat to
        # the dead child (2026-12-07: pid 3836's fresh heartbeat read
        # as the dead 5508's). Name the mismatch instead.
        _emit(f"  snapshot: child last heartbeat: none for pid "
              f"{child_pid} (shared mt5_HEARTBEAT shows pid "
              f"{child_hb.get('pid')}, run "
              f"{child_hb.get('run_id')}, phase "
              f"{child_hb.get('phase')} — another live engine "
              f"overwrote it)")
    elif child_pid is not None:
        _emit(f"  snapshot: child last heartbeat: none for pid "
              f"{child_pid} (no mt5_HEARTBEAT file)")
    child_poll = None
    if child_pid is not None:
        child_poll = next(
            (h for h in holders if h["pid"] == child_pid), None)
    if child_poll is not None:
        _emit(f"  snapshot: child poll heartbeat: pid "
              f"{child_poll['pid']} (code {child_poll['code']}, "
              f"last poll {child_poll['last_poll_age_s']}s ago, "
              f"{child_poll['polls']} polls)")
    elif child_pid is not None:
        # A missing child heartbeat is evidence, not a skipped
        # detail: the heartbeat was never written, was removed on
        # yield, or the write itself is failing — each points at
        # a different killer, so the absence is named LOUD.
        _emit(f"  snapshot: child poll heartbeat: none for pid "
              f"{child_pid}")
    _append_journal_record(journal_file, {
        "type": "supervisor_death_snapshot",
        "attempt": attempt,
        "death": death,
        "processes": [
            {"pid": r.pid, "cmdline": r.command_line,
             "started": (r.created.isoformat()
                         if r.created is not None else None)}
            for r in sorted(field, key=lambda r: r.pid)],
        "poll_holders": holders,
        "child_heartbeat": child_hb,
        "child_poll_heartbeat": child_poll})
    return field


def _is_self_row(row: _ProcRow, own_pid: int) -> bool:
    """This row IS this supervisor (same kernel pid). The one
    predicate every 'another process' filter uses — a row with
    our own pid can never be another supervisor, a kill
    candidate, or a stale engine."""
    return row.pid == own_pid


def _supervisor_token_of(cmdline: str) -> str | None:
    """The --supervisor-token value in a cmdline, or None.

    Both forms: ``--supervisor-token <hex>`` and
    ``--supervisor-token=<hex>``. A supervisor row without the
    flag is an older build (pre-token) — it has no token, never
    a match."""
    parts = (cmdline or "").split()
    for i, part in enumerate(parts):
        if part == SUPERVISOR_TOKEN_FLAG and i + 1 < len(parts):
            return parts[i + 1]
        if part.startswith(SUPERVISOR_TOKEN_FLAG + "="):
            return part.split("=", 1)[1]
    return None


def _is_self_family_row(row: _ProcRow, own_pid: int,
                        own_token: str | None, *,
                        exempt_same_token: bool = True) -> bool:
    """This row IS this supervisor's own start: same kernel pid,
    or the same start token on its command line. The token covers
    the Windows execv handover — os.execv spawns a NEW pid while
    the old one exits, so one start can briefly show two
    supervisor-flagged rows under different pids; pid-equality
    alone cannot see the second one, the token can. A row with a
    DIFFERENT token is a genuinely different start; a row with NO
    token is an older build (pre-token) — also a different start,
    never self-family. Round 8: the token leg applies only while
    ``exempt_same_token`` is True — a same-token row that PERSISTS
    across a confirmation re-enumeration is a genuine second
    supervisor, not the handover phantom, and resolves as one
    once the caller passes ``exempt_same_token=False``."""
    if row.pid == own_pid:
        return True
    if not exempt_same_token:
        return False
    if own_token is None:
        return False
    return _supervisor_token_of(row.command_line) == own_token


def _extract_supervisor_token(argv):
    """(token, stripped_argv): the --supervisor-token value in
    this supervisor's argv (first occurrence wins), and argv
    with EVERY token flag (+ its value) removed — the engine
    child never sees the token, so its command line stays the
    plain engine shape. No flag present -> (None, argv)."""
    token = None
    stripped: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == SUPERVISOR_TOKEN_FLAG:
            # Two-token form: the value follows unless it looks
            # like another flag (a bare flag carries no value).
            if (token is None and i + 1 < len(argv)
                    and not argv[i + 1].startswith("-")):
                token = argv[i + 1]
                i += 2
            else:
                i += 1
            continue
        if arg.startswith(SUPERVISOR_TOKEN_FLAG + "="):
            if token is None:
                token = arg.split("=", 1)[1]
            i += 1
            continue
        stripped.append(arg)
        i += 1
    return token, stripped


def _enumerate_with_self(run, own_pid: int, *, sleep_fn=None,
                         attempts=_SUPERVISOR_ENUM_ATTEMPTS
                         ) -> tuple[list[_ProcRow], str, bool]:
    """Enumerate until the supervisor's own row is in the table
    (or attempts run out). A table without our own row raced our
    own start — it is partial by construction (it missed a
    process that certainly exists), so it must never decide
    anything: re-enumerate instead. Returns (rows, err,
    self_found); err is "" whenever rows came back from any
    source. Never raises."""
    if sleep_fn is None:
        sleep_fn = time.sleep
    last_rows: list[_ProcRow] = []
    last_err = ""
    for attempt in range(attempts):
        rows, err = _list_python_processes(run)
        last_rows, last_err = rows, err
        if any(r.pid == own_pid for r in rows):
            return rows, "", True
        if attempt + 1 < attempts:
            sleep_fn(_SUPERVISOR_ENUM_RETRY_DELAY)
    return last_rows, last_err, False


def _own_created_from_rows(rows, own_pid: int):
    """(own_created, source): the supervisor's own start time
    from its process-table row when present and dated, else
    now() with source 'fallback-now' — the journal must show
    which one the age comparisons ran on (a missing self row
    means the enumeration raced our own start)."""
    self_row = next((r for r in rows if r.pid == own_pid), None)
    if self_row is not None and self_row.created is not None:
        return self_row.created, "process-table"
    return datetime.now(timezone.utc), "fallback-now"


def _journal_field_enumeration(rows, own_pid: int,
                               own_created: datetime,
                               own_started_source: str,
                               journal_dir: Path,
                               journal_file: Path,
                               label: str,
                               own_token: str | None = None) -> None:
    """The FULL enumeration, log + journal, on every field check:
    every run_mt5.py process (pid, cmdline, CreationDate + its
    source), the supervisor's OWN pid, and the source of its own
    started time. The next 11:38-vs-10:28 question is answered
    from this record, not guessed. Never raises."""
    field = [r for r in rows
             if _is_engine_row(r) or _is_supervisor_row(r)]
    head = (f"field enumeration ({label}): "
            f"{len(field)} run_mt5.py process(es); own pid "
            f"{own_pid} (started "
            f"{_fmt_row_started(own_created)} via "
            f"{own_started_source})")
    _append_supervisor_log(journal_dir, head)
    for row in sorted(field, key=lambda r: r.pid):
        kind = ("supervisor" if _is_supervisor_row(row)
                else "engine")
        self_mark = " [self]" if _is_self_row(row, own_pid) else ""
        # No newline inside an f-string expression: GS code must
        # parse on Python <=3.11 (PEP 701 multiline f-strings are
        # 3.12+).
        source = ("CreationDate" if row.created is not None
                  else "unknown")
        _append_supervisor_log(
            journal_dir,
            f"  enumeration: {kind} {_fmt_proc_row(row)}"
            f"{self_mark}; started-source: {source}")
    _append_journal_record(journal_file, {
        "type": "supervisor_field_enumeration",
        "label": label,
        "own_pid": own_pid,
        "own_token": own_token,
        "own_started": own_created.isoformat(),
        "own_started_source": own_started_source,
        "self_row_in_table": any(_is_self_row(r, own_pid)
                                 for r in rows),
        "processes": [
            {"pid": r.pid, "cmdline": r.command_line,
             "kind": ("supervisor" if _is_supervisor_row(r)
                      else "engine"),
             "started": (r.created.isoformat()
                         if r.created is not None else None),
             "started_source": ("CreationDate"
                                if r.created is not None
                                else "unknown")}
            for r in sorted(field, key=lambda r: r.pid)]})


def _find_other_supervisors(rows, own_pid: int,
                            own_token: str | None = None, *,
                            exempt_same_token: bool = True
                            ) -> list[_ProcRow]:
    """ALL other supervisor processes, oldest first. Self-family
    is excluded by pid AND by start token (the Windows execv
    handover can show our own start under a second pid) — a row
    carrying our token can never count as 'another', whatever its
    pid. Rows with a different token, or no token (older builds),
    are genuinely different starts. Round 8: pass
    ``exempt_same_token=False`` once a same-token row has been
    confirmed persisting — it is then a genuine second supervisor,
    not the handover phantom."""
    sups = [r for r in rows
            if _is_supervisor_row(r)
            and not _is_self_family_row(
                r, own_pid, own_token,
                exempt_same_token=exempt_same_token)]
    return sorted(sups, key=lambda r: (
        r.created or datetime.min.replace(tzinfo=timezone.utc),
        r.pid))


def _find_other_supervisor(rows, own_pid: int,
                           own_token: str | None = None, *,
                           exempt_same_token: bool = True
                           ) -> _ProcRow | None:
    """The oldest OTHER supervisor process — any age — or None.
    Self-family is excluded by pid and by start token, so the
    exclusion lives in _is_self_family_row, shared with the
    field-clear filter and the takeover guard, so one predicate
    owns it everywhere."""
    sups = _find_other_supervisors(rows, own_pid, own_token,
                                   exempt_same_token=exempt_same_token)
    if not sups:
        return None
    return sups[0]


def _other_supervisor_age_seconds(row: _ProcRow,
                                  now: datetime) -> float | None:
    """Seconds since the other supervisor started, or None when
    its CreationDate is missing — a dateless row proves no age."""
    if row.created is None:
        return None
    return (now - row.created).total_seconds()


def _decide_other_supervisor(row: _ProcRow, own_created: datetime,
                             own_pid: int, now: datetime) -> str:
    """'takeover' | 'yield' | 'proceed' for one other supervisor.

    Age is absolute (now - CreationDate), not relative to self:
    a supervisor older than _SUPERVISOR_TAKEOVER_STALE_SECONDS
    predates this session — self is seconds old at check time —
    so it is stale whatever self's age. Within the window it is
    a genuine simultaneous start and the older-wins rule
    decides. A dateless row proves no age, so it yields: never
    take over blind."""
    age = _other_supervisor_age_seconds(row, now)
    if age is not None \
            and age > _SUPERVISOR_TAKEOVER_STALE_SECONDS:
        return "takeover"
    if age is not None:
        return ("yield"
                if _age_cmp_row(row, own_created, own_pid) < 0
                else "proceed")
    return "yield"


def _report_other_supervisor(row: _ProcRow, journal_dir: Path,
                             journal_file: Path, alert_fn,
                             age_seconds: float | None = None
                             ) -> None:
    """Name the other (young / dateless) supervisor LOUD:
    console + supervisor log + journal + Telegram alert. Never
    raises. The age rides along so the next occurrence names
    exactly why it yielded instead of taking over."""
    if age_seconds is not None:
        age_clause = (f", age {age_seconds:.0f}s (within the "
                      f"{_SUPERVISOR_TAKEOVER_STALE_SECONDS:.0f}s "
                      f"simultaneous-start window)")
    else:
        age_clause = ", age unknown (no CreationDate)"
    text = (f"MT5 supervisor: another supervisor is already "
            f"running (pid {row.pid}, started "
            f"{_fmt_row_started(row.created)}{age_clause}) — "
            f"this supervisor will NOT spawn a competing "
            f"engine; exiting")
    print(text, flush=True)
    _append_supervisor_log(journal_dir, text)
    _append_journal_record(journal_file, {
        "type": "supervisor_already_running",
        "other_pid": row.pid,
        "other_started": (row.created.isoformat()
                          if row.created is not None else None),
        "other_age_seconds": age_seconds,
        "other_cmdline": row.command_line})
    with contextlib.suppress(Exception):  # never raises
        alert_fn(text)


def _takeover_supervisor(row: _ProcRow, run, journal_dir: Path,
                         journal_file: Path, alert_fn,
                         own_pid: int,
                         age_seconds: float | None,
                         own_token: str | None = None,
                         exempt_same_token: bool = True) -> bool:
    """Terminate a STALE other supervisor (age verified > 60s by
    the caller). Its engine child is left to the field-clear
    that follows — killing the supervisor FIRST means it cannot
    respawn one. Returns True when the supervisor is verified
    gone. Never raises; never touches own pid (the guard logs
    LOUD if it ever trips — it must never happen). The guard
    shares the caller's ``exempt_same_token``: a same-token row
    confirmed persisting (round 8) is a genuine other and may be
    taken over; an unconfirmed one is still our handover phantom
    and is refused."""
    if _is_self_family_row(row, own_pid, own_token,
                           exempt_same_token=exempt_same_token):
        text = (f"MT5 supervisor: REFUSING to take over own "
                f"start (pid {row.pid}) — this must never happen")
        print(text, flush=True)
        _append_supervisor_log(journal_dir, text)
        return False
    age_text = (f"{age_seconds:.0f}s"
                if age_seconds is not None else "unknown")
    print(f"MT5 supervisor: taking over stale supervisor "
          f"{_fmt_proc_row(row)} (age {age_text}) — "
          f"terminating it; its engine child is cleared next",
          flush=True)
    _append_supervisor_log(
        journal_dir,
        f"takeover: terminating stale supervisor "
        f"{_fmt_proc_row(row)} (age {age_text})")
    killed, still = _terminate_pids([row.pid], run)
    _append_journal_record(journal_file, {
        "type": "supervisor_takeover",
        "other_pid": row.pid,
        "other_started": (row.created.isoformat()
                          if row.created is not None else None),
        "other_age_seconds": age_seconds,
        "other_cmdline": row.command_line,
        "terminated": sorted(killed),
        "still_present": sorted(still)})
    if row.pid in killed:
        text = (f"MT5 supervisor: took over from stale "
                f"supervisor {_fmt_proc_row(row)} "
                f"(age {age_text}) — terminated it; its engine "
                f"child is cleared next")
        print(text, flush=True)
        _append_supervisor_log(journal_dir, text)
        with contextlib.suppress(Exception):  # never raises
            alert_fn(text)
        return True
    refused = (f"MT5 supervisor: TAKEOVER REFUSED — stale "
               f"supervisor {_fmt_proc_row(row)} could not be "
               f"terminated (still present) — NOT spawning a "
               f"competing engine")
    print(refused, flush=True)
    _append_supervisor_log(journal_dir, refused)
    with contextlib.suppress(Exception):  # never raises
        alert_fn(refused)
    return False


def _resolve_other_supervisor(rows, own_pid: int,
                              own_created: datetime, now: datetime,
                              run, journal_dir: Path,
                              journal_file: Path,
                              alert_fn,
                              own_token: str | None = None,
                              sleep_fn=None) -> int | None:
    """ALL other supervisors, resolved: take over every stale one
    (oldest first, re-enumerating after each kill so a second
    stale supervisor cannot hide behind the first — the old code
    decided on the single OLDEST row, so one dateless row sorted
    first and vetoed every stale takeover behind it); yield to a
    young / dateless one only when NO stale one remains. Returns
    None to proceed, _SUPERVISOR_ALREADY_RUNNING to yield. A
    refused takeover also returns _SUPERVISOR_ALREADY_RUNNING —
    proceeding would spawn the competing engine the rule exists
    to prevent. A takeover loop that keeps finding stale
    supervisors (something respawning them) stops after
    _MAX_TAKEOVERS_PER_CHECK and yields LOUD instead of spinning.
    Round 8: the token exemption is the handover phantom's cover
    only — a same-token row that PERSISTS across a confirmation
    (sleep + re-enumeration, once per check) is a genuine second
    supervisor and resolves as one. Never raises."""
    takeovers = 0
    current_rows = rows
    current_now = now
    # The token exemption starts ON (the phantom case) and flips
    # OFF only after a same-token row is confirmed persisting.
    exempt_same_token = True
    confirmed_same_token = False
    while True:
        others = _find_other_supervisors(
            current_rows, own_pid, own_token,
            exempt_same_token=exempt_same_token)
        if not others:
            if exempt_same_token and not confirmed_same_token:
                # No genuine other — but a same-token row may be
                # a persisting second supervisor, not our handover
                # phantom. A phantom exits within seconds; confirm
                # by re-enumerating after a short sleep, once.
                same = [r for r in current_rows
                        if _is_supervisor_row(r)
                        and r.pid != own_pid
                        and _is_self_family_row(r, own_pid,
                                                own_token)]
                if not same:
                    return None
                confirmed_same_token = True
                _append_supervisor_log(
                    journal_dir,
                    "same-token supervisor row(s) "
                    f"{sorted(r.pid for r in same)} — confirming "
                    "it is not the execv handover phantom "
                    f"(re-enumerating after "
                    f"{_SUPERVISOR_HANDOVER_CONFIRM_S:.0f}s)")
                if sleep_fn is not None:
                    sleep_fn(_SUPERVISOR_HANDOVER_CONFIRM_S)
                current_rows, _err, _found = _enumerate_with_self(
                    run, own_pid, sleep_fn=sleep_fn)
                current_now = datetime.now(timezone.utc)
                exempt_same_token = False
                continue
            return None
        stale: list[tuple[_ProcRow, float]] = []
        for row in others:
            age = _other_supervisor_age_seconds(row, current_now)
            if age is not None \
                    and age > _SUPERVISOR_TAKEOVER_STALE_SECONDS:
                stale.append((row, age))
        if stale:
            victim, age = stale[0]  # oldest stale first
            if takeovers >= _MAX_TAKEOVERS_PER_CHECK:
                text = (f"MT5 supervisor: TAKEOVER LIMIT — "
                        f"{_MAX_TAKEOVERS_PER_CHECK} stale "
                        f"supervisors taken over and another "
                        f"({victim.pid}) is still present — "
                        f"something is respawning them; NOT "
                        f"spawning a competing engine")
                print(text, flush=True)
                _append_supervisor_log(journal_dir, text)
                with contextlib.suppress(Exception):  # never raises
                    alert_fn(text)
                return _SUPERVISOR_ALREADY_RUNNING
            if _takeover_supervisor(victim, run, journal_dir,
                                    journal_file, alert_fn, own_pid,
                                    age, own_token=own_token,
                                    exempt_same_token=(
                                        exempt_same_token)):
                takeovers += 1
                current_rows, _err, _found = _enumerate_with_self(
                    run, own_pid, sleep_fn=sleep_fn)
                current_now = datetime.now(timezone.utc)
                continue
            return _SUPERVISOR_ALREADY_RUNNING
        first = others[0]  # oldest genuine young / dateless other
        age = _other_supervisor_age_seconds(first, current_now)
        decision = _decide_other_supervisor(first, own_created,
                                            own_pid, current_now)
        if decision == "proceed":
            return None
        _report_other_supervisor(first, journal_dir, journal_file,
                                 alert_fn, age)
        return _SUPERVISOR_ALREADY_RUNNING


#: A poll heartbeat this old means its engine is deaf (sole_poller
#: HEARTBEAT_MAX_AGE_S, same 120s grace): the field-clear and the
#: claim judge liveness by the same bound.
_FIELD_CLEAR_HEARTBEAT_MAX_AGE_S = 120.0


def _field_clear_decision(row, holder, own_code: str,
                          now: datetime) -> tuple[bool, str]:
    """(killable, reason) for one live engine row in the supervisor's
    field-clear. Round 7 (2026-12-07): a second supervisor's
    field-clear killed a LIVE engine mid-startup (pid 3536) — the
    clear used to kill every engine row not in its own family. A
    row is spared when it proves it is starting up (polls==0) or
    alive with the same code (fresh heartbeat); it is killed when
    it is deaf (stale heartbeat, or no heartbeat file and old) or
    runs different code (an upgrade — the new code wins). The
    claim is the backstop for anything spared: a spared engine
    that later goes deaf is taken over by the new engine's
    re-check, so sparing never strands the poll. Round 8: a
    YIELDED engine is a live standby, not a deaf holder — its
    stale file is not deafness, so it is spared too (unless
    different code: it still trades on old code while yielded).
    """
    if holder is not None and holder.get("polls") == 0:
        return False, "starting up (polls==0)"
    if holder is not None and holder.get("yielded"):
        # Round 8: a yielded engine does not own the poll, so a
        # stale file is not deafness — it is a live standby. Spare
        # it, unless it runs different code (an upgrade: it still
        # trades on old code while yielded, so the new code wins).
        code = holder.get("code") or "unknown"
        if (own_code not in (None, "unknown")
                and code not in (None, "unknown")
                and code != own_code):
            return True, (f"yielded but different code {code} "
                          f"(this supervisor: {own_code})")
        return False, "yielded standby (not polling)"
    age_s = holder.get("last_poll_age_s") if holder is not None else None
    if age_s is not None and age_s <= _FIELD_CLEAR_HEARTBEAT_MAX_AGE_S:
        code = holder.get("code") or "unknown"
        if (own_code not in (None, "unknown")
                and code not in (None, "unknown")
                and code != own_code):
            return True, (f"different code {code} "
                          f"(this supervisor: {own_code})")
        return False, "live, same code (fresh poll heartbeat)"
    if holder is not None and age_s is not None:
        return True, (f"deaf (last poll {age_s:.0f}s ago, "
                      f"{holder.get('polls')} polls)")
    # No usable heartbeat file: judge by process age. A young row
    # may still be starting up (its run-start write lands in the
    # first second — a row enumerated inside that second has no
    # file yet); an old or dateless row with no file is a stale
    # orphan.
    if row.created is not None:
        row_age = (now - row.created).total_seconds()
        if row_age <= _FIELD_CLEAR_HEARTBEAT_MAX_AGE_S:
            return False, "young, no poll heartbeat yet"
    return True, "no poll heartbeat"


def _clear_stale_engines(rows, run, journal_dir: Path,
                         journal_file: Path,
                         own_pid: int,
                         own_token: str | None = None
                         ) -> tuple[list[int], list[int]]:
    """Terminate stale run_mt5.py ENGINE processes (supervisor rows
    and this supervisor's own pid are never candidates). A kill
    that fails is LOUD (log + journal) but never blocks the spawn.
    Round 7 (2026-12-07): a live or starting-up engine is never
    cleared — see _field_clear_decision. Returns (killed,
    still_present)."""
    stale = [r for r in rows
             if _is_engine_row(r) and not _is_supervisor_row(r)
             and not _is_self_family_row(r, own_pid, own_token)]
    if not stale:
        _append_supervisor_log(
            journal_dir, "field-clear: no stale engine processes")
        return [], []
    holders = {h["pid"]: h
               for h in _read_poll_heartbeat_files(journal_dir)}
    own_code = _engine_code_version()
    now = datetime.now(timezone.utc)
    killable = []
    spared = []
    for row in stale:
        _kill, reason = _field_clear_decision(
            row, holders.get(row.pid), own_code, now)
        if _kill:
            killable.append(row)
        else:
            spared.append((row, reason))
    for row, reason in spared:
        _append_supervisor_log(
            journal_dir,
            f"field-clear: leaving live engine "
            f"{_fmt_proc_row(row)} ({reason})")
        print(f"MT5 supervisor: leaving live engine "
              f"{_fmt_proc_row(row)} ({reason})", flush=True)
    killed, still = _terminate_pids([r.pid for r in killable], run)
    by_pid = {r.pid: r for r in stale}
    for pid in killed:
        row = by_pid[pid]
        _append_supervisor_log(
            journal_dir,
            f"field-clear: terminated stale engine "
            f"{_fmt_proc_row(row)}")
        print(f"MT5 supervisor: terminated stale engine "
              f"{_fmt_proc_row(row)}", flush=True)
    for pid in still:
        row = by_pid[pid]
        _append_supervisor_log(
            journal_dir,
            f"field-clear: stale engine {_fmt_proc_row(row)} "
            f"could not be terminated — still present")
        print(f"MT5 supervisor: WARNING: stale engine "
              f"{_fmt_proc_row(row)} could not be terminated — "
              f"still present", flush=True)
    _append_journal_record(journal_file, {
        "type": "supervisor_field_clear",
        "terminated": sorted(killed),
        "still_present": sorted(still),
        "spared": [{"pid": row.pid, "reason": reason}
                   for row, reason in spared],
        "processes": [
            {"pid": r.pid, "cmdline": r.command_line,
             "started": (r.created.isoformat()
                         if r.created is not None else None)}
            for r in stale]})
    return killed, still


def _startup_field_check(journal_dir: Path, journal_file: Path,
                         run, alert_fn, own_token: str | None = None,
                         sleep_fn=None) -> int | None:
    """The supervisor-startup field check: converge to one
    supervisor (take over every stale one, yield to a simultaneous
    one), then clear stale engines. Returns the exit code when
    the supervisor must NOT proceed, else None. Never raises:
    an unreadable process table is a log line, never a refusal
    to run. A table that lacks our own row is partial by
    construction — it is re-enumerated until the row appears
    (bounded); if it never appears the check says so LOUD and
    still decides on the merged table (the re-check after the
    clear gets a second chance at any competitor)."""
    own_pid = os.getpid()
    rows, err, self_found = _enumerate_with_self(
        run, own_pid, sleep_fn=sleep_fn)
    if err and not rows:
        note = (f"MT5 supervisor: process table unavailable "
                f"({err}) — field-clear skipped")
        print(note, flush=True)
        _append_supervisor_log(journal_dir, note)
        return None
    if not self_found:
        note = (f"MT5 supervisor: process table is PARTIAL — "
                f"own pid {own_pid} never appeared after "
                f"{_SUPERVISOR_ENUM_ATTEMPTS} enumerations — "
                f"deciding on the merged table; the re-check "
                f"after the field-clear gets a second chance")
        print(note, flush=True)
        _append_supervisor_log(journal_dir, note)
    own_created, own_started_source = _own_created_from_rows(
        rows, own_pid)
    _journal_field_enumeration(rows, own_pid, own_created,
                               own_started_source, journal_dir,
                               journal_file, "startup",
                               own_token=own_token)
    exit_code = _resolve_other_supervisor(
        rows, own_pid, own_created, datetime.now(timezone.utc),
        run, journal_dir, journal_file, alert_fn,
        own_token=own_token, sleep_fn=sleep_fn)
    if exit_code is not None:
        return exit_code
    # Fresh table for the clear: the takeover loop re-enumerated
    # after each kill, and an engine the FIRST table missed — or
    # one respawned while the takeover ran — is not in `rows`.
    # Clearing from the pre-takeover snapshot lets it survive the
    # whole startup, and its startup claim then kills the new
    # engine as an "older poller" (2026-12-06: the death at
    # qm_d1).  An unreadable fresh table falls back to the startup
    # table rather than clearing nothing at all.
    fresh_rows, fresh_err, _fresh_found = _enumerate_with_self(
        run, own_pid, sleep_fn=sleep_fn)
    if fresh_err and not fresh_rows:
        fresh_rows = rows
    _clear_stale_engines(fresh_rows, run, journal_dir, journal_file,
                         own_pid, own_token=own_token)
    # Second check after the clear: a supervisor that started in
    # the check-then-spawn window is caught here, before the loop.
    rows2, err2, self_found2 = _enumerate_with_self(
        run, own_pid, sleep_fn=sleep_fn)
    if not err2:
        if not self_found2:
            note = (f"MT5 supervisor: re-check table is PARTIAL "
                    f"— own pid {own_pid} never appeared — "
                    f"deciding on the merged table")
            print(note, flush=True)
            _append_supervisor_log(journal_dir, note)
        own_created2, own_started_source2 = \
            _own_created_from_rows(rows2, own_pid)
        _journal_field_enumeration(rows2, own_pid, own_created2,
                                   own_started_source2,
                                   journal_dir, journal_file,
                                   "re-check",
                                   own_token=own_token)
        exit_code2 = _resolve_other_supervisor(
            rows2, own_pid, own_created2,
            datetime.now(timezone.utc), run,
            journal_dir, journal_file, alert_fn,
            own_token=own_token, sleep_fn=sleep_fn)
        if exit_code2 is not None:
            return exit_code2
    return None


def _supervise(argv, *, spawn=None, sleep_fn=None,
               journal_dir=None, now_fn=None, alert_fn=None,
               max_attempts=None, proc_run=None) -> int:
    """The restart loop.  ``max_attempts`` bounds the loop
    (test hook; None = unbounded in production).  Returns 0
    only on a deliberate stop, 130 on owner Ctrl+C, 1 on
    give-up or the attempts bound, 2 when another supervisor is
    already running and is young (a simultaneous start) or a
    takeover of a stale one was refused — a stale (>60s)
    supervisor is taken over instead (see
    _decide_other_supervisor), every stale one in turn, so a
    restart converges to one supervisor, named loudly (2026-12-06
    takeover + 19:39 UTC fix).  ``proc_run`` is the
    subprocess-shaped process-table runner (test hook; None =
    the production enumerator).  The supervisor's argv carries
    ``--supervisor-token <hex>`` (minted by main() at execv);
    it is this start's identity in the process table and is
    stripped from the argv forwarded to engine children."""
    # The supervisor names its own code first — including the
    # resolved script path, so a second copy of the checkout is
    # named, not just its HEAD (2026-12-07 round 3: the box ran
    # stale code after a ship and the screenshot could not say
    # which code it was on).
    print(f"MT5 supervisor: code version: {_engine_code_version()} "
          f"— {Path(__file__).resolve()}", flush=True)
    if spawn is None:
        spawn = _default_spawn
    if sleep_fn is None:
        sleep_fn = time.sleep
    if now_fn is None:
        now_fn = time.time
    if alert_fn is None:
        alert_fn = _send_supervisor_alert
    if journal_dir is None:
        journal_dir = _journal_dir_from_argv(argv)
    journal_dir = Path(journal_dir)
    journal_file = _journal_file_from_argv(argv, journal_dir)
    run_id = uuid.uuid4().hex[:12]
    started_iso = datetime.now(timezone.utc).isoformat()
    pid_file = journal_dir / _SUPERVISOR_PID_FILE
    _write_supervisor_pid_file(pid_file, run_id, started_iso)
    own_token, engine_argv = _extract_supervisor_token(argv)
    argv = engine_argv
    attempt = 0
    rapid = 0
    backoff = 2.0
    try:
        field_exit = _startup_field_check(
            journal_dir, journal_file, proc_run, alert_fn,
            own_token=own_token, sleep_fn=sleep_fn)
        if field_exit is not None:
            return field_exit
        while True:
            attempt += 1
            if max_attempts is not None and attempt > max_attempts:
                print("MT5 supervisor: max attempts reached — "
                      "stopping", flush=True)
                return 1
            child_start = now_fn()
            child_argv = [sys.executable,
                          str(Path(__file__).resolve()),
                          ENGINE_CHILD_FLAG, *argv]
            env = {**os.environ,
                   _SUPERVISOR_PID_ENV: str(os.getpid())}
            # The spawn names the engine's code version three ways
            # (console, supervisor log, journal) so the version of
            # every attempt is on the record without asking the
            # owner (2026-12-07 round 3).
            _ver = _engine_code_version()
            print(f"MT5 supervisor: starting engine "
                  f"(attempt {attempt}) — code version: {_ver}",
                  flush=True)
            _append_supervisor_log(
                journal_dir,
                f"starting engine (attempt {attempt}) — code "
                f"version: {_ver}")
            _append_journal_record(journal_file, {
                "type": "supervisor_spawn",
                "attempt": attempt,
                "code_version": _ver})
            try:
                proc = spawn(child_argv, env=env)
            except Exception as exc:  # noqa: BLE001 - a spawn
                # failure is a death, never a supervisor crash:
                # count it rapid, name it loud, keep looping.
                rapid += 1
                print(f"MT5 supervisor: FAILED to spawn engine: "
                      f"{type(exc).__name__}: {exc} "
                      f"(rapid {rapid})", flush=True)
                if rapid >= _SUPERVISOR_GIVE_UP_RAPID:
                    return _supervisor_give_up(
                        journal_dir, "spawn failed", alert_fn)
                sleep_fn(backoff)
                backoff = min(backoff * 2, 60.0)
                continue
            try:
                rc = _wait_interruptible(proc, sleep_fn)
            except KeyboardInterrupt:
                _terminate_proc(proc)
                print("MT5 supervisor: owner stopped (Ctrl+C) — "
                      "engine terminated, not restarting",
                      flush=True)
                return 130
            lived = now_fn() - child_start
            phase = _read_heartbeat_phase(journal_dir)
            named = _describe_returncode(rc)
            if phase:
                named = f"{named} (phase {phase})"
            # Death snapshot: the run_mt5.py process table at the
            # moment of death, log + journal — if the death
            # recurs, the killer is on the record (2026-12-06:
            # the stale-engine suspect is only proven live by
            # this table, never by guessing). The snapshot also
            # names who holds the poll and the child's last
            # heartbeat state, so an exit 1 with no traceback
            # names its killer.
            _snapshot_process_table(
                journal_dir, journal_file, run=proc_run,
                attempt=attempt, death=named,
                child_pid=getattr(proc, "pid", None))
            stop_reason = _deliberate_stop_reason(journal_dir,
                                                  child_start)
            if stop_reason is not None:
                print(f"MT5 supervisor: deliberate stop "
                      f"({stop_reason}) — not restarting",
                      flush=True)
                return 0
            if lived < _SUPERVISOR_RAPID_SECONDS:
                rapid += 1
            else:
                rapid = 0
            if rapid >= _SUPERVISOR_GIVE_UP_RAPID:
                return _supervisor_give_up(journal_dir, named,
                                           alert_fn)
            print(f"MT5 supervisor: engine died (attempt "
                  f"{attempt}): {named} — restarting in "
                  f"{backoff:.0f}s", flush=True)
            _append_supervisor_log(
                journal_dir,
                f"attempt {attempt} died: {named}; "
                f"lived {lived:.1f}s")
            sleep_fn(backoff)
            backoff = min(backoff * 2, 60.0)
    finally:
        _remove_supervisor_pid_file(pid_file)


def _run_engine(argv: list[str]) -> int:
    """The engine fate: run the MT5 engine directly (no
    re-exec, no supervise loop — the supervisor already did
    that).  Engine imports are LAZY here so this module's top
    level stays stdlib-only and the supervisor process never
    imports engine code."""
    # The code version is the FIRST console line of every engine
    # child — before the lazy engine imports, before dotenv, before
    # anything (2026-12-07 round 3: the box ran stale code after a
    # ship and no line on screen could say which code it was on).
    # After this, any screenshot settles it in one glance.
    print(f"MT5 startup: code version: {_engine_code_version()}",
          flush=True)
    from goldenswing.execution.mt5_isolated import isolated_pair
    from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
    from goldenswing.feed.mt5 import MT5FeedConfig

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbol", default=None,
                    help="broker gold symbol (default: XAUUSD with "
                         "auto-detect fallback; explicit --symbol / "
                         "GS_SYMBOL always wins, never auto-detected)")
    ap.add_argument("--terminal-path", default=None,
                    help="pin initialize(path=...) to the running "
                         "terminal's terminal64.exe (default: "
                         "MT5_TERMINAL_PATH env, else bare "
                         "initialize() — which can attach to a "
                         "different MT5 install than the one on "
                         "screen)")
    ap.add_argument("--max-ticks", type=int, default=None)
    ap.add_argument("--risk-pct", type=float, default=None)
    ap.add_argument("--tick-interval", type=float, default=0.25)
    ap.add_argument("--allow-live", action="store_true",
                    help="allow trading a REAL MT5 account (demo-only by "
                         "default — do not pass this without thinking)")
    ap.add_argument("--journal", type=str, default=None)
    ap.add_argument("--poll-commands", dest="poll_commands",
                    action="store_true", default=True,
                    help="own Telegram getUpdates (default ON)")
    ap.add_argument("--no-poll-commands", dest="poll_commands",
                    action="store_false",
                    help="do NOT poll Telegram commands — overlap window "
                         "while the OANDA loop still polls")
    ap.add_argument("--no-tick-log", dest="tick_log",
                    action="store_false", default=True,
                    help="do NOT log per-day tick CSVs")
    args = ap.parse_args(argv)

    if args.journal:
        _enable_faulthandler(
            Path(args.journal).expanduser().resolve().parent)
    else:
        _enable_faulthandler(
            Path(__file__).resolve().parent.parent / "data")

    dotenv_path = _dotenv_path()
    dotenv_existed = dotenv_path.is_file()
    dotenv_loaded = _load_dotenv()
    login = os.environ.get("GS_MT5_LOGIN")
    # Explicit symbol = passed on the command line OR set via GS_SYMBOL.
    # Only a non-explicit (default) symbol gets auto-detect fallback.
    symbol, symbol_explicit = _resolve_symbol(args.symbol, os.environ)
    terminal_path = args.terminal_path \
        or os.environ.get("MT5_TERMINAL_PATH") or None
    feed_cfg = MT5FeedConfig(
        symbol=symbol,
        symbol_explicit=symbol_explicit,
        login=int(login) if login else None,
        password=os.environ.get("GS_MT5_PASSWORD"),
        server=os.environ.get("GS_MT5_SERVER"),
        terminal_path=terminal_path,
        tick_interval=args.tick_interval)
    cfg = MT5RunnerConfig.from_env(
        symbol=symbol,
        allow_live=args.allow_live,
        tick_interval=args.tick_interval)
    cfg.terminal_path = terminal_path
    if args.risk_pct is not None:
        cfg.risk_pct = args.risk_pct
    if args.journal:
        cfg.journal_path = Path(args.journal)
    cfg.poll_commands = args.poll_commands
    cfg.tick_log = args.tick_log

    senders = []
    if os.environ.get("GS_TELEGRAM_CHAT_ID"):
        from goldenswing.alerts.telegram import TelegramSender
        senders = [TelegramSender.from_env()]
    if not senders:
        # LOUD, not journal-only — and ACCURATE: the message must
        # name where it looked, what is missing, and why yesterday
        # worked while today does not (session-scoped $env:
        # exports).  A flat "not configured" contradicts the
        # owner's evidence that notifications + commands worked
        # yesterday.  (The runner prints the same warning again
        # at startup — belt + suspenders, one line each.)
        print(_telegram_not_configured_text(
            dotenv_path=dotenv_path,
            dotenv_existed=dotenv_existed,
            dotenv_loaded=dotenv_loaded,
            missing=_missing_telegram_vars()), flush=True)
    elif all(getattr(s, "mode", "live") == "outbox" for s in senders):
        # Sender exists but cannot reach Telegram (no token) —
        # never claim "configured" while staying mute.
        print(_telegram_outbox_text(), flush=True)
    # Isolated MT5: the feed + executor live in a worker process
    # (goldenswing/execution/mt5_isolated.py) — one MT5 connection
    # owned by the worker.  A native hard kill takes only that
    # call; the runner names it and continues.  This process is
    # the engine child: the supervisor (parent process) restarts
    # it if it ever dies — it never restarts itself.
    feed, executor = isolated_pair(feed_cfg)
    runner = MT5Runner(cfg, feed=feed, executor=executor,
                       senders=senders)
    # The restart loop (2026-12-05 death fix): a crashed engine
    # comes back by itself instead of staying dead until the owner
    # notices and restarts it by hand.
    stats = _run_with_restart(runner, args.max_ticks)
    print(f"MT5 engine stopped: {stats}")
    return 0


def _supervisor_execv_argv(argv, token=None):
    """The execv argv for the supervisor fate: [python, script,
    --mt5-supervisor, --supervisor-token <hex>, *engine args].
    A fresh token is minted per call (uuid4, 12 hex) unless one
    is passed — the token is this start's identity in the
    process table (see SUPERVISOR_TOKEN_FLAG): a supervisor row
    carrying it is this start's own handover, never 'another
    supervisor'."""
    if token is None:
        token = uuid.uuid4().hex[:12]
    return [sys.executable, os.path.abspath(__file__),
            SUPERVISOR_FLAG, SUPERVISOR_TOKEN_FLAG, token, *argv]


def main(argv: list[str] | None = None) -> int:
    """Three fates, by flag (2026-12-05 22:47 MST redesign):
    - plain ``python scripts/run_mt5.py`` (no flag): re-exec
      into the fate-separated supervisor with
      --mt5-supervisor, forwarding every engine arg.  The
      supervisor's command line carries the flag from birth so
      it can NEVER match the engine pattern, plus a fresh
      --supervisor-token per start so a later start can tell
      its own execv handover apart from a genuinely different
      supervisor (2026-12-06 19:39 UTC fix).
    - --mt5-supervisor: run the restart loop; the remaining
      args are the child's engine argv (the flag is stripped).
      The loop returns 2 (never spawning) when another
      supervisor is already running and is young (a
      simultaneous start) or a takeover of a stale one was
      refused — a stale (>60s) supervisor is taken over
      instead, every stale one in turn, so a restart converges
      to one supervisor, named loudly (2026-12-06 takeover +
      19:39 UTC fix).
    - --engine-child: run the engine directly.
    The owner runs the same command as always."""
    if argv is None:
        argv = sys.argv[1:]
    if SUPERVISOR_FLAG in argv:
        child_argv = [a for a in argv if a != SUPERVISOR_FLAG]
        return _supervise(child_argv)
    if ENGINE_CHILD_FLAG in argv:
        engine_argv = [a for a in argv if a != ENGINE_CHILD_FLAG]
        return _run_engine(engine_argv)
    try:
        os.execv(sys.executable, _supervisor_execv_argv(argv))
    except OSError as exc:
        print(f"MT5 startup: FATAL: could not re-exec into the "
              f"supervisor: {exc} — refusing to run the engine "
              f"unsupervised", flush=True)
        return 1
    return 1  # os.execv never returns on success


if __name__ == "__main__":
    raise SystemExit(main())
