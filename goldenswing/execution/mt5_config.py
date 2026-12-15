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
import re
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
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or not 0 < val <= 1e12:
        return None
    return val


def _clean_bool(raw, default: bool) -> bool:
    """Persisted bool: real bools and hand-edited true/false
    words count; anything else is the caller's fail-closed
    default (paused -> True, filter -> True)."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("on", "true", "1", "yes"):
            return True
        if low in ("off", "false", "0", "no"):
            return False
    return default


def config_problems(values) -> list[str]:
    """Persisted-config shapes _clean cannot honour — each one
    journaled at startup, never silent (config lane): a broken
    kill-switch shape or an unparseable pause must not read as
    'all enabled, unpaused'."""
    if not isinstance(values, dict):
        return ["persisted config is not a JSON object"]
    problems = []
    if "paused" in values and not isinstance(values["paused"], bool) \
            and _clean_bool(values["paused"], None) is None:
        problems.append(
            f"paused={values['paused']!r} unparseable — engine "
            "starts PAUSED (fail closed)")
    if "disabled_playbooks" in values and not isinstance(
            values["disabled_playbooks"], list):
        problems.append(
            "disabled_playbooks is not a list — kill-switch "
            "entries could not be read")
    return problems


def _clean(values: dict) -> dict:
    """Merge stored values over defaults, dropping unknown keys."""
    out = defaults()
    if not isinstance(values, dict):
        # A non-object config cannot prove the engine was not
        # paused/killed — fail closed.
        out["paused"] = True
        return out
    for key in ("max_layers", "pending_expiry_bars"):
        raw = values.get(key)
        if isinstance(raw, bool):
            continue
        if isinstance(raw, float) and not raw.is_integer():
            continue  # 2.9 layers is a corrupt value, not 2
        try:
            val = int(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if isinstance(raw, str) and raw.strip() not in (
                str(val), f"+{val}"):
            continue
        lo, hi = ((MAX_LAYERS_MIN, MAX_LAYERS_MAX)
                  if key == "max_layers"
                  else (PENDING_EXPIRY_MIN, PENDING_EXPIRY_MAX))
        if lo <= val <= hi:
            out[key] = val
    out["manipulation_filter"] = _clean_bool(
        values.get("manipulation_filter"), True)
    out["monthly_target"] = _clean_monthly_target(
        values.get("monthly_target"))
    # Unparseable paused fails CLOSED (paused); absent = default.
    out["paused"] = (_clean_bool(values["paused"], True)
                     if "paused" in values else False)
    out["disabled_playbooks"] = sorted(
        {n for n in _disabled_entries(values)
         if n in ALL_PLAYBOOK_NAMES})
    return out


def _disabled_entries(values) -> list:
    """Persisted ``disabled_playbooks`` as a list of exact name
    strings.  A bare string is ONE name (never iterated into
    characters, never silently dropped — it is a kill switch);
    non-string entries are not names and never match, and an
    entry whose ``__str__`` raises cannot crash startup."""
    if not isinstance(values, dict):
        return []
    disabled = values.get("disabled_playbooks")
    if isinstance(disabled, str):
        return [disabled]
    if isinstance(disabled, (list, tuple)):
        return [n for n in disabled if isinstance(n, str)]
    return []


def unknown_disabled_names(values) -> list[str]:
    """Persisted ``disabled_playbooks`` entries that are NOT real
    playbooks — the entries :func:`_clean` will drop.  Dropping is
    correct (a typo must not invent a playbook), but it must never
    be silent again: the runner journals this list at startup so a
    vanished kill-switch entry is a visible fact, not a mystery."""
    if not isinstance(values, dict):
        return []
    disabled = values.get("disabled_playbooks")
    if isinstance(disabled, str):
        entries = [disabled]
    elif isinstance(disabled, (list, tuple)):
        entries = list(disabled)
    else:
        return []
    unknown = []
    for n in entries:
        if isinstance(n, str) and n in ALL_PLAYBOOK_NAMES:
            continue
        try:
            unknown.append(str(n))
        except Exception:  # noqa: BLE001 - unreadable entry
            unknown.append(f"<{type(n).__name__}>")
    return sorted(set(unknown))


def dropped_monthly_target(values) -> bool:
    """True when a stored ``monthly_target`` is present but NOT a
    valid target — :func:`_clean` will read it as unset.  Dropping
    is correct (a corrupt value must not crash a render or invent
    a number), but like a vanished kill-switch entry it must never
    be silent: the runner journals this at startup.  An absent key
    or an explicit null is a legitimately unset target, not a
    drop."""
    if not isinstance(values, dict) or "monthly_target" not in values:
        return False
    raw = values.get("monthly_target")
    if raw is None:
        return False
    return _clean_monthly_target(raw) is None


def _parse_bool(raw: str) -> bool | None:
    low = raw.strip().lower()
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
    key = key.strip().lower() if isinstance(key, str) else ""
    if not isinstance(raw_value, str):
        return None, "value must be text (on/off, a number)."
    raw_value = raw_value.strip()
    if key in ("pause", "paused"):
        return None, ("pause is not a /set key — use the Pause / Resume "
                      "buttons (confirm required).")
    if key in ("allow_live", "live", "allow-live", "trading",
               "live_trading"):
        return None, ("live-trading permission can never be changed "
                      "from Telegram.")
    if key.startswith("playbook."):
        name = key.split(".", 1)[1]
        if name not in ALL_PLAYBOOK_NAMES:
            return None, (f"unknown playbook {name!r} — /config lists "
                          f"the playbooks that exist.")
        enabled = _parse_bool(raw_value)
        if enabled is None:
            return None, (f"playbook.{name} takes on/off.")
        return {"field": "playbook", "name": name, "value": enabled}, None
    if key not in SAFE_SCALAR_KEYS:
        return None, (f"{key!r} is not a safe /set key.  Safe keys: "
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
        if not math.isfinite(val) or not 0 < val <= 1e12:
            return None, ("monthly_target takes a positive amount "
                          "(e.g. 500) or off.")
        return {"field": "monthly_target", "value": val}, None
    return None, f"{key!r} is not a safe /set key."  # unreachable


def describe_change(change: dict) -> str:
    """Human-readable form of a parsed change (parsed values only)."""
    if change.get("field") == "playbook":
        return (f"playbook.{change['name']} = "
                f"{'on' if change['value'] else 'off'}")
    if change.get("field") == "monthly_target":
        if change.get("value") is None:
            return "monthly_target = off (target line hidden)"
        val = float(change["value"])
        return f"monthly_target = {val:,.2f}"
    return f"{change.get('field')} = {change.get('value')}"


class LiveConfigStore:
    """Atomic JSON store for the MT5 live config."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        #: Why the last load could not honour the file (None =
        #: clean or absent).  The runner journals it — a corrupt
        #: config must never silently unpause / re-enable.
        self.load_error: str | None = None
        self.problems: list[str] = []

    def load(self) -> dict:
        self.load_error = None
        self.problems = []
        if not self.path.exists():
            return defaults()
        try:
            raw_bytes = self.path.read_bytes()
            # A PowerShell/Notepad-edited config is UTF-16 or
            # UTF-8-BOM: a bare utf-8 read raised
            # UnicodeDecodeError out of load() (startup crash)
            # or JSONDecodeError on the BOM (config silently
            # dropped to paused defaults).  Decode by BOM,
            # the dotenv shape.
            if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = raw_bytes.decode("utf-16",
                                        errors="replace")
            else:
                text = raw_bytes.decode("utf-8-sig",
                                        errors="replace")
            values = json.loads(text)
        except (OSError, json.JSONDecodeError) as exc:
            self.load_error = (
                f"persisted config unreadable ({exc}) — engine "
                "starts PAUSED with defaults (fail closed)")
            out = defaults()
            out["paused"] = True
            return out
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
        cfg.layer_max_layers = values["max_layers"]
        cfg.manipulation_filter = values["manipulation_filter"]
        cfg.pending_expiry_bars = values["pending_expiry_bars"]
        cfg.monthly_target = values["monthly_target"]
        cfg.disabled_playbooks = tuple(values["disabled_playbooks"])
        cfg.paused = values["paused"]

    def snapshot_from(self, cfg) -> dict:
        """Current live values from an ``MT5RunnerConfig``.

        Sizing truth (owner ruling 2026-10-23): dynamic risk
        sizing is the sole path — the snapshot reports the
        configured risk rule (``risk_pct``), never a lot count."""
        _raw_disabled = getattr(cfg, "disabled_playbooks", ()) or ()
        if isinstance(_raw_disabled, str):
            _raw_disabled = (_raw_disabled,)
        try:
            disabled = {n for n in _raw_disabled
                        if isinstance(n, str)}
        except TypeError:
            disabled = set()
        return {
            "sizing_mode": "risk",
            "risk_pct": getattr(cfg, "risk_pct", None),
            "max_layers": getattr(cfg, "layer_max_layers", 3),
            "manipulation_filter": getattr(
                cfg, "manipulation_filter", True),
            "pending_expiry_bars": getattr(
                cfg, "pending_expiry_bars", 4),
            "monthly_target": getattr(cfg, "monthly_target", None),
            "disabled_playbooks": sorted(
                n for n in disabled if n in ALL_PLAYBOOK_NAMES),
            "paused": bool(getattr(cfg, "paused", False)),
            "playbooks": {name: name not in disabled
                          for name in ALL_PLAYBOOK_NAMES},
        }
