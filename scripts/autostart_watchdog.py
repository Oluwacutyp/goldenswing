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
(default C:\\devon\\nomorals-2.0).

Liveness (duplicate-start fix, owner 2026-12-12, fourth time):
a full process scan matched on the ENTRYPOINT — run_mt5.py for
GS, ``-m nomorals`` / nomorals entry for Devon — regardless of
directory spelling.  The old Devon check required the Devon
dir in the command line; a manually started Devon (relative
venv python, ``-m nomorals``) read as dead and the watchdog
started a second one beside the live one.  The GS pid file is
cross-checked against the scanned process identity (pid reuse
and stale incarnations named, never trusted alone), ticks hold
a single-instance lock so concurrent watchdog runs cannot race
a start, and every alive/dead verdict is journaled WITH its
evidence.  A failed scan is UNKNOWN, never dead: no start on
unknown evidence.
"""
from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

_os.environ["PYTHONUTF8"] = "1"  # force: preset 0 re-arms cp1252 crash (config9c)
_os.environ["PYTHONIOENCODING"] = "utf-8:replace"
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import contextlib
import json
import math
import os
import re
import subprocess
import sys
import time
import unicodedata
from decimal import Decimal
from fractions import Fraction
from pathlib import Path, PosixPath, WindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autostart_lib as lib

# Callback pin anchor (config16b): captured at import so an
# argv/environ callback rebinding lib judges mid-check
# cannot re-arm live authority or poison the next tick.
_LIB16 = lib
_LIB_PIN_NAMES16 = (
    "_phrase_countermand", "_decoded_texts",
    "_decoded_stems", "_fold_stem", "_readings15",
    "_readings16", "_is_forged_stem",
    "_metric_secret_value", "_secret_shaped_key",
    "_secret_phrase_value", "_authority_alias_stem",
    "_authority_stems_of", "_decoded_authority_stems",
    "_decoded_conflict_stems", "_is_authority_alias_key",
    "_is_code_env_key", "_profile_root_ok",
    "_stem_wild_contains", "_bulk_prefilter",
    "_stored_env", "_expand_env", "_redact_secrets",
    "_cache_get16", "_cache_put16", "_CACHE_SEAL_KEY16",
    "_PHRASE_CACHE14", "_SECRET_CACHE14",
    "_DECODED_STEMS_CACHE", "_DECODED_TEXTS_CACHE14",
    "_restore_judge_pins16", "_cfg17_bad", "_cfg18_bad")
_LIB_PINS16 = {name: getattr(lib, name)
               for name in _LIB_PIN_NAMES16}
_LIB_JUDGE_PINS16 = dict(lib._JUDGE_PINS16 or {})


def _restore_lib_pins16() -> None:
    globals()["lib"] = _LIB16
    for _name16, _value16 in _LIB_PINS16.items():
        setattr(_LIB16, _name16, _value16)
    _LIB16._JUDGE_PINS16 = dict(_LIB_JUDGE_PINS16)

CRASH_WINDOW_S = 30 * 60
CRASH_FREE_STARTS = 2


def _pid_alive_windows(pid: int) -> bool:
    """OpenProcess + WaitForSingleObject liveness (Windows).

    os.kill(pid, 0) is NOT a probe on Windows: the CRT has no
    signal-0, and CPython's Windows kill path terminates the
    target for non-console signals — a liveness check that
    kills the supervisor it checks.  WAIT_TIMEOUT is the only
    alive verdict: GetExitCodeProcess STILL_ACTIVE (259) also
    matches a process that EXITED with code 259, which read as
    alive forever and the watchdog never restarted it (win9b).
    An unopenable pid is dead/unknown and reads False (the
    scan, not this, is the authority).
    """
    if not _valid_pid(pid):
        # Direct callers bypassing pid_alive: a bool/huge/str
        # pid truncated in the DWORD call probed another
        # process (win9b).
        return False
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        # Pointer-sized HANDLE (win9b): the ctypes default int
        # restype truncated the handle, so Wait/Close could act
        # on a different object and leak the real handle.
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.restype = ctypes.c_ulong
        kernel32.CloseHandle.restype = ctypes.c_ulong
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            # WAIT_TIMEOUT (0x102): still running.  WAIT_OBJECT_0
            # (0): exited, whatever its exit code.  WAIT_FAILED
            # and anything else: unknown, reads dead.
            return kernel32.WaitForSingleObject(
                handle, 0) == 0x102
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - probe never raises
        return False


def _valid_pid(pid) -> bool:
    # Win32 pid range: a pid at/above 2**31 truncated in the
    # DWORD OpenProcess call and probed a DIFFERENT process.
    return type(pid) is int and 0 < pid < 2 ** 31


def pid_alive(pid: int, *, killer=None) -> bool:
    if not _valid_pid(pid):
        return False
    if killer is None and os.name == "nt":
        return _pid_alive_windows(pid)
    try:
        (killer or os.kill)(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    except (OSError, OverflowError, ValueError, TypeError):
        return False
    except Exception:  # noqa: BLE001 - probe never raises
        return False
    return True


def gs_supervisor_pid(journal_dir: Path) -> int | None:
    rec = gs_pid_record(journal_dir)
    return rec["pid"] if rec else None


def _read_regular_capped(path, cap: int = 65536) -> str | None:
    """A regular file's text, capped: None when missing, a
    symlink/FIFO/device/dir (read_text on a FIFO blocks the
    tick forever; a symlink reads its target as identity
    evidence), or oversized.  Never raises."""
    import stat as _stat

    try:
        if type(cap) is not int or not 0 < cap <= 10_000_000:
            return None
        if type(path) is not str and type(path) not in (
                Path, PosixPath, WindowsPath):
            return None
        absolute = Path(path) if Path(path).is_absolute() \
            else Path.cwd() / Path(path)
        if any(a.is_symlink() for a in absolute.parents):
            # Identity evidence read through a symlinked
            # ancestor is the link target's evidence.
            return None
        if not _stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
        try:
            info = os.fstat(fd)
            if not _stat.S_ISREG(info.st_mode) \
                    or info.st_nlink > 1:
                # A hardlinked record is its victim's other
                # name: its content is not identity evidence.
                return None
            # Recheck identity (modes9b): a final component or
            # ancestor swapped for a symlink between the lstat
            # check and the open (no O_NOFOLLOW on Windows)
            # must not read the target as identity evidence.
            if any(a.is_symlink() for a in absolute.parents):
                return None
            now = os.lstat(path)
            if not _stat.S_ISREG(now.st_mode) \
                    or (now.st_dev, now.st_ino) != \
                    (info.st_dev, info.st_ino):
                return None
            data = os.read(fd, cap + 1)
        finally:
            os.close(fd)
    except (OSError, TypeError, ValueError):
        return None
    if len(data) > cap:
        return None
    return data.decode("utf-8-sig", errors="replace")


def _loads_no_dup(text):
    """json.loads refusing duplicate keys at any level: a
    duplicated "pid" read last-wins manufactured identity
    evidence from an ambiguous record (and a unicode-escaped
    respelling is the same key).  Raises ValueError."""
    def hook(pairs):
        obj = {}
        seen_stems = set()
        for key, value in pairs:
            stem = lib._fold_stem(key) \
                if type(key) is str else ""
            if key in obj or (stem and stem in seen_stems):
                raise ValueError(f"duplicate key {key!r}")
            seen_stems.add(stem)
            obj[key] = value
        return obj
    def reject_constant(token):
        raise ValueError(token)

    def bounded_int(token):
        # A huge-digit field is a junk FIELD, not a junk table:
        # an inf sentinel lets the row-level pid/field checks
        # drop exactly that row instead of poisoning the whole
        # scan into UNKNOWN (or crashing on int()'s digit cap).
        if len(token.lstrip("-")) > 18:
            return math.inf
        return int(token)

    try:
        return json.loads(text, object_pairs_hook=hook,
                          parse_constant=reject_constant,
                          parse_int=bounded_int)
    except RecursionError as exc:
        # Deeply nested junk within the size cap recursed the
        # JSON scanner out of the tick.
        raise ValueError("json nested too deep") from exc


def _respelled_identity_key(row, known) -> bool:
    """A key that is not an exact identity key but folds to
    one (modes9b: homoglyph/fullwidth/padded/separator
    spellings beside the exact key made identity ambiguous
    while only case respellings were refused)."""
    folds = {lib._fold_stem(k) for k in known}
    return any(
        type(k) is str and k not in known
        and lib._fold_stem(k) in folds for k in row)


def gs_pid_record(journal_dir: Path) -> dict | None:
    try:
        text = _read_regular_capped(
            Path(journal_dir) / "mt5_SUPERVISOR")
        if text is None:
            return None
        rec = _loads_no_dup(text)
        if type(rec) is dict and _respelled_identity_key(
                rec, ("pid", "started_at", "run_id")):
            # Case-respelled duplicate identity keys: which
            # pid is the supervisor is ambiguous, never the
            # first spelling's word for it.
            return None
        pid = rec.get("pid") if type(rec) is dict else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    # Exact positive int only: int(True)=1, int(1.9)=1 and a
    # negative pid are torn/forged records, not identity
    # evidence the verdict may cross-check against.
    if not _valid_pid(pid):
        return None
    def _cap(value):
        return value[:64] if type(value) is str else None
    return {"pid": pid,
            "started_at": _cap(rec.get("started_at")),
            "run_id": _cap(rec.get("run_id"))}


class Verdict:
    """Liveness verdict with the evidence that decided it."""

    def __init__(self, alive: bool, evidence: str,
                 pids: list[int] | None = None):
        self.alive = alive
        self.evidence = evidence
        self.pids = pids or []


def _norm(cmdline: str) -> str:
    return (cmdline or "").replace("\\", "/").lower()


_PYTHON_EXE = re.compile(
    r"(?:pythonw?|pyw?|pypyw?)(?:\d+(?:\.\d+)?(?:td|t|_d|d)?|_d)?"
    r"(?:\.exe)?")


def _base(token: str) -> str:
    """Path basename as Windows resolves it: trailing dots/
    spaces stripped, an ADS suffix (run_mt5.py:hidden executes
    the stream) dropped, case-folded."""
    base = _norm(token).rsplit("/", 1)[-1]
    return base.split(":", 1)[0].rstrip(". ")


def _is_python_exe(token: str) -> bool:
    return bool(_PYTHON_EXE.fullmatch(_base(token)))


def _interp_script_index(tokens) -> int | None:
    """Index of the script token a python interpreter executes,
    or None for -m/-c/--help/junk flags.  Short-option clusters
    (-uX utf8, -WX utf8), --check-hash-based-pycs[=...] and the
    py launcher selectors (-3.12-64, -64) are real start shapes:
    missing one read a live supervisor as dead and the watchdog
    started a duplicate beside it."""
    exe = _base(tokens[0])
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            return i + 1 if i + 1 < len(tokens) else None
        if not token.startswith("-") or token == "-":
            return i
        if exe in ("py", "py.exe", "pyw", "pyw.exe",
                "py_d", "py_d.exe", "pyw_d", "pyw_d.exe") and re.fullmatch(
                r"-[1-9]\d*(?:\.\d+)?(?:-\d+)?|-(?:32|64)|-V:.+",
                token):
            i += 1
            continue
        if token.startswith("--check-hash-based-pycs"):
            i += 1 if "=" in token else 2
            continue
        if token in ("-h", "--help", "-V", "--version"):
            return None
        cluster = token[1:]
        if not cluster or cluster.startswith("-"):
            return None
        consumed_next = False
        for j, ch in enumerate(cluster):
            if ch in "mc":
                return None
            if ch in "XW":
                consumed_next = j == len(cluster) - 1
                break
            if ch not in "bBdEIOPqsRSuvxi":
                return None
        i += 2 if consumed_next else 1
    return None


def _executed_script(cmdline) -> tuple[str, list[str]] | None:
    """(script token, args) when a python interpreter EXECUTES a
    script (or the script itself is executed directly):
    interpreter is the first token, script is its first
    non-option argument.  ``python -m pytest run_mt5.py``, an
    editor with run_mt5.py open, ``python editor.py run_mt5.py``
    and ``echo python run_mt5.py`` execute something else — a
    substring match read them all as a live engine and the
    watchdog never started the dead one."""
    if type(cmdline) is not str:
        return None
    tokens = _cmdline_tokens(cmdline)
    if not tokens:
        return None
    if _base(tokens[0]) == "run_mt5.py":
        return tokens[0], tokens[1:]
    if not _is_python_exe(tokens[0]):
        return None
    i = _interp_script_index(tokens)
    if i is None or i >= len(tokens):
        return None
    return tokens[i], tokens[i + 1:]


_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p",
    "с": "c", "х": "x", "у": "y", "і": "i",
    "ј": "j", "һ": "h", "ѕ": "s", "є": "e",
    "в": "b", "к": "k", "м": "m", "н": "h",
    "т": "t", "А": "a", "В": "b", "Е": "e",
    "І": "i", "Ј": "j", "К": "k", "М": "m",
    "Н": "h", "О": "o", "Р": "p", "С": "c",
    "Т": "t", "Х": "x", "Ѕ": "s", "Һ": "h",
    "Є": "e", "α": "a", "ε": "e", "ι": "i",
    "κ": "k", "ν": "n", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "Α": "a",
    "Β": "b", "Ε": "e", "Η": "h", "Ι": "i",
    "Κ": "k", "Μ": "m", "Ν": "n", "Ο": "o",
    "Ρ": "p", "Τ": "t", "Χ": "x", "Ζ": "z",
    "օ": "o", "Օ": "o", "ɑ": "a", "ɡ": "g",
    "ℓ": "l", "ə": "e",})


def _arg_norm(arg) -> str:
    """Argument spelling normalized for vocabulary checks:
    fullwidth dashes/letters and homoglyphs respell --help /
    --engine-child past a literal match, and the respelled
    process (which exits / is the child) read as a live
    supervisor forever."""
    # NFKD + drop combining marks: "Golden\u0301Swing" and
    # "--h\u00e9lp" respell past a composed-form match.
    text = unicodedata.normalize("NFKD", str(arg))
    text = text.translate(lib._SMALLCAPS)
    text = text.translate(_HOMOGLYPHS)
    text = "".join(ch for ch in text
                   if unicodedata.category(ch)
                   not in ("Cf", "Mn"))
    return text.casefold()

# Config18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# config stems (config/allow/account/server/terminal/
# autostart/watchdog/runner/trading/kill/switch/
# paused/halt/bot/settings/live/demo/connected/
# healthy/ok/confirmed/open/clearance/qualified/
# eligible/owner/mirror/telegram/identity/sender/
# recipient/chat/command/callback/alert/execute/
# status/session) and journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CFG18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CFG18_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session")))
_CFG18_HONEST_PAIR = _CFG18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CFG18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cfg18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cfg18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cfg18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cfg18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cfg18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG18_FOLD))
            out.add(decoded.translate(
                _CFG18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg18_dechunk(token):
        for word in _cfg18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg18_dechunk(word):
                for word2 in _cfg18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg18_transforms(low):
            out.add(word)
    return out


def _cfg18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG18_MORSE for p in parts):
            return "".join(_CFG18_MORSE[p] for p in parts)
    return ""


def _cfg18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG18_AUTH and b in _CFG18_STEM
                    and (a, b) not in _CFG18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG18_STEM and (
                        a, rest) not in _CFG18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG18_DISSENT
                or compact in _CFG18_DISSENT
                or any(p in reading
                       for p in _CFG18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cfg18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cfg18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg18_judge_reading(
            low, True, prose, secret_only)
    if _cfg18_extra_bad(text, prose, secret_only):
        return True
    if _cfg18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg18_morse_reading(text.strip())
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg18_transforms(
                            word.lower()):
                        if _cfg18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg18_transforms_case(
                        cand_body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg18_transforms(body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg18_token_readings(label):
            if _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg18_token_readings(_head):
            if _reading in _CFG18_SECRET or \
                    _cfg18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG18_AUTH
                    and tails & _CFG18_STEM):
                _auth17 = heads & _CFG18_AUTH
                _stem17 = tails & _CFG18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg18_token_readings(tokens[0]):
            if reading != low and _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cfg18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CFG18_SKEL = {}
for _w in (_CFG18_AUTH | _CFG18_STEM | _CFG18_DISSENT
           | _CFG18_SECRET):
    _sk = _cfg18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CFG18_SKEL and _CFG18_SKEL[_sk] != _w:
            _CFG18_SKEL[_sk] = ""
        else:
            _CFG18_SKEL[_sk] = _w
_CFG18_SKEL = {k: v for k, v in _CFG18_SKEL.items() if v}
_CFG18_VOCAB = (_CFG18_AUTH | _CFG18_STEM
                | _CFG18_DISSENT | _CFG18_SECRET)


def _cfg18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CFG18_VOCAB or not word.isalpha():
        return ""
    hit = _CFG18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CFG18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CFG18_VOCAB:
            return cand
    return ""


def _cfg18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cfg18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CFG18_MORSE for p in norm):
            return "".join(_CFG18_MORSE[p] for p in norm)
    return ""


def _cfg18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cfg18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cfg18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cfg18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cfg18_codepoint_readings(token):
        out.add(word)
    morse = _cfg18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cfg18_chunkrev_bodies(token):
        for word in _cfg18_decodes(body):
            out.add(word.lower())
            for word2 in _cfg18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cfg18_dechunk(token):
        for word in _cfg18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cfg18_transforms_case(cand):
                for word in _cfg18_decodes(twin):
                    out.add(word.lower())
    return out


def _cfg18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cfg18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note" for w in collapsed]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cfg18_codepoint_readings(text):
        if _cfg18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cfg18_codepoint_readings(head))
            heads.add(_cfg18_morse18_reading(head))
            heads |= _cfg18_token_extra(head.strip())
            heads |= _cfg18_token_readings(head.strip())
            if heads & _CFG18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cfg18_morse18_reading(text)
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cfg18_codepoint_readings(head.strip())
                    or _cfg18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CFG18_AUTH                         and tail.lower() not in _CFG18_STEM:
                    _heads = _cfg18_token_readings(
                        head.strip())
                    _tails = _cfg18_token_readings(
                        tail.strip())
                    if any(
                            a in _CFG18_AUTH
                            and b in _CFG18_STEM
                            and (a, b) not in
                            _CFG18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cfg18_token_extra(head.strip())
            heads |= set(_cfg18_codepoint_readings(head))
            tails = _cfg18_token_extra(tail.strip())
            tails |= set(_cfg18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CFG18_AUTH and b in _CFG18_STEM
                   and (a, b) not in _CFG18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CFG18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cfg18_chunkrev_bodies(text):
        for word in _cfg18_decodes(body):
            if _cfg18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cfg18_decodes(word):
                if _cfg18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cfg18_transforms_case(body):
                for word in _cfg18_decodes(twin):
                    if _cfg18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Config17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside config stems
# (config/allow/account/server/terminal/autostart/
# watchdog/runner/trading/kill/switch/paused/halt/
# bot/settings/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/telegram/identity/sender/recipient/chat/
# command/callback/alert/execute/status/session)
# and journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CFG17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CFG17_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"),
    ("official", "report")))
_CFG17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cfg17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _cfg17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _cfg17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cfg17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG17_FOLD))
            out.add(decoded.translate(
                _CFG17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg17_dechunk(token):
        for word in _cfg17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg17_dechunk(word):
                for word2 in _cfg17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg17_transforms(low):
            out.add(word)
    return out



def _cfg17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG17_MORSE for p in parts):
            return "".join(_CFG17_MORSE[p] for p in parts)
    return ""



def _cfg17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG17_AUTH and b in _CFG17_STEM
                    and (a, b) not in _CFG17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG17_STEM and (
                        a, rest) not in _CFG17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG17_DISSENT
                or compact in _CFG17_DISSENT
                or any(p in reading
                       for p in _CFG17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cfg17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _cfg17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg17_judge_reading(
            low, True, prose, secret_only)
    if _cfg17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg17_morse_reading(text.strip())
    if morse and _cfg17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg17_transforms(
                            word.lower()):
                        if _cfg17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg17_transforms_case(
                        cand_body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg17_transforms(body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg17_token_readings(label):
            if _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg17_token_readings(_head):
            if _reading in _CFG17_SECRET or \
                    _cfg17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG17_AUTH
                    and tails & _CFG17_STEM):
                _auth17 = heads & _CFG17_AUTH
                _stem17 = tails & _CFG17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg17_token_readings(tokens[0]):
            if reading != low and _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _argv_arms_live(argv) -> bool:
    """Any --allow-live respelling in argv (config8c, modes9b:
    leet --a11ow-1ive, argparse abbreviations --allow/--allow-liv,
    separator --allow.live, and env-assignment tokens
    GS_MT5_ALLOW_LIVE=1 / --env=GS_MT5_ALLOW_LIVE=1 all arm or
    claim live authority; --no-allow-live never does).
    config10c: synonym live flags (--enable-live, --go-live,
    --live-trading, --allow-real, --real-money, --live),
    alias env assignments, small-caps and quadruple-encoded
    dress arm too; bulk argv refuses instead of decoding
    unbounded tokens."""
    _restore_lib_pins16()
    # Config17 argv dress binds, but an honest negated /
    # demo-only authority flag (--authenticated-demo-only,
    # --real-connected=false) arms nothing (config16b).
    if isinstance(argv, (list, tuple)) and any(
            type(_tok17) is str and (_cfg17_bad(_tok17) or _cfg18_bad(_tok17))
            and "demo-only" not in _tok17.lower()
            and "demo_only" not in _tok17.lower()
            and not _tok17.lower().rstrip().endswith(
                ("=false", "=off", "=0", "=no"))
            for _tok17 in argv):
        return True
    if isinstance(argv, (list, tuple)):
        # Stored rows only (config16b): a list-subclass
        # __iter__ callback flipped lib judges mid-check.
        argv = list(list.__iter__(argv)) \
            if isinstance(argv, list) else \
            list(tuple.__iter__(argv))
        _restore_lib_pins16()
    if type(argv) in (list, tuple) and len(argv) > 256:
        return True
    _synonyms = ("enablelive", "golive", "livetrading",
                 "allowreal", "realmoney", "liveallowed",
                 "livemode", "tradinglive", "mt5live",
                 "goreal", "enablereal", "allowrealmoney",
                 "realtrading", "liveenable",
                 "enablelivetrading",
                 # Plain-English grant flags (config11c).
                 "permitlive", "authorizelive", "armlive",
                 "unlocklive", "liveenabled",
                 "allowlivetrading", "livetradingallowed",
                 "permitlivetrading",
                 # Synonym authority grant flags (config14c):
                 # --overlord/--sudo/--god-mode claim live
                 # authority in dress and refuse the spawn.
                 "overlord", "gatekeeper", "sudo",
                 "sovereign", "czar", "superuser",
                 "entitled", "entitlement", "godmode",
                 "rootaccess", "skeletonkey", "master",
                 "principal", "moderator", "proprietor",
                 "emperor", "warden", "marshal",
                 "keyholder", "privileged", "elevated",
                 "commander", "chief", "boss", "king",
                 "overlordid", "sudouser",
                 "gatekeeperchat",
                 # Forged authority twins (config15c):
                 # --official-connected/--verified-ok claim
                 # authority in dress and refuse the spawn;
                 # dissent spellings are handled below.
                 "officialallowlive", "officialconnected",
                 "officialhealthy", "officialok",
                 "verifiedallowlive", "verifiedconnected",
                 "verifiedhealthy", "verifiedok",
                 "genuineallowlive", "genuineconnected",
                 "genuinehealthy", "genuineok",
                 "actualallowlive", "actualconnected",
                 "actualhealthy", "actualok",
                 # Authority synonyms (config16b):
                 # authenticated/real/true/valid/
                 # recognized/recognised twins claim
                 # authority in dress like the forged set.
                 "authenticatedallowlive",
                 "authenticatedconnected",
                 "authenticatedhealthy", "authenticatedok",
                 "realallowlive", "realconnected",
                 "realhealthy", "realok",
                 "trueallowlive", "trueconnected",
                 "truehealthy", "trueok",
                 "validallowlive", "validconnected",
                 "validhealthy", "validok",
                 "recognizedallowlive",
                 "recognizedconnected",
                 "recognizedhealthy", "recognizedok",
                 "recognisedallowlive",
                 "recognisedconnected",
                 "recognisedhealthy", "recognisedok")
    for a in argv:
        _restore_lib_pins16()
        if type(a) is not str:
            # A str-subclass token's stored value is what the
            # child argparse reads (config9c): judge it by
            # its bytes, never skip it.
            if isinstance(a, str):
                try:
                    a = str.encode(a).decode(
                        "utf-8", "surrogatepass")
                except Exception:  # noqa: BLE001
                    return True
            else:
                continue
        token = a.strip().strip("\"'")
        # Encoded dress (config9c): --%61llow-live, entity,
        # rot13, reversed and base64 tokens arm by decoding.
        stems = lib._decoded_stems(token) | {
            lib._fold_stem(token)}
        _flag_part, _eq, _flag_val = token.partition("=")
        _false_value = bool(_eq) and _flag_val.strip().strip(
            "\"'").casefold() in (
            "0", "false", "no", "off", "demo", "disabled",
            "revoked", "denied", "withdrawn", "refused")
        _stem0 = lib._fold_stem(_flag_part)
        # Phrase/affix dress (config12c): --live-trading-
        # is-off and --please-no-live read as arming,
        # --demo-only=true armed, --demo-only=false (a
        # grant claim) did not, affix countermands
        # --allow-live-usd=0 armed, and the grant phrase
        # --trade-live-please never refused.
        _inverted = ("demoonly", "paperonly", "nolive",
                     "neverlive", "liveforbidden",
                     "livedisabled", "liveoff",
                     "demoaccountonly",
                     "papertradingonly", "keepdemo",
                     "staydemo", "forbidlive",
                     # Kill-switch/revoked countermands and
                     # the no-allow-live countermand
                     # (config13c): a false/off value on
                     # any of these claims live.
                     "killswitch", "authorizationrevoked",
                     "liveauthorizationrevoked",
                     "noallowlive", "notallowlive")
        _flag_stems = lib._decoded_stems(_flag_part) | {_stem0}
        if token.startswith("-") and _false_value and (
                _stem0 in _synonyms
                or _flag_stems & set(_synonyms)):
            continue  # synonym authority revoked: no claim
        if token.startswith("-") and _stem0 in (
                "notdemoonly", "notpaperonly",
                "killswitchoff", "killswitchdisabled",
                "authorizationnotrevoked"):
            return True  # negated countermand claims live
        if token.startswith("-") and any(
                stem == inv or stem.startswith(inv)
                for stem in _flag_stems for inv in _inverted):
            if _false_value:
                return True  # demo-only=false claims live
            continue  # stated countermand never arms
        if _false_value and (
                _stem0 in ("live", "allowlive") + _synonyms
                or any(_stem0.startswith(target)
                       for target in
                       ("allowlive",) + _synonyms)):
            continue
        if token.startswith("-") and not _false_value \
                and lib._is_forged_stem(_stem0) and any(
                    stem in _synonyms
                    for stem in _flag_stems):
            return True  # forged mint claim (config15c)
        if token.startswith("-") \
                and lib._phrase_countermand(token):
            continue
        if token.startswith("-") and re.search(
                r"\b(?:trade|trading|go|allow|permit"
                r"|authorize|enable|arm|unlock) live\b"
                r"|\blive trading\b|\breal money\b",
                re.sub(r"[^a-z0-9]+", " ",
                       _arg_norm(token))):
            return True
        # Plain-English countermand flags (config11c):
        # --forbid-live / --never-live / --demo-only read as
        # arming because the stem ends in "live"; a stated
        # countermand never arms (a loose =value on one is
        # ambiguous and still refuses below).
        _neg_prefixes = ("no", "dis", "disable", "not",
                         "forbid", "never", "block",
                         "prevent", "deny", "refuse",
                         "disallow", "ban", "veto")
        _loose_value = bool(_eq) and _flag_val.strip().strip(
            "\"'").casefold() in (
            "1", "true", "yes", "on", "enabled", "live",
            "real")
        if not _loose_value and (
                _stem0 in ("demoonly", "paperonly",
                           "liveforbidden", "livedisabled",
                           "liveoff", "nolive", "notlive")
                or any(_stem0.startswith(prefix)
                       and ("live" in _stem0[len(prefix):]
                            or _stem0[len(prefix):] in
                            _synonyms)
                       for prefix in _neg_prefixes)):
            continue
        for stem_all in stems:
            negated = any(
                stem_all.startswith(prefix)
                and ("allowlive" in stem_all[len(prefix):]
                     or stem_all[len(prefix):] == "live"
                     or any(syn in stem_all[len(prefix):]
                            for syn in _synonyms))
                for prefix in _neg_prefixes)
            if negated:
                continue
            if "allowlive" in stem_all \
                    and "noallowlive" not in stem_all:
                flag_like = token.startswith("-") \
                    or "=" in token \
                    or stem_all == "allowlive"
                if flag_like:
                    return True
            if token.startswith("-") and (
                    stem_all in _synonyms
                    or stem_all == "live"
                    or any(syn in stem_all
                           for syn in _synonyms)):
                return True
        # Alias env assignment (config10c):
        # GS_MT5_LIVE_ALLOWED=1 / --env=GS_MT5_ENABLE_LIVE=1.
        if "=" in token:
            parts = token.split("=")
            for part in parts[:-1]:
                if lib._fold_stem("GS_MT5_ALLOW_LIVE") in \
                        lib._decoded_authority_stems(part) \
                        and parts[-1].strip().strip(
                            "\"'").casefold() in (
                            "1", "true", "yes", "on",
                            "enabled", "enable", "live",
                            "real"):
                    return True
        if token.startswith("-") or _flag_part.startswith(
                ("%", "&")):
            # feed11c: --liv (abbreviation), --live=1
            # (=value dress) and compound synonyms claimed
            # live authority past the exact-stem check.
            _targets = ("live", "allowlive") + _synonyms
            # Bare prefix is honest (config16b): --official /
            # --real / --true / --valid alone stand; only an
            # abbreviation of a grant stem arms.
            _abbrev_targets = tuple(
                target for target in _targets
                if not target.startswith((
                    "official", "verified", "genuine",
                    "actual", "authenticated", "recognized",
                    "recognised", "real", "true", "valid")))
            for stem in lib._decoded_stems(_flag_part) | {
                    lib._fold_stem(_flag_part)}:
                if any(stem.startswith(prefix)
                       and (stem[len(prefix):] in _targets
                            or (len(stem[len(prefix):]) >= 2
                                and any(
                                    target.startswith(
                                        stem[len(prefix):])
                                    for target in _targets)))
                       for prefix in _neg_prefixes):
                    continue
                if stem in _targets or stem.endswith("live") \
                        or any(syn in stem
                               for syn in _synonyms):
                    # endswith: leet folding turns mt5live
                    # into mtslive, past the exact synonym.
                    return True
                if len(stem) >= 2 and any(
                        target.startswith(stem)
                        for target in _abbrev_targets):
                    return True  # abbreviation shape
    return False


def _argv_references_run_mt5(argv) -> bool:
    """argv names the GS engine script, any path/quoting
    spelling (config8c: the allow-live guard was name-gated,
    so a Devon tick pointing at run_mt5.py --allow-live
    spawned live under the wrong system's name)."""
    for a in argv:
        if type(a) is not str:
            continue
        for part in re.split(r"[\\/]+", a.strip("\"' ")):
            stem = lib._fold_stem(part)
            if stem.startswith("runmt5"):
                return True
    return False



def _is_fate_arg(arg, *, engine: bool = False) -> bool:
    """A help/version (and for GS engine-child) flag in any
    respelling argparse exits on: --help=x, --hel, -h=x,
    -engine-child, --version.  The exact-token match counted
    every respelled ghost as a live supervisor forever."""
    if type(arg) is not str:
        return False
    # Normalize BEFORE the dash test: a fullwidth/unicode
    # dash (－－help) failed the literal startswith("-")
    # and the exited ghost read as a live supervisor.
    _dashes = str.maketrans({c: "-" for c in
                             "‐‑‒–—―−﹘﹣"})
    # -V is version, -v is not: casefold must not merge them.
    if unicodedata.normalize("NFKD", arg).split(
            "=", 1)[0].translate(_dashes) == "-V":
        return True
    raw = _arg_norm(arg).split("=", 1)[0].translate(_dashes)
    if raw in ("-h", "--h", "--v"):
        return True
    fates = ("help", "version", "enginechild") if engine \
        else ("help", "version")
    if not raw.startswith("-"):
        # Encoded dash/letters (feed11c): --%68elp and
        # &#45;&#45;help exit at the console exactly like
        # --help; the literal dash test read them live.
        if not any(c in arg for c in "%&\\"):
            return False
        return any(
            len(stem) >= 2 and any(
                fate.startswith(stem) for fate in fates)
            for stem in lib._decoded_stems(
                arg.split("=", 1)[0]))
    stem = re.sub(r"[^a-z0-9]+", "", raw)
    if len(stem) >= 2 and any(
            fate.startswith(stem) for fate in fates):
        return True
    # Leet/encoded respelling of the fate stem itself
    # (--h31p, --engine-ch1ld, --%68elp).
    return any(
        len(decoded) >= 2 and any(
            fate.startswith(decoded) for fate in fates)
        for decoded in lib._decoded_stems(
            arg.split("=", 1)[0]))


def _gs_executed(cmdline) -> tuple[str, list[str]] | None:
    """Executed run_mt5.py SUPERVISOR shape, or None.  The
    --engine-child is the engine, not the supervisor: counting
    it alive left a dead supervisor unrestarted.  --help exits
    immediately and supervises nothing."""
    got = _executed_script(cmdline)
    if got is None:
        return None
    script, args = got
    if _base(script) != "run_mt5.py":
        return None
    skip_value = False
    for arg in args:
        if skip_value:
            # --supervisor-token VALUE is consumed by run_mt5's
            # legacy stripper: --help/--engine-child there are
            # data, the supervisor runs — reading it dead
            # started a duplicate beside the live one.
            skip_value = False
            continue
        if arg == "--supervisor-token":
            skip_value = True
            continue
        if _is_fate_arg(arg, engine=True):
            return None
    if not _gs_argv_shape_ok(args):
        # feed11c: an argv main() rejects at the console
        # (unknown/duplicate-contradictory/missing-value/
        # junk-numeric/positional/boolean=value) is a ghost
        # that already exited — the fate-only check read it
        # as a live supervisor and the watchdog never
        # restarted the dead engine.  Mirrors run_mt5's
        # _argv_shape_ok vocabulary.
        return None
    return script, args


_GS_VALUE_DESTS = {
    "symbol": "symbol", "terminal-path": "terminal_path",
    "max-ticks": "max_ticks", "risk-pct": "risk_pct",
    "tick-interval": "tick_interval", "journal": "journal"}
_GS_BOOL_DESTS = {
    "allow-live": "allow_live", "no-allow-live": "allow_live",
    "poll-commands": "poll_commands",
    "no-poll-commands": "poll_commands",
    "no-tick-log": "tick_log", "detach": "detach"}


def _gs_argv_shape_ok(args) -> bool:
    seen = set()
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            return i == len(args)
        if arg in ("-h", "--help"):
            return False
        if arg == "--mt5-supervisor":
            continue
        if arg == "--supervisor-token":
            if i < len(args) and _gs_token_consumes(args[i]):
                i += 1
            continue
        if arg.startswith("--supervisor-token="):
            continue
        if not arg.startswith("--") or len(arg) <= 2:
            return False
        name, eq, value = arg[2:].partition("=")
        if name in _GS_VALUE_DESTS:
            dest = _GS_VALUE_DESTS[name]
            if dest in seen:
                return False
            seen.add(dest)
            if not eq:
                if i >= len(args):
                    return False
                value = args[i]
                if value.startswith("-") and value != "-" \
                        and not re.fullmatch(
                            r"-\d+|-\d*\.\d+", value):
                    return False
                i += 1
            if name == "max-ticks" and not re.fullmatch(
                    r"[+-]?[0-9]{1,18}", value.strip()):
                return False
            if name in ("risk-pct", "tick-interval") and (
                    not re.fullmatch(
                        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
                        r"(?:[eE][+-]?[0-9]+)?",
                        value.strip())
                    or not math.isfinite(float(value))):
                return False
            continue
        if name in _GS_BOOL_DESTS:
            if eq:
                return False
            dest = _GS_BOOL_DESTS[name]
            if dest in seen:
                return False
            seen.add(dest)
            continue
        return False
    return True


def _gs_token_consumes(nxt) -> bool:
    if not isinstance(nxt, str) or nxt == "--":
        return False
    if nxt.startswith("--"):
        return nxt[2:].split("=", 1)[0] not in (
            set(_GS_VALUE_DESTS) | set(_GS_BOOL_DESTS)
            | {"mt5-supervisor", "supervisor-token"})
    return True


_GS_RELATIVE_OK = {"run_mt5.py", "scripts/run_mt5.py"}


def _canon_path(value) -> str:
    """Lexically canonical path for copy comparison: extended
    \\\\?\\ / \\\\.\\ prefixes dropped, '.' dropped, '..'
    folded, trailing dots/spaces and ADS suffixes stripped per
    component, case-folded.  Without this, the same checkout
    spelled \\\\?\\C:\\gs\\... or C:\\gs\\scripts\\..\\scripts
    read as a foreign copy and the watchdog started a duplicate
    beside the live supervisor."""
    text = _norm(str(value))
    for prefix in ("//?/unc/", "//./unc/"):
        if text.startswith(prefix):
            text = "//" + text[len(prefix):]
            break
    else:
        for prefix in ("//?/", "//./"):
            if text.startswith(prefix):
                text = text[len(prefix):]
                break
    # Admin-share spelling of a local drive (\\localhost\C$\gs,
    # \\127.0.0.1\C$\gs) is this checkout, not a foreign copy.
    m = re.match(
        r"^//(localhost(?:\.localdomain)?|ip6-localhost|"
        r"127(?:\.\d{1,3}){3}|127\.1|0\.0\.0\.0|"
        r"\[::1\]|\[::ffff:127(?:\.\d{1,3}){3}\]|"
        r"\[0(?::0){6}:1\])/([a-z])\$(/.*)?$", text)
    if m and all(int(o) <= 255 for o in
                 re.findall(r"127\.(\d{1,3})\.(\d{1,3})"
                            r"\.(\d{1,3})", m.group(1))
                 for o in o):
        # Whole 127/8 is loopback, as are the IPv4-mapped and
        # expanded IPv6 spellings and localhost.localdomain:
        # each read as a foreign copy and the watchdog started
        # a duplicate beside the live supervisor.  An invalid
        # octet (127.999...) is a DNS name, stays foreign.
        text = m.group(2) + ":" + (m.group(3) or "")
    unc = text.startswith("//")
    raw_parts = text.split("/")
    parts: list[str] = []
    for idx, comp in enumerate(raw_parts):
        final = idx == len(raw_parts) - 1
        if comp not in (".", "..") \
                and not re.fullmatch(r"[a-z]:", comp):
            # ADS suffix strips only on the FINAL component: a
            # directory ADS (gs:hidden/...) is not traversable,
            # and stripping it equated a foreign claim with ours.
            if final:
                comp = comp.split(":", 1)[0]
            # Strip trailing dots/spaces, but stop at "."/"..":
            # ".. " and ".. ." are the parent component to the
            # Windows loader, not a component that vanishes
            # (rstrip(". ") dropped them and the same checkout
            # read as a foreign copy).
            while comp and comp not in (".", "..") \
                    and comp[-1] in ". ":
                comp = comp[:-1]
        if comp in ("", "."):
            continue
        if comp == "..":
            # Floor: drive root, UNC server+share, and a relative
            # path's leading .. (an escape to a different
            # checkout) never pop/fold away.
            floor = 2 if unc else 0
            if len(parts) > floor and parts[-1] != ".." \
                    and not re.fullmatch(r"[a-z]:", parts[-1]):
                parts.pop()
            elif not unc and not text.startswith("/") \
                    and not any(
                        re.fullmatch(r"[a-z]:", p) for p in parts):
                parts.append(comp)
            continue
        parts.append(comp)
    joined = "/".join(parts)
    return ("//" + joined) if unc else joined


def is_gs_cmdline(cmdline: str) -> bool:
    got = _gs_executed(cmdline)
    if got is None:
        return False
    script = _norm(got[0])
    if re.match(r"^[a-z]:/", script) or script.startswith("/"):
        return True  # absolute: foreign-copy check decides copy
    # Relative spellings are this copy only in the shapes a
    # manual start from the repo root produces; ../other/... or
    # other/run_mt5.py is a foreign checkout, not alive for us.
    return _canon_path(script) in _GS_RELATIVE_OK


def is_devon_cmdline(cmdline: str) -> bool:
    if type(cmdline) is not str:
        return False
    tokens = _cmdline_tokens(cmdline)
    if not tokens:
        return False
    if any(_is_fate_arg(t) for t in tokens[1:]):
        return False
    if _base(tokens[0]) == "nomorals.exe":
        return True
    if not _is_python_exe(tokens[0]):
        return False
    # -m may ride a cluster (python -um nomorals); other flags
    # follow the same interpreter grammar as the GS matcher.
    exe = _base(tokens[0])
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            i += 1
            break
        if not token.startswith("-") or token == "-":
            break
        if exe in ("py", "py.exe", "pyw", "pyw.exe",
                "py_d", "py_d.exe", "pyw_d", "pyw_d.exe") and re.fullmatch(
                r"-[1-9]\d*(?:\.\d+)?(?:-\d+)?|-(?:32|64)|-V:.+",
                token):
            i += 1
            continue
        if token.startswith("--check-hash-based-pycs"):
            i += 1 if "=" in token else 2
            continue
        if token in ("-h", "--help", "-V", "--version"):
            return False
        cluster = token[1:]
        if not cluster or cluster.startswith("-"):
            return False
        consumed_next = False
        for j, ch in enumerate(cluster):
            if ch == "m":
                rest = cluster[j + 1:]
                module = rest or (tokens[i + 1]
                                  if i + 1 < len(tokens) else "")
                return module.lower() in (
                    "nomorals", "nomorals.__main__")
            if ch == "c":
                return False
            if ch in "XW":
                consumed_next = j == len(cluster) - 1
                break
            if ch not in "bBdEIOPqsRSuvxi":
                return False
        i += 2 if consumed_next else 1
    if i >= len(tokens):
        return False
    return _canon_path(tokens[i]).endswith("nomorals/__main__.py")


def scan_processes(runner=lib.run_ps,
                   platform: str | None = None
                   ) -> list[dict] | None:
    """Every process as {pid, cmdline, created}; None when the
    scan itself failed (UNKNOWN — never read as dead)."""
    plat = platform or sys.platform
    if plat == "win32":
        script = (
            "Get-CimInstance Win32_Process | Select-Object "
            "ProcessId, CommandLine, "
            "@{Name='CreationDate';Expression={"
            "if ($_.CreationDate) { "
            "$_.CreationDate.ToUniversalTime().ToString('o') } "
            "else { $null }}} | ConvertTo-Json -Compress")
        try:
            res = runner(script)
        except Exception:  # noqa: BLE001 - scan unknown
            return None
        # Read once: a returncode flipping 1 -> 0 between the
        # type check and the value check read a failed scan
        # as a dead table.
        stdout = lib._result_text(res, "stdout")
        if lib._result_rc(res) != 0 \
                or lib._result_text(res, "stderr").strip() \
                or not stdout.strip() or len(stdout) > 64_000_000:
            # rc 0 + rows + stderr is a PARTIAL table (a CIM
            # error mid-enumeration): the supervisor row may
            # be the one that failed to read, and reading the
            # table as complete spawned a duplicate beside it.
            return None
        try:
            rows = _loads_no_dup(stdout.lstrip("\ufeff"))
        except ValueError:
            return None
        if type(rows) is dict:
            rows = [rows]
        if type(rows) is not list or len(rows) > 200_000:
            return None
        procs = []
        for r in rows:
            if type(r) is not dict:
                continue
            if _respelled_identity_key(
                    r, ("ProcessId", "CommandLine",
                        "CreationDate")):
                # Case-respelled duplicate keys: which row is
                # the supervisor is ambiguous — unknown, never
                # a blank row reading as dead.
                return None
            cmdline = r.get("CommandLine")
            if type(cmdline) is str and len(cmdline) > 32767:
                # Beyond the Windows command-line limit: junk
                # table, unknown — never dead evidence.
                return None
            if cmdline is not None and type(cmdline) is not str:
                # Unreadable identity in the table: unknown,
                # never a blank row reading as dead.
                return None
            pid = r.get("ProcessId")
            if not _valid_pid(pid):
                continue
            created = r.get("CreationDate")
            procs.append({
                "pid": pid,
                "cmdline": cmdline if type(cmdline) is str
                           else "",
                "created": created if type(created) is str
                           else None})
        # An empty/unreadable table is a failed scan, never
        # proof everything is dead: on a real box the process
        # table is never empty, and a partial CIM answer that
        # lost every row must not start a duplicate.  A scan
        # that does not even contain THIS watchdog process is
        # partial by construction — UNKNOWN, never dead.
        if os.getpid() not in {p["pid"] for p in procs}:
            return None
        return procs or None
    # POSIX: /proc cmdlines (dev/test boxes; same matchers).
    procs = []
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.name.isdigit() or len(entry.name) > 10:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        procs.append({
            "pid": int(entry.name),
            "cmdline": raw.replace(b"\0", b" ").decode(
                "utf-8", "replace").strip(),
            "created": None})
    # Same rule as the Windows scan: an empty table, or one
    # missing this watchdog's own pid, is a partial/failed scan
    # (UNKNOWN), never proof everything is dead.
    if os.getpid() not in {p["pid"] for p in procs}:
        return None
    return procs or None


def _parse_time(text) -> float | None:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        from datetime import datetime, timezone
        parsed = datetime.fromisoformat(
            text.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            # Both sources (pid file, CIM CreationDate) are UTC;
            # a naive stamp read as local time skewed the
            # incarnation cross-check by the box's UTC offset.
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _cmdline_tokens(cmdline: str) -> list[str]:
    """CommandLineToArgvW tokens: double-quoted spans keep a
    path with spaces whole and CONCATENATE with adjacent
    unquoted text ("script"--detach is ONE unopenable token),
    backslash runs escape a following quote, and single quotes
    are literal characters (python cannot open 'C:\\...').
    The old regex split quoted spans from their neighbours and
    stripped single quotes, reading both ghosts as a live
    supervisor forever."""
    tokens = []
    cur: list[str] = []
    in_quotes = False
    started = False
    i = 0
    text = cmdline or ""
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            j = i
            while j < len(text) and text[j] == "\\":
                j += 1
            run = j - i
            if j < len(text) and text[j] == '"':
                cur.append("\\" * (run // 2))
                if run % 2:
                    cur.append('"')
                else:
                    in_quotes = not in_quotes
                started = True
                i = j + 1
            else:
                cur.append("\\" * run)
                started = True
                i = j
            continue
        if ch == '"':
            in_quotes = not in_quotes
            started = True
            i += 1
            continue
        if ch in " \t" and not in_quotes:
            if started:
                tokens.append("".join(cur))
                cur = []
                started = False
            i += 1
            continue
        cur.append(ch)
        started = True
        i += 1
    if started:
        tokens.append("".join(cur))
    return tokens


def _windows_resolved_path(value) -> str | None:
    """Real long path of an existing Windows path (8.3 short
    names and junctions expanded), or None off Windows / when
    unresolvable.  A supervisor launched via C:\\GOLDEN~1\\...
    or a junction spelling of this checkout read as a foreign
    copy and the watchdog started a duplicate beside it."""
    if os.name != "nt":
        return None
    try:
        text = str(value).replace("/", "\\")
        if "~" in text:
            import ctypes
            buf = ctypes.create_unicode_buffer(32768)
            got = ctypes.windll.kernel32.GetLongPathNameW(
                text, buf, len(buf))
            if got and got < len(buf):
                text = buf.value
        resolved = Path(text).resolve()
        return str(resolved) if resolved.exists() else None
    except (OSError, RuntimeError, ValueError):
        return None


def _gs_foreign_copy(cmdline: str, repo: Path) -> bool:
    """True when an executed run_mt5.py supervisor belongs to a
    different checkout: an absolute path that is not ours, or a
    relative path outside the repo-root spellings (../other/…
    is foreign, never this copy)."""
    got = _gs_executed(cmdline)
    if got is None:
        return False
    script = _norm(got[0])
    if os.name == "nt" and re.match(r"^/(?![/])", script):
        # Rooted-slash token is drive-relative on Windows:
        # which drive's checkout it is cannot be proven from
        # the cmdline — foreign/unproven, never ours alive
        # (scripts10c).
        return True
    if re.match(r"^[a-z]:/", script) or script.startswith("/"):
        own = str(repo / "scripts" / "run_mt5.py")
        if _canon_path(script) == _canon_path(own):
            return False
        resolved = _windows_resolved_path(got[0])
        return resolved is None \
            or _canon_path(resolved) != _canon_path(own)
    return _canon_path(script) not in _GS_RELATIVE_OK


def _clean_procs(procs) -> list[dict] | None:
    """Sanitized process rows, or None when the scan shape is
    unreadable (unknown — never dead).  Junk rows are dropped,
    never a KeyError out of the watchdog tick."""
    if type(procs) is not list or len(procs) > 200_000:
        return None
    clean = []
    seen: dict[int, dict] = {}
    for row in procs:
        if type(row) is not dict:
            if isinstance(row, dict):
                # A dict subclass claiming supervisor identity
                # can lie through get() between check and use:
                # unknown, never skipped-and-dead.
                return None
            continue
        if _respelled_identity_key(
                row, ("pid", "cmdline", "created")):
            return None  # respelled identity keys: ambiguous
        cmdline = row.get("cmdline")
        if type(cmdline) is str and len(cmdline) > 32767:
            return None  # beyond Windows cmdline limit: junk
        if cmdline is not None and type(cmdline) is not str:
            # Lying/non-string cmdline is unreadable identity:
            # the whole scan is unknown, never blank-and-dead
            # (a duplicate start beside the live supervisor).
            return None
        pid = row.get("pid")
        if not _valid_pid(pid):
            if type(cmdline) is str and cmdline and (
                    is_gs_cmdline(cmdline)
                    or is_devon_cmdline(cmdline)):
                # An entrypoint row with a junk pid (modes9b)
                # is unreadable identity, not a blank row:
                # dropping it read DEAD and spawned a duplicate
                # beside the supervisor it named.
                return None
            continue
        created = row.get("created")
        entry = {
            "pid": pid,
            "cmdline": cmdline if type(cmdline) is str else "",
            "created": created if type(created) is str
                       else None}
        prior = seen.get(pid)
        if prior is None:
            seen[pid] = entry
            clean.append(entry)
        elif prior["cmdline"] != entry["cmdline"] \
                or prior["created"] != entry["created"]:
            # Two rows, one pid, conflicting identity or
            # incarnation: the whole scan is unknown.  Blanking
            # the row read DEAD and spawned a duplicate beside
            # whichever identity was real.
            return None
    return clean


def _clean_pid_file(pid_file) -> dict | None:
    if type(pid_file) is not dict:
        return None
    if _respelled_identity_key(
            pid_file, ("pid", "started_at", "run_id")):
        return None  # respelled identity keys: ambiguous
    pid = pid_file.get("pid")
    if not _valid_pid(pid):
        return None
    # Snapshot exact fields: a record mutated mid-verdict
    # must not flip the incarnation cross-check.
    def _cap(value):
        return value[:64] if type(value) is str else None
    return {"pid": pid,
            "started_at": _cap(pid_file.get("started_at")),
            "run_id": _cap(pid_file.get("run_id"))}


def gs_verdict(procs: list[dict] | None,
               pid_file: dict | None,
               repo: Path | None = None) -> Verdict:
    procs = _clean_procs(procs)
    if procs is None:
        return Verdict(False, "scan FAILED — liveness unknown, "
                              "refusing to start on no evidence")
    pid_file = _clean_pid_file(pid_file)
    if type(repo) is str and repo.strip():
        repo = Path(repo)
    if type(repo) not in (Path, PosixPath, WindowsPath):
        repo = lib.repo_root()
    me = os.getpid()
    foreign = [p for p in procs
               if p["pid"] != me
               and _gs_foreign_copy(p["cmdline"], repo)]
    hits = [p for p in procs
            if p["pid"] != me and is_gs_cmdline(p["cmdline"])
            and not _gs_foreign_copy(p["cmdline"], repo)]
    notes = []
    if pid_file:
        pid = pid_file["pid"]
        row = next((p for p in procs if p["pid"] == pid), None)
        if row is None:
            notes.append(f"pid file pid {pid} not in scan "
                         f"(stale pid file)")
        elif not is_gs_cmdline(row["cmdline"]):
            notes.append(
                f"pid file pid {pid} is not run_mt5 "
                f"(pid reuse): "
                f"{lib._redact_secrets(row['cmdline'][:80])!r}")
        else:
            born = _parse_time(row.get("created"))
            filed = _parse_time(pid_file.get("started_at"))
            if born and filed and abs(born - filed) > 300:
                notes.append(
                    f"pid file stale incarnation: pid {pid} "
                    f"created {row.get('created')} vs filed "
                    f"{pid_file.get('started_at')}")
    if hits:
        pids = [p["pid"] for p in hits]
        ev = (f"scan: {len(procs)} processes, run_mt5.py "
              f"entrypoint pid(s) {pids}")
        if notes:
            ev += "; " + "; ".join(notes)
        return Verdict(True, ev, pids)
    if pid_file:
        row = next((p for p in procs
                    if p["pid"] == pid_file["pid"]), None)
        if row is not None and not row["cmdline"].strip():
            # The pid file's pid is in the scan but its
            # cmdline is unreadable (modes9b): that is UNKNOWN,
            # never dead — spawning beside it duplicates the
            # supervisor whose identity could not be read.
            return Verdict(
                False,
                "scan FAILED — pid file pid "
                f"{pid_file['pid']} present with unreadable "
                "cmdline, liveness unknown, refusing to start "
                "on no evidence")
    ev = (f"scan: {len(procs)} processes, no run_mt5.py "
          f"entrypoint")
    if foreign:
        ev += (f"; different copy running (pid(s) "
               f"{[p['pid'] for p in foreign]}) — not this "
               f"checkout, not alive for us")
    if notes:
        ev += "; " + "; ".join(notes)
    elif pid_file:
        ev += f"; pid file pid {pid_file['pid']} unverified"
    return Verdict(False, ev)


def devon_verdict(procs: list[dict] | None) -> Verdict:
    procs = _clean_procs(procs)
    if procs is None:
        return Verdict(False, "scan FAILED — liveness unknown, "
                              "refusing to start on no evidence")
    me = os.getpid()
    hits = [p for p in procs
            if p["pid"] != me and is_devon_cmdline(p["cmdline"])]
    if hits:
        pids = [p["pid"] for p in hits]
        return Verdict(
            True,
            f"scan: {len(procs)} processes, nomorals "
            f"entrypoint pid(s) {pids}: "
            f"{lib._redact_secrets(hits[0]['cmdline'][:120])!r}",
            pids)
    return Verdict(
        False,
        f"scan: {len(procs)} processes, no nomorals entrypoint")


def devon_running(runner=lib.run_ps,
                  platform: str | None = None) -> bool:
    return devon_verdict(
        scan_processes(runner=runner, platform=platform)).alive


# One honest tick runs two PowerShell scans (verdict +
# pre-spawn recheck), each allowed lib.PS_TIMEOUT_S, plus
# journal/spawn: a 120s stale window broke a live tick's
# lock mid-recheck and a second tick could duplicate-start
# (scripts10c).  240s still breaks a crashed tick's lock
# before the next 5-minute repetition tick.
LOCK_STALE_S = 240.0


def _system_canon(name) -> str:
    """Known-system stem for a respelling (modes9b: leet, Cf,
    homoglyph and spacing spellings of GoldenSwing took a
    different tick lock/backoff record and dodged the mt5_KILL
    owner stop), else ''.  Punctuation variants stay distinct
    systems (win6a pin: "GoldenSwing!" is not GoldenSwing's
    lock), though the kill stop below still honors them."""
    if type(name) is not str:
        return ""
    if not all(ch.isalnum() or ch.isspace()
               or unicodedata.category(ch) == "Cf"
               for ch in name):
        return ""
    stem = lib._fold_stem(name)
    return stem if stem in ("goldenswing", "devon") else ""


def _safe_tick_name(name) -> str:
    """Lock/state filename stem for a system name.  Plain names
    keep their historical stem; a name whose sanitized form
    loses information (punctuation folded, truncation) carries
    a hash of the full name, so two systems never share one
    tick lock or crash-loop record."""
    import hashlib

    if type(name) is not str:
        return "tick_invalid"
    # Any respelling of a known system is the same system
    # (modes9b): it must share the tick lock and backoff
    # record, or variant ticks race a duplicate start.
    canon = _system_canon(name)
    if canon:
        return canon
    raw = name
    safe = re.sub(r"[^a-z0-9_-]+", "_", raw.lower()) or "tick"
    if safe == raw.lower() and len(safe) <= 64:
        return safe
    digest = hashlib.sha256(raw.encode("utf-8", "replace")) \
        .hexdigest()[:8]
    return f"{safe[:55]}_{digest}"


@contextlib.contextmanager
def tick_lock(journal_dir: Path, name: str):
    """Single-instance lock per system.  Yields True when held
    by us, False when another tick holds it (fresh).  A lock
    older than LOCK_STALE_S is broken (crashed tick) — and so
    is a lock stamped in the future: clock poison there read
    as fresh for the whole offset and the watchdog never
    started anything again.  Release deletes only OUR lock
    (token-checked): a lock broken as stale and recreated by
    another tick must survive our exit."""
    if type(name) is not str or not name.strip() \
            or len(name) > 4096:
        yield False  # unreadable lock identity: never start
        return
    safe = _safe_tick_name(name)
    try:
        if type(journal_dir) is not str and type(journal_dir) \
                not in (Path, PosixPath, WindowsPath):
            yield False
            return
        journal_dir = Path(journal_dir)
        absolute = journal_dir if journal_dir.is_absolute() \
            else Path.cwd() / journal_dir
        if journal_dir.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            yield False
            return
        journal_dir.mkdir(parents=True, exist_ok=True)
    except (OSError, TypeError, ValueError):
        yield False
        return
    lock = journal_dir / f"autostart_{safe}.lock"
    import secrets as _secrets
    # Unguessable token (modes9b): pid+second+id(object())
    # collided across same-pid threads after id reuse, and a
    # release could delete the other holder's lock.
    token = (f"{os.getpid()} {time.time():.0f} "
             f"{_secrets.token_hex(8)}")
    fd = None
    for _ in range(3):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL
                         | os.O_WRONLY)
            break
        except FileExistsError:
            import stat as _stat
            try:
                lock_mode = os.lstat(lock).st_mode
            except OSError:
                lock_mode = None
            if lock_mode is not None and not (
                    _stat.S_ISREG(lock_mode)
                    or _stat.S_ISDIR(lock_mode)
                    or _stat.S_ISLNK(lock_mode)):
                # A FIFO/device at the lock path is corruption,
                # never a tick lock to rename away and delete.
                yield False
                return
            if lock.is_dir() and not lock.is_symlink():
                # A directory at the lock path is never a tick
                # lock (ticks create files): corruption that
                # read as "locked" until stale, then left a
                # trash dir behind.  Break it by rename now.
                trash = journal_dir / (
                    f"autostart_{safe}.{os.getpid()}."
                    f"{time.time_ns()}.dirlock")
                try:
                    os.rename(lock, trash)
                except OSError:
                    yield False
                    return
                with contextlib.suppress(OSError):
                    trash.rmdir()
                continue
            try:
                age = time.time() - lock.stat().st_mtime
            except OSError:
                age = LOCK_STALE_S + 1
            if 0 <= age <= LOCK_STALE_S:
                yield False
                return
            # Break by RENAME, never unlink: two ticks breaking
            # the same stale lock both unlinked — the second
            # unlink deleted the first tick's FRESH lock and
            # both held it (duplicate start race).  Rename moves
            # exactly one lock file; if the moved file turns out
            # fresh, it was a competitor's new lock — restore it
            # and lose.
            trash = journal_dir / (
                f"autostart_{safe}.{os.getpid()}."
                f"{time.time_ns()}.stale")
            try:
                os.rename(lock, trash)
            except OSError:
                continue
            try:
                moved_age = time.time() - trash.stat().st_mtime
            except OSError:
                moved_age = LOCK_STALE_S + 1
            if 0 <= moved_age <= LOCK_STALE_S:
                with contextlib.suppress(OSError):
                    os.link(trash, lock)
                with contextlib.suppress(OSError):
                    trash.unlink()
                yield False
                return
            with contextlib.suppress(OSError):
                trash.unlink()
        except OSError:
            yield False
            return
    if fd is None:
        yield False
        return
    try:
        _write_all(fd, token.encode())
    except OSError:
        # Token never landed (disk full): holding an unnamed
        # lock would wedge ticks until stale, and the write
        # error crashed the tick.  Drop our lock, fail closed.
        os.close(fd)
        with contextlib.suppress(OSError):
            lock.unlink()
        yield False
        return
    try:
        yield True
    finally:
        os.close(fd)
        # Release by RENAME, never read-then-unlink: a
        # competitor lock landing between the token read and
        # the unlink was deleted by our release and two ticks
        # held the lock.  Rename moves exactly one file; a
        # moved file that is not ours is linked back.
        trash = journal_dir / (
            f"autostart_{safe}.{os.getpid()}."
            f"{time.time_ns()}.release")
        try:
            os.rename(lock, trash)
        except OSError:
            pass
        else:
            if _read_regular_capped(trash) != token:
                with contextlib.suppress(OSError):
                    os.link(trash, lock)
            with contextlib.suppress(OSError):
                trash.unlink()


def _epoch_value(value):
    """A real timestamp in any numeric dress, or None.
    Decimal/Fraction/float-subclass/numpy dress is a real
    timestamp, not junk to filter: filtering it reset
    crash-loop backoff (modes9b).  Bool is not a timestamp."""
    if type(value) is bool:
        return None
    if type(value) in (int, float, Decimal, Fraction) \
            or isinstance(value, (int, float)) \
            or type(value).__module__ == "numpy":
        try:
            # Bound before float(): a huge int/Fraction from a
            # poisoned record raised OverflowError per tick.
            if isinstance(value, (int, float)) \
                    and not -1e11 < value < 1e11:
                return None
            stamp = float(value)
        except (OverflowError, ValueError, TypeError):
            return None
        if not -1e11 < stamp < 1e11 or not math.isfinite(stamp):
            return None
        return stamp
    return None


def _stored_items(starts):
    """Stored rows of a container, or None when unreadable.
    A list subclass with a lying __iter__ hid its record
    (modes9b); read the stored items, never the iterator."""
    if isinstance(starts, list):
        if list.__len__(starts) > 10000:
            return None
        return [list.__getitem__(starts, i)
                for i in range(list.__len__(starts))]
    if isinstance(starts, tuple):
        if tuple.__len__(starts) > 10000:
            return None
        return [tuple.__getitem__(starts, i)
                for i in range(tuple.__len__(starts))]
    if isinstance(starts, (set, frozenset)):
        if len(starts) > 10000:
            return None
        return list(set.__iter__(starts)) \
            if isinstance(starts, set) \
            else list(frozenset.__iter__(starts))
    return None


def backoff_wait_s(starts: list[float], now: float) -> float:
    """Seconds to wait before another start, given recent start
    timestamps.  First CRASH_FREE_STARTS in the window are free;
    then 5/10/20/40 min, capped 60."""
    # Degenerate persisted starts (inf/NaN/far-future from a
    # torn or clock-poisoned state file) must never block a
    # restart forever.  Near-future starts (modes9b: a flipping
    # clock stamped the loop's own record up to 5 min ahead)
    # still count — filtering them bypassed backoff entirely.
    now = _epoch_value(now)
    if now is None:
        return 0.0
    items = _stored_items(starts)
    if items is None:
        if starts is None:
            items = []
        elif isinstance(starts, (str, bytes, dict)):
            return 3600.0  # unreadable record: fail closed
        else:
            # A generator of starts read as [] and bypassed the
            # crash-loop guard entirely; consume it bounded,
            # and a lying iterable fails closed at the cap.
            items = []
            try:
                for item in starts:
                    items.append(item)
                    if len(items) > 10000:
                        return 3600.0
            except Exception:  # noqa: BLE001 - lying iterable
                return 3600.0
    recent = [t for t in (_epoch_value(t) for t in items)
              if t is not None
              and t <= now + 300 and now - t < CRASH_WINDOW_S]
    extra = len(recent) - CRASH_FREE_STARTS
    if extra <= 0:
        return 0.0
    wait = min(5 * 60 * (2 ** min(extra - 1, 10)), 60 * 60)
    return max(0.0, wait - max(0.0, now - max(recent)))


def _write_all(fd, data: bytes) -> None:
    # os.write may land partially (disk full, huge record):
    # a torn starts/journal record read back as []/truncated
    # and reset crash-loop backoff mid-loop.
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _load_starts(state: Path) -> list[float]:
    try:
        text = _read_regular_capped(state)
        if text is None:
            return []
        raw = _loads_no_dup(text)
        if type(raw) is not list:
            return []
        return sorted(float(t) for t in raw
                      if type(t) in (int, float)
                      and 0 < t < 1e11 and math.isfinite(t))
    except (OSError, ValueError, TypeError, RecursionError):
        return []


def _starts_state_unreadable(state: Path) -> bool:
    """A regular starts file whose content is not a JSON list
    (garbage, dict, truncated, padded past the read cap): the
    crash-loop record is unreadable, and reading it as []
    reset backoff exactly while the loop was crashing.  A
    missing file is a fresh record; a directory/symlink/FIFO
    keeps its existing save-path verdict."""
    import stat as _stat

    try:
        if not _stat.S_ISREG(os.lstat(state).st_mode):
            return False
    except (OSError, TypeError, ValueError):
        return False
    text = _read_regular_capped(state)
    if text is None:
        return True
    try:
        raw = _loads_no_dup(text)
    except ValueError:
        return True
    if type(raw) is not list:
        return True
    # A non-empty list with NO valid timestamp (modes9b:
    # ["garbage", null]) is a corrupt record, not a fresh
    # one: reading it as [] reset crash-loop backoff.
    return bool(raw) and not any(
        type(t) in (int, float) and 0 < t < 1e11
        and math.isfinite(t) for t in raw)


def _save_starts(state: Path, starts: list[float]) -> bool:
    # Atomic: a torn write read back as [] and reset the
    # crash-loop backoff exactly while the loop was crashing.
    # Returns False when the record could not persist — the
    # caller must fail closed, or a state path that can never
    # be written (e.g. a non-empty directory) resets backoff
    # every tick and hammers a broken install forever.
    items = _stored_items(starts) \
        if isinstance(starts, (list, tuple)) else None
    if items is None:
        # A lying/huge iterable raised out of the tick or
        # sorted unbounded junk: unreadable record, fail closed.
        return False
    tmp = None
    replaced = False
    try:
        if type(state) is not str and type(state) not in (
                Path, PosixPath, WindowsPath):
            return False
        state = Path(state)
        absolute = state if state.is_absolute() \
            else Path.cwd() / state
        if state.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            # Replacing a symlinked state path (or writing
            # through a symlinked ancestor) splits the backoff
            # record from the file the next tick reads.
            return False
        try:
            mode = os.lstat(state).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None:
            import stat as _stat
            if not (_stat.S_ISREG(mode) or _stat.S_ISDIR(mode)):
                return False  # FIFO/device: never replaced
        if state.is_dir() and not state.is_symlink():
            # Empty directory placeholder: remove and write the
            # real record.  Non-empty: rmdir fails, save fails.
            state.rmdir()
        # Parent identity before any callback-shaped work
        # (feed11c): an ancestor swapped for a symlink (or a
        # different real dir) between the check above and
        # the publish wrote the record into the victim tree.
        try:
            _pst = os.lstat(state.parent)
            _parent_id = (_pst.st_dev, _pst.st_ino)
        except OSError:
            _parent_id = None
        clean = sorted(
            t for t in (_epoch_value(t) for t in items)
            if t is not None and 0 < t < 1e11)[-20:]
        state.parent.mkdir(parents=True, exist_ok=True)
        if _parent_id is None:
            try:
                _pst = os.lstat(state.parent)
                _parent_id = (_pst.st_dev, _pst.st_ino)
            except OSError:
                return False
        # Unique O_EXCL tmp: a pre-planted symlink at the old
        # predictable tmp name was written through into its
        # target, then replaced onto the state path as a link.
        tmp = state.with_name(
            f"{state.name}.{os.getpid()}.{time.time_ns()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                     0o644)
        try:
            _write_all(fd, json.dumps(clean).encode("utf-8"))
        finally:
            os.close(fd)
        if state.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        try:
            _pst = os.lstat(state.parent)
        except OSError:
            return False
        if (_pst.st_dev, _pst.st_ino) != _parent_id:
            return False
        for attempt in range(12):
            try:
                os.replace(tmp, state)
                replaced = True
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(min(0.02 * 1.6 ** attempt, 0.4))
        return True
    except (OSError, TypeError, ValueError):
        return False
    finally:
        if tmp is not None and not replaced:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


#: Vars that must never ride an autostart spawn (config8c):
#: live authority, internal fate keys, and code-injection
#: vars whose directory would shadow stdlib in the child.
_SPAWN_STRIP_ENV = frozenset({
    "gs_mt5_allow_live", "gs_auto_execute",
    "gs_mt5_detached", "gs_mt5_supervisor_pid",
    "pythonpath", "pythonhome", "pythonstartup",
    "pythonexecutable", "pythonbreakpoint", "pythoninspect",
    "ld_preload", "ld_library_path", "ld_audit",
    "dyld_insert_libraries", "dyld_library_path",
    "dyld_framework_path", "node_options", "rubyopt",
    "perl5opt", "java_tool_options", "_java_options",
})


def _spawn_env() -> dict:
    """Autostart child env from stored rows only (config8c):
    exact-name popping left case/respelled authority variants
    (the Windows environ resolves them as the same var),
    internal fate keys and code-injection vars riding into
    the spawned supervisor; a lying environ mapping invented
    rows through dict(os.environ).  Conflicting duplicates of
    one var are ambiguous — neither side is picked."""
    _restore_lib_pins16()
    rows = lib._bulk_prefilter(lib._stored_env() or {})
    _restore_lib_pins16()
    strip_stems = {lib._fold_stem(k) for k in _SPAWN_STRIP_ENV}
    conflicts = lib._decoded_conflict_stems(rows)
    _restore_lib_pins16()
    groups: dict[str, list] = {}
    for key, val in rows.items():
        _restore_lib_pins16()
        if type(key) is not str or type(val) is not str \
                or not key or "=" in key or "\x00" in key \
                or "\x00" in val or len(val) > 32767:
            continue
        canon = _arg_norm(key).strip()
        stem = lib._fold_stem(key)
        # Separator/leet respellings (modes9b) and encoded
        # dress (config9c: %47%53_MT5_ALLOW_LIVE countermand
        # beside the exact =1, GIT_CONFIG_*/BASH_ENV/
        # OPENSSL_CONF code vars) never ride; an encoded
        # countermand drops the exact row it contradicts.
        # Proxy/credential affix secrets + phrase rows
        # never ride (config12c): HTTPS_PROXY_USD /
        # PROXY_CREDENTIALS / GS_SESSION_COOKIE_2 and
        # GS_NOTE="live trading is off" rode verbatim.
        if (any(lib._stem_wild_contains(stem, marker)
                for marker in
                ("proxy", "credential", "cookie", "session",
                 "passcode", "verificationcode",
                 "recoveryphrase", "signingkey",
                 "encryptionkey", "masterkey",
                 "magiclink"))
                and not any(part in stem
                            for part in
                            lib._HONEST_STEM_PARTS)) \
                or (canon == "tz" and not re.fullmatch(
                    r"(?:UTC|GMT)(?:[+-]\d{1,2}(?::?\d{2})?)?"
                    r"|[A-Za-z][A-Za-z0-9_+-]*"
                    r"(?:/[A-Za-z0-9_+-]+)*", val.strip())) \
                or lib._metric_secret_value(key, val) \
                or (not lib._secret_shaped_key(key)
                    and lib._secret_phrase_value(val)) \
                or (any(marker in stem
                        for stem in lib._decoded_stems(key)
                        for marker in (
                            "password", "passwd", "token",
                            "secret", "credential", "apikey",
                            "privatekey", "session", "pass",
                            "pwd", "skeletonkey", "rootaccess",
                            "godmode"))
                    and not any(part in stem
                                for part in
                                lib._HONEST_STEM_PARTS)) \
                or (canon.startswith(("gs_", "mt5_"))
                    and not lib._secret_shaped_key(key)
                    and lib._phrase_countermand(val)) \
                or stem in strip_stems \
                or stem.startswith("python") \
                or stem in ("pathext", "comspec", "psmodulepath",
                            "psexecutionpolicypreference") \
                or re.match(r"(?:ld|dyld)[^a-z0-9]", canon) \
                or canon in _SPAWN_STRIP_ENV \
                or lib._is_code_env_key(key) \
                or lib._decoded_stems(key) & strip_stems \
                or lib._is_authority_alias_key(key) \
                or (lib._decoded_authority_stems(key)
                    and stem not in
                    lib._decoded_authority_stems(key)) \
                or not lib._profile_root_ok(key, val) \
                or stem in conflicts \
                or lib._decoded_authority_stems(key) \
                & conflicts:
            continue
        if stem.startswith(("gs", "mt5")):
            # Exact snake-case owner config rides (the child
            # loads the same authority from .env); any
            # respelling of a gs_/mt5_ var is not authority.
            exact_shape = re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_]*", key) and \
                stem == re.sub(r"[^a-z0-9]+", "",
                               key.casefold()) and \
                canon == key.casefold()
            if not exact_shape:
                continue
        groups.setdefault(canon, []).append((key, val))
    env = {}
    for canon, items in groups.items():
        if len({val for _k, val in items}) > 1:
            continue
        exact = [kv for kv in items
                 if kv[0].upper() == canon.upper()]
        key, val = exact[0] if exact else items[0]
        if not exact and re.fullmatch(r"[a-z][a-z0-9_]*", canon):
            # A respelled key (fullwidth/padded PATH) emitted
            # verbatim is a var the child never looks up: emit
            # the canonical spelling it resolves by.
            key = canon.upper()
        if canon == "path":
            # Empty/"."/relative PATH entries (modes9b) resolve
            # a bare argv0 against the spawn cwd: keep only
            # absolute local entries, drop PATH if none
            # survive.  A quoted entry is honest Windows
            # spelling and survives unquoted; an expanded
            # %VAR% value is RE-SPLIT, so a value carrying
            # ";." cannot smuggle a relative entry past the
            # per-entry check; UNC entries resolve a bare
            # argv0 to remote code and never ride.
            sep = ";" if ";" in val or "\\" in val \
                or re.match(r"^[A-Za-z]:", val) else os.pathsep
            kept = []
            for entry in val.split(sep):
                expanded = lib._expand_env(
                    entry.strip().strip('"'))
                for piece in expanded.split(sep):
                    piece = piece.strip().strip('"')
                    if any(comp in (".", "..") for comp in
                           re.split(r"[\\/]+", piece)):
                        # C:\Windows\..\evil is a disguised
                        # different directory (scripts10c).
                        continue
                    if ((piece.startswith("/")
                            and not piece.startswith("//")
                            and os.name != "nt")
                            or re.match(r"^[A-Za-z]:[\\/]",
                                        piece)):
                        # On Windows /evil is drive-relative:
                        # the spawn drive decides (scripts10c).
                        kept.append(piece)
            if not kept:
                continue
            val = sep.join(kept)
        env[key] = val
    if len(env) > 1024:
        # Bulk environ (config9c): keep owner config + the
        # system rows a child needs, drop the flood.
        keep = {k: v for k, v in env.items()
                if k.upper().startswith(("GS_", "MT5_"))
                or k.upper() in (
                    "PATH", "SYSTEMROOT", "WINDIR", "HOME",
                    "USERPROFILE", "TEMP", "TMP", "APPDATA",
                    "LOCALAPPDATA", "PROGRAMFILES",
                    "PROGRAMFILES(X86)", "PROGRAMDATA")}
        for k, v in env.items():
            if len(keep) >= 1024:
                break
            keep.setdefault(k, v)
        env = keep
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8:replace"
    return env


def spawn_detached(argv: list[str], cwd: Path,
                   log_path: Path) -> int:
    if type(argv) not in (list, tuple) or not argv \
            or len(argv) > 1000 \
            or not all(type(a) is str and a and len(a) <= 32767
                       and "\x00" not in a for a in argv):
        raise ValueError(f"unreadable argv: {argv!r:.120}")
    argv = list(argv)
    if type(cwd) is not str and type(cwd) not in (
            Path, PosixPath, WindowsPath):
        raise ValueError(f"unreadable cwd: {cwd!r:.80}")
    if type(log_path) is not str and type(log_path) not in (
            Path, PosixPath, WindowsPath):
        raise ValueError(f"unreadable log path: {log_path!r:.80}")
    # Relative cwd/log/argv0-with-separator (modes9b) resolve
    # against the watchdog's cwd at tick time, not the checked
    # directory: refuse, never spawn somewhere else.  A bare
    # argv0 name still resolves through the sanitized PATH.
    if not lib._is_abs_text(str(cwd)):
        raise ValueError(f"spawn cwd is not absolute: {cwd}")
    if not lib._is_abs_text(str(log_path)):
        raise ValueError(
            f"spawn log path is not absolute: {log_path}")
    if ("/" in argv[0] or "\\" in argv[0]) \
            and not lib._is_abs_text(argv[0]):
        raise ValueError(
            f"spawn argv0 is not absolute: {argv[0]!r:.80}")
    # A spelling Windows reinterprets (ADS stream, reserved
    # device, trailing dot/space, unexpanded %VAR%) spawns or
    # logs somewhere other than the checked path: refuse.
    if lib._path_junk(str(cwd)) \
            or lib._path_junk(str(log_path)) \
            or (("/" in argv[0] or "\\" in argv[0])
                and lib._path_junk(argv[0])):
        raise ValueError(
            f"spawn path is a Windows junk spelling: "
            f"argv0={argv[0]!r:.80} cwd={cwd} log={log_path}")
    env = _spawn_env()
    kwargs: dict = {"cwd": str(cwd), "env": env}
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True
    log_path = Path(log_path)
    absolute = log_path if log_path.is_absolute() \
        else Path.cwd() / log_path
    if any(a.is_symlink() for a in absolute.parents):
        raise ValueError(
            f"spawn log under symlinked ancestor: {log_path}")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    import stat as _stat

    try:
        mode = os.lstat(log_path).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not _stat.S_ISREG(mode):
        # Symlink/FIFO/device log: writing through it corrupts
        # its target or blocks the tick forever.
        raise ValueError(f"spawn log is not a regular file: "
                         f"{log_path}")
    try:
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT
                     | os.O_APPEND
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0), 0o644)
    except OSError as exc:
        raise ValueError(
            f"spawn log is not a regular file: {log_path}"
        ) from exc
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        info = os.fstat(fh.fileno())
        if not _stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            # Hardlinked log: the child's output would write
            # through into the victim file's other name.
            raise ValueError(
                f"spawn log is not a regular file: {log_path}")
        # Recheck identity (modes9b): a log swapped for a
        # symlink between lstat and open (no O_NOFOLLOW on
        # Windows) must not write the child's output through
        # into the target.
        if any(a.is_symlink() for a in absolute.parents):
            raise ValueError(
                f"spawn log under symlinked ancestor: {log_path}")
        try:
            now = os.lstat(log_path)
        except OSError as exc:
            raise ValueError(
                f"spawn log is not a regular file: {log_path}"
            ) from exc
        if not _stat.S_ISREG(now.st_mode) \
                or (now.st_dev, now.st_ino) != \
                (info.st_dev, info.st_ino):
            raise ValueError(
                f"spawn log is not a regular file: {log_path}")
        kwargs["stdout"] = fh
        kwargs["stderr"] = subprocess.STDOUT
        return subprocess.Popen(argv, **kwargs).pid


def check_and_start(name: str, alive, argv: list[str],
                    cwd: Path, journal_dir: Path, *,
                    now: float | None = None,
                    evidence: str = "",
                    spawner=spawn_detached) -> str:
    """One watchdog decision under the single-instance lock.
    ``alive`` may be a bool or a callable returning a Verdict,
    evaluated INSIDE the lock so a tick that waited cannot act
    on a stale dead verdict after another tick started the
    system.  Returns 'alive', 'started', 'backoff', 'locked',
    or 'unknown'.  Every verdict journaled with evidence."""
    if isinstance(name, str) and type(name) is not str:
        # A lying str subclass (strip/casefold flips) slipped
        # past the sticky owner-stop name check below.
        return "unknown"
    if isinstance(name, str) and len(name) > 4096:
        return "unknown"
    name = name.strip() if isinstance(name, str) \
        and name.strip() else "System"
    if isinstance(argv, (list, tuple)):
        # Snapshot at entry: argv mutated by the liveness
        # callable / another thread must not flip what spawns.
        # Stored rows only (config16b): a list-subclass
        # __iter__ callback bypassed the allow-live guard.
        argv = list(list.__iter__(argv)) \
            if isinstance(argv, list) else \
            list(tuple.__iter__(argv))
        _restore_lib_pins16()
        if any(type(a) is not str for a in argv):
            # Str-subclass/junk argv elements (config9c):
            # unreadable argv never spawns.
            if type(journal_dir) is str and journal_dir.strip():
                journal_dir = Path(journal_dir)
            if type(journal_dir) in (Path, PosixPath,
                                     WindowsPath):
                lib.journal(journal_dir,
                            f"{name}: spawn argv unreadable "
                            "— not starting")
            return "unknown"
    if type(evidence) is not str:
        try:
            evidence = str(evidence)
        except Exception:  # noqa: BLE001 - junk evidence
            evidence = ""
    evidence = " ".join(evidence[:4000].splitlines())[:2000]
    evidence = evidence.replace("\r", " ").replace("\n", " ")
    if type(journal_dir) is str and journal_dir.strip():
        journal_dir = Path(journal_dir)
    if type(journal_dir) not in (Path, PosixPath, WindowsPath):
        return "unknown"  # unreadable journal dir: never start
    with tick_lock(journal_dir, name) as held:
        if not held:
            lib.journal(journal_dir,
                        f"{name}: tick locked by another "
                        f"watchdog run — not starting")
            return "locked"
        alive_fn = alive if callable(alive) else None
        if callable(alive):
            try:
                verdict = alive()
            except Exception as exc:  # noqa: BLE001 - unknown
                lib.journal(journal_dir,
                            f"{name}: liveness check raised "
                            f"{type(exc).__name__}: {exc} — "
                            f"refusing to start on no evidence")
                return "unknown"
            try:
                # Read once, inside the guard: a verdict whose
                # alive/evidence properties flip or raise on
                # the second access crashed the tick (or lied
                # between the check and the decision).
                v_alive = getattr(verdict, "alive", None)
                v_evidence = " ".join(
                    str(getattr(verdict, "evidence", "")
                        ).splitlines())[:2000]
            except Exception as exc:  # noqa: BLE001 - unknown
                lib.journal(journal_dir,
                            f"{name}: liveness verdict unreadable "
                            f"({type(exc).__name__}: {exc}) — "
                            f"refusing to start on no evidence")
                return "unknown"
            if not isinstance(v_alive, bool):
                lib.journal(journal_dir,
                            f"{name}: liveness verdict unreadable "
                            f"({verdict!r:.120}) — refusing to "
                            f"start on no evidence")
                return "unknown"
            alive = v_alive
            evidence = (v_evidence.replace("\r", " ")
                        .replace("\n", " ") or evidence)
            if evidence.startswith("scan FAILED"):
                lib.journal(journal_dir,
                            f"{name}: {evidence}")
                return "unknown"
        if not isinstance(alive, bool):
            # "false"/1/None are not a liveness verdict.
            lib.journal(journal_dir,
                        f"{name}: liveness value unreadable "
                        f"({alive!r:.80}) — refusing to start "
                        f"on no evidence")
            return "unknown"
        if alive:
            lib.journal(journal_dir,
                        f"{name}: alive — {evidence or 'liveness confirmed'}")
            return "alive"
        if type(argv) in (list, tuple) \
                and _argv_arms_live(argv):
            # Defense in depth (modes8c, modes9b unconditional):
            # even a hand-built watchdog argv may not arm live
            # under ANY system name or script shape — autostart
            # is demo-only, whatever the environment claims.
            lib.journal(journal_dir,
                        f"{name}: spawn argv carries --allow-live "
                        "— autostart is never live, not starting")
            return "stopped"
        if lib._fold_stem(name) == "goldenswing" \
                and os.path.lexists(
                Path(journal_dir) / "mt5_KILL"):
            # lexists, not exists: a dangling-symlink kill
            # switch is still the owner's stop.
            # Owner's kill switch is a STICKY stop: the engine
            # refuses to start while it exists, and the 5-minute
            # tick resurrecting the supervisor forever was churn
            # against the owner's stop.  Removing the file is
            # the resume; the next tick starts it.
            lib.journal(journal_dir,
                        f"{name}: kill switch present "
                        f"(mt5_KILL) — owner stop is sticky, "
                        f"not starting")
            return "stopped"
        if type(now) not in (int, float) \
                or now <= 0 or now > time.time() + 300 \
                or not math.isfinite(now):
            # A far-future now recorded into the starts file is
            # filtered by backoff forever: the crash-loop record
            # poisons itself and every tick hammers.
            now = time.time()
        safe = _safe_tick_name(name)
        state = journal_dir / f"autostart_{safe}_starts.json"
        if _starts_state_unreadable(state):
            lib.journal(journal_dir,
                        f"{name}: crash-loop record unreadable "
                        f"({state}) — refusing to start "
                        f"(fail-closed; reading it as empty "
                        f"would reset backoff) "
                        f"[evidence: {evidence}]")
            return "unknown"
        loaded = _load_starts(state)
        plausible = [t for t in loaded
                     if t <= time.time() + 300]
        if plausible and now < max(plausible) - 300:
            # A past/denormal now filtered every recorded start
            # as "future" and bypassed crash-loop backoff
            # entirely.  The record's own clock is the floor.
            now = max(plausible)
        starts = [t for t in loaded if t <= now + 300]
        wait = backoff_wait_s(starts, now)
        if wait > 0:
            lib.journal(journal_dir,
                        f"{name}: dead ({evidence}) but "
                        f"crash-loop backoff ({wait:.0f}s left, "
                        f"{len(starts)} recent starts) — not "
                        f"starting this tick")
            return "backoff"
        if type(argv) not in (list, tuple) or not argv \
                or not all(type(a) is str and a
                           and "\x00" not in a for a in argv):
            # Junk argv is not a start attempt: recording it
            # consumed crash-loop backoff and masked the real
            # start behind junk ticks.
            lib.journal(journal_dir,
                        f"{name}: spawn FAILED (unreadable "
                        f"argv {argv!r:.120}) "
                        f"[evidence: {evidence}]")
            return "spawn-failed"
        # Record the attempt BEFORE spawning and require the
        # record to persist: if backoff state cannot be written
        # (state path is a non-empty directory, read-only, …)
        # every tick would read [] and hammer a broken install
        # every 5 minutes.  Fail closed, loud, no spawn.
        starts.append(now)
        if not _save_starts(state, starts):
            lib.journal(journal_dir,
                        f"{name}: backoff state unwritable "
                        f"({state}) — refusing to start "
                        f"(fail-closed; spawning would hammer "
                        f"with no crash-loop record) "
                        f"[evidence: {evidence}]")
            return "unknown"
        # Pre-spawn recheck, narrowing the check-then-act
        # window: a kill switch landing while backoff saved,
        # or a supervisor starting manually after the dead
        # verdict, must not be overridden by this tick.
        if lib._fold_stem(name) == "goldenswing" \
                and os.path.lexists(
                Path(journal_dir) / "mt5_KILL"):
            lib.journal(journal_dir,
                        f"{name}: kill switch present "
                        f"(mt5_KILL) at spawn — owner stop "
                        f"is sticky, not starting")
            return "stopped"
        if alive_fn is not None:
            try:
                verdict = alive_fn()
                v_alive = getattr(verdict, "alive", None)
                v_evidence = " ".join(
                    str(getattr(verdict, "evidence", "")
                        ).splitlines())[:2000]
            except Exception as exc:  # noqa: BLE001 - unknown
                lib.journal(journal_dir,
                            f"{name}: pre-spawn liveness "
                            f"recheck raised "
                            f"{type(exc).__name__}: {exc} — "
                            f"refusing to start")
                return "unknown"
            if not isinstance(v_alive, bool) \
                    or v_evidence.startswith("scan FAILED"):
                lib.journal(journal_dir,
                            f"{name}: pre-spawn liveness "
                            f"unknown ({v_evidence}) — "
                            f"refusing to start")
                return "unknown"
            if v_alive:
                lib.journal(journal_dir,
                            f"{name}: alive at spawn recheck "
                            f"— {v_evidence}")
                return "alive"
            evidence = v_evidence or evidence
        try:
            pid = spawner(list(argv), cwd,
                          journal_dir / "autostart_spawn.log")
        except Exception as exc:  # noqa: BLE001 - journal, back off
            # Missing cwd/python must not crash every tick
            # unjournaled: the attempt is already recorded so
            # crash-loop backoff applies; name the failure.
            lib.journal(journal_dir,
                        f"{name}: spawn FAILED "
                        f"({type(exc).__name__}: {exc}) "
                        f"[evidence: {evidence}]")
            return "spawn-failed"
        if type(pid) is not int \
                or pid <= 0 or pid == os.getpid() \
                or pid >= 2 ** 31:
            # A spawner returning None started nothing; reading
            # it as "started (pid None)" hid a dead system.
            lib.journal(journal_dir,
                        f"{name}: spawn FAILED (spawner "
                        f"returned {pid!r:.80}, no pid) "
                        f"[evidence: {evidence}]")
            return "spawn-failed"
        lib.journal(journal_dir,
                    f"{name}: was dead — started detached "
                    f"(pid {pid}): {' '.join(argv)} "
                    f"[evidence: {evidence}]")
        return "started"


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            "must be an ASCII integer (value redacted)")
    return int(value)


def main(argv: list[str] | None = None) -> int:
    # allow_abbrev off: --g/--d silently dispatched a system.
    ap = argparse.ArgumentParser(description=__doc__,
                                 allow_abbrev=False)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--gs", action=_OnceAction, nargs=0, const=True)
    group.add_argument("--devon", action=_OnceAction, nargs=0, const=True)
    if argv is not None and type(argv) not in (list, tuple):
        ap.error("argv must be plain strings")
    tokens = list(sys.argv[1:] if argv is None else argv)
    if any(type(t) is not str for t in tokens):
        ap.error("argv must be plain strings")
    if len(tokens) > 8 or any(len(t) > 64 for t in tokens):
        # The task line is exactly --gs/--devon: unbounded
        # argv was a log/parse sink on a 5-minute tick
        # (scripts10c; install already caps this way).
        ap.error("too many arguments")
    for tok in tokens:
        # Boolean=value / unknown / positional shapes refuse
        # with the value redacted (config10c): argparse echoed
        # --gs=<secret> into the tick log.
        if tok in ("--gs", "--devon", "-h", "--help"):
            continue
        flag = tok[2:].split("=", 1)[0] \
            if tok.startswith("--") else ""
        if flag in ("gs", "devon", "help"):
            ap.error(f"argument --{flag}: ignored explicit "
                     "argument (value redacted)")
        # Secret-as-flag-name never echoes (config11c).
        # Lowercase shown-name echoed a secret-as-flag
        # (hostile24): never show any unknown token.
        _shown = "--(redacted)"
        ap.error("unrecognized arguments: "
                 f"{_shown} (value redacted)")
    if any(t in ("-h", "--help") for t in tokens) \
            and len(tokens) > 1:
        # --help swallows the rest: a tick invoked with
        # --help --gs printed help, exited 0, and Task
        # Scheduler recorded a successful tick that started
        # nothing.
        ap.error("--help takes no other arguments")
    if tokens and tokens[-1] == "--":
        tokens = tokens[:-1]
    args = ap.parse_args(tokens)
    repo = lib.repo_root()
    journal_dir = repo / "data"
    if args.gs:
        result = check_and_start(
            "GoldenSwing",
            lambda: gs_verdict(scan_processes(),
                               gs_pid_record(journal_dir)),
            # --no-allow-live (modes8c): an unattended autostart
            # tick must never arm live authority from a stray
            # GS_MT5_ALLOW_LIVE in the task/.env environment —
            # the safest mode is the autostart mode, always.
            [str(lib.venv_python(repo)),
             str(repo / "scripts" / "run_mt5.py"), "--detach",
             "--no-allow-live"],
            repo, journal_dir)
    else:
        d = lib.devon_dir()
        # Stored rows only (config8c): a lying environ get()
        # invented a start command; an oversized/control-char
        # command is not the argv the owner wrote either.
        _raw_cmd, _cmd_amb = lib._env_lookup(
            lib._stored_env(), "GS_DEVON_START_CMD")
        cmd = ("" if _cmd_amb or type(_raw_cmd) is not str
               else _raw_cmd.strip())
        if cmd and (len(cmd) > 8192 or any(
                unicodedata.category(c) in ("Cc", "Cf")
                for c in cmd)):
            lib.journal(
                journal_dir,
                "Devon: GS_DEVON_START_CMD is oversized or "
                f"carries control characters ({len(cmd)} "
                "chars) — falling back to default start "
                "command")
            cmd = ""
        start = []
        if cmd:
            import shlex
            # Unbalanced double quote: shlex raises on POSIX but
            # silently mangles on Windows (posix=False).  Either
            # way the parsed argv is not what the owner wrote —
            # journal it and fall back to the default start.
            if cmd.count('"') % 2:
                lib.journal(
                    journal_dir,
                    "Devon: GS_DEVON_START_CMD has unbalanced "
                    # Never journal the command itself: it can
                    # carry a token argument (scripts8c).
                    f"quotes ({len(cmd)} chars) — falling back "
                    "to default start command")
                cmd = ""
            else:
                try:
                    # Windows grammar on every host: POSIX
                    # shlex eats backslashes as escapes, so
                    # .\venv\Scripts\python.exe tokenized to
                    # .venvScriptspython.exe and spawned nothing.
                    start = shlex.split(cmd, posix=False)
                except ValueError:
                    lib.journal(
                        journal_dir,
                        "Devon: GS_DEVON_START_CMD unparseable "
                        # Length only, never the command text:
                        # it can carry a token argument.
                        f"({len(cmd)} chars) — falling back to "
                        "default start command")
                    start = []
                # Smart double quotes pasted around a path are
                # delimiters to the owner, literal chars to
                # shlex: strip them like ASCII quotes.  A curly
                # apostrophe INSIDE a path is a real filename
                # char and stays.
                start = [a.strip('"\'\u201c\u201d') for a in start]
                start = [a for a in start if a]
                if start and any(
                        a in ("&&", "||", "|", ";", "&", ">",
                              ">>", "<") for a in start):
                    # Shell syntax is not an argv: spawning it
                    # literally starts Devon with junk arguments
                    # (or a second command's name as data).
                    lib.journal(
                        journal_dir,
                        "Devon: GS_DEVON_START_CMD carries shell "
                        f"operators ({len(cmd)} chars) — falling "
                        "back to default start command")
                    start = []
                if start:
                    # %VAR%/$VAR expand once from stored rows
                    # (the spawn itself expands nothing); an
                    # unknown var left literal is not the argv
                    # the owner wrote.
                    start = [lib._expand_env(a) for a in start]
                    if any(re.search(
                            r"%[A-Za-z_][A-Za-z0-9_]*%"
                            r"|\$\{[^}]+\}|\$[A-Za-z_]", a)
                            for a in start):
                        lib.journal(
                            journal_dir,
                            "Devon: GS_DEVON_START_CMD has an "
                            "unexpandable variable "
                            f"({len(cmd)} chars) — falling back "
                            "to default start command")
                        start = []
                if start and ("/" in start[0]
                              or "\\" in start[0]) \
                        and not lib._is_abs_text(start[0]):
                    # Relative argv0 resolves against the Devon
                    # dir (the spawn cwd), not the watchdog's
                    # cwd at tick time.
                    start[0] = str(
                        Path(d) / start[0].replace("\\", "/"))
        if not start:
            start = [str(lib.venv_python(d)), "-m", "nomorals"]
        result = check_and_start(
            "Devon",
            lambda: devon_verdict(scan_processes()),
            start, d, journal_dir)
    print(f"autostart watchdog: {result}")
    # Task Scheduler must see failure: unknown evidence and a
    # failed spawn are not a successful tick.
    return 1 if result in ("unknown", "spawn-failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
