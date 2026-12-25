"""Startup failure circuit breaker + doctor verdict (stdlib only).

Live 2026-12-22 failure chain: spread units, hello hang, warmup
MN1 stall, auth -6, wedged terminal blocking attach initialize
150s, blank chart.  Each root cause got fixed in the feed, but the
restart loop above it had no memory: ``_run_with_restart`` backed
off 5->60s and restarted FOREVER, so an identical failure that
only a human can fix (rejected credentials, wedged terminal,
missing terminal, unresolved symbol) looped indefinitely, burning
a full hello per cycle and re-paging FAILED notices (30m dedupe
only).  Nothing supervises GoldenSwing from outside, so it must
self-govern:

* every engine death is fingerprinted (pid / timestamp / elapsed /
  attempt-count noise stripped) and classified ``human_action``
  vs ``transient``;
* the same human-action fingerprint ``threshold`` times in a row
  opens the circuit: the restart loop stops, pages ONCE with the
  exact remedy, and parks — probing cheaply (sacrificial terminal
  probes + config mtimes) until the world changes (terminal
  responsive again, relogin, .env edited, owner force file), then
  auto-resumes.  Devon self-provisioning: parking is not dying.
* transient deaths keep the old backoff and reset the count.

This module is pure/stdlib so the supervisor process (which never
imports engine code) and synthetic tests can use it without MT5,
credentials, or network.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field

#: Distinct exit code (EX_CONFIG) when the circuit is open and the
#: owner asked for exit instead of park (GS_STARTUP_CIRCUIT=exit).
#: The supervisor parks on this code instead of restart-looping it.
CIRCUIT_EXIT_CODE = 78

HUMAN_ACTION = "human_action"
TRANSIENT = "transient"

DEFAULT_THRESHOLD = 3
DEFAULT_PARK_PROBE_S = 60.0


class CircuitOpen(Exception):
    """Raised out of the restart loop when the circuit opens and
    parking is disabled / exhausted.  Carries the failure so the
    engine fate can exit CIRCUIT_EXIT_CODE, named."""

    def __init__(self, failure: "StartupFailure", count: int):
        super().__init__(
            f"startup circuit open after {count} identical "
            f"{failure.kind} failures [{failure.fingerprint}]: "
            f"{failure.remedy}")
        self.failure = failure
        self.count = count
        self.exit_code = CIRCUIT_EXIT_CODE


@dataclass(frozen=True)
class StartupFailure:
    kind: str            # auth_rejected / terminal_wedged / ...
    classification: str  # HUMAN_ACTION | TRANSIENT
    fingerprint: str     # stable hash of kind + normalized text
    remedy: str          # exact human remedy ("" for transient)
    detail: str          # normalized text the fingerprint rode on


# Ordered: first match wins.  Patterns ride the feed's own failure
# vocabulary (goldenswing/feed/mt5.py connect/hello messages), so a
# renamed message fails classification loudly in tests, not live.
_HUMAN_RULES: tuple[tuple[str, re.Pattern, str], ...] = (
    ("terminal_wedged",
     re.compile(r"terminal (?:itself is )?wedged|terminal "
                r"unresponsive|initialize_probe.*blocked|"
                r"initialize blocked past", re.I),
     "restart MT5 — kill terminal64.exe if it will not close — "
     "log back in, and check the Journal tab for history/IPC "
     "errors (blank chart / locked Bases history is the same "
     "wedge). GoldenSwing resumes by itself once a terminal "
     "answers its probe."),
    ("auth_rejected",
     re.compile(r"authorization failed|credentials (?:were )?rejected|"
                r"configured credentials rejected|\(?-6[,\)]|"
                r"terminal session not attachable|"
                r"fix credentials or log the terminal in", re.I),
     "fix GS_MT5_LOGIN / GS_MT5_PASSWORD / GS_MT5_SERVER in .env "
     "(or log the terminal in by hand and clear them) — retrying "
     "the same credentials cannot succeed. GoldenSwing resumes "
     "by itself when .env changes or the terminal login changes."),
    ("terminal_missing",
     re.compile(r"no ipc|no mt5 terminal is answering|"
                r"terminal not running|metatrader5 python package "
                r"is not importable|modulenotfounderror|"
                r"no module named .?metatrader5|"
                r"terminal64\.exe.*not found|"
                r"terminal_path .*does not exist|"
                r"no terminal (?:found|installed)", re.I),
     "start the MT5 terminal (logged in), or set "
     "MT5_TERMINAL_PATH / --terminal-path to its terminal64.exe. "
     "GoldenSwing resumes by itself once a terminal answers."),
    ("symbol_unresolved",
     re.compile(r"symbol \S+ not found|symbol_select\(\S+\) failed|"
                r"invalid (?:feed )?symbol|unresolved symbol", re.I),
     "set GS_SYMBOL / --symbol to the broker's exact gold symbol "
     "(Exness standard/cent: XAUUSDm), or clear it to re-enable "
     "auto-detect. GoldenSwing resumes by itself when .env "
     "changes."),
    ("identity_mismatch",
     re.compile(r"identity mismatch|account/server identity|"
                r"terminal has no logged-in account", re.I),
     "log the terminal into the configured account/server, or "
     "fix GS_MT5_LOGIN / GS_MT5_SERVER in .env to match the "
     "terminal. GoldenSwing resumes by itself when the terminal "
     "login or .env changes."),
    ("terminal_not_connected",
     re.compile(r"terminal not connected to a broker server", re.I),
     "check the terminal is logged in and connected to its "
     "broker server (Journal tab). GoldenSwing resumes by itself "
     "once the terminal reports connected."),
)

_NOISE_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    # ISO timestamps / dates / clock times.
    (re.compile(r"\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}"
                r"(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?", re.I), "<ts>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "<date>"),
    (re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b"), "<time>"),
    # pid spellings: pid 1234 / pid=1234 / (pid 1234).
    (re.compile(r"\bpid[ =:]+\d+", re.I), "pid <n>"),
    # Attempt counters: attempt 3/5, 3 attempts, 3 of 5 attempts.
    (re.compile(r"\battempt \d+/\d+", re.I), "attempt <n>"),
    (re.compile(r"\b\d+ (?:of \d+ )?attempts\b", re.I), "<n> attempts"),
    # Durations / budgets / elapsed: 150s, 294.0s elapsed, budget 150s,
    # 12.3s left, waiting 4.0s, probe bound 20s.
    (re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds?|m|min|minutes?)\b",
                re.I), "<dur>"),
    # Long digit runs are logins / chat ids / account numbers —
    # identity noise (and identifiers that must not ride a page).
    # Short codes (-6, -10004 is 5 digits: kept) survive.
    (re.compile(r"\b\d{6,}\b"), "<id>"),
    # Hex blobs / run ids.
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<hex>"),
)


def normalize_failure_text(text: object) -> str:
    """Failure text with per-attempt noise stripped, so the same
    root failure fingerprints identically across restarts while a
    different symbol/server/terminal still differs."""
    out = " ".join(str(text or "").split()).lower()
    for pattern, repl in _NOISE_PATTERNS:
        out = pattern.sub(repl, out)
    return out[:2000]


def classify_failure(exc_or_text: object) -> StartupFailure:
    """Classify one engine death.  Accepts an exception or text;
    the exception type rides the fingerprint (a wedged-terminal
    RuntimeError and a wedged-terminal SystemExit are one failure
    only if their text matches — type is part of the identity)."""
    if isinstance(exc_or_text, BaseException):
        text = f"{type(exc_or_text).__name__}: {exc_or_text}"
    else:
        text = str(exc_or_text or "")
    normalized = normalize_failure_text(text)
    for kind, pattern, remedy in _HUMAN_RULES:
        if pattern.search(text):
            digest = hashlib.sha256(
                f"{kind}\n{normalized}".encode(
                    "utf-8", "replace")).hexdigest()[:16]
            return StartupFailure(kind, HUMAN_ACTION, digest,
                                  remedy, normalized)
    digest = hashlib.sha256(
        f"transient\n{normalized}".encode(
            "utf-8", "replace")).hexdigest()[:16]
    return StartupFailure("transient", TRANSIENT, digest, "",
                          normalized)


@dataclass
class CircuitBreaker:
    """Consecutive-identical-human-failure counter.

    ``observe`` returns True exactly when the circuit opens.
    A transient death, a different human fingerprint, or an
    explicit ``reset`` (healthy run / park resume) clears the
    streak — only the SAME human-action failure, repeated, parks
    the engine."""
    threshold: int = DEFAULT_THRESHOLD
    _fingerprint: str | None = field(default=None, repr=False)
    _count: int = field(default=0, repr=False)

    def __post_init__(self):
        if isinstance(self.threshold, bool) \
                or not isinstance(self.threshold, int) \
                or self.threshold < 1:
            self.threshold = DEFAULT_THRESHOLD

    @property
    def count(self) -> int:
        return self._count

    @property
    def fingerprint(self) -> str | None:
        return self._fingerprint

    def reset(self) -> None:
        self._fingerprint = None
        self._count = 0

    def observe(self, failure: StartupFailure) -> bool:
        if failure.classification != HUMAN_ACTION:
            self.reset()
            return False
        if failure.fingerprint == self._fingerprint:
            self._count += 1
        else:
            self._fingerprint = failure.fingerprint
            self._count = 1
        return self._count >= self.threshold


@dataclass(frozen=True)
class ParkSnapshot:
    """The world as the park probe sees it.  Any change is the
    human (or the terminal) having acted — resume and let the
    real startup path judge."""
    config_stamp: tuple = ()   # ((path, mtime_ns, size), ...)
    probe_sig: tuple = ()      # ((path, responsive, ok, login,
                               #   server, connected), ...)
    forced: bool = False       # owner force file / env override


def park_resume_reason(baseline: ParkSnapshot,
                       current: ParkSnapshot) -> str | None:
    """Why a parked engine may resume, or None to stay parked."""
    if current.forced and not baseline.forced:
        return "owner force signal"
    if current.config_stamp != baseline.config_stamp:
        return "config changed"
    if current.probe_sig != baseline.probe_sig:
        return "terminal probe changed"
    return None


def circuit_page_text(failure: StartupFailure, count: int, *,
                      parked: bool, probe_s: float) -> str:
    """The ONE page per circuit-open episode: what failed, the
    exact remedy, and what happens next (park+probe auto-resume
    vs exit).  No credentials, no account ids — the detail rode
    through normalize_failure_text's id stripping."""
    if parked:
        nxt = (f"Restart loop stopped; the supervisor is PARKED, "
               f"probing every {probe_s:g}s, and respawns the "
               f"engine by itself when the terminal answers "
               f"differently, the login changes, or .env is "
               f"edited. Force a retry now: touch "
               f"mt5_CIRCUIT_FORCE beside the journal. Disable "
               f"the circuit: GS_STARTUP_FORCE_RESTART=1.")
    else:
        nxt = (f"Restart loop stopped; engine exits "
               f"{CIRCUIT_EXIT_CODE} (circuit open) instead of "
               f"restart-looping. Fix the cause and start it "
               f"again, or unset GS_STARTUP_CIRCUIT=exit to park "
               f"+ auto-resume instead.")
    return (f"⛔ MT5 startup circuit OPEN: {count} identical "
            f"{failure.kind} failures "
            f"[{failure.fingerprint}] — this needs a human, "
            f"retrying cannot fix it.\n"
            f"Remedy: {failure.remedy}\n{nxt}")


# ---------------------------------------------------------------
# Doctor verdict (pure: synthetic probes in, plain lines out).
# The feed runs the sacrificial probes; this judges them.
# ---------------------------------------------------------------

def _mask_login(login: object) -> str:
    text = str(login) if isinstance(login, int) \
        and not isinstance(login, bool) else ""
    return f"***{text[-2:]}" if len(text) > 2 else "***"


@dataclass(frozen=True)
class DoctorReport:
    lines: tuple[str, ...]
    verdict: str        # healthy | human_action | transient
    exit_code: int      # 0 | CIRCUIT_EXIT_CODE | 1
    remedy: str = ""

    def render(self) -> str:
        return "\n".join(self.lines)


def build_doctor_report(*, probes, configured_symbol: str,
                        symbol_explicit: bool,
                        configured_login=None,
                        configured_server=None,
                        cache_state: dict | None = None,
                        ) -> DoctorReport:
    """One preflight verdict from sacrificial-probe results.

    ``probes``: dicts like feed._run_initialize_probes returns
    (path/responsive/ok/error/login/server) plus doctor fields
    (connected, symbols_present, resolved_symbol, history_bars,
    history_error).  ``cache_state``: {dir, exists, files,
    newest_age_s, symbol_map} from the parent-side cache scan.
    Plain verdict lines; credentials never printed, login masked.
    """
    probes = [p for p in (probes or []) if isinstance(p, dict)]
    cache_state = cache_state if isinstance(cache_state, dict) \
        else {}
    lines: list[str] = ["MT5 doctor: startup preflight"]
    problems: list[tuple[str, str]] = []  # (kind, remedy)

    if not probes:
        lines.append("terminal: NO candidate found (nothing "
                     "installed / MT5_TERMINAL_PATH unset)")
        problems.append(("terminal_missing", _HUMAN_RULES[2][2]))
    responsive = [p for p in probes if p.get("responsive")]
    for p in probes:
        name = p.get("path") or "bare initialize()"
        if not p.get("responsive"):
            lines.append(f"terminal {name}: WEDGED/unresponsive "
                         f"({p.get('error') or 'probe killed'})")
        elif p.get("ok"):
            lines.append(f"terminal {name}: responsive, "
                         f"initialize ok")
        else:
            lines.append(f"terminal {name}: responsive, "
                         f"initialize answered "
                         f"{p.get('error')!r}")
    if probes and not responsive:
        problems.append(("terminal_wedged", _HUMAN_RULES[0][2]))

    # Best responsive probe = initialize-ok first, then any answer.
    best = next((p for p in responsive if p.get("ok")),
                responsive[0] if responsive else None)
    if best is not None:
        server = best.get("server")
        login = best.get("login")
        connected = best.get("connected")
        if best.get("ok") and login:
            lines.append(
                f"login: terminal logged in as "
                f"{_mask_login(login)} on {server or '?'}"
                + (f"; configured server {configured_server} "
                   f"{'MATCH' if server == configured_server else 'MISMATCH'}"
                   if configured_server else
                   "; no configured server (attach as-is)")
                + (f"; configured login "
                   f"{'MATCH' if login == configured_login else 'MISMATCH'}"
                   if configured_login else
                   "; no configured login (attach as-is)"))
            if configured_server and server != configured_server:
                problems.append(("identity_mismatch",
                                 _HUMAN_RULES[4][2]))
            if configured_login and login != configured_login:
                problems.append(("identity_mismatch",
                                 _HUMAN_RULES[4][2]))
        elif best.get("ok"):
            lines.append("login: terminal answered but has NO "
                         "logged-in account")
            problems.append(("identity_mismatch",
                             _HUMAN_RULES[4][2]))
        if connected is False:
            lines.append("connection: terminal NOT connected to "
                         "a broker server")
            problems.append(("terminal_not_connected",
                             _HUMAN_RULES[5][2]))
        elif connected is True:
            lines.append("connection: terminal connected to "
                         "broker server")

        resolved = best.get("resolved_symbol")
        present = best.get("symbols_present") or []
        if best.get("ok"):
            if resolved:
                lines.append(
                    f"symbol: configured {configured_symbol}"
                    f"{' (explicit)' if symbol_explicit else ''}"
                    f" -> resolved {resolved}"
                    + (f" (present: {', '.join(present)})"
                       if present else ""))
            else:
                present_text = ", ".join(present) or \
                    "none of the gold candidates"
                lines.append(
                    f"symbol: configured {configured_symbol}"
                    f"{' (explicit)' if symbol_explicit else ''}"
                    f" -> UNRESOLVED (present: {present_text})")
                problems.append(("symbol_unresolved",
                                 _HUMAN_RULES[3][2]))
            bars = best.get("history_bars")
            if resolved and isinstance(bars, int) \
                    and not isinstance(bars, bool):
                lines.append(f"history: {resolved} D1 probe "
                             f"returned {bars} bar(s)"
                             + ("" if bars else
                                " — terminal history empty/"
                                "unsynced"))
                if not bars:
                    problems.append(
                        ("history_empty",
                         "let the terminal sync history (open "
                         "the chart, check Journal); a blank "
                         "chart with a locked Bases store needs "
                         "MT5 closed and Bases renamed aside so "
                         "it rebuilds."))
            elif resolved and best.get("history_error"):
                lines.append(f"history: probe failed: "
                             f"{best['history_error']}")

    if cache_state:
        if not cache_state.get("dir"):
            lines.append("cache: disabled (GS_MT5_WARMUP_CACHE "
                         "off) — every start refetches warmup")
        elif not cache_state.get("exists"):
            lines.append(f"cache: {cache_state['dir']} does not "
                         f"exist yet — first start fetches full "
                         f"warmup, then resumes from cache")
        else:
            age = cache_state.get("newest_age_s")
            age_text = (f", newest {age / 3600:.1f}h old"
                        if isinstance(age, (int, float))
                        and not isinstance(age, bool) else "")
            lines.append(
                f"cache: {cache_state['dir']} — "
                f"{cache_state.get('files', 0)} file(s){age_text}"
                + (f"; learned symbol map: "
                   f"{cache_state['symbol_map']}"
                   if cache_state.get("symbol_map") else
                   "; no learned symbol map"))
    else:
        lines.append("cache: not inspected")

    if best is not None and not best.get("ok") and best.get("error"):
        # A responsive terminal whose initialize answer itself
        # classifies human-action (No IPC, auth, missing path)
        # is a human verdict, not transient hope.
        failure = classify_failure(str(best["error"]))
        if failure.classification == HUMAN_ACTION:
            problems.append((failure.kind, failure.remedy))
    if problems:
        kind, remedy = problems[0]
        lines.append(f"VERDICT: HUMAN ACTION needed ({kind}) — "
                     f"do not burn a full hello on this.")
        lines.append(f"Remedy: {remedy}")
        return DoctorReport(tuple(lines), HUMAN_ACTION,
                            CIRCUIT_EXIT_CODE, remedy)
    if best is None or not best.get("ok"):
        lines.append("VERDICT: NOT READY (transient/unknown) — "
                     "terminal answered but initialize did not "
                     "succeed; a normal start may still attach "
                     "or log in.")
        return DoctorReport(tuple(lines), TRANSIENT, 1)
    lines.append("VERDICT: HEALTHY — terminal responsive, "
                 "logged in, symbol resolved, history answers. "
                 "A full start should not burn its hello.")
    return DoctorReport(tuple(lines), "healthy", 0)


# ---------------------------------------------------------------
# Sacrificial terminal probes (moved here from feed/mt5.py so
# the supervisor can park-probe without importing engine code;
# feed keeps delegating wrappers under its old names).
# ---------------------------------------------------------------

def terminal_candidates() -> list[str]:
    """Installed terminal64.exe candidates (bounded scan).

    Bare ``initialize()`` with no terminal running can block
    inside the native call with nothing named (live
    2026-12-22: terminal_path unset, hello stalled silent).
    Discovery names what IS installed before that call, so a
    stall/failure report lists the candidates instead of
    guessing.  Scan is one level under the standard roots —
    fast, never a filesystem crawl."""
    roots = []
    for var in ("ProgramFiles", "ProgramFiles(x86)",
                "LOCALAPPDATA"):
        root = (os.environ.get(var) or "").strip()
        if root:
            roots.append(root)
    if os.name == "nt" and not roots:
        roots = [r"C:\Program Files",
                 r"C:\Program Files (x86)"]
    found: list[str] = []
    for root in roots:
        try:
            entries = sorted(os.listdir(root))[:256]
        except OSError:
            continue
        for entry in entries:
            cand = os.path.join(root, entry, "terminal64.exe")
            if os.path.isfile(cand) and cand not in found:
                found.append(cand)
            if len(found) >= 16:
                return found
    return found


#: Sacrificial initialize probe bound (live 2026-12-22: wedged
#: terminal, blank chart, Bases locked; attach initialize
#: blocked the full 150s stage limit, total hello 294s).  A
#: hung terminal IPC must never block the worker: each
#: candidate is probed in its own subprocess, all in
#: parallel, hard-killed at this bound.  Owner override
#: GS_MT5_PROBE_TIMEOUT_S (clamped 1..60), GS_MT5_PROBE=off
#: disables (diagnosis then rides the old stage limit).
PROBE_TIMEOUT_DEFAULT_S = 20.0
PROBE_MAX_CANDIDATES = 16

PROBE_SCRIPT = r"""
import json, sys
path = sys.argv[1] or None
# Doctor-only symbol candidates (comma-joined, parent-validated
# charset); empty on the connect path so connect probes keep
# their exact old cost and shape.
candidates = [c for c in (sys.argv[2].split(",")
              if len(sys.argv) > 2 else []) if c]
out = {"ok": False, "error": None, "login": None,
       "server": None, "connected": None,
       "symbols_present": [], "resolved_symbol": None,
       "history_bars": None, "history_error": None}
try:
    import MetaTrader5 as mt5
    kwargs = {"path": path} if path else {}
    out["ok"] = mt5.initialize(**kwargs) is True
    try:
        out["error"] = list(mt5.last_error())
    except Exception:
        pass
    if out["ok"]:
        try:
            acct = mt5.account_info()
            out["login"] = getattr(acct, "login", None)
            out["server"] = getattr(acct, "server", None)
        except Exception:
            pass
        try:
            term = mt5.terminal_info()
            out["connected"] = getattr(term, "connected", None)
            if not out["server"]:
                out["server"] = getattr(term, "server", None)
        except Exception:
            pass
        # Doctor leg: which gold candidates this terminal lists
        # (symbol_select is connect's own proven seam), then a
        # 5-bar D1 history probe on the resolved symbol.  All
        # inside the sacrificial bound — a history store that
        # hangs here is killed and named wedged, exactly the
        # blank-chart symptom, before any full hello burns.
        for cand in candidates[:24]:
            try:
                if mt5.symbol_select(cand, True) is True and \
                        mt5.symbol_info(cand) is not None:
                    out["symbols_present"].append(cand)
            except Exception:
                pass
        if out["symbols_present"]:
            out["resolved_symbol"] = out["symbols_present"][0]
            try:
                rates = mt5.copy_rates_from_pos(
                    out["resolved_symbol"],
                    mt5.TIMEFRAME_D1, 0, 5)
                out["history_bars"] = (
                    len(rates) if rates is not None else 0)
            except Exception as exc:
                out["history_error"] = type(exc).__name__
    try:
        mt5.shutdown()
    except Exception:
        pass
except Exception as exc:
    out["error"] = ["probe_exception", type(exc).__name__]
print(json.dumps(out))
"""


def probe_timeout_s() -> float:
    raw = os.environ.get("GS_MT5_PROBE_TIMEOUT_S", "")
    # ASCII decimal only (config13c): float() accepted
    # underscore/unicode-digit dress and raised
    # OverflowError on a huge-int environ value.
    if type(raw) is not str or not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
            r"(?:[eE][+-]?[0-9]+)?", raw.strip()):
        return PROBE_TIMEOUT_DEFAULT_S
    val = float(raw.strip())
    if not math.isfinite(val):
        return PROBE_TIMEOUT_DEFAULT_S
    return min(60.0, max(1.0, val))


def run_initialize_probes(paths, timeout_s, symbol_candidates=()):
    """Probe each candidate terminal in a sacrificial
    subprocess, all in parallel, hard-killed at ``timeout_s``
    total (not per candidate — no serial burns).

    Attach-only: no credentials ever enter the probe.  A
    candidate is ``responsive`` when its probe process exits
    inside the bound, whatever initialize returned — IPC
    answered.  Only a probe that must be killed names a
    wedged/unresponsive terminal.  ``symbol_candidates``
    (doctor only) adds symbol/history evidence per terminal."""
    paths = list(paths)[:PROBE_MAX_CANDIDATES]
    _sym_arg = ",".join(
        c for c in symbol_candidates
        if isinstance(c, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-#+!]{0,31}", c))
    procs = []
    for path in paths:
        try:
            proc = subprocess.Popen(
                [sys.executable, "-c", PROBE_SCRIPT,
                 path or "", _sym_arg],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace")
        except OSError as exc:
            procs.append((path, None,
                          f"probe spawn failed: {exc}"))
            continue
        procs.append((path, proc, ""))
    deadline = time.monotonic() + max(0.1, timeout_s)
    results = []
    for path, proc, spawn_err in procs:
        if proc is None:
            results.append({"path": path, "responsive": False,
                            "ok": False, "error": spawn_err,
                            "login": None, "server": None})
            continue
        remaining = deadline - time.monotonic()
        try:
            # A probe that already exited is responsive even
            # if an earlier wedged candidate consumed the
            # shared bound waiting to be killed.
            stdout, _stderr = proc.communicate(
                timeout=None if proc.poll() is not None
                else max(0.0, remaining))
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except Exception:  # noqa: BLE001 - already killed
                pass
            results.append({
                "path": path, "responsive": False, "ok": False,
                "error": (f"initialize probe blocked "
                          f"{timeout_s:g}s and was killed — "
                          "terminal unresponsive"),
                "login": None, "server": None})
            continue
        info = {}
        for line in reversed((stdout or "").splitlines()):
            try:
                info = json.loads(line)
                break
            except (ValueError, TypeError):
                continue
        results.append({
            "path": path, "responsive": True,
            "ok": info.get("ok") is True,
            "error": info.get("error"),
            "login": info.get("login"),
            "server": info.get("server"),
            "connected": info.get("connected"),
            "symbols_present": info.get("symbols_present") or [],
            "resolved_symbol": info.get("resolved_symbol"),
            "history_bars": info.get("history_bars"),
            "history_error": info.get("history_error")})
    return results
