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
import signal
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.sole_poller import _SUPERVISOR_PID_FILE
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig


def _resolve_symbol(args_symbol: str | None, environ) -> tuple[str, bool]:
    """CLI/env -> (symbol, explicit).

    Explicit = passed on the command line OR set via GS_SYMBOL.
    Only a non-explicit (default) symbol gets auto-detect fallback.
    """
    explicit = args_symbol is not None or "GS_SYMBOL" in environ
    symbol = args_symbol or environ.get("GS_SYMBOL") or "XAUUSD"
    return symbol, explicit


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
        if not (key.startswith("GS_") or key.startswith("MT5_")):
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


# ---------------------------------------------------------------- supervisor
# The in-process loop above dies WITH the process: a hard kill (native
# segfault, os._exit, external termination — 2026-12-05: the engine
# exited mid-warmup qm_d1 looking clean, prompt back, no traceback,
# no death marker, no relaunch) leaves nothing running to restart
# it.  The supervisor is the loop OUTSIDE the process: main()
# supervises by default, spawning the engine as a child and
# restarting it on any exit except a deliberate/config stop.  The
# owner keeps running the exact same command.
_SUPERVISED_ENV = "GS_MT5_SUPERVISED"
_SUPERVISOR_PID_ENV = "GS_MT5_SUPERVISOR_PID"
_NO_SUPERVISOR_ENV = "GS_MT5_NO_SUPERVISOR"
_CHILD_FLAG = "--supervised-child"
_SUPERVISOR_FLAG = "--supervisor"
_RAPID_DEATH_WINDOW_S = 120.0
_RAPID_DEATH_LIMIT = 5
# Marker text that means "do not restart": a deliberate stop, or a
# config refusal the next start would hit again.
_NO_RESTART_MARKERS = ("KeyboardInterrupt", "kill switch",
                       "refusing to trade a REAL")
# Windows exit codes for a hard kill (NTSTATUS): the child leaves
# no marker, so the supervisor names the death from the code.
_HARD_KILL_CODES = {
    -1073741819: "access violation (segfault)",
    -1073740791: "stack buffer overrun",
    -1073741571: "stack overflow",
}


def _journal_dir(argv) -> Path:
    """Journal directory for the supervisor's marker reads.

    ``--journal <path>`` wins (file path — the dir is its parent);
    else the runner default, repo ``data/``.  No env override exists
    for the journal path (MT5RunnerConfig.from_env sets none).
    """
    args = list(argv or [])
    for i, arg in enumerate(args):
        if arg == "--journal" and i + 1 < len(args):
            return Path(args[i + 1]).expanduser().resolve().parent
        if arg.startswith("--journal="):
            return Path(arg.split("=", 1)[1]).expanduser().resolve().parent
    return Path(__file__).resolve().parent.parent / "data"


def _read_marker_file(journal_dir: Path, name: str) -> str | None:
    """One marker file's text, or None (missing / empty / unreadable)."""
    try:
        text = (journal_dir / name).read_text(
            encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return text or None


def _write_marker_text(journal_dir: Path, text: str) -> None:
    """Best-effort write of the death marker (same shape as the
    runner's: ``<UTC stamp> <text>``) — never raises."""
    try:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (journal_dir / "mt5_DEATH").write_text(
            f"{stamp} {text}\n", encoding="utf-8")
    except OSError:
        pass


def _write_supervisor_pid_file(journal_dir: Path,
                               run_id: str) -> dict | None:
    """Write the supervisor PID file (``mt5_SUPERVISOR`` next to the
    journal): the claim's fallback when the env var is lost (round 4:
    env-only exclusion let a claim taskkill the supervisor itself).
    Atomic tmp + replace; best-effort, never raises."""
    data = {"pid": os.getpid(), "run_id": run_id,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                        time.gmtime())}
    try:
        tmp = journal_dir / (_SUPERVISOR_PID_FILE + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(journal_dir / _SUPERVISOR_PID_FILE)
    except OSError:
        return None
    return data


def _remove_supervisor_pid_file(journal_dir: Path) -> None:
    """Best-effort removal of the supervisor PID file (clean exit /
    give-up).  A killed supervisor leaves a stale file behind; the
    claim ignores it (pid not a live run_mt5.py process)."""
    with contextlib.suppress(OSError):
        (journal_dir / _SUPERVISOR_PID_FILE).unlink(missing_ok=True)


def _supervisor_log(journal_dir: Path, text: str) -> None:
    """Append one lifecycle line to ``mt5_SUPERVISOR.log`` (the trail
    a vanished supervisor leaves on the box).  Best-effort."""
    try:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(journal_dir / "mt5_SUPERVISOR.log", "a",
                  encoding="utf-8") as fh:
            fh.write(f"{stamp} {text}\n")
    except OSError:
        pass


def _read_heartbeat_phase(journal_dir: Path) -> str | None:
    """The last process heartbeat's phase (e.g. ``warmup:qm_d1``),
    or None.  Best-effort — a torn file reads as missing."""
    try:
        data = json.loads(
            (journal_dir / "mt5_HEARTBEAT").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - best-effort
        return None
    if not isinstance(data, dict):
        return None
    phase = data.get("phase")
    return str(phase) if phase else None


def _send_supervisor_alert(text: str) -> None:
    """Best-effort Telegram alert from the supervisor (give-up): the
    owner sees it in chat, not just the console.  No token or chat
    configured = silent no-op.  Never raises."""
    token = os.environ.get("GS_TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("GS_TELEGRAM_CHAT_ID")
    if not token or not chat:
        return
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps({"chat_id": chat,
                             "text": text}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception:  # noqa: BLE001, S110 - alert is best-effort
        pass


def _supervisor_give_up(journal_dir: Path, death: str,
                        rapid: int) -> int:
    """Loud give-up: marker + console + chat + self-log.  The
    supervisor must never give up silently (round 4: the 13:19
    screenshot showed the prompt back with no give-up message).
    Returns 1."""
    text = (f"supervisor gave up after {rapid} rapid deaths "
            f"(last: {death}) — fix the crash (see mt5_FAULT.log "
            "next to the journal) and restart by hand")
    _write_marker_text(journal_dir, text)
    _supervisor_log(journal_dir, f"GIVING UP: {text}")
    print(f"MT5 supervisor: GIVING UP after {rapid} rapid deaths "
          f"(last: {death}) — the engine dies within "
          f"{_RAPID_DEATH_WINDOW_S:.0f}s of starting. Fix the crash "
          "(see mt5_FAULT.log next to the journal) and restart "
          "by hand.", flush=True)
    _send_supervisor_alert(f"MT5 supervisor: GIVING UP after {rapid} "
                            f"rapid deaths (last: {death})")
    return 1


def _deliberate_stop_reason(marker: str | None) -> str | None:
    """Marker text for a deliberate/config stop (never restarted),
    or None when the death is unexpected and must be restarted."""
    if not marker:
        return None
    for needle in _NO_RESTART_MARKERS:
        if needle in marker:
            return needle
    return None


def _describe_returncode(returncode) -> str:
    """Plain-words exit code for a child that left no marker."""
    if returncode is None:
        return "exit code unknown (supervisor lost the child)"
    if returncode == 0:
        return ("clean exit with no stop requested "
                "(code 0, no clean-stop file)")
    if returncode < 0:
        desc = _HARD_KILL_CODES.get(returncode)
        if desc:
            return f"exit code {returncode} ({desc})"
        if os.name == "nt":
            return (f"exit code {returncode} "
                    f"(0x{returncode & 0xFFFFFFFF:08X})")
        return f"killed by signal {-returncode}"
    return f"exit code {returncode}"


def _wait_interruptible(proc, is_stopped, *, sleep_fn,
                        poll_interval: float = 0.2):
    """Wait for the child, returning its exit code — or None when
    the supervisor was asked to stop (Ctrl+C) while waiting."""
    while True:
        rc = proc.poll()
        if rc is not None:
            return rc
        if is_stopped():
            return None
        sleep_fn(poll_interval)


def _terminate_proc(proc) -> None:
    """Best-effort terminate-then-kill of a child process."""
    try:
        proc.terminate()
    except Exception:  # noqa: BLE001 - best-effort
        return
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.2)
    with contextlib.suppress(Exception):  # best-effort
        proc.kill()


def _supervise(argv, *, spawn=None, sleep_fn=None,
               max_restarts=None, journal_dir=None) -> int:
    """Supervise the engine: spawn it as a child, restart it on
    any unexpected exit.  ``argv`` is the engine's own arguments
    (supervisor/child flags stripped by the caller).  Returns 0 on
    a deliberate/clean stop, 1 on give-up or restart-limit.

    A Ctrl+C in this console stops the supervisor AND the child —
    the owner stopping the engine stays stopped.  A child killed
    from outside (Task Manager) is restarted: the supervisor
    cannot tell a deliberate outside kill from a crash, and the
    engine's job is to stay alive — stop it with Ctrl+C in this
    console, or the kill file, not Task Manager.
    """
    if spawn is None:
        spawn = subprocess.Popen
    if sleep_fn is None:
        sleep_fn = time.sleep
    if journal_dir is None:
        journal_dir = _journal_dir(argv)
    script = str(Path(__file__).resolve())
    stop_requested = False

    def _on_sigint(signum, frame):  # signal handler
        nonlocal stop_requested
        stop_requested = True

    _old_handler = None
    try:
        _old_handler = signal.signal(signal.SIGINT, _on_sigint)
    except (ValueError, OSError, RuntimeError):
        pass  # not the main thread (tests) — no handler
    child_argv = [sys.executable, script, _CHILD_FLAG,
                  *(argv or [])]
    backoff = 5.0
    restarts = 0
    rapid = 0
    run_id = uuid.uuid4().hex[:12]
    # The PID file is the claim's fallback when the env var is lost
    # (round 4); the self-log is the trail a vanished supervisor
    # leaves on the box.  Both are removed on a clean exit / give-up
    # (see the finally); a killed supervisor leaves a stale PID file
    # the claim ignores.
    _write_supervisor_pid_file(journal_dir, run_id)
    _supervisor_log(journal_dir,
                    f"supervisor started (pid {os.getpid()}, "
                    f"run {run_id})")
    try:
        while True:
            if stop_requested:
                print("MT5 supervisor: stopped by owner — "
                      "not restarting.", flush=True)
                return 0
            env = dict(os.environ)
            env[_SUPERVISED_ENV] = "1"
            env[_SUPERVISOR_PID_ENV] = str(os.getpid())
            print(f"MT5 supervisor: starting engine "
                  f"(attempt {restarts + 1})…", flush=True)
            _supervisor_log(journal_dir,
                            f"starting engine (attempt {restarts + 1})")
            started = time.monotonic()
            try:
                proc = spawn(child_argv, env=env)
                rc = _wait_interruptible(
                    proc, lambda: stop_requested, sleep_fn=sleep_fn)
            except Exception as exc:  # noqa: BLE001 - supervisor
                # A spawn / wait failure must never kill the
                # supervisor silently (round 4): name it loudly,
                # count it as a rapid death, and keep supervising
                # — or give up loudly after the limit.
                death = (f"supervisor error: "
                         f"{type(exc).__name__}: {exc}")
                print(f"MT5 supervisor: {death} — retrying",
                      flush=True)
                _supervisor_log(journal_dir, death)
                _write_marker_text(journal_dir, death)
                lifetime = time.monotonic() - started
                if lifetime < _RAPID_DEATH_WINDOW_S:
                    rapid += 1
                else:
                    rapid = 0
                if rapid >= _RAPID_DEATH_LIMIT:
                    return _supervisor_give_up(journal_dir, death,
                                               rapid)
                restarts += 1
                if max_restarts is not None and restarts > max_restarts:
                    raise RuntimeError(
                        f"supervisor: restart limit reached ({death})")
                print(f"MT5 supervisor: engine died ({death}) — "
                      f"restarting in {backoff:.0f}s", flush=True)
                sleep_fn(backoff)
                backoff = min(backoff * 2, 60.0)
                continue
            lifetime = time.monotonic() - started
            if stop_requested or rc is None:
                _terminate_proc(proc)
                print("MT5 supervisor: stopped by owner — "
                      "not restarting.", flush=True)
                return 0
            marker = _read_marker_file(journal_dir, "mt5_DEATH")
            stopped = _read_marker_file(journal_dir, "mt5_STOPPED")
            if stopped is not None:
                print("MT5 supervisor: engine stopped cleanly "
                      f"({stopped}) — not restarting.", flush=True)
                return 0
            reason = _deliberate_stop_reason(marker)
            if reason is not None:
                print(f"MT5 supervisor: engine stopped ({reason}) "
                      "— not restarting.", flush=True)
                return 0
            if marker is None:
                # Hard kill: the child left no marker (a hard kill
                # writes nothing) — name it from the exit code so
                # the next start reports it instead of guessing.
                # The last heartbeat phase rides along when one is
                # present, so the next start names WHERE it died
                # (round 4: warmup:qm_d1).
                death = _describe_returncode(rc)
                phase = _read_heartbeat_phase(journal_dir)
                _write_marker_text(
                    journal_dir,
                    f"hard kill: no death marker left, {death}, "
                    f"lived {lifetime:.0f}s"
                    + (f" (last heartbeat: {phase})"
                       if phase else ""))
            else:
                death = marker
            _supervisor_log(journal_dir, f"engine died ({death})")
            if lifetime < _RAPID_DEATH_WINDOW_S:
                rapid += 1
            else:
                rapid = 0
            if rapid >= _RAPID_DEATH_LIMIT:
                return _supervisor_give_up(journal_dir, death, rapid)
            restarts += 1
            if max_restarts is not None and restarts > max_restarts:
                raise RuntimeError(
                    f"supervisor: restart limit reached ({death})")
            print(f"MT5 supervisor: engine died ({death}) — "
                  f"restarting in {backoff:.0f}s", flush=True)
            sleep_fn(backoff)
            backoff = min(backoff * 2, 60.0)
    finally:
        _remove_supervisor_pid_file(journal_dir)
        if _old_handler is not None:
            with contextlib.suppress(Exception):  # best-effort restore
                signal.signal(signal.SIGINT, _old_handler)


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


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        # The live path: the owner runs plain
        # ``python scripts/run_mt5.py`` (argv=None, args in sys.argv).
        # argparse parses sys.argv for us but never assigns it back
        # to this local — without this line ``_child_argv`` below
        # comes out empty and the supervisor spawns the child with
        # NO engine args (--journal/--symbol/--risk-pct all silently
        # dropped; supervisor and child agree on the repo data/ dir
        # only by accident).  Caught by a live-process E2E 2026-12-05.
        argv = sys.argv[1:]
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
    ap.add_argument(_SUPERVISOR_FLAG, action="store_true",
                    help=argparse.SUPPRESS)
    ap.add_argument(_CHILD_FLAG, action="store_true",
                    help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    # Supervisor by default: the plain command the owner already
    # runs supervises the engine (a hard kill of the child is
    # restarted from OUTSIDE the dying process).  The child flag
    # (set by the supervisor) and GS_MT5_NO_SUPERVISOR=1 (tests /
    # rehearsals) run the engine directly instead.
    _child_argv = [a for a in (argv or [])
                   if a not in (_SUPERVISOR_FLAG, _CHILD_FLAG)]
    if args.supervisor or (not args.supervised_child
                           and os.environ.get(_SUPERVISED_ENV) != "1"
                           and os.environ.get(_NO_SUPERVISOR_ENV)
                           != "1"):
        return _supervise(_child_argv)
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
    runner = MT5Runner(cfg, feed=MT5Feed(feed_cfg), senders=senders)
    # The restart loop (2026-12-05 death fix): a crashed engine
    # comes back by itself instead of staying dead until the owner
    # notices and restarts it by hand.
    stats = _run_with_restart(runner, args.max_ticks)
    print(f"MT5 engine stopped: {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
