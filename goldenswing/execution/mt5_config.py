"""Persisted live config for the MT5 engine (``data/mt5_config.json``).

The Telegram ``/set`` surface may change ONLY the safe keys listed
here.  Everything else — live-trading permission, tokens,
credentials, paths, code — is not a key at all: ``parse_set`` rejects
it, and the error message never echoes the supplied value (a
``/set token <value>`` attempt must not print the value back).

File format (all keys optional; missing keys fall back to defaults)::

    {"max_layers": 0-3,
     "manipulation_filter": true | false,
     "pending_expiry_bars": <retired 2026-12-12: parse_set
     rejects it; a persisted value is inert>,
     "monthly_target": <positive number> | null,
     "disabled_playbooks": ["<name>", ...], "paused": true | false}

``monthly_target`` is DISPLAY-ONLY: the owner's monthly P&L
target, rendered as a progress line on the desk card and the
daily recap when set.  It gates nothing — no order, halt, or
sizing path ever reads it.  Null / missing = unset: the target
line is absent from the renders, never drawn as zero.

Sizing is NOT a key: owner ruling 2026-10-23 revoked the fixed_lots
override — position size comes only from the dynamic risk rule
(``MT5RunnerConfig.risk_pct``), so there is nothing sizing-shaped
for /set to change.  A persisted ``fixed_lots`` key from before
the ruling is dropped by the cleaner like any other unknown key.

The runner loads this file at startup (when it exists) and
``/set`` applies + persists in-process — the file is the durable
record, the runner's config is the live one.  A corrupt file
starts the engine PAUSED on defaults (fail closed, journaled)
rather than silently unpausing and re-enabling every kill
switch; management continues, new signals wait for Resume.
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import unicodedata
from pathlib import Path

from ..state_io import atomic_write_json

#: FUNNEL PATCH §3: these lists are DERIVED from the one playbook
#: registry (``playbook_registry.PLAYBOOK_REGISTRY``) — the runner's
#: roster, the native-clock routes and this manageable set can no
#: longer drift apart.  The registry carries every playbook,
#: including the four range playbooks an earlier hand-maintained
#: copy of this list silently omitted (they could not be killed
#: via /set at all, and _clean dropped their persisted kill
#: entries without a trace).
from .playbook_registry import PLAYBOOK_NAMES as _REGISTRY_NAMES

#: Playbooks the engine may ORDER from: every registered
#: playbook.  There is NO shadow tier (owner order 2026-12-10:
#: no shadow means no shadow, under any name — not a grading
#: tier, not a holding pen, not "flagged off").  A playbook is
#: live and trading, or it is being fixed while staying live.
#: The only off-switch is the manual per-playbook kill switch
#: (``disabled_playbooks``), an operator control, not a tier.
#: Owner directive 2026-10-22: the whole roster executes on the
#: demo; backtests map where a setup historically worked, they
#: never gate this list.  Forward live-demo performance remains
#: the verdict.  Executing playbooks are evaluated AND eligible
#: to order (subject to the per-playbook kill switch and every
#: live gate — hierarchy, confluence floors, regime, news).
EXECUTE_PLAYBOOK_NAMES: tuple[str, ...] = tuple(_REGISTRY_NAMES)
ALL_PLAYBOOK_NAMES: tuple[str, ...] = tuple(_REGISTRY_NAMES)

MAX_LAYERS_MIN = 0
MAX_LAYERS_MAX = 3
PENDING_EXPIRY_MIN = 1
PENDING_EXPIRY_MAX = 24

#: Keys ``/set`` accepts (``playbook.<name>`` handled separately).
SAFE_SCALAR_KEYS = ("max_layers", "manipulation_filter",
                    "pending_expiry_bars", "monthly_target")

#: Every key the persisted file may carry, plus authority-shaped
#: keys it must NEVER carry (live permission, risk caps, secrets):
#: a respelling of either set (case/padding/fullwidth/zero-width/
#: homoglyph) is not a harmless unknown key — silently dropping
#: ``Paused``/``max_layers\u200b`` started the engine unpaused at
#: the loosest layer cap, and an ``allow_live`` line read as
#: inert.  Near-miss/authority keys fail closed (paused) and are
#: journaled via config_problems (config5a).
KNOWN_KEYS = ("max_layers", "manipulation_filter",
              "pending_expiry_bars", "monthly_target",
              "disabled_playbooks", "paused")
AUTHORITY_KEYS = ("allow_live", "live", "live_trading",
                  "trading", "risk_pct", "max_positions",
                  "max_drawdown", "max_drawdown_pct", "token",
                  "password", "secret", "api_key")
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03b1": "a",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03bd": "v", "\u03ba": "k", "\u03b9": "i"})
_INVISIBLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\ufeff\u00ad\u2060"), None)


def _plain_str(value):
    """Stored text of a str (subclass), ignoring lying
    strip/lower/__eq__ overrides (config5a); None if not str."""
    return str.__str__(value) if isinstance(value, str) else None


def _plain_int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int.__int__(value)


def _plain_float(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return float.__float__(value)
    plain = _plain_int(value)
    if plain is None:
        return None
    try:
        return float(plain)
    except OverflowError:
        return None


def _plain_dict(values):
    """Actual stored mapping of a dict (subclass), ignoring
    lying get/__contains__/items overrides; None if not dict."""
    if not isinstance(values, dict):
        return None
    return dict(dict.items(values))


def _plain_seq(value):
    if isinstance(value, list):
        return list.copy(value)
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None)))
    return None


def canonical_token(value) -> str:
    """Respelling-insensitive form: NFKC (fullwidth folds),
    invisible chars and combining marks dropped, homoglyphs
    folded, lowercased.  Lowercase FIRST: an uppercase
    homoglyph (Cyrillic capital A) folded only after the
    confusable map ran, so ``P\\u0410USED`` / a kill entry
    ``SWEEP_REVERS\\u0410L`` never matched (config6a)."""
    text = _plain_str(value)
    if text is None:
        return ""
    # NFKD, not NFKC: composition fused ``l`` + combining
    # acute into a single letter (ĺ) no mark-drop could undo.
    text = unicodedata.normalize("NFKD", text).lower()
    text = text.translate(_INVISIBLE).translate(_CONFUSABLES)
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) not in ("Mn", "Me"))
    return text.strip()


def _squash(text: str) -> str:
    """Separator/affix-insensitive form: ``paused.``,
    ``p.a.u.s.e.d``, ``max-layers``, ``_paused`` and
    ``paused1`` all squash to the key they respell."""
    squashed = re.sub(r"[._\- \t]+", "", canonical_token(text))
    return squashed.strip("0123456789")


def _edit_distance(a: str, b: str, cap: int) -> int:
    """Levenshtein distance, early-out above ``cap``."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            cur = min(row[j] + 1, row[j - 1] + 1,
                      prev + (ca != cb))
            prev, row[j] = row[j], cur
        if min(row) > cap:
            return cap + 1
    return row[-1]


def _near_miss(canon: str) -> bool:
    """A typo'd safety key (``paussed``, ``max_layer``,
    ``disable_playbooks``) is not a harmless unknown key:
    dropping it started the engine unpaused / unkilled.
    Edit distance 1 (2 for long keys) from a known/authority
    key fails closed; honest unknowns (``fixed_lots``,
    ``unknown_session``) stay inert (config6a)."""
    squashed = _squash(canon)
    for known in KNOWN_KEYS + AUTHORITY_KEYS:
        target = _squash(known)
        if squashed == target:
            return True
        cap = 2 if len(target) >= 8 else 1
        if _edit_distance(squashed, target, cap) <= cap:
            return True
    return False


def _safe_repr(value, limit: int = 80) -> str:
    """Bounded repr that never raises: a 100k-char junk value
    or a raising ``__repr__`` must not flood/crash the
    journal, reply or startup path that reports it."""
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 - junk seam
        return f"<{type(value).__name__}>"
    if len(text) > limit:
        text = text[:limit] + f"…<{len(text)} chars>"
    return text


_KILL_BY_SQUASH: dict[str, tuple[str, ...]] = {}
for _name in ALL_PLAYBOOK_NAMES:
    _KILL_BY_SQUASH[_squash(_name)] = (
        *_KILL_BY_SQUASH.get(_squash(_name), ()), _name)


def _kill_names(entry) -> tuple[str, ...]:
    """Playbooks a kill entry names, respelling-insensitively:
    combining-mark / separator / affix / uppercase-homoglyph
    spellings still kill — dropping one re-enabled the
    playbook the file tried to switch off.  An ambiguous
    squash (``qm_m1``/``qm_m5``) kills every candidate:
    killing extra is the fail-closed side (config6a)."""
    canon = canonical_token(entry)
    if canon in ALL_PLAYBOOK_NAMES:
        return (canon,)
    return _KILL_BY_SQUASH.get(_squash(canon), ())


def _bad_keys(values: dict) -> list[str]:
    """Near-miss known keys + any authority key, named."""
    bad = []
    for key in values:
        canon = canonical_token(key)
        if canon in AUTHORITY_KEYS or (
                canon in KNOWN_KEYS and key != canon) or (
                canon not in KNOWN_KEYS and _near_miss(canon)) or (
                _plain_str(key) is None or not re.fullmatch(
                    r"[A-Za-z0-9_.-]+", _plain_str(key))):
            bad.append(_plain_str(key) or _safe_repr(key))
    return sorted(bad)



def defaults() -> dict:
    """Default live config (sizing is dynamic-only — no key)."""
    return {"max_layers": 3,
            "manipulation_filter": True, "pending_expiry_bars": 4,
            "monthly_target": None,
            "disabled_playbooks": [], "paused": False}


def _clean_monthly_target(value) -> float | None:
    """A stored monthly target survives only as a positive finite
    number; anything else (text, zero, negative, NaN/inf, a bool)
    is not a target — the key reads unset."""
    val = _plain_float(value)
    if val is None:
        return None
    # Denormal/tiny targets render as 0.00 with infinite
    # progress; a cent is the smallest honest target.
    if not math.isfinite(val) or not 0.01 <= val <= 1e12:
        return None
    return val


def _clean_bool(raw, default: bool) -> bool:
    """Persisted bool: real bools, hand-edited true/false
    words and exact 0/1 ints count; anything else is the
    caller's fail-closed default (paused -> True, filter ->
    True).  2 / 0.0 / "junk" are not bools."""
    if isinstance(raw, bool):
        return raw
    plain = _plain_int(raw)
    if plain in (0, 1):
        return bool(plain)
    text = _plain_str(raw)
    if text is not None:
        low = text.strip().lower()
        if low in ("on", "true", "1", "yes"):
            return True
        if low in ("off", "false", "0", "no"):
            return False
    return default


def _clean_int(raw, lo: int, hi: int) -> int | None:
    """Persisted whole number in [lo, hi] or None.  Bools,
    non-integral floats, NaN/inf, unicode digits and underscore
    spellings are corrupt, never coerced; hand-edited ASCII
    strings ("02", "-0", " 1 ") are the number they spell."""
    if isinstance(raw, bool):
        return None
    text = _plain_str(raw)
    if text is not None:
        text = text.strip()
        if not re.fullmatch(r"[+-]?[0-9]{1,10}", text):
            return None
        raw = int(text)
    if isinstance(raw, float):
        plain_f = float.__float__(raw)
        if not plain_f.is_integer():
            return None
        raw = int(plain_f)
    plain = _plain_int(raw)
    if plain is None or not lo <= plain <= hi:
        return None
    return plain


def config_problems(values) -> list[str]:
    """Persisted-config shapes _clean cannot honour — each one
    journaled at startup, never silent (config lane): a broken
    kill-switch shape or an unparseable pause must not read as
    'all enabled, unpaused'."""
    values = _plain_dict(values)
    if values is None:
        return ["persisted config is not a JSON object"]
    problems = [
        f"config key {_safe_repr(key)} is a respelled/"
        "authority key — "
        "engine starts PAUSED (fail closed)"
        for key in _bad_keys(values)]
    if "paused" in values and not isinstance(values["paused"], bool) \
            and _clean_bool(values["paused"], None) is None:
        problems.append(
            f"paused={_safe_repr(values['paused'])} "
            "unparseable — engine "
            "starts PAUSED (fail closed)")
    if "disabled_playbooks" in values and not isinstance(
            values["disabled_playbooks"], list):
        problems.append(
            "disabled_playbooks is not a list — kill-switch "
            "entries could not be read")
    # Unhonoured scalar shapes are journaled too: a junk
    # max_layers silently reading as the default 3 LOOSENS the
    # layer cap the file tried to set, and a junk filter value
    # silently reading ON must be a visible fact.
    if "manipulation_filter" in values and _clean_bool(
            values["manipulation_filter"], None) is None:
        problems.append(
            f"manipulation_filter="
            f"{_safe_repr(values['manipulation_filter'])} "
            "unparseable — filter stays ON (fail closed)")
    for key, lo, hi in (("max_layers", MAX_LAYERS_MIN,
                         MAX_LAYERS_MAX),
                        ("pending_expiry_bars", PENDING_EXPIRY_MIN,
                         PENDING_EXPIRY_MAX)):
        if key in values and _clean_int(
                values[key], lo, hi) is None:
            problems.append(
                f"{key}={_safe_repr(values[key])} unparseable/"
                f"out of range — default {defaults()[key]} "
                "stands")
    return problems


def _clean(values: dict) -> dict:
    """Merge stored values over defaults, dropping unknown keys."""
    out = defaults()
    values = _plain_dict(values)
    if values is None:
        # A non-object config cannot prove the engine was not
        # paused/killed — fail closed.
        out["paused"] = True
        return out
    for key in ("max_layers", "pending_expiry_bars"):
        lo, hi = ((MAX_LAYERS_MIN, MAX_LAYERS_MAX)
                  if key == "max_layers"
                  else (PENDING_EXPIRY_MIN, PENDING_EXPIRY_MAX))
        val = _clean_int(values.get(key), lo, hi)
        if val is not None:
            out[key] = val
    out["manipulation_filter"] = _clean_bool(
        values.get("manipulation_filter"), True)
    out["monthly_target"] = _clean_monthly_target(
        values.get("monthly_target"))
    # Unparseable paused fails CLOSED (paused); absent = default.
    out["paused"] = (_clean_bool(values["paused"], True)
                     if "paused" in values else False)
    # A kill entry respelled (zero-width/fullwidth/homoglyph)
    # still kills: dropping it re-enabled the playbook the
    # file tried to switch off (config5a).
    out["disabled_playbooks"] = sorted(
        {name for n in _disabled_entries(values)
         for name in _kill_names(n)})
    if _bad_keys(values):
        out["paused"] = True
    return out


def _disabled_entries(values) -> list:
    """Persisted ``disabled_playbooks`` as a list of exact name
    strings.  A bare string is ONE name (never iterated into
    characters, never silently dropped — it is a kill switch);
    non-string entries are not names and never match, and an
    entry whose ``__str__`` raises cannot crash startup."""
    values = _plain_dict(values)
    if values is None:
        return []
    disabled = values.get("disabled_playbooks")
    text = _plain_str(disabled)
    if text is not None:
        return [text]
    seq = _plain_seq(disabled)
    if seq is not None:
        return [s for n in seq
                if (s := _plain_str(n)) is not None]
    return []


def unknown_disabled_names(values) -> list[str]:
    """Persisted ``disabled_playbooks`` entries that are NOT real
    playbooks — the entries :func:`_clean` will drop.  Dropping is
    correct (a typo must not invent a playbook), but it must never
    be silent again: the runner journals this list at startup so a
    vanished kill-switch entry is a visible fact, not a mystery."""
    values = _plain_dict(values)
    if values is None:
        return []
    disabled = values.get("disabled_playbooks")
    if _plain_str(disabled) is not None:
        entries = [_plain_str(disabled)]
    elif _plain_seq(disabled) is not None:
        entries = _plain_seq(disabled)
    else:
        return []
    unknown = []
    for n in entries:
        # Whitespace/case hand-edits are honoured by _clean, so
        # they are not "unknown" here either.
        if _kill_names(n):
            continue
        text = _plain_str(n)
        unknown.append(text[:80] if text is not None
                       else _safe_repr(n))
    return sorted(set(unknown))


def dropped_monthly_target(values) -> bool:
    """True when a stored ``monthly_target`` is present but NOT a
    valid target — :func:`_clean` will read it as unset.  Dropping
    is correct (a corrupt value must not crash a render or invent
    a number), but like a vanished kill-switch entry it must never
    be silent: the runner journals this at startup.  An absent key
    or an explicit null is a legitimately unset target, not a
    drop."""
    values = _plain_dict(values)
    if values is None or "monthly_target" not in values:
        return False
    raw = values.get("monthly_target")
    if raw is None:
        return False
    return _clean_monthly_target(raw) is None


def _parse_bool(raw: str) -> bool | None:
    text = _plain_str(raw)
    if text is None:
        return None
    low = text.strip().lower()
    if low in ("on", "true", "1", "yes"):
        return True
    if low in ("off", "false", "0", "no"):
        return False
    return None


def parse_set(key: str, raw_value: str) -> tuple[dict | None, str | None]:
    """Validate one ``/set <key> <value>``.  Returns (change, error).

    ``change`` is a dict the runner applies (``{"field": ..., "value":
    ...}`` or ``{"field": "playbook", "name": ..., "value": bool}``).
    ``error`` never echoes the supplied value.
    """
    plain_key = _plain_str(key)
    key = plain_key.strip().lower() if plain_key else ""
    plain_value = _plain_str(raw_value)
    if plain_value is None:
        return None, "value must be text (on/off, a number)."
    raw_value = plain_value.strip()
    if _squash(key) in ("pause", "paused"):
        return None, ("pause is not a /set key — use the Pause / Resume "
                      "buttons (confirm required).")
    if _squash(key) in {_squash(k) for k in AUTHORITY_KEYS}:
        return None, ("live-trading permission can never be changed "
                      "from Telegram.")
    if key.startswith("playbook."):
        name = key.split(".", 1)[1]
        if name not in ALL_PLAYBOOK_NAMES:
            # A respelled name the operator plainly meant
            # resolves (kill switch must land); an ambiguous
            # squash refuses rather than toggling a guess.
            resolved = _kill_names(name)
            if len(resolved) != 1:
                return None, (f"unknown playbook "
                              f"{_safe_repr(name)} — /config lists "
                              f"the playbooks that exist.")
            name = resolved[0]
        enabled = _parse_bool(raw_value)
        if enabled is None:
            return None, (f"playbook.{name} takes on/off.")
        return {"field": "playbook", "name": name, "value": enabled}, None
    if key not in SAFE_SCALAR_KEYS:
        return None, (f"{_safe_repr(key)} is not a safe /set key.  "
                      f"Safe keys: "
                      f"max_layers, manipulation_filter, "
                      f"monthly_target, "
                      f"playbook.<name>.")
    if key == "max_layers":
        # ASCII digits only: int() also accepts "+2", "1_0" and
        # non-ASCII digits — spellings Telegram never sends.
        if not raw_value or not all(
                "0" <= c <= "9" for c in raw_value) \
                or len(raw_value.lstrip("0")) > 2:
            return None, "max_layers takes a whole number (0–3)."
        val = int(raw_value)
        if not MAX_LAYERS_MIN <= val <= MAX_LAYERS_MAX:
            return None, (f"max_layers out of range "
                          f"({MAX_LAYERS_MIN}–{MAX_LAYERS_MAX}).")
        return {"field": "max_layers", "value": val}, None
    if key == "manipulation_filter":
        enabled = _parse_bool(raw_value)
        if enabled is None:
            return None, "manipulation_filter takes on/off."
        return {"field": "manipulation_filter", "value": enabled}, None
    if key == "pending_expiry_bars":
        # Owner correction 2026-12-12: pendings never expire by
        # bar count.  The key is deprecated — explain, never
        # silently accept a setting that does nothing.
        return None, ("pending_expiry_bars is retired: a pending "
                      "lives while its setup's validity conviction "
                      "holds under re-judgment every bar, and dies "
                      "when conviction collapses — never after N "
                      "bars.  Nothing to set.")
    if key == "monthly_target":
        if raw_value.strip().lower() in ("off", "none", "clear"):
            return {"field": "monthly_target", "value": None}, None
        # Plain ASCII decimal only: float() also accepts "1_000",
        # "nan"/"inf" spellings and non-ASCII digits.
        if not re.fullmatch(
                r"[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?", raw_value):
            return None, ("monthly_target takes a positive amount "
                          "(e.g. 500) or off.")
        val = float(raw_value)
        if not math.isfinite(val) or not 0.01 <= val <= 1e12:
            return None, ("monthly_target takes a positive amount "
                          "(e.g. 500) or off.")
        return {"field": "monthly_target", "value": val}, None
    return None, f"{_safe_repr(key)} is not a safe /set key."


def describe_change(change: dict) -> str:
    """Human-readable form of a parsed change.  Never raises:
    a junk change dict renders as junk, it does not crash the
    reply path that was reporting it."""
    change = _plain_dict(change)
    if change is None:
        return "change = <not a dict>"
    if _plain_str(change.get("field")) == "playbook":
        _n = _plain_str(change.get("name"))
        return (f"playbook.{_n[:80] if _n else _n} = "
                f"{'on' if _clean_bool(change.get('value'), False) else 'off'}")
    if _plain_str(change.get("field")) == "monthly_target":
        if change.get("value") is None:
            return "monthly_target = off (target line hidden)"
        val = _clean_monthly_target(change.get("value"))
        if val is None:
            return "monthly_target = ? (unparseable)"
        return f"monthly_target = {val:,.2f}"
    field = _plain_str(change.get("field"))
    return (f"{field[:80] if field else field} = "
            f"{_safe_repr(change.get('value'))}")


class LiveConfigStore:
    """Atomic JSON store for the MT5 live config."""

    def __init__(self, path: str | Path):
        # Junk path refused named at the seam: an int/None/
        # empty/NUL/oversized path used to crash Path() with a
        # bare TypeError (or read "." as the config).
        try:
            raw = os.fspath(path) if isinstance(
                path, (str, os.PathLike)) else None
        except Exception as exc:  # noqa: BLE001 - junk seam
            raise ValueError(
                f"config path unreadable: {type(exc).__name__}"
            ) from None
        text = _plain_str(raw)
        if text is not None:
            if not text.strip() or "\x00" in text \
                    or len(text) > 4096:
                raise ValueError("config path degenerate")
            raw = text
        elif not isinstance(raw, bytes) or not raw \
                or b"\x00" in raw or len(raw) > 4096:
            raise ValueError(
                f"config path must be str/Path, got "
                f"{type(path).__name__}")
        self.path = Path(raw)
        #: Why the last load could not honour the file (None =
        #: clean or absent).  The runner journals it — a corrupt
        #: config must never silently unpause / re-enable.
        self.load_error: str | None = None
        self.problems: list[str] = []
        #: Raw parsed object of the last load ({} when absent/
        #: unreadable) so the runner journals dropped entries
        #: from the SAME read, not a second racy re-read.
        self.values: dict = {}

    def load(self) -> dict:
        self.load_error = None
        self.problems = []
        self.values = {}
        if not os.path.lexists(self.path):
            return defaults()
        try:
            # lexists, not exists: a DANGLING config symlink
            # read as absent and started unpaused on defaults;
            # a FIFO blocked read_bytes forever.  Open
            # non-blocking, fstat-regular, capped (config5a).
            # A symlink to a regular file still loads.
            fd = os.open(self.path, os.O_RDONLY
                         | getattr(os, "O_NONBLOCK", 0))
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError(
                        "config path is not a regular file")
                chunks, remaining = [], 1_000_001
                while remaining > 0:
                    chunk = os.read(fd, remaining)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                raw_bytes = b"".join(chunks)
            finally:
                os.close(fd)
            if len(raw_bytes) > 1_000_000:
                # The real config is a few hundred bytes; a
                # megabyte-plus file is corrupt/hostile, and
                # parsing it is a startup memory sink.
                raise ValueError(
                    f"config file is {len(raw_bytes)} bytes "
                    "(> 1MB cap)")
            # A PowerShell/Notepad-edited config is UTF-16 or
            # UTF-8-BOM: a bare utf-8 read raised
            # UnicodeDecodeError out of load() (startup crash)
            # or JSONDecodeError on the BOM (config silently
            # dropped to paused defaults).  Decode by BOM,
            # the dotenv shape.
            # Strict decode (config5a): errors="replace"
            # mangled a corrupt byte inside a safety key
            # (paus\xffed) into a dropped key + unpaused
            # start.  UTF-32 checked before UTF-16 (its LE
            # BOM starts with the UTF-16 LE BOM); no BOM:
            # UTF-8, else cp1252 (the Windows ANSI editor).
            if raw_bytes.startswith((b"\xff\xfe\x00\x00",
                                     b"\x00\x00\xfe\xff")):
                text = raw_bytes.decode("utf-32")
            elif raw_bytes.startswith((b"\xff\xfe",
                                       b"\xfe\xff")):
                text = raw_bytes.decode("utf-16")
            else:
                try:
                    text = raw_bytes.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw_bytes.decode("cp1252")
            duplicates: list[str] = []

            def _pairs(pairs):
                obj = {}
                for k, v in pairs:
                    if k in obj:
                        duplicates.append(k)
                    obj[k] = v
                return obj

            def _constant(name):
                # Bare NaN/Infinity are not JSON; json.loads
                # accepts them by default and a NaN target
                # silently read as unset while paused=false
                # rode through.  Strict: corrupt file.
                raise ValueError(f"non-JSON constant {name}")

            values = json.loads(
                text, object_pairs_hook=_pairs,
                parse_constant=_constant)
            if duplicates:
                # {"paused": true, "paused": false} — last-wins
                # silently unpaused and re-loosened max_layers.
                # A duplicated key is a corrupt shape: fail
                # closed on paused defaults, journaled.
                raise ValueError(
                    "duplicate config key(s): "
                    + ", ".join(sorted(set(duplicates))))
        except (OSError, ValueError, RecursionError) as exc:
            # ValueError covers JSONDecodeError AND the int
            # digit-limit crash on a 5000-digit number (a plain
            # ValueError that used to escape load() and kill
            # startup); RecursionError covers deep nesting.
            self.load_error = (
                "persisted config unreadable "
                f"({str(exc)[:200]}) — engine starts PAUSED "
                "with defaults (fail closed)")
            out = defaults()
            out["paused"] = True
            return out
        self.values = _plain_dict(values) or {}
        self.problems = config_problems(values)
        return _clean(values)

    def save(self, values: dict) -> None:
        clean = _clean(values)
        atomic_write_json(self.path, clean, indent=2,
                          sort_keys=True)

    # ---------------------------------------------------------- runner glue
    def apply_to(self, cfg) -> None:
        """Apply persisted values onto an ``MT5RunnerConfig``."""
        values = self.load()
        # Paused FIRST and forced on any failure: applying it
        # last left the engine unpaused (with loosened layers
        # already set) when a mid-apply assignment raised.
        try:
            cfg.paused = values["paused"]
            cfg.layer_max_layers = values["max_layers"]
            cfg.manipulation_filter = values["manipulation_filter"]
            cfg.pending_expiry_bars = values["pending_expiry_bars"]
            cfg.monthly_target = values["monthly_target"]
            cfg.disabled_playbooks = tuple(
                values["disabled_playbooks"])
        except Exception:
            try:
                cfg.paused = True
            except Exception:  # noqa: BLE001,S110 - best effort
                pass
            raise

    def snapshot_from(self, cfg) -> dict:
        """Current live values from an ``MT5RunnerConfig``.

        Sizing truth (owner ruling 2026-10-23): dynamic risk
        sizing is the sole path — the snapshot reports the
        configured risk rule (``risk_pct``), never a lot count."""
        # The cfg object is not trusted either: a junk-typed
        # field ("false" string, NaN target, inf risk) must
        # render cleaned, never as a truthy string / NaN line.
        # _clean is the one cleaner — snapshot goes through it.
        # Each field read ONCE: a flipping ``paused`` property
        # showed True to hasattr and False to the snapshot.
        def _once(name, default):
            try:
                return getattr(cfg, name)
            except AttributeError:
                return default
            except Exception:  # noqa: BLE001 - junk seam
                return default

        _layers = _once("layer_max_layers", None)
        if _layers is None:
            _layers = _once("max_layers", 3)
        _absent = object()
        _paused = _once("paused", _absent)
        _disabled = _once("disabled_playbooks", ())
        cleaned = _clean({
            "max_layers": _layers,
            "manipulation_filter": _once(
                "manipulation_filter", True),
            "pending_expiry_bars": _once(
                "pending_expiry_bars", 4),
            "monthly_target": _once("monthly_target", None),
            "disabled_playbooks": _disabled
            if _disabled is not None else (),
            # Absent paused = False; present-but-junk fails
            # closed inside _clean (paused True).
            **({"paused": _paused} if _paused is not _absent
               else {}),
        })
        _risk = _plain_float(_once("risk_pct", None))
        if _risk is None or not math.isfinite(_risk) \
                or not 0 < _risk <= 1.0:
            # Negative/huge risk rendered as the sizing truth.
            _risk = None
        disabled = set(cleaned["disabled_playbooks"])
        return {
            "sizing_mode": "risk",
            "risk_pct": _risk,
            "max_layers": cleaned["max_layers"],
            "manipulation_filter": cleaned["manipulation_filter"],
            "pending_expiry_bars": cleaned["pending_expiry_bars"],
            "monthly_target": cleaned["monthly_target"],
            "disabled_playbooks": cleaned["disabled_playbooks"],
            "paused": cleaned["paused"],
            "playbooks": {name: name not in disabled
                          for name in ALL_PLAYBOOK_NAMES},
        }
