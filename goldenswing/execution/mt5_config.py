"""Persisted live config for the MT5 engine (``data/mt5_config.json``).

The Telegram ``/set`` surface may change ONLY the safe keys listed
here.  Everything else — live-trading permission, tokens,
credentials, paths, code — is not a key at all: ``parse_set`` rejects
it, and the error message never echoes the supplied value (a
``/set token <value>`` attempt must not print the value back).

File format (all keys optional; missing keys fall back to defaults)::

    {"max_layers": 0-3,
     "manipulation_filter": true | false,
     "pending_expiry_bars": 1-24,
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
record, the runner's config is the live one.  A corrupt file falls
back to defaults rather than refusing to start.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path

#: FUNNEL PATCH §3: these lists are DERIVED from the one playbook
#: registry (``playbook_registry.PLAYBOOK_REGISTRY``) — the runner's
#: roster, the native-clock routes and this manageable set can no
#: longer drift apart.  The registry carries all 31 playbooks,
#: including the four range playbooks an earlier hand-maintained
#: copy of this list silently omitted (they could not be killed
#: via /set at all, and _clean dropped their persisted kill
#: entries without a trace).
from .playbook_registry import PLAYBOOK_NAMES as _REGISTRY_NAMES
from .playbook_registry import PLAYBOOK_REGISTRY as _REGISTRY

#: Shadow playbooks: evaluated + logged, never ordered.  DERIVED
#: from the one playbook registry: ANY playbook whose class
#: carries live=False, whatever family it belongs to (ROSTER,
#: range, VOL, TREND, AUCTION, REVERSION, SESSION, NATIVE).
#: ROSTER audit 2026-12-10 demoted nine (inversion, turtle_soup,
#: v_reversal, retracement_trap, order_block, range_qm,
#: range_mean_reversion, range_compression_breakout, narrative)
#: after re-scope experiments failed to restore PF >= 1.10 on
#: both halves — a TREND demotion lands in the same tier when it
#: ships, the same way.  The shadow book still grades them, so
#: the demotion is evidence, not a silent drop.  This supersedes
#: the 2026-10-22 directive's empty shadow list FOR THESE
#: DEMOTIONS ONLY; the directive's rule (a playbook leaves
#: execution via evidence, never silently) still holds.  This
#: derivation is the single source of truth for the tier: the
#: runner's _executes() gate and the shared order boundary both
#: read it, so a demoted playbook is graded but can never order.
SHADOW_PLAYBOOK_NAMES: tuple[str, ...] = tuple(
    s.name for s in _REGISTRY if not s.playbook_class.live)
#: Playbooks the engine may ORDER from (validated set): every
#: registered playbook NOT in the shadow tier.  Executing playbooks
#: are evaluated AND eligible to order (subject to the per-playbook
#: kill switch and every live gate — hierarchy, confluence floors,
#: regime, news).  Owner directive 2026-10-22: the whole roster
#: executes on the demo; backtests map where a setup historically
#: worked, they never gate this list — superseded for the nine
#: ROSTER-demoted playbooks above, whose demotion rests on the
#: re-scope experiments, not on a backtest alone.  Forward live-demo
#: performance remains the verdict for everything still executing.
EXECUTE_PLAYBOOK_NAMES: tuple[str, ...] = tuple(
    n for n in _REGISTRY_NAMES if n not in SHADOW_PLAYBOOK_NAMES)
ALL_PLAYBOOK_NAMES: tuple[str, ...] = (
    EXECUTE_PLAYBOOK_NAMES + SHADOW_PLAYBOOK_NAMES)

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
    if not math.isfinite(val) or val <= 0:
        return None
    return val


def _clean(values: dict) -> dict:
    """Merge stored values over defaults, dropping unknown keys."""
    out = defaults()
    if not isinstance(values, dict):
        return out
    for key in ("max_layers", "pending_expiry_bars"):
        try:
            val = int(values.get(key))
        except (TypeError, ValueError):
            continue
        lo, hi = ((MAX_LAYERS_MIN, MAX_LAYERS_MAX)
                  if key == "max_layers"
                  else (PENDING_EXPIRY_MIN, PENDING_EXPIRY_MAX))
        if lo <= val <= hi:
            out[key] = val
    if isinstance(values.get("manipulation_filter"), bool):
        out["manipulation_filter"] = values["manipulation_filter"]
    out["monthly_target"] = _clean_monthly_target(
        values.get("monthly_target"))
    if isinstance(values.get("paused"), bool):
        out["paused"] = values["paused"]
    disabled = values.get("disabled_playbooks")
    if isinstance(disabled, list):
        out["disabled_playbooks"] = sorted(
            {str(n) for n in disabled if str(n) in ALL_PLAYBOOK_NAMES})
    return out


def unknown_disabled_names(values) -> list[str]:
    """Persisted ``disabled_playbooks`` entries that are NOT real
    playbooks — the entries :func:`_clean` will drop.  Dropping is
    correct (a typo must not invent a playbook), but it must never
    be silent again: the runner journals this list at startup so a
    vanished kill-switch entry is a visible fact, not a mystery."""
    if not isinstance(values, dict):
        return []
    disabled = values.get("disabled_playbooks")
    if not isinstance(disabled, list):
        return []
    return sorted({str(n) for n in disabled
                   if str(n) not in ALL_PLAYBOOK_NAMES})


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
    key = (key or "").strip().lower()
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
                      f"pending_expiry_bars, monthly_target, "
                      f"playbook.<name>.")
    if key == "max_layers":
        try:
            val = int(raw_value)
        except ValueError:
            return None, "max_layers takes a whole number (0–3)."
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
        try:
            val = int(raw_value)
        except ValueError:
            return None, "pending_expiry_bars takes a whole number (1–24)."
        if not PENDING_EXPIRY_MIN <= val <= PENDING_EXPIRY_MAX:
            return None, (f"pending_expiry_bars out of range "
                          f"({PENDING_EXPIRY_MIN}–{PENDING_EXPIRY_MAX}).")
        return {"field": "pending_expiry_bars", "value": val}, None
    if key == "monthly_target":
        if raw_value.strip().lower() in ("off", "none", "clear"):
            return {"field": "monthly_target", "value": None}, None
        try:
            val = float(raw_value)
        except ValueError:
            return None, ("monthly_target takes a positive amount "
                          "(e.g. 500) or off.")
        if not math.isfinite(val) or val <= 0:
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

    def load(self) -> dict:
        try:
            return _clean(json.loads(self.path.read_text()))
        except (OSError, json.JSONDecodeError):
            return defaults()

    def save(self, values: dict) -> None:
        clean = _clean(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=self.path.name + ".",
                                   dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(clean, fh, indent=2, sort_keys=True)
                fh.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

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
        disabled = set(getattr(cfg, "disabled_playbooks", ()) or ())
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
