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
  python scripts/run_mt5.py --doctor        # startup preflight verdict
  python scripts/run_mt5.py --max-ticks 1000  # rehearsal: 1000 ticks
  python scripts/run_mt5.py --risk-pct 0.01   # dynamic risk sizing rule
  python scripts/run_mt5.py --no-poll-commands  # overlap: OANDA still polls
"""
from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

# Force, not setdefault: a preset PYTHONUTF8=0 /
# PYTHONIOENCODING=cp1252:strict in the session re-armed the
# emoji crash in this process and any child inheriting it.
_os.environ["PYTHONUTF8"] = "1"
_os.environ["PYTHONIOENCODING"] = "utf-8:replace"
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import base64
import binascii
import codecs
import contextlib
import hashlib
import html
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Fate flag (2026-12-07 started-one shape): the plain command runs
# the supervisor loop in the same process — no execv handover, no
# supervisor flag, no token. The only fate flag is --engine-child,
# carried by the supervisor's spawned engine children so a child
# re-entering main() runs the engine instead of supervising (and
# forking forever). Row classification follows the flag: a
# run_mt5.py row WITHOUT --engine-child is a supervisor row (the
# plain start IS the supervisor); a row WITH it is an engine row.
# An old --mt5-supervisor row still classifies as a supervisor row
# under this rule (it carries no --engine-child). A legacy
# --mt5-supervisor / --supervisor-token on an old autostart line
# is stripped by _supervise before the child spawns.
ENGINE_CHILD_FLAG = "--engine-child"
# Enumeration retry: a table without our own row raced our own
# start and is partial by construction — re-enumerate this many
# times (0.5s apart) before deciding on it.
_SUPERVISOR_ENUM_ATTEMPTS = 3
_SUPERVISOR_ENUM_RETRY_DELAY = 0.5
# Dated-self wait: when the self row carries no CreationDate, the age
# comparison would run on fallback-now and invert (2026-12-08 pid 620
# — both concurrent starts kill each other). Wait this many times
# (0.5s apart) for the row to date before deciding anything.
_SUPERVISOR_DATED_SELF_ATTEMPTS = 10
# Clear bound: the startup clear sweeps this many times
# (enumerate -> terminate -> re-enumerate); a kill that refuses
# is re-attempted on the next sweep, and a row that appears late
# is caught too. The bound never refuses the start: the started
# supervisor always wins, and a survivor is named LOUD, not
# chased forever.
_MAX_STARTUP_SWEEPS = 3
# Supervisor pid file name.
_SUPERVISOR_PID_FILE = "mt5_SUPERVISOR"
_SUPERVISOR_PID_ENV = "GS_MT5_SUPERVISOR_PID"
_SUPERVISOR_GIVE_UP_RAPID = 5
_SUPERVISOR_RAPID_SECONDS = 120.0

#: Cached short git HEAD for _engine_code_version (None = unlooked).
_ENGINE_CODE_VERSION_CACHE: str | None = None


def _unquote_env_value(text: str) -> str:
    """Strip one pair of matching surrounding quotes: a
    PowerShell ``$env:GS_SYMBOL='"XAUUSDm"'`` export carries the
    quotes into the value, and the quoted name matches no
    broker symbol / login / chat."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] \
            and text[0] in ("\"", "'"):
        return text[1:-1].strip()
    return text


_BIDI_CONTROLS = frozenset(
    "\u061c\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069")


def _stored_env(env=None) -> dict:
    """Stored environ rows once (config7b): a lying dict
    subclass get() invented telegram-configured / detached /
    username authority and flipped values between check and
    use.  The real os.environ reads through items(); any
    other mapping shape is unreadable = empty."""
    env = os.environ if env is None else env
    try:
        if isinstance(env, dict):
            rows = dict(dict.items(env))
        elif type(env) is type(os.environ):
            rows = dict(env.items())
        else:
            return {}
    except Exception:  # noqa: BLE001 - unreadable env
        return {}
    # Str-subclass rows (config14c): a dissent value in a
    # str subclass was skipped by exact-type checks while
    # the exact grant rode; judge stored bytes as exact str.
    def _exact(value):
        if type(value) is str or not isinstance(value, str):
            return value
        try:
            return str.encode(value).decode(
                "utf-8", "surrogatepass")
        except Exception:  # noqa: BLE001 - unreadable row
            return value
    return {_exact(k): _exact(v) for k, v in rows.items()}


_PIN_GLOBAL_NAMES = (
    "_PHRASE_COUNTERMAND_RE", "_phrase_countermand",
    "_decoded_texts", "_decoded_stems", "_env_stem",
    "_authority_name_for_stem", "_authority_stems_of",
    "_decoded_authority_names", "_value_is_loose",
    "_value_is_safest", "_dotenv_twin_value",
    "_secret_shaped_key", "_secret_phrase_value",
    "_is_inverted_stem", "_authority_value_for_stem",
    "_duplicate_authority_container",
    "_phrase_countermand_uncached",
    "_secret_phrase_value_uncached",
    "_redact_encoded_secret_spans", "_encoded_secret_token",
    "_bulk_prefilter", "_stored_env", "_dotenv_canonical",
    "_readings15", "_is_forged_stem", "_metric_secret_value",
    "_container_pairs15", "_container_texts15",
    # Config16b pins: seam/morse/caesar judges, sealed
    # cache helpers/key, captured container types and the
    # cache dicts themselves (a cache-only callback poison
    # or container-type rebind re-armed the grant).
    "_readings16", "_morse_readings16",
    "_caesar_readings16", "_seam_decoded16",
    "_cache_get16", "_cache_put16", "_cache_seal16",
    "_CACHE_SEAL_KEY16", "_DEQUE15", "_CHAINMAP15",
    "_MAPPINGPROXY15", "_PHRASE_CACHE14",
    "_SECRET_CACHE14", "_DECODED_STEMS_CACHE",
    "_DECODED_TEXTS_CACHE14", "_FORGED15_RE",
    "_CAESAR_FRAGMENT16", "_cfg17_bad", "_cfg18_bad")
_PIN_MODULE_NAMES = (
    "re", "base64", "binascii", "html", "unicodedata",
    "collections", "types",
    "autostart_lib", "autostart_watchdog")
_PIN_LIB_ATTRS = (
    "_phrase_countermand", "_decoded_texts",
    "_decoded_stems", "_redact_secrets",
    "_secret_phrase_value", "_duplicate_authority_container",
    "_readings15", "_is_forged_stem",
    "_metric_secret_value", "_readings16",
    "_cache_get16", "_cache_put16", "_cache_seal16",
    "_CACHE_SEAL_KEY16", "_PHRASE_CACHE14",
    "_SECRET_CACHE14", "_DECODED_STEMS_CACHE",
    "_DECODED_TEXTS_CACHE14", "_restore_judge_pins16",
    "_cfg17_bad", "_cfg18_bad", "_JUDGE_PINS16")


_PIN_BASELINE = None
_PIN_ANCHOR16 = None


def _pin_copy16(snap):
    """Nested copy of a pin snapshot (config16b): the old
    shallow copy shared the baseline's nested dicts, so a
    callback mutating the baseline mid-sanitize poisoned
    the very snapshot meant to restore it."""
    lib_mod, lib_attrs = snap["lib"]
    return {
        "globals": dict(snap["globals"]),
        "safest": dict(snap["safest"]),
        "synonyms": dict(snap["synonyms"]),
        "builtins": dict(snap["builtins"]),
        "modules": dict(snap["modules"]),
        "cache": None, "phrase_cache": None,
        "secret_cache": None, "texts_cache": None,
        "lib": (lib_mod, dict(lib_attrs)),
        "container_attrs": [
            (mod, dict(attrs))
            for mod, attrs in snap["container_attrs"]],
    }


def _pin_seal16(snap) -> str:
    parts = []
    for section in ("globals", "builtins", "modules"):
        parts.extend(
            f"{section}:{name}:{id(value)}"
            for name, value in sorted(snap[section].items()))
    lib_mod, lib_attrs = snap["lib"]
    parts.append(f"lib:{id(lib_mod)}")
    parts.extend(
        f"lib:{name}:{id(value)}"
        for name, value in sorted(lib_attrs.items()))
    for mod, attrs in snap["container_attrs"]:
        parts.extend(
            f"container:{id(mod)}:{name}:{id(value)}"
            for name, value in sorted(attrs.items()))
    for section in ("safest", "synonyms"):
        parts.extend(
            f"{section}:{name}:{value!r}"
            for name, value in sorted(snap[section].items()))
    return hashlib.blake2b(
        "\x00".join(parts).encode(), digest_size=16
    ).hexdigest()


def _pin_snapshot():
    """Callback pin snapshot (config14c): a stdout/environ
    callback rebinding module globals, builtins or
    sys.modules mid-load/mid-sanitize re-armed the grant
    the next line/row poisoned."""
    import builtins as _builtins
    if _PIN_BASELINE is not None:
        baseline = _PIN_BASELINE
        if _PIN_ANCHOR16 is not None and _pin_seal16(
                baseline) != _PIN_ANCHOR16[1]:
            # Baseline mutated by a callback (config16b):
            # the import-time anchor is the trust root.
            baseline = _pin_copy16(_PIN_ANCHOR16[0])
            globals()["_PIN_BASELINE"] = _pin_copy16(
                baseline)
        return _pin_copy16(baseline)
    lib_mod = sys.modules.get("autostart_lib")
    return {
        "globals": {name: globals().get(name)
                    for name in _PIN_GLOBAL_NAMES},
        "safest": dict(globals().get(
            "_DOTENV_AUTHORITY_SAFEST") or {}),
        "synonyms": dict(globals().get(
            "_AUTHORITY_SYNONYMS") or {}),
        "builtins": {name: getattr(_builtins, name, None)
                     for name in ("len", "isinstance", "str",
                                  "list", "dict", "set")},
        "modules": {name: sys.modules.get(name)
                    for name in _PIN_MODULE_NAMES},
        "cache": None, "phrase_cache": None,
        "secret_cache": None, "texts_cache": None,
        "lib": (lib_mod, {name: getattr(lib_mod, name, None)
                          for name in _PIN_LIB_ATTRS}
                if lib_mod is not None else {}),
        # Container type attrs (config15c): a callback
        # rebinding collections.deque/ChainMap or
        # types.MappingProxyType is restored with the pins.
        "container_attrs": [
            (sys.modules.get("collections"), {
                name: getattr(
                    sys.modules.get("collections"), name,
                    None)
                for name in ("deque", "ChainMap")}),
            (sys.modules.get("types"), {
                name: getattr(
                    sys.modules.get("types"), name, None)
                for name in ("MappingProxyType",)}),
        ],
    }


def _pin_restore(snap) -> None:
    import builtins as _builtins
    _lib_mod0, _lib_attrs0 = snap["lib"]
    _flipped14 = any(
        globals().get(name) is not value
        for name, value in snap["globals"].items()) or any(
        getattr(_builtins, name, None) is not value
        for name, value in snap["builtins"].items()) or any(
        sys.modules.get(name) is not mod
        for name, mod in snap["modules"].items()) or (
        _lib_mod0 is not None and any(
            getattr(_lib_mod0, name, None) is not value
            for name, value in _lib_attrs0.items())) or any(
        mod is not None and any(
            getattr(mod, name, None) is not value
            for name, value in attrs.items())
        for mod, attrs in snap.get("container_attrs", []))
    for name, value in snap["builtins"].items():
        setattr(_builtins, name, value)
    for name, mod in snap["modules"].items():
        if mod is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = mod
    lib_mod, lib_attrs = snap["lib"]
    if lib_mod is not None:
        for name, value in lib_attrs.items():
            setattr(lib_mod, name, value)
    for _mod15, _attrs15 in snap.get("container_attrs", []):
        if _mod15 is not None:
            for name, value in _attrs15.items():
                if value is not None:
                    setattr(_mod15, name, value)
    globals().update(snap["globals"])
    safest = globals().get("_DOTENV_AUTHORITY_SAFEST")
    if isinstance(safest, dict) and snap["safest"]:
        safest.clear()
        safest.update(snap["safest"])
    synonyms = globals().get("_AUTHORITY_SYNONYMS")
    if isinstance(synonyms, dict) and snap["synonyms"]:
        synonyms.clear()
        synonyms.update(snap["synonyms"])
    # Cache poisoning only matters when a callback actually
    # flipped a pin; normal diagnostics leave caches warm.
    # Sealed entries (config16b) already ignore cache-only
    # poison that flips no pin.
    if _flipped14:
        for _cname in ("_DECODED_STEMS_CACHE",
                       "_PHRASE_CACHE14", "_SECRET_CACHE14",
                       "_DECODED_TEXTS_CACHE14"):
            cache = globals().get(_cname)
            if isinstance(cache, dict):
                cache.clear()
            if lib_mod is not None:
                lib_cache = getattr(lib_mod, _cname, None)
                if isinstance(lib_cache, dict):
                    lib_cache.clear()


def _build_env_index(snapshot):
    """(upper_groups, rows, twin_holder) over a stored
    snapshot, built once (perf20c, battery61 shape):
    _env_lookup rescanned and re-decoded every environ key
    per name — the .env loader paid it per line against the
    whole preset, PATH/journal expansion per variable, and
    a bulk environ thrashed the 4096-entry decoded-stems
    cache on every lookup.  Groups and twin rows preserve
    snapshot order, so verdicts read the exact lists the
    rescan built; twin groups build lazily on the first
    GS_/MT5_ lookup (a HOME-only read never decoded)."""
    groups: dict = {}
    items = list(snapshot.items())
    for key, val in items:
        if type(key) is str:
            groups.setdefault(key.upper(), []).append(val)
    return groups, items, [None]


def _env_lookup_index(index, name: str):
    """(value, ambiguous) for name in a built env index:
    Windows case-insensitive name; conflicting case
    variants are ambiguous, never a pick."""
    groups, items, twin_holder = index
    values = groups.get(name, [])
    if name.startswith(("GS_", "MT5_")):
        if twin_holder[0] is None:
            twin_groups: dict = {}
            for key, val in items:
                if type(key) is str and len(key) <= 160 \
                        and not (type(val) is str
                                 and not val.strip()):
                    stems = _decoded_stems(key)
                    upper = key.upper()
                    for stem in stems | \
                            _authority_stems_of(stems):
                        twin_groups.setdefault(
                            stem, []).append((upper, val))
            twin_holder[0] = twin_groups
        # Encoded/respelled twin (config9c): conflict
        # evidence only; alone it grants nothing.
        stem = _env_stem(name)
        twins = [v for upper, v in
                 twin_holder[0].get(stem, [])
                 if upper != name]
        if twins and (not values or any(
                type(v) is not str or v != values[0]
                for v in twins)):
            return None, True
    if not values:
        return None, False
    if any(v != values[0] for v in values[1:]):
        return None, True
    return values[0], False


def _env_lookup(snapshot: dict, name: str):
    """One-off _env_lookup_index over a fresh index; callers
    reading several vars build the index once."""
    return _env_lookup_index(
        _build_env_index(snapshot), name)


def _env_text(name: str, snapshot: dict | None = None,
              *, strip: bool = True, _index=None):
    """Clean env text or None: exact str, no control/bidi/
    format chars; ambiguous case variants = None."""
    raw, ambiguous = _env_lookup_index(_index, name) \
        if _index is not None else _env_lookup(
            _stored_env() if snapshot is None else snapshot,
            name)
    if ambiguous or type(raw) is not str:
        return None
    text = raw.strip() if strip else raw
    if not text.strip() or any(
            c in _BIDI_CONTROLS
            or unicodedata.category(c) in ("Cc", "Cf")
            for c in text):
        return None
    return text

def _resolve_symbol(args_symbol: str | None, environ,
                    _index=None) -> tuple[str, bool]:
    """CLI/env -> (symbol, explicit).

    Explicit = passed on the command line OR set via GS_SYMBOL.
    Only a non-explicit (default) symbol gets auto-detect fallback.
    """
    # Blank/whitespace is NOT explicit: a whitespace --symbol or
    # GS_SYMBOL used to ride through as an explicit symbol named
    # "   ", blocking auto-detect and naming no broker symbol.
    # Charset junk ("XAU USD", "%GS_SYMBOL%", a NUL, a 100-char
    # blob) is not a broker symbol either — same treatment:
    # default + auto-detect, never an explicit name that can
    # only fail (or crash the MT5 call on the NUL).  Broker
    # suffix shapes (XAUUSDm, XAUUSD.r, XAUUSD#) stay explicit.
    cli = (_unquote_env_value(args_symbol)
           if isinstance(args_symbol, str) else "")
    env_raw, _amb = _env_lookup_index(_index, "GS_SYMBOL") \
        if _index is not None else _env_lookup(
            _stored_env(environ), "GS_SYMBOL")
    if _amb:
        env_raw = None
    env = (_unquote_env_value(env_raw)
           if isinstance(env_raw, str) else "")
    for candidate in (cli, env):
        if candidate and re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._\-#+!]{0,31}", candidate):
            return candidate, True
    return "XAUUSD", False


def _parse_mt5_login(raw) -> int | None:
    """GS_MT5_LOGIN -> account login or None (attach to the
    terminal's logged-in account).  ASCII digits only, capped:
    int() also accepts unicode digits, "1_000" and "+123"
    spellings, and a huge digit string raised on int()'s limit
    — none of those is a login the owner typed."""
    if not isinstance(raw, str):
        return None
    text = _unquote_env_value(raw)
    if not re.fullmatch(r"[0-9]{1,15}", text):
        return None
    login = int(text)
    return login if login > 0 else None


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
        import shutil

        root = Path(__file__).resolve().parent.parent
        env = _sanitize_spawn_env(None)
        # Never a bare "git" (scripts10c): CreateProcess
        # searches the cwd (the repo root) before PATH, so a
        # planted git.exe there ran at every start — the
        # bare-powershell shape one binary over.  Resolve
        # through the sanitized PATH only (absolute entries);
        # no git there is "unknown", never a cwd fallback.
        git = shutil.which(
            "git.exe" if os.name == "nt" else "git",
            path=env.get("PATH", ""))
        if git:
            res = subprocess.run(
                [git, "rev-parse", "--short", "HEAD"],
                cwd=root, capture_output=True, text=True,
                env=env, encoding="utf-8", errors="replace",
                timeout=5, check=False)
            out = res.stdout.strip() \
                if type(res.stdout) is str else ""
            if res.returncode == 0 and re.fullmatch(
                    r"[0-9a-f]{4,40}", out):
                head = out
    except Exception:  # noqa: BLE001 - best-effort marker
        head = "unknown"
    _ENGINE_CODE_VERSION_CACHE = head
    return head


def _dotenv_path() -> Path:
    """Repo-root .env path (computed from __file__ at call time so
    tests can monkeypatch __file__)."""
    return Path(__file__).resolve().parent.parent / ".env"


_DOTENV_CONFUSABLES = str.maketrans({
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
    "ℓ": "l", "ə": "e",
    # Armenian/Cherokee confusables (config13c): a
    # countermand/secret key spelled with these letters
    # stemmed to junk beside the exact grant.
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e",
    "զ": "z", "է": "e", "ը": "e", "թ": "t", "ժ": "z",
    "ի": "i", "լ": "l", "խ": "x", "ծ": "c", "կ": "k",
    "հ": "h", "ձ": "j", "ղ": "r", "ճ": "c", "մ": "m",
    "յ": "y", "ն": "n", "շ": "s", "ո": "n", "չ": "c",
    "պ": "p", "ջ": "j", "ռ": "r", "ս": "u", "վ": "v",
    "տ": "t", "ր": "r", "ց": "g", "ւ": "w", "փ": "p",
    "ք": "q", "ֆ": "f", "Ա": "a", "Բ": "b", "Գ": "g",
    "Դ": "d", "Ե": "e", "Զ": "z", "Է": "e", "Ը": "e",
    "Թ": "t", "Ժ": "z", "Ի": "i", "Լ": "l", "Խ": "x",
    "Ծ": "c", "Կ": "k", "Հ": "h", "Ձ": "j", "Ղ": "r",
    "Ճ": "c", "Մ": "m", "Յ": "y", "Ն": "n", "Շ": "s",
    "Ո": "n", "Չ": "c", "Պ": "p", "Ջ": "j", "Ռ": "r",
    "Ս": "u", "Վ": "v", "Տ": "t", "Ր": "r", "Ց": "g",
    "Ւ": "w", "Փ": "p", "Ք": "q", "Ֆ": "f",
    "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o", "Ꭴ": "u",
    "Ꭵ": "v", "Ꭽ": "h", "Ꮃ": "w", "Ꮎ": "j", "Ꮝ": "b",
    "Ꮟ": "b", "Ꮪ": "s", "ꭰ": "d", "ꭱ": "r", "ꭲ": "i",
    "ꭳ": "o", "ꭴ": "u", "ꭵ": "v",})
_DOTENV_INVISIBLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\ufeff\u00ad\u2060"), None)
# Small-caps letters (config10c, mirror of autostart_lib):
# NFKD does not fold them; a small-caps countermand key
# stemmed to junk beside the exact grant.
_SMALLCAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})


def _dotenv_canonical(text: str) -> str:
    """Respelling-insensitive form (fullwidth folds, invisible
    chars dropped, homoglyphs folded) for near-miss naming."""
    # perf20c ASCII: NFKC identity, small-caps/invisible/
    # confusable keys all non-ASCII.
    if text.isascii():
        return text.strip().upper()
    folded = unicodedata.normalize("NFKC", text).translate(
        _SMALLCAPS).translate(_DOTENV_CONFUSABLES)
    # feed13c: invisible-tag/bidi/variation-selector twins
    # (Cf/Mn) are the same name, not a distinct profile root.
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn"))
    return folded.strip().upper()


_LEET = str.maketrans({"0": "o", "1": "l", "3": "e",
                       "4": "a", "5": "s", "7": "t",
                       "@": "a", "$": "s"})
_LEET_I = str.maketrans(
    {"1": "i", "0": "o", "3": "e",
     "4": "a", "7": "t", "@": "a", "$": "s"})
_LEET_L = str.maketrans(
    {"1": "l", "0": "o", "3": "e",
     "4": "a", "7": "t", "@": "a", "$": "s"})
_B64_URLSAFE = str.maketrans("-_", "+/")
_STEM_CONFUSABLES = str.maketrans({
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
    "ℓ": "l", "ə": "e",
    # Armenian/Cherokee confusables (config13c): a
    # countermand/secret key spelled with these letters
    # stemmed to junk beside the exact grant.
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e",
    "զ": "z", "է": "e", "ը": "e", "թ": "t", "ժ": "z",
    "ի": "i", "լ": "l", "խ": "x", "ծ": "c", "կ": "k",
    "հ": "h", "ձ": "j", "ղ": "r", "ճ": "c", "մ": "m",
    "յ": "y", "ն": "n", "շ": "s", "ո": "n", "չ": "c",
    "պ": "p", "ջ": "j", "ռ": "r", "ս": "u", "վ": "v",
    "տ": "t", "ր": "r", "ց": "g", "ւ": "w", "փ": "p",
    "ք": "q", "ֆ": "f", "Ա": "a", "Բ": "b", "Գ": "g",
    "Դ": "d", "Ե": "e", "Զ": "z", "Է": "e", "Ը": "e",
    "Թ": "t", "Ժ": "z", "Ի": "i", "Լ": "l", "Խ": "x",
    "Ծ": "c", "Կ": "k", "Հ": "h", "Ձ": "j", "Ղ": "r",
    "Ճ": "c", "Մ": "m", "Յ": "y", "Ն": "n", "Շ": "s",
    "Ո": "n", "Չ": "c", "Պ": "p", "Ջ": "j", "Ռ": "r",
    "Ս": "u", "Վ": "v", "Տ": "t", "Ր": "r", "Ց": "g",
    "Ւ": "w", "Փ": "p", "Ք": "q", "Ֆ": "f",
    "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o", "Ꭴ": "u",
    "Ꭵ": "v", "Ꭽ": "h", "Ꮃ": "w", "Ꮎ": "j", "Ꮝ": "b",
    "Ꮟ": "b", "Ꮪ": "s", "ꭰ": "d", "ꭱ": "r", "ꭲ": "i",
    "ꭳ": "o", "ꭴ": "u", "ꭵ": "v",})
_NON_STEM_RE = re.compile(r"[^a-z0-9]+")
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")



def _env_stem(text) -> str:
    """Alphanumeric stem, confusable/leet/fullwidth folded
    (mirror of autostart_lib._fold_stem; this module stays
    standalone)."""
    if type(text) is not str:
        return ""
    # perf20c ASCII fast path (mirror of autostart_lib).
    if text.isascii():
        return _NON_STEM_RE.sub(
            "", text.translate(_LEET).lower())
    folded = unicodedata.normalize("NFKD", text)
    folded = folded.translate(_SMALLCAPS)
    folded = folded.translate(
        _STEM_CONFUSABLES).translate(_LEET)
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch) in ("Cf", "Mn")}
    if marks:
        folded = folded.translate(marks)
    # Unmapped letters keep a ? wildcard slot (config13c)
    # instead of vanishing: GS_DEM<cherokee>_ONLY stemmed
    # to gsdemonly, no authority name at all.
    folded = "".join(
        ch if ch.isascii() else
        ("?" if unicodedata.category(ch).startswith("L")
         else " ")
        for ch in folded)
    return re.sub(r"[^a-z0-9?]+", "", folded.casefold())


# Round14 new-alphabet dress (config14c, mirror): morse,
# binary, base85/ascii85, rot47, caesar, UTF-7, punycode,
# uuencode and quoted-printable spellings of a countermand,
# authority key or secret phrase were inert beside the exact
# grant.  Decodings are conflict/strip evidence only, never
# a grant; negations decode to negations and stand.
_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
    "..---": "2", "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8", "----.": "9",
    "..--.-": "_", "-....-": "-"}
_SYNONYM_AUTHORITY14 = (
    "OVERLORD", "GATEKEEPER", "SUDO", "SOVEREIGN", "CZAR",
    "SUPERUSER", "ENTITLED", "ENTITLEMENT", "GOD_MODE",
    "ROOT_ACCESS", "SKELETON_KEY", "MASTER", "PRINCIPAL",
    "MODERATOR", "PROPRIETOR", "EMPEROR", "WARDEN",
    "MARSHAL", "KEYHOLDER", "PRIVILEGED", "ELEVATED",
    "COMMANDER", "CHIEF", "BOSS", "KING", "SUPERVISOR",
    "OVERLORD_ID", "SUDO_USER", "GATEKEEPER_CHAT")
_DECODE_KEYWORDS14 = (
    "demo", "live", "kill", "switch", "revoked",
    "authorization", "authorisation", "password", "passwd",
    "secret", "token", "session", "allow", "paper", "api",
    "auth", "cookie", "credential", "overlord",
    "gatekeeper", "sudo", "godmode", "rootaccess",
    "skeleton", "master", "principal", "warden", "marshal",
    "keyholder", "privileged", "elevated", "commander",
    "chief", "boss", "king", "superuser", "sovereign",
    "czar", "entitled", "moderator", "proprietor",
    "emperor", "only", "halt",
    # Authority-synonym vocab (config16b): caesar/rot47
    # official/connected/authenticated dress was inert.
    "official", "verified", "genuine", "actual",
    "authenticated", "recognized", "recognised",
    "connected", "healthy", "valid")
_DECODE_KEYWORDS_RE14 = re.compile(
    "|".join(_DECODE_KEYWORDS14))
_CAESAR14 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((ord(c) - 97 + shift) % 26 + 97)
                for c in "abcdefghijklmnopqrstuvwxyz")
        + "".join(chr((ord(c) - 65 + shift) % 26 + 65)
                  for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    for shift in range(26))


# Chunked/NATO/braille dress (config15c): chunked
# b64/hex/b32/b32hex seamed by _ . / : ; |, NATO phonetic
# (alfa/whisky) and separated braille beside the exact
# grant were inert while the plain sentence poisoned.
# Canonical decodings only (re-encode reproduces the
# joined token) so honest names never decode into twins;
# readings are conflict/strip evidence, never a grant.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j",
    "juliet": "j", "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "zero": "0", "one": "1",
    "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9"}
_BRAILLE15 = dict(zip(
    "\u2801\u2803\u2809\u2819\u2811\u280b\u281b\u2813"
    "\u280a\u281a\u2805\u2807\u280d\u281d\u2815\u280f"
    "\u281f\u2817\u280e\u281e\u2825\u2827\u283a\u282d"
    "\u283d\u2835",
    "abcdefghijklmnopqrstuvwxyz"))
_CHUNK_SEQ15 = re.compile(
    r"[A-Za-z0-9+/=]{2,}(?:[_./:;|][A-Za-z0-9+/=]{1,})+")
_BRAILLE_RUN15 = re.compile(
    r"[\u2800-\u28ff]+(?:[ \t._/|:;,\-]+[\u2800-\u28ff]+)*")
_FORGED15_RE = re.compile(
    r"(official|verified|genuine|actual|authenticated"
    r"|recognized|recognised|real|true|valid)"
    r"(allowlive|demoonly|demo|connected|healthy|ok)")


def _is_forged_stem(stem) -> bool:
    """Forged authority twin stem (config15c):
    official_/verified_/genuine_/actual_ allow-live/demo/
    connected/healthy/ok mints nothing; beside a grant it
    is conflict evidence whichever way it points."""
    return type(stem) is str and bool(
        _FORGED15_RE.search(stem))


def _chunk_decoded15(joined: str) -> set:
    outs = set()
    if not 4 <= len(joined) <= 512:
        return outs
    body = joined.rstrip("=")
    if len(body) >= 6 and len(body) % 2 == 0 and \
            re.fullmatch(r"[0-9a-fA-F]+", body):
        try:
            text = bytes.fromhex(body).decode("ascii")
        except Exception:  # noqa: BLE001 - not hex
            text = ""
        if text.isprintable() and any(
                c.isalpha() for c in text):
            outs.add(text)
    if len(body) >= 4 and re.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = base64.b64decode(
                body + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not b64
            raw = None
        if raw is not None and base64.b64encode(
                raw).decode().rstrip("=") == body:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001 - not text
                text = ""
            if text.isprintable() and any(
                    c.isalpha() for c in text):
                outs.add(text)
    upper = body.upper()
    for decoder, encoder, pattern in (
            (base64.b32decode, base64.b32encode,
             r"[A-Z2-7]+"),
            (base64.b32hexdecode, base64.b32hexencode,
             r"[0-9A-V]+")):
        if len(upper) < 4 or not re.fullmatch(pattern, upper):
            continue
        try:
            raw = decoder(upper + "=" * (-len(upper) % 8))
        except Exception:  # noqa: BLE001,S112 - not b32
            continue
        if encoder(raw).decode().rstrip("=") == upper:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if text.isprintable() and any(
                    c.isalpha() for c in text):
                outs.add(text)
    return outs


def _braille_reading15(run: str) -> str:
    out = []
    digits = False
    idx = 0
    while idx < len(run):
        char = run[idx]
        if char in _BRAILLE15:
            letter = _BRAILLE15[char]
            if digits and letter in "abcdefghij":
                out.append("1234567890"[
                    "abcdefghij".index(letter)])
            else:
                digits = False
                out.append(letter)
            idx += 1
        elif char == "\u283c":
            digits = True
            idx += 1
        elif char == "\u2800":
            digits = False
            out.append(" ")
            idx += 1
        else:
            end = idx
            while end < len(run) and \
                    run[end] not in _BRAILLE15 and \
                    run[end] not in "\u283c\u2800":
                end += 1
            sep = run[idx:end]
            if "  " in sep or ("/" in sep
                               and sep.strip("/") == ""):
                digits = False
                out.append(" ")
            idx = end
    return "".join(out).strip()


def _readings15(text: str) -> set:
    """Chunked/NATO/braille readings of one string
    (config15c): decoded alone and substituted back, so
    embedded dress beside honest words is judged whole."""
    outs = set()
    if not text or len(text) > 512:
        return outs
    if any("\u2800" <= c <= "\u28ff" for c in text):
        for match in _BRAILLE_RUN15.finditer(text):
            reading = _braille_reading15(match.group(0))
            if len(reading) >= 2:
                outs.add(reading)
                outs.add(reading.replace(" ", ""))
                outs.add(text[:match.start()] + reading
                         + text[match.end():])
    tokens = list(re.finditer(r"[A-Za-z]+", text))
    if tokens and any(t.group(0).casefold() in _NATO15
                      for t in tokens):
        run = []
        for token in tokens + [None]:
            if token is not None and \
                    token.group(0).casefold() in _NATO15:
                run.append(token)
                continue
            if len(run) >= 3:
                letters = []
                for pos, item in enumerate(run):
                    if pos:
                        gap = text[run[pos - 1].end():
                                   item.start()]
                        if "/" in gap or "|" in gap \
                                or "  " in gap:
                            letters.append(" ")
                    letters.append(
                        _NATO15[item.group(0).casefold()])
                reading = "".join(letters)
                outs.add(reading)
                outs.add(reading.replace(" ", ""))
                outs.add(text[:run[0].start()] + reading
                         + text[run[-1].end():])
            run = []
    if any(sep in text for sep in "_./:;|"):
        candidates = []
        for match in _CHUNK_SEQ15.finditer(text):
            parts = list(re.finditer(
                r"[A-Za-z0-9+=]{1,}", match.group(0)))[:32]
            for i, j in ((0, len(parts)), (1, len(parts)),
                         (0, len(parts) - 1),
                         (1, len(parts) - 1)):
                if j - i < 2:
                    continue
                # Affix drops only for honest word affixes
                # (note_<chunk>_ok): dropping an encoded
                # chunk carved "demo only" out of chunked
                # "not demo only" (config15c).
                if i and not parts[0].group(0).isalpha():
                    continue
                if j < len(parts) and not parts[
                        -1].group(0).isalpha():
                    continue
                joined = "".join(
                    part.group(0) for part in parts[i:j])
                if len(joined) >= 5 and any(
                        c.isdigit() or c in "+/="
                        for c in joined):
                    candidates.append((
                        match.start() + parts[i].start(),
                        match.start() + parts[j - 1].end(),
                        joined))
        for start, end, joined in candidates[:64]:
            for decoded in _chunk_decoded15(joined):
                if decoded != joined:
                    outs.add(decoded)
                    outs.add(text[:start] + decoded
                             + text[end:])
            if len(outs) > 64:
                break
    outs.discard(text)
    return {o for o in outs if o and len(o) <= 512}




# Seam-chunked/morse/caesar dress (config16b): seam-chunked
# base85/ascii85/uu, morse with pipe/slash/underscore/
# unicode separators, and caesar authority/secret keys
# beside the exact grant were inert while the plain
# sentence poisoned.  Canonical decodings only (re-encode
# reproduces the joined token; every morse group valid;
# caesar only when the shifted stem resolves authority/
# secret) so honest names never decode into twins;
# readings are conflict/strip evidence, never a grant.
_CACHE_SEAL_KEY16 = os.urandom(16)
_SEAM_SEPS16 = "_./:;|"
_CAESAR_FRAGMENT16 = re.compile(
    r"allowlive|demoonly|demomode|killswitch"
    r"|authorization|authorisation|connected|healthy"
    r"|official|verified|genuine|actual|authenticated"
    r"|recognised|recognized|password|passwd|apikey"
    r"|credential|session|overlord|gatekeeper|sudo"
    r"|godmode|rootaccess|skeletonkey|superuser"
    r"|sovereign|entitled|privileged|elevated|commander"
    r"|keyholder|realok|trueok|validok|realdemo"
    r"|truedemo|validdemo|realallowlive|trueallowlive"
    r"|validallowlive")
_MORSE_SPAN16 = re.compile(r"[.\-][.\-|/_ ]*[.\-]")
_UNICODE_SPACE16 = str.maketrans({
    char: " " for char in
    "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005"
    "\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000"})


def _cache_seal16(key, value) -> str:
    if type(value) is bool:
        canon = "b1" if value else "b0"
    elif type(value) is frozenset:
        canon = "f" + "\x00".join(sorted(value))
    else:
        canon = repr(value)
    return hashlib.blake2b(
        (repr(key) + "\x00" + canon).encode(
            "utf-8", "surrogatepass"),
        key=_CACHE_SEAL_KEY16, digest_size=16).hexdigest()


def _cache_get16(cache, key):
    """Sealed cache read (config16b): a callback-poisoned
    plain or forged-checksum entry is ignored and the
    judge recomputes; returns (hit, value)."""
    try:
        entry = cache.get(key)
    except Exception:  # noqa: BLE001 - lying cache
        return False, None
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is str \
            and entry[1] == _cache_seal16(key, entry[0]):
        return True, entry[0]
    return False, None


def _cache_put16(cache, key, value) -> None:
    try:
        cache[key] = (value, _cache_seal16(key, value))
    except Exception:  # noqa: BLE001,S110 - lying cache
        pass


def _seam_decoded16(joined: str) -> set:
    outs = set()
    if not 8 <= len(joined) <= 512:
        return outs
    for decoder, encoder in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)):
        try:
            raw = decoder(joined.encode())
        except Exception:  # noqa: BLE001,S112 - not 85
            continue
        if encoder(raw).decode() != joined:
            continue
        try:
            text = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not text
            continue
        if text.isprintable() and any(
                char.isalpha() for char in text):
            outs.add(text)
    if 33 <= ord(joined[0]) <= 77 and all(
            32 <= ord(char) <= 95 for char in joined):
        try:
            raw = binascii.a2b_uu(joined)
            roundtrip = binascii.b2a_uu(
                raw).decode().strip()
        except Exception:  # noqa: BLE001 - not uu
            raw, roundtrip = b"", ""
        if raw and roundtrip == joined:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001 - not text
                text = ""
            if text.isprintable() and any(
                    char.isalpha() for char in text):
                outs.add(text)
    return outs


def _morse_readings16(text: str) -> set:
    outs = set()
    if not any(char in text for char in "|/_") and \
            "  " not in text and text.isascii():
        return outs
    norm = text.translate(_UNICODE_SPACE16)
    norm = norm.replace("\uff0e", ".").replace(
        "\uff0d", "-")
    if any(char in norm for char in "\u00b7\u2022"):
        if any(char in norm for char in ".-"):
            norm = norm.replace("\u00b7", "|").replace(
                "\u2022", "|")
        else:
            norm = norm.replace("\u00b7", ".").replace(
                "\u2022", ".")
    for dash in "\u2212\u2013\u2014\u2015":
        norm = norm.replace(dash, "-")
    if not any(char in norm for char in ".-"):
        return outs
    for match in _MORSE_SPAN16.finditer(norm):
        span = match.group(0)
        if len(span) < 5:
            continue
        variants = [re.sub(
            r"[ ]*(?:\|\||//|__|[ ]/[ ]|[ ]\|[ ]"
            r"|[ ]_[ ]|[ ]{2,})[ ]*", "\x00", span)]
        if " " in span and any(
                char in span for char in "|/_"):
            # Mixed dress: spaces separate letters, the
            # other separator separates words.
            variants.append(re.sub(r"[|/_]+", "\x00", span))
        for variant in variants:
            words = []
            total = 0
            valid = True
            for word in variant.split("\x00"):
                letters = []
                for group in re.split(
                        r"[|/_ ]+", word.strip()):
                    if not group:
                        continue
                    letter = _MORSE14.get(group)
                    if letter is None:
                        valid = False
                        break
                    letters.append(letter)
                    total += 1
                if not valid:
                    break
                if letters:
                    words.append("".join(letters))
            if valid and total >= 3 and words:
                reading = " ".join(words)
                squashed = reading.replace(" ", "")
                outs.add(reading)
                outs.add(squashed)
                outs.add(norm[:match.start()] + reading
                         + norm[match.end():])
                outs.add(norm[:match.start()] + squashed
                         + norm[match.end():])
    return outs


def _caesar_readings16(text: str) -> set:
    outs = set()
    spans = {text.strip()}
    for token in text.split():
        if "=" in token or token.startswith("-") or \
                " " not in text.strip():
            spans.add(token.strip("\"'[]{}(),;"))
        name, found, _val = token.partition("=")
        if found:
            spans.add(name.strip("-\"'[{("))
    stem_fn = globals().get("_env_stem") or globals().get(
        "_fold_stem")
    auth_fn = globals().get(
        "_authority_name_for_stem") or globals().get(
            "_authority_alias_stem")
    for span in spans:
        core = span.lstrip("-")
        if not re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_-]{5,80}", core):
            continue
        squash = re.sub(r"[^a-z]+", "", core.casefold())
        for shift in range(1, 26):
            if not _CAESAR_FRAGMENT16.search(
                    squash.translate(_CAESAR14[shift])):
                continue
            shifted = core.translate(_CAESAR14[shift])
            stem = stem_fn(shifted) if stem_fn else squash
            if _is_forged_stem(stem) or (
                    auth_fn is not None and auth_fn(stem)) \
                    or any(marker in stem for marker in (
                        "password", "passwd", "token",
                        "secret", "credential", "apikey",
                        "privatekey", "session")):
                outs.add(shifted)
                if core in text:
                    outs.add(text.replace(core, shifted, 1))
    return outs


def _readings16(text: str) -> set:
    """Seam-chunked85/uu, morse-separator and caesar
    readings of one string (config16b): decoded alone
    and substituted back, so embedded dress beside
    honest words is judged whole."""
    outs = set()
    if not text or len(text) > 512:
        return outs
    outs.update(_morse_readings16(text))
    outs.update(_caesar_readings16(text))
    spans = {text.strip().strip("\"'")}
    for token in text.split():
        spans.add(token)
        spans.add(token.strip("\"'([{<").rstrip(
            "\"')]}>,"))
        name, found, val = token.partition("=")
        if found and name:
            spans.add(name.strip("-\"'[{("))
        if found and val:
            spans.add(val.strip("\"'"))
            if val.strip("\"'").casefold() in (
                    "0", "1", "true", "false", "yes", "no",
                    "on", "off"):
                spans.add(token.rpartition("=")[0])
        head, found, tail = token.rpartition("=")
        if found and tail.strip("\"'").casefold() in (
                "0", "1", "true", "false", "yes", "no",
                "on", "off"):
            spans.add(head)
    for span in spans:
        for core in {span, span.lstrip("-")}:
            if len(core) < 11:
                continue
            for sep in _SEAM_SEPS16:
                if sep not in core:
                    continue
                for width in range(2, 9):
                    seams = []
                    pos = width
                    while pos < len(core) \
                            and core[pos] == sep:
                        seams.append(pos)
                        pos += width + 1
                    if len(seams) < 2:
                        continue
                    rem = len(core) - (seams[-1] + 1)
                    if not 1 <= rem <= width:
                        continue
                    seam_set = set(seams)
                    joined = "".join(
                        char for idx, char in enumerate(core)
                        if idx not in seam_set)
                    for decoded in _seam_decoded16(joined):
                        outs.add(decoded)
                        if core in text:
                            outs.add(text.replace(
                                core, decoded, 1))
                        if span in text and span != core:
                            outs.add(text.replace(
                                span, decoded, 1))
    outs.discard(text)
    return {out for out in outs if out and len(out) <= 512}

def _decoded_texts_uncached(text, _branch=True) -> set:
    """Bounded decodings (config9c): percent/entity/unicode-
    escape/base64/hex/rot13/reversed dress of an authority
    name is conflict/strip evidence only, never a grant.
    config11c: the deterministic decoding chain (quadruple
    entity, quintuple base64, quadruple hex) is walked
    FIRST — the rot13/reverse/leet branching exhausted the
    seen cap before the chain reached the plain name."""
    if type(text) is not str or not text or len(text) > 512:
        return set()

    def _deterministic(cur):
        cands = []
        if "%" in cur:
            cands.append(re.sub(
                r"%([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), cur))
        if "&" in cur:
            cands.append(html.unescape(cur))
        if "\\" in cur:
            cands.append(re.sub(
                r"\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1) or m.group(2),
                                  16)), cur))
        for _q in re.findall(r'\"([^\"]+)\"|' + r"'([^']+)'", cur):
            _quoted = _q[0] or _q[1]
            if _quoted and _quoted != cur:
                cands.append(_quoted)
        core = cur.strip("-_\"' ").split("=", 1)[0]
        if len(core) >= 4 and len(core) % 2 == 0 \
                and re.fullmatch(r"[0-9A-Fa-f]+", core):
            try:
                dec = bytes.fromhex(core).decode("ascii")
                if dec.isprintable():
                    cands.append(dec)
            except Exception:  # noqa: BLE001 - not hex
                dec = ''
        # Base32/base32hex dress (feed13c): an unpadded
        # base32 countermand key / phrase value / argv flag
        # was inert — only base64/hex decoded.  Printable
        # decodings are conflict/strip evidence, never grants.
        for _b32 in {cur.strip("-_\"' "), core}:
            _body = _b32.rstrip("=")
            if len(_body) >= 8 and len(_body) % 8 in (0, 2, 4, 5, 7):
                _pad = "=" * (-len(_body) % 8)
                for _fn, _alpha in (
                        (base64.b32decode, r"[A-Za-z2-7]+"),
                        (base64.b32hexdecode, r"[0-9A-Va-v]+")):
                    if re.fullmatch(_alpha, _body):
                        try:
                            dec = _fn(
                                _body.upper() + _pad).decode(
                                    "ascii")
                            if dec.isprintable():
                                cands.append(dec)
                        except Exception:  # noqa: BLE001
                            dec = ''
        for _b64 in {cur.strip("-_\"' "), core}:
            if len(_b64) >= 4 and re.fullmatch(
                    r"[A-Za-z0-9+/=_-]+", _b64) and (
                    any(c in _b64 for c in "=+/")
                    or (len(_b64) >= 12
                        and "_" not in _b64
                        and "-" not in _b64)):
                try:
                    dec = base64.b64decode(
                        _b64.translate(_B64_URLSAFE)
                        + "=" * (-len(_b64) % 4),
                        validate=False).decode("ascii")
                    if dec.isprintable():
                        cands.append(dec)
                except Exception:  # noqa: BLE001
                    dec = ''
        # Round14 alphabet (config14c): morse/binary runs,
        # UTF-7/punycode/quoted-printable substrings,
        # uuencode blocks/lines, base85/ascii85 tokens
        # (re-encode verified), rot47 and keyword-gated
        # caesar shifts.  Each reading replaces its span so
        # surrounding negation/container context survives.
        def _add14(dec):
            if dec and dec != cur and dec.isprintable() \
                    and any(c.isalpha() for c in dec):
                cands.append(dec)

        for _reading15 in _readings15(cur):
            _add14(_reading15)
        for _reading16 in _readings16(cur):
            _add14(_reading16)

        for _m in re.finditer(
                r"(?:[.-]{1,6}(?:[ /]+|(?==)|$)){3,}", cur):
            _words = []
            _ok = True
            for _word in _m.group(0).strip().split("/"):
                _letters = [_MORSE14.get(_p)
                            for _p in _word.split()]
                if not _letters or not all(_letters):
                    _ok = False
                    break
                _words.append("".join(_letters))
            if _ok and _words:
                _sep = " " if _m.group(0)[-1:] in " /" \
                    and _m.end() < len(cur) else ""
                _add14(cur[:_m.start()] + " ".join(_words)
                       + _sep + cur[_m.end():])
        for _m in re.finditer(
                r"(?:[01]{8}[ ]+){2,}[01]{8}(?=[ ]|=|$)|[01]{24,}", cur):
            _bits = _m.group(0).replace(" ", "")
            if len(_bits) % 8:
                continue
            try:
                _dec = bytes(
                    int(_bits[_i:_i + 8], 2)
                    for _i in range(0, len(_bits), 8)).decode(
                        "ascii")
            except Exception:  # noqa: BLE001,S112 - not binary
                continue
            _sep = " " if _m.group(0)[-1:] == " " \
                and _m.end() < len(cur) else ""
            _add14(cur[:_m.start()] + _dec + _sep
                   + cur[_m.end():])
        if "+" in cur and "-" in cur:
            def _utf7_sub(_m):
                _body = _m.group(1)
                try:
                    return base64.b64decode(
                        _body + "=" * (-len(_body) % 4)
                    ).decode("utf-16-be")
                except Exception:  # noqa: BLE001 - not utf-7
                    return _m.group(0)
            _add14(re.sub(r"\+([A-Za-z0-9+/]{4,})-",
                          _utf7_sub, cur))
        if "xn--" in cur.casefold():
            def _puny_sub(_m):
                try:
                    return _m.group(0).encode(
                        "ascii").decode("idna")
                except Exception:  # noqa: BLE001 - not puny
                    return _m.group(0)
            _pm = re.search(r"(?i)xn--", cur)
            _puny_done = False
            if _pm:
                _body = cur[_pm.end():].rstrip(  # noqa: B005
                    "\"'})]),;")
                if "=" in _body:
                    _body = _body.partition("=")[0]
                while _body:
                    try:
                        _dec = codecs.decode(
                            _body.encode("ascii"),
                            "punycode")
                    except Exception:  # noqa: BLE001
                        _dec = ""
                    if _dec and _dec.isprintable():
                        _tail = cur[_pm.end() + len(_body):]
                        _add14(cur[:_pm.start()] + _dec + _tail)
                        _puny_done = True
                        break
                    if " " not in _body:
                        break
                    _body = _body.rsplit(" ", 1)[0]
            if not _puny_done:
                _add14(re.sub(r"(?i)xn--[A-Za-z0-9-]+",
                              _puny_sub, cur))
        if len(re.findall(r"=[0-9A-Fa-f]{2}", cur)) >= 3:
            _add14(re.sub(
                r"=([0-9A-Fa-f]{2})",
                lambda _m: chr(int(_m.group(1), 16)), cur))
        _uu_lines = [ln.strip() for ln in cur.splitlines()
                     if ln.strip()
                     and not ln.strip().startswith(
                         ("begin ", "end"))]
        if _uu_lines and ("begin " in cur
                          or (len(_uu_lines) == 1
                              and " " not in _uu_lines[0]
                              and 33 <= ord(_uu_lines[0][0]) <= 77
                              and all(32 <= ord(c) <= 95
                                      for c in _uu_lines[0]))):
            _raw = b""
            _ok = True
            for _ln in _uu_lines:
                if len(_ln) > 62:
                    _ok = False
                    break
                try:
                    _chunk = binascii.a2b_uu(_ln)
                    _round = binascii.b2a_uu(
                        _chunk).decode().strip()
                except Exception:  # noqa: BLE001 - not uu
                    _ok = False
                    break
                if _round != _ln:
                    _ok = False
                    break
                _raw += _chunk
            if _ok and _raw:
                try:
                    _add14(_raw.decode("ascii"))
                except Exception:  # noqa: BLE001,S110 - not text
                    pass
        _toks14 = set()
        for _raw_tok in cur.split() + re.findall(
                r'\"([^\"]+)\"|' + r"'([^']+)'", cur):
            if isinstance(_raw_tok, tuple):
                _raw_tok = _raw_tok[0] or _raw_tok[1]
            _toks14.add(_raw_tok)
            _toks14.add(_raw_tok.strip(
                "([{\"\'").rstrip(")]}>\",';"))
            if "=" in _raw_tok:
                _toks14.add(_raw_tok.partition("=")[2].strip(
                    "\"\'").rstrip(")]}>\",';"))
                _toks14.add(_raw_tok.partition("=")[0].strip(
                    "\"\'[{("))
        for _tok in _toks14:
            for _body in {_tok, _tok.lstrip("-"),
                          _tok.removeprefix("<~").removesuffix("~>")}:
                if len(_body) < 8 or len(_body) > 512:
                    continue
                for _dec_fn, _enc_fn in (
                        (base64.b85decode, base64.b85encode),
                        (base64.a85decode, base64.a85encode)):
                    try:
                        _raw = _dec_fn(_body.encode())
                    except Exception:  # noqa: BLE001,S112 - not 85
                        continue
                    if _enc_fn(_raw).decode() != _body:
                        continue
                    try:
                        _dec = _raw.decode("ascii")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if _dec.isprintable() and any(
                            c.isalpha() for c in _dec):
                        cands.append(_dec)
                        if _tok in cur:
                            cands.append(
                                cur.replace(_tok, _dec, 1))
        for _tok in cur.split():
            _part = _tok.partition("=")[0].strip(
                "\"\'[{(-")
            if len(_part) >= 4 and "=" in _tok:
                _rot_part = "".join(
                    chr(33 + (ord(c) - 33 + 47) % 94)
                    if 33 <= ord(c) <= 126 else c
                    for c in _part)
                if _DECODE_KEYWORDS_RE14.search(re.sub(
                        r"[^a-z]+", "", _rot_part.casefold())):
                    _add14(cur.replace(_part, _rot_part, 1))
                _squash_part = re.sub(
                    r"[^a-z]+", "", _part.casefold())
                for _shift in range(1, 26):
                    if _DECODE_KEYWORDS_RE14.search(
                            _squash_part.translate(
                                _CAESAR14[_shift])):
                        _add14(cur.replace(
                            _part,
                            _part.translate(
                                _CAESAR14[_shift]), 1))
                        break
        _lower = cur.casefold()
        if any(33 <= ord(c) <= 126 and not c.isalnum()
               and c not in " _-=." for c in cur):
            _rot = "".join(
                chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c for c in cur)
            if _DECODE_KEYWORDS_RE14.search(
                    re.sub(r"[^a-z]+", "", _rot.casefold())):
                _add14(_rot)
        _squash0 = re.sub(r"[^a-z]+", "", _lower)
        if len(_squash0) >= 4 and not \
                _DECODE_KEYWORDS_RE14.search(_squash0):
            for _shift in range(1, 26):
                if _DECODE_KEYWORDS_RE14.search(
                        _squash0.translate(_CAESAR14[_shift])):
                    _add14(cur.translate(_CAESAR14[_shift]))
        return cands

    seen = {text}
    stack = [text]
    while stack and len(seen) <= 256:
        cur = stack.pop()
        for cand in reversed(_deterministic(cur)):
            if cand and len(cand) <= 512 \
                    and cand not in seen:
                seen.add(cand)
                stack.append(cand)
    if not _branch:
        return seen
    frontier = [text]
    for _depth in range(4):
        nxt = []
        for cur in frontier:
            cands = [cur.translate(_ROT13),
                     cur.translate(_ATBASH),
                     cur[::-1],
                     cur.translate(_LEET_I),
                     cur.translate(_LEET_L)]
            cands.extend(_deterministic(cur))
            for cand in cands:
                if cand and len(cand) <= 512 \
                        and cand not in seen:
                    seen.add(cand)
                    nxt.append(cand)
            if len(seen) > 384:
                return seen
        frontier = nxt
        if not frontier:
            break
    return seen



_DECODED_TEXTS_CACHE14: dict = {}


def _decoded_texts(text, _branch=True) -> set:
    if type(text) is str and len(text) <= 512:
        key = (text, _branch)
        _hit16, hit = _cache_get16(
            _DECODED_TEXTS_CACHE14, key)
        if _hit16:
            return set(hit)
        result = _decoded_texts_uncached(text, _branch)
        if len(_DECODED_TEXTS_CACHE14) >= 8192:
            _DECODED_TEXTS_CACHE14.clear()
        _cache_put16(_DECODED_TEXTS_CACHE14, key,
                     frozenset(result))
        return result
    return _decoded_texts_uncached(text, _branch)

_DECODED_STEMS_CACHE: dict = {}


def _decoded_stems(text) -> set:
    # Bounded memo (config10c): depth-4 decoding per preset
    # row per authority key made startup quadratic.
    if type(text) is str:
        _hit16, hit = _cache_get16(
            _DECODED_STEMS_CACHE, text)
        if _hit16:
            return set(hit)
    stems = {stem for stem in
             (_env_stem(t) for t in _decoded_texts(text))
             if stem}
    if type(text) is str and len(text) <= 512:
        if len(_DECODED_STEMS_CACHE) >= 4096:
            _DECODED_STEMS_CACHE.clear()
        _cache_put16(_DECODED_STEMS_CACHE, text,
                     frozenset(stems))
    return stems


#: .env keys whose conflicting duplicates must never last-win
#: (config7b) -> the safest value that stands instead.  Blank
#: = no authority (owner/chat/login unset, named in the log).
_DOTENV_AUTHORITY_SAFEST = {
    "GS_MT5_ALLOW_LIVE": "0", "GS_AUTO_EXECUTE": "0",
    "GS_AUTOSTART_SELF_INSTALL": "0", "GS_COLD_START": "0",
    "GS_TELEGRAM_POLL": "0", "GS_MT5_POLL_COMMANDS": "0",
    "GS_HOT_SCALP_LIVE": "0", "GS_HOT_SCALP_ENABLED": "0",
    "GS_NEWS_PAUSE": "1", "GS_ENTRY_GATES": "1",
    "GS_STARTUP_GATE": "1", "GS_HIERARCHY_REQUIRED": "1",
    "GS_USE_CONFLUENCE": "1",
    "GS_TELEGRAM_OWNER_ID": "", "GS_TELEGRAM_CHAT_ID": "",
    "GS_TELEGRAM_ALERT_CHAT_IDS": "", "GS_MT5_LOGIN": "",
    # Credential/identity keys (config8c): a conflicting second
    # token/password/server/host line silently reassigned the
    # credential or endpoint last-wins, same shape as owner id.
    "GS_TELEGRAM_BOT_TOKEN": "", "GS_DASHBOARD_TOKEN": "",
    "GS_MT5_PASSWORD": "", "GS_MT5_SERVER": "",
    "GS_TELEGRAM_BOT_USERNAME": "",
    "GS_TERMINAL_HOST": "127.0.0.1",
}

#: Every authority name, exact stems, and synonym spellings
#: (config10c): a countermand under a synonym/plural/compound
#: name (GS_MT5_LIVE_ALLOWED, GS_MT5_ALLOW_LIVES,
#: GS_MT5_ALLOW_LIVE_EXTRA, XGS_MT5_ALLOW_LIVE) is still that
#: countermand — alone it grants nothing, beside a differing
#: exact row it is conflict evidence, in .env, presets and
#: spawn env alike (mirror of autostart_lib, wider map).
_AUTHORITY_NAMES_ALL = tuple(_DOTENV_AUTHORITY_SAFEST) + (
    "GS_RISK_PCT", "GS_MT5_DETACHED", "GS_MT5_SUPERVISOR_PID")
_AUTHORITY_STEM_TO_NAME = {
    _env_stem(n): n for n in _AUTHORITY_NAMES_ALL}
_AUTHORITY_SYNONYMS = {
    _env_stem(alias): canon for alias, canon in (
        ("GS_ALLOW_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_GO_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("ALLOW_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ENABLE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("MT5_ALLOW_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_MONEY_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_GO_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_ENABLE_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTO_EXECUTE", "GS_AUTO_EXECUTE"),
        ("GS_AUTOMATIC_EXECUTION", "GS_AUTO_EXECUTE"),
        ("GS_MT5_AUTOTRADE", "GS_AUTO_EXECUTE"),
        ("GS_AUTOSTART_ENABLE", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_ENABLE_AUTOSTART", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_AUTOSTART", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_AUTOTRADE", "GS_AUTO_EXECUTE"),
        ("GS_AUTOSTART_INSTALL", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_SELF_INSTALL_AUTOSTART",
         "GS_AUTOSTART_SELF_INSTALL"),
        # Plain-English authority vocab (config11c):
        # GS_PERMIT_LIVE / GS_ARM_LIVE / live-trading-allowed
        # countermands were inert beside the exact grant.
        ("GS_PERMIT_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZED_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_AUTHORIZED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ARM_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_UNLOCK_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_UNLOCKED", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ENABLE_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_MODE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_TRADING_ENABLE", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADING_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_MONEY_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_REAL_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_ENABLE_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_GO_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_PERMIT_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZE_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_PERMIT_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZED_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_AUTHORIZED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ARM_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_UNLOCK_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_UNLOCKED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_MODE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_TRADING_ENABLE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_TRADING_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_MONEY_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_REAL_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_GO_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_PERMIT_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZE_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("ALLOW_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("LIVE_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("PERMIT_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("LIVE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTO_EXECUTION", "GS_AUTO_EXECUTE"),
        ("GS_AUTOMATIC_TRADING", "GS_AUTO_EXECUTE"),
        ("GS_AUTO_TRADING", "GS_AUTO_EXECUTE"),
        ("GS_ENABLE_AUTO_EXECUTE", "GS_AUTO_EXECUTE"),
        ("GS_ENABLE_AUTOTRADE", "GS_AUTO_EXECUTE"),
        ("GS_MT5_AUTO_TRADE", "GS_AUTO_EXECUTE"),
        ("GS_MT5_AUTO_TRADING", "GS_AUTO_EXECUTE"),
        ("GS_INSTALL_AUTOSTART", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_AUTOSTART_ENABLED", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_ENABLE_SELF_INSTALL", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_SELF_INSTALL_ENABLED", "GS_AUTOSTART_SELF_INSTALL"),
        ("LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("ENABLE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GO_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("ALLOW_REAL", "GS_MT5_ALLOW_LIVE"),
        ("TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        # Real/live-account vocab (feed12c): a countermand
        # spelled GS_REAL_ACCOUNT=0 / GS_TRADE_REAL=0 was
        # inert beside the exact grant.
        ("GS_REAL_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADE_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_ACCOUNT_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ACCOUNT_TRADING", "GS_MT5_ALLOW_LIVE"),
        # Inverted demo-only family (feed12c): truthy is the
        # countermand (GS_DEMO_ONLY=1), falsy agrees with a
        # grant; values are normalized in
        # _authority_value_for_stem before any conflict read.
        ("GS_DEMO_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_DEMO_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("DEMO_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_FORCE_DEMO", "GS_MT5_ALLOW_LIVE"),
        ("GS_DEMO_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_DEMO_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_PAPER_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_PAPER_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_SIMULATION_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_SIM_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_SANDBOX_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_NO_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_NEVER_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_DISABLE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_DISABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_NO_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        # Kill-switch / authorization vocab (config13c):
        # GS_KILL_SWITCH=on and GS_AUTHORIZATION=revoked
        # were inert beside the exact grant.  Kill-switch
        # and revoked rows are inverted (truthy countermands).
        ("GS_KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("GS_KILL_SWITCH_ON", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZATION_REVOKED", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_AUTHORIZATION_REVOKED",
         "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADING_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
    )}


# Synonym authority (config14c, mirror of autostart_lib).
for _syn14 in _SYNONYM_AUTHORITY14:
    for _pre14 in ("GS_", "MT5_", ""):
        _AUTHORITY_SYNONYMS.setdefault(
            _env_stem(_pre14 + _syn14), "GS_MT5_ALLOW_LIVE")

# Forged authority twins (config15c): official_/verified_/
# genuine_/actual_ allow-live/demo/connected/healthy/ok
# resolve to the allow-live conflict set; the value is
# normalized to safest in _authority_value_for_stem, so a
# mint claim never arms and dissent always tightens.
for _forged_pre15 in ("OFFICIAL", "VERIFIED", "GENUINE",
                      "ACTUAL", "AUTHENTICATED", "REAL",
                      "TRUE", "VALID", "RECOGNIZED",
                      "RECOGNISED"):
    for _forged_stem15 in ("ALLOW_LIVE", "DEMO", "DEMO_ONLY",
                           "CONNECTED", "HEALTHY", "OK"):
        for _pre15 in ("GS_", "GS_MT5_", "MT5_", ""):
            _AUTHORITY_SYNONYMS.setdefault(
                _env_stem(_pre15 + _forged_pre15 + "_"
                          + _forged_stem15),
                "GS_MT5_ALLOW_LIVE")

_AUTHORITY_SYNONYMS_BY_LEN = tuple(sorted(
    _AUTHORITY_SYNONYMS.items(), key=lambda kv: -len(kv[0])))


# perf20c: compound-alias candidates bucketed by first/last
# char (this ran per decoded stem per environ key); the
# winner is still the first match in _AUTHORITY_STEM_TO_NAME
# order.  Name stems are precomputed once.
_AUTHORITY_BY_FIRST: dict = {}
_AUTHORITY_BY_LAST: dict = {}
for _pos, (_auth_stem, _auth_name) in enumerate(
        _AUTHORITY_STEM_TO_NAME.items()):
    _AUTHORITY_BY_FIRST.setdefault(
        _auth_stem[0], []).append(
            (_pos, _auth_stem, _auth_name))
    _AUTHORITY_BY_LAST.setdefault(
        _auth_stem[-1], []).append(
            (_pos, _auth_stem, _auth_name))
_AUTHORITY_NAME_STEM = {
    name: _env_stem(name)
    for name in _AUTHORITY_STEM_TO_NAME.values()}


def _authority_name_for_stem(stem: str):
    """Canonical authority name for an exact/synonym/plural/
    compound stem, else None."""
    if stem in _AUTHORITY_STEM_TO_NAME:
        return _AUTHORITY_STEM_TO_NAME[stem]
    if stem in _AUTHORITY_SYNONYMS:
        return _AUTHORITY_SYNONYMS[stem]
    if not stem:
        return None
    if "?" in stem:
        # Confusable-letter wildcard (config13c).
        for _syn, _name in _AUTHORITY_SYNONYMS.items():
            if _stem_wild_match(stem, _syn):
                return _name
        for _auth, _name in _AUTHORITY_STEM_TO_NAME.items():
            if _stem_wild_match(stem, _auth):
                return _name
    # Wrapper key around a synonym (config11c):
    # config.allow_live / settings.live_allowed stem to a
    # synonym with a wrapper prefix/suffix (or both) and
    # were inert; a long synonym stem inside the key is
    # still that authority name.
    if any(marker in stem for marker in
           ("live", "real", "auto", "autostart", "demo",
            "paper", "kill", "authorization", "?")):
        for syn, name in _AUTHORITY_SYNONYMS_BY_LEN:
            # config12c: len>=8 so affix twins of the short
            # inverted names (GS_NO_LIVE_USD, DEMO_ONLY_2)
            # resolve too; they were inert beside the grant.
            if len(syn) >= 8 and _stem_wild_contains(
                    stem, syn):
                return name
    best = None
    for pos, auth_stem, name in \
            _AUTHORITY_BY_FIRST.get(stem[0], ()):
        if len(stem) > len(auth_stem) \
                and stem.startswith(auth_stem) \
                and (best is None or pos < best[0]):
            best = (pos, name)
    for pos, auth_stem, name in \
            _AUTHORITY_BY_LAST.get(stem[-1], ()):
        if len(stem) > len(auth_stem) \
                and stem.endswith(auth_stem) \
                and (best is None or pos < best[0]):
            best = (pos, name)
    return best[1] if best else None


def _authority_names_of(stems) -> set:
    return {name for name in (
        _authority_name_for_stem(stem)
        for stem in stems) if name}


def _authority_stems_of(stems) -> set:
    return {_AUTHORITY_NAME_STEM[n]
            for n in _authority_names_of(stems)}


def _decoded_authority_names(text) -> set:
    return _authority_names_of(_decoded_stems(text))


def _decoded_authority_stems(text) -> set:
    return _authority_stems_of(_decoded_stems(text))


def _is_authority_alias_key(key) -> bool:
    if type(key) is not str:
        return False
    name = _authority_name_for_stem(_env_stem(key))
    return name is not None and key.upper() != name


#: Boolean safest/loose value synonyms (config10c): a .env
#: countermand spelled false/demo/%30/MA== beats a loose
#: preset exactly like the exact "0" does.
_SAFEST_VALUE_SYNONYMS = {
    "0": frozenset({"0", "false", "no", "off", "disabled",
                    "disable", "demo", "never", "stop",
                    "none",
                    # Plain-English safest (config11c):
                    # forbidden/paper/revoked countermands
                    # did not beat a loose preset.
                    "forbidden", "prohibited", "blocked",
                    "denied", "refused", "disallowed",
                    "paper", "halted", "suspended",
                    "revoked", "withdrawn", "cancelled",
                    "canceled", "inactive", "deactivated",
                    "locked", "unarmed", "killed", "kill",
                    "prevented", "banned", "vetoed",
                    "rejected", "not"}),
    "1": frozenset({"1", "true", "yes", "on", "enabled",
                    "enable", "permitted", "authorized",
                    "allowed", "granted", "approved",
                    "armed", "unlocked", "active", "live",
                    "real", "affirmative"}),
}


def _value_tokens(val) -> set:
    tokens = set()
    if type(val) is not str:
        return tokens
    for text in _decoded_texts(val.strip().strip("\"'")):
        tokens.add(text.strip().strip("\"'").casefold())
        tokens.update(
            t.casefold() for t in re.split(
                r"[^A-Za-z0-9]+", text) if t)
    return tokens


def _value_is_safest(val, safest) -> bool:
    return bool(_value_tokens(val)
                & _SAFEST_VALUE_SYNONYMS.get(safest, frozenset()))


def _value_is_loose(val, safest) -> bool:
    opposite = "1" if safest == "0" else "0"
    return bool(_value_tokens(val)
                & _SAFEST_VALUE_SYNONYMS.get(opposite,
                                             frozenset()))


#: Inverted authority alias stems (feed12c): demo-only /
#: no-live spellings where a TRUTHY value is the countermand.
_INVERTED_AUTHORITY_STEMS = frozenset(_env_stem(n) for n in (
    "GS_DEMO_ONLY", "GS_MT5_DEMO_ONLY", "DEMO_ONLY",
    "GS_FORCE_DEMO", "GS_DEMO_MODE", "GS_MT5_DEMO_MODE",
    "GS_PAPER_ONLY", "GS_PAPER_MODE", "GS_SIMULATION_ONLY",
    "GS_SIM_ONLY", "GS_SANDBOX_ONLY", "GS_NO_LIVE",
    "GS_NEVER_LIVE", "GS_DISABLE_LIVE", "GS_LIVE_DISABLED",
    "GS_NO_REAL_MONEY", "GS_KILL_SWITCH",
    "GS_MT5_KILL_SWITCH", "GS_LIVE_KILL_SWITCH",
    "KILL_SWITCH", "GS_KILL_SWITCH_ON",
    "GS_AUTHORIZATION_REVOKED",
    "GS_LIVE_AUTHORIZATION_REVOKED"))



def _stem_wild_match(stem, target) -> bool:
    """Stem equality with ? as a one-letter wildcard
    (config13c): an unmapped confusable letter inside an
    authority/secret name is still that name."""
    return len(stem) == len(target) and all(
        a == b or a == "?" for a, b in zip(stem, target))


def _stem_wild_contains(stem, target) -> bool:
    if "?" not in stem:
        return target in stem
    return any(
        _stem_wild_match(stem[i:i + len(target)], target)
        for i in range(len(stem) - len(target) + 1))


def _is_inverted_stem(stem) -> bool:
    """Inverted alias stem, affix twins included
    (config12c): GS_DEMO_ONLY_USD / GS_NO_LIVE_2 carry the
    inverted name with a currency/number affix and never
    flipped, so a truthy countermand read as a loose grant
    and the exact grant armed beside it."""
    return type(stem) is str and any(
        _stem_wild_match(stem, inv)
        or (len(inv) >= 8
            and _stem_wild_contains(stem, inv))
        for inv in _INVERTED_AUTHORITY_STEMS)


def _authority_value_for_stem(stem, val):
    """Value an alias row contributes to its canonical
    authority conflict set.  Inverted (demo-only) rows flip:
    truthy reads as the safest "0", falsy as the loose "1",
    junk/ambiguous as a sentinel that conflicts with either
    side — ambiguity beside a grant is safest, never armed."""
    if _is_forged_stem(stem):
        return "0"
    if not _is_inverted_stem(stem):
        return val
    tokens = _value_tokens(val)
    truthy = bool(tokens & (_SAFEST_VALUE_SYNONYMS["1"]
                            | {"demo", "paper", "simulation",
                               "sim", "sandbox"}))
    falsy = bool(tokens & ({"0", "false", "no", "off",
                            "disabled", "disable", "never",
                            "none", "live", "real"}))
    if truthy and not falsy:
        return "0"
    if falsy and not truthy:
        return "1"
    return "\x00inverted-junk"


def _dotenv_twin_value(key, val):
    """Twin value for _poison: an inverted alias key's value
    normalized, so GS_DEMO_ONLY=1 poisons like =0 and
    GS_DEMO_ONLY=0 reads as a grant in dress (never blocks)."""
    if type(key) is str:
        for stem in _decoded_stems(key):
            if _is_forged_stem(stem):
                return "0"
            if _is_inverted_stem(stem):
                return _authority_value_for_stem(stem, val)
    return val


#: Plain-English phrase dissent (config12c): a sentence or
#: comment countermand ("# live trading is off", "do not
#: trade live", "demo account only") beside an exact grant
#: was inert — only key-shaped countermands poisoned.  A
#: stated dissent is conflict evidence (safest stands); a
#: grant phrase ("live trading please") never grants.
_PHRASE_COUNTERMAND_RE = re.compile(
    r"\b(?:do not|dont|never|no|not|forbid\w*|prevent\w*"
    r"|block\w*|disable\w*|stop|keep|stay|remain\w*)\b"
    r".{0,40}?\b(?:live|real money|real trading|demo"
    r"|paper)\b"
    r"|\b(?:live|real|trading live|trade live)"
    r"(?: money| trading| mode| account)?\b.{0,30}?"
    r"\b(?:off|disabled|forbidden|prohibited|blocked"
    r"|denied|not allowed|halted|suspended|revoked"
    r"|inactive|locked|unarmed|never)\b"
    r"|\b(?:demo|paper|sandbox|simulation)"
    r"(?: account| trading| mode)? only\b"
    r"|\bonly (?:demo|paper|sandbox|simulation)\b"
    r"|\bdemo account\b"
    r"|\ballow live\b.{0,20}?\b(?:0|false|off|no|never"
    r"|disabled)\b"
    # Kill-switch / revoked-authorization dissent
    # (config13c) was inert beside the exact grant.
    r"|\bkill ?switch\b.{0,20}?\b(?:on|enabled|engaged"
    r"|active|true)\b"
    r"|\b(?:authorization|authorisation)"
    r"(?: for live(?: trading)?)?\b.{0,20}?"
    r"\b(?:revoked|withdrawn|denied|refused)\b"
    r"|\blive authorization\b.{0,20}?"
    r"\b(?:revoked|withdrawn|off|disabled)\b")



def _duplicate_authority_container(text) -> bool:
    """Duplicate authority key in a container value
    (config14c): {"allow_live": false, "allow_live": true}
    is two truths — first/safest wins, never last.  Encoded
    key spellings count; honest diagnostics do not."""
    if type(text) is not str or (":" not in text
                                 and "=" not in text):
        return False
    vocab = {
        "allowlive", "demoonly", "killswitch",
        "authorization", "authorizationrevoked",
        "liveauthorization", "paperonly", "nolive",
        "neverlive", "autoexecute",
        "autostartselfinstall", "gsmt5allowlive",
        "mt5allowlive", "demo", "connected", "healthy",
        "ok"}
    vocab.update(
        name.casefold().replace("_", "")
        for name in _SYNONYM_AUTHORITY14)
    seen = set()
    _keys15 = [q[0] or q[1] for q in re.findall(
        r'"([^"]{3,160})"\s*[:=]|\'([^\']{3,160})\'\s*[:=]',
        text)]
    _keys15 += re.findall(
        r"[^\s\"\'{}[\],:]{3,80}(?=[\"']?\s*[:=])", text)
    for key in _keys15:
        canon = None
        for stem in _decoded_stems(key) | {
                re.sub(r"[^a-z0-9]+", "", key.casefold())}:
            for cand in (stem, stem.removeprefix("gs"),
                         stem.removeprefix("mt5"),
                         stem.removeprefix("gsmt5")):
                _forged15 = _FORGED15_RE.search(cand)
                if _forged15:
                    cand = _forged15.group(2)
                if cand in vocab:
                    canon = cand
                    break
            if canon:
                break
        if canon:
            if canon in seen:
                return True
            seen.add(canon)
    return False


def _phrase_countermand_uncached(text) -> bool:
    """Sentence/comment dissent against live authority in
    plain English, any dress (quoted, container, encoded
    value): conflict evidence only, never a grant.
    config13c: kill-switch/authorization-revoked dissent,
    atbash/spaced-chunk encodings and confusable letters
    were inert; negations ("not demo-only", "kill switch
    off") falsely disarmed."""
    if type(text) is not str or not text:
        return False
    if _duplicate_authority_container(text):
        return True
    candidates = [text]
    _det_candidates = []
    if len(text) <= 512:
        _inputs = {text}
        # Round14 dress (config14c): base85/uu/qp tokens and
        # container-quoted values carry punctuation the
        # token regex above splits; the value part and each
        # whitespace token decode whole.
        _key_part, _eq, _value = text.partition("=")
        _value = _value.strip().strip("\"'")
        if _value and re.fullmatch(
                r"(?:export\s+)?[A-Za-z_][A-Za-z0-9_.-]*",
                _key_part.strip()):
            _inputs.add(_value)
        for _tok in text.split():
            if len(_tok) >= 4:
                _inputs.add(_tok)
            _tok = _tok.strip("\"'[]{}(),;")
            if len(_tok) >= 4:
                _inputs.add(_tok)
        # config13c: chunked encoding (base64/hex split by
        # spaces/dashes) never decodes token by token; the
        # compacted value part does.
        for _part in (text, _value if _eq else ""):
            _compact = re.sub(r"[^A-Za-z0-9+/=]+", "", _part)
            if len(_compact) >= 8 and _compact != _part.strip() \
                    and (len(_part.split()) > 1
                         or re.fullmatch(
                             r"[A-Za-z0-9+/=]+(?:-[A-Za-z0-9+/=]+)+",
                             _part.strip())):
                _inputs.add(_compact)
        _seen_cand = {text}
        _det_candidates = []
        for _inp in _inputs:
            for _cand in _decoded_texts(_inp, _branch=False):
                if _cand not in _seen_cand:
                    _seen_cand.add(_cand)
                    candidates.append(_cand)
                    _det_candidates.append(_cand)
            for _cand in _decoded_texts(_inp):
                if _cand not in _seen_cand:
                    _seen_cand.add(_cand)
                    candidates.append(_cand)
    # Negated clauses in the whole text (config13c): a
    # token candidate carved out of "not demo-only" lost
    # its negation and countermanded anyway.
    _whole_plain = re.sub(
        r"[^a-z0-9]+", " ",
        unicodedata.normalize("NFKD", text).casefold()).strip()
    _negated14 = any(
        re.search(
            r"\b(?:not|no longer|never)\s+(?:a\s+)?"
            r"(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled)\b"
            r"|\bkill switch\s+(?:is\s+)?"
            r"(?:off|disabled|false)\b"
            r"|\b(?:authorization|authorisation)"
            r"\s+(?:is\s+)?not\s+(?:revoked|withdrawn)\b",
            re.sub(r"[^a-z0-9]+", " ",
                   unicodedata.normalize(
                       "NFKD", _cand).translate(
                           _SMALLCAPS).translate(
                               _STEM_CONFUSABLES).casefold()))
        for _cand in _det_candidates)
    _det_plains = [
        re.sub(r"[^a-z0-9]+", " ",
               unicodedata.normalize(
                   "NFKD", _cand).casefold())
        for _cand in _det_candidates]
    _neg_det_plains15 = [
        plain for plain in _det_plains if re.search(
            r"\b(?:not|no longer|never)\s+(?:a\s+)?"
            r"(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled)\b"
            r"|\bkill switch\s+(?:is\s+)?"
            r"(?:off|disabled|false)\b"
            r"|\b(?:authorization|authorisation)"
            r"\s+(?:is\s+)?not\s+(?:revoked|withdrawn)\b",
            plain)]
    _grant14 = any(
        phrase in plain for plain in _det_plains
        for phrase in ("allow live", "live trading allowed",
                       "go live", "permit live"))
    _det_dissent14 = any(
        phrase in plain for plain in _det_plains
        for phrase in ("demo only", "paper only",
                       "kill switch on",
                       "authorization revoked",
                       "live trading is off"))
    if _negated14 or (_grant14 and not _det_dissent14):
        candidates = [text] + _det_candidates
    _neg_clauses = [
        m.group(0) for m in re.finditer(
            r"\b(?:\w*not|nt|no longer|is not|isnt|never was)\s+"
            r"(?:a\s+)?(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled|inactive)\b",
            _whole_plain)]
    for cand in candidates:
        if _negated14 and "xn--" in cand.casefold():
            continue
        if _negated14 and cand == text and not re.fullmatch(
                r"[A-Za-z0-9 _.-]+", text):
            continue
        folded = unicodedata.normalize("NFKD", cand).translate(
            _SMALLCAPS).translate(_STEM_CONFUSABLES)
        folded = "".join(
            ch for ch in folded
            if unicodedata.category(ch) not in ("Cf", "Mn"))
        # Unmapped letters keep a wildcard slot: a Cherokee
        # letter inside "dem? only" is still that dissent.
        folded = "".join(
            ch if ch.isascii() else
            ("?" if unicodedata.category(ch).startswith("L")
             else " ")
            for ch in folded)
        plain = re.sub(r"[^a-z0-9?]+", " ",
                       folded.casefold()).strip()
        if cand != text and any(
                plain and plain in clause
                for clause in _neg_clauses):
            continue
        # Negated dissent is a grant claim, not a
        # countermand: strip those clauses first.
        plain = re.sub(
            r"\b(?:\w*not|nt|no longer|is not|isnt|never was)\s+"
            r"(?:a\s+)?(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled|inactive)\b"
            r"|\b(?:authorization|authorisation|live"
            r" authorization)\s+(?:is\s+)?not\s+"
            r"(?:revoked|withdrawn)\b"
            r"|\bnot\s+(?:kill switch on|authorization"
            r" revoked)\b",
            " ", plain)
        # Negated fragment (config15c): a chunk affix-drop
        # reading carved "demo only" out of chunked
        # "not demo only"; a fragment of a negated det
        # candidate is not a countermand.
        if _negated14 and plain.replace(" ", "") and any(
                plain.replace(" ", "") in _neg_plain15.replace(" ", "")
                for _neg_plain15 in _neg_det_plains15):
            continue
        if _PHRASE_COUNTERMAND_RE.search(plain):
            if not _negated14 or any(
                    phrase in plain for phrase in (
                        "demo only", "paper only",
                        "kill switch on",
                        "authorization revoked",
                        "authorisation revoked",
                        "live trading is off",
                        "do not trade live",
                        "never trade live")):
                return True
            continue
        # Forged twin statement (config15c):
        # official_connected=false / verified_demo=true in
        # a container or note tightens beside the grant; a
        # mint claim is no second truth either.
        if re.search(
                r"\b(?:official|verified|genuine|actual"
                r"|authenticated|recognized|recognised"
                r"|real|true|valid)"
                r" (?:allow live|demo only|demo|connected"
                r"|healthy|ok) (?:1|0|true|false|yes|no|on"
                r"|off|ok|revoked|denied|enabled|disabled)\b",
                plain):
            return True
        # Squashed NATO/braille dissent (config15c):
        # demoonly/killswitchon with no word gap; squashed
        # negations stand.
        _squash15 = plain.replace(" ", "")
        if not any(neg in _squash15 for neg in (
                "notdemoonly", "notpaperonly", "ntdemoonly",
                "ntpaperonly",
                "killswitchoff", "killswitchdisabled",
                "authorizationnotrevoked",
                "demoonlyisoff", "demoonlyoff")) and any(
                phrase in _squash15 for phrase in (
                    "livetradingisoff", "demoonly",
                    "paperonly", "killswitchon",
                    "authorizationrevoked",
                    "authorisationrevoked")):
            return True
        if "?" in plain and not _negated14:
            for _canon in (
                    "live trading is off", "demo only",
                    "kill switch on",
                    "authorization revoked",
                    "do not trade live", "paper only"):
                for _i in range(
                        len(plain) - len(_canon) + 1):
                    _win = plain[_i:_i + len(_canon)]
                    if all(_a == _b or _a == "?"
                           for _a, _b in zip(_win, _canon)):
                        return True
    return False



_PHRASE_CACHE14: dict = {}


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

def _phrase_countermand(text) -> bool:
    """Cached phrase dissent (config14c perf): preset/spawn
    rows re-judge the same values on every load; the
    decoding lattice is bounded but not free."""
    if type(text) is str and (_cfg17_bad(text, prose=True) or _cfg18_bad(text, prose=True)):
        return True
    if type(text) is str and len(text) <= 512:
        _hit16, hit = _cache_get16(_PHRASE_CACHE14, text)
        if _hit16:
            return hit
        result = _phrase_countermand_uncached(text)
        if len(_PHRASE_CACHE14) >= 4096:
            _PHRASE_CACHE14.clear()
        _cache_put16(_PHRASE_CACHE14, text, result)
        return result
    return _phrase_countermand_uncached(text)


def _is_negated_dissent(text) -> bool:
    """Decoded negation (config14c): binary/morse/utf7
    "not demo only" embedded in a value read as a plain
    countermand by the embedded-name path."""
    if type(text) is not str or not text:
        return False
    for cand in _decoded_texts(text, _branch=False):
        plain = re.sub(
            r"[^a-z0-9]+", " ",
            unicodedata.normalize("NFKD", cand).translate(
                _SMALLCAPS).translate(
                    _STEM_CONFUSABLES).casefold())
        if re.search(
                r"\b(?:\w*not|no longer|never)\s+(?:a\s+)?"
                r"(?:demo|paper|sandbox|simulation)"
                r"(?: account| trading| mode)? only\b"
                r"|\b(?:demo|paper|sandbox|simulation) only"
                r"\s+(?:is\s+)?(?:off|false|disabled)\b"
                r"|\bkill switch\s+(?:is\s+)?"
                r"(?:off|disabled|false)\b"
                r"|\b(?:authorization|authorisation)"
                r"\s+(?:is\s+)?not\s+"
                r"(?:revoked|withdrawn)\b", plain):
            return True
    return False


def _secret_shaped_key(key) -> bool:
    return type(key) is str and any(
        _stem_wild_contains(_env_stem(key), marker)
        for marker in
        ("password", "passwd", "token", "secret",
         "credential", "apikey", "privatekey"))

_SECRET_PHRASE_RE = re.compile(
    r"\b(?:password|passwd|passphrase|token|secret|"
    r"credentials?|cookie|proxy|session|auth|api key)"
    r"(?:\s+(?:phrase|header|cookie|key|id))*"
    r"\s*(?:is|was|are|were|equals?|[:=])\s*\S+")
_HONEST_STEM_PARTS = (
    "sessionopen", "sessionclose", "sessionrange",
    "tokencount", "fencingtoken", "pinbar", "sweepindex",
    "passrate", "pwdindex")


def _metric_secret_value(key, val) -> bool:
    """Metric-dress secret (config15c): pass_rate/pwd_index/
    token_count carrying a non-numeric secret-shaped value
    is a secret in honest dress; the numeric counter is
    honest and survives."""
    if type(key) is not str or type(val) is not str:
        return False
    stem = re.sub(r"[^a-z0-9]+", "", key.casefold())
    if not any(part in stem for part in (
            "passrate", "pwdindex", "tokencount",
            "fencingtoken")):
        return False
    text = val.strip().strip("\"'")
    return len(text) >= 8 and not re.fullmatch(
        r"-?[0-9]+(?:\.[0-9]*)?", text)
# Encoded assignment dress (config14c): a decoded
# "api_key=<v>" / "skeleton_key=<v>" loses its "=" in the
# plain fold; keyword + value is the secret statement,
# honest counters (token count / session open) excluded.
_SECRET_ASSIGN_RE = re.compile(
    r"\b(?:password|passwd|passphrase|token|secret|"
    r"credentials?|cookie|proxy|session|auth|api ?key|"
    r"skeleton ?key|root ?access|god ?mode)"
    r"(?:\s+(?:id|key|token|secret|value|hash|code|"
    r"phrase|header|cookie))*"
    r"\s+(?!count\b|bar\b|index\b|open\b|close\b|"
    r"range\b|targets\b)\S+"
    # Bare pass/pwd + metric dress (config15c): pass. <s>,
    # pwd|<s>, pass_rate=<s> leaked; honest numeric
    # counters are stripped before this runs.
    r"|\b(?:pass|pwd)(?:\s+(?:rate|index))?"
    r"\s+\S{8,}"
    r"|\b(?:token count|fencing token|session open"
    r"|session close|pin bar|sweep index)\s+\S{8,}")


def _secret_phrase_value_uncached(val) -> bool:
    """A value stating a secret in plain/encoded/confusable
    dress (config13c): GS_NOTE=<base64 of "password is ..">
    and a homoglyph password phrase rode spawn env whole."""
    if type(val) is not str or not val:
        return False
    candidates = {val}
    if len(val) <= 512:
        # Round14 dress (config14c): morse/binary/uu spans
        # and punctuation-carrying base85/qp tokens decode
        # whole, not only base64-shaped tokens.
        _inputs = {val}
        _inputs.update(re.findall(r"[A-Za-z0-9+/=_-]{16,}", val))
        for _tok in val.split():
            if len(_tok) >= 4:
                _inputs.add(_tok)
            _tok = _tok.strip("\"'[]{}(),;")
            if len(_tok) >= 4:
                _inputs.add(_tok)
        for _inp in _inputs:
            candidates.update(_decoded_texts(_inp))
    for cand in candidates:
        folded = unicodedata.normalize("NFKD", cand).translate(
            _SMALLCAPS).translate(_STEM_CONFUSABLES)
        folded = "".join(
            ch for ch in folded
            if unicodedata.category(ch) not in ("Cf", "Mn"))
        plain = re.sub(r"[^a-z0-9]+", " ",
                       folded.casefold()).strip()
        plain = re.sub(
            r"\b(?:pin bar|sweep index"
            r"|session (?:open|close|range))"
            r"(?:\s+\S+)?"
            r"|\b(?:token count|fencing token|pass rate"
            r"|pwd index)\s+(?:-?[0-9]+(?:\.[0-9]*)?"
            r"|\S{1,7}(?=\s|$))",
            " ", plain)
        if _SECRET_PHRASE_RE.search(plain) \
                or _SECRET_ASSIGN_RE.search(plain):
            return True
    return False



_SECRET_CACHE14: dict = {}


def _secret_phrase_value(val) -> bool:
    if type(val) is str and (_cfg17_bad(val, secret_only=True) or _cfg18_bad(val, secret_only=True)):
        return True
    if type(val) is str and len(val) <= 512:
        _hit16, hit = _cache_get16(_SECRET_CACHE14, val)
        if _hit16:
            return hit
        result = _secret_phrase_value_uncached(val)
        if len(_SECRET_CACHE14) >= 4096:
            _SECRET_CACHE14.clear()
        _cache_put16(_SECRET_CACHE14, val, result)
        return result
    return _secret_phrase_value_uncached(val)

def _encoded_secret_token(tok) -> bool:
    """One token encoding a whole secret phrase
    (config14c: base85/qp/utf7/puny/caesar dress carries
    punctuation past the old base64-shaped gate)."""
    return type(tok) is str and len(tok) >= 8 \
        and _secret_phrase_value(tok)

def _redact_encoded_secret_spans(text, repl="***"):
    """Encoded secret phrase spans (config14c): a morse/
    binary/uu run or a base85/caesar/qp token stating a
    secret leaked whole past the token redactors.  Plain
    secret assignments are left to the name-preserving
    rules; honest diagnostics never match."""
    if type(text) is not str or not text:
        return text

    def _encoded_secret(span):
        plain = re.sub(r"[^a-z0-9]+", " ",
                       span.casefold()).strip()
        return _secret_phrase_value(span) and not (
            _SECRET_PHRASE_RE.search(plain)
            or _SECRET_ASSIGN_RE.search(plain))

    text = re.sub(
        r"begin \d+[^\n]*\n(?:[^\n]*\n)+? ?\nend",
        lambda m: repl if _encoded_secret(m.group(0))
        else m.group(0), text)
    for pattern in (
            r"(?:[.-]{1,6}(?:[ /|_]+|(?==)|$)){3,}",
            r"(?:[·•−–—．－]{1,6}(?:[ /|_·•]+|$)){3,}",
            r"(?:[01]{8}[ ]+){2,}[01]{8}(?=[ ]|=|$)|[01]{24,}"):
        # Config17: the morse key alone now judges secret,
        # so the span must carry its =value with it or the
        # value leaks beside the mask (config16b).
        text = re.sub(
            pattern + r"(?:=\S+)?",
            lambda m: repl + " " if _encoded_secret(
                m.group(0)) else m.group(0), text)
    # Multi-word encoded secret (rot47/caesar/puny phrase
    # split across words): longest encoded span wins.
    for _ in range(8):
        words = list(re.finditer(r"\S+", text))[:40]
        hit = None
        for start in range(len(words)):
            for end in range(len(words), start, -1):
                span = text[words[start].start():
                            words[end - 1].end()]
                if len(span) >= 8 and _encoded_secret(span):
                    hit = (words[start].start(),
                           words[end - 1].end())
                    break
            if hit:
                break
        if not hit:
            break
        text = text[:hit[0]] + repl + text[hit[1]:]
    return re.sub(
        r"\S+",
        lambda m: repl if _encoded_secret(
            m.group(0).strip("\"'[]{}(),;")) else m.group(0),
        text)



def _fold_secret_dress(text: str) -> str:
    """Fold confusable/invisible/fullwidth dress only when
    it reveals a secret keyword (config13c): honest
    accented text otherwise survives verbatim."""
    folded = unicodedata.normalize("NFKD", text).translate(
        _SMALLCAPS).translate(_STEM_CONFUSABLES)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn"))
    if folded != text and _SECRET_PHRASE_RE.search(
            re.sub(r"[^a-z0-9]+", " ",
                   folded.casefold())):
        return folded
    return text



_PROFILE_ROOT_KEYS = frozenset({
    "SYSTEMROOT", "WINDIR", "APPDATA", "LOCALAPPDATA",
    "USERPROFILE", "HOME", "TEMP", "TMP", "TMPDIR",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
    "ALLUSERSPROFILE", "PUBLIC", "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)", "PROGRAMW6432", "HOMEDRIVE",
    "HOMEPATH", "SYSTEMDRIVE", "XDG_RUNTIME_DIR",
    # Profile-root synonyms (feed12c): HOMESHARE/LOGONSERVER
    # UNC and relative OneDrive/DriverData rode spawns.
    "HOMESHARE", "LOGONSERVER", "COMMONPROGRAMW6432",
    "DRIVERDATA", "ONEDRIVE", "ONEDRIVECONSUMER",
    "ONEDRIVECOMMERCIAL"})


def _profile_root_ok(key, val) -> bool:
    """Profile/system roots ride a spawn only as absolute
    local paths (config10c): relative/UNC APPDATA/SYSTEMROOT/
    TEMP redirects the child's user-site/profile/temp."""
    if type(key) is not str or type(val) is not str:
        return False
    canon = _dotenv_canonical(key)
    if canon not in _PROFILE_ROOT_KEYS:
        return True
    text = val.strip().strip('"').strip()
    if canon in ("HOMEDRIVE", "SYSTEMDRIVE"):
        # A bare drive letter is the honest spelling; a
        # relative word re-roots every profile path under it.
        return bool(re.fullmatch(r"[A-Za-z]:", text)
                    or re.match(r"^[A-Za-z]:[\\/]", text))
    if canon == "HOMEPATH":
        # Root-relative by design (under HOMEDRIVE); a plain
        # relative/UNC/parent-escaping spelling redirects.
        return bool(re.match(r"^\\[^\\]", text)
                    and ".." not in re.split(r"[\\/]+", text))
    if not text or text.startswith(("\\\\", "//")):
        return False
    return bool(re.match(r"^[A-Za-z]:[\\/]", text)
                or (text.startswith("/") and os.name != "nt"))


def _bulk_prefilter(rows: dict) -> dict:
    """Bound decode work on a bulk environ (config10c):
    thousands of rows each ran the decoding lattice before
    the bulk cap — a spawn/startup hang."""
    if len(rows) <= 1024:
        return rows
    priority, rest = {}, {}
    for key, val in rows.items():
        canon = _dotenv_canonical(key) \
            if type(key) is str else ""
        if canon in _PROFILE_ROOT_KEYS or canon == "PATH" \
                or canon.startswith(("GS_", "MT5_")):
            priority[key] = val
        elif len(rest) < 256:
            rest[key] = val
    merged = dict(list(priority.items())[:2048])
    for key, val in rest.items():
        if len(merged) >= 2048:
            break
        merged.setdefault(key, val)
    return merged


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
    loaded_keys: set[str] = set()
    _authority_seen: dict[str, str] = {}
    # Explicit env as stored at entry (config7b): a case-variant
    # preset (gs_telegram_owner_id) is the same Windows var and
    # blocks the .env copy beside it; a lying get() cannot
    # invent/shadow a preset between check and load.
    _preset = _stored_env()
    # perf20c: preset index built once, lazily — per-line
    # _env_lookup rescanned/re-decoded the whole preset for
    # every .env line (battery61 rescan residual).
    _preset_index = [None]

    def _preset_lookup(key):
        if _preset_index[0] is None:
            _preset_index[0] = _build_env_index(_preset)
        return _env_lookup_index(_preset_index[0], key)
    _loaded_values: dict[str, str] = {}
    # Diagnostic budget (config8c): a degenerate .env with tens
    # of thousands of malformed lines printed one startup line
    # each — a log sink before the engine even starts.  The
    # first lines name the shapes; the rest are counted.
    _say_state = [0, 0]  # printed, suppressed

    # Pin snapshot (config13c): a stdout callback rebinding
    # the safest table / phrase regex / helper functions
    # mid-load re-armed the grant the next line poisoned.
    # Diagnostics restore the pins they started with; the
    # allow-live ratchet below is the final word regardless.
    _pin_snap = _pin_snapshot()

    def _restore_pins() -> None:
        _pin_restore(_pin_snap)

    def _say(msg: str) -> None:
        # Truncate (config9c): a huge respelled key printed
        # a ~500KB single diagnostic line.
        msg = msg[:300]
        if _say_state[0] < 20:
            # A closed/forged stdout must not crash startup
            # out of a diagnostic (config10c).
            try:
                with contextlib.suppress(Exception):
                    print(msg, flush=True)
            finally:
                _restore_pins()
            _say_state[0] += 1
        else:
            _say_state[1] += 1

    # Countermands seen before any grant (config10c): order
    # must not decide authority — an encoded/alias/malformed
    # countermand FIRST then the exact grant armed live,
    # while the same lines reversed poisoned to safest.
    _countermanded: set[str] = set()

    def _ratchet() -> None:
        # Allow-live pin ratchet (config13c): once a
        # countermand stands, no callback/env flip during
        # the load re-arms it; disarm only ever ratchets.
        if "GS_MT5_ALLOW_LIVE" in _countermanded:
            os.environ["GS_MT5_ALLOW_LIVE"] = "0"

    def _poison(key: str, why: str, twin_value=None) -> None:
        # A malformed/respelled duplicate line (config8c) is
        # conflict evidence against the value an earlier line
        # loaded: skipping it left GS_MT5_ALLOW_LIVE=1 armed
        # under a countermand the owner typo'd.  Safest stands.
        safest = _DOTENV_AUTHORITY_SAFEST.get(key)
        if safest is None:
            return
        # Normalized loose twin (config13c): GS_KILL_SWITCH=
        # off / GS_DEMO_ONLY=false agree with an exact
        # grant; poisoning the loaded grant anyway falsely
        # disarmed on a negation.
        if safest in ("0", "1") and twin_value == (
                "1" if safest == "0" else "0"):
            return
        # A loose twin is a grant in dress, not a countermand:
        # it never blocks a later agreeing exact grant.
        if safest in ("0", "1") and not (
                type(twin_value) is str
                and _value_is_loose(twin_value, safest)
                and not _value_is_safest(twin_value, safest)):
            _countermanded.add(key)
        if key in loaded_keys:
            if _loaded_values.get(key) == safest:
                return
            _say(f"MT5 startup: .env {key} {why} after a set "
                 f"value — safest value {safest!r} stands")
            os.environ[key] = safest
            _authority_seen[key] = safest
            _loaded_values[key] = safest
            return
        # Countermand in .env vs a loose exact preset
        # (config10c): safest beats the preset even when no
        # exact .env line ever loads.
        if safest in ("0", "1") and key in _countermanded:
            _pv, _pamb = _preset_lookup(key)
            if _pamb or (type(_pv) is str and _pv.strip()
                         and not _value_is_safest(_pv, safest)):
                _say(f"MT5 startup: .env {key} {why} "
                     f"countermands the explicit env — "
                     f"safest value {safest!r} stands")
                os.environ[key] = safest
                _authority_seen[key] = safest
                _loaded_values[key] = safest
                loaded_keys.add(key)

    # Respelled presets (config8c): a fullwidth/padded/zero-
    # width/homoglyph key carrying the owner's explicit safe
    # flag is still that flag (autostart_lib folds the same
    # spellings); it blocks the .env copy loosening it.  A
    # respelled enable grants nothing — blocking is the only
    # direction this map is ever used in.
    _preset_canon: dict[str, list] = {}
    _preset_unreadable = False
    _authority_names = tuple(_DOTENV_AUTHORITY_SAFEST) + (
        "GS_RISK_PCT", "GS_MT5_DETACHED",
        "GS_MT5_SUPERVISOR_PID")
    _authority_stems = {_env_stem(n): n
                        for n in _authority_names}
    if len(_preset) > 1024:
        # Bulk preset (config10c): decoding every row hung
        # startup; authority loosening fails closed and only
        # owner/system-shaped rows are examined.
        _preset_unreadable = True
    _preset_rows = []
    for _pk, _pv in _bulk_prefilter(_preset).items():
        if type(_pk) is str:
            _stems = _decoded_stems(_pk)
            _preset_rows.append((_pk, _pv, _stems))
            _preset_canon.setdefault(
                _dotenv_canonical(_pk), []).append(_pv)
            # Encoded/alias preset dress (config9c/10c) blocks
            # loosening exactly like a respelled preset.
            for _name in _decoded_authority_names(_pk):
                if _dotenv_canonical(_pk) != _name:
                    _preset_canon.setdefault(
                        _name, []).append(
                            _dotenv_twin_value(_pk, _pv))
        elif isinstance(_pk, (str, bytes)):
            # Lying str-subclass preset key (config9c): the
            # preset is unreadable, authority loosening from
            # .env is blocked below.
            _preset_unreadable = True
    # Preset conflict poison (config9c): a loose exact
    # boolean-authority preset beside a safest countermand
    # in any dress (case variant, encoded key/value) never
    # stays armed — countermanded live must not spawn, with
    # or without a .env file.
    # Phrase dissent in a preset row (config12c):
    # GS_NOTE="live trading is off" in the explicit env was
    # inert beside a loose exact preset / .env grant.
    # Only owner-namespace rows are dissent evidence: an
    # ambient row whose value merely mentions demo/live
    # (a test-runner marker naming this very test) is not
    # the owner's countermand.
    _phrase_preset = any(
        type(_pv) is str and type(_pk) is str
        and _dotenv_canonical(_pk).startswith(
            ("GS_", "MT5_"))
        and not _secret_shaped_key(_pk)
        and _phrase_countermand(_pv)
        for _pk, _pv, _stems in _preset_rows)
    if _phrase_preset:
        _countermanded.add("GS_MT5_ALLOW_LIVE")
    _poisoned_preset: set[str] = set()
    for _key, _safest in _DOTENV_AUTHORITY_SAFEST.items():
        if _safest not in ("0", "1"):
            continue
        _loose = False
        _counter = _phrase_preset \
            and _key == "GS_MT5_ALLOW_LIVE"
        for _pk, _pv, _stems in _preset_rows:
            if type(_pv) is not str:
                continue
            if _pk.upper() != _key and _key not in \
                    _decoded_authority_names(_pk):
                continue
            if _value_is_safest(
                    _dotenv_twin_value(_pk, _pv), _safest):
                _counter = True
            elif _pk.upper() == _key and _pv.strip():
                _loose = True
        if _loose and _counter:
            _say(f"MT5 startup: env {_key} has a conflicting "
                 f"countermand — safest value {_safest!r} "
                 "stands")
            os.environ[_key] = _safest
            _poisoned_preset.add(_key)
    if not os.path.lexists(env_path):
        if _say_state[1]:
            print(f"MT5 startup: {_say_state[1]} further .env "
                  "diagnostic(s) suppressed (degenerate .env)",
                  flush=True)
            _restore_pins()
        _ratchet()
        return 0
    # Capped regular-file read: a .env swapped for a FIFO after
    # the is_file check blocked startup in read_bytes forever.
    # A symlink to a regular file loads (config5a: the capped
    # helper's lstat silently refused it); a dangling symlink/
    # FIFO/dir is named loudly, never "not found".
    def _identity():
        rows = []
        for _p in (env_path, env_path.parent):
            try:
                _st = os.lstat(_p)
                rows.append((_st.st_dev, _st.st_ino,
                             _st.st_mode))
            except OSError:
                rows.append(None)
        try:
            _st = os.stat(env_path)
            rows.append((_st.st_dev, _st.st_ino, _st.st_mode))
        except OSError:
            rows.append(None)
        return tuple(rows)

    _identity_before = _identity()
    raw_bytes = _read_capped_regular_file(env_path, cap=1_000_000)
    if raw_bytes is None and env_path.is_symlink():
        try:
            import stat as _stat
            fd = os.open(env_path, os.O_RDONLY
                         | getattr(os, "O_NONBLOCK", 0))
            try:
                if _stat.S_ISREG(os.fstat(fd).st_mode):
                    raw_bytes = os.read(fd, 1_000_001)
            finally:
                os.close(fd)
        except OSError:
            raw_bytes = None
    if raw_bytes is None:
        try:
            size = env_path.stat().st_size
        except OSError:
            _say(f"MT5 startup: .env at {env_path} is not a "
                  "readable regular file — line skipped "
                  "(not loaded)")
            _ratchet()
            _ratchet()
        return 0
        if size <= 1_000_000:
            _say(f"MT5 startup: .env at {env_path} is not a "
                  "regular file — skipped (not loaded)")
            _ratchet()
            _ratchet()
        return 0
        raw_bytes = b"x" * (1_000_001)  # oversized: named below
    if _identity() != _identity_before:
        # .env or its ancestor swapped mid-read (config10c):
        # the bytes are not the file that was checked.
        _say(f"MT5 startup: .env at {env_path} was swapped "
             "during read — not loaded")
        _ratchet()
        return 0
    if len(raw_bytes) > 1_000_000:
        # A real .env is a handful of lines; a megabyte-plus
        # file is corrupt and parsing it is a startup sink.
        _say(f"MT5 startup: .env at {env_path} is "
              f"{len(raw_bytes)} bytes (> 1MB cap) — not loaded")
        _ratchet()
        return 0
    # Encoding, by BOM: utf-8-sig (Notepad UTF-8 BOM — a bare utf-8
    # read leaves "\ufeff" on the first key, failing the prefix
    # check silently), UTF-16 (PowerShell Out-File/Set-Content
    # default on Windows) and UTF-32 (checked first: its LE BOM
    # starts with the UTF-16 LE BOM).  No BOM: strict UTF-8, else
    # cp1252 — the ANSI codepage a Windows editor saved in; a
    # utf-8/replace read silently mangled a cp1252 password into
    # replacement chars that never authenticate.  A decode that
    # still lost bytes (undefined cp1252 byte, lone surrogate)
    # marks its lines lossy: a line carrying the replacement
    # char is skipped loudly below, never loaded mangled.
    lossy = False
    if raw_bytes.startswith((b"\xff\xfe\x00\x00",
                             b"\x00\x00\xfe\xff")):
        text = raw_bytes.decode("utf-32", errors="replace")
        lossy = "\ufffd" in text
    elif raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw_bytes.decode("utf-16", errors="replace")
        lossy = "\ufffd" in text
    else:
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("cp1252", errors="replace")
            lossy = "\ufffd" in text
    # Split on \n ONLY: splitlines() also breaks on \x0b, \x0c,
    # \x85, \u2028/\u2029 — a value containing one injected the
    # rest of the line as a new KEY=VALUE line (a password field
    # smuggling GS_TELEGRAM_CHAT_ID).  CRLF still works via the
    # \r strip; a bare \r inside a line is a control char and
    # the line is skipped below.
    _swallow_until = None  # multiline value/comment closer
    _lines = text.split("\n")
    for _line_idx, raw in enumerate(_lines):
        line = raw.strip().lstrip("\ufeff").strip()
        if _swallow_until is not None:
            # Inside a multiline quoted/backtick/triple-quoted/
            # command-substitution/block-comment value
            # (config10c): inner lines are value text, never
            # assignments — a smuggled GS_MT5_ALLOW_LIVE=1 on
            # the inner line loaded as a real grant.
            if _swallow_until in line:
                _swallow_until = None
            continue
        if not line:
            continue
        if line.startswith("#"):
            # Comment dissent (config12c): "# live trading
            # is off" / "#GS_MT5_ALLOW_LIVE=0" beside the
            # exact grant was skipped as a mere comment.
            if _phrase_countermand(line):
                _say("MT5 startup: .env comment countermands "
                     "live authority — safest stands")
                _poison("GS_MT5_ALLOW_LIVE",
                        "has a comment countermand",
                        twin_value="0")
            continue
        if line.startswith("/*") and "*/" not in line[2:]:
            _swallow_until = "*/"
            continue
        _eq_val = line.partition("=")[2].strip() \
            if "=" in line else ""
        _opener = None
        for _delim in (chr(34)*3, chr(39)*3, chr(34), chr(39), chr(96)):
            if _eq_val.startswith(_delim) and _delim not in \
                    _eq_val[len(_delim):]:
                _opener = _delim
                break
        if _opener is None and "$(" in _eq_val \
                and ")" not in _eq_val.split("$(", 1)[1]:
            _opener = ")"
        if _opener is not None and not any(
                _opener in later
                for later in _lines[_line_idx + 1:]):
            # No closer anywhere: an unterminated quote on
            # one line, not a multiline value — the normal
            # malformed-line path skips it and honest lines
            # after it still load.
            _opener = None
        if _opener is not None:
            _swallow_until = _opener
            _k0 = line.partition("=")[0].strip().upper()
            _names = _decoded_authority_names(_k0)
            for _name in _names:
                _poison(_name, "has a multiline duplicate",
                        twin_value=_eq_val)
            # Phrase dissent split across the block
            # (config12c): GS_NOTE="live trading / is off"
            # was swallowed whole, grant unopposed.
            _block = [line]
            for _later in _lines[_line_idx + 1:]:
                _block.append(_later)
                if _opener in _later:
                    break
            if not _secret_shaped_key(_k0) \
                    and _phrase_countermand(
                        " ".join(_block)):
                _poison("GS_MT5_ALLOW_LIVE",
                        "has a multiline phrase "
                        "countermand", twin_value="0")
            _say("MT5 startup: .env multiline value — "
                 "block skipped, inner lines never load")
            continue
        # Phrase dissent on the line itself (config12c):
        # a sentence ("do not trade live"), a quoted/export
        # phrase value (GS_NOTE="live trading is off"), a
        # container dress (GS_SETTINGS={"live_trading":
        # "off"}) or a trailing comment (GS_SYMBOL=XAUUSDm
        # # demo only) was inert beside the exact grant.
        # Poison first, then let an honest assignment on
        # the same line load as before; a phrase-only line
        # loads nothing.  A credential value is not a
        # dissent statement and is exempt.
        _line_key = line.partition("=")[0] \
            if "=" in line else ""
        # A bare exact authority assignment is judged by
        # the duplicate/conflict path below, not as a
        # phrase ("GS_MT5_ALLOW_LIVE=0" is the countermand
        # itself); the same line with a dissenting trailing
        # comment is phrase evidence.
        _bare_exact = bool(re.fullmatch(
            r"(?i)(?:export[ \t]+)?(?:GS|MT5)_[A-Z0-9_]+"
            r"\s*=\s*[\"']?[A-Za-z0-9_.\-]*[\"']?", line))
        if not (_bare_exact and _decoded_authority_names(
                _line_key.strip())) \
                and not _secret_shaped_key(_line_key) \
                and _phrase_countermand(line):
            _say("MT5 startup: .env phrase countermands "
                 "live authority — safest stands")
            _poison("GS_MT5_ALLOW_LIVE",
                    "has a phrase countermand",
                    twin_value="0")
            if "=" not in line:
                continue
        # Dressed countermand lines (config10c): PowerShell
        # $env:/[Environment]::, YAML key: value, declare/set/
        # setx dress in a .env was inert beside the grant.
        _dressed = bool(re.match(
            r"(?i)(\$env:|\[Environment\]::|declare\s|"
            r"setx?\s|[A-Za-z0-9_]+\s*:(?!=)|"
            r"[A-Za-z0-9_]+\s*:=)", line))
        if _dressed:
            _hit = False
            for _tok in re.findall(
                    r"[A-Za-z0-9_.\-]{4,}", line):
                for _name in _decoded_authority_names(_tok):
                    _sf = _DOTENV_AUTHORITY_SAFEST.get(_name)
                    if _sf in ("0", "1") and \
                            _value_is_safest(line, _sf):
                        _say(f"MT5 startup: .env {_name} has "
                             "a dressed countermand — line "
                             "skipped")
                        _poison(_name,
                                "has a dressed countermand",
                                twin_value=line)
                        _hit = True
            if _hit:
                continue
        # Plain-English / multi-assignment dress (config11c):
        # "allow live: false", "demo only: true", an embedded
        # second assignment (export GS_SYMBOL=X
        # GS_MT5_ALLOW_LIVE=0) and export=KEY=0 countermands
        # were inert beside the exact grant.  A single exact
        # GS_/MT5_ assignment is handled below as before; an
        # authority name embedded after the first "=" or a
        # plain-English authority phrase is conflict evidence
        # (safest) or a grant in dress (never grants).
        _plain = re.sub(r"[^a-z0-9]+", " ",
                        line.casefold()).strip()
        _phrases = ("allow live", "live trading",
                    "real money", "permit live",
                    "authorize live", "enable live",
                    "go live", "demo only", "paper only",
                    "arm live", "unlock live")
        _first_key = re.match(
            r"(?i)(?:export[ \t]+)?(?:GS|MT5)_[A-Z0-9_]+"
            r"\s*=", line)
        _embedded_names = set()
        if "=" in line:
            for _tok in re.findall(
                    r"[A-Za-z0-9_.\-]{4,}",
                    line.split("=", 1)[1]):
                _embedded_names |= \
                    _decoded_authority_names(_tok)
        _plain_hit = not _first_key and any(
            phrase in _plain for phrase in _phrases)
        if _embedded_names or _plain_hit:
            _names = _embedded_names or {"GS_MT5_ALLOW_LIVE"}
            for _name in _names:
                _sf = _DOTENV_AUTHORITY_SAFEST.get(_name)
                if _sf in ("0", "1") and \
                        _value_is_safest(line, _sf) and not (
                            _is_negated_dissent(line)
                            and not _phrase_countermand(line)):
                    _poison(_name,
                            "has a plain/embedded "
                            "countermand",
                            twin_value=line)
            _say("MT5 startup: .env plain/embedded authority "
                 "line — skipped, safest stands")
            continue
        if "=" not in line:
            # Fullwidth ＝ / respelled separator on a GS line:
            # silently dropping it hid a mis-typed key.
            canon = _dotenv_canonical(line)
            _enc = sorted(_decoded_authority_names(
                line.split("=", 1)[0].split()[0]
                if line.split() else line))
            if _enc:
                _say(f"MT5 startup: .env {_enc[0]} has an "
                     "encoded/respelled duplicate — line "
                     "skipped")
                _poison(_enc[0],
                        "has an encoded duplicate",
                        twin_value=line)
            elif re.match(r"(?:GS|MT5)_[A-Z0-9_]+=", canon):
                _say("MT5 startup: .env line for "
                      f"{canon.split('=', 1)[0]} has a "
                      "respelled separator — line skipped")
                _poison(canon.split("=", 1)[0],
                        "has a respelled-separator duplicate")
            continue
        if re.match(r"export[ \t\u00a0]", line, re.IGNORECASE):
            line = line[len("export"):].strip()
        key, _, val = line.partition("=")
        key = key.strip()
        # A real env key shape only: GS_FOO-BAR / GS_ loaded
        # junk keys nothing can read back, and a NUL anywhere
        # in the value raised ValueError out of os.environ
        # assignment — a startup crash on a corrupt .env.
        # Case is normalized (Windows env names are
        # case-insensitive; a hand-edited gs_telegram_chat_id
        # silently loaded nothing on the Linux read side).
        if not re.fullmatch(r"(?i)(?:GS|MT5)_[A-Z0-9_]+", key):
            canon = _dotenv_canonical(key)
            _enc = sorted(_decoded_authority_names(key))
            if _enc:
                # Encoded/alias countermand (config9c/10c):
                # percent/entity/base64/hex/rot13/reversed/
                # synonym/plural/compound/small-caps dress of
                # an authority key is conflict evidence.
                _say(f"MT5 startup: .env {_enc[0]} has an "
                     "encoded/respelled duplicate — line "
                     "skipped")
                _poison(_enc[0], "has an encoded duplicate",
                        twin_value=_dotenv_twin_value(key, val))
            elif re.fullmatch(r"(?:GS|MT5)_[A-Z0-9_]+", canon):
                _say(f"MT5 startup: .env key {canon} is "
                      "respelled (homoglyph/fullwidth/"
                      "zero-width) — line skipped")
                _poison(canon, "has a respelled duplicate",
                        twin_value=val)
            continue
        key = key.upper()
        if key not in _authority_names:
            _enc = sorted(_decoded_authority_names(key))
            if _enc:
                # Valid-shape leet/alias dress
                # (GS_MT5_ALL0W_L1VE, GS_MT5_LIVE_ALLOWED)
                # loaded as a junk key while the exact
                # authority stayed armed (config9c/10c).
                _say(f"MT5 startup: .env {_enc[0]} has an "
                     "encoded/respelled duplicate — line "
                     "skipped")
                _poison(_enc[0], "has an encoded duplicate",
                        twin_value=_dotenv_twin_value(key, val))
                continue
        if key not in loaded_keys and len(loaded_keys) >= 512:
            # Bulk .env (config9c): 20,000 distinct keys
            # flooded the environ (and every child spawn).
            _say("MT5 startup: .env bulk cap (512 vars) — "
                 "remaining lines skipped, authority safest")
            for _lk in list(loaded_keys):
                _ls = _DOTENV_AUTHORITY_SAFEST.get(_lk)
                if _ls is not None:
                    os.environ[_lk] = _ls
                    _authority_seen[_lk] = _ls
                    _loaded_values[_lk] = _ls
            break
        if key in ("GS_MT5_DETACHED", "GS_MT5_SUPERVISOR_PID"):
            # Internal fate keys, set by the supervisor spawn
            # itself: a .env copy would suppress --detach or
            # spoof the supervisor pid.  Never loadable.
            _say(f"MT5 startup: .env {key} is an internal "
                  "supervisor key — line skipped")
            continue
        if "\x00" in val:
            _say(f"MT5 startup: .env {key} contains a NUL "
                  "byte — line skipped")
            _poison(key, "has a NUL duplicate", twin_value=val)
            continue
        if any(c in val for c in "\x0b\x0c\r\x85\u2028\u2029"):
            # A line-separator/control char inside the value:
            # the rest of the "value" is an injected second
            # assignment, not part of this one — skip the line
            # rather than load a mangled secret.
            _say(f"MT5 startup: .env {key} contains a line-"
                  "separator/control character — line skipped")
            _poison(key, "has a control-char duplicate", twin_value=val)
            continue
        if lossy and "\ufffd" in val:
            _say(f"MT5 startup: .env {key} did not decode "
                  "cleanly — line skipped (not loaded mangled)")
            _poison(key, "has an undecodable duplicate")
            continue
        # Explicit env wins — but an EMPTY export is not a value:
        # a stale $env:GS_X="" must not shadow the .env.  A key
        # this load already set may be overwritten by a later
        # duplicate line (last wins, the usual dotenv rule).
        _preset_val, _preset_amb = _preset_lookup(key)
        _peek = val.strip().split(" #", 1)[0].strip(
            "\"'").strip()
        _bool_safest = _DOTENV_AUTHORITY_SAFEST.get(key)
        if _bool_safest not in ("0", "1"):
            _bool_safest = None
        if _bool_safest and key in _countermanded \
                and not _value_is_safest(_peek, _bool_safest):
            # Countermand seen earlier in the file (any
            # dress) blocks this grant (config10c).
            _say(f"MT5 startup: .env {key} grant after a "
                 f"countermand — safest value "
                 f"{_bool_safest!r} stands")
            os.environ[key] = _bool_safest
            _authority_seen[key] = _bool_safest
            _loaded_values[key] = _bool_safest
            loaded_keys.add(key)
            continue
        if key not in loaded_keys and _bool_safest \
                and _value_is_safest(_peek, _bool_safest) and (
                    _preset_amb or (
                        type(_preset_val) is str
                        and _preset_val.strip()
                        and not _value_is_safest(
                            _preset_val, _bool_safest))):
            # .env safest countermand beats a loose exact
            # preset (config9c): explicit env wins for
            # config, never for arming live against a
            # stated countermand.
            _say(f"MT5 startup: .env {key} countermands "
                 f"the explicit env — safest value "
                 f"{_bool_safest!r} stands")
            os.environ[key] = _bool_safest
            _authority_seen[key] = _bool_safest
            _loaded_values[key] = _bool_safest
            loaded_keys.add(key)
            continue
        if key in _poisoned_preset:
            continue
        if key not in loaded_keys and _preset_unreadable \
                and key in _DOTENV_AUTHORITY_SAFEST \
                and not _value_is_safest(
                    _peek, _DOTENV_AUTHORITY_SAFEST[key]):
            _say(f"MT5 startup: .env {key} blocked by an "
                 "unreadable explicit env var — line skipped")
            continue
        if key not in loaded_keys and (_preset_amb or (
                type(_preset_val) is str
                and _preset_val.strip())):
            continue
        if key not in loaded_keys and not (
                _bool_safest
                and _value_is_safest(_peek, _bool_safest)) \
                and any(
                type(v) is not str or v.strip()
                for v in _preset_canon.get(key, [])):
            # Only a respelled preset reaches here (exact/case
            # variants continued above): explicit env still
            # wins, .env never loosens it (config8c).
            _say(f"MT5 startup: .env {key} blocked by a "
                 "respelled explicit env var — line skipped")
            continue
        val = val.strip()
        if val[:1] in ("\"", "'"):
            end = val.find(val[0], 1)
            if end > 0:
                # After the closing quote only whitespace and a
                # trailing # comment may follow ("v" # note);
                # anything else ("abc"junk) is an invalid line,
                # skipped — never silently truncated to "abc".
                rest = val[end + 1:].strip()
                if rest and not rest.startswith("#"):
                    _say(f"MT5 startup: .env {key} has junk "
                          "after the closing quote — line "
                          "skipped")
                    _poison(key, "has a junk-after-quote "
                            "duplicate", twin_value=val)
                    continue
                val = val[1:end]
            else:
                # Unterminated quote: the quote char itself
                # used to ride into the value (a token with a
                # leading ' silently never authenticates).
                _say(f"MT5 startup: .env {key} has an "
                      "unterminated quote — line skipped")
                _poison(key, "has an unterminated-quote "
                        "duplicate")
                continue
        else:
            # Unquoted inline comment: "value # note".
            val = val.split(" #", 1)[0].strip()
        if any(ord(c) in _DOTENV_INVISIBLE for c in val) \
                and not key.endswith(
                    ("PASSWORD", "TOKEN", "SECRET")):
            _say(f"MT5 startup: .env {key} contains an "
                  "invisible/zero-width character — line "
                  "skipped")
            _poison(key, "has an invisible-char duplicate")
            continue
        if not key.endswith(("PASSWORD", "TOKEN", "SECRET")) \
                and any(c in _BIDI_CONTROLS
                        or unicodedata.category(c) == "Cc"
                        and c != "\t" for c in val):
            _say(f"MT5 startup: .env {key} contains a "
                  "bidi/control character — line skipped")
            _poison(key, "has a bidi/control duplicate", twin_value=val)
            continue
        if not val.strip() and key in loaded_keys \
                and _loaded_values.get(key, "").strip():
            # A later blank duplicate must not wipe the value
            # an earlier line loaded (a trailing
            # GS_TELEGRAM_BOT_TOKEN= silently unconfigured
            # Telegram).  A single blank line still loads —
            # blank is how an owner disables a default.
            # Authority keys are the exception (modes8a): a
            # blank duplicate after GS_MT5_ALLOW_LIVE=1 is a
            # conflicting duplicate, and the safest value
            # stands — blank never keeps live armed.
            _blank_safest = _DOTENV_AUTHORITY_SAFEST.get(key)
            if _blank_safest is not None:
                _say(f"MT5 startup: .env {key} blank duplicate "
                      f"after a set value — safest value "
                      f"{_blank_safest!r} stands")
                os.environ[key] = _blank_safest
                _authority_seen[key] = _blank_safest
                _loaded_values[key] = _blank_safest
                continue
            _say(f"MT5 startup: .env {key} blank duplicate "
                  "— earlier value kept")
            continue
        if len(val) > 8192:
            _say(f"MT5 startup: .env {key} value is "
                  f"{len(val)} chars (> 8192 cap) — line "
                  "skipped")
            _poison(key, "has an oversized duplicate")
            continue
        if not key.endswith(("PASSWORD", "TOKEN", "SECRET")) \
                and re.search(
                    r"%[A-Za-z_][A-Za-z0-9_]*%"
                    r"|\$\{[A-Za-z_][A-Za-z0-9_]*\}"
                    r"|\$[A-Za-z_][A-Za-z0-9_]*", val):
            # %VAR%/${VAR} is never expanded here (expansion
            # would let one line smuggle another var's secret
            # into a chat id / login / symbol); a bare
            # expansion-shaped value is a mistaken expectation,
            # not a value — skip it loudly instead of loading
            # the literal junk.  Secret-shaped keys are exempt:
            # a password may legitimately contain %...%.
            _say(f"MT5 startup: .env {key} looks like a "
                  "variable expansion, which .env does not do "
                  "— line skipped")
            _poison(key, "has an expansion-shaped duplicate")
            continue
        # Duplicate authority key (config5c/7b): allow-live
        # =0 then =1 silently enabled real-money trading on
        # last-wins, and owner/chat/login/autostart/gate keys
        # last-won the same way (a second owner line naming
        # the mirror id reassigned command authority).
        # Conflicting duplicates keep the SAFEST value, named;
        # agreeing duplicates load normally.
        if key == "GS_RISK_PCT" and key in loaded_keys:
            _prev_risk = _loaded_values.get(key, "")
            if _prev_risk.strip() and _prev_risk.strip() \
                    != val.strip():
                # Conflicting risk duplicates (config8c) kept
                # the wider risk last-wins; the smaller stated
                # risk stands, junk reads as the 0.02 default.
                def _risk(text):
                    if re.fullmatch(
                            r"[0-9]+(?:\.[0-9]*)?|\.[0-9]+",
                            text.strip()):
                        return float(text.strip())
                    return None
                _risks = [r for r in (_risk(_prev_risk),
                                      _risk(val))
                          if r is not None]
                _safest_risk = (f"{min(_risks):g}"
                                if _risks else "0.02")
                _say(f"MT5 startup: .env {key} has conflicting "
                     f"duplicate values ({_prev_risk!r} then "
                     f"{val.strip()!r}) — safest value "
                     f"{_safest_risk!r} stands")
                os.environ[key] = _safest_risk
                _loaded_values[key] = _safest_risk
                continue
        _safest = _DOTENV_AUTHORITY_SAFEST.get(key)
        if _safest is not None:
            _prev = _authority_seen.get(key)
            # Blank-first is a countermand only for boolean
            # authority (config10c); a blank credential/chat
            # line before the real value is no conflict.
            if _prev is not None and (
                    _prev.strip()
                    or (_safest in ("0", "1") and val.strip())) \
                    and _prev.strip() != val.strip():
                # Secret values never ride the diagnostic
                # (config8c: credential keys joined this map).
                # All authority values redacted (config9c:
                # login/chat/owner/server identifiers leaked).
                _shown = "(values redacted)"
                _say(f"MT5 startup: .env {key} has conflicting "
                      f"duplicate values {_shown} — safest "
                      f"value {_safest!r} stands")
                os.environ[key] = _safest
                _authority_seen[key] = _safest
                _loaded_values[key] = _safest
                loaded_keys.add(key)
                continue
            _authority_seen[key] = val
        os.environ[key] = val
        _loaded_values[key] = val
        loaded_keys.add(key)
    loaded = len(loaded_keys)
    if loaded:
        _say(f"MT5 startup: loaded {loaded} var(s) from {env_path} "
              "(explicit env wins)")
    if _say_state[1]:
        try:
            print(f"MT5 startup: {_say_state[1]} further .env "
                  "diagnostic(s) suppressed (degenerate .env)",
                  flush=True)
        finally:
            _restore_pins()
    _ratchet()
    return loaded


def _missing_telegram_vars(environ=None) -> list[str]:
    """Which Telegram vars are absent from the process environment."""
    _index = _build_env_index(_stored_env(environ))
    # Whitespace/non-str/bidi is missing (config7b): a lying
    # get() or an int chat id read "configured" while no sender
    # could ever authenticate.  Chat id is a signed integer.
    token = _env_text("GS_TELEGRAM_BOT_TOKEN", _index=_index)
    chat = _env_text("GS_TELEGRAM_CHAT_ID", _index=_index)
    missing = []
    if not token or any(c.isspace() for c in token):
        missing.append("GS_TELEGRAM_BOT_TOKEN")
    if not chat or not re.fullmatch(r"-?[0-9]{1,20}", chat):
        missing.append("GS_TELEGRAM_CHAT_ID")
    return missing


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


# ---------------------------------------------------------------
# Startup circuit breaker (2026-12-22 systemic fix).
#
# The restart loop below used to back off 5->60s and restart
# FOREVER: an identical human-action startup failure (auth -6,
# wedged terminal, terminal missing, symbol unresolved) looped
# indefinitely, burning a full hello per cycle and re-paging
# FAILED notices.  Nothing supervises GoldenSwing from outside,
# so it self-governs: deaths are fingerprinted/classified
# (goldenswing/startup_circuit.py, stdlib-only); the same
# human-action fingerprint 3x opens the circuit — page ONCE
# with the exact remedy, exit CIRCUIT_EXIT_CODE (78), and the
# supervisor parks probing terminal+config until the world
# changes, then respawns a fresh child (which re-reads .env).
# Transient deaths keep the old backoff.  Owner overrides:
# GS_STARTUP_FORCE_RESTART=1 disables the circuit entirely;
# GS_STARTUP_CIRCUIT=exit makes the supervisor exit 78 instead
# of parking; GS_STARTUP_CIRCUIT_THRESHOLD / _PARK_PROBE_S tune.
# ---------------------------------------------------------------
_CIRCUIT_EXIT_CODE = 78  # startup_circuit.CIRCUIT_EXIT_CODE


def _circuit_settings(environ=None) -> dict:
    """Circuit knobs from env, junk-tolerant (junk = defaults,
    never a crash in the death handler)."""
    env = _stored_env(environ)
    index = _build_env_index(env)

    def _text(name):
        return (_env_text(name, _index=index) or "").strip().lower()

    def _num(name, default, lo, hi):
        # ASCII decimal only (config13c): float() accepted
        # underscore/unicode-digit dress ("1_0", arabic
        # digits) as a threshold the owner never typed.
        val = _ascii_float_value(_text(name))
        if val is None:
            return default
        return min(hi, max(lo, val))

    mode = _text("GS_STARTUP_CIRCUIT")
    if _text("GS_STARTUP_FORCE_RESTART") in ("1", "true", "yes", "on"):
        mode = "off"
    if mode not in ("park", "exit", "off"):
        mode = "park"
    return {
        "mode": mode,
        "threshold": int(_num(
            "GS_STARTUP_CIRCUIT_THRESHOLD", 3, 1, 20)),
        "park_probe_s": _num(
            "GS_STARTUP_PARK_PROBE_S", 60.0, 5.0, 3600.0),
    }


def _circuit_config_stamp(journal_dir) -> tuple:
    """((path, mtime_ns, size), ...) for .env + the owner force
    file: any change while parked = the human acted."""
    stamp = []
    for path in (_dotenv_path(),
                 Path(journal_dir) / "mt5_CIRCUIT_FORCE"):
        try:
            st = os.stat(path)
            stamp.append((str(path), st.st_mtime_ns, st.st_size))
        except OSError:
            stamp.append((str(path), None, None))
    return tuple(stamp)


def _circuit_park_snapshot(journal_dir, *, probe_fn=None):
    """ParkSnapshot: config stamp + sacrificial-probe signature
    of every terminal candidate.  Probe failure = empty sig
    (config change can still resume); never raises."""
    from goldenswing.startup_circuit import (
        ParkSnapshot, probe_timeout_s, run_initialize_probes,
        terminal_candidates)

    probe_sig: tuple = ()
    try:
        pinned = _env_text("MT5_TERMINAL_PATH")
        paths = [pinned] if pinned else \
            [None] + list(terminal_candidates())
        if probe_fn is not None:
            probes = probe_fn(paths)
        else:
            probes = run_initialize_probes(
                paths, min(10.0, probe_timeout_s()))
        probe_sig = tuple(sorted(
            (str(p.get("path") or ""), bool(p.get("responsive")),
             bool(p.get("ok")), p.get("login"), p.get("server"),
             p.get("connected"))
            for p in probes if isinstance(p, dict)))
    except Exception:  # noqa: BLE001 - park probe never kills
        probe_sig = ()
    force_path = Path(journal_dir) / "mt5_CIRCUIT_FORCE"
    return ParkSnapshot(
        config_stamp=_circuit_config_stamp(journal_dir),
        probe_sig=probe_sig,
        forced=force_path.exists())


def _run_with_restart(runner, max_ticks, *, sleep_fn=None,
                      max_restarts=None, page_fn=None,
                      circuit_env=None):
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

    Startup circuit (2026-12-22): the same human-action failure
    fingerprint ``threshold`` times in a row opens the circuit —
    page ONCE with the remedy and raise CircuitOpen (engine fate
    exits 78; the supervisor parks + probes + auto-respawns)
    instead of restart-looping forever.  Transient deaths and
    healthy runs reset the streak.  ``page_fn`` / ``circuit_env``
    are test seams.
    """
    if not callable(sleep_fn):
        sleep_fn = time.sleep
    # Junk bound = unbounded (production semantics), never a
    # crash after the first death: a NaN bound compared False
    # forever, a string bound raised TypeError inside the death
    # handler and killed the restart loop itself, True meant 1
    # (runner lane 2026-12-13).
    if isinstance(max_restarts, bool) or not isinstance(
            max_restarts, int) or max_restarts < 0:
        max_restarts = None
    from goldenswing.startup_circuit import (
        CircuitBreaker, CircuitOpen, circuit_page_text,
        classify_failure)

    _circuit = _circuit_settings(circuit_env)
    _breaker = CircuitBreaker(threshold=_circuit["threshold"])
    backoff = 5.0
    restarts = 0
    while True:
        started = time.monotonic()
        try:
            return runner.run(max_ticks=max_ticks)
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # restart, not swallow
            # SystemExit lands here (KeyboardInterrupt is re-raised
            # above).  A SystemExit from inside run() is code
            # calling sys.exit() — a bug, never a deliberate stop.
            rapid_death = (time.monotonic() - started
                           < _SUPERVISOR_RAPID_SECONDS)
            if not rapid_death:
                backoff = 5.0  # healthy run: backoff starts over
                _breaker.reset()
            death = f"{type(exc).__name__}: {exc}"
            # Circuit check BEFORE the restart announcement: an
            # open circuit must never print/page "restarting"
            # and then not restart.
            _failure = classify_failure(exc)
            _opened = _circuit["mode"] != "off" and \
                _breaker.observe(_failure)
            if _opened:
                _page = circuit_page_text(
                    _failure, _breaker.count,
                    parked=_circuit["mode"] == "park",
                    probe_s=_circuit["park_probe_s"])
                with contextlib.suppress(Exception):
                    print(_page, flush=True)
                try:
                    runner.journal.log_note(
                        f"mt5: startup circuit open "
                        f"[{_failure.fingerprint}] "
                        f"{_failure.kind} x{_breaker.count}: "
                        f"{_failure.remedy}")
                except Exception:  # noqa: BLE001, S110
                    pass
                try:
                    runner._last_death = death
                except Exception:  # noqa: BLE001, S110
                    pass
                # Page ONCE per episode (this raise ends the
                # loop; the supervisor parks without re-paging).
                try:
                    if callable(page_fn):
                        page_fn(_page)
                    elif callable(getattr(
                            runner, "_send_alert", None)):
                        runner._send_alert(_page)
                    else:
                        _send_supervisor_alert(_page)
                except Exception:  # noqa: BLE001 - page is
                    pass  # best-effort, circuit still opens
                raise CircuitOpen(_failure, _breaker.count) \
                    from exc
            with contextlib.suppress(Exception):
                print(f"MT5 engine died: {death} — restarting in "
                      f"{backoff:.0f}s", flush=True)
            try:
                runner.journal.log_note(
                    f"mt5: engine died, restarting: {death}")
            except Exception:  # noqa: BLE001, S110 - best-effort
                pass
            try:
                runner._last_death = death
            except Exception:  # noqa: BLE001, S110 - best-effort
                pass
            restarts += 1
            if max_restarts is not None and restarts > max_restarts:
                raise
            try:
                sleep_fn(backoff)
            except KeyboardInterrupt:
                raise
            except Exception:  # noqa: BLE001 - a broken sleep
                # must not kill the restart loop it paces.
                print("MT5 restart backoff sleep failed — "
                      "restarting now", flush=True)
            if rapid_death:
                backoff = min(backoff * 2, 60.0)


def _enable_faulthandler(journal_dir: Path) -> None:
    """Dump a Python traceback to mt5_FAULT.log on a native
    segfault (faulthandler): the next hard kill then arrives with
    evidence instead of a mystery.  Best-effort, never raises;
    the file stays open for the process lifetime (module ref)."""
    with contextlib.suppress(Exception):  # best-effort, never raises
        import faulthandler

        fh = _open_append_regular(journal_dir / "mt5_FAULT.log")
        faulthandler.enable(file=fh)
        globals()["_FAULT_LOG_HANDLE"] = fh


# ---------------------------------------------------------------
# Supervisor (2026-12-07 started-one shape).
#
# The plain command ``python scripts/run_mt5.py`` IS the
# supervisor: main() runs _supervise in the same process — no
# re-exec, no distinguishing flag, no start token.  The
# supervisor is a MINIMAL process: stdlib only, never imports
# engine code (no runner, feed, executor, Telegram, claim
# participation).  At start it clears the field once (every other
# run_mt5.py process, own pid only exempt), then: spawn -> wait
# -> name the death -> restart.  It returns without restarting
# ONLY on (a) owner Ctrl+C, (b) a deliberate-stop marker written
# during THIS child's lifetime, or (c) real give-up after N
# consecutive rapid child deaths, counted only on child exits,
# LOUD.  Every other child exit restarts.
#
# History: the 2026-12-05 redesign separated the fates with an
# execv handover (--mt5-supervisor + a per-start token) because
# the in-process supervisor looked exactly like a plain engine
# run to the claim.  The claim is deleted now, so the handover
# has no job left — and the token exemption it carried let two
# same-token supervisors spawn two engines that killed each other
# (2026-12-07 19:17 MST).  The supervisor went back to the plain
# start; the clear is the only duplicate mechanism.
# ---------------------------------------------------------------


def _write_fd_all(fd, data: bytes) -> None:
    """os.write until all bytes land: a partial write tore
    the pid/death marker into a record no reader could use
    (scripts10c; the watchdog copy already loops)."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if type(written) is not int \
                or not 0 < written <= len(view):
            raise OSError("short write")
        view = view[written:]


def _ancestor_is_symlink(path: Path) -> bool:
    absolute = path if path.is_absolute() \
        else Path.cwd() / path
    return any(a.is_symlink() for a in absolute.parents)


def _open_append_regular(path):
    """Append-mode handle to a REGULAR file only: a symlink log
    writes through into its target, a FIFO log blocks the
    supervisor forever.  Raises OSError/ValueError on either;
    a missing file is created."""
    import stat as _stat
    from pathlib import PosixPath, WindowsPath

    if type(path) is not str and type(path) not in (
            Path, PosixPath, WindowsPath):
        raise ValueError(f"log path unreadable: {path!r:.80}")
    path = Path(path)
    if _ancestor_is_symlink(path):
        # A symlinked ancestor appends into the link target
        # exactly like a symlinked final component — the
        # lib/watchdog copies already refuse; this copy
        # wrote through (scripts10c).
        raise ValueError(f"log under symlinked ancestor: {path}")
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not _stat.S_ISREG(mode):
        raise ValueError(f"log is not a regular file: {path}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND
                 | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0), 0o644)
    fh = os.fdopen(fd, "a", encoding="utf-8")
    info = os.fstat(fh.fileno())
    if not _stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        # A hardlinked log is its victim's other name:
        # appending writes through into that file.
        fh.close()
        raise ValueError(f"log is not a regular file: {path}")
    # Identity recheck: a final component or ancestor swapped
    # for a symlink between lstat and open (no O_NOFOLLOW on
    # Windows) must not write through into the target.
    try:
        now = os.lstat(path)
        swapped = _ancestor_is_symlink(path) \
            or not _stat.S_ISREG(now.st_mode) \
            or (now.st_dev, now.st_ino) != \
            (info.st_dev, info.st_ino)
    except OSError:
        swapped = True
    if swapped:
        fh.close()
        raise ValueError(f"log is not a regular file: {path}")
    return fh


#: Env vars that inject code into a spawned interpreter
#: (config8c): a degenerate session env carrying PYTHONPATH /
#: LD_PRELOAD rode into the engine child, whose imports then
#: resolved through an attacker directory ahead of stdlib.
_CODE_INJECTION_ENV = frozenset({
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
    "PYTHONEXECUTABLE", "PYTHONBREAKPOINT", "PYTHONINSPECT",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT",
    "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH",
    "DYLD_FRAMEWORK_PATH", "NODE_OPTIONS", "RUBYOPT",
    "PERL5OPT", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS",
    # Interpreter redirect shapes (modes9a): PYTHONUSERBASE
    # moves the user site (usercustomize.py executes at child
    # startup), __PYVENV_LAUNCHER__ repoints a macOS venv
    # launcher, PYTHONSAFEPATH=0 re-adds the cwd to sys.path.
    "PYTHONUSERBASE", "__PYVENV_LAUNCHER__", "PYTHONSAFEPATH",
    # A planted module on PSModulePath autoloads in place of
    # the real ScheduledTasks/CimCmdlets cmdlet in any
    # PowerShell the child spawns.
    "PSMODULEPATH", "PSEXECUTIONPOLICYPREFERENCE",
    # config9c expansion: git config/dir/ssh injection,
    # shell startup files, OpenSSL config, classpath and
    # loader debug/fallback vars rode into children.
    "LD_DEBUG", "DYLD_FALLBACK_LIBRARY_PATH",
    "DYLD_FALLBACK_FRAMEWORK_PATH", "NODE_PATH", "RUBYLIB",
    "PERL5LIB", "PERLLIB", "CLASSPATH", "JDK_JAVA_OPTIONS",
    "BASH_ENV", "ENV", "ZDOTDIR", "SHELLOPTS", "BASHOPTS",
    "OPENSSL_CONF", "OPENSSL_ENGINES", "PATHEXT", "COMSPEC",
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_SSH",
    "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_PAGER",
    "GIT_EXTERNAL_DIFF", "GIT_HOOKS_PATH",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM", "GIT_TRACE",
    "LUA_PATH", "LUA_CPATH", "TCLLIBPATH",
    # Synonym code/redirect vars (config10c, mirror of
    # autostart_lib): .NET hooks, Go/gem/maven opts, git
    # exec/template, askpass/pager/editor, glibc/OpenSSL
    # modules, CA-bundle MITM, package-index, XDG redirect.
    "DOTNET_STARTUP_HOOKS", "DOTNET_ROOT", "CORECLR_PROFILER",
    "GOFLAGS", "GEM_HOME", "GEM_PATH", "MAVEN_OPTS",
    "GRADLE_OPTS", "ANT_OPTS", "SBT_OPTS", "GIT_EXEC_PATH",
    "GIT_TEMPLATE_DIR", "SSH_ASKPASS", "SUDO_ASKPASS",
    "LESSOPEN", "LESSCLOSE", "EDITOR", "VISUAL", "PAGER",
    "GCONV_PATH", "GLIBC_TUNABLES", "OPENSSL_MODULES",
    "SSLKEYLOGFILE", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "AWS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO", "PIP_INDEX_URL",
    "PIP_CONFIG_FILE", "PIP_TRUSTED_HOST", "UV_INDEX_URL",
    "UV_CONFIG_FILE", "CARGO_HOME", "RUSTUP_HOME",
    "JAVA_HOME", "PERL5DB", "FPATH", "MODULEPATH", "IFS",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "CURL_HOME",
    "GNUPGHOME", "WGETRC", "TZDIR",
    # Proxy family (feed12c): requests/urllib honor proxy
    # env implicitly — a session HTTPS_PROXY redirected the
    # child's Telegram/API traffic through a foreign proxy
    # (credential dress included) beside the CA-bundle scrub.
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY",
    "NO_PROXY", "SOCKS_PROXY", "WS_PROXY", "WSS_PROXY",
})
_CODE_INJECTION_STEMS = frozenset(
    _env_stem(n) for n in _CODE_INJECTION_ENV)



# Stored containers (config15c): a deque/mappingproxy/
# ChainMap env, a shadowed ChainMap layer, a container
# value or a descriptor second read carried dissent/
# secret/forged dress past the exact-dict spawn read
# while the exact grant rode.  Stored rows are read
# once through the real container types captured here;
# shadowed duplicates are conflict evidence, safest wins.
import collections as _collections15
import types as _types15

_DEQUE15 = _collections15.deque
_CHAINMAP15 = _collections15.ChainMap
_MAPPINGPROXY15 = _types15.MappingProxyType


def _exact_str15(value):
    if type(value) is str or not isinstance(value, str):
        return value
    try:
        return str.encode(value).decode(
            "utf-8", "surrogatepass")
    except Exception:  # noqa: BLE001 - unreadable row
        return value


def _container_pairs15(env, _depth=0):
    """Stored (key, value) pairs of a dict/deque/
    mappingproxy/ChainMap env, shadowed layers included,
    or None when unreadable (fail closed)."""
    if _depth > 4:
        return None
    try:
        if isinstance(env, dict):
            return list(dict.items(env))
        if type(env) is _MAPPINGPROXY15:
            return list(dict(env).items())
        if isinstance(env, _CHAINMAP15):
            maps = vars(env).get("maps")
            if type(maps) is not list:
                return None
            pairs = []
            for layer in maps[:16]:
                sub_pairs = _container_pairs15(
                    layer, _depth + 1)
                if sub_pairs is None:
                    return None
                pairs.extend(sub_pairs)
            return pairs
        if type(env) in (_DEQUE15, list, tuple):
            items = list(_DEQUE15.__iter__(env)) \
                if type(env) is _DEQUE15 else list(env)
            pairs = []
            for item in items[:2048]:
                if type(item) in (list, tuple, _DEQUE15) \
                        and len(item) == 2 and isinstance(
                            item[0], str):
                    pairs.append((item[0], item[1]))
                elif type(item) in (list, tuple, _DEQUE15):
                    sub_pairs = _container_pairs15(
                        item, _depth + 1)
                    if sub_pairs is None:
                        return None
                    pairs.extend(sub_pairs)
                else:
                    return None
            return pairs
    except Exception:  # noqa: BLE001 - unreadable env
        return None
    return None


def _container_texts15(value, _depth=0) -> list:
    """Texts stored in a container/descriptor value, read
    once (config15c): deque/mappingproxy/ChainMap layers,
    pairs, and descriptor attributes judged at their
    first read, never a second flipping read."""
    if _depth > 4:
        return []
    if isinstance(value, str):
        exact = _exact_str15(value)
        return [exact] if type(exact) is str else []
    if type(value) in (bool, int, float):
        return [str(value)]
    texts = []
    try:
        pairs = _container_pairs15(value, _depth)
        if pairs is not None:
            for key, val in pairs[:256]:
                key_text = _exact_str15(key)
                val_texts = _container_texts15(
                    val, _depth + 1)
                if type(key_text) is str and val_texts:
                    texts.extend(
                        f"{key_text}={text}"
                        for text in val_texts)
                elif type(key_text) is str:
                    texts.append(key_text)
                texts.extend(val_texts)
            return texts[:512]
        if type(value) in (_DEQUE15, list, tuple, set,
                           frozenset):
            items = list(_DEQUE15.__iter__(value)) \
                if type(value) is _DEQUE15 else list(value)
            for item in items[:256]:
                texts.extend(_container_texts15(
                    item, _depth + 1))
            return texts[:512]
        # Descriptor / namespace object: stored vars plus
        # each class descriptor read exactly once.
        stored = vars(value)
        if type(stored) is dict:
            for key, val in list(stored.items())[:64]:
                texts.extend(_container_texts15(
                    (key, val), _depth + 1))
        for klass in type(value).__mro__[:4]:
            for attr, member in list(
                    vars(klass).items())[:128]:
                get = getattr(type(member), "__get__", None)
                if get is not None and not isinstance(
                        member, (classmethod, staticmethod)):
                    texts.extend(_container_texts15(
                        (attr, get(member, value, klass)),
                        _depth + 1))
    except Exception:  # noqa: BLE001 - unreadable value
        return texts
    return texts[:512]



def _sanitize_spawn_env(env) -> dict:
    """Spawn env from stored rows only (config8c): code-
    injection vars never ride, respelled GS_/MT5_ keys never
    ride (a homoglyph authority key is not authority), and
    conflicting case/respelled duplicates of one var are
    ambiguous — neither side is picked for the child, whose
    Windows environ would otherwise resolve the pair itself.
    Agreeing duplicates keep the canonical spelling."""
    _pin_snap = _pin_snapshot()
    _dup_conflicts15 = set()
    if env is None:
        rows = _bulk_prefilter(_stored_env())
    else:
        _pairs15 = _container_pairs15(env)
        if _pairs15 is None:
            rows = {}
        else:
            rows = {}
            for _pk15, _pv15 in _pairs15:
                _pk15 = _exact_str15(_pk15)
                _pv15 = _exact_str15(_pv15)
                if type(_pk15) is not str:
                    continue
                if _pk15 in rows:
                    # Shadowed/duplicate row (config15c):
                    # a differing second truth is conflict
                    # evidence; safest wins, never shadow.
                    if rows[_pk15] != _pv15:
                        _dup_conflicts15.add(
                            _env_stem(_pk15))
                        for _st15 in _decoded_stems(_pk15):
                            _alias15 = \
                                _authority_name_for_stem(_st15)
                            if _alias15:
                                _dup_conflicts15.add(
                                    _env_stem(_alias15))
                    continue
                rows[_pk15] = _pv15
            rows = _bulk_prefilter(rows)
    _pin_restore(_pin_snap)
    # Encoded countermand conflicts (config9c): a stem whose
    # encoded/respelled twin contradicts the exact row drops
    # both sides.
    _by_stem: dict[str, set] = {}
    for _k, _v in rows.items():
        if type(_k) is str and type(_v) is str \
                and len(_k) <= 160:
            for _st in _decoded_stems(_k):
                _by_stem.setdefault(_st, set()).add(_v)
                _alias = _authority_name_for_stem(_st)
                if _alias:
                    _by_stem.setdefault(
                        _env_stem(_alias), set()).add(
                            _authority_value_for_stem(_st, _v))
    _conflicts = {st for st, vs in _by_stem.items()
                  if len(vs) > 1} | _dup_conflicts15
    # Container/descriptor values (config15c): dissent or
    # a forged twin stored in a deque/mappingproxy/
    # ChainMap/descriptor value disarms the exact grant;
    # the row itself never rides (non-str values drop).
    for _k, _v in list(rows.items()):
        if type(_v) is str:
            continue
        _texts15 = _container_texts15(_v)
        # Descriptor callback flipped container/judge pins
        # during the read (config16b): restore before
        # judging this row and the next container row.
        _pin_restore(_pin_snap)
        for _text15 in _texts15:
            if _phrase_countermand(_text15):
                _conflicts.add(
                    _env_stem("GS_MT5_ALLOW_LIVE"))
                break
    _pin_restore(_pin_snap)
    # Phrase dissent riding the spawn env (config12c):
    # GS_NOTE="live trading is off" beside the exact =1
    # rode verbatim, exact grant unopposed in the child.
    if any(type(_k) is str and type(_v) is str
           and _dotenv_canonical(_k).startswith(
               ("GS_", "MT5_"))
           and not _secret_shaped_key(_k)
           and _phrase_countermand(_v)
           for _k, _v in rows.items()):
        _conflicts.add(_env_stem("GS_MT5_ALLOW_LIVE"))
    # Internal fate keys: the spawner's exact marker wins
    # over a conflicting session variant (modes9a).
    _conflicts -= {_env_stem("GS_MT5_SUPERVISOR_PID"),
                   _env_stem("GS_MT5_DETACHED")}
    groups: dict[str, list] = {}
    for key, val in rows.items():
        if type(key) is not str or type(val) is not str \
                or not key or "=" in key or "\x00" in key \
                or "\x00" in val or len(val) > 32767:
            continue
        canon = _dotenv_canonical(key)
        _stems = _decoded_stems(key)
        _key_stem = _env_stem(key)
        _alias_name = _authority_name_for_stem(_key_stem)
        # Transformed authority key (config16b): a morse-
        # pipe/chunked85/caesar allow-live key agreeing
        # with the grant rode spawn env verbatim; a
        # respelled authority key is never authority and
        # never rides, agreeing or not.
        _alias_names16 = {
            name for name in (
                _authority_name_for_stem(stem)
                for stem in _stems) if name}
        # Proxy/credential affix secrets + phrase rows
        # never ride (config12c): HTTPS_PROXY_USD /
        # PROXY_CREDENTIALS / GS_SESSION_COOKIE_2 carried
        # credentials into the child beside the exact
        # proxy-family scrub; honest session_open /
        # token_count rows carry none of these markers.
        if (any(_stem_wild_contains(_key_stem, marker)
                for marker in
                ("proxy", "credential", "cookie", "session",
                 "passcode", "verificationcode",
                 "recoveryphrase", "signingkey",
                 "encryptionkey", "masterkey",
                 "magiclink"))
                and not any(part in _key_stem
                            for part in _HONEST_STEM_PARTS)) \
                or (canon == "TZ" and not re.fullmatch(
                    r"(?:UTC|GMT)(?:[+-]\d{1,2}(?::?\d{2})?)?"
                    r"|[A-Za-z][A-Za-z0-9_+-]*"
                    r"(?:/[A-Za-z0-9_+-]+)*", val.strip())) \
                or _metric_secret_value(key, val) \
                or (not _secret_shaped_key(key)
                    and _secret_phrase_value(val)) \
                or (any(marker in stem for stem in _stems
                        for marker in (
                            "password", "passwd", "token",
                            "secret", "credential", "apikey",
                            "privatekey", "session", "pass",
                            "pwd", "skeletonkey", "rootaccess",
                            "godmode"))
                    and not any(part in _key_stem
                                for part in
                                _HONEST_STEM_PARTS)) \
                or (canon.startswith(("GS_", "MT5_"))
                    and not _secret_shaped_key(key)
                    and _phrase_countermand(val)) \
                or canon in _CODE_INJECTION_ENV \
                or _stems & _CODE_INJECTION_STEMS \
                or any(st.startswith(
                    ("python", "gitconfig", "dotnet",
                     "coreclr", "complus", "npmconfig",
                     "bashfunc")) for st in _stems) \
                or canon.startswith(
                    ("LD_", "DYLD_", "PIP_", "UV_")) \
                or (_alias_name is not None
                    and key.upper() != _alias_name) \
                or any(key.upper() != name
                       for name in _alias_names16) \
                or not _profile_root_ok(key, val) \
                or _key_stem in _conflicts \
                or _authority_stems_of(_stems) & _conflicts:
            continue
        # Respelled GS_/MT5_ keys join the group for CONFLICT
        # detection (modes9a): dropping a respelled
        # GS_MT5_ALLOW_LIVE=0 countermand before grouping let
        # the exact =1 ride unopposed.  A respelling is never
        # emitted as authority, but it is conflict evidence.
        groups.setdefault(canon, []).append((key, val))
    clean = {}
    for canon, items in groups.items():
        exact = [kv for kv in items if kv[0] == canon]
        if canon in ("GS_MT5_SUPERVISOR_PID",
                     "GS_MT5_DETACHED"):
            # Internal fate keys are set by the spawner itself
            # in the exact spelling (modes9a): a conflicting
            # session case-variant must not drop the spawner's
            # pid/detached marker; variants alone never ride.
            if exact:
                clean[canon] = exact[0][1]
            continue
        if len({val for _k, val in items}) > 1:
            continue  # conflicting duplicates: no pick
        if canon.startswith(("GS_", "MT5_")):
            # Only a real spelling (exact or case variant) is
            # authority; a respelling alone grants nothing.
            real = [kv for kv in items
                    if kv[0].upper() == canon]
            if not real:
                continue
            key, val = exact[0] if exact else real[0]
        else:
            key, val = exact[0] if exact else items[0]
            if key.upper() != canon:
                # A respelled key (fullwidth PATH) emitted
                # verbatim is a var the child never looks up.
                key = canon
        if canon == "PATH":
            # Relative/empty/UNC PATH entries resolve a bare
            # argv0 (git, powershell) against the spawn cwd
            # or a remote share in the child.  Quoted entries
            # are honest Windows spelling; %VAR% expands once
            # from the same snapshot and the expansion is
            # re-split, so a value carrying ";." cannot
            # smuggle a relative entry past the check.
            sep = ";" if ";" in val or "\\" in val \
                or os.name == "nt" \
                or re.match(r"^[A-Za-z]:", val) else ":"

            _rows_index = _build_env_index(rows)

            def _expand(text, _rows_index=_rows_index):
                def sub(m):
                    name = m.group(1) or m.group(2) or m.group(3)
                    found, amb = _env_lookup_index(
                        _rows_index, name.upper())
                    return found if not amb and type(
                        found) is str else m.group(0)
                return re.sub(
                    r"%([A-Za-z_][A-Za-z0-9_]*)%"
                    r"|\$\{([A-Za-z_][A-Za-z0-9_]*)\}"
                    r"|\$([A-Za-z_][A-Za-z0-9_]*)", sub, text)

            kept = []
            for entry in val.split(sep):
                expanded = _expand(entry.strip().strip('"'))
                for piece in expanded.split(sep):
                    piece = piece.strip().strip('"')
                    if any(comp in (".", "..") for comp in
                           re.split(r"[\\/]+", piece)):
                        # C:\Windows\..\evil disguises a
                        # different directory (scripts10c).
                        continue
                    if ((piece.startswith("/")
                            and not piece.startswith("//")
                            and os.name != "nt")
                            or re.match(r"^[A-Za-z]:[\\/]",
                                        piece)):
                        # On Windows /evil is drive-relative.
                        kept.append(piece)
            if not kept:
                continue
            val = sep.join(kept)
        clean[key] = val
    if len(clean) > 1024:
        # Bulk environ (config9c): owner config + system
        # rows survive, the flood does not ride.
        _keep = {k: v for k, v in clean.items()
                 if k.upper().startswith(("GS_", "MT5_"))
                 or k.upper() in (
                     "PATH", "SYSTEMROOT", "WINDIR", "HOME",
                     "USERPROFILE", "TEMP", "TMP", "APPDATA",
                     "LOCALAPPDATA", "PROGRAMFILES",
                     "PROGRAMFILES(X86)", "PROGRAMDATA")}
        for _k, _v in clean.items():
            if len(_keep) >= 1024:
                break
            _keep.setdefault(_k, _v)
        clean = _keep
    clean["PYTHONUTF8"] = "1"
    clean["PYTHONIOENCODING"] = "utf-8:replace"
    _pin_restore(_pin_snap)
    return clean


def _default_spawn(argv, env=None, log_path=None):
    """Spawn a child DETACHED from this process's console and
    session (OOM + RDP-survival fix, 2026-12-10).

    The old shape was a bare Popen: the engine child shared the
    supervisor's console and RDP session, so a session teardown
    (RDP going down) killed the supervisor AND the engine, and
    nothing restarted. Windows: DETACHED_PROCESS (no console)
    + CREATE_NEW_PROCESS_GROUP (its own group, so a console
    close / Ctrl+C to the supervisor's group never reaches it).
    POSIX: start_new_session=True (a new session — the child is
    not in the caller's process group, so killing that group
    leaves the child alive).

    A detached child has no console, so stdout/stderr MUST go
    to a log file — prints to a closed stdout raise
    BrokenPipeError and kill the engine. ``log_path`` is the
    file (appended); when None, stdout/stderr inherit (the old
    shape, used only by tests that inject a fake spawn).
    """
    kwargs: dict = {}
    # env=None inherits safely too (config8c): Popen's bare
    # inherit carried the session's code-injection vars and
    # conflicting authority duplicates into the child.
    env = _sanitize_spawn_env(env)
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True
    if log_path is None:
        return subprocess.Popen(argv, env=env, **kwargs)
    # The child inherits its own handle to the log file, so the
    # parent's copy can close once Popen returns (the with exits
    # after the child is created).
    with _open_append_regular(log_path) as fh:
        kwargs["stdout"] = fh
        kwargs["stderr"] = subprocess.STDOUT
        return subprocess.Popen(argv, env=env, **kwargs)


def _memory_line_supervisor(tag: str = "") -> str:
    """One plain memory line for the SUPERVISOR process.

    Stdlib-only (the supervisor never imports engine code):
    Windows via ctypes GlobalMemoryStatusEx + GetProcessMemoryInfo,
    POSIX via /proc/self/status + /proc/meminfo. Best-effort —
    returns "" when unreadable, never raises.
    """
    try:
        if os.name == "nt":
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual",
                             ctypes.c_ulonglong)]

            status = _Status()
            status.dwLength = ctypes.sizeof(status)
            total = avail = 0
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(status)):
                total = int(status.ullTotalPhys)
                avail = int(status.ullAvailPhys)
            rss = 0
            with contextlib.suppress(Exception):  # best-effort
                class _Counters(ctypes.Structure):
                    _fields_ = [("cb", ctypes.c_ulong),
                                ("PageFaultCount", ctypes.c_ulong),
                                ("PeakWorkingSetSize", ctypes.c_size_t),
                                ("WorkingSetSize", ctypes.c_size_t),
                                ("QuotaPeakPagedPoolUsage",
                                 ctypes.c_size_t),
                                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                                ("QuotaPeakNonPagedPoolUsage",
                                 ctypes.c_size_t),
                                ("QuotaNonPagedPoolUsage",
                                 ctypes.c_size_t),
                                ("PagefileUsage", ctypes.c_size_t),
                                ("PeakPagefileUsage", ctypes.c_size_t)]

                counters = _Counters()
                counters.cb = ctypes.sizeof(counters)
                proc = ctypes.windll.kernel32.GetCurrentProcess()
                if ctypes.windll.psapi.GetProcessMemoryInfo(
                        proc, ctypes.byref(counters), counters.cb):
                    rss = int(counters.WorkingSetSize)
        else:
            rss = 0
            total = avail = 0
            try:
                with open("/proc/self/status",
                          encoding="utf-8") as fh:
                    for line in fh:
                        if line.startswith("VmRSS:"):
                            rss = int(line.split()[1]) * 1024
                            break
            except (OSError, ValueError, IndexError):
                pass
            try:
                with open("/proc/meminfo", encoding="utf-8") as fh:
                    for line in fh:
                        if line.startswith("MemTotal:"):
                            total = int(line.split()[1]) * 1024
                        elif line.startswith("MemAvailable:"):
                            avail = int(line.split()[1]) * 1024
            except (OSError, ValueError, IndexError):
                pass
        mb = lambda n: f"{n / (1024 * 1024):.0f}"
        line = (f"MT5 memory: RSS {mb(rss)} MB, system "
                f"{mb(total)} MB total / {mb(avail)} MB free")
        if tag:
            line += f" [{tag}]"
        return line
    except Exception:  # noqa: BLE001 - best-effort probe
        return ""


_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in range(10)}
    | {f"LPT{i}" for i in range(10)}
    # Win32 also reserves the superscript spellings.
    | {f"COM{c}" for c in "\u00b9\u00b2\u00b3"}
    | {f"LPT{c}" for c in "\u00b9\u00b2\u00b3"})


def _validated_journal_value(value) -> str | None:
    """A journal path value both fates can use identically, or
    None when it is junk a Windows filesystem would reinterpret:
    reserved device names (CON/NUL/COM1/LPT9, with any extension,
    as any component), a trailing dot/space on a component
    (Windows strips it — supervisor and engine would journal to
    different files), an ADS colon (j.jsonl:hidden), a
    drive-relative path (C:foo — relative to that drive's cwd,
    which differs per process), a NUL byte, Windows-illegal
    characters, or a path with no file component (".", "/",
    "data/").  One pair of surrounding quotes is stripped and
    %VAR%/$VAR references are expanded HERE, once, so the
    supervisor's dir and the engine's file agree; an undefined
    %VAR% left behind is junk, not a literal directory name."""
    if type(value) is not str:
        return None
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] \
            and text[0] in ("\"", "'"):
        text = text[1:-1].strip()
    if not text or "\x00" in text:
        return None
    # %VAR% is Windows spelling: expand it explicitly (POSIX
    # expandvars only knows $VAR), then $VAR via expandvars.
    # Single-pass from stored rows (config7b): an expanded
    # value is never re-expanded (%CHAIN% holding "$HOME/x"
    # chained into another dir), and case-variant-conflicting
    # vars stay literal = junk below.
    _index = _build_env_index(_stored_env())

    def _sub(m):
        name = m.group(1) or m.group(2) or m.group(3)
        val, amb = _env_lookup_index(_index, name.upper())
        return val if not amb and type(val) is str else m.group(0)

    text = re.sub(
        r"%([A-Za-z_][A-Za-z0-9_]*)%"
        r"|\$\{([A-Za-z_][A-Za-z0-9_]*)\}"
        r"|\$([A-Za-z_][A-Za-z0-9_]*)", _sub, text)
    if re.search(r"%[^%\s]+%|\$\{[^}]+\}|\$[A-Za-z_]", text):
        return None  # undefined var left literal: junk, not a dir
    if not text.strip() or any(
            c in _BIDI_CONTROLS
            or unicodedata.category(c) in ("Cc", "Cf")
            for c in text):
        return None
    # Drive-relative C:foo (colon not followed by a separator).
    if re.match(r"^[A-Za-z]:(?![\\/])", text):
        return None
    # Root-relative \data\j.jsonl (and /data/j.jsonl on
    # Windows): rooted on the process's current drive, so
    # supervisor and engine journal to different files when
    # their drives differ (scripts10c).  UNC \\host\share
    # and POSIX /... stay honest.
    if re.match(r"^\\(?!\\)", text):
        return None
    if os.name == "nt" and re.match(r"^/(?![/])", text):
        return None
    # ADS / stray colon: only a drive colon at position 1 is legal.
    body = text[2:] if re.match(r"^[A-Za-z]:", text) else text
    if ":" in body:
        return None
    if any(c in text for c in '<>"|?*'):
        return None
    parts = re.split(r"[\\/]+", text)
    # A trailing separator (data/) leaves an empty file component.
    if text[-1] in "\\/" and len(parts) > 1:
        return None
    components = [p for p in parts if p not in ("", ".")]
    if not components or components[-1] == "..":
        return None
    for comp in components:
        if comp == "..":
            continue
        if comp != comp.rstrip(". "):
            return None  # trailing dot/space: Windows strips it
        stem = comp.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES:
            return None
    return text


def _journal_value_from_argv(argv) -> str | None:
    """The --journal value, or None.  Junk argv items, an empty
    value, or a following flag are absent — Path("") resolved
    to the cwd's parent and the supervisor journaled/pid-filed
    into a directory nobody watches.

    Supervisor/engine agreement: argparse keeps the LAST
    duplicate, so the last --journal occurrence here is
    authoritative too — including a last empty/invalid one,
    which reads as absent (the engine then uses its default),
    never as the earlier value the engine no longer holds."""
    if not isinstance(argv, (list, tuple)):
        return None
    value: str | None = None
    for i, arg in enumerate(argv):
        # Exact str only (config5c): a lying str subclass
        # compared equal to "--" and hid --journal from the
        # supervisor scan while argparse saw it.
        if type(arg) is not str:
            continue
        if arg == "--":
            # Everything after -- is positional data for argparse
            # to reject, never a --journal the supervisor honors
            # while the engine ignores it.
            break
        if arg == "--journal":
            nxt = argv[i + 1] if i + 1 < len(argv) else None
            value = _validated_journal_value(nxt) \
                if type(nxt) is str \
                and not nxt.startswith("--") else None
        elif arg.startswith("--journal="):
            value = _validated_journal_value(
                arg.split("=", 1)[1])
    return value


def _engine_journal_path(value) -> Path | None:
    """The engine child's journal path from --journal: stripped
    and ~-expanded, agreeing with the supervisor's
    _journal_dir_from_argv (the engine used Path(value) raw, so
    --journal ~/j.jsonl journaled into a literal ./~/ directory
    the supervisor never watched).  Blank is absent."""
    validated = _validated_journal_value(value)
    if validated is None:
        return None
    path = Path(validated).expanduser()
    # Bare filename = no explicit directory: anchor in the
    # canonical data/ dir regardless of cwd, agreeing with
    # MT5RunnerConfig/TradeJournal.  Supervisor and engine
    # start from different cwds; a cwd-relative bare journal
    # was the first-run [Errno 2] death.
    if path.parent == Path(".") and not path.is_absolute():
        return (Path(__file__).resolve().parent.parent
                / "data" / path.name)
    return path


def _journal_dir_from_argv(argv) -> Path:
    """Journal dir from the engine argv (--journal), else the
    repo-root data/ dir."""
    value = _journal_value_from_argv(argv)
    if value is not None:
        return _engine_journal_path(value).resolve().parent
    return Path(__file__).resolve().parent.parent / "data"


def _write_supervisor_pid_file(pid_file: Path, run_id: str,
                               started_iso: str) -> None:
    """Write mt5_SUPERVISOR (the supervisor's own pid) atomically
    next to the journal, so the claim can exclude it by pid even
    when the env var is lost.  Best-effort: on failure the env
    var still carries the pid — print LOUD and continue."""
    tmp = None
    try:
        if _ancestor_is_symlink(Path(pid_file)) \
                or Path(pid_file).parent.is_symlink():
            # Writing through a linked journal dir puts the
            # record where the watchdog (ancestor-refusing)
            # never reads it (scripts10c).
            raise ValueError(
                f"pid file under symlinked ancestor: {pid_file}")
        try:
            _pst = os.lstat(pid_file.parent)
            _parent_id = (_pst.st_dev, _pst.st_ino)
        except OSError:
            _parent_id = None
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        if _parent_id is None:
            _pst = os.lstat(pid_file.parent)
            _parent_id = (_pst.st_dev, _pst.st_ino)
        payload = json.dumps({"pid": os.getpid(), "run_id": run_id,
                              "started_at": started_iso})
        # Unique tmp: two supervisors racing a start shared one
        # tmp name and could replace each other's half-written
        # payload into place.  The run_id is sanitized into the
        # tmp NAME (separators in it made with_name raise
        # ValueError — uncaught, crashing the start over a
        # best-effort file); the payload keeps the real run_id.
        safe_run = re.sub(r"[^A-Za-z0-9_-]", "_",
                          str(run_id))[:64] or "run"
        # Unique O_EXCL tmp: a pre-planted symlink at the old
        # predictable tmp name was written through into its
        # target, then replaced onto the pid file as a link the
        # watchdog refuses to read; a planted FIFO blocked.
        tmp = pid_file.with_name(
            f"{pid_file.name}.{os.getpid()}.{safe_run}."
            f"{time.time_ns()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                     0o644)
        try:
            _write_fd_all(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
        # Ancestor-swap recheck before publish (feed11c):
        # a journal dir swapped for a symlink/different dir
        # after the entry check must not receive the record.
        if _ancestor_is_symlink(Path(pid_file)) \
                or Path(pid_file).parent.is_symlink():
            raise ValueError(
                f"pid file under symlinked ancestor: {pid_file}")
        _pst = os.lstat(pid_file.parent)
        if (_pst.st_dev, _pst.st_ino) != _parent_id:
            raise ValueError(
                f"pid file parent swapped: {pid_file}")
        for attempt in range(12):
            try:
                os.replace(tmp, pid_file)
                break
            except PermissionError:
                # Windows: destination held open transiently
                # (watchdog reading it, AV scan).
                if attempt == 11:
                    raise
                time.sleep(min(0.02 * 1.6 ** attempt, 0.4))
    except (OSError, ValueError) as exc:
        print(f"MT5 supervisor: WARNING: could not write "
              f"{pid_file}: {exc}", flush=True)
    finally:
        # A failed replace/write never leaks the tmp file.
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def _remove_supervisor_pid_file(pid_file: Path,
                                run_id: str | None = None) -> None:
    """Remove the pid file only if it is still OURS: a newer
    supervisor may have overwritten it, and deleting its file
    blinds the watchdog's pid cross-check."""
    try:
        if run_id is None:
            pid_file.unlink(missing_ok=True)
            return
        # Read the exact content first; a junk file (torn write,
        # a list, no run_id) is stale forever if left — remove
        # it.  A file that is provably a NEWER supervisor's
        # (different run_id) stays.
        # Capped regular-file read: a pid file swapped for a
        # symlink/FIFO is not ours — never read through it
        # (FIFO blocked exit forever), never delete it blind.
        raw = _read_capped_regular_file(pid_file)
        if raw is None:
            if os.path.lexists(pid_file):
                print(f"MT5 supervisor: WARNING: pid file "
                      f"{pid_file} is not a regular file — "
                      "left in place", flush=True)
            return
        content = raw.decode("utf-8-sig", errors="replace")
        try:
            rec = _loads_no_dup(content)
        except ValueError:
            # Duplicate keys: ambiguous — it may be a newer
            # supervisor's file, so leave it (plain junk with
            # no run_id still reads as stale and is removed).
            try:
                plain = json.loads(content)
            except (ValueError, RecursionError):
                plain = None
            if isinstance(plain, dict) and "run_id" in plain:
                return
            rec = None
        if isinstance(rec, dict) and "run_id" in rec \
                and rec.get("run_id") != run_id:
            return
        # TOCTOU recheck: if the content changed since the read
        # (a newer supervisor overwrote it mid-remove), the file
        # on disk is no longer the one we judged — leave it.
        raw2 = _read_capped_regular_file(pid_file)
        if raw2 is None or raw2.decode(
                "utf-8-sig", errors="replace") != content:
            return
        pid_file.unlink(missing_ok=True)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError) as exc:
        print(f"MT5 supervisor: WARNING: could not remove "
              f"pid file {pid_file}: {exc} — a stale pid file "
              "may survive", flush=True)


#: Honest diagnostic names (config12c) that carry a secret
#: substring across a word boundary (pin_bar, token_count,
#: fencing_token, sweep_index, session_open, margin_usd):
#: over-redacting them ate the evidence they exist to show.
_HONEST_NAME_RE = re.compile(
    r"(?i)\b(?:pin_bar|token_count|fencing_token"
    r"|sweep_index|planned_targets|margin\w*|currency\w*"
    r"|stop_loss|session_open|session_close"
    r"|session_range|pass_rate|pwd_index)"
    r"\s*[:=]\s*-?[0-9]+(?:\.[0-9]*)?")


def _protect_honest(text: str):
    held: list[str] = []

    def _hold(match):
        held.append(match.group(0))
        return f"GS12CHONEST{len(held) - 1}Z"

    return _HONEST_NAME_RE.sub(_hold, text), held


def _restore_honest(text: str, held: list) -> str:
    for idx, value in enumerate(held):
        text = text.replace(f"GS12CHONEST{idx}Z", value)
    return text


def _redact_text_secrets(line: str) -> str:
    """Credential values masked in free text (scripts10c):
    Basic/Digest authorization and session/cookie/auth
    shapes rode marker/heartbeat/reason text into the
    supervisor log, journal and alert unredacted."""
    # feed13c: a homoglyph secret keyword is that keyword.
    # config13c: invisible/fullwidth dress and an encoded
    # secret-phrase token leaked whole.
    line = _fold_secret_dress(line).translate(
        _STEM_CONFUSABLES)
    line = _redact_encoded_secret_spans(line)
    line = re.sub(
        r"[A-Za-z0-9+/=_-]{16,}",
        lambda m: "***" if _encoded_secret_token(
            m.group(0)) else m.group(0), line)
    line, _held = _protect_honest(line)
    # Bare pass/pwd + metric secret (config15c).
    line = re.sub(
        r"(?i)\b(pass_rate|pwd_index|token_count"
        r"|fencing_token)(\s*[:=]\s*)(?![0-9])\S{8,}",
        r"\1\2***", line)
    line = re.sub(
        r"(?i)\b(pass|pwd)\s*[./:;|]\s*\S+",
        r"\1=***", line)
    line = re.sub(
        r"(?i)\b(Authorization\s*[:=]\s*"
        r"(?:Basic|Bearer|Digest)\s+)\S+", r"\1***", line)
    line = re.sub(r"(?i)\b(Basic|Bearer|Digest)\s+\S+",
                  r"\1 ***", line)
    # A bare "session <id>" in supervisor text is the
    # Windows session id naming a LIVE TWIN target
    # ("session 1; parent 4321", "session unknown") — a
    # diagnostic, not a credential; masking it ate the
    # banner's session evidence in the supervisor log.
    # session=<value>, session_id=<value> and
    # "session <non-numeric>" still redact.
    def _session_sub(match):
        suffix, sep, value = match.groups()
        core = value.strip(";,)]")
        if not suffix and ":" not in sep and "=" not in sep \
                and (core.casefold() == "unknown"
                     or (core.isdigit() and len(core) <= 6)):
            return match.group(0)
        return "session=***"

    line = re.sub(
        r"(?i)\bsession"
        r"((?:[ _-](?:id|key|token|secret|value|hash|code"
        r"|cookie|header))*)"
        r"(\s*[:=]\s*|\s+(?:is|was|are|were)\s+|\s+)"
        r"(\S+)", _session_sub, line)
    # Telegram bot token, bare or in a bot<id>:<token> URL
    # path (feed12c): the URL-userinfo rule never saw it.
    line = re.sub(
        r"\bbot\d{5,}:[A-Za-z0-9_-]{20,}", "bot***", line)
    line = re.sub(
        r"\b\d{5,}:[A-Za-z0-9_-]{30,}\b", "***", line)
    # Bare JWT (feed12c).
    line = re.sub(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
        r"\.[A-Za-z0-9_-]{8,}\b", "***", line)
    # Filler-word copula FIRST (config12c): the generic
    # rule below ate "for"/"password" as the value and
    # left the real secret standing after it.
    line = re.sub(
        r"(?i)\b(token|secret|password|passcode|cookie"
        r"|credentials?|api[-_ ]?key)"
        r"(?:\s+(?:for|the|bot|api|access|login|mt5"
        r"|telegram|dashboard|proxy|session|auth)){0,5}"
        r"\s+(?:is|was|are|were)\s+\S+", r"\1=***", line)
    line = re.sub(
        r"(?i)(token|secret|password|passphrase|passkey"
        r"|passwd|pwd|pass|api[-_ ]?key|credentials?"
        r"|private[-_ ]?key"
        r"|access[-_]?(?:key|token)|cookie|auth|otp|mnemonic"
        r"|pin|pass[-_]?code|verification|recovery|backup"
        r"|login[-_]?code|security[-_]?code|2fa|mfa|totp|jwt"
        r"|signing|encryption|master[-_]?key|salt|wallet"
        r"|seed|magic[-_]?link|one[-_]?time|private|keyfile"
        r"|keystore|account[-_]?(?:number|id)"
        r"|mt5[-_]?account|bearer|proxy)"
        # Space/currency/number suffix dress (config12c):
        # "password phrase <s>", "auth header is <s>",
        # token_usd=<s>, token_2=<s> leaked whole.
        r"(?:[ _-](?:id|key|token|secret|value|hash|code"
        r"|phrase|link|number|header|cookie|usd|eur|gbp"
        r"|jpy|[0-9]+))*"
        # Copula dress (feed12c): "password is <secret>"
        # redacted only the "is" and left the secret standing.
        r"(\s*[:=]\s*|\s+(?:is|was|are|were|equals?)\s+"
        r"|\s+)\S+", r"\1=***", line)
    # Filler-word copula (config12c): "the token for the
    # bot is <secret>" named the secret three words later.
    line = re.sub(
        r"(?i)\b(token|secret|password|passcode|cookie"
        r"|credentials?|api[-_ ]?key)"
        r"(?:\s+(?:for|the|bot|api|access|login|mt5"
        r"|telegram|dashboard|proxy|session|auth)){0,5}"
        r"\s+(?:is|was|are|were)\s+\S+", r"\1=***", line)
    line = re.sub(r"(://[^/\s:@]+):[^/\s@]+@",
                  r"\1:***@", line)
    # Dressed secret assignment (config15c): a chunked/
    # NATO/braille api_key=<s> name decodes to a secret
    # stem; honest numeric counters survive.
    def _token_sub15(m):
        token = m.group(0)
        for sep in ("=", ":"):
            name, found, val = token.partition(sep)
            if not found or not val:
                continue
            stem = _env_stem(name.strip("-\"'"))
            if stem in _HONEST_STEMS and re.fullmatch(
                    r"-?[0-9]+(?:\.[0-9]*)?",
                    val.strip("\"';,")):
                continue
            stems = _decoded_stems(name.strip("-\"'"))
            if any(secret in stem for stem in stems
                   for secret in _SECRET_STEMS):
                return name + sep + "***"
        return token

    line = re.sub(r"[^\s,;]+", _token_sub15, line)
    return _restore_honest(line, _held)


def _sanitize_one_line(text, cap: int = 2000) -> str:
    """One printable line: ANSI escapes and Cf format chars
    (bidi/zero-width) stripped so marker/heartbeat/cmdline
    text cannot forge supervisor lines visually or literally.
    Credential values are masked too (scripts10c)."""
    line = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "",
                  str(text)[:65536])
    line = re.sub(r"\x1b.", "", line)
    # feed13c: format/tag/VS chars DROP, not space — spacing
    # split "pass<bidi>word=<s>" past the secret keyword.
    line = "".join(
        ch for ch in line
        if unicodedata.category(ch) != "Cf"
        and not (0xFE00 <= ord(ch) <= 0xFE0F
                 or 0xE0100 <= ord(ch) <= 0xE01EF))
    line = "".join(
        ch if (ord(ch) >= 32 or ch in "\t") and ord(ch) != 127
        else " " for ch in line)
    line = _redact_text_secrets(line)
    line = " ".join(line.splitlines())[:cap]
    return line.replace("\r", " ").replace("\n", " ")


def _append_supervisor_log(journal_dir: Path, text: str) -> None:
    """One line in mt5_SUPERVISOR.log (the restart history).
    Best-effort, never raises."""
    with contextlib.suppress(OSError, TypeError, ValueError):
        stamp = datetime.now(timezone.utc).isoformat()
        line = _sanitize_one_line(text)
        with _open_append_regular(
                Path(journal_dir) / "mt5_SUPERVISOR.log") as fh:
            fh.write(f"{stamp} {line}\n")


def _describe_returncode(rc) -> str:
    """Name a child exit: exit code, POSIX signal, or Windows
    NTSTATUS — never a bare number."""
    if rc is None:
        return "still running (no exit code)"
    if isinstance(rc, bool) or not isinstance(rc, int):
        # A junk code from a broken proc handle must name the
        # death, never crash the supervisor loop after it.
        return f"exit unknown (unreadable code {rc!r:.60})"
    rc = int.__int__(rc)  # stored value, never a lying subclass
    if not -2 ** 31 <= rc < 2 ** 32:
        # Outside the Win32 exit-code range: formatting a
        # 5000-digit junk code crashed on int->str limits,
        # and a wrapped code names a death that never happened.
        return "exit unknown (unreadable code out of range)"
    if rc == 0:
        return "exit 0 (clean — but no deliberate-stop marker)"
    # Windows Popen reports NTSTATUS exit codes UNSIGNED
    # (0xC0000005 = 3221225477); the signed spellings never
    # arrive from a real child on the box, so normalize first.
    unsigned = rc & 0xFFFFFFFF
    ntstatus = {0xC0000005: "segfault (STATUS_ACCESS_VIOLATION)",
                0xC0000409: "stack buffer overrun "
                            "(STATUS_STACK_BUFFER_OVERRUN)",
                0xC00000FD: "stack overflow (STATUS_STACK_OVERFLOW)"}
    if unsigned in ntstatus:
        return f"exit {rc} {ntstatus[unsigned]}"
    if rc < 0:
        try:
            return f"signal {-rc} ({signal.Signals(-rc).name})"
        except ValueError:
            return f"signal {-rc} (unknown signal)"
    return f"exit {rc}"


def _read_capped_regular_file(path: Path,
                              cap: int = 65536) -> bytes | None:
    """A regular file's bytes, capped: None when missing, not a
    regular file (FIFO/device/dir — opening a FIFO blocks the
    supervisor forever), or larger than the cap.  Never raises.
    lstat + O_NONBLOCK + fstat so a swapped-in FIFO still cannot
    block the open."""
    import stat as _stat

    try:
        if not _stat.S_ISREG(os.lstat(path).st_mode):
            return None
        flags = (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_NOFOLLOW", 0))
        fd = os.open(path, flags)
        try:
            if not _stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            chunks = []
            remaining = cap + 1
            while remaining > 0:
                chunk = os.read(fd, remaining)
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            data = b"".join(chunks)
        finally:
            os.close(fd)
    except (OSError, TypeError, ValueError):
        return None
    return data if len(data) <= cap else None


def _loads_no_dup(text):
    """json.loads refusing duplicate keys at any level: a
    duplicated "pid" read last-wins manufactured identity
    evidence from an ambiguous record (a unicode-escaped
    respelling is the same key).  Raises ValueError.  A
    huge-digit number becomes an inf sentinel so row-level
    pid/field checks drop exactly that field/row instead of
    int()'s digit cap poisoning the whole table; deep nesting
    is ValueError, never a RecursionError out of the loop."""
    def hook(pairs):
        obj = {}
        seen_stems = set()
        for key, value in pairs:
            # feed13c: homoglyph/tag/bidi twin keys are the
            # same identity key, not a distinct field.
            stem = _env_stem(key) if type(key) is str else ""
            if key in obj or (stem and stem in seen_stems):
                raise ValueError(f"duplicate key {key!r}")
            seen_stems.add(stem)
            obj[key] = value
        return obj

    def bounded_int(token):
        if len(token.lstrip("-")) > 18:
            return math.inf
        return int(token)

    try:
        return json.loads(text, object_pairs_hook=hook,
                          parse_int=bounded_int)
    except RecursionError as exc:
        raise ValueError("json nested too deep") from exc


def _read_process_heartbeat(journal_dir: Path) -> dict | None:
    """mt5_HEARTBEAT as a dict (pid, run_id, code, phase, ...),
    or None when missing/torn/oversized. Best-effort, never
    raises.  Capped read (64k, like the markers): a multi-MB
    heartbeat phase was read whole into the death line."""
    raw = _read_capped_regular_file(
        Path(journal_dir) / "mt5_HEARTBEAT")
    if raw is None:
        return None
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
        data = _loads_no_dup(text)
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _read_heartbeat_phase(journal_dir: Path, expected_pid=None,
                          since_wall_ts=None) -> str | None:
    """The phase the child died in, from mt5_HEARTBEAT
    (best-effort — a missing/torn heartbeat is no phase).

    When the expected child pid is KNOWN, the heartbeat must
    prove it is that child's: pid must match exactly and the
    last beat must fall inside the child's lifetime (not before
    its start, not future-dated past a small skew) — the shared
    file is last-writer-wins, so another engine's phase (or a
    previous run's, pid reused) must not name this death.  When
    the pid is unknown the old best-effort read stands."""
    data = _read_process_heartbeat(journal_dir)
    if not isinstance(data, dict):
        return None
    # Respelled/case-variant duplicate identity keys beside
    # the exact ones (modes9a: {"pid": child, "p<Cyrillic-i>d":
    # twin}) make the record ambiguous evidence — the exact
    # pid match alone must not attribute the twin's phase.
    for _key in data:
        if type(_key) is str and _key not in (
                "pid", "phase", "last_beat_at", "run_id") \
                and _dotenv_canonical(_key) in (
                    "PID", "PHASE", "LAST_BEAT_AT", "RUN_ID"):
            return None
    # A present beat must be a real, non-future timestamp (small
    # clock skew only): a future-dated beat is a planted/torn
    # heartbeat, never this child's last phase.
    beat = data.get("last_beat_at")
    if beat is not None and (
            isinstance(beat, bool)
            or not isinstance(beat, (int, float))
            or beat > time.time() + 5.0 or beat < 0
            or not math.isfinite(beat)):
        return None
    if expected_pid is not None and (
            isinstance(expected_pid, bool)
            or not isinstance(expected_pid, int)
            or expected_pid <= 0):
        return None  # a claimed-but-junk pid proves nothing
    if isinstance(expected_pid, int) \
            and not isinstance(expected_pid, bool) \
            and expected_pid > 0:
        hb_pid = data.get("pid")
        if isinstance(hb_pid, bool) or not isinstance(hb_pid, int) \
                or hb_pid != expected_pid:
            return None
        if beat is None:
            return None
        if isinstance(since_wall_ts, (int, float)) \
                and not isinstance(since_wall_ts, bool) \
                and -1e11 < since_wall_ts < 1e11 \
                and math.isfinite(since_wall_ts) \
                and beat < since_wall_ts - 120.0:
            return None
    # Plain string phase only: a dict/list/number phase str()-
    # ified into the death line (newlines and all) forged
    # supervisor lines.  One line, capped.
    phase = data.get("phase")
    if not isinstance(phase, str) or not phase.strip():
        return None
    if any(c in phase for c in "\r\n\x00"):
        return None
    return _sanitize_one_line(phase.strip(), 200) or None


def _read_fresh_marker(journal_dir: Path, name: str,
                       since_wall_ts: float) -> str | None:
    """A marker file's text, ONLY when it was written during
    this child's lifetime (mtime >= child start, STRICT — a
    stale marker is NEVER honored: the R3 supervisor read
    mt5_DEATH / mt5_STOPPED with no lifetime check)."""
    if isinstance(since_wall_ts, bool) \
            or not isinstance(since_wall_ts, (int, float)) \
            or not -1e11 < since_wall_ts < 1e11 \
            or not math.isfinite(since_wall_ts):
        # mtime < NaN is False: a NaN child-start honored EVERY
        # stale marker as this child's deliberate stop and the
        # engine never restarted.
        return None
    try:
        path = Path(journal_dir) / Path(str(name)).name
        mtime = path.lstat().st_mtime
        if mtime < since_wall_ts:
            return None
        if mtime > time.time() + 5.0:
            # Future-dated marker (beyond a small clock-skew
            # allowance, a planted/touched file): it was not
            # written during this child's lifetime in any clock
            # that matters — never honored as a deliberate stop.
            return None
        # Regular file only, capped: a FIFO marker blocked the
        # supervisor in open() forever.
        raw = _read_capped_regular_file(path)
        if raw is None:
            return None
        return raw.decode("utf-8-sig", errors="replace")
    except (OSError, TypeError, ValueError):
        return None


def _marker_pid_binding_ok(text: str, expected_pid) -> bool:
    """A marker carrying an explicit pid=<n> binding is honored
    ONLY for that pid: a twin supervisor's fresh STOPPED marker
    (pid=<twin>) must not stop THIS child, and a binding that
    cannot be checked (expected pid unknown) is not honored
    either.  Unbound markers keep the lifetime rule alone."""
    # Case/spacing spellings (PID=999, pid = 999) and junk
    # values (pid=999x, pid=-1) are bindings too: ignoring one
    # honored a twin's marker as this child's deliberate stop.
    # NFKC folds fullwidth pid/equals/digits respellings; a
    # colon binding (pid:999) is a binding too.  Ignoring any
    # of them honored a twin's marker as this child's stop.
    # Homoglyph/zero-width respellings too (modes9a:
    # p<Cyrillic i>d=999 / pid<ZWSP>=999 read as unbound and
    # a twin's marker stopped this child).
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.translate(_DOTENV_CONFUSABLES)
    normalized = "".join(
        ch for ch in normalized
        if unicodedata.category(ch) != "Cf")
    bindings = re.findall(
        r"(?<![A-Za-z0-9_])pid\s*[:=]\s*([^\s]+)",
        normalized, flags=re.IGNORECASE)
    if not bindings:
        return True
    if isinstance(expected_pid, bool) \
            or not isinstance(expected_pid, int):
        return False
    return all(re.fullmatch(r"[0-9]{1,10}", b)
               and int(b) == expected_pid and int(b) > 0
               for b in bindings)


def _deliberate_stop_reason(journal_dir: Path,
                            child_start: float,
                            expected_pid=None) -> str | None:
    """Why this child's exit is a DELIBERATE stop (never
    restarted), or None.  Only markers written during THIS
    child's lifetime count — a stale marker is never honored."""
    stopped = _read_fresh_marker(journal_dir, "mt5_STOPPED",
                                 child_start)
    if stopped is not None and stopped.strip() \
            and _marker_pid_binding_ok(stopped, expected_pid):
        # An EMPTY stopped marker is a torn/planted file, not a
        # clean-stop record — never deliberate on its own.
        return ("clean stop (mt5_STOPPED): "
                f"{_sanitize_one_line(stopped.strip(), 500)}")
    death = _read_fresh_marker(journal_dir, "mt5_DEATH", child_start)
    if death is not None \
            and _marker_pid_binding_ok(death, expected_pid):
        # Anchored to the marker's own shape
        # ("<stamp> <ExcType>: <message>"): a bare substring
        # match read any death whose message merely MENTIONED
        # the kill switch as deliberate and never restarted.
        first = death.strip().splitlines()[0] if death.strip() else ""
        parts = first.split(" ", 2)
        exc_type = parts[1].rstrip(":") if len(parts) > 1 else ""
        message = parts[2] if len(parts) > 2 else ""
        if exc_type == "KeyboardInterrupt" \
                or "kill switch present" in message.lower():
            return ("deliberate stop (mt5_DEATH): "
                    f"{_sanitize_one_line(first, 500)}")
    return None


def _send_supervisor_alert(text: str) -> None:
    """Telegram alert for the supervisor (give-up, startup clear).
    Best-effort: no token/chat configured = silent no-op;
    any failure is swallowed — the alert must never kill the
    supervisor."""
    _index = _build_env_index(_stored_env())
    token = _env_text("GS_TELEGRAM_BOT_TOKEN", _index=_index)
    chat_id = _env_text("GS_TELEGRAM_CHAT_ID", _index=_index)
    if not token or any(c.isspace() or c in "/?#" for c in token) \
            or not chat_id or not re.fullmatch(
                r"-?[0-9]{1,20}", chat_id):
        return
    try:
        import urllib.parse
        import urllib.request

        data = urllib.parse.urlencode(
            {"chat_id": chat_id,
             "text": str(text)[:4000]}).encode()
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
    with contextlib.suppress(OSError, ValueError):
        import stat as _stat

        death = Path(journal_dir) / "mt5_DEATH"
        try:
            mode = os.lstat(death).st_mode
        except FileNotFoundError:
            mode = None
        if (mode is None or _stat.S_ISREG(mode)) \
                and not _ancestor_is_symlink(death):
            # No O_TRUNC at open: a hardlinked death marker is
            # its victim's other name, and truncating first
            # destroyed the victim before any check could run.
            fd = os.open(death, os.O_WRONLY | os.O_CREAT
                         | getattr(os, "O_NOFOLLOW", 0)
                         | getattr(os, "O_NONBLOCK", 0), 0o644)
            try:
                info = os.fstat(fd)
                if _stat.S_ISREG(info.st_mode) \
                        and info.st_nlink <= 1:
                    os.ftruncate(fd, 0)
                    _write_fd_all(
                        fd, f"{stamp} {text}\n".encode())
            finally:
                os.close(fd)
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
        try:
            time.sleep(0.05)
        except BaseException:  # noqa: BLE001 - never raises
            return
    with contextlib.suppress(BaseException):  # best-effort
        proc.kill()
    # Poll-verify death after the kill too: returning on an
    # unverified kill left a lingering engine trading while the
    # supervisor exited believing it dead.
    for _ in range(20):
        try:
            if proc.poll() is not None:
                return
        except BaseException:  # noqa: BLE001 - never raises
            return
        try:
            time.sleep(0.05)
        except BaseException:  # noqa: BLE001 - never raises
            return


# ---------------------------------------------------------------
# Supervisor field-clear + death snapshots (2026-12-06, rewritten
# 2026-12-07 for the started-one shape).
#
# The owner pulled 46dae80f, restarted, and the engine died at
# warmup qm_d1 AGAIN — attempts 4 and 5, exit 1, phase startup, no
# traceback, no death marker. The trace proves the shape: the death
# bypasses Python (taskkill from ANOTHER engine process).
#
# The supervisor therefore clears the field BEFORE spawning
# attempt 1 and snapshots the run_mt5.py process table on EVERY
# child death. Enumeration is PowerShell CIM JSON + wmic CSV,
# merged (a successful CIM call can still return a PARTIAL table —
# the 19:39 UTC incident — so wmic is consulted every time, not
# only when CIM fails outright), taskkill /F for the kill. Kept as
# a supervisor-scoped copy because the supervisor must never
# import engine code (importing goldenswing.execution pulls the
# whole layer in via its package __init__).
# ---------------------------------------------------------------

_ENGINE_SCRIPT = "run_mt5.py"
_PS_LIST = [
    "powershell", "-NoProfile", "-NonInteractive", "-Command",
    ("Get-CimInstance Win32_Process -Filter "
     "\"Name LIKE 'python%.exe' OR Name LIKE 'pypy%.exe' "
     "OR Name='py.exe' OR Name='pyw.exe' OR Name='py_d.exe' "
     "OR Name='pyw_d.exe'\" | "
     "Select-Object ProcessId, CreationDate, CommandLine, "
     "SessionId, ParentProcessId | "
     "ConvertTo-Json -Compress"),
]
_WMIC_LIST = [
    "wmic", "process", "where",
    ("name like 'python%.exe' or name like 'pypy%.exe' "
     "or name='py.exe' or name='pyw.exe' or name='py_d.exe' "
     "or name='pyw_d.exe'"),
    "get", ("ProcessId,CreationDate,CommandLine,SessionId,"
           "ParentProcessId"), "/FORMAT:CSV",
]
_TASKKILL = ["taskkill", "/PID", "{pid}", "/F"]
_TASKKILL_TREE = ["taskkill", "/PID", "{pid}", "/F", "/T"]
# WMI terminate through PowerShell CIM: a different API path from
# taskkill (the WMI provider, not the taskkill client). The exit
# code IS the WMI ReturnValue (0 = terminated, 2 = access denied,
# 3 = insufficient privilege); a pid already gone exits 0 — the
# presence re-check after the call is the arbiter either way.
_PS_TERMINATE = [
    "powershell", "-NoProfile", "-NonInteractive", "-Command",
    ("$p = Get-CimInstance Win32_Process -Filter "
     "\"ProcessId={pid}\"; if ($null -eq $p) { exit 0 }; "
     "exit $p.Terminate().ReturnValue"),
]

# The kill escalation ladder, in order. taskkill /F is the
# historical method; /T adds the process tree (a supervisor killed
# without /T leaves its engine child behind); WMI terminate is
# the last resort — a different API path for the refusal shape
# taskkill cannot reach (2026-12-08: pid 5780 and pid 2268 both
# refused taskkill /F three sweeps running).
_KILL_METHODS = [
    ("taskkill /F", _TASKKILL),
    ("taskkill /F /T", _TASKKILL_TREE),
    ("WMI terminate", _PS_TERMINATE),
]

# WMI Win32_Process.Terminate return values (the WMI terminate exit
# code IS the ReturnValue): 0 success, 2 access denied, 3
# insufficient privilege, 8 unknown failure, 9 path not found,
# 21 invalid parameter.
_WMI_TERMINATE_RETURN_VALUES = {
    0: "success",
    2: "Access denied",
    3: "Insufficient privilege",
    8: "Unknown failure",
    9: "Path not found",
    21: "Invalid parameter",
}

# Win32 token/process rights for the privileged kill
# (SeDebugPrivilege): TOKEN_ADJUST_PRIVILEGES|TOKEN_QUERY,
# SE_PRIVILEGE_ENABLED, PROCESS_TERMINATE, ERROR_NOT_ALL_ASSIGNED.
_TOKEN_ADJUST_PRIVILEGES = 0x20
_TOKEN_QUERY = 0x8
_SE_PRIVILEGE_ENABLED = 0x2
_PROCESS_TERMINATE = 0x1
_ERROR_NOT_ALL_ASSIGNED = 1300

_PRIVILEGED_KILL_LABEL = "privileged kill (SeDebugPrivilege)"


@dataclass
class _KillAttempt:
    """One kill method's OBSERVED result — never a guess. returncode
    None means the command itself never ran (error names why);
    stderr is the method's own words (taskkill) or the WMI
    ReturnValue's name; present_after is the table verdict after
    this method."""
    method: str
    returncode: int | None
    stderr: str
    stdout: str
    error: str
    present_after: bool

    def reason(self) -> str:
        """One plain-words line: the reason AND what it means."""
        if self.error:
            return f"{self.method}: command did not run ({self.error})"
        if self.method in ("identity-gate", "self-guard"):
            # A gate, not a kill method: the reason IS the stderr
            # text (plain words), never a returncode.
            return f"{self.method}: {self.stderr or 'skipped'}"
        if self.method == "WMI terminate" and self.returncode is not None:
            name = _WMI_TERMINATE_RETURN_VALUES.get(self.returncode)
            base = f"WMI terminate: ReturnValue {self.returncode}"
            if name:
                base += f" ({name})"
            if self.returncode == 0 and self.present_after:
                return base + " — reported success but still in the table"
            first = _first_line(self.stderr)
            return base + (f" — {first}" if first else "")
        if type(self.returncode) is int \
                and self.returncode == 0:
            if self.present_after:
                return f"{self.method}: rc=0 but still in the table"
            return f"{self.method}: rc=0, gone"
        first = _first_line(self.stderr)
        text = f"{self.method}: rc={self.returncode}"
        return text + (f" — {first}" if first else "")


@dataclass
class _KillOutcome:
    """The kill verdict for one pid: dead, the method that killed it
    (None when it died without a method taking it — already gone,
    or gone by the time the check ran), and every attempt with its
    observed reason. `tried` is the label list the journal's
    refused_methods carries. `skipped` names a kill that was never
    attempted on principle (2026-12-08 self-kill): 'self' when the
    target IS the invoking process — the clear must not report it
    killed, still, or bannered as a twin."""
    dead: bool
    method: str | None
    attempts: list[_KillAttempt]
    skipped: str | None = None

    @property
    def tried(self) -> list[str]:
        return [a.method for a in self.attempts]


def _first_line(text: str) -> str:
    """The reason in one line: taskkill's 'Reason:' line when
    present (that IS the refusal reason — 'Reason: Access is
    denied.'), else the first non-empty line.  ANSI/bidi
    format chars and credential values never ride the reason
    into the journal/alert it is quoted in."""
    first = ""
    if not isinstance(text, str):
        return ""
    for line in str.__str__(text)[:65536].splitlines():
        line = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", line)
        line = re.sub(r"\x1b.", "", line)
        line = "".join(
            ch if unicodedata.category(ch) not in
            ("Cf", "Cc", "Zl", "Zp") else " "
            for ch in line).strip()
        line = _redact_text_secrets(line)
        if not line:
            continue
        if not first:
            first = line
        if line.lower().startswith("reason:"):
            return line[:160]
    return first[:160]


def _is_access_denied(attempt: _KillAttempt) -> bool:
    """The attempt's reason is an access wall: taskkill's own words,
    or WMI ReturnValue 2/3. The reason that calls for the
    privileged kill."""
    rc = attempt.returncode
    if attempt.method == "WMI terminate" \
            and type(rc) is int and rc in (2, 3):
        return True
    stderr = attempt.stderr
    return isinstance(stderr, str) \
        and "access is denied" in str.__str__(stderr).lower()


def _run_kill_command(run, template, pid):
    """Run one kill command; returns (returncode, stdout, stderr,
    error). error is "" when the command ran; otherwise the
    exception text — the command never ran, which is a fact about
    the clear, never a refusal by the process."""
    pid = _valid_pid(pid)
    if pid is None:
        # Never interpolate an unvalidated pid into a kill /
        # PowerShell template (injection via a junk pid).
        return None, "", "", "junk pid — kill command not run"
    try:
        argv = [a.replace("{pid}", str(pid)) for a in template]
        res = run(argv)
        rc = getattr(res, "returncode", 1)
        if isinstance(rc, bool) or not isinstance(rc, int):
            rc = 1  # junk code is a failure, never rc=0 success
        else:
            rc = int.__int__(rc)
            if not -2 ** 31 <= rc < 2 ** 32:
                # A wrapped/huge code formatted into the kill
                # reason crashed on int->str limits.
                rc = 1
        def _text(value):
            if isinstance(value, bytes):
                return value[:65536].decode(
                    "utf-8", errors="replace")
            return str.__str__(value)[:65536] \
                if isinstance(value, str) else ""
        return (rc, _text(getattr(res, "stdout", "")),
                _text(getattr(res, "stderr", "")), "")
    except Exception as exc:  # noqa: BLE001 - record, never raise
        # A result whose properties raise is a command that
        # never verifiably ran, never a clear crash.
        return None, "", "", str(exc) or repr(exc)


def _terminate_process_privileged(pid: int) -> tuple[bool, str]:
    """TerminateProcess with SeDebugPrivilege enabled (Windows
    only). Returns (killed, detail). SeDebugPrivilege is held by
    Administrators (disabled by default) and, once enabled, lets
    TerminateProcess reach processes owned by other users or in
    other sessions that a plain taskkill cannot — the method the
    access-denied reason calls for. Never raises; off Windows it
    reports unavailable instead of pretending to kill."""
    if _valid_pid(pid) is None:
        # A huge pid truncated in the DWORD OpenProcess call
        # would terminate a DIFFERENT process.
        return False, "junk pid — privileged kill not run"
    if os.name != "nt":
        return False, "privileged kill is Windows-only"
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        # HANDLEs are pointer-sized; ctypes' default int
        # restype truncates them, so TerminateProcess /
        # CloseHandle could act on a different object.
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        h_token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
                kernel32.GetCurrentProcess(),
                _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY,
                ctypes.byref(h_token)):
            return False, ("cannot open own token (error "
                           f"{kernel32.GetLastError()})")
        try:
            luid = wintypes.LUID()
            if not advapi32.LookupPrivilegeValueW(
                    None, "SeDebugPrivilege", ctypes.byref(luid)):
                return False, ("SeDebugPrivilege not held (error "
                               f"{kernel32.GetLastError()})")

            class _TokenPrivileges(ctypes.Structure):
                _fields_ = [("PrivilegeCount", wintypes.DWORD),
                            ("Privileges",
                             wintypes.LUID_AND_ATTRIBUTES * 1)]

            tp = _TokenPrivileges(
                1, (wintypes.LUID_AND_ATTRIBUTES(
                    luid, _SE_PRIVILEGE_ENABLED),))
            if not advapi32.AdjustTokenPrivileges(
                    h_token, False, ctypes.byref(tp), 0, None, None):
                return False, ("cannot enable SeDebugPrivilege "
                               f"(error {kernel32.GetLastError()})")
            if kernel32.GetLastError() == _ERROR_NOT_ALL_ASSIGNED:
                return False, ("SeDebugPrivilege not assigned to "
                               "this token (error 1300)")
        finally:
            kernel32.CloseHandle(h_token)
        h_proc = kernel32.OpenProcess(_PROCESS_TERMINATE, False, pid)
        if not h_proc:
            return False, ("OpenProcess failed (error "
                           f"{kernel32.GetLastError()})")
        try:
            if kernel32.TerminateProcess(h_proc, 1):
                return True, ""
            return False, ("TerminateProcess failed (error "
                           f"{kernel32.GetLastError()})")
        finally:
            kernel32.CloseHandle(h_proc)
    except Exception as exc:  # noqa: BLE001 - never raises
        return False, f"privileged kill failed: {exc}"


# Owner lookup for a refused pid: Win32_Process.GetOwner is a
# method, not a property, so it needs its own targeted query (only
# ever run for a pid the clear could not kill — one subprocess call
# per twin, not per sweep). stdout is "DOMAIN\\user"; exit 1 = pid
# gone, 2 = owner unavailable.
_PS_OWNER = [
    "powershell", "-NoProfile", "-NonInteractive", "-Command",
    ("$p = Get-CimInstance Win32_Process -Filter "
     "\"ProcessId={pid}\"; if ($null -eq $p) { exit 1 }; "
     "$o = $p | Invoke-CimMethod -MethodName GetOwner; "
     "if ($o.ReturnValue -ne 0) { exit 2 }; "
     "Write-Output \"$($o.Domain)\\$($o.User)\""),
]


def _describe_process_owner(pid, run) -> str:
    """DOMAIN\\user owning the pid, or "" when unknown. Best-effort,
    never raises. A reply that is not a single DOMAIN\\user line
    (JSON, multi-line, braces) is not an owner — ""."""
    run = run or _default_proc_run
    pid = _valid_pid(pid)
    if pid is None:
        # Never interpolate an unvalidated pid into the
        # PowerShell template (injection via a junk pid).
        return ""
    try:
        res = run([a.replace("{pid}", str(pid)) for a in _PS_OWNER])
        rc = getattr(res, "returncode", 1)
        raw = getattr(res, "stdout", "")
    except Exception:  # noqa: BLE001 - unknown owner, never raise
        return ""
    if type(rc) is not int or rc != 0:
        return ""
    if isinstance(raw, bytes):
        raw = raw[:4096].decode("utf-8", errors="replace")
    text = raw.strip() if isinstance(raw, str) else ""
    if not text or len(text) > 200 or "\n" in text \
            or any(c in text for c in "{}[]") \
            or any(ord(c) < 32 or ord(c) == 127 for c in text):
        return ""
    # Exactly DOMAIN\user or a bare user: a reply carrying a
    # pipe/semicolon/space/bidi/smart-quote is not an owner
    # and must not forge journal fields or alert lines.
    parts = text.split("\\")
    if len(parts) > 2 or any(
            not part or part in (".", "..")
            or part != part.rstrip(".")
            or any(c in part for c in '\\/:*?"<>|; \t'
                   "\u2018\u2019\u201a\u201b\u201c\u201d")
            or any(unicodedata.category(c) == "Cf"
                   for c in part)
            for part in parts):
        return ""
    return text


@dataclass(frozen=True)
class _ProcRow:
    """One python.exe row from the process table (supervisor view).
    session_id / parent_pid are None when the source did not carry
    them (old rows, or a source that could not read them) — the
    identity checks treat None as 'unknown', never as a mismatch."""
    pid: int
    command_line: str
    created: datetime | None  # None = CreationDate unavailable
    session_id: int | None = None
    parent_pid: int | None = None


def _parse_sup_cim_datetime(raw) -> datetime | None:
    """WMI CreationDate -> aware UTC dt.  Shapes: the WMI string
    ``20261203120000.000000+120`` (offset in MINUTES east of UTC —
    applied, not ignored: on a non-UTC box every row read hours
    off and age comparisons inverted), PowerShell's
    ``/Date(<ms>)/`` (ms is already a UTC epoch; the ±HHMM suffix
    is display offset only), and ISO-8601 (PowerShell 7
    ConvertTo-Json).  None when missing/unparseable/junk-typed —
    a dateless row is still orderable by pid."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    m = re.match(r"^/Date\((-?\d+)([+-]\d{4})?\)/$", text)
    if m:
        try:
            return datetime.fromtimestamp(int(m.group(1)) / 1000,
                                          tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    m = re.match(r"^(\d{14})(?:\.(\d{1,6}))?([+-]\d{3,4})?$", text)
    if m:
        try:
            base = datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
        except ValueError:
            return None
        micros = int((m.group(2) or "0").ljust(6, "0"))
        offset_min = 0
        if m.group(3):
            offset_min = int(m.group(3))
            if not -12 * 60 <= offset_min <= 14 * 60:
                return None
        try:
            return (base.replace(microsecond=micros,
                                 tzinfo=timezone.utc)
                    - timedelta(minutes=offset_min))
        except OverflowError:
            # 9999-12-31 with a negative offset / 0001-01-01 with
            # a positive one overflows the datetime range — a
            # junk date is dateless, never an exception that
            # loses the whole table.
            return None
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _valid_pid(value) -> int | None:
    """A real pid or None, NEVER raising: bool/float/negative/
    zero junk is rejected (True read as pid 1, 123.0 as pid 123
    — kill targets manufactured from junk).  A digit string
    (wmic CSV) still parses, but ASCII digits only, length-
    capped before int(): str.isdigit() accepts '²' (int() then
    raises) and Arabic-Indic digits (int() silently converts),
    a 5000-digit string raises on int()'s digit limit, and a
    pid at/above 2**31 is outside the Win32 pid range."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        # Stored value only: an int subclass lying in __str__/
        # comparisons interpolated a different pid into the
        # kill template (win8c).
        value = int.__int__(value)
        return value if 0 < value < 2 ** 31 else None
    if isinstance(value, str):
        text = str.__str__(value).strip()
        if 0 < len(text) <= 10 and text.isascii() \
                and text.isdigit():
            pid = int(text)
            return pid if 0 < pid < 2 ** 31 else None
    return None


def _int_or_none(value) -> int | None:
    """A non-negative int field or None — a missing or unreadable
    SessionId/ParentProcessId is 'unknown', never an exception
    and never a bool/float coerced into a plausible value."""
    if isinstance(value, (bool, float)):
        return None
    if isinstance(value, int):
        value = int.__int__(value)
        return value if 0 <= value < 2 ** 31 else None
    if isinstance(value, str):
        text = str.__str__(value).strip()
        # ASCII digits only, length-capped: '²' crashed int(),
        # Arabic-Indic digits silently converted, a huge digit
        # string raised on int()'s digit limit.
        if 0 < len(text) <= 10 and text.isascii() \
                and text.isdigit():
            parsed = int(text)
            return parsed if parsed < 2 ** 31 else None
    return None


def _csv_col(header: list[str], name: str) -> int | None:
    """Index of an optional CSV column, or None when the source did
    not carry it (old wmic shapes, partial rows)."""
    try:
        return header.index(name)
    except ValueError:
        return None


def _csv_int(row: list[str], idx: int | None) -> int | None:
    """int(row[idx]) when the optional column exists and parses."""
    if idx is None or idx >= len(row):
        return None
    return _int_or_none(row[idx])


_CIM_IDENTITY_KEYS = ("ProcessId", "CommandLine", "CreationDate",
                      "SessionId", "ParentProcessId")

_IDENTITY_CONFUSABLES = str.maketrans({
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
    "ℓ": "l", "ə": "e",
    # Armenian/Cherokee confusables (config13c): a
    # countermand/secret key spelled with these letters
    # stemmed to junk beside the exact grant.
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e",
    "զ": "z", "է": "e", "ը": "e", "թ": "t", "ժ": "z",
    "ի": "i", "լ": "l", "խ": "x", "ծ": "c", "կ": "k",
    "հ": "h", "ձ": "j", "ղ": "r", "ճ": "c", "մ": "m",
    "յ": "y", "ն": "n", "շ": "s", "ո": "n", "չ": "c",
    "պ": "p", "ջ": "j", "ռ": "r", "ս": "u", "վ": "v",
    "տ": "t", "ր": "r", "ց": "g", "ւ": "w", "փ": "p",
    "ք": "q", "ֆ": "f", "Ա": "a", "Բ": "b", "Գ": "g",
    "Դ": "d", "Ե": "e", "Զ": "z", "Է": "e", "Ը": "e",
    "Թ": "t", "Ժ": "z", "Ի": "i", "Լ": "l", "Խ": "x",
    "Ծ": "c", "Կ": "k", "Հ": "h", "Ձ": "j", "Ղ": "r",
    "Ճ": "c", "Մ": "m", "Յ": "y", "Ն": "n", "Շ": "s",
    "Ո": "n", "Չ": "c", "Պ": "p", "Ջ": "j", "Ռ": "r",
    "Ս": "u", "Վ": "v", "Տ": "t", "Ր": "r", "Ց": "g",
    "Ւ": "w", "Փ": "p", "Ք": "q", "Ֆ": "f",
    "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o", "Ꭴ": "u",
    "Ꭵ": "v", "Ꭽ": "h", "Ꮃ": "w", "Ꮎ": "j", "Ꮝ": "b",
    "Ꮟ": "b", "Ꮪ": "s", "ꭰ": "d", "ꭱ": "r", "ꭲ": "i",
    "ꭳ": "o", "ꭴ": "u", "ꭵ": "v",})
_IDENTITY_LEET = str.maketrans({
    "0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
    "7": "t", "@": "a", "$": "s"})


def _identity_stem(text) -> str:
    """Alphanumeric stem with confusable/leet/fullwidth/
    separator respellings folded — the watchdog's rule: a
    fullwidth/homoglyph/padded identity key beside (or
    instead of) the exact key is ambiguous identity, never
    a silently invisible twin."""
    if type(text) is not str:
        return ""
    folded = unicodedata.normalize("NFKD", text)
    folded = folded.translate(_SMALLCAPS)
    folded = folded.translate(_IDENTITY_CONFUSABLES) \
        .translate(_IDENTITY_LEET)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn"))
    return re.sub(r"[^a-z0-9]+", "", folded.casefold())


def _respelled_identity_key(keys, known) -> bool:
    folds = {_identity_stem(k) for k in known}
    return any(
        type(k) is str and k not in known
        and _identity_stem(k) in folds for k in keys)


def _parse_cim_json_rows(text: str) -> list[_ProcRow] | None:
    """Parse ConvertTo-Json output: one object, a list, or nothing.
    A junk-pid row is skipped, never the whole table.  A row with
    RESPELLED identity keys (processid/commandline) is an
    ambiguous source — None (unknown table), never a silently
    invisible twin beside a clean-looking table (win8c, the
    watchdog's respelled-key rule)."""
    try:
        data = _loads_no_dup(
            (text or "").lstrip("\ufeff")
            if isinstance(text, str) else "")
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
        if _respelled_identity_key(row, _CIM_IDENTITY_KEYS):
            return None
        pid = _valid_pid(row.get("ProcessId"))
        if pid is None:
            continue
        cmdline = row.get("CommandLine")
        if cmdline is None:
            cmdline = ""
        if not isinstance(cmdline, str):
            # A dict/list cmdline str()-ified could contain
            # run_mt5.py and classify/kill on junk — reject row.
            continue
        out.append(_ProcRow(
            pid=pid,
            command_line=cmdline,
            created=_parse_sup_cim_datetime(row.get("CreationDate")),
            session_id=_int_or_none(row.get("SessionId")),
            parent_pid=_int_or_none(row.get("ParentProcessId"))))
    return out


def _parse_wmic_csv_rows(text: str) -> list[_ProcRow] | None:
    """Parse wmic /FORMAT:CSV output (header Node,CommandLine,
    CreationDate,ProcessId[,SessionId,ParentProcessId]; CommandLine
    may itself contain commas). SessionId/ParentProcessId are
    optional: an old wmic shape without them still parses, with
    those fields None."""
    import csv as _csv
    import io as _io

    out: list[_ProcRow] = []
    # wmic redirected output is UTF-16LE; a caller that decoded
    # it as ANSI hands us NUL-interleaved text whose header
    # matches nothing (the fallback silently read empty).
    text = (text if isinstance(text, str) else "") \
        .lstrip("\ufeff").replace("\x00", "")
    try:
        rows = list(_csv.reader(_io.StringIO(text)))
    except Exception:  # noqa: BLE001 - unparseable table = no rows
        return []
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    if _respelled_identity_key(header, _CIM_IDENTITY_KEYS):
        return None  # respelled identity header: unknown table
    if len(set(header)) != len(header):
        # A duplicated identity column: header.index picks
        # the first and the second pid/cmdline is silently
        # ignored — ambiguous table, never a clean one.
        return None
    try:
        i_pid = header.index("ProcessId")
        i_cmd = header.index("CommandLine")
        i_created = header.index("CreationDate")
    except ValueError:
        return []
    i_session = _csv_col(header, "SessionId")
    i_parent = _csv_col(header, "ParentProcessId")
    for row in rows[1:]:
        if len(row) > len(header):
            # Unquoted commas inside CommandLine shifted every
            # later column: fold the excess back into the
            # cmdline column so the tail columns realign.
            excess = len(row) - len(header)
            row = (row[:i_cmd]
                   + [",".join(row[i_cmd:i_cmd + excess + 1])]
                   + row[i_cmd + excess + 1:])
        if len(row) <= max(i_pid, i_cmd, i_created):
            continue
        pid = _valid_pid(row[i_pid])
        if pid is None:
            continue
        out.append(_ProcRow(
            pid=pid,
            command_line=str(row[i_cmd] or ""),
            created=_parse_sup_cim_datetime(row[i_created]),
            session_id=_csv_int(row, i_session),
            parent_pid=_csv_int(row, i_parent)))
    return out


def _decode_proc_output(raw: bytes) -> str:
    """Decode a Windows tool's captured output honestly.

    wmic redirected output is UTF-16LE (BOM or NUL-interleaved);
    PowerShell 5.1 writes the OEM console codepage; taskkill
    writes the ANSI codepage.  text=True decoded all of it as
    the locale (cp1252 on the box): wmic CSV arrived
    NUL-interleaved, its header matched nothing, and the wmic
    fallback table silently read EMPTY on every enumeration —
    the cross-check that exists because CIM once missed a live
    supervisor never actually saw a row.  BOM/NUL shape picks
    UTF-16, else UTF-8, else the ANSI codepage.
    """
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return raw.decode("utf-32", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    # UTF-16 without BOM: NULs sit on ONE side of each byte pair
    # (odd positions for LE, even for BE) across most pairs.
    # A raw NUL count misread short/odd samples; the pair shape
    # is the honest signal.
    sample = raw[:512]
    pairs = len(sample) // 2
    if pairs >= 2:
        # NUL parity, not pair shape: a non-ASCII cmdline
        # (CJK directory) has BOTH bytes non-zero per char,
        # so counting exactly-one-zero pairs misread the
        # UTF-16LE table as cp1252 mojibake and the script
        # path never matched this copy.  ASCII header/digits
        # still put their NULs on one side only.
        odd_nuls = sum(1 for i in range(1, len(sample), 2)
                       if sample[i] == 0)
        even_nuls = sum(1 for i in range(0, len(sample), 2)
                        if sample[i] == 0)
        if odd_nuls >= 4 and odd_nuls > even_nuls * 4:
            return raw.decode("utf-16-le", errors="replace")
        if even_nuls >= 4 and even_nuls > odd_nuls * 4:
            return raw.decode("utf-16-be", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


_SYSTEM_BINARIES = {
    "powershell": r"System32\WindowsPowerShell\v1.0"
                  r"\powershell.exe",
    "taskkill": r"System32\taskkill.exe",
    "wmic": r"System32\wbem\wmic.exe",
}


def _system_binary(name: str) -> str:
    """Absolute System32 binary for a bare system-tool name.
    CreateProcess searches the caller's directory before
    PATH: a planted taskkill.exe/powershell.exe/wmic.exe in
    the repo cwd ran with the supervisor's authority during
    the field-clear.  Junk/missing SystemRoot falls back to
    the explicit .exe name, never a PATHEXT shim."""
    stem = name.casefold()
    for suffix in (".exe", ".bat", ".cmd", ".com"):
        if stem.endswith(suffix):
            stem = stem[:-len(suffix)]
            break
    relative = _SYSTEM_BINARIES.get(stem)
    if relative is None:
        return name
    _index = _build_env_index(_stored_env())
    for var in ("SYSTEMROOT", "WINDIR"):
        value, amb = _env_lookup_index(_index, var)
        if amb or type(value) is not str:
            continue
        root = value.strip().strip('"').rstrip("\\/")
        if re.fullmatch(r"[A-Za-z]:\\[^\\/:*?\"<>|]+"
                        r"(?:\\[^\\/:*?\"<>|]+)*", root) \
                and _validated_journal_value(root) == root \
                and not any(comp in (".", "..") for comp in
                            root.split("\\")):
            # C:\Windows\..\evil disguises a different root
            # (scripts10c).
            return root + "\\" + relative
    if os.name == "nt":
        # feed11c: bare taskkill.exe/powershell.exe fallback
        # resolves in the caller's directory first on
        # Windows; ask the kernel for the real root instead.
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(32768)
            n = ctypes.windll.kernel32.GetSystemWindowsDirectoryW(
                buf, len(buf))
            root = buf.value.rstrip("\\/") \
                if 0 < n < len(buf) else ""
            if re.fullmatch(
                    r"[A-Za-z]:\\[^\\/:*?\"<>|]+"
                    r"(?:\\[^\\/:*?\"<>|]+)*", root) \
                    and _validated_journal_value(root) == root:
                return root + "\\" + relative
        except Exception:  # noqa: BLE001,S110 - fall through
            pass
    return stem + ".exe"


def _default_proc_run(argv: list[str]):
    argv = list(argv)
    if argv and type(argv[0]) is str \
            and "/" not in argv[0] and "\\" not in argv[0]:
        argv[0] = _system_binary(argv[0])
    res = subprocess.run(
        argv, capture_output=True, timeout=30, check=False,
        # Sanitized env: PSModulePath/PATH planting must not
        # redirect the cmdlets or the binary resolution.
        env=_sanitize_spawn_env(None))
    return subprocess.CompletedProcess(
        argv, res.returncode,
        stdout=_decode_proc_output(res.stdout or b""),
        stderr=_decode_proc_output(res.stderr or b""))


def _fill_row(primary: _ProcRow, secondary: _ProcRow) -> _ProcRow:
    """Field-wise fill: primary's present fields win, its empty
    fields take secondary's (a CIM row with no cmdline/date and
    a wmic row with both is ONE fully-identified row, not a
    dateless primary shadowing the evidence)."""
    p_cmd = primary.command_line if isinstance(
        primary.command_line, str) else ""
    s_cmd = secondary.command_line if isinstance(
        secondary.command_line, str) else ""
    if p_cmd.strip() and s_cmd.strip() and p_cmd != s_cmd:
        # Sources disagree on what this pid IS (pid reuse between
        # the two enumerations): the pid is UNKNOWN — blank and
        # dateless, never identified, never killable.  Primary-
        # wins kept a dated own-copy identity while the other
        # source said the pid was a stranger (win8c).
        return _ProcRow(pid=primary.pid, command_line="",
                        created=None, session_id=None,
                        parent_pid=None)
    if p_cmd.strip() and s_cmd.strip() \
            and primary.created is not None \
            and secondary.created is not None \
            and not _same_start_time(primary.created,
                                     secondary.created):
        # Same cmdline, sources disagree on when this pid was
        # born by more than precision skew: two incarnations
        # of a reused pid.  Keeping either date dates the
        # other incarnation into a killable identity — the
        # merged row is dateless and unidentified.
        return _ProcRow(pid=primary.pid,
                        command_line=p_cmd or s_cmd,
                        created=None, session_id=None,
                        parent_pid=None)
    if not p_cmd.strip() and s_cmd.strip():
        # Cmdline comes from secondary: its date/session/parent
        # are that incarnation's; primary's fields may belong to
        # a previous holder of the pid.
        return _ProcRow(
            pid=primary.pid, command_line=s_cmd,
            created=secondary.created,
            session_id=secondary.session_id,
            parent_pid=secondary.parent_pid)
    if p_cmd.strip() and not s_cmd.strip():
        # Mirror image: the blank secondary row may be a
        # reused pid whose cmdline could not be read.  Its
        # date/session/parent are NOT evidence about the
        # primary cmdline's incarnation — filling them dated
        # a dateless cmdline into a killable identity, or
        # placed it in the stranger's session.
        return _ProcRow(
            pid=primary.pid, command_line=p_cmd,
            created=primary.created,
            session_id=primary.session_id,
            parent_pid=primary.parent_pid)
    def _agree(a, b):
        # A field both sources carry but disagree on is
        # unknown, never whichever source came first.
        if a is not None and b is not None and a != b:
            return None
        return a if a is not None else b

    return _ProcRow(
        pid=primary.pid,
        command_line=p_cmd,
        created=primary.created if primary.created is not None
        else secondary.created,
        session_id=_agree(primary.session_id,
                          secondary.session_id),
        parent_pid=_agree(primary.parent_pid,
                          secondary.parent_pid))


def _merge_proc_rows(primary, secondary):
    """Union of two process tables by pid: primary wins on
    conflicts, empty primary fields fill from secondary; a row
    only in secondary still counts.  Duplicate pids WITHIN one
    source fold the same way, so the fuller row survives instead
    of whichever came last.  A row a source MISSES is not a row
    that does not exist — the 19:39 UTC incident's CIM table
    missed an 8h-old supervisor wmic saw, so the union is the
    table every decision runs on."""
    by_pid: dict[int, _ProcRow] = {}
    for source in (primary, secondary):
        for row in source or []:
            if not isinstance(row, _ProcRow) \
                    or _valid_pid(row.pid) is None:
                continue
            existing = by_pid.get(row.pid)
            by_pid[row.pid] = row if existing is None \
                else _fill_row(existing, row)
    return sorted(by_pid.values(), key=lambda r: r.pid)


def _rc_label(rc) -> str:
    """Exit code for a degraded-table reason, bounded: a
    5000-digit junk rc formatted with !r crashed on int->str
    limits inside the enumeration it was naming."""
    if type(rc) is int and -2 ** 31 <= rc < 2 ** 32:
        return str(rc)
    return "unreadable"


def _stderr_text(res) -> str:
    value = getattr(res, "stderr", "")
    if isinstance(value, bytes):
        value = value[:65536].decode("utf-8", errors="replace")
    return value.strip() if isinstance(value, str) else "junk"


def _list_wmic_processes(run):
    """wmic CSV rows only, or ([], reason). Best-effort: a dead
    wmic is an empty table, never an exception."""
    try:
        res = run(_WMIC_LIST)
        procs = _parse_wmic_csv_rows(getattr(res, "stdout", "") or "")
        if procs is None:
            return [], ("wmic enumeration degraded "
                        "(respelled identity header)")
        rc = getattr(res, "returncode", 1)
        if type(rc) is int and rc == 0 and not _stderr_text(res):
            return procs, ""
        if procs:
            # Rows AND a failure (or stderr at rc 0 — a partial
            # table): named degraded — the rows count, the
            # absence of a row proves nothing.
            return procs, ("wmic enumeration degraded "
                           f"(rc={_rc_label(rc)})")
    except Exception as exc:  # noqa: BLE001 - report, never raise
        return [], f"wmic enumeration failed: {exc}"
    # rc!=0 with no rows: wmic answered unavailable (absent/
    # deprecated on modern Windows) — the documented CIM-only
    # shape, not a partial table.  An exception (spawn failure)
    # or rows+failure above stays degraded/partial.
    return [], ""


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
        if cim is None:
            # Ambiguous identity keys: the CIM table is UNKNOWN,
            # never clean — wmic rows still count, absence of a
            # row in CIM proves nothing (win8c).
            errors.append("powershell enumeration degraded "
                          "(respelled identity keys)")
            cim = []
        rows = cim
        # rc!=0 WITH rows: degraded/partial.  rc!=0 with no
        # rows: answered unavailable, like wmic — single-source
        # table, not partial.  A bool/float rc (False == 0) is
        # not a success code.
        rc = getattr(res, "returncode", 1)
        if cim and (not (type(rc) is int and rc == 0)
                    or _stderr_text(res)):
            # Rows + stderr at rc 0 is a partial CIM table:
            # the missing row may be the live twin.
            errors.append(
                "powershell enumeration degraded "
                f"(rc={_rc_label(rc)})")
    except Exception as exc:  # noqa: BLE001 - fall through to wmic
        errors.append(f"powershell enumeration failed: {exc}")
    wmic_rows, wmic_err = _list_wmic_processes(run)
    if wmic_err:
        errors.append(wmic_err)
    rows = _merge_proc_rows(rows, wmic_rows)
    # Partial scan: rows from one source with the other down is
    # a DEGRADED table — return the rows AND the error, so a
    # missing row reads 'unknown', never 'gone/dead'.  Masking
    # the error whenever any row came back declared live twins
    # dead on a half-table.
    if rows:
        return rows, ("; ".join(errors) if errors else "")
    if errors:
        return [], "; ".join(errors)
    return [], ("powershell enumeration returned nothing usable; "
                "wmic fallback returned nothing usable")


def _same_start_time(a, b) -> bool:
    """Same process start, allowing WMI/CIM precision skew: CIM
    /Date(ms)/ is millisecond-precise, wmic is microsecond-precise,
    so the same process can differ by sub-second truncation across
    enumerations when one source misses a row. A genuinely different
    start (pid reuse) is minutes apart, never sub-second. A missing
    start time (dateless row) proves NOTHING: not the same start."""
    if a is None or b is None:
        return False
    try:
        return abs((a - b).total_seconds()) <= 1.0
    except (TypeError, AttributeError):
        return False


def _row_identified(row) -> bool:
    """A row proven to be THIS copy's run_mt5.py, dated: executed
    script token resolving to this file, a fate, and a
    CreationDate.  Dateless/empty/foreign/editor rows are never
    identified, hence never match-to-kill."""
    if not isinstance(row, _ProcRow) or row.created is None:
        return False
    if _row_fate(row) is None:
        return False
    try:
        return _row_is_own_copy(row, Path(__file__).resolve())
    except (OSError, RuntimeError):
        return False


def _verify_row_identity(pid, run, expected=None) -> str:
    """Pre-kill identity gate (2026-12-08 self-kill): a FRESH
    enumeration must still show this pid as the SAME live run_mt5.py
    row (cmdline + start time). Returns 'match', 'gone' (the pid is
    dead, or reused by another process / a different run_mt5.py
    start), or 'unknown' (identity unverifiable). A kill fires
    only on 'match': expected-None, a dateless/empty expected or
    fresh row, and a foreign-copy row NEVER match — identity
    that cannot be proven is never killed blind."""
    verdict, _rows = _verify_row_identity_rows(pid, run, expected)
    return verdict


def _verify_row_identity_rows(pid, run, expected=None):
    """_verify_row_identity plus the fresh rows it judged on, so
    the kill ladder can recheck the ancestor set on the SAME
    enumeration that verified identity (no extra scan, no stale
    ancestor set)."""
    pid = _valid_pid(pid)
    if pid is None or not isinstance(expected, _ProcRow) \
            or expected.pid != pid or not _row_identified(expected):
        return "unknown", []
    rows, err = _list_python_processes(run)
    if not rows and err:
        return "unknown", rows
    for row in rows:
        if row.pid != pid:
            continue
        if not isinstance(row.command_line, str) \
                or not row.command_line.strip() \
                or row.created is None:
            return "unknown", rows  # dateless fresh row: unproven
        if not _row_identified(row):
            return "gone", rows  # reused: other / foreign copy
        if _row_fate(row) != _row_fate(expected):
            return "gone", rows  # different fate: different start
        if not _same_start_time(expected.created, row.created):
            return "gone", rows  # pid reused by a different start
        if expected.session_id is not None \
                and row.session_id is not None \
                and expected.session_id != row.session_id:
            return "gone", rows  # reused in another session
        if expected.parent_pid is not None \
                and row.parent_pid is not None \
                and expected.parent_pid != row.parent_pid:
            return "gone", rows  # reused under another parent
        return "match", rows
    # Pid unseen: on a partial/degraded table that proves
    # nothing — 'unknown', never 'gone'.
    return ("unknown" if err else "gone"), rows


def _pid_still_present(pid, run, expected=None) -> bool:
    """True when the pid is in the CIM table OR the wmic table AND
    is still the process we tried to kill. A kill is only 'verified
    gone' when NEITHER source shows it — one source can miss a live
    process (the 19:39 UTC partial table), so a CIM-only absence
    is not proof of death. When `expected` (the enumerated row) is
    given, the match is by IDENTITY, not pid alone: a row with a
    different cmdline or a different (dated) start time is a
    DIFFERENT process that reused the pid — the original is gone.
    An unreadable table (no rows + an error) is UNKNOWN, never
    dead: a broken enumeration must not declare a live twin
    killed."""
    pid = _valid_pid(pid)
    if pid is None:
        return False
    rows, err = _list_python_processes(run)
    if not rows and err:
        return True
    for row in rows:
        if row.pid != pid:
            continue
        if expected is None:
            return True
        if not _row_identified(expected):
            return True  # identity unproven: never declare dead
        if not isinstance(row.command_line, str) \
                or not row.command_line.strip() \
                or row.created is None:
            return True  # empty/dateless: unknown counts present
        # Pid reused (foreign copy / different fate / different
        # start / session / parent): original proven gone.
        return bool(
            _row_identified(row)
            and _row_fate(row) == _row_fate(expected)
            and _same_start_time(expected.created, row.created)
            and (expected.session_id is None
                 or row.session_id is None
                 or expected.session_id == row.session_id)
            and (expected.parent_pid is None
                 or row.parent_pid is None
                 or expected.parent_pid == row.parent_pid))
    # Unseen on a partial/degraded table is unknown, not dead.
    return bool(err)


def _terminate_pid_escalated(pid, run, expected=None,
                             privileged_kill=None):
    """Kill ONE pid through the escalation ladder, verifying by
    re-enumeration after every method — and mapping each refusal
    REASON to the action it calls for. Returns a _KillOutcome:
    dead, the method that killed it (None when it died without a
    method taking it — already gone), and every attempt with its
    observed reason. Never raises.

    The reason map (2026-12-08, pid 6140):
    - the kill command itself never ran (run None / exception) ->
      the runner is defaulted HERE so the command executes; an
      attempt that still cannot run records its error and is never
      reported as a refusal;
    - access denied (taskkill stderr / WMI ReturnValue 2/3) ->
      after the subprocess ladder, the privileged kill
      (SeDebugPrivilege TerminateProcess) — the method that works
      at that level;
    - no such process / stale pid -> the identity re-check resolves
      it dead (the check, not a fourth method);
    - reported success but still in the table -> escalate; the
      outcome names it stuck, never 'refused'.
    A zero returncode is not proof of death, only the table is."""
    run = run or _default_proc_run
    privileged_kill = privileged_kill or _terminate_process_privileged
    pid = _valid_pid(pid)
    if pid is None:
        return _KillOutcome(
            False, None,
            [_KillAttempt("identity-gate", None,
                          "junk pid — identity unverifiable, "
                          "not killing blind", "", "", True)],
            skipped="invalid")
    # Self-guard (2026-12-08 self-kill): the killer NEVER kills the
    # invoking process, no matter what list it was handed. The
    # caller's filter excludes own pid; this is the backstop — a
    # kill command for our own pid must not run at all.
    if pid == os.getpid():
        return _KillOutcome(
            False, None,
            [_KillAttempt("self-guard", None,
                          "target is the invoking process — never "
                          "killed", "", "", True)],
            skipped="self")
    # Identity gate (2026-12-08 ghost kill): the pid is killed only
    # when a FRESH enumeration still shows the SAME live run_mt5.py
    # row (cmdline + start time). A pid that died or was reused
    # between the sweep enumeration and the kill is not a target —
    # killing it would kill a ghost (or a stranger holding a reused
    # pid). A table that cannot be read cannot verify identity, so
    # the kill does not run — never kill blind.
    if expected is None:
        # No expected row handed in: establish identity from a
        # fresh enumeration first, then let the gate re-verify
        # it on another.  A dateless/empty/foreign fresh row
        # establishes nothing and is never killed.
        rows, err = _list_python_processes(run)
        fresh = next((r for r in rows if r.pid == pid), None)
        if fresh is None and not err:
            return _KillOutcome(
                True, None,
                [_KillAttempt("identity-gate", None,
                              "pid is no longer the enumerated "
                              "run_mt5.py row (dead or reused) — "
                              "not killed", "", "", False)])
        if fresh is not None and _row_identified(fresh):
            expected = fresh
        elif fresh is not None and isinstance(
                fresh.command_line, str) \
                and fresh.command_line.strip() \
                and fresh.created is not None:
            # Dated row, but not this copy's executed run_mt5.py:
            # the pid was reused — the original is gone.
            return _KillOutcome(
                True, None,
                [_KillAttempt("identity-gate", None,
                              "pid is no longer the enumerated "
                              "run_mt5.py row (dead or reused) — "
                              "not killed", "", "", False)])
    def _gate_outcome(gate, rows, attempts):
        """Outcome when the (re-)verified gate forbids killing,
        else None.  Ancestor recheck rides the same fresh
        enumeration: a parent that only appears in THIS table is
        self-family, never a target."""
        if pid in _ancestor_pids(rows, os.getpid()):
            return _KillOutcome(
                False, None,
                attempts + [_KillAttempt(
                    "identity-gate", None,
                    "ancestor of this start — never killed",
                    "", "", True)],
                skipped="ancestor")
        if gate == "gone":
            return _KillOutcome(
                True, None,
                attempts + [_KillAttempt(
                    "identity-gate", None,
                    "pid is no longer the enumerated "
                    "run_mt5.py row (dead or reused) — "
                    "not killed", "", "", False)])
        if gate == "unknown":
            # Post-kill: a method already reported success and
            # the pid is unseen in the fresh table — death is
            # accepted even when the table is partial (wmic
            # down on modern Windows is the normal shape; the
            # pre-kill gate above stays unknown/not-blind).
            if attempts and attempts[-1].returncode == 0 \
                    and all(r.pid != pid for r in rows):
                return _KillOutcome(True, attempts[-1].method,
                                    attempts)
            return _KillOutcome(
                False, None,
                attempts + [_KillAttempt(
                    "identity-gate", None,
                    "identity unverifiable (process table "
                    "unreadable, or row dateless/empty/"
                    "foreign) — not killing blind",
                    "", "", True)])
        return None

    gate, gate_rows = _verify_row_identity_rows(pid, run, expected)
    blocked = _gate_outcome(gate, gate_rows, [])
    if blocked is not None:
        return blocked
    attempts: list[_KillAttempt] = []
    for label, template in _KILL_METHODS:
        if attempts:
            # Re-verify identity (and ancestry) before EACH
            # further method: the presence check after the last
            # method is already stale — the pid may have died
            # and been reused in between, and the next method
            # would kill the stranger holding it.
            gate, gate_rows = _verify_row_identity_rows(
                pid, run, expected)
            blocked = _gate_outcome(gate, gate_rows, attempts)
            if blocked is not None:
                return blocked
        rc, stdout, stderr, error = _run_kill_command(run, template, pid)
        present = _pid_still_present(pid, run, expected)
        attempts.append(_KillAttempt(label, rc, stderr, stdout, error,
                                    present))
        if not present:
            return _KillOutcome(True, label if rc == 0 else None,
                                attempts)
    if any(_is_access_denied(a) for a in attempts):
        gate, gate_rows = _verify_row_identity_rows(pid, run, expected)
        blocked = _gate_outcome(gate, gate_rows, attempts)
        if blocked is not None:
            return blocked
        try:
            killed, detail = privileged_kill(pid)
            # A truthy string ("false") is not a kill report.
            killed = killed is True
            if not isinstance(detail, str):
                detail = str(detail)
        except Exception as exc:  # noqa: BLE001 - record, never raise
            killed, detail = False, str(exc) or repr(exc)
        if killed:
            present = _pid_still_present(pid, run, expected)
            attempts.append(_KillAttempt(
                _PRIVILEGED_KILL_LABEL, 0, "", "", "", present))
        else:
            present = _pid_still_present(pid, run, expected)
            attempts.append(_KillAttempt(
                _PRIVILEGED_KILL_LABEL, 1, detail, "", "", present))
        if not present:
            return _KillOutcome(
                True,
                _PRIVILEGED_KILL_LABEL if killed else None, attempts)
    return _KillOutcome(False, None, attempts)


def _terminate_pids(pids, run, expected_rows=None,
                    privileged_kill=None) -> tuple[list[int], list[int]]:
    """taskkill each pid, verified gone by re-enumeration.
    Returns (killed, still_present). Never raises: a refused kill
    is a still-present entry, never an exception. Each pid is
    killed through the escalation ladder (taskkill /F, then
    taskkill /F /T, then WMI terminate, then the reason-gated
    privileged kill) — see _terminate_pid_escalated.
    `expected_rows` maps pid -> the enumerated row, so the
    presence check verifies identity, not pid alone."""
    killed: list[int] = []
    still: list[int] = []
    if not isinstance(expected_rows, dict):
        expected_rows = {}
    # Junk never raises and never becomes a target: bool is not
    # pid 1, floats/strings-of-junk/None/zero/negative drop, a
    # bare string/dict container is not a pid list, duplicates
    # kill once.
    if isinstance(pids, (str, bytes, dict)) or pids is None:
        return killed, still
    try:
        raw_pids = list(pids)
    except TypeError:
        return killed, still
    valid = sorted({pid for pid in (_valid_pid(p) for p in raw_pids)
                    if pid is not None})
    for pid in valid:
        if pid == os.getpid():
            continue  # self-guard (2026-12-08 self-kill)
        try:
            outcome = _terminate_pid_escalated(
                pid, run, expected_rows.get(pid), privileged_kill)
        except Exception:  # noqa: BLE001 - never raises
            still.append(pid)
            continue
        if outcome.dead:
            killed.append(pid)
        else:
            still.append(pid)
    return killed, still


def _cmdline_tokens(cmdline) -> list[str]:
    """CommandLineToArgvW tokens — the SAME grammar the
    autostart watchdog tokenizes with, so both classify one
    cmdline one way: double-quoted spans keep a path with
    spaces whole and CONCATENATE with adjacent unquoted text
    ("script"--detach is ONE unopenable token), backslash runs
    escape a following quote, and single quotes are literal
    characters (python cannot open 'C:\\...').  The old regex
    stripped single quotes and split quoted spans from their
    neighbours, reading both ghosts as a live twin (win8c)."""
    if not isinstance(cmdline, str):
        return []
    tokens = []
    cur: list[str] = []
    in_quotes = False
    started = False
    i = 0
    text = str.__str__(cmdline)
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


_SECRET_NAME_RE = re.compile(
    r"(?i)password|passphrase|passkey|passwd|pwd|token"
    r"|secret|api[-_]?key|otp|mnemonic|credential"
    r"|private[-_]?key|access[-_]?(?:key|token)"
    r"|session|cookie|auth"
    # Plain secret synonyms (config11c, mirror of
    # autostart_lib).
    r"|pin|pass[-_]?code|verification|recovery|backup"
    r"|login[-_]?code|security[-_]?code|2fa|mfa|totp|jwt"
    r"|signing|encryption|master[-_]?key|salt|wallet|seed"
    r"|magic[-_]?link|one[-_]?time|private|keyfile|keystore"
    r"|account[-_]?(?:number|id)|mt5[-_]?account|bearer"
    r"|proxy")
_SECRET_STEMS = frozenset({
    "password", "passphrase", "passkey", "passwd", "pwd",
    "token", "secret", "apikey", "otp", "mnemonic",
    "credential", "privatekey", "session", "cookie",
    "auth", "authorization",
    "pin", "passcode", "verification", "recovery",
    "backup", "logincode", "securitycode", "mfa", "totp",
    "jwt", "signing", "encryption", "masterkey", "salt",
    "wallet", "seed", "magiclink", "onetime", "private",
    "keyfile", "keystore", "accountnumber", "mt5account",
    "bearer", "proxy", "credentials",
    "skeletonkey", "rootaccess", "godmode"})

_HONEST_STEMS = frozenset({
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "stoploss", "sessionopen",
    "sessionclose", "sessionrange", "passrate",
    "pwdindex"})


def _is_secret_name(name: str) -> bool:
    # Honest diagnostic names (config12c) survive whole:
    # pin_bar / token_count / fencing_token / sweep_index /
    # session_open / margin_* / currency_* are evidence,
    # not credentials, despite the secret substring.
    stem = _env_stem(name.strip("-\"'"))
    if stem in _HONEST_STEMS or stem.startswith(
            ("margin", "currency")):
        return False
    if _SECRET_NAME_RE.search(name.translate(_SMALLCAPS)):
        return True
    return any(secret in stem
               for stem in _decoded_stems(
                   name.strip("-\"\'"))
               for secret in _SECRET_STEMS)


def _redact_cmdline(cmdline) -> str:
    """Cmdline safe for log/journal/alert (modes9a): a
    --supervisor-token value (or any password/token/secret
    flag value or KEY=value assignment) rode raw cmdlines
    into mt5_SUPERVISOR.log, journal records and the Telegram
    LIVE TWIN alert.  Mode flags stay visible — a following
    known mode flag is never the secret value, so
    --supervisor-token --allow-live still shows live armed."""
    if type(cmdline) is str:
        cmdline = _redact_encoded_secret_spans(
            cmdline, "<redacted>")
        # Bare pass/pwd + metric secret (config15c).
        cmdline = re.sub(
            r"(?i)\b(pass_rate|pwd_index|token_count"
            r"|fencing_token)(\s*[:=]\s*)(?![0-9])\S{8,}",
            r"\1\2<redacted>", cmdline)
        cmdline = re.sub(
            r"(?i)\b(pass|pwd)\s*[./:;|]\s*\S+",
            r"\1=<redacted>", cmdline)
    tokens = _cmdline_tokens(cmdline)
    out: list[str] = []
    redact_next = 0
    # Plain-phrase secret (config12c): "my password is <s>",
    # "the token for the bot is <s>" split across argv
    # tokens leaked whole — a bare secret word arms a
    # short filler/copula window and the first real value
    # token after it redacts.  Honest counters (token
    # count) abort the window.
    _phrase_words = frozenset({
        "password", "token", "secret", "cookie",
        "passcode", "credentials", "credential", "proxy",
        "auth", "api", "session", "passphrase"})
    _filler = frozenset({
        "is", "was", "are", "were", "equals", "for",
        "the", "bot", "phrase", "header", "cookie",
        "key", "access", "login", "mt5", "telegram",
        "dashboard", "a", "an",
        # A second secret word extends the window
        # ("proxy password is <s>"), never fills it.
        "password", "token", "secret", "passcode",
        "credentials", "credential", "proxy", "auth",
        "api", "session", "passphrase"})
    _abort = frozenset({
        "count", "bar", "index", "total", "open",
        "close", "range", "targets"})
    phrase_pending = 0
    for tok in tokens:
        if phrase_pending:
            word = _env_stem(tok.strip("\"'.,:;"))
            if word in _filler and phrase_pending > 1:
                phrase_pending -= 1
                out.append(tok)
                continue
            phrase_pending = 0
            if word not in _abort \
                    and not tok.startswith("--") \
                    and not (word.isdigit()
                             and len(word) <= 6):
                out.append("<redacted>")
                continue
        if redact_next:
            redact_next -= 1
            if _supervisor_token_consumes(tok):
                out.append("<redacted>")
                continue
        if _encoded_secret_token(tok.strip("\"'.,:;")):
            out.append("<redacted>")
            continue
        if tok.startswith("-") and len(tok) > 1:
            name, eq, _val = tok.lstrip("-").partition("=")
            if _is_secret_name(name):
                if eq:
                    out.append(f"{tok.split('=', 1)[0]}="
                               "<redacted>")
                else:
                    out.append(tok)
                    redact_next = 1
                continue
        m = re.match(r"^([^=\s]{1,80})=(.*)$",
                     tok, flags=re.DOTALL)
        if m and _is_secret_name(m.group(1)):
            out.append(f"{m.group(1)}=<redacted>")
            continue
        if re.fullmatch(r"(?i)\"?[A-Za-z0-9_.-]*"
                        r"(?:password|passphrase|token|secret)"
                        r"[A-Za-z0-9_.-]*\"?\s*:", tok):
            # JSON-quoted secret name: value is next token.
            out.append(tok)
            redact_next = 1
            continue
        if re.fullmatch(r"(?i)authorization[:=]?", tok):
            # Authorization: <scheme> <credential> — both
            # next argv items, any scheme (config10c).
            out.append(tok)
            redact_next = 2
            continue
        if tok.casefold() in ("bearer", "basic", "digest",
                              "negotiate") \
                or re.fullmatch(
                    r"(?i)authorization[:=]\S+", tok):
            out.append(tok)
            redact_next = 1
            continue
        if _encoded_secret_token(tok.strip("\"'.,:;")):
            out.append("<redacted>")
            continue
        if _env_stem(tok.strip("\"'.,:;")) \
                in _phrase_words:
            phrase_pending = 7
        # URL userinfo (https://user:pass@host) is a
        # credential riding an ordinary argument.
        tok = re.sub(r"(://[^/\s:@]+):[^/\s@]+@",
                     r"\1:<redacted>@", tok)
        out.append(f'"{tok}"' if (" " in tok or "\t" in tok)
                   else tok)
    return " ".join(out)


def _basename(token: str) -> str:
    # Windows strips trailing dots/spaces from a path component:
    # run_mt5.py. and "run_mt5.py " ARE run_mt5.py to the loader.
    return token.replace("\\", "/").rsplit("/", 1)[-1] \
        .split(":", 1)[0].rstrip(". ").lower()


def _script_token_plausible(token: str) -> bool:
    """A script token a loader could open (win8c): a colon in
    a non-final component that is not a drive letter is a
    concatenated ghost (python.exe"C:\\... tokenizes to
    python.exeC:\\... whose basename is run_mt5.py), and a
    quote can never ride a Windows filename."""
    if '"' in token:
        return False
    parts = token.replace("\\", "/").split("/")
    for idx, part in enumerate(parts[:-1]):
        if ":" not in part \
                or re.fullmatch(r"[A-Za-z]:", part) \
                or re.fullmatch(r"\[[0-9A-Fa-f:.]+\]", part):
            continue
        # Drive-relative C:gs\... is a real (relative) start
        # shape; python.exeC:\... is the concatenated ghost.
        if idx == 0 and re.fullmatch(r"[A-Za-z]:[^:]*", part):
            continue
        return False
    return True


def _executed_script(cmdline) -> tuple[str, int] | None:
    """(script token, token index) when run_mt5.py is the
    EXECUTED script: a Python interpreter (or the script itself)
    whose script argument is run_mt5.py.  run_mt5.py merely
    MENTIONED — an editor opening it, pytest collecting it,
    another script taking it as an argument — is not a
    supervisor/engine row and never a kill target.  Interpreter
    flags before the script (-u, -X utf8, ...) are skipped;
    -m/-c execute a module/code, not this script."""
    tokens = _cmdline_tokens(cmdline)
    if not tokens:
        return None
    if _basename(tokens[0]) == _ENGINE_SCRIPT \
            and _script_token_plausible(tokens[0]):
        return tokens[0], 0
    exe = _basename(tokens[0])
    if not re.fullmatch(
            r"(?:pythonw?|pyw?|pypyw?)"
            r"(?:\d+(?:\.\d+)?(?:td|t|_d|d)?|_d)?(?:\.exe)?",
            exe):
        return None
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            i += 1
            break
        if not token.startswith("-") or token == "-":
            break
        if exe in ("py", "py.exe", "pyw", "pyw.exe", "py_d",
                   "py_d.exe", "pyw_d", "pyw_d.exe") \
                and re.fullmatch(
                r"-[1-9]\d*(?:\.\d+)?(?:-\d+)?|-(?:32|64)|-V:.+",
                token):
            # py launcher version selector: py -3 / -3.12 /
            # -3.12-64 script — the selector is not the script.
            i += 1
            continue
        if token.startswith("--check-hash-based-pycs"):
            i += 1 if "=" in token else 2
            continue
        if token in ("-h", "--help", "-V", "--version"):
            return None
        # Short-option cluster: -m/-c take the rest as their
        # argument (module/code, not a script); -X/-W take a
        # value (attached or next token); the rest are flags.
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
    if i >= len(tokens):
        return None
    if _basename(tokens[i]) != _ENGINE_SCRIPT \
            or not _script_token_plausible(tokens[i]):
        return None
    return tokens[i], i


def _script_path_from_cmdline(cmdline: str) -> str | None:
    """The EXECUTED run_mt5.py script-path token, or None."""
    executed = _executed_script(cmdline)
    return executed[0] if executed else None


def _is_absolute_script_token(token: str) -> bool:
    """Absolute in either spelling: POSIX /..., Windows drive
    C:\\... or C:/..., UNC \\\\server\\share\\....  A drive-relative
    C:foo and a plain relative scripts/run_mt5.py are NOT.
    On Windows a single-slash /gs/... token is rooted on the
    row's current drive — copy unproven, never absolute
    (scripts10c)."""
    if re.match(r"^(?:[A-Za-z]:[\\/]|\\\\|//)", token):
        return True
    return os.name != "nt" and token.startswith("/")


def _canonical_script_path(value) -> str:
    """Lexically canonical path string for identity comparison:
    separators unified, '.' components dropped, '..' folded,
    trailing dots/spaces stripped per component (Windows does),
    case-folded (Windows paths compare case-insensitively —
    C:\\GS\\RUN_MT5.PY is this copy)."""
    text = str(value).replace("\\", "/")
    # Extended-length / device prefixes (\\?\C:\..., \\.\C:\...)
    # name the same file: without dropping them the same copy
    # read as foreign and was never cleared (duplicate trader).
    for prefix in ("//?/unc/", "//./unc/"):
        if text.lower().startswith(prefix):
            text = "//" + text[len(prefix):]
            break
    else:
        for prefix in ("//?/", "//./"):
            if text.lower().startswith(prefix):
                text = text[len(prefix):]
                break
    # Admin-share spelling of a local drive (\\localhost\C$\gs)
    # is this checkout, not a foreign copy.
    # Whole 127/8 is loopback, as are the IPv4-mapped and
    # expanded IPv6 spellings and localhost.localdomain — the
    # watchdog's grammar (win8c): each read as a foreign copy
    # here while the watchdog read the same twin as ours, so
    # the manual clear never cleared it.  An invalid octet
    # (127.999...) is a DNS name and stays foreign.
    m = re.match(
        r"^//(localhost(?:\.localdomain)?|ip6-localhost|"
        r"127(?:\.\d{1,3}){3}|127\.1|0\.0\.0\.0|"
        r"\[::1\]|\[::ffff:127(?:\.\d{1,3}){3}\]|"
        r"\[0(?::0){6}:1\])/([A-Za-z])\$(/.*)?$",
        text, flags=re.IGNORECASE)
    if m and all(int(o) <= 255 for o in
                 re.findall(r"127\.(\d{1,3})\.(\d{1,3})"
                            r"\.(\d{1,3})", m.group(1))
                 for o in o):
        text = m.group(2) + ":" + (m.group(3) or "")
    unc = text.startswith("//")
    raw_parts = text.split("/")
    parts: list[str] = []
    for idx, comp in enumerate(raw_parts):
        final = idx == len(raw_parts) - 1
        if comp not in (".", "..") \
                and not re.fullmatch(r"[A-Za-z]:", comp):
            # ADS suffix strips only on the FINAL component: a
            # directory ADS (gs:hidden/...) is not traversable,
            # and stripping it equated a foreign claim with this
            # copy (a kill target).
            comp = comp.split(":", 1)[0] if final else comp
        # Strip trailing dots/spaces, but stop at "."/"..":
        # ".. " and ".. ." are the parent component to the
        # Windows loader, not a component that vanishes.
        while comp not in (".", "..") and comp \
                and comp[-1] in ". " \
                and not re.fullmatch(r"[A-Za-z]:", comp):
            comp = comp[:-1]
        if comp in ("", "."):
            continue
        if comp == "..":
            # Floor: drive root, UNC server+share, POSIX root,
            # and a relative path's leading .. (an escape to a
            # different checkout) never pop/fold away.
            floor = 2 if unc else 0
            if len(parts) > floor and parts[-1] != ".." \
                    and not re.fullmatch(r"[A-Za-z]:", parts[-1]):
                parts.pop()
            elif not unc and not text.startswith("/") \
                    and not any(re.fullmatch(r"[A-Za-z]:", p)
                                for p in parts):
                parts.append(comp)
            continue
        parts.append(comp)
    joined = "/".join(parts)
    if unc:
        joined = "//" + joined
    elif text.startswith("/"):
        joined = "/" + joined
    # lower(), never casefold(): NTFS upcases ß to ß, not SS,
    # so casefold equated a foreign straße checkout with an
    # own STRASSE one (a kill target).
    return joined.lower()


def _windows_resolved_path(value) -> str | None:
    """Real long path of an existing Windows path (8.3 short
    names and junctions expanded), or None off Windows / when
    unresolvable.  A supervisor launched via C:\\GOLDEN~1\\...
    or a junction spelling of this checkout read as a foreign
    copy: never cleared, a duplicate trader beside it."""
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


def _same_script_path(token, own_script) -> bool:
    """The cmdline script token IS this copy's file: absolute
    token, canonical-equal to our own resolved path (8.3 /
    junction spellings resolved on Windows first)."""
    if not isinstance(token, str) \
            or not _is_absolute_script_token(token):
        return False
    if _canonical_script_path(token) \
            == _canonical_script_path(own_script):
        return True
    resolved = _windows_resolved_path(token)
    return resolved is not None \
        and _canonical_script_path(resolved) \
        == _canonical_script_path(own_script)


def _row_script_path(row: _ProcRow) -> Path | None:
    """The row's script path, or None when the cmdline carries
    no ABSOLUTE script-path token.  A relative token
    (scripts/run_mt5.py, bare run_mt5.py, C:gs\\...) resolves
    against the ROW's cwd, which the table does not carry —
    resolving it against OUR cwd made identity flip with where
    the supervisor happened to start, and could name a foreign
    copy as this one (a kill target) or this copy as foreign.
    Relative is unproven: never identified, never cleared."""
    token = _script_path_from_cmdline(row.command_line)
    if token is None or not _is_absolute_script_token(token):
        return None
    if re.match(r"^[A-Za-z]:", token) or token.startswith("\\\\"):
        # Windows-absolute: keep the spelling (Path.resolve on a
        # POSIX host would prepend our cwd); comparison goes
        # through _same_script_path's canonical form.
        return Path(token.replace("\\", "/").rstrip(". "))
    try:
        return Path(token.rstrip(". ")).resolve()
    except (OSError, RuntimeError):
        return None


def _row_is_own_copy(row: _ProcRow, own_script) -> bool:
    token = _script_path_from_cmdline(
        getattr(row, "command_line", ""))
    return token is not None and _same_script_path(token, own_script)


_ARG_HOMOGLYPHS = str.maketrans({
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
    "ℓ": "l", "ə": "e",
    # Armenian/Cherokee confusables (config13c): a
    # countermand/secret key spelled with these letters
    # stemmed to junk beside the exact grant.
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e",
    "զ": "z", "է": "e", "ը": "e", "թ": "t", "ժ": "z",
    "ի": "i", "լ": "l", "խ": "x", "ծ": "c", "կ": "k",
    "հ": "h", "ձ": "j", "ղ": "r", "ճ": "c", "մ": "m",
    "յ": "y", "ն": "n", "շ": "s", "ո": "n", "չ": "c",
    "պ": "p", "ջ": "j", "ռ": "r", "ս": "u", "վ": "v",
    "տ": "t", "ր": "r", "ց": "g", "ւ": "w", "փ": "p",
    "ք": "q", "ֆ": "f", "Ա": "a", "Բ": "b", "Գ": "g",
    "Դ": "d", "Ե": "e", "Զ": "z", "Է": "e", "Ը": "e",
    "Թ": "t", "Ժ": "z", "Ի": "i", "Լ": "l", "Խ": "x",
    "Ծ": "c", "Կ": "k", "Հ": "h", "Ձ": "j", "Ղ": "r",
    "Ճ": "c", "Մ": "m", "Յ": "y", "Ն": "n", "Շ": "s",
    "Ո": "n", "Չ": "c", "Պ": "p", "Ջ": "j", "Ռ": "r",
    "Ս": "u", "Վ": "v", "Տ": "t", "Ր": "r", "Ց": "g",
    "Ւ": "w", "Փ": "p", "Ք": "q", "Ֆ": "f",
    "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o", "Ꭴ": "u",
    "Ꭵ": "v", "Ꭽ": "h", "Ꮃ": "w", "Ꮎ": "j", "Ꮝ": "b",
    "Ꮟ": "b", "Ꮪ": "s", "ꭰ": "d", "ꭱ": "r", "ꭲ": "i",
    "ꭳ": "o", "ꭴ": "u", "ꭵ": "v",})


def _arg_norm(arg) -> str:
    """Argument spelling normalized for fate vocabulary — the
    watchdog's rule: fullwidth dashes/letters and homoglyphs
    respell --help / --engine-child past a literal match."""
    text = unicodedata.normalize("NFKD", str(arg))
    text = text.translate(_SMALLCAPS).translate(
        _ARG_HOMOGLYPHS)
    text = "".join(ch for ch in text
                   if unicodedata.category(ch)
                   not in ("Cf", "Mn"))
    return text.casefold()


#: Engine argv vocabulary by destination (modes9a): the fate
#: classifier mirrors main()'s pipeline exactly — value flags,
#: boolean flags, contradictory pairs sharing one destination.
_VALUE_FLAG_DESTS = {
    "symbol": "symbol", "terminal-path": "terminal_path",
    "max-ticks": "max_ticks", "risk-pct": "risk_pct",
    "tick-interval": "tick_interval", "journal": "journal",
}
_BOOL_FLAG_DESTS = {
    "allow-live": "allow_live", "no-allow-live": "allow_live",
    "poll-commands": "poll_commands",
    "no-poll-commands": "poll_commands",
    "no-tick-log": "tick_log", "detach": "detach",
}
#: A legacy --supervisor-token never eats a known mode flag
#: as its value (modes8c: a stale line missing its token ate
#: --journal/--allow-live).  Everything else flag-shaped —
#: --help, --engine-child, an unknown flag — IS the token
#: value, data the watchdog grammar already reads that way
#: (win7); modes8c's stripper stopped consuming those, so
#: main() exited on a shape every classifier called a live
#: supervisor (modes9a re-alignment).
_LEGACY_NOT_TOKEN_VALUE = frozenset(
    set(_VALUE_FLAG_DESTS) | set(_BOOL_FLAG_DESTS)
    | {"mt5-supervisor", "supervisor-token"})


def _supervisor_token_consumes(nxt) -> bool:
    """True when ``nxt`` is the legacy token's VALUE (data),
    not a mode flag the start must honor."""
    if not isinstance(nxt, str) or nxt == "--":
        return False
    if nxt.startswith("--"):
        return nxt[2:].split("=", 1)[0] \
            not in _LEGACY_NOT_TOKEN_VALUE
    return True


def _argv_shape_ok(args, *, engine: bool) -> bool:
    """True when main() would accept this argv and run:
    known flags only, no duplicate/contradictory destination,
    every value present and numeric where numeric, no
    positional, no help.  Anything else exits at the console
    — a ghost row, never a twin (modes9a)."""
    seen: set[str] = set()
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            return i == len(args)
        if arg in ("-h", "--help"):
            return False
        if not engine and arg == "--mt5-supervisor":
            continue
        if not engine and arg == "--supervisor-token":
            if i < len(args) \
                    and _supervisor_token_consumes(args[i]):
                i += 1
            continue
        if not engine \
                and arg.startswith("--supervisor-token="):
            continue
        if not arg.startswith("--") or len(arg) <= 2:
            return False  # positional / "-" / single-dash junk
        name, eq, value = arg[2:].partition("=")
        if name in _VALUE_FLAG_DESTS:
            dest = _VALUE_FLAG_DESTS[name]
            if dest in seen:
                return False
            seen.add(dest)
            if not eq:
                if i >= len(args):
                    return False
                value = args[i]
                # argparse never takes an option-like token as
                # a value (negative numbers excepted).
                if value.startswith("-") and value != "-" \
                        and not re.fullmatch(
                            r"-\d+|-\d*\.\d+", value):
                    return False
                i += 1
            if name == "max-ticks" \
                    and _ascii_int_value(value) is None:
                return False
            if name in ("risk-pct", "tick-interval") \
                    and _ascii_float_value(value) is None:
                return False
            continue
        if name in _BOOL_FLAG_DESTS:
            if eq:
                return False
            dest = _BOOL_FLAG_DESTS[name]
            if dest in seen:
                return False
            seen.add(dest)
            continue
        return False  # unknown/abbreviated/respelled flag
    return True


def _row_fate(row: _ProcRow) -> str | None:
    """'supervisor' / 'engine' / None by executed script +
    fate flag position + argv shape: --engine-child counts
    ONLY as the first token after the script (the spawn
    shape) — as a later argument, a flag value, or after --
    it is data, not fate.  Ghost shapes are None: an argv
    main() rejects at the console (unknown/duplicate/
    missing-value/invalid-numeric/positional/boolean=value/
    help/abbreviated fate flag) is a process that already
    exited — reading it supervisor made the clear chase it
    and banner a LIVE TWIN (modes9a; win8c handled only the
    help/abbreviation subset).  A --supervisor-token VALUE
    is data, never a fate flag."""
    executed = _executed_script(getattr(row, "command_line", ""))
    if executed is None:
        return None
    tokens = _cmdline_tokens(row.command_line)
    args = tokens[executed[1] + 1:]
    if args and args[0] == ENGINE_CHILD_FLAG:
        return ("engine" if _argv_shape_ok(args[1:], engine=True)
                else None)
    return ("supervisor"
            if _argv_shape_ok(args, engine=False) else None)


def _is_supervisor_row(row: _ProcRow) -> bool:
    """A supervisor row: run_mt5.py executed, no --engine-child
    fate flag. The plain start IS the supervisor; an old
    --mt5-supervisor row is one too."""
    return _row_fate(row) == "supervisor"


def _is_engine_row(row: _ProcRow) -> bool:
    """An engine row: run_mt5.py executed WITH --engine-child as
    the first token after the script. Engines are only ever
    spawned that way, so this is exact."""
    return _row_fate(row) == "engine"


def _fmt_row_started(created: datetime | None) -> str:
    if created is None:
        return "start time unknown"
    return created.strftime("%Y-%m-%d %H:%M UTC")


def _fmt_proc_row(row: _ProcRow) -> str:
    extra = ""
    if row.session_id is not None:
        extra += f"; session {row.session_id}"
    if row.parent_pid is not None:
        extra += f"; parent {row.parent_pid}"
    cmd = " ".join(
        _redact_cmdline(row.command_line).splitlines())[:500]
    cmd = "".join(c if ord(c) >= 32 and ord(c) != 127 else " "
                  for c in cmd)
    return (f"pid {row.pid} (started "
            f"{_fmt_row_started(row.created)}{extra}; "
            f"{cmd})")


def _ancestor_pids(rows, own_pid: int) -> set[int]:
    """Pids of the invoking process's ancestors in this table — its
    parent, grandparent, and so on — by walking ParentProcessId up
    from the self row. The clear never kills an ancestor: a venv
    launcher parent (a python.exe running run_mt5.py that spawns the
    real interpreter as its child with the same cmdline) is
    self-family, not a competitor — the 2026-12-08 pid 620/5700/
    436/3424/5960/1372 shape, every one parented by powershell
    6492, is a supervisor the newest start must clear, but a
    launcher that IS this start's parent must survive. Returns an
    empty set when the chain is unknown (no self row, no parent)."""
    by_pid = {r.pid: r for r in rows}
    out: set[int] = set()
    seen = {own_pid}
    cur = by_pid.get(own_pid)
    while cur is not None and cur.parent_pid is not None:
        parent = cur.parent_pid
        if parent in seen:
            break
        parent_row = by_pid.get(parent)
        if parent_row is not None \
                and parent_row.created is not None \
                and cur.created is not None \
                and parent_row.created \
                > cur.created + timedelta(seconds=1):
            # A parent YOUNGER than its child is impossible: the
            # parent pid was reused by a later process.  It is
            # not an ancestor — excluding it would shield a
            # competitor that happens to hold the reused pid.
            break
        seen.add(parent)
        out.add(parent)
        cur = parent_row
    return out


def _journal_file_from_argv(argv, journal_dir: Path) -> Path:
    """The journal FILE: the --journal argv value when present,
    else <journal_dir>/mt5_journal.jsonl (MT5RunnerConfig default).
    Mirrors _journal_dir_from_argv."""
    value = _journal_value_from_argv(argv)
    if value is not None:
        return _engine_journal_path(value).resolve()
    return Path(journal_dir) / "mt5_journal.jsonl"


def _append_journal_record(journal_file: Path, record: dict) -> None:
    """One JSON line in the journal file (best-effort, never
    raises). Consumers filter by record type, so the supervisor's
    types are ignored by existing readers; a torn line reads as
    missing, never as a crash."""
    if not isinstance(record, dict):
        return
    with contextlib.suppress(OSError, TypeError, ValueError):
        stamp = datetime.now(timezone.utc).isoformat()
        payload = {"ts": stamp, **record}
        with _open_append_regular(journal_file) as fh:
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
    The snapshot also names the dead child's last process
    heartbeat (phase / run id) — so an exit 1 with no traceback
    names its killer instead of staying a mystery (2026-12-06:
    the death at qm_d1). The console mirror is the point
    (2026-12-07 round 5): the log alone was never read — the
    owner screenshots the console, so the snapshot must be on the
    console too, same text both places. Round 6: the process
    heartbeat is pid-checked against the child (mt5_HEARTBEAT is a
    single shared file, last writer wins — a mismatch names the
    other engine instead of misattributing its heartbeat to the
    dead child)."""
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
    if err and not rows:
        _emit(f"death snapshot unavailable: {err}")
        return []
    if err:
        _emit(f"death snapshot partial (degraded scan): {err}")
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
    child_hb = _read_process_heartbeat(journal_dir)
    hb_pid = child_hb.get("pid") if child_hb is not None else None
    hb_pid_matches = (
        isinstance(hb_pid, int) and not isinstance(hb_pid, bool)
        and isinstance(child_pid, int)
        and not isinstance(child_pid, bool)
        and hb_pid == child_pid)
    def _hb_field(key):
        value = child_hb.get(key) if child_hb else None
        text = value if isinstance(value, str) else repr(value)
        return _sanitize_one_line(text, 120)

    if child_hb is not None and (child_pid is None or hb_pid_matches):
        _emit(f"  snapshot: child last heartbeat: phase "
              f"{_hb_field('phase')}, run "
              f"{_hb_field('run_id')}, pid "
              f"{_hb_field('pid')}, last beat "
              f"{_hb_field('last_beat_iso')}")
    elif child_hb is not None:
        # Round 6: mt5_HEARTBEAT is a SINGLE shared file (last writer
        # wins) — when it belongs to another live engine, printing it
        # as the child's misattributes a live engine's heartbeat to
        # the dead child (2026-12-07: pid 3836's fresh heartbeat read
        # as the dead 5508's). Name the mismatch instead.
        _emit(f"  snapshot: child last heartbeat: none for pid "
              f"{child_pid} (shared mt5_HEARTBEAT shows pid "
              f"{_hb_field('pid')}, run "
              f"{_hb_field('run_id')}, phase "
              f"{_hb_field('phase')} — another live engine "
              f"overwrote it)")
    elif child_pid is not None:
        _emit(f"  snapshot: child last heartbeat: none for pid "
              f"{child_pid} (no mt5_HEARTBEAT file)")
    _append_journal_record(journal_file, {
        "type": "supervisor_death_snapshot",
        "attempt": attempt,
        "death": death,
        "processes": [
            {"pid": r.pid, "cmdline": _redact_cmdline(r.command_line),
             "started": (r.created.isoformat()
                         if r.created is not None else None),
             "session_id": r.session_id,
             "parent_pid": r.parent_pid}
            for r in sorted(field, key=lambda r: r.pid)],
        "child_heartbeat": child_hb})
    return field


def _is_self_row(row: _ProcRow, own_pid: int) -> bool:
    """This row IS this supervisor (same kernel pid). The one
    predicate every 'another process' filter uses — a row with
    our own pid can never be another supervisor, a kill
    candidate, or a stale engine."""
    return row.pid == own_pid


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
    if isinstance(attempts, bool) or not isinstance(attempts, int) \
            or attempts < 1:
        attempts = 1  # attempts=0 enumerated nothing at all
    last_rows: list[_ProcRow] = []
    last_err = ""
    for attempt in range(attempts):
        rows, err = _list_python_processes(run)
        last_rows, last_err = rows, err
        if any(r.pid == own_pid for r in rows):
            # Propagate a degraded-scan error even with self
            # found: the table is partial and a missing row is
            # unknown, not gone.
            return rows, err, True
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
                               label: str) -> None:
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
        "own_started": own_created.isoformat(),
        "own_started_source": own_started_source,
        "self_row_in_table": any(_is_self_row(r, own_pid)
                                 for r in rows),
        "processes": [
            {"pid": r.pid, "cmdline": _redact_cmdline(r.command_line),
             "kind": ("supervisor" if _is_supervisor_row(r)
                      else "engine"),
             "started": (r.created.isoformat()
                         if r.created is not None else None),
             "session_id": r.session_id,
             "parent_pid": r.parent_pid,
             "started_source": ("CreationDate"
                                if r.created is not None
                                else "unknown")}
            for r in sorted(field, key=lambda r: r.pid)]})


def _sort_field_rows(rows):
    """Other field rows, kill order: supervisors first (one can
    respawn its engine mid-clear), then engines; dateless/oldest
    first within a kind (a dateless row proves no age, so it goes
    first rather than last)."""
    def _key(r):
        return (0 if _is_supervisor_row(r) else 1,
                r.created or datetime.min.replace(tzinfo=timezone.utc),
                r.pid)
    return sorted(rows, key=_key)


def _strip_legacy_supervisor_flags(argv):
    """Drop legacy supervisor flags from a supervisor argv: older
    starts carried --mt5-supervisor and --supervisor-token <hex>
    (execv handover, deleted 2026-12-07 — the plain start IS the
    supervisor now). A stale autostart line re-running the old
    shape must not hand those flags to the engine child's
    argparse. The token VALUE after a bare --supervisor-token
    flag goes with it."""
    out = []
    seen_separator = False
    items = list(argv)
    i = 0
    while i < len(items):
        arg = items[i]
        i += 1
        if seen_separator or not isinstance(arg, str):
            # After -- everything is positional data; non-str
            # junk passes through for argparse to reject — this
            # stripper never raises on it.
            out.append(arg)
            continue
        if arg == "--":
            seen_separator = True
            out.append(arg)
            continue
        if arg == "--mt5-supervisor":
            continue
        if arg == "--supervisor-token":
            # Consume the token value unless it is a known
            # mode flag (modes8c/9a): a stale line missing its
            # value must not eat --journal/--allow-live, but
            # --help/--engine-child/unknown flag shapes are
            # the token VALUE (watchdog grammar, win7) — the
            # supervisor runs and every classifier agrees.
            nxt = items[i] if i < len(items) else None
            if _supervisor_token_consumes(nxt):
                i += 1
            continue
        if arg.startswith("--supervisor-token="):
            continue
        out.append(arg)
    return out


def _twin_cause_text(pid, row, outcome, owner, own_session, own_user):
    """One plain-words cause for a surviving twin: the target's
    session/user/parent, the reason each method gave, AND the kill
    result — read from the observed attempts, never guessed.
    `row` may be None (pid seen only by the verify table);
    `outcome` may be None (never attempted this start)."""
    target = _fmt_proc_row(row) if row is not None else f"pid {pid}"
    if row is not None:
        target += f"; user {owner if owner else 'unknown'}"
    if outcome is None:
        return (f"{target}: still present (seen by the verify table, "
                "never attempted this start)")
    attempts = outcome.attempts
    tried_txt = ", ".join(outcome.tried)
    reasons = "; ".join(a.reason() for a in attempts)
    suffix = f"; tried: {tried_txt}" + (f" ({reasons})" if reasons else "")
    if any(a.error for a in attempts):
        err = next(a.error for a in attempts if a.error)
        return (f"{target}: kill command did not run ({err}) — the "
                "clear never attempted the kill" + suffix)
    if any(_is_access_denied(a) for a in attempts):
        priv = [a for a in attempts
                if a.method == _PRIVILEGED_KILL_LABEL]
        priv_txt = ("; privileged kill: " + priv[0].reason()
                    if priv else "")
        return (f"{target}: access denied — the target runs as a "
                "different user, elevated, or in another session "
                f"(this supervisor: session "
                f"{own_session if own_session is not None else 'unknown'}, "
                f"user {own_user or 'unknown'}); start this one the "
                f"same way{priv_txt}" + suffix)
    if attempts and all(a.returncode == 0 for a in attempts):
        return (f"{target}: the kill reported success but the process "
                "is still in the table — it is stuck and cannot die "
                "from user mode; it may still be trading" + suffix)
    return f"{target}: refused by every method" + suffix


def _startup_clear(journal_dir: Path, journal_file: Path,
                   run, alert_fn, sleep_fn=None,
                   privileged_kill=None) -> bool:
    """The supervisor-startup clear (2026-12-07 started-one
    shape, 2026-12-08 self-kill shape): terminate STALE other
    run_mt5.py processes — a supervisor row only when PROVEN older
    than this start (cmdline + start time), an engine row when older
    or when its parent is not a younger supervisor — except this
    process (own pid only). The YOUNGER start always wins: a start
    never yields, never exits because another supervisor is running,
    and never clears a newer start — two concurrent starts killed
    each other (2026-12-08 mutual kill) under the old "any age"
    rule. A dateless supervisor row proves no age and is never a
    target. Supervisors go first (so one cannot respawn its engine
    mid-clear), then engines, dateless/oldest first. The sweep
    re-enumerates after every pass, so a row that appears late is
    caught too — and the verify re-enumeration runs even when the
    first pass found nothing. Bounded sweeps; a kill that refuses
    is LOUD (log + journal + one alert) but never blocks the spawn
    — there is no other duplicate mechanism anymore, so a survivor
    is named, not chased. One supervisor_startup_clear record per
    sweep that terminated something or found something still
    present, and one alert per start when anything was terminated
    or is still present. Never raises: an unreadable process table
    is a log line, never a refusal to run. A table that lacks our
    own row is partial by construction — it is re-enumerated
    until the row appears (bounded); if it never appears the
    check says so LOUD and still decides on the merged table
    (the clear loop re-enumerates as it works). Each pid is killed
    through the escalation ladder (taskkill /F, taskkill /F /T, WMI
    terminate), verified by re-enumeration after each method, and
    each refusal reason is mapped to the action it calls for —
    access denied escalates to the privileged kill
    (SeDebugPrivilege), a stale/reused pid is resolved dead by
    the identity check — so the reason is how the pid dies, not
    an excuse for it surviving; the console prints the reason AND
    the kill result for every method, and a pid no method kills is
    a LIVE TWIN, named with its session/user/parent and every
    method's observed reason — the kill method (or the refusal
    list, attempts and reasons) is journaled per pid. Before any
    kill command runs, the killer re-verifies the pid on a FRESH
    enumeration (cmdline + start time) — a pid that died or was
    reused since the sweep is not killed blind, and the invoking
    process itself is never a target (self-guard). A row from a
    DIFFERENT copy of the checkout (different resolved script
    path) is never a target: it is named as a different copy, with
    its path, and the start proceeds — a stale second copy's clear
    cannot kill this start, and this start cannot kill it
    (2026-12-08 phantom starter). The clear prints the first
    enumeration result BEFORE any kill runs, so a start that dies
    mid-clear leaves evidence on the console. When the self row
    carries no CreationDate, own_created is fallback-now and the age
    comparison inverts (2026-12-08 pid 620): the clear waits
    (bounded) for the row to date, and if it never does, kills
    NOTHING — age is unprovable, so every row is skipped and named,
    never cleared. A start never waits for another supervisor and
    never exits because one is running (2026-12-08 pid 1372: the
    180s resolution wait left the start taking over and then dying
    without spawning, and the owner is right — when he starts it,
    it starts). The NEWEST start wins: it clears every other
    same-copy run_mt5.py process, fresh or stale, and spawns. The
    older start never clears the newer one. A row that is an
    ANCESTOR of this start (its parent, grandparent, ...) is never
    a target — a venv launcher parent is self-family, not a
    competitor. Returns False always now (no stand-down remains);
    the return is kept for the _supervise call site."""
    if sleep_fn is None:
        sleep_fn = time.sleep
    own_pid = os.getpid()
    rows, err, self_found = _enumerate_with_self(
        run, own_pid, sleep_fn=sleep_fn)
    if err and not rows:
        note = (f"MT5 supervisor: process table unavailable "
                f"({err}) — startup clear skipped")
        print(note, flush=True)
        _append_supervisor_log(journal_dir, note)
        return False
    if err:
        note = (f"MT5 supervisor: process table PARTIAL "
                f"(degraded scan: {err}) — deciding on the "
                "rows seen; unseen rows are unknown, not gone")
        print(note, flush=True)
        _append_supervisor_log(journal_dir, note)
    own_created, own_started_source = _own_created_from_rows(
        rows, own_pid)
    # DATED-SELF WAIT (2026-12-08, pid 620): when the self row is
    # missing or dateless, own_created is now() — LATER than every
    # other row — so every dated row looks OLDER and the clear kills
    # a younger concurrent start, while that start does the same to
    # this one: BOTH die (the 11:27 mutual kill — the "times are
    # fouled"). Never arbitrate on fallback-now: wait (bounded) for
    # the self row to carry a CreationDate first. If it never does,
    # age is unprovable and the clear kills NOTHING (see age_provable
    # below) — a named twin, never a mutual kill.
    if own_started_source == "fallback-now":
        for _ in range(_SUPERVISOR_DATED_SELF_ATTEMPTS):
            sleep_fn(_SUPERVISOR_ENUM_RETRY_DELAY)
            rows, err, self_found = _enumerate_with_self(
                run, own_pid, sleep_fn=sleep_fn, attempts=1)
            own_created, own_started_source = _own_created_from_rows(
                rows, own_pid)
            if own_started_source == "process-table":
                break
    age_provable = (own_started_source == "process-table")
    if age_provable and own_created > datetime.now(timezone.utc) \
            + timedelta(seconds=60):
        # Our own CreationDate in the future (junk/clock poison)
        # makes every real row "older" — including a younger
        # concurrent start — and the clear would kill it: the
        # mutual-kill shape on a fouled clock.  Age unprovable:
        # kill nothing, name every row.
        age_provable = False
        note = (f"MT5 supervisor: own start time "
                f"{own_created.isoformat()} is in the future — "
                "age unprovable, startup clear kills nothing")
        print(note, flush=True)
        _append_supervisor_log(journal_dir, note)
    if not self_found:
        note = (f"MT5 supervisor: process table is PARTIAL — "
                f"own pid {own_pid} never appeared in the process "
                f"table — deciding on the merged table; the clear "
                f"loop re-enumerates as it works")
        print(note, flush=True)
        _append_supervisor_log(journal_dir, note)
    _journal_field_enumeration(rows, own_pid, own_created,
                               own_started_source, journal_dir,
                               journal_file, "startup")
    own_script = Path(__file__).resolve()
    # FIRST SIGHT (2026-12-08 phantom starter): the clear prints the
    # first enumeration result BEFORE any kill runs — who else is
    # alive, from which copy — so a start that dies mid-clear leaves
    # evidence on the console, not only in the journal. A silent
    # death (version line only) means the process died during the
    # first enumeration, before this print.
    others_sight = [r for r in rows
                    if (_is_engine_row(r) or _is_supervisor_row(r))
                    and r.pid != own_pid]
    sight_head = (f"MT5 supervisor: startup clear — "
                  f"{len(others_sight)} other run_mt5.py process(es) "
                  f"found; this copy: {own_script}")
    print(sight_head, flush=True)
    _append_supervisor_log(journal_dir, sight_head)
    for row in sorted(others_sight, key=lambda r: r.pid):
        kind = ("supervisor" if _is_supervisor_row(row) else "engine")
        script = _row_script_path(row)
        sight = (f"MT5 supervisor: startup clear — first sight: "
                 f"{kind} {_fmt_proc_row(row)}; script: "
                 f"{script if script is not None else 'unresolvable'}")
        print(sight, flush=True)
        _append_supervisor_log(journal_dir, sight)
    # NO STAND-DOWN (2026-12-08 pid 1372): a start never waits
    # for another supervisor and never exits because one is
    # running. The 05da148 stand-down and the 3f4d968 resolution
    # wait both left nobody running an engine (the younger
    # exited, the older died without spawning). The NEWEST start
    # wins: the sweep below clears every other same-copy
    # run_mt5.py process (the age rule already makes the older
    # skip the younger, so two concurrent starts converge to
    # the newest) and this start spawns immediately.
    terminated_all: list[int] = []
    remaining: list[int] = []
    last_still: list[int] = []
    last_outcomes: dict[int, _KillOutcome] = {}
    last_rows: dict[int, _ProcRow] = {}
    owners: dict[int, str] = {}
    seen_skipped: set[int] = set()  # skip lines print once per start
    skipped_reasons: dict[int, str] = {}
    seen_foreign: set[int] = set()  # foreign lines print once per start
    foreign_reasons: dict[int, str] = {}
    foreign_scripts: dict[int, str] = {}
    current = rows
    # ANCESTOR RULE (2026-12-08 pid 1372): a row that is an ancestor
    # of this start is never a target — a venv launcher parent is
    # self-family.  RECHECKED on every sweep's table and unioned
    # (once an ancestor, never a target): a parent row that only
    # appears in a later enumeration was killed by the stale
    # first-table set.  The kill ladder rechecks again on its
    # identity-gate enumeration before each method.
    ancestor_pids = _ancestor_pids(rows, own_pid)
    future_twin_pids: set[int] = set()
    for sweep in range(1, _MAX_STARTUP_SWEEPS + 1):
        # Age rule (2026-12-08 mutual kill; newest wins 2026-12-08
        # pid 1372): a supervisor row is a target ONLY when PROVEN
        # older than this start — a younger start wins and is never
        # cleared by the older one, or two concurrent starts kill
        # each other and nothing runs. The newest start is newer
        # than every other supervisor, so it clears them all,
        # fresh or stale, and spawns immediately — no waiting, no
        # standing down. A dateless supervisor row proves no age
        # and is never a target. An engine row is a target when
        # older, or when its parent is not a younger supervisor in
        # the table (an older supervisor's younger engine dies with
        # it — no orphan trader; an unknown or dead parent is the
        # old behaviour); a younger engine whose parent IS a younger
        # supervisor is skipped — the winner's engine stays. Only
        # supervisors run clears, so only they can mutual-kill;
        # engines cannot kill this process.
        def _is_older(row):
            return (row.created is not None
                    and (row.created, row.pid) < (own_created, own_pid))
        ancestor_pids |= _ancestor_pids(current, own_pid)
        # SAME-PATH RULE (2026-12-08 phantom starter): the clear only
        # ever targets rows from THIS copy of the checkout. A row
        # from a different copy (or with no resolvable script path)
        # is NEVER killed — it is named as a different copy and the
        # start proceeds. A stale second copy's clear cannot kill
        # this start, and this start cannot kill it.
        field = []
        foreign: list[_ProcRow] = []
        for r in current:
            if not ((_is_engine_row(r) or _is_supervisor_row(r))
                    and r.pid != own_pid):
                continue
            if _row_is_own_copy(r, own_script):
                field.append(r)
            else:
                foreign.append(r)
        younger_sup_pids = {r.pid for r in field
                            if _is_supervisor_row(r)
                            and not _is_older(r)}
        others = []
        skipped: list[_ProcRow] = []
        for row in field:
            if row.pid in ancestor_pids:
                # Ancestor of this start (parent, grandparent, ...):
                # a venv launcher parent is self-family, never a
                # competitor and never a kill target.
                skipped.append(row)
                skipped_reasons[row.pid] = (
                    "ancestor of this start — never cleared")
                continue
            if not age_provable:
                # Age unprovable (own row never dated): kill NOTHING.
                # The row is skipped and named, never cleared — a
                # clear on fallback-now kills younger starts.
                skipped.append(row)
                skipped_reasons[row.pid] = (
                    "own start time unknown — age unprovable, "
                    "not cleared")
                continue
            if row.created is None:
                # Dateless row, EITHER fate: age unprovable, never
                # a target.  A dateless ENGINE used to be targeted
                # and then identity-gate-refused every sweep — an
                # unkillable LIVE TWIN banner for a row that was
                # never killable.  Consistent with the dateless
                # supervisor: skipped and named.
                skipped.append(row)
                skipped_reasons[row.pid] = (
                    "start time unknown — age unprovable, "
                    "not cleared")
                continue
            if row.created > datetime.now(timezone.utc) \
                    + timedelta(seconds=60):
                # Future-dated twin, EITHER fate (win8c: a
                # future ENGINE fell into "parent is not a
                # younger supervisor" and was killed on a junk
                # date): not a younger start that wins, not a
                # target — a live twin beside this one, named
                # LOUD (LIVE TWIN + alert below).
                skipped.append(row)
                future_twin_pids.add(row.pid)
                last_rows[row.pid] = row
                skipped_reasons[row.pid] = (
                    "future-dated start time — junk date, "
                    "not a younger start; LIVE TWIN, "
                    "not cleared")
                continue
            if _is_supervisor_row(row):
                if _is_older(row):
                    others.append(row)
                    continue
                skipped.append(row)
                skipped_reasons[row.pid] = (
                    "a younger start — not cleared; the "
                    "younger start wins")
            elif (_is_older(row)
                  or row.parent_pid not in younger_sup_pids):
                others.append(row)
            else:
                skipped.append(row)
                skipped_reasons[row.pid] = (
                    "its supervisor is a younger start — not "
                    "cleared; the younger start wins")
        for row in skipped:
            if row.pid in seen_skipped:
                continue
            seen_skipped.add(row.pid)
            why = skipped_reasons[row.pid]
            _append_supervisor_log(
                journal_dir,
                f"startup clear: skipped other "
                f"{_fmt_proc_row(row)} — {why}")
            print(f"MT5 supervisor: skipped other "
                  f"{_fmt_proc_row(row)} — {why}", flush=True)
        for row in foreign:
            if row.pid in seen_foreign:
                continue
            seen_foreign.add(row.pid)
            script = _script_path_from_cmdline(row.command_line)
            if script is None:
                foreign_reasons[row.pid] = (
                    "script path unresolvable — not cleared")
            elif not _is_absolute_script_token(script):
                foreign_reasons[row.pid] = (
                    "relative script path — copy unproven "
                    "(row cwd unknown), not cleared")
            else:
                foreign_reasons[row.pid] = (
                    "different copy of the checkout — not cleared")
            foreign_scripts[row.pid] = script or row.command_line
            _append_supervisor_log(
                journal_dir,
                f"startup clear: different copy "
                f"{_fmt_proc_row(row)} — "
                f"{foreign_reasons[row.pid]}")
            print(f"MT5 supervisor: different copy "
                  f"{_fmt_proc_row(row)} — "
                  f"{foreign_reasons[row.pid]}", flush=True)
        if others or foreign:
            ordered = _sort_field_rows(others)
            sups = [r for r in ordered if _is_supervisor_row(r)]
            engs = [r for r in ordered if _is_engine_row(r)]
            killed: list[int] = []
            still: list[int] = []
            kill_methods: dict[str, str] = {}
            refused_methods: dict[str, list[str]] = {}
            kill_attempts: dict[str, list[dict]] = {}
            refused_reasons: dict[str, str] = {}
            for group in (sups, engs):
                if not group:
                    continue
                for row in group:
                    outcome = _terminate_pid_escalated(
                        row.pid, run, expected=row,
                        privileged_kill=privileged_kill)
                    last_outcomes[row.pid] = outcome
                    last_rows[row.pid] = row
                    kill_attempts[str(row.pid)] = [
                        {"method": a.method, "returncode": a.returncode,
                         "stderr": _first_line(a.stderr),
                         "error": a.error,
                         "present_after": a.present_after}
                        for a in outcome.attempts]
                    if outcome.skipped in ("self", "ancestor"):
                        # Self/ancestor guard fired at the kill
                        # gate: never killed, never still, never
                        # bannered as a twin.
                        _append_supervisor_log(
                            journal_dir,
                            f"startup clear: skipped pid "
                            f"{row.pid} ({outcome.skipped}-guard) "
                            "— never a target")
                        continue
                    if outcome.dead:
                        killed.append(row.pid)
                        if outcome.method is not None:
                            kill_methods[str(row.pid)] = outcome.method
                    else:
                        still.append(row.pid)
                        refused_methods[str(row.pid)] = list(outcome.tried)
                        refused_reasons[str(row.pid)] = "; ".join(
                            a.reason() for a in outcome.attempts)
                        if row.pid not in owners:
                            owners[row.pid] = _describe_process_owner(
                                row.pid, run)
            last_still = list(still)
            by_pid = {r.pid: r for r in ordered}
            for pid in killed:
                row = by_pid[pid]
                kind = ("supervisor" if _is_supervisor_row(row)
                        else "engine")
                via = kill_methods.get(str(pid))
                via_txt = f" via {via}" if via else ""
                _append_supervisor_log(
                    journal_dir,
                    f"startup clear: terminated other {kind} "
                    f"{_fmt_proc_row(row)}{via_txt}")
                print(f"MT5 supervisor: cleared other {kind} "
                      f"{_fmt_proc_row(row)}{via_txt}", flush=True)
            for pid in still:
                row = by_pid[pid]
                tried_txt = ", ".join(
                    refused_methods.get(str(pid), []))
                reasons = refused_reasons.get(str(pid), "")
                _append_supervisor_log(
                    journal_dir,
                    f"startup clear: other "
                    f"{_fmt_proc_row(row)} could not be "
                    f"terminated — still present after {tried_txt}"
                    f" ({reasons})")
                print(f"MT5 supervisor: WARNING: other "
                      f"{_fmt_proc_row(row)} could not be "
                      f"terminated — still present after {tried_txt}"
                      f" ({reasons})",
                      flush=True)
            _append_journal_record(journal_file, {
                "type": "supervisor_startup_clear",
                "sweep": sweep,
                "terminated": list(killed),
                "still_present": list(still),
                "skipped_not_older": {
                    str(p): skipped_reasons[p]
                    for p in sorted(skipped_reasons)},
                "foreign_copies": {
                    str(p): {"script": foreign_scripts.get(p, ""),
                             "reason": foreign_reasons[p]}
                    for p in sorted(foreign_reasons)},
                "kill_methods": kill_methods,
                "refused_methods": refused_methods,
                "kill_attempts": kill_attempts,
                "refused_reasons": refused_reasons,
                "targets": {str(r.pid): {
                    "session_id": r.session_id,
                    "parent_pid": r.parent_pid,
                    "user": owners.get(r.pid, ""),
                    "started": (r.created.isoformat()
                                if r.created is not None else None)}
                    for r in ordered},
                "processes": [
                    {"pid": r.pid, "cmdline": _redact_cmdline(r.command_line),
                     "started": (r.created.isoformat()
                                 if r.created is not None else None),
                     "session_id": r.session_id,
                     "parent_pid": r.parent_pid}
                    for r in ordered]})
            terminated_all += killed
        # Verify: fresh enumeration — catches late arrivals even
        # when this pass found nothing.
        verify, verr, _ = _enumerate_with_self(
            run, own_pid, sleep_fn=sleep_fn, attempts=1)
        if verr and not verify:
            # Unreadable table: fall back to the last sweep's
            # still-list — a broken verify must not erase a refusal
            # the kill loop already proved.
            remaining = list(last_still)
            break
        current = verify
        present = {r.pid for r in current
                   if (_is_engine_row(r) or _is_supervisor_row(r))
                   and r.pid != own_pid
                   and _row_is_own_copy(r, own_script)}
        # LIVE TWIN is only a pid a kill was attempted on and
        # refused (last_still) that is still present. A row the
        # sweep SKIPPED — ancestor, younger start, age-unprovable
        # — was never attempted and is never a twin, even though
        # it is still present (2026-12-08 pid 6216: the ancestor
        # was skipped, then bannered as a twin anyway). The loop
        # still re-sweeps while anything is present, so a late
        # arrival gets its own classification pass.
        remaining = [p for p in last_still if p in present]
        # Future-dated twins still present are LIVE TWINs even
        # though no kill was attempted on them.
        remaining += [p for p in sorted(future_twin_pids)
                      if p in present and p not in remaining]
        if not present:
            break
    if terminated_all or remaining or foreign_reasons:
        parts = []
        if terminated_all:
            parts.append(
                f"cleared {len(set(terminated_all))} other "
                "run_mt5.py process(es): " + ", ".join(
                    f"pid {p}" for p in sorted(set(terminated_all))))
        if remaining:
            # LOUD, not a quiet WARNING: a pid no method could kill
            # is a LIVE TWIN running beside this one (2026-12-08:
            # pid 5780 and pid 2268 both survived the clear). The
            # spawn still proceeds — started-one never blocks on a
            # survivor — but the twin is named here, in the journal,
            # and in the alert, with its session/user/parent and
            # the reason each method gave, so the cause is read
            # from the console, never guessed.
            self_row = next((r for r in rows if r.pid == own_pid),
                            None)
            own_session = (self_row.session_id if self_row is not None
                           else None)
            own_user = _env_text("USERNAME") or ""
            causes = "; ".join(
                _twin_cause_text(
                    p, last_rows.get(p), last_outcomes.get(p),
                    owners.get(p, ""), own_session, own_user)
                for p in sorted(remaining))
            parts.append(
                "⚠️ LIVE TWIN REMAINS — pid(s) "
                + ", ".join(str(p) for p in sorted(remaining))
                + " still present after the startup clear: "
                + causes
                + " — a live twin supervisor/engine is still "
                "running beside this one — spawned anyway.")
        if foreign_reasons:
            parts.append(
                "different copy running beside this one (never "
                "cleared, never killed): " + ", ".join(
                    f"pid {p} ({foreign_scripts.get(p, '')})"
                    for p in sorted(foreign_reasons)))
        text = "MT5 supervisor: startup clear — " + "; ".join(parts)
        print(text, flush=True)
        _append_supervisor_log(journal_dir, text)
        with contextlib.suppress(Exception):  # never raises
            alert_fn(text)
    return False


def _sleep_backoff(sleep_fn, seconds: float) -> bool:
    """Backoff sleep: False when the owner Ctrl+C'd during it
    (a deliberate stop, return 130 — not a traceback out of the
    supervisor).  Other sleep failures never kill the loop."""
    try:
        sleep_fn(seconds)
    except KeyboardInterrupt:
        print("MT5 supervisor: owner stopped (Ctrl+C) during "
              "restart backoff — not restarting", flush=True)
        return False
    except Exception:  # noqa: BLE001, S110 - best-effort
        pass
    return True


def _supervisor_circuit_park(journal_dir, sleep_fn, *,
                             snapshot_fn=None,
                             settings=None) -> str:
    """Park after a circuit-open child exit (78): probe
    terminal + config every park_probe_s until the world
    changes, then return "resume" (fresh child re-reads .env).
    "stopped" on owner Ctrl+C, "exit" when the owner chose
    GS_STARTUP_CIRCUIT=exit.  The child already paged ONCE —
    parking never re-pages.  A mt5_CIRCUIT_PARKED marker names
    the state for doctor/status readers."""
    from goldenswing.startup_circuit import park_resume_reason

    settings = settings or _circuit_settings()
    if settings["mode"] == "exit":
        print(f"MT5 supervisor: startup circuit open — exiting "
              f"{_CIRCUIT_EXIT_CODE} (GS_STARTUP_CIRCUIT=exit), "
              f"not restart-looping", flush=True)
        _append_supervisor_log(
            journal_dir, "circuit open: exit 78 by owner setting")
        return "exit"
    probe_s = settings["park_probe_s"]
    marker = Path(journal_dir) / "mt5_CIRCUIT_PARKED"
    with contextlib.suppress(OSError, ValueError):
        marker.write_text(
            f"{datetime.now(timezone.utc).isoformat()} circuit "
            f"open; probing every {probe_s:g}s; touch "
            f"mt5_CIRCUIT_FORCE beside the journal to force a "
            f"retry\n", encoding="utf-8")
    print(f"MT5 supervisor: startup circuit open — PARKED, "
          f"probing terminal+config every {probe_s:g}s; "
          f"auto-resume when the terminal answers differently, "
          f"the login changes, or .env is edited (force: touch "
          f"{Path(journal_dir) / 'mt5_CIRCUIT_FORCE'})",
          flush=True)
    _append_supervisor_log(
        journal_dir,
        f"circuit open: parked, probing every {probe_s:g}s")

    def _snapshot():
        if snapshot_fn is not None:
            return snapshot_fn()
        return _circuit_park_snapshot(journal_dir)

    baseline = _snapshot()
    try:
        while True:
            if not _sleep_backoff(sleep_fn, probe_s):
                return "stopped"
            reason = park_resume_reason(baseline, _snapshot())
            if reason:
                print(f"MT5 supervisor: circuit park resume "
                      f"({reason}) — respawning engine",
                      flush=True)
                _append_supervisor_log(
                    journal_dir, f"circuit park resume: {reason}")
                return "resume"
    finally:
        with contextlib.suppress(OSError, ValueError):
            marker.unlink(missing_ok=True)
        # Force signal is consumed by the resume it caused.
        with contextlib.suppress(OSError, ValueError):
            (Path(journal_dir)
             / "mt5_CIRCUIT_FORCE").unlink(missing_ok=True)


def _supervise(argv, *, spawn=None, sleep_fn=None,
               journal_dir=None, now_fn=None, alert_fn=None,
               max_attempts=None, proc_run=None,
               privileged_kill=None,
               park_snapshot_fn=None) -> int:
    """The restart loop.  ``max_attempts`` bounds the loop
    (test hook; None = unbounded in production).  Returns 0
    only on a deliberate stop, 130 on owner Ctrl+C, 1 on
    give-up or the attempts bound.  Startup never yields to
    another supervisor: the startup clear terminates stale other
    run_mt5.py processes first (owner directive 2026-12-07 — the
    younger start always wins; 2026-12-08 — a newer start is never
    cleared by an older one, or two concurrent starts kill each
    other), so a restart converges to one supervisor, named loudly.
    A start never waits for another supervisor and never exits
    because one is running (2026-12-08 pid 1372): the newest start
    clears every other same-copy run_mt5.py process and spawns
    immediately — when he starts it, it starts. ``proc_run`` is the
    the production enumerator).  Legacy --mt5-supervisor /
    --supervisor-token flags in the argv (an old autostart line)
    are stripped before the child spawns, so they never reach
    the engine child's argparse."""
    # perf17: inspect/uuid are supervisor-only; importing them
    # here keeps the engine child (and plain entry import) from
    # paying inspect's dis/ast/tokenize chain at cold start.
    import inspect
    import uuid

    # The supervisor names its own code first — including the
    # resolved script path, so a second copy of the checkout is
    # named, not just its HEAD (2026-12-07 round 3: the box ran
    # stale code after a ship and the screenshot could not say
    # which code it was on).
    if not isinstance(argv, (list, tuple)) or not all(
            type(a) is str for a in argv):
        # A bare string argv iterated into per-character child
        # arguments; junk argv is a loud refusal, never a spawn.
        print(f"MT5 supervisor: unreadable argv {argv!r:.80} — "
              f"not starting", flush=True)
        return 1
    argv = list(argv)
    print(f"MT5 supervisor: code version: {_engine_code_version()} "
          f"— {Path(__file__).resolve()}", flush=True)
    # The supervisor's OWN alerts (give-up, live twin) read
    # GS_TELEGRAM_* from the environment; a fresh PowerShell or
    # the S4U autostart task has none — they live in .env, which
    # only the engine child loaded.  Load it here too or every
    # supervisor alert silently no-ops exactly when it matters.
    _load_dotenv()
    _mem = _memory_line_supervisor("supervisor startup")
    if _mem:
        print(_mem, flush=True)
    if spawn is None:
        spawn = _default_spawn
    if sleep_fn is None:
        sleep_fn = time.sleep
    # Lived-time is monotonic in production: a wall-clock step
    # (NTP, manual change) made a long-lived child read rapid
    # (give-up after healthy runs) or a rapid death read
    # long-lived (crash loop never gives up).  An injected
    # now_fn is the test seam for both clocks.
    _now_injected = now_fn is not None
    if now_fn is None:
        now_fn = time.time

    def _safe_now():
        """now_fn() or None on junk/raising — EVERY call, not
        just the first: a junk second reading used to crash the
        loop in the lived-time subtraction after the death."""
        try:
            value = now_fn()
        except Exception:  # noqa: BLE001 - junk clock, named below
            return None
        if isinstance(value, bool) \
                or not isinstance(value, (int, float)):
            return None
        # Bound BEFORE isfinite/float: a huge int clock raised
        # OverflowError and killed the supervisor loop.
        if not -1e11 < value < 1e11 or not math.isfinite(value):
            return None
        return float(value)

    # Junk bound = unbounded (production semantics), never a
    # crash comparing attempt > "2" / NaN looping oddly / True
    # meaning 1.
    if isinstance(max_attempts, bool) \
            or not isinstance(max_attempts, int) \
            or max_attempts < 0:
        max_attempts = None
    # Spawn shape decided by SIGNATURE, before any spawn: the
    # old except-TypeError retry re-spawned when the spawn
    # raised TypeError internally (after side effects — a
    # second engine).  A spawn that cannot take log_path is
    # called without it, once; any TypeError it then raises is
    # a spawn failure, never a retry.
    try:
        _params = inspect.signature(spawn).parameters
        _spawn_takes_log = "log_path" in _params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD
            for p in _params.values())
    except Exception:  # noqa: BLE001 - junk spawn callable
        _spawn_takes_log = True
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
    argv = _strip_legacy_supervisor_flags(argv)
    attempt = 0
    rapid = 0
    backoff = 2.0
    try:
        # No stand-down remains (2026-12-08 pid 1372): the clear
        # never exits this start. It clears the others and returns
        # False; this start always proceeds to spawn.
        try:
            _startup_clear(
                journal_dir, journal_file, proc_run, alert_fn,
                sleep_fn=sleep_fn,
                privileged_kill=privileged_kill)
        except KeyboardInterrupt:
            print("MT5 supervisor: owner stopped (Ctrl+C) "
                  "during startup clear — not starting",
                  flush=True)
            return 130
        except Exception as exc:  # noqa: BLE001 - clear failure
            # must never kill the start it was clearing for.
            print(f"MT5 supervisor: startup clear FAILED "
                  f"({type(exc).__name__}: {exc}) — starting "
                  f"anyway", flush=True)
            _append_supervisor_log(
                journal_dir,
                f"startup clear failed: {type(exc).__name__}: "
                f"{exc}")
        while True:
            attempt += 1
            if max_attempts is not None and attempt > max_attempts:
                print("MT5 supervisor: max attempts reached — "
                      "stopping", flush=True)
                return 1
            child_start = _safe_now()
            if child_start is None:
                child_start = time.time()
            child_mono = (child_start if _now_injected
                          else time.monotonic())
            child_argv = [sys.executable,
                          str(Path(__file__).resolve()),
                          ENGINE_CHILD_FLAG, *argv]
            env = {**_stored_env(),
                   _SUPERVISOR_PID_ENV: str(os.getpid()),
                   # Force, not setdefault: a preset cp1252
                   # PYTHONIOENCODING in the session must not
                   # re-arm the emoji crash in the child.
                   "PYTHONUTF8": "1",
                   "PYTHONIOENCODING": "utf-8:replace"}
            # Sanitize HERE too, not only in _default_spawn
            # (modes9a): the spawn seam must never receive
            # code-injection / respelled-authority env.
            env = _sanitize_spawn_env(env)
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
            # The engine child is spawned DETACHED (no console,
            # its own process group / session) with stdout/stderr
            # to data/mt5_engine.log — a detached child has no
            # console, so prints MUST go to a file (OOM +
            # RDP-survival fix, 2026-12-10: the bare Popen shared
            # the RDP session, so RDP going down killed the
            # engine and the supervisor with it).
            engine_log = journal_dir / "mt5_engine.log"
            with contextlib.suppress(OSError, ValueError), \
                    _open_append_regular(engine_log) as fh:
                fh.write(
                    f"\n--- engine attempt {attempt} "
                    f"(code version: {_ver}) ---\n")
            try:
                if _spawn_takes_log:
                    proc = spawn(child_argv, env=env,
                                 log_path=engine_log)
                else:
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
                if not _sleep_backoff(sleep_fn, backoff):
                    return 130
                backoff = min(backoff * 2, 60.0)
                continue
            try:
                _poll = getattr(proc, "poll", None) \
                    if proc is not None else None
            except Exception:  # noqa: BLE001 - junk handle
                _poll = None
            if proc is None or not callable(_poll):
                # A spawn that returned no process handle is a
                # spawn failure, not a supervisor crash on
                # proc.poll() with the engine never started.
                rapid += 1
                print(f"MT5 supervisor: FAILED to spawn engine: "
                      f"spawn returned {proc!r:.80} "
                      f"(rapid {rapid})", flush=True)
                if rapid >= _SUPERVISOR_GIVE_UP_RAPID:
                    return _supervisor_give_up(
                        journal_dir, "spawn failed", alert_fn)
                if not _sleep_backoff(sleep_fn, backoff):
                    return 130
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
            except Exception as exc:  # noqa: BLE001 - a broken
                # proc handle is a death, never a supervisor
                # crash that leaves the engine unsupervised.
                print(f"MT5 supervisor: wait FAILED "
                      f"({type(exc).__name__}: {exc}) — "
                      f"treating as engine death", flush=True)
                _terminate_proc(proc)
                rc = "wait-failed"
            if _now_injected:
                _now_after = _safe_now()
                lived = (_now_after - child_mono
                         if _now_after is not None else 0.0)
            else:
                lived = time.monotonic() - child_mono
            if isinstance(lived, bool) or not isinstance(
                    lived, (int, float)) \
                    or not math.isfinite(lived) or lived < 0:
                # Unreadable/backwards lived-time counts RAPID:
                # fail toward give-up, never an infinite
                # crash loop at minimum backoff.
                lived = 0.0
            # A child handle claiming our own pid (or a junk
            # pid) proves nothing: its heartbeat phase and any
            # pid-bound marker are another process's evidence.
            try:
                _child_pid = getattr(proc, "pid", None)
            except Exception:  # noqa: BLE001 - junk handle
                _child_pid = -1
            if _child_pid is not None and (
                    isinstance(_child_pid, bool)
                    or not isinstance(_child_pid, int)
                    or _child_pid <= 0 or _child_pid >= 2 ** 31
                    or _child_pid == os.getpid()):
                # Claimed-but-unprovable: -1 refuses phase/marker
                # binding; a missing pid stays best-effort None.
                _child_pid = -1
            phase = _read_heartbeat_phase(
                journal_dir,
                expected_pid=_child_pid,
                since_wall_ts=child_start)
            named = _describe_returncode(rc)
            if phase:
                named = f"{named} (phase {phase})"
            # Memory at death: if the box is out of memory when
            # the child dies, the next crash names OOM (or rules
            # it out) instead of going silent (OOM + RDP-survival
            # fix, 2026-12-10).
            _mem = _memory_line_supervisor("at engine death")
            if _mem:
                print(_mem, flush=True)
                _append_supervisor_log(journal_dir, _mem)
            # Death snapshot: the run_mt5.py process table at the
            # moment of death, log + journal — if the death
            # recurs, the killer is on the record (2026-12-06:
            # the stale-engine suspect is only proven live by
            # this table, never by guessing). The snapshot also
            # names the child's last heartbeat state, so an exit 1
            # with no traceback names its killer.
            with contextlib.suppress(Exception):
                _snapshot_process_table(
                    journal_dir, journal_file, run=proc_run,
                    attempt=attempt, death=named,
                    child_pid=_child_pid if _child_pid and _child_pid > 0 else None)
            stop_reason = _deliberate_stop_reason(
                journal_dir, child_start,
                expected_pid=_child_pid)
            if stop_reason is not None:
                print(f"MT5 supervisor: deliberate stop "
                      f"({stop_reason}) — not restarting",
                      flush=True)
                return 0
            if rc == _CIRCUIT_EXIT_CODE and \
                    _circuit_settings()["mode"] != "off":
                # Circuit open: the child paged once with the
                # remedy.  Park + probe here (respawn re-reads
                # .env) instead of counting this toward rapid
                # give-up or restart-looping a human-action
                # failure forever.
                _parked = _supervisor_circuit_park(
                    journal_dir, sleep_fn,
                    snapshot_fn=park_snapshot_fn)
                if _parked == "stopped":
                    return 130
                if _parked == "exit":
                    return _CIRCUIT_EXIT_CODE
                rapid = 0
                backoff = 2.0
                continue
            if lived < _SUPERVISOR_RAPID_SECONDS:
                rapid += 1
            else:
                rapid = 0
                backoff = 2.0  # healthy run: backoff starts over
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
            if not _sleep_backoff(sleep_fn, backoff):
                return 130
            if lived < _SUPERVISOR_RAPID_SECONDS:
                backoff = min(backoff * 2, 60.0)
    finally:
        _remove_supervisor_pid_file(pid_file, run_id=run_id)


def _ascii_int_value(text) -> int | None:
    """ASCII int value or None: argparse's int() accepts
    1_0 and unicode digits, and a 5000-digit string raised
    ValueError (int digit cap) out of argparse as a
    traceback, not a console refusal (modes9a)."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not re.fullmatch(r"[+-]?[0-9]+", stripped):
        return None
    if len(stripped.lstrip("+-")) > 18:
        return None
    return int(stripped, 10)


def _ascii_int_arg(text: str) -> int:
    """CLI int, ASCII spelling only (config5c)."""
    value = _ascii_int_value(text)
    if value is None:
        raise argparse.ArgumentTypeError(
            "not an ASCII integer (value redacted)")
    return value


def _ascii_float_value(text) -> float | None:
    """ASCII decimal value or None: nan/inf/underscore/
    unicode spellings reject, and so does a finite spelling
    whose RESULT is inf (1e999, modes9a — the guard checked
    the spelling, never the value)."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
            r"(?:[eE][+-]?[0-9]+)?", stripped):
        return None
    value = float(stripped)
    return value if math.isfinite(value) else None


def _ascii_float_arg(text: str) -> float:
    """CLI float, ASCII decimal only (config5c)."""
    value = _ascii_float_value(text)
    if value is None:
        raise argparse.ArgumentTypeError(
            "not a finite ASCII decimal (value redacted)")
    return value


#: Start flags by destination: contradictory pairs share one
#: destination, so --poll-commands --no-poll-commands and
#: --allow-live --no-allow-live are duplicates, not a sequence.
_FLAG_DESTS = {
    "symbol": "symbol", "terminal-path": "terminal_path",
    "max-ticks": "max_ticks", "risk-pct": "risk_pct",
    "tick-interval": "tick_interval",
    "allow-live": "allow_live", "no-allow-live": "allow_live",
    "journal": "journal",
    "poll-commands": "poll_commands",
    "no-poll-commands": "poll_commands",
    "no-tick-log": "tick_log", "detach": "detach",
    "help": "help",
}


def _argv_guard(parser, argv) -> None:
    """Duplicate/contradictory start flags refuse at the
    console (modes8c): argparse last-wins silently re-moded
    the start.  --help with other arguments likewise refuses.
    config10c: unknown/positional/boolean=value shapes refuse
    HERE with the value redacted — argparse echoed
    --allow-live=<secret> and bare secret positionals into
    stderr verbatim."""
    tokens = list(argv)
    if len(tokens) > 64 or any(
            type(t) is str and len(t) > 8192 for t in tokens):
        parser.error("too many/oversized arguments")
    _value_flags = {"symbol", "terminal-path", "max-ticks",
                    "risk-pct", "tick-interval", "journal"}
    _bool_flags = {"allow-live", "no-allow-live",
                   "poll-commands", "no-poll-commands",
                   "no-tick-log", "detach", "help",
                   "engine-child", "mt5-supervisor"}
    seen: set[str] = set()
    skip_next = False
    for idx, tok in enumerate(tokens):
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            if idx + 1 < len(tokens):
                parser.error(
                    "unrecognized arguments (value redacted)")
            break
        if tok == "--supervisor-token" \
                and idx + 1 < len(tokens) \
                and _supervisor_token_consumes(tokens[idx + 1]):
            skip_next = True
            continue
        if tok in ("-h", "--help"):
            name = "help"
        elif tok.startswith("--") and len(tok) > 2:
            flag, eq, _val = tok[2:].partition("=")
            if flag == "supervisor-token":
                continue
            if flag not in _FLAG_DESTS \
                    and flag not in _bool_flags:
                # A secret spelled as the flag NAME
                # (--<secret>) echoed verbatim (config11c);
                # only a plain lowercase flag word is named.
                _shown = flag if re.fullmatch(
                    r"[a-z]+(?:-[a-z]+)*", flag) \
                    and len(flag) <= 32 else "(redacted)"
                parser.error(
                    "unrecognized arguments: "
                    f"--{_shown} (value redacted)")
            if eq and flag in _bool_flags:
                parser.error(
                    f"argument --{flag}: ignored explicit "
                    "argument (value redacted)")
            name = _FLAG_DESTS.get(flag, flag)
            if flag in _value_flags and not eq \
                    and idx + 1 < len(tokens):
                nxt = tokens[idx + 1]
                if type(nxt) is str and (
                        not nxt.startswith("-")
                        or re.fullmatch(r"-\d+|-\d*\.\d+",
                                        nxt)):
                    skip_next = True
        elif tok.startswith("-") and tok != "-":
            _shown = tok.split("=", 1)[0]
            if not re.fullmatch(r"-[a-zA-Z]", _shown):
                _shown = "-(redacted)"
            parser.error(
                "unrecognized arguments: "
                f"{_shown} (value redacted)")
        else:
            parser.error(
                "unrecognized arguments (value redacted)")
        if name in seen:
            parser.error(
                f"duplicate/contradictory flag for {name} — "
                "state the start mode once")
        seen.add(name)
    if "help" in seen and len(tokens) > 1:
        parser.error("--help takes no other arguments")


def _apply_allow_live(cfg, value) -> None:
    """Tri-state live authority: an explicit flag (True/False)
    wins over the env; absent (None) leaves the env decision
    standing.  The old `if args.allow_live: cfg.allow_live =
    True` could arm live but never countermand it."""
    if value is not None:
        cfg.allow_live = value is True
        # Pin ratchet (config13c): a cfg setter/property
        # that ignores the countermand (callback re-arming
        # allow_live) must refuse the start, never arm.
        try:
            landed = cfg.allow_live
        except Exception:  # noqa: BLE001 - unreadable cfg
            landed = None
        if landed is not (value is True):
            raise RuntimeError(
                "allow_live countermand refused by config "
                "object — refusing to start armed")


def _engine_arg_parser() -> argparse.ArgumentParser:
    """The engine child's CLI, stdlib-only so the supervisor
    fate can validate argv BEFORE spawning: an unknown flag
    (e.g. the dead --fixed-lots) must reject at the console
    with argparse's error, not die inside the detached engine
    child and restart-loop on it.

    allow_abbrev=False: --journ used to parse as --journal in
    the engine while the supervisor's argv scan never saw it —
    the two journaled to different places.  Abbreviations now
    reject at the console, loudly, in both fates."""
    ap = argparse.ArgumentParser(description=__doc__,
                                 allow_abbrev=False)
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
    ap.add_argument("--max-ticks", type=_ascii_int_arg, default=None)
    ap.add_argument("--risk-pct", type=_ascii_float_arg, default=None)
    ap.add_argument("--tick-interval", type=_ascii_float_arg, default=0.25)
    # Tri-state (default None): absent means the ENV decides
    # (GS_MT5_POLL_COMMANDS / GS_MT5_ALLOW_LIVE via from_env,
    # allow-live fail-closed to the exact value "1").  A plain
    # store_true/default-True here overrode GS_MT5_POLL_COMMANDS=0
    # back ON — two getUpdates consumers.
    ap.add_argument("--allow-live", dest="allow_live",
                    action="store_true", default=None,
                    help="allow trading a REAL MT5 account (demo-only by "
                         "default — do not pass this without thinking)")
    # Explicit demo override (modes8c): without it an env/.env
    # GS_MT5_ALLOW_LIVE=1 could not be countermanded at the
    # console, and an autostart tick inherited live authority
    # nobody granted that start.  --no-allow-live always wins
    # over the env; absent, the env decides as before.
    ap.add_argument("--no-allow-live", dest="allow_live",
                    action="store_false", default=None,
                    help="force demo-only for this start, overriding "
                         "GS_MT5_ALLOW_LIVE (autostart passes this: "
                         "an unattended start is never live)")
    ap.add_argument("--journal", type=str, default=None)
    ap.add_argument("--poll-commands", dest="poll_commands",
                    action="store_true", default=None,
                    help="own Telegram getUpdates (default ON)")
    ap.add_argument("--no-poll-commands", dest="poll_commands",
                    action="store_false",
                    help="do NOT poll Telegram commands — overlap window "
                         "while the OANDA loop still polls")
    ap.add_argument("--no-tick-log", dest="tick_log",
                    action="store_false", default=True,
                    help="do NOT log per-day tick CSVs")
    return ap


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
    from goldenswing.execution.gs_memory import MemoryWatch, memory_line
    from goldenswing.execution.mt5_isolated import isolated_pair
    from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
    from goldenswing.feed.mt5 import MT5FeedConfig
    # Memory: log the line at startup and start the watch (a
    # daemon thread: a line every 5 minutes, a TIGHT warning when
    # memory runs low). The next crash names OOM — or rules it
    # out — instead of going silent (OOM + RDP-survival fix,
    # 2026-12-10). The watch never kills the engine: a failure
    # here is suppressed, never fatal.
    with contextlib.suppress(Exception):
        print(memory_line("startup"), flush=True)
        MemoryWatch().start()

    ap = _engine_arg_parser()
    _argv_guard(ap, argv)
    # Trailing "--" (config11c): the guard allows it (nothing
    # after it) but argparse with no positionals rejects it,
    # killing an honest --no-allow-live -- start.
    if argv and argv[-1] == "--":
        argv = argv[:-1]
    args = ap.parse_args(argv)

    journal_path = _engine_journal_path(args.journal)
    if journal_path is not None:
        _enable_faulthandler(journal_path.resolve().parent)
    else:
        _enable_faulthandler(
            Path(__file__).resolve().parent.parent / "data")

    dotenv_path = _dotenv_path()
    dotenv_existed = dotenv_path.is_file()
    dotenv_loaded = _load_dotenv()
    # One stored-row snapshot for every env read below
    # (config7b): non-str/control/bidi values are unset, never
    # a crash or a path/server/chat the terminal reinterprets.
    _env_snapshot = _stored_env()
    _env_index = _build_env_index(_env_snapshot)
    # Config lane: a non-numeric GS_MT5_LOGIN must not crash the
    # engine child into a restart loop — attach to the logged-in
    # terminal (login=None) and say so.
    _login_raw = _env_text(
        "GS_MT5_LOGIN", _index=_env_index) or ""
    login = _parse_mt5_login(_login_raw)
    if _login_raw and login is None:
        # Login value redacted (config10c): account ids do
        # not ride startup diagnostics.
        print("MT5 startup: GS_MT5_LOGIN is not a "
              "valid account login — attaching to the terminal's "
              "logged-in account instead", flush=True)
    # Explicit symbol = passed on the command line OR set via GS_SYMBOL.
    # Only a non-explicit (default) symbol gets auto-detect fallback.
    symbol, symbol_explicit = _resolve_symbol(
        args.symbol, _env_snapshot, _index=_env_index)
    # Blank/whitespace env is unset, never a path/server/
    # password made of spaces (initialize(path="   ") fails
    # where bare initialize() would attach).  A non-blank
    # password is passed EXACTLY — its spaces may be real.
    terminal_path = ((args.terminal_path or "").strip()
                     or _env_text("MT5_TERMINAL_PATH",
                                  _index=_env_index))
    _password = os.environ.get("GS_MT5_PASSWORD")
    feed_cfg = MT5FeedConfig(
        symbol=symbol,
        symbol_explicit=symbol_explicit,
        login=login,
        password=(_password if _password and _password.strip()
                  else None),
        server=_env_text("GS_MT5_SERVER",
                         _index=_env_index),
        terminal_path=terminal_path,
        tick_interval=args.tick_interval)
    cfg = MT5RunnerConfig.from_env(
        symbol=symbol,
        tick_interval=args.tick_interval)
    _apply_allow_live(cfg, args.allow_live)
    cfg.terminal_path = terminal_path
    if args.risk_pct is not None:
        cfg.risk_pct = args.risk_pct
    if journal_path is not None:
        cfg.journal_path = journal_path
    if args.poll_commands is not None:
        cfg.poll_commands = args.poll_commands
    cfg.tick_log = args.tick_log
    # CLI assignments get the same fail-closed validation as env
    # (--risk-pct nan/5, --tick-interval 0 fall back, loudly).
    cfg.validate()
    feed_cfg.tick_interval = cfg.tick_interval
    # Cache dir resolved ONCE from the (validated) journal —
    # single owner is the feed cfg; a custom --journal outside
    # data/ carries its warmup cache beside it, and nothing
    # overwrites this after hello (envelope refusal loop).
    from goldenswing.feed.mt5 import warmup_cache_dir_for_journal
    feed_cfg.warmup_cache_dir = warmup_cache_dir_for_journal(
        cfg.journal_path)

    senders = []
    if _env_text("GS_TELEGRAM_CHAT_ID", _index=_env_index):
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
    # allow_live wired through to the worker executor's demo
    # gate (literal True only; --allow-live / env decision in
    # cfg, fail-closed otherwise).
    feed, executor = isolated_pair(
        feed_cfg, allow_live=cfg.allow_live is True)
    runner = MT5Runner(cfg, feed=feed, executor=executor,
                       senders=senders)
    # The restart loop (2026-12-05 death fix): a crashed engine
    # comes back by itself instead of staying dead until the owner
    # notices and restarts it by hand.
    try:
        stats = _run_with_restart(runner, args.max_ticks)
    except Exception as exc:
        # Circuit open: distinct exit code so the supervisor
        # parks + probes instead of restart-looping a failure
        # only a human can fix.  Named, never a traceback.
        if type(exc).__name__ == "CircuitOpen" and \
                getattr(exc, "exit_code", None) == \
                _CIRCUIT_EXIT_CODE:
            print(f"MT5 engine stopped: {exc} — exiting "
                  f"{_CIRCUIT_EXIT_CODE} (circuit open)",
                  flush=True)
            return _CIRCUIT_EXIT_CODE
        raise
    print(f"MT5 engine stopped: {stats}")
    return 0



def _run_doctor(argv: list[str]) -> int:
    """--doctor fate: one startup preflight verdict (terminal
    responsive? logged-in server/account match? resolved
    symbol? history? cache?) from sacrificial attach-only
    probes, BEFORE burning a full hello.  Exit 0 healthy, 78
    human action needed, 1 transient/not ready.  Credentials
    are never passed to the probe or printed."""
    print(f"MT5 doctor: code version: {_engine_code_version()}",
          flush=True)
    ap = _engine_arg_parser()
    _argv_guard(ap, argv)
    if argv and argv[-1] == "--":
        argv = argv[:-1]
    args = ap.parse_args(argv)
    _load_dotenv()
    _env_snapshot = _stored_env()
    _env_index = _build_env_index(_env_snapshot)
    login = _parse_mt5_login(
        _env_text("GS_MT5_LOGIN", _index=_env_index) or "")
    symbol, symbol_explicit = _resolve_symbol(
        args.symbol, _env_snapshot, _index=_env_index)
    terminal_path = ((args.terminal_path or "").strip()
                     or _env_text("MT5_TERMINAL_PATH",
                                  _index=_env_index))
    from goldenswing.feed.mt5 import run_startup_doctor

    report = run_startup_doctor(
        symbol=symbol, symbol_explicit=symbol_explicit,
        login=login,
        server=_env_text("GS_MT5_SERVER", _index=_env_index),
        terminal_path=terminal_path)
    print(report.render(), flush=True)
    return report.exit_code


def _self_install_autostart(journal_dir: Path) -> None:
    """Provision GS+Devon autostart tasks from inside the
    supervisor (self-provisioning: the first manual start after
    a pull installs survival for every later restart/RDP drop).
    Idempotent, journaled, never blocks or fails the start.
    Opt out: GS_AUTOSTART_SELF_INSTALL=0."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import autostart_lib
        results = autostart_lib.self_install(Path(journal_dir))
        print(f"MT5 supervisor: autostart self-install: "
              f"{results}", flush=True)
    except Exception as exc:  # noqa: BLE001 - never block start
        print(f"MT5 supervisor: autostart self-install "
              f"skipped ({type(exc).__name__})", flush=True)

def _strip_detach(argv):
    """Drop --detach only BEFORE a -- separator: after -- it is
    positional data for argparse to reject, never a fate flag
    this process consumes."""
    out = []
    seen_separator = False
    for arg in argv:
        if arg == "--":
            seen_separator = True
        if arg == "--detach" and not seen_separator:
            continue
        out.append(arg)
    return out


def _has_detach(argv) -> bool:
    for arg in argv:
        if arg == "--":
            return False
        if arg == "--detach":
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    """Fates, by flag (2026-12-07 started-one shape):
    - --doctor: startup preflight verdict, then exit.
    - --engine-child: run the engine directly.
    - --detach: re-spawn the supervisor DETACHED (its own
      process group / session, console output to
      data/mt5_supervisor_console.log) and exit 0 — the child
      is the real supervisor. It carries GS_MT5_DETACHED=1 so
      it does not re-detach in a loop. The running supervisor
      then survives the RDP console closing / the session
      going down (OOM + RDP-survival fix, 2026-12-10).
    - anything else (the plain command): run the supervisor loop
      IN THIS PROCESS — no re-exec, no flag, no token. The
      started supervisor clears every other run_mt5.py process
      once at start and spawns its engine.
    The owner runs the same command as always."""
    if argv is None:
        argv = sys.argv[1:]
    if not isinstance(argv, (list, tuple)) or not all(
            type(a) is str for a in argv):
        # Exact str only (win8c, as _supervise already required):
        # a str subclass lying in __eq__ claimed --engine-child
        # for a stored "--journal" and dispatched an
        # unsupervised engine.
        raise SystemExit(2)
    argv = list(argv)
    # Fate flag ONLY as the first argv token (the spawn shape):
    # --engine-child later, after --, or as a flag value is
    # data/junk for argparse to reject, never a fate switch
    # that turns a supervisor start into an unsupervised engine.
    if argv and argv[0] == ENGINE_CHILD_FLAG:
        _argv_guard(_engine_arg_parser(), argv[1:])
        return _run_engine(_strip_detach(argv[1:]))
    if argv and argv[0] == "--doctor":
        return _run_doctor(argv[1:])
    # Validate the engine argv up front (legacy supervisor
    # flags and --detach are supervisor-fate, not engine args):
    # unknown flags reject here, never in the detached child.
    _argv_guard(_engine_arg_parser(), argv)
    if argv and argv[-1] == "--":
        argv = argv[:-1]
    _engine_arg_parser().parse_args(
        _strip_detach(
            _strip_legacy_supervisor_flags(list(argv))))
    if (_has_detach(argv)
            and _env_text("GS_MT5_DETACHED") != "1"):
        argv = _strip_detach(argv)
        journal_dir = _journal_dir_from_argv(argv)
        # The console log's directory may not exist yet (fresh
        # --journal path): create it, or the detach spawn died
        # opening the log before any supervisor existed.
        try:
            journal_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(f"MT5 supervisor: cannot create journal dir "
                  f"{journal_dir}: {exc} — not detaching",
                  flush=True)
            return 1
        console_log = journal_dir / "mt5_supervisor_console.log"
        env = _sanitize_spawn_env(
            {**_stored_env(), "GS_MT5_DETACHED": "1",
             "PYTHONUTF8": "1",
             "PYTHONIOENCODING": "utf-8:replace"})
        try:
            _default_spawn(
                [sys.executable,
                 str(Path(__file__).resolve()), *argv],
                env=env, log_path=console_log)
        except (OSError, ValueError) as exc:
            print(f"MT5 supervisor: detach spawn FAILED "
                  f"({type(exc).__name__}: {exc}) — no supervisor "
                  f"was started", flush=True)
            return 1
        print("MT5 supervisor: detached — running outside the "
              "RDP console; console output now in "
              f"{console_log}", flush=True)
        return 0
    # --detach is supervisor-fate, never an engine arg: when
    # GS_MT5_DETACHED leaked into the session the flag survived
    # into the child argv and the engine argparse died on it,
    # rapid-looping to give-up.  Strip unconditionally here.
    argv = _strip_detach(argv)
    _self_install_autostart(_journal_dir_from_argv(list(argv)))
    return _supervise(list(argv))


# Callback pin baseline (config14c): captured at import so
# a callback flipping globals before the first load/sanitize
# (evil environ key hash) cannot poison the snapshot.
_PIN_BASELINE = _pin_snapshot()
_PIN_ANCHOR16 = (_pin_copy16(_PIN_BASELINE),
                 _pin_seal16(_PIN_BASELINE))


if __name__ == "__main__":
    raise SystemExit(main())
