"""Institutional narrative state machine: HTF Zone -> Liquidity Sweep
-> Displacement -> CHoCH/BOS + FVG -> Entry -> Management -> Exit.

Real traders don't trade isolated indicators or single-bar patterns;
they trade a holistic market narrative.  This machine is that
narrative, as a precise state machine.  AMD maps onto it directly:

    Accumulation  = IDLE / HTF_ZONE_APPROACH
    Manipulation  = LIQUIDITY_SWEEP (stop hunt at the HTF zone)
    Distribution  = INDUCEMENT/DISPLACEMENT -> LTF_CONFIRMATION
                    -> ENTRY -> MANAGEMENT

States (per setup, persisted, survives restarts):

- 0 IDLE: no HTF zone near.  Scan the 3-year zone DB with the
  STATE 1 freshness verifier (``live/freshness.py``): only zones
  that are truly ACTIVE arm; consumed zones log a skip.  No trades.
- 1 HTF_ZONE_APPROACH: price within 0.5 ATR of a fresh ACTIVE
  MAJOR HTF zone (MN1/W1/D1 unmitigated OB / liquidity pool,
  score >= 60; MINOR arms with an extra-confirm flag).  Arm
  the watch; POI band = zone +/- 0.5 ATR.  On entering the POI
  band -> STATE 2.  No trade yet.
- 2 LIQUIDITY_SWEEP: STATE 2 math (``live/sweep.py``) classifies
  every closed M5/M15 bar: valid/weak sweep (wick in
  [0.25, 1.5] ATR, close back inside, wick/body >= 2.0,
  liquidity cleared) vs momentum breach (2 closes beyond +
  BOS + body-dominated) vs false breakout vs ambiguous (body
  too large — wait for the next bar) vs wick-without-liquidity
  (not a sweep).  Closes beyond but unconfirmed (breach_pending)
  -> footprint score (``live/footprints.py``): >= 70 breaks out
  now, < 40 is a weak retail breakout (sweep logic, no chase),
  40-69 AMBIGUOUS waits for the decisive next-bar test
  (``live/nextbar.py``).  No sweep in 3 H1 bars -> back to
  STATE 1.
- 3 INDUCEMENT_DISPLACEMENT: STATE 3 math
  (``live/displacement.py``): displacement >= 1.5 ATR_H4 in
  <= 3 M15 bars + unmitigated FVG >= 0.25 ATR + BOS +
  body-dominated, non-chop leg; inducement taken (or flagged
  weaker, -5); retracement > 50% invalidates.  No displacement
  -> invalidate, back to STATE 1.
- 4 LTF_CONFIRMATION: STATE 4 math (``live/confirmation.py``):
  CHoCH (+10) / BOS / MSB (+15) + FVG must overlap in PRICE
  (break within FVG or 0.25 ATR of its edge) and TIME (CHoCH
  within 3 M15 bars of FVG formation) + FVG unmitigated-or-
  inverted at CHoCH time + retracement into the FVG (3 M15
  normal, 12 M15 complex pullback).  CHoCH far from FVG waits;
  stale / mitigated FVG -> back to STATE 3; missed retracement
  -> back to STATE 1, no chase.
- 5 ENTRY: STATE 5 math (``live/entry.py``): LIMIT at FVG CE
  (preferred), MARKET on confirm close (no retracement in 1
  M15 bar, price within 0.25 ATR of the FVG edge), STOP for
  the breakout path only.  SL = min/max(sweep extreme, FVG
  edge, CHoCH extreme) -/+ 0.25 ATR, in [0.5, 3.0] ATR or
  invalid.  TP1 +1R / TP2 +2R-or-opposite-zone / TP3
  +3R-or-opposite-zone, R:R >= 2 or skip.  Sizing: MAJOR 1.0x,
  MINOR 0.5x, SMT fail -20%, complex -10% (margin shield and
  one-position-per-zone are runner-owned).  Nested M5/M1
  sub-CHoCH + sub-FVG inside the M15 FVG gives a tighter
  surgical entry.  Full narrative logged.
- 6 MANAGEMENT: tick management (breakeven +1R, partials
  50%/25%/25% at +1R/+2R/+3R or HTF zones, trailing behind
  structure/FVG, time stop).  Invalidation: close back through
  the CHoCH extreme + FVG mitigated -> exit.
- 7 EXIT: TP / SL / invalidation / time stop.  Log R + reason,
  journal, back to IDLE.

BREAKOUT PATH (from APPROACH / SWEEP): close beyond the edge +
2 closes + BOS + retest holds -> switch to BREAKOUT_TREND,
restart at APPROACH with the broken edge as the new breaker
zone — never range mean-reversion.  False breakout (close
beyond, then back inside within 2 bars) -> back to SWEEP
logic, mean-reversion arms.

Persistence: the state persists to ``narrative_state.json``
(journal-adjacent, atomic tmp + fsync + os.replace, SHA-256
checksum + version).  A corrupt file rebuilds as fresh IDLE
with a WARNING — counts are never fabricated.  A missing file
is a first boot.  The runner advances the machine on every
TF-close refresh, before any order decision on the new bars.
"""

from __future__ import annotations

import copy as _copy
import hashlib
import json
import math
import numbers
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd

from ..finite import sanitize_finite
from ..state_io import atomic_write_text, loads_state_json, read_state_text
from .atr_regime import atr_regime, baseline_atr, scaled_thresholds, scaled_time_stop
from .confirmation import evaluate_confirmation
from .displacement import evaluate_displacement
from .entry import evaluate_entry
from .exit import build_journal_entry, normalize_exit_reason, realized_r
from .footprints import score_breakout
from .freshness import evaluate_zone_freshness, scan_state1
from .management import check_invalidation, evaluate_management, plan_management
from .multitf import atr14, find_swings
from .nextbar import NextBarDecision, decide_m5_pair, decide_next_bar, is_high_vol
from .opposing import adjust_tps, apply_tier_to_management, opposing_zone_for, risk_tier
from .patterns import session_label
from .styles import derive_style
from .sweep import classify_sweep
from .zones import ZoneStore as RealZoneStore
from .zones import major_zones as real_major_zones

IDLE = 0
HTF_ZONE_APPROACH = 1
LIQUIDITY_SWEEP = 2
INDUCEMENT_DISPLACEMENT = 3
LTF_CONFIRMATION = 4
ENTRY = 5
MANAGEMENT = 6
EXIT = 7

STATE_NAMES = {
    IDLE: "IDLE",
    HTF_ZONE_APPROACH: "HTF_ZONE_APPROACH",
    LIQUIDITY_SWEEP: "LIQUIDITY_SWEEP",
    INDUCEMENT_DISPLACEMENT: "INDUCEMENT_DISPLACEMENT",
    LTF_CONFIRMATION: "LTF_CONFIRMATION",
    ENTRY: "ENTRY",
    MANAGEMENT: "MANAGEMENT",
    EXIT: "EXIT",
}

STATE_VERSION = 1
APPROACH_TOL_ATR = 0.5
IDLE_SCAN_ATR = 2.0
SWEEP_MAX_AGE_M15 = 12  # 3 H1 bars of M15 bars without a sweep
DISPLACEMENT_MIN_ATR = 1.5

# ---------------------------------------------------------------- strict types
# Coercion is not validation: a string/float/bool that merely
# *converts* to a valid state, direction or price is poison, never
# an armed chain.  Every boundary below (payload, advance, fill,
# exit, gate) checks exact types before it believes a value.

_REGIMES = ("unknown", "trend", "range", "breakout_trend", "hold")


def _exact_int(v) -> bool:
    return type(v) is int


def _num(v) -> float | None:
    """Finite float at its STORED value, else None (size9b).

    Bool is never a measurement, a numeric string never
    parses, a huge int is absent not inf, and a lying
    subclass __float__ (entry stored 2000 claiming 9999)
    never steers describe/payload coherence."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, int):
            if int.__int__(v).bit_length() > 4096:
                return None
            f = float(int.__int__(v))
        elif isinstance(v, Decimal):
            if len(Decimal.as_tuple(v).digits) > 64:
                return None
            f = float(Decimal.__str__(v))
        elif isinstance(v, Fraction):
            num = Fraction.numerator.fget(v)
            den = Fraction.denominator.fget(v)
            if num.bit_length() > 8192 or den.bit_length() > 8192:
                return None
            f = num / den
        elif any(cls.__module__ == "numpy"
                 and cls.__name__ != "bool_"
                 for cls in type(v).__mro__):
            base = next(cls for cls in type(v).__mro__
                        if cls.__module__ == "numpy")
            item = base.item(v)
            if type(item) not in (int, float):
                return None
            f = float(item)
        else:
            return None
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return (f + 0.0) if math.isfinite(f) else None


_SECRET_RE = re.compile(
    r"(?i)(bearer\s+\S+|sk-[A-Za-z0-9_\-]{8,}"
    r"|(?:api[_\- ]?key|token|password|passwd|secret)"
    r"\s*[:=]\s*\S+)")


def _redact(text: str) -> str:
    return _SECRET_RE.sub("[redacted]", text)


def _is_num(v) -> bool:
    return _num(v) is not None


def _single_line(v, default: str = "") -> str:
    if not isinstance(v, str):
        return default
    text = _redact(" ".join(str.__str__(v).split()))
    return text[:200] if text else default


# Known sub-dict keys and their honest types.  Unknown keys are
# allowed only with sane JSON-shaped values (see _valid_value);
# a known key carrying a coerced type poisons the whole dict.
_NUM_KEYS = frozenset({
    "level", "top", "bottom", "score", "effective_score",
    "zone_level", "age_d1", "displacement_atr", "mitigation_price",
    "mitigation_push_atr", "edge", "wick", "close",
    "wick_beyond_atr", "wick_length_atr", "wick_body_ratio",
    "body_wick_ratio", "volume_ratio", "move_atr", "bos_price",
    "inducement_level", "retracement_frac", "retracement_atr",
    "score_adj", "break_price", "choch_extreme", "overlap_atr",
    "entry_price", "price", "stop", "tp1", "tp2", "tp3",
    "tp1_r", "tp2_r", "tp3_r", "tp1_pct", "tp2_pct", "tp3_pct",
    "risk_atr", "rr_tp2", "size_mult", "lots", "nested_extreme",
    "atr", "atr_ratio", "opposing_atr", "trailing_stop",
    "current_sl", "breakeven_at_r", "trail_step_atr", "max_r",
    "remaining_pct", "sweep_wick", "swing_level", "realized_r",
    "pnl_dollars", "exit_price", "fraction", "r", "distance_atr",
    "trail_cap_price", "trail_lock_r", "invalidation",
})
_INT_KEYS = frozenset({
    "touches", "bars", "break_pos", "bars_after_fvg",
    "bars_since_choch", "expiry_h1_bars", "bar_pos", "direction",
    "attempt_end_pos", "attempt_start_pos", "m5_attempt_end",
    "waits_used", "time_stop_h1", "consec_beyond",
})
_BOOL_KEYS = frozenset({
    "valid", "complete", "hard", "bos", "liquidity_cleared",
    "confluence", "liquidity", "round_number", "weak_break",
    "seen_inside", "inversion", "retraced", "nested",
    "allow_scale_in", "allow_runner", "tp3_exit_all_if_high_vol",
    "upgraded", "breakeven_moved", "exit_all_at_tp2", "fast_path",
    "present", "needs_stronger_confirm", "arms",
})
_BOOL_OR_NONE_KEYS = frozenset({"volume_ok", "inducement_taken"})
_STR_KEYS = frozenset({
    "kind", "tf", "side", "tier", "status", "verdict", "zone_tf",
    "log", "strength", "decision", "entry_type", "nested_tf",
    "invalid_reason", "confirm_kind", "trail_tf",
    "mitigation_status", "zone_id", "reason", "detail", "outcome",
    "exit_reason", "regime", "entry_tier", "atr_regime",
})
_STR_OR_NONE_KEYS = frozenset({
    "last_pattern", "swing_ts", "last_tested", "bar_ts",
    "mitigation_ts", "exit",
})
_LIST_STR_KEYS = frozenset({"flags", "partials_taken", "narrative"})
_DICT_KEYS = frozenset({
    "fvg", "nested_fvg", "smt", "min_lot", "plan", "zone", "sweep",
    "displacement", "confirm", "entry", "management", "opposing",
    "freshness", "pending_ambiguous", "tp_adjustment",
    "last_exit_journal", "supply", "demand",
})

def _valid_min_lot(d) -> bool:
    """Persisted min-lot decision coherence (size9b): a
    forged accept (lots=50, min_risk=-5, secret log) rode
    an ENTRY payload and rendered as approved sizing."""
    if not isinstance(d, dict) or not d:
        return isinstance(d, dict)
    decision = d.get("decision")
    if decision not in ("accept", "skip"):
        return False
    lots = d.get("lots")
    if lots is not None:
        lots_v = _num(lots)
        if lots_v is None or lots_v not in (0.0, 0.01):
            return False
        if decision == "accept" and lots_v != 0.01:
            return False
        if decision == "skip" and lots_v != 0.0:
            return False
    for key in ("min_risk", "target_risk"):
        if key in d:
            v = _num(d[key])
            if v is None or v < 0 or v > 1e15:
                return False
    if "min_risk_pct" in d:
        v = d["min_risk_pct"]
        # Unreadable-account skip journals pct=inf.
        if not (isinstance(v, float)
                and float.__float__(v) == float("inf")):
            pct = _num(v)
            if pct is None or pct < 0:
                return False
    # Unknown-mode skip journals its canonical word.
    if "mode" in d and d["mode"] not in (
            "", "PERCENT", "FAST_GROWTH", "FIXED_LOTS") and (
            decision != "skip"
            or not isinstance(d["mode"], str)):
        return False
    if "exceeds_halt_allowance" in d and type(
            d["exceeds_halt_allowance"]) is not bool:
        return False
    if "guards" in d and d["guards"] != {
            "max_trades": 1, "no_layering": True,
            "no_scaling_in": True, "margin_shield": True}:
        return False
    if "warnings" in d:
        warns = d["warnings"]
        if type(warns) is not list or len(warns) > 20 or not all(
                isinstance(w, str) for w in warns):
            return False
    return "log" not in d or isinstance(d["log"], str)


def _valid_value(v, *, json_strict: bool, depth: int = 0) -> bool:
    """Sane JSON-shaped value: no bytes/sets/objects, no
    non-finite floats, no absurd ints, str dict keys only."""
    if v is None or isinstance(v, (str, bool)):
        return True
    if type(v) is int:
        return v.bit_length() <= 1024
    if isinstance(v, numbers.Real):
        return _num(v) is not None
    if depth > 16:
        return False
    if isinstance(v, dict):
        return _valid_subdict(v, json_strict=json_strict,
                              depth=depth + 1)
    if isinstance(v, list) or (not json_strict
                               and isinstance(v, tuple)):
        return all(_valid_value(x, json_strict=json_strict,
                                depth=depth + 1) for x in v)
    return False


def _valid_subdict(d, *, json_strict: bool = False,
                   context: str = "", depth: int = 0) -> bool:
    if not isinstance(d, dict) or depth > 16:
        return False
    for k, v in d.items():
        if not isinstance(k, str):
            return False
        if k in _DICT_KEYS:
            if v is None and k in ("supply", "demand"):
                continue
            if not _valid_subdict(v, json_strict=json_strict,
                                  context=k, depth=depth + 1):
                return False
            if k == "min_lot" and not _valid_min_lot(v):
                return False
            # A non-empty FVG with a missing leg is poison, not
            # a partial level to guess at.
            if k == "fvg" and v and not (
                    _is_num(v.get("top"))
                    and _is_num(v.get("bottom"))
                    and v["top"] >= v["bottom"]):
                return False
            continue
        if k == "targets":
            if not isinstance(v, list) and not (
                    not json_strict and isinstance(v, tuple)):
                return False
            if not all(x is None or _is_num(x) for x in v):
                return False
            continue
        if k in _LIST_STR_KEYS:
            if not isinstance(v, list) and not (
                    not json_strict and isinstance(v, tuple)):
                return False
            if not all(isinstance(x, str) for x in v):
                return False
            continue
        if k == "partials":
            if not isinstance(v, list):
                return False
            if not all(_valid_subdict(x, json_strict=json_strict,
                                      context=k, depth=depth + 1)
                       for x in v):
                return False
            continue
        if k in _NUM_KEYS and not (
                context == "management" and k == "invalidation"):
            # None = absent (sanitize_finite writes it for a
            # non-finite reading); bool/str is poison.
            if v is not None and not _is_num(v):
                return False
            # Sizing ranges (size9b): lots=50 beside a 0.01
            # minimum and size_mult=100 persisted as fact.
            if v is not None and k == "lots":
                lv = _num(v)
                if lv < 0.01 or lv > 50 or abs(
                        lv * 100 - round(lv * 100)) > 1e-9:
                    return False
            if v is not None and k == "size_mult" \
                    and not 0 < _num(v) <= 1.0:
                return False
            continue
        if k in _INT_KEYS:
            if not _exact_int(v):
                return False
            if k == "direction" and v not in (-1, 0, 1):
                return False
            continue
        if k in _BOOL_KEYS:
            if type(v) is not bool:
                return False
            continue
        if k in _BOOL_OR_NONE_KEYS:
            if v is not None and type(v) is not bool:
                return False
            continue
        if k in _STR_KEYS or (context == "management"
                              and k == "invalidation"):
            if not isinstance(v, str):
                return False
            continue
        if k in _STR_OR_NONE_KEYS:
            if v is not None and not isinstance(v, str):
                return False
            continue
        if not _valid_value(v, json_strict=json_strict,
                            depth=depth + 1):
            return False
    # Zone geometry, when present, must not be inverted.
    top, bottom, level = d.get("top"), d.get("bottom"), d.get("level")
    inverted = _is_num(top) and _is_num(bottom) and top < bottom
    outside = _is_num(level) and _is_num(top) and _is_num(bottom) \
        and not (bottom <= level <= top)
    return not (inverted or outside)


@dataclass
class NarrativeState:
    """One persisted snapshot of the narrative machine."""

    state: int = IDLE
    direction: int = 0  # +1 long | -1 short | 0 none
    regime: str = "unknown"  # trend | range | breakout_trend | hold
    regime_breakout: bool = False
    zone: dict = field(default_factory=dict)
    sweep: dict = field(default_factory=dict)
    displacement: dict = field(default_factory=dict)
    confirm: dict = field(default_factory=dict)
    entry: dict = field(default_factory=dict)
    bars_in_state: int = 0
    invalidation: float | None = None
    exit_reason: str = ""
    exit_r: float | None = None
    narrative: list = field(default_factory=list)
    last_bar_ts: str | None = None
    version: int = STATE_VERSION
    checksum: str = ""
    # STATE 1-5 bookkeeping.
    band_entry_ts: str | None = None
    sweep_confirmed: bool = False
    stronger_confirm: bool = False
    complex_pullback: bool = False
    freshness: dict = field(default_factory=dict)
    pending_ambiguous: dict = field(default_factory=dict)
    # Hierarchical decisive test: a second-bar institutional
    # confirm is a LATE CONFIRM (0.5x size, differentiated
    # management).  Never a vote — one decisive condition.
    late_confirm: bool = False
    high_vol: bool = False
    management: dict = field(default_factory=dict)
    # Opposing zone + risk tier + ATR regime (for /status,
    # management, and the TP adjustment).
    opposing: dict = field(default_factory=dict)
    entry_tier: str = ""
    opposing_atr: float = 0.0
    tp_adjustment: dict = field(default_factory=dict)
    atr_ratio: float = 0.0
    atr_regime: str = "NORMAL"
    atr_value: float = 0.0
    # /status desk: regime + state lineage (filled by the
    # runner / regime tracker, persisted with the state).
    regime_since: str | None = None
    regime_lock_remaining_h1: int = 0
    breakout_confirm_count: int = 0
    regime_state_file: str | None = None
    regime_state_last_saved: str | None = None
    regime_state_version: int = 0
    state_since: str | None = None
    state_narrative: str = ""
    # STATE 7: journal entry of the last exited setup (kept
    # across the reset to IDLE so /status + the runner can
    # report the exit after the machine has re-armed).
    last_exit_journal: dict = field(default_factory=dict)

    def log(self, msg: str) -> None:
        if not isinstance(msg, str):
            return
        if not isinstance(self.narrative, list):
            self.narrative = []
        self.narrative = [x for x in self.narrative
                          if isinstance(x, str)]
        self.narrative.append(_redact(str.__str__(msg)))
        if len(self.narrative) > 50:
            self.narrative = self.narrative[-50:]

    def payload(self) -> dict:
        """Strict serialization: junk fields serialize as
        absent/IDLE, never coerced into an armed chain."""
        def _b(v):
            return v is True

        def _d(v):
            return sanitize_finite(v) if isinstance(v, dict) else {}

        def _s(v, default=""):
            return v if isinstance(v, str) else default

        def _os(v):
            return v if isinstance(v, str) else None

        def _i(v):
            return v if _exact_int(v) and v >= 0 else 0

        state_v = self.state if _exact_int(self.state) \
            and self.state in STATE_NAMES else IDLE
        direction_v = self.direction if _exact_int(self.direction) \
            and self.direction in (-1, 0, 1) else 0
        return {
            "version": STATE_VERSION, "state": state_v,
            "direction": direction_v,
            "regime": _s(self.regime, "unknown"),
            "regime_breakout": _b(self.regime_breakout),
            "zone": _d(self.zone), "sweep": _d(self.sweep),
            "displacement": _d(self.displacement),
            "confirm": _d(self.confirm), "entry": _d(self.entry),
            "bars_in_state": _i(self.bars_in_state),
            "invalidation": _num(self.invalidation),
            "exit_reason": _s(self.exit_reason),
            "exit_r": _num(self.exit_r),
            "narrative": [x for x in self.narrative
                          if isinstance(x, str)][-50:]
            if isinstance(self.narrative, list) else [],
            "last_bar_ts": _os(self.last_bar_ts),
            "band_entry_ts": _os(self.band_entry_ts),
            "sweep_confirmed": _b(self.sweep_confirmed),
            "stronger_confirm": _b(self.stronger_confirm),
            "complex_pullback": _b(self.complex_pullback),
            "freshness": _d(self.freshness),
            "pending_ambiguous": _d(self.pending_ambiguous),
            "late_confirm": _b(self.late_confirm),
            "high_vol": _b(self.high_vol),
            "management": _d(self.management),
            "opposing": _d(self.opposing),
            "entry_tier": _s(self.entry_tier),
            "opposing_atr": _num(self.opposing_atr) or 0.0,
            "tp_adjustment": _d(self.tp_adjustment),
            "atr_ratio": _num(self.atr_ratio) or 0.0,
            "atr_regime": _s(self.atr_regime, "NORMAL"),
            "atr_value": _num(self.atr_value) or 0.0,
            "regime_since": _os(self.regime_since),
            "regime_lock_remaining_h1":
                _i(self.regime_lock_remaining_h1),
            "breakout_confirm_count": _i(self.breakout_confirm_count),
            "regime_state_file": _os(self.regime_state_file),
            "regime_state_last_saved":
                _os(self.regime_state_last_saved),
            "regime_state_version":
                self.regime_state_version
                if _exact_int(self.regime_state_version) else 0,
            "state_since": _os(self.state_since),
            "state_narrative": _s(self.state_narrative),
            "last_exit_journal": _d(self.last_exit_journal),
        }

    @classmethod
    def from_payload(cls, d: dict) -> NarrativeState:
        """Strict reconstruction: any type-poisoned field makes
        the whole payload corrupt — fresh IDLE, never a coerced
        armed chain.  Missing keys default (older partial
        payloads); present-but-junk never does."""
        if _payload_poisoned(d):
            return cls()
        return _state_from_clean_payload(d)

    def describe(self) -> str:
        if not _exact_int(self.state) \
                or self.state not in STATE_NAMES:
            return "narrative: unknown"
        name = STATE_NAMES[self.state]
        if self.state == IDLE:
            reason = _single_line(self.exit_reason, "scanning")
            # The reason is a code, not a second status line:
            # strip any embedded "narrative:" claim.
            reason = re.sub(r"narrative\s*:", "", reason,
                            flags=re.IGNORECASE).strip() \
                or "scanning"
            return f"narrative: IDLE — {reason}"
        zone = self.zone.get("level") \
            if isinstance(self.zone, dict) else None
        zone_v = _num(zone)
        z = f" zone {zone_v:.1f}" if zone_v else ""
        d = ""
        if _exact_int(self.direction) and self.direction == 1:
            d = "LONG"
        elif _exact_int(self.direction) and self.direction == -1:
            d = "SHORT"
        bars = self.bars_in_state if _exact_int(
            self.bars_in_state) and self.bars_in_state >= 0 else 0
        extra = ""
        if self.state == ENTRY and isinstance(self.entry, dict) \
                and self.entry:
            price = _num(self.entry.get("price"))
            stop = _num(self.entry.get("stop"))
            targets = self.entry.get("targets")
            clean = []
            if isinstance(targets, (list, tuple)):
                clean = [_num(t) for t in targets]
                clean = [t for t in clean if t is not None]
            parts = []
            if price is not None:
                parts.append(f"entry {price:.1f}")
            if stop is not None:
                parts.append(f"stop {stop:.1f}")
            if clean:
                parts.append("TP " + "/".join(
                    f"{t:.1f}" for t in clean))
            if parts:
                extra = " " + " ".join(parts)
        return (f"narrative: {name} {d}{z} "
                f"({bars} bars){extra}").strip()


_PAYLOAD_KEYS = frozenset({
    "version", "state", "direction", "regime", "regime_breakout",
    "zone", "sweep", "displacement", "confirm", "entry",
    "bars_in_state", "invalidation", "exit_reason", "exit_r",
    "narrative", "last_bar_ts", "band_entry_ts", "sweep_confirmed",
    "stronger_confirm", "complex_pullback", "freshness",
    "pending_ambiguous", "late_confirm", "high_vol", "management",
    "opposing", "entry_tier", "opposing_atr", "tp_adjustment",
    "atr_ratio", "atr_regime", "atr_value", "regime_since",
    "regime_lock_remaining_h1", "breakout_confirm_count",
    "regime_state_file", "regime_state_last_saved",
    "regime_state_version", "state_since", "state_narrative",
    "last_exit_journal",
})
_BOOL_FIELDS = ("regime_breakout", "sweep_confirmed",
                "stronger_confirm", "complex_pullback",
                "late_confirm", "high_vol")
_DICT_FIELDS = ("zone", "sweep", "displacement", "confirm",
                "entry", "freshness", "pending_ambiguous",
                "management", "opposing", "tp_adjustment",
                "last_exit_journal")
_STR_FIELDS = {"regime": "unknown", "exit_reason": "",
               "entry_tier": "", "atr_regime": "NORMAL",
               "state_narrative": ""}
_OPT_STR_FIELDS = ("last_bar_ts", "band_entry_ts", "regime_since",
                   "regime_state_file", "regime_state_last_saved",
                   "state_since")
_COUNT_FIELDS = ("bars_in_state", "regime_lock_remaining_h1",
                 "breakout_confirm_count")


def _geometry_poisoned(entry: dict, direction: int) -> bool:
    """Entry price/stop/targets on the wrong side of the trade
    direction (or unordered) is an invalid plan, not a fill."""
    if not isinstance(entry, dict) or direction not in (1, -1):
        return False
    price, stop = _num(entry.get("price")), _num(entry.get("stop"))
    if price is not None and stop is not None \
            and (price - stop) * direction <= 0:
        return True
    targets = entry.get("targets")
    if price is not None and isinstance(targets, (list, tuple)):
        legs = [_num(t) for t in targets if t is not None]
        if any(t is None for t in legs):
            return True
        if any((t - price) * direction <= 0 for t in legs):
            return True
        if any((legs[i + 1] - legs[i]) * direction <= 0
               for i in range(len(legs) - 1)):
            return True
    return False


def _payload_poisoned(d) -> bool:
    if not isinstance(d, dict):
        return True
    if not set(d) <= _PAYLOAD_KEYS:
        return True
    if "version" in d and not (_exact_int(d["version"])
                               and d["version"] == STATE_VERSION):
        return True
    state_v = d.get("state", IDLE)
    if not _exact_int(state_v) or state_v not in STATE_NAMES:
        return True
    direction_v = d.get("direction", 0)
    if not _exact_int(direction_v) \
            or direction_v not in (-1, 0, 1):
        return True
    # An armed state without a side, or an IDLE state carrying
    # one, is nonsense — never armed.
    if state_v not in (IDLE, EXIT) and direction_v not in (1, -1):
        return True
    if state_v == IDLE and direction_v != 0:
        return True
    for key in _BOOL_FIELDS:
        if key in d and type(d[key]) is not bool:
            return True
    for key in _DICT_FIELDS:
        if key in d and not _valid_subdict(
                d[key], json_strict=True, context=key):
            return True
    for key in _STR_FIELDS:
        if key in d and not isinstance(d[key], str):
            return True
    for key in _OPT_STR_FIELDS:
        if key in d and d[key] is not None \
                and not isinstance(d[key], str):
            return True
    for key in _COUNT_FIELDS:
        if key in d and d[key] is not None and not (
                _exact_int(d[key]) and d[key] >= 0):
            return True
    if "regime_state_version" in d and d["regime_state_version"] \
            is not None and not _exact_int(
                d["regime_state_version"]):
        return True
    for key in ("invalidation", "exit_r"):
        if key in d and d[key] is not None and not _is_num(d[key]):
            return True
    for key in ("opposing_atr", "atr_ratio", "atr_value"):
        if key in d and d[key] is not None and not _is_num(d[key]):
            return True
    if _num(d.get("atr_value")) is not None \
            and _num(d.get("atr_value")) < 0:
        return True
    if _num(d.get("atr_ratio")) is not None \
            and _num(d.get("atr_ratio")) < 0:
        return True
    if "narrative" in d:
        v = d["narrative"]
        if not isinstance(v, list) or not all(
                isinstance(x, str) for x in v):
            return True
    entry = d.get("entry") or {}
    if isinstance(entry, dict):
        plan = entry.get("plan")
        if isinstance(plan, dict) and plan \
                and plan.get("valid") is not True \
                and state_v in (ENTRY, MANAGEMENT):
            return True
        if _geometry_poisoned(entry, direction_v):
            return True
    return False


def _state_from_clean_payload(d: dict) -> NarrativeState:
    def _dict(key):
        v = d.get(key)
        return sanitize_finite(v) if isinstance(v, dict) else {}

    def _count(key):
        v = d.get(key)
        return v if _exact_int(v) and v >= 0 else 0

    st = NarrativeState(
        state=d.get("state", IDLE),
        direction=d.get("direction", 0),
        regime=d.get("regime", "unknown"),
        regime_breakout=d.get("regime_breakout", False) is True,
        zone=_dict("zone"), sweep=_dict("sweep"),
        displacement=_dict("displacement"),
        confirm=_dict("confirm"), entry=_dict("entry"),
        bars_in_state=_count("bars_in_state"),
        invalidation=_num(d.get("invalidation")),
        exit_reason=d.get("exit_reason", ""),
        exit_r=_num(d.get("exit_r")),
        narrative=list(d.get("narrative") or [])[-50:],
        last_bar_ts=d.get("last_bar_ts"),
        version=STATE_VERSION)
    st.band_entry_ts = d.get("band_entry_ts")
    st.sweep_confirmed = d.get("sweep_confirmed", False) is True
    st.stronger_confirm = d.get("stronger_confirm", False) is True
    st.complex_pullback = d.get("complex_pullback", False) is True
    st.freshness = _dict("freshness")
    st.pending_ambiguous = _dict("pending_ambiguous")
    st.late_confirm = d.get("late_confirm", False) is True
    st.high_vol = d.get("high_vol", False) is True
    st.management = _dict("management")
    st.opposing = _dict("opposing")
    st.entry_tier = d.get("entry_tier", "")
    st.opposing_atr = _num(d.get("opposing_atr")) or 0.0
    st.tp_adjustment = _dict("tp_adjustment")
    st.atr_ratio = _num(d.get("atr_ratio")) or 0.0
    st.atr_regime = d.get("atr_regime", "NORMAL")
    st.atr_value = _num(d.get("atr_value")) or 0.0
    st.regime_since = d.get("regime_since")
    st.regime_lock_remaining_h1 = _count("regime_lock_remaining_h1")
    st.breakout_confirm_count = _count("breakout_confirm_count")
    st.regime_state_file = d.get("regime_state_file")
    st.regime_state_last_saved = d.get("regime_state_last_saved")
    v = d.get("regime_state_version")
    st.regime_state_version = v if _exact_int(v) else 0
    st.state_since = d.get("state_since")
    st.state_narrative = d.get("state_narrative", "")
    st.last_exit_journal = _dict("last_exit_journal")
    return st


def _state_poisoned(state) -> bool:
    """In-memory twin of _payload_poisoned for advance/mark_*:
    a manually poisoned state holds, never progresses.  The
    timestamp fields are excluded — advance re-anchors/exits on
    junk time instead of freezing (see advance)."""
    if not isinstance(state, NarrativeState):
        return True
    if not _exact_int(state.state) \
            or state.state not in STATE_NAMES:
        return True
    if not _exact_int(state.direction) \
            or state.direction not in (-1, 0, 1):
        return True
    if state.state not in (IDLE, EXIT) \
            and state.direction not in (1, -1):
        return True
    if state.state == IDLE and state.direction != 0:
        return True
    for key in _BOOL_FIELDS:
        if type(getattr(state, key)) is not bool:
            return True
    for key in _DICT_FIELDS:
        if not _valid_subdict(getattr(state, key), context=key):
            return True
    for key in _STR_FIELDS:
        if not isinstance(getattr(state, key), str):
            return True
    for key in ("regime_since", "regime_state_file",
                "regime_state_last_saved", "state_since"):
        v = getattr(state, key)
        if v is not None and not isinstance(v, str):
            return True
    for key in _COUNT_FIELDS:
        v = getattr(state, key)
        if not (_exact_int(v) and v >= 0):
            return True
    if not _exact_int(state.regime_state_version):
        return True
    if state.invalidation is not None \
            and not _is_num(state.invalidation):
        return True
    if state.exit_r is not None and not _is_num(state.exit_r):
        return True
    for key in ("opposing_atr", "atr_ratio", "atr_value"):
        if not _is_num(getattr(state, key)):
            return True
    if state.atr_value < 0 or state.atr_ratio < 0:
        return True
    if not isinstance(state.narrative, list) or not all(
            isinstance(x, str) for x in state.narrative):
        return True
    if not _exact_int(state.version) \
            or state.version != STATE_VERSION:
        return True
    if not isinstance(state.checksum, str):
        return True
    if state.state in (ENTRY, MANAGEMENT):
        plan = state.entry.get("plan") \
            if isinstance(state.entry, dict) else None
        if isinstance(plan, dict) and plan \
                and plan.get("valid") is not True:
            return True
        if _geometry_poisoned(state.entry, state.direction):
            return True
    return False


def _checksum(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def save_narrative_state(path: str | Path,
                         state: NarrativeState) -> None:
    """Atomic persist: tmp + fsync + os.replace + dir fsync."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(state, NarrativeState):
        state = NarrativeState()
    payload = sanitize_finite(state.payload())
    payload["checksum"] = _checksum(payload)
    # Unique mkstemp tmp via the seam (win5c): the fixed
    # ".json.tmp" name was a symlink write-through.
    atomic_write_text(
        p, json.dumps(payload, default=str, allow_nan=False))

def load_narrative_state(path: str | Path
                         ) -> tuple[NarrativeState | None, str, str]:
    """Load persisted state.

    Returns (state, status, msg): status ``ok`` / ``missing`` /
    ``corrupt``.  Corrupt -> caller rebuilds as fresh IDLE with a
    WARNING; counts are never fabricated from a torn file.
    """
    p = Path(path)
    if not p.exists():
        return None, "missing", "no narrative state file yet"
    try:
        payload = loads_state_json(read_state_text(p))
        if not isinstance(payload, dict):
            return None, "corrupt", "payload is not an object"
        want = payload.pop("checksum", "")
        if not isinstance(want, str):
            return None, "corrupt", "checksum is not a string"
        version = payload.get("version")
        if not _exact_int(version) or version != STATE_VERSION:
            return None, "corrupt", "version mismatch"
        if _checksum(payload) != want:
            return None, "corrupt", "checksum mismatch"
        if _payload_poisoned(payload):
            return None, "corrupt", "type-poisoned payload"
        return NarrativeState.from_payload(payload), "ok", "restored"
    except Exception as exc:
        return None, "corrupt", f"unreadable: {exc}"


# ------------------------------------------------------------------ helpers

_KNOWN_TFS = ("MN1", "W1", "D1", "H4", "H1", "M15", "M5", "M1",
              "DXY", "SILVER")


def _is_frame(v) -> bool:
    return isinstance(v, pd.DataFrame) and len(v) > 0


def _frames_for(frames: dict) -> dict:
    if not isinstance(frames, dict):
        return {}
    return {k: v for k, v in frames.items()
            if isinstance(k, str) and _is_frame(v)}


def _entry_frame(frames: dict):
    if not isinstance(frames, dict):
        return None, None
    for tf in ("M15", "M5", "H1"):
        if _is_frame(frames.get(tf)):
            return tf, frames[tf]
    return None, None


def _numeric_series(frame, col: str) -> bool:
    """Column exists, honest numeric dtype (bool/str/object
    refused), every value finite."""
    if col not in frame.columns:
        return False
    dtype = frame[col].dtype
    if dtype.kind not in "fiu":
        return False
    try:
        return bool(np.all(np.isfinite(
            frame[col].to_numpy(dtype=float))))
    except (TypeError, ValueError, OverflowError):
        return False


def _validate_frames(frames) -> dict | None:
    """Clean frames dict, or None when a known-TF frame is
    poisoned (junk type, bool/str OHLC, non-finite bars,
    non-datetime or unsorted index).  Empty/None legs are
    simply absent; unknown keys are ignored."""
    if not isinstance(frames, dict):
        return None
    out = {}
    for tf, frame in frames.items():
        if tf not in _KNOWN_TFS:
            continue
        if frame is None:
            continue
        if not isinstance(frame, pd.DataFrame):
            return None
        if len(frame) == 0:
            continue
        if not isinstance(frame.index, pd.DatetimeIndex) \
                or not frame.index.is_monotonic_increasing \
                or frame.index.hasnans:
            return None
        cols = ("close",) if tf in ("DXY", "SILVER") else (
            "open", "high", "low", "close")
        if any(list(frame.columns).count(c) != 1 for c in cols):
            return None
        if not all(_numeric_series(frame, c) for c in cols):
            return None
        if len(cols) == 4:
            o = frame["open"].to_numpy(dtype=float)
            h = frame["high"].to_numpy(dtype=float)
            lo = frame["low"].to_numpy(dtype=float)
            c = frame["close"].to_numpy(dtype=float)
            if bool(np.any(lo <= 0) or np.any(h < lo)
                    or np.any(o < lo) or np.any(o > h)
                    or np.any(c < lo) or np.any(c > h)):
                return None
        if "volume" in frame.columns \
                and frame["volume"].dtype.kind not in "fiu":
            return None
        out[tf] = frame
    return out


def _parse_ts(v):
    """Aware Timestamp for an honest ISO string, else None."""
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        ts = pd.Timestamp(v)
    except (TypeError, ValueError):
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts


def _verdict_dict(obj, context: str) -> dict | None:
    """Evaluator verdict as a validated dict, or None: a junk
    verdict (coerced bool/numeric, non-str log) never moves
    the machine."""
    try:
        d = asdict(obj)
    except (TypeError, ValueError):
        return None
    if not isinstance(getattr(obj, "log", None), str):
        return None
    return d if _valid_subdict(d, context=context) else None


def _leg_poisoned(state: NarrativeState) -> bool:
    """State-specific legs the next transition will read.
    Missing legs hold the machine; they are never guessed."""
    if state.state in (HTF_ZONE_APPROACH, LIQUIDITY_SWEEP):
        zone = state.zone
        if not all(_is_num(zone.get(k))
                   for k in ("level", "top", "bottom")):
            return True
    if state.state == LIQUIDITY_SWEEP:
        pend = state.pending_ambiguous \
            if isinstance(state.pending_ambiguous, dict) else {}
        if pend.get("kind") == "pending_breakout" and (
                not _is_num(pend.get("edge"))
                or not _is_num(pend.get("sweep_wick"))
                or pend.get("breakout_dir") not in (1, -1)
                or not _exact_int(pend.get("attempt_end_pos"))
                or pend.get("attempt_end_pos", -1) < 0
                or not _exact_int(pend.get("waits_used", 0))
                or type(pend.get("fast_path", False)) is not bool
                or (pend.get("fast_path") is True
                    and not _exact_int(
                        pend.get("m5_attempt_end", -1)))):
            return True
    if state.state == MANAGEMENT and state.management:
        if not _is_num(state.entry.get("price")) \
                or not _is_num(state.entry.get("stop")):
            return True
    return False


def _htf_atr(frames: dict, entry) -> float:
    """STATE 1-5 math uses HTF ATR (H4), never M15 ATR."""
    try:
        h4 = frames.get("H4")
        if h4 is not None and len(h4):
            pair = _h4_atr_baseline(h4)
            if pair is not None:
                return pair[0]
            return float(atr14(h4))
    except Exception:
        pass
    try:
        return float(atr14(entry))
    except Exception:
        return 0.0


def _baseline_atr(frames: dict) -> float:
    pair = _h4_atr_baseline(frames.get("H4"))
    if pair is not None:
        return pair[1]
    return baseline_atr(frames.get("H4"))


# _major_zones content memo (battery92): zones are a pure
# function of the HTF slices, but the chain scan advances
# bar-by-bar over H1 while the causal HTF slices change
# only when an HTF bar closes -- re-seeding a fresh store
# over the whole HTF history per H1 bar was ~60% of the
# scan.  The key hashes exactly what ZoneStore.seed reads
# (index stamps/tz, column names, OHLC + volume values and
# dtype kinds); anything outside that shape bypasses the
# memo and computes directly.  Cached zones are copies,
# and every return is a fresh copy list, so a caller
# mutating a returned zone cannot poison the next read.
_MAJOR_ZONES_CACHE: dict = {}
_MAJOR_ZONES_CACHE_CAP = 1024


def _htf_content_key(htf: dict):
    parts = []
    for tf in ("MN1", "W1", "D1", "H4"):
        frame = htf.get(tf)
        if frame is None:
            parts.append(None)
            continue
        if not isinstance(frame.index, pd.DatetimeIndex) \
                or frame.columns.duplicated().any() \
                or any(c not in frame.columns for c in (
                    "open", "high", "low", "close")):
            return None
        digest = hashlib.blake2b(digest_size=16)
        digest.update(str(frame.index.tz).encode())
        digest.update(frame.index.asi8.tobytes())
        kinds = []
        for col in ("open", "high", "low", "close",
                    "volume", "real_volume"):
            if col not in frame.columns:
                kinds.append(None)
            else:
                kinds.append(frame[col].dtype.kind)
        if all(dt.kind in "fiu" for dt in frame.dtypes):
            # Fast path: whole-frame values in column order
            # (columns tuple is in the key); extra numeric
            # columns only make the key more conservative.
            digest.update(
                frame.to_numpy(dtype=float).tobytes())
        else:
            for col, kind in zip(
                    ("open", "high", "low", "close",
                     "volume", "real_volume"), kinds):
                if kind is not None and kind in "fiu":
                    digest.update(
                        frame[col].to_numpy(
                            dtype=float).tobytes())
        parts.append((tuple(frame.columns), tuple(kinds),
                      len(frame), digest.digest()))
    return tuple(parts)


# H4 ATR + baseline content memo (battery92): both are
# pure functions of the H4 slice, which changes only when
# an H4 bar closes; the Wilder series over the whole slice
# was recomputed on every H1 bar of the chain scan.
_H4_ATR_CACHE: dict = {}


def _h4_atr_baseline(h4):
    """(atr14, baseline_atr) for an H4 frame, or None when
    the frame shape bypasses the memo / computation raises
    (callers keep their original direct-call behaviour)."""
    if not isinstance(h4, pd.DataFrame) or not len(h4):
        return None
    key = _htf_content_key({"H4": h4})
    if key is None:
        return None
    hit = _H4_ATR_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        pair = (float(atr14(h4)), float(baseline_atr(h4)))
    except Exception:  # noqa: BLE001 - caller direct path
        return None
    if len(_H4_ATR_CACHE) >= _MAJOR_ZONES_CACHE_CAP:
        _H4_ATR_CACHE.clear()
    _H4_ATR_CACHE[key] = pair
    return pair


def _major_zones(frames: dict) -> list:
    """MAJOR active zones from the REAL 3-year store
    (``live/zones.py`` ZoneStore, in-memory for the snapshot)."""
    if not isinstance(frames, dict):
        return []
    htf = {tf: frames[tf] for tf in ("MN1", "W1", "D1", "H4")
           if _is_frame(frames.get(tf))}
    if not htf:
        return []
    key = _htf_content_key(htf)
    if key is not None:
        hit = _MAJOR_ZONES_CACHE.get(key)
        if hit is not None:
            return [_copy.copy(z) for z in hit]
    store = RealZoneStore(":memory:")
    try:
        store.seed(htf)
        zones = real_major_zones(store.active_zones())
    finally:
        store.close()
    # Only honest zones arm: numeric geometry, a real side.
    honest = [z for z in zones
              if _is_num(getattr(z, "level", None))
              and _is_num(getattr(z, "top", None))
              and _is_num(getattr(z, "bottom", None))
              and z.top >= z.bottom
              and z.bottom <= z.level <= z.top
              and getattr(z, "side", None) in (
                  "support", "resistance")
              and isinstance(getattr(z, "tf", None), str)
              and isinstance(getattr(z, "zone_id", None), str)]
    if key is not None:
        if len(_MAJOR_ZONES_CACHE) >= _MAJOR_ZONES_CACHE_CAP:
            _MAJOR_ZONES_CACHE.clear()
        _MAJOR_ZONES_CACHE[key] = tuple(
            _copy.copy(z) for z in honest)
        return [_copy.copy(z) for z in honest]
    return honest


def _nearest_zone(zones: list, price: float):
    if not zones:
        return None
    return min(zones, key=lambda z: abs(z.level - price))


def _breakout(frame: pd.DataFrame, edge: float,
              direction: int) -> dict | None:
    """Breakout = 2 consecutive closes beyond the edge + BOS.

    Returns breakout evidence or None.  A single close beyond
    is not a breakout (that is the false-breakout trap).
    """
    if not _is_frame(frame) or len(frame) < 4 \
            or not _exact_int(direction) \
            or direction not in (1, -1) or not _is_num(edge) \
            or not _numeric_series(frame, "close"):
        return None
    c = frame["close"].to_numpy(dtype=float)
    if direction > 0:
        if c[-1] > edge and c[-2] > edge:
            return {"present": True, "detail": "2 closes above edge",
                    "closes": [float(c[-2]), float(c[-1])]}
    else:
        if c[-1] < edge and c[-2] < edge:
            return {"present": True, "detail": "2 closes below edge",
                    "closes": [float(c[-2]), float(c[-1])]}
    return None


def _zone_alive(zone: dict, zones: list) -> bool:
    if not isinstance(zone, dict):
        return False
    zid = zone.get("zone_id")
    return any(z.zone_id == zid and z.status == "active"
               for z in zones) if zid else True


def _fresh_start(regime: str) -> NarrativeState:
    """Fresh IDLE state, keeping only the regime."""
    return NarrativeState(regime=regime)


def _bars_since_m15(entry_frame, ts: str | None) -> int:
    """Closed M15 bars with ts strictly after ``ts``.

    Junk/future band-entry time reads as stale (past the sweep
    window), never as zero — zero would freeze the machine in
    STATE 2 forever waiting for a sweep that already aged out."""
    if ts is None:
        return 0
    if not _is_frame(entry_frame):
        return SWEEP_MAX_AGE_M15 + 1
    cut = _parse_ts(ts)
    if cut is None:
        return SWEEP_MAX_AGE_M15 + 1
    try:
        idx = entry_frame.index
        if idx.tz is None:
            cut = cut.tz_localize(None)
        if cut > idx[-1]:
            return SWEEP_MAX_AGE_M15 + 1
        return int((idx > cut).sum())
    except Exception:
        return SWEEP_MAX_AGE_M15 + 1


def _high_vol(frames: dict, atr: float) -> bool:
    """High-volatility gate for the M5 fast path: the Dynamic
    ATR Regime (``live/atr_regime.py``) says HIGH/EXTREME
    (current ATR > 1.5x its 100-bar median baseline), or the
    NY open killzone."""
    try:
        reg = atr_regime(atr, _baseline_atr(frames))
        if reg["regime"] in ("HIGH", "EXTREME"):
            return True
        killzone = None
        try:
            killzone = session_label(frames["M15"].index[-1]
                                     if frames.get("M15") is not None
                                     else None).get("killzone")
        except Exception:
            killzone = None
        return is_high_vol(atr, 0.0, session_killzone=killzone)
    except Exception:
        return False


def _bar_dict(frame, pos: int) -> dict:
    """A closed bar as the decisive-test dict (with a volume
    ratio vs the prior 20 bars when volume is available)."""
    row = frame.iloc[pos]
    vol_ratio = None
    if "volume" in frame.columns and pos > 0:
        try:
            vols = frame["volume"].to_numpy(dtype=float)
            mean_v = float(np.mean(
                vols[max(0, pos - 20):pos]))
            if mean_v > 0:
                vol_ratio = float(row["volume"]) / mean_v
        except Exception:
            vol_ratio = None
    return {"open": float(row["open"]), "high": float(row["high"]),
            "low": float(row["low"]), "close": float(row["close"]),
            "volume_ratio": vol_ratio}


# ------------------------------------------------------------------ advance

def advance(state: NarrativeState, frames: dict,
            *, regime: str = "unknown",
            _validated: bool = False) -> NarrativeState:
    """Advance the machine one refresh over CLOSED bars.

    Loops ``_advance_once`` while the state keeps changing (up to
    8 transitions): a refresh may legitimately progress several
    stages when the evidence already accumulated in the bars
    (snapshot use).  The runner calls it once per TF-close
    refresh with the full stack.  Pure: no I/O, no fabricated
    counts — every transition names its evidence.

    Poisoned state/frames hold with NO mutation: coercion is
    not validation, and a held machine is the honest answer to
    junk.  Two exceptions fail closed instead of holding: a
    non-finite invalidation level (ENTRY -> STATE 1, MANAGEMENT
    -> EXIT) and junk band-entry time (STATE 2 -> STATE 1).
    Junk last-bar time re-anchors to the current bar without
    counting it — neither a freeze nor a recount.
    """
    if not isinstance(state, NarrativeState):
        return NarrativeState()
    if regime not in _REGIMES:
        regime = "unknown"
    # _validated (battery92): caller proved every frame
    # passes _validate_frames and these are causal prefix
    # slices of them -- every _validate_frames property is
    # per-bar/index-hereditary, so slices pass identically
    # and the clean dict is the slices dict.  The chain
    # scan validates once instead of per H1 bar.
    clean = frames if _validated else _validate_frames(frames)
    if clean is None or not clean:
        return state
    _tf, entry = _entry_frame(clean)
    if entry is None:
        return state
    # Fail closed on a poisoned invalidation level before the
    # generic poison hold: NaN comparisons are all False, so a
    # NaN level would otherwise hold a dead setup forever.
    if _exact_int(state.state) and state.state in (ENTRY, MANAGEMENT) \
            and _exact_int(state.direction) \
            and state.direction in (1, -1) \
            and state.invalidation is not None \
            and not _is_num(state.invalidation):
        if state.state == ENTRY:
            state.state = HTF_ZONE_APPROACH
            state.entry = {}
            state.confirm = {}
            state.invalidation = None
            state.bars_in_state = 0
            state.log("entry invalidated: invalidation level "
                      "unreadable — back to STATE 1")
        else:
            state.state = EXIT
            state.exit_reason = "invalidation_unreadable"
            state.log("management invalidation: invalidation "
                      "level unreadable — exit")
        return state
    # Junk/future band-entry time: back to STATE 1 now, and
    # stop — looping would re-enter STATE 2 on the same bar
    # with a fabricated fresh band clock.
    if _exact_int(state.state) and state.state == LIQUIDITY_SWEEP \
            and not state.sweep_confirmed \
            and state.band_entry_ts is not None:
        band_ts = _parse_ts(state.band_entry_ts)
        last_ts = entry.index[-1]
        if last_ts.tzinfo is None:
            last_ts = last_ts.tz_localize("UTC")
        if band_ts is None or band_ts > last_ts:
            state.state = HTF_ZONE_APPROACH
            state.band_entry_ts = None
            state.pending_ambiguous = {}
            state.bars_in_state = 0
            state.log("band-entry time unreadable — back to "
                      "STATE 1")
            return state
    if _state_poisoned(state) or _leg_poisoned(state):
        return state
    # Idempotence per bar: a duplicate refresh (restart replay,
    # retry, older snapshot) must not recount the bar —
    # bars_in_state is the STATE 6 elapsed-H1 clock, so a
    # recount fabricates time-stop age and regresses
    # last_bar_ts.  EXIT is exempt: its terminal re-scan is
    # the documented next-advance behaviour.
    if state.state != EXIT and state.last_bar_ts is not None:
        old = _parse_ts(state.last_bar_ts)
        if old is None:
            # Junk clock: re-anchor to this bar, count nothing.
            state.last_bar_ts = str(entry.index[-1])
            return state
        new = entry.index[-1]
        if new.tzinfo is None:
            new = new.tz_localize("UTC")
        if new <= old:
            return state
    # The MAJOR zones are a pure function of the HTF slices in
    # ``frames`` — identical on every transition iteration of this
    # refresh.  Seed the store ONCE per advance, not once per
    # transition (measured 2026-12-12, funnel lane: ~2.1s per
    # _major_zones call on the export frames, up to 8 calls per
    # advance — the batch chain scan could not finish a year).
    zones = _major_zones(clean)
    for _ in range(8):
        before = state.state
        state = _advance_once(state, clean, regime=regime,
                              zones=zones, _validated=True)
        if state.state == before:
            break
        if _state_poisoned(state) or _leg_poisoned(state):
            break
    return state


def _advance_once(state: NarrativeState, frames: dict,
                  *, regime: str = "unknown",
                  zones: list | None = None,
                  _validated: bool = False) -> NarrativeState:
    if not isinstance(state, NarrativeState) \
            or _state_poisoned(state) or _leg_poisoned(state):
        return state
    # _validated (battery92): advance() already validated
    # these exact frames and transitions never mutate them;
    # re-validating per transition re-scanned every frame
    # per H1 bar of the chain scan.  Direct callers keep
    # the validation.
    if not _validated:
        clean = _validate_frames(frames)
        if not clean:
            return state
        frames = clean
    entry_tf, entry = _entry_frame(frames)
    if entry is None:
        return state
    price = _num(entry["close"].iloc[-1])
    # One H4 content-key lookup serves ATR + baseline.
    _pair = _h4_atr_baseline(frames.get("H4"))
    atr = _pair[0] if _pair is not None else _htf_atr(
        frames, entry)
    if price is None or not _is_num(atr) or atr <= 0:
        return state
    if zones is None:
        zones = _major_zones(frames)
    # Dynamic ATR Regime (live/atr_regime.py): all ATR-based
    # thresholds scale with CURRENT ATR.  HIGH/EXTREME raises
    # the displacement bar (1.75x), the volume bar (2.0x), and
    # switches confirmation to the M5 fast path.
    atr_info = atr_regime(
        atr, _pair[1] if _pair is not None
        else _baseline_atr(frames))
    atr_thresh = scaled_thresholds(atr_info["regime"])
    if atr_info["regime"] != state.atr_regime:
        state.log(atr_info["log"])
    ratio = _num(atr_info.get("ratio"))
    if ratio is None and atr_info.get("regime") == "HIGH":
        # Unmeasured ATR/baseline, treated HIGH (atr_regime):
        # the HIGH boundary is the policy floor for the ratio
        # state carries, not a measurement — advance continues
        # under tightened thresholds instead of stalling.
        ratio = 1.5
    if ratio is None or ratio < 0 \
            or not isinstance(atr_info.get("regime"), str):
        return state
    state.atr_ratio = ratio
    state.atr_regime = atr_info["regime"]
    state.atr_value = float(atr)
    state.bars_in_state += 1
    try:
        ts = str(entry.index[-1])
    except Exception:
        ts = None
    state.last_bar_ts = ts
    if regime in _REGIMES and regime != "unknown":
        state.regime = regime

    # EXIT is terminal: the next advance re-scans from IDLE.
    # Safety net for states that entered EXIT via mark_exited
    # / invalidation / time-stop without finalize_exit: keep
    # the exit reason/R and any journal entry already made.
    if state.state == EXIT:
        _journal = dict(state.last_exit_journal or {})
        state = NarrativeState(regime=state.regime,
                               exit_reason=state.exit_reason,
                               exit_r=state.exit_r)
        state.last_exit_journal = _journal
        state.log("narrative reset to IDLE after EXIT")

    # ---- STATE 0 IDLE: STATE 1 freshness scan. ----
    if state.state == IDLE:
        scan = scan_state1(zones, frames, price, atr,
                           radius_atr=APPROACH_TOL_ATR)
        if scan.armed is not None:
            v = scan.armed
            zone = next((z for z in zones
                         if z.tf == v.zone_tf and abs(
                             z.level - v.zone_level) < 1e-9), None)
            if zone is None or not _valid_subdict(
                    zone.to_dict(), context="zone") \
                    or not _valid_subdict(asdict(v),
                                          context="freshness") \
                    or type(v.needs_stronger_confirm) is not bool:
                return state
            state.state = HTF_ZONE_APPROACH
            state.direction = 1 if zone.side == "support" else -1
            state.zone = {**zone.to_dict(),
                          "zone_id": zone.zone_id}
            state.freshness = asdict(v)
            state.stronger_confirm = v.needs_stronger_confirm
            state.bars_in_state = 0
            state.log(v.log)
        else:
            for line in scan.skipped:
                state.log(line)
            near = _nearest_zone(zones, price)
            if near is not None:
                state.log(f"IDLE: nearest MAJOR zone "
                          f"{near.level:.1f} "
                          f"({abs(near.level - price) / atr:.1f} ATR "
                          f"away)")
        return state

    # ---- STATE 1 HTF_ZONE_APPROACH ----
    if state.state == HTF_ZONE_APPROACH:
        zone = state.zone
        # Re-verify freshness every refresh: a zone that
        # consumed since arming never arms a sweep.
        zobj = next((z for z in zones
                     if z.zone_id == zone.get("zone_id")), None)
        if zobj is not None:
            v = evaluate_zone_freshness(
                zobj, frames.get(zobj.tf), atr,
                m15=frames.get("M15"), others=zones)
            if not v.arms:
                state.log(f"HTF zone no longer fresh: {v.log} "
                          "— back to IDLE")
                return _fresh_start(state.regime)
            state.freshness = asdict(v)
            state.stronger_confirm = v.needs_stronger_confirm
        elif zones and not _zone_alive(zone, zones):
            state.log("HTF zone mitigated/broken before sweep — "
                      "back to IDLE")
            return _fresh_start(state.regime)
        level = _num(zone.get("level"))
        # Breakout check first: a close beyond + 2 closes is a
        # breakout, not a sweep (the two paths diverge here).
        edge = _num(zone.get("top")) \
            if state.direction < 0 else _num(zone.get("bottom"))
        bo = _breakout(entry, edge, -state.direction)
        if bo is not None:
            # First-bar confirm: clean, not late.
            state.late_confirm = False
            state.high_vol = _high_vol(frames, atr)
            state.regime_breakout = True
            state.regime = "breakout_trend"
            state.direction = -state.direction
            state.zone = {**zone, "kind": "breaker",
                          "level": edge, "top": edge + 0.5 * atr,
                          "bottom": edge - 0.5 * atr}
            state.bars_in_state = 0
            state.log(f"BREAKOUT: 2 closes beyond edge {edge:.1f} "
                      "-> BREAKOUT_TREND, broken edge is the new "
                      "breaker zone")
            return state
        if abs(price - level) <= APPROACH_TOL_ATR * atr:
            state.state = LIQUIDITY_SWEEP
            state.band_entry_ts = ts
            state.bars_in_state = 0
            state.log(f"STATE 1 -> STATE 2: entered POI band "
                      f"{_num(zone.get('bottom')):.1f}-"
                      f"{_num(zone.get('top')):.1f}")
        return state

    # ---- STATE 2 LIQUIDITY_SWEEP ----
    if state.state == LIQUIDITY_SWEEP:
        if not state.sweep_confirmed:
            # Pending ambiguous breakout: the decisive test
            # (live/nextbar.py, hierarchical, never a vote).
            # Fast path (high volatility): the next 2 M5 bars
            # decide, max 10 min.  Normal path: the next M15
            # bar decides, max 2 bars total.
            pend = state.pending_ambiguous
            if isinstance(pend, dict) and \
                    pend.get("kind") == "pending_breakout":
                attempt_end = pend["attempt_end_pos"]
                test_kwargs = dict(
                    edge=_num(pend["edge"]),
                    breakout_dir=pend["breakout_dir"],
                    atr=atr,
                    zone_low=_num(state.zone.get("bottom")),
                    zone_high=_num(state.zone.get("top")),
                    swing_level=pend.get("swing_level"),
                    fvg=pend.get("fvg"),
                    waits_used=pend.get("waits_used", 0))
                verdict = None
                nb_close = None
                if pend.get("fast_path"):
                    m5 = frames.get("M5")
                    m5_end = pend.get("m5_attempt_end", -1)
                    if m5 is not None and len(m5) - 1 >= m5_end + 2:
                        pair = decide_m5_pair(
                            pend, _bar_dict(m5, len(m5) - 2),
                            _bar_dict(m5, len(m5) - 1),
                            **test_kwargs)
                        if pair.decision in ("institutional",
                                             "retail"):
                            verdict = pair
                            nb_close = _num(m5["close"].iloc[-1])
                        else:
                            # Fast path: M5 disagreement = no
                            # decisive outcome, max 2 M5 bars
                            # spent -> invalidate.
                            verdict = NextBarDecision(
                                decision="invalidate",
                                reason="m5_disagreement_fast",
                                log=("M5 bars disagree, max 2 M5 "
                                     "bars, invalidated, next "
                                     "setup — back to STATE 1"))
                    else:
                        return state
                elif len(entry) - 1 > attempt_end:
                    nb_close = _num(
                        entry["close"].iloc[attempt_end + 1])
                    verdict = decide_next_bar(
                        pend, _bar_dict(entry, attempt_end + 1),
                        **test_kwargs)
                else:
                    return state
                if verdict is None \
                        or not isinstance(
                            getattr(verdict, "decision", None), str) \
                        or not isinstance(
                            getattr(verdict, "log", None), str):
                    return state
                state.log("STATE 2 next-bar decisive test: "
                          + verdict.log)
                if verdict.decision == "institutional":
                    # Second-bar confirm = LATE CONFIRM: 0.5x
                    # size, differentiated management.
                    state.late_confirm = \
                        pend.get("waits_used", 0) >= 1
                    state.high_vol = pend.get("fast_path",
                                              False) is True
                    if state.late_confirm:
                        state.log("late confirm, 0.5x size")
                    state.regime_breakout = True
                    state.regime = "breakout_trend"
                    state.direction = -state.direction
                    state.zone = {
                        **state.zone, "kind": "breaker",
                        "level": _num(pend["edge"]),
                        "top": _num(pend["edge"]) + 0.5 * atr,
                        "bottom": _num(pend["edge"])
                        - 0.5 * atr}
                    state.sweep = {}
                    state.sweep_confirmed = False
                    state.pending_ambiguous = {}
                    state.bars_in_state = 0
                    state.state = HTF_ZONE_APPROACH
                    return state
                if verdict.decision == "retail":
                    # Close back inside = sweep.  The sweep
                    # extreme is the attempt's extreme; the
                    # displacement leg starts from it.  Return
                    # now: the advance() loop re-enters and
                    # runs the displacement check with the
                    # sweep already confirmed (no
                    # re-classification).
                    state.sweep = {
                        "bar_pos": attempt_end,
                        "wick": _num(pend["sweep_wick"]),
                        "edge": _num(pend["edge"]),
                        "close": nb_close}
                    state.sweep_confirmed = True
                    state.pending_ambiguous = {}
                    state.bars_in_state = 0
                    state.log("STATE 2: next-bar decisive "
                              "test retail -> sweep confirmed")
                    return state
                elif verdict.decision == "wait":
                    state.pending_ambiguous = {
                        **pend,
                        "attempt_end_pos": attempt_end + 1,
                        "waits_used":
                            pend.get("waits_used", 0) + 1}
                    return state
                else:  # invalidate
                    state.log("STATE 2: next-bar decisive "
                              "test invalidated — back to "
                              "STATE 1")
                    state.pending_ambiguous = {}
                    state.state = HTF_ZONE_APPROACH
                    state.bars_in_state = 0
                    return state
            # Stale: no sweep within 3 H1 bars of band entry.
            if _bars_since_m15(entry, state.band_entry_ts) \
                    > SWEEP_MAX_AGE_M15:
                state.log("no sweep in 3 H1 bars (zone still "
                          "active) — back to STATE 1")
                state.state = HTF_ZONE_APPROACH
                state.band_entry_ts = None
                state.bars_in_state = 0
                return state
            sv = classify_sweep(entry, state.zone,
                                direction=state.direction, atr=atr)
            if _verdict_dict(sv, "sweep") is None \
                    or not isinstance(sv.kind, str) \
                    or not _is_num(sv.edge):
                return state
            if sv.kind in ("valid_sweep", "weak_sweep"):
                state.sweep = asdict(sv)
                state.sweep_confirmed = True
                state.pending_ambiguous = {}
                state.bars_in_state = 0
                state.log("STATE 2 sweep: " + sv.log)
            elif sv.kind == "breach":
                # First-bar confirm: clean, not late.
                state.late_confirm = False
                state.high_vol = _high_vol(frames, atr)
                state.regime_breakout = True
                state.regime = "breakout_trend"
                state.direction = -state.direction
                state.zone = {**state.zone, "kind": "breaker",
                              "level": sv.edge,
                              "top": sv.edge + 0.5 * atr,
                              "bottom": sv.edge - 0.5 * atr}
                state.sweep = {}
                state.sweep_confirmed = False
                state.bars_in_state = 0
                state.log("STATE 2 -> BREAKOUT: " + sv.log)
                state.state = HTF_ZONE_APPROACH
                return state
            elif sv.kind == "breach_pending":
                # Closes beyond, but BOS/body/displacement not
                # all confirmed: let the footprint score route
                # it — institutional (>=70) breaks out now,
                # retail (<40) is a weak breakout (stay in sweep
                # logic), ambiguous (40-69) waits for the
                # decisive next-bar test (live/nextbar.py).
                fs = score_breakout(entry, sv.edge,
                                    -state.direction, atr)
                if not _is_num(getattr(fs, "total", None)) \
                        or not isinstance(getattr(fs, "log", None),
                                          str) \
                        or not (getattr(fs, "attempt_start", None)
                                is None or _exact_int(
                                    fs.attempt_start)) \
                        or not (getattr(fs, "attempt_end", None)
                                is None or _exact_int(
                                    fs.attempt_end)):
                    return state
                state.log("STATE 2: " + sv.log + f" | {fs.log}")
                if fs.total >= 70:
                    # First-bar confirm: clean, not late.
                    state.late_confirm = False
                    state.high_vol = _high_vol(frames, atr)
                    state.regime_breakout = True
                    state.regime = "breakout_trend"
                    state.direction = -state.direction
                    state.zone = {**state.zone, "kind": "breaker",
                                  "level": sv.edge,
                                  "top": sv.edge + 0.5 * atr,
                                  "bottom": sv.edge - 0.5 * atr}
                    state.sweep = {}
                    state.sweep_confirmed = False
                    state.bars_in_state = 0
                    state.log("STATE 2 -> BREAKOUT (footprint "
                              f"score {fs.total:.0f}): " + sv.log)
                    state.state = HTF_ZONE_APPROACH
                    return state
                if fs.total < 40:
                    state.log("STATE 2: weak retail breakout "
                              "(footprint score "
                              f"{fs.total:.0f}) — sweep logic, "
                              "no chase")
                    return state
                # Ambiguous: store the attempt for the
                # next-bar decisive test on the next advance.
                # High volatility -> M5 fast path (next 2 M5
                # bars decide, max 10 min), never 2 M15.
                fast = _high_vol(frames, atr)
                m5_end = -1
                if fast and frames.get("M5") is not None:
                    m5_end = len(frames["M5"]) - 1
                swing_lvl = None
                if fs.attempt_start is not None and \
                        fs.attempt_start > 2 * 3 + 5:
                    sub = entry.iloc[:fs.attempt_start]
                    try:
                        h_, l_ = find_swings(
                            sub["high"].to_numpy(dtype=float),
                            sub["low"].to_numpy(dtype=float), 3)
                        sw = h_ if -state.direction > 0 else l_
                        if sw:
                            swing_lvl = float(sw[-1][1])
                    except Exception:
                        swing_lvl = None
                attempt = entry.iloc[
                    fs.attempt_start:fs.attempt_end + 1] \
                    if fs.attempt_start is not None else entry
                if len(attempt) == 0:
                    return state
                if -state.direction > 0:
                    sweep_wick = _num(attempt["high"].max())
                else:
                    sweep_wick = _num(attempt["low"].min())
                if sweep_wick is None:
                    return state
                state.pending_ambiguous = {
                    "kind": "pending_breakout",
                    "score": fs.total, "edge": sv.edge,
                    "breakout_dir": -state.direction,
                    "attempt_end_pos": fs.attempt_end,
                    "attempt_start_pos": fs.attempt_start,
                    "sweep_wick": sweep_wick,
                    "swing_level": swing_lvl,
                    "fvg": fs.fvg if _valid_subdict(
                        {"fvg": fs.fvg}, context="pending_ambiguous")
                    else {},
                    "waits_used": 0, "fast_path": fast,
                    "m5_attempt_end": m5_end}
                state.log(f"STATE 2: ambiguous breakout, score "
                          f"{fs.total:.0f}, awaiting next-bar "
                          "decisive test"
                          + (" — high-volatility fast path, M5 "
                             "decisive test, max 10 min"
                             if fast else ""))
                return state
            elif sv.kind == "false_breakout":
                state.log("STATE 2: " + sv.log)
                return state
            elif sv.kind == "wick_without_liquidity":
                state.log("STATE 2: " + sv.log
                          + " — back to STATE 1")
                state.state = HTF_ZONE_APPROACH
                state.bars_in_state = 0
                return state
            elif sv.kind in ("ambiguous", "ambiguous_pending"):
                state.pending_ambiguous = asdict(sv)
                state.log("STATE 2: " + sv.log)
                return state
            else:
                return state
        # Sweep confirmed -> displacement check (Dynamic ATR
        # Regime thresholds: HIGH raises the bar).
        disp = evaluate_displacement(
            entry, sweep=state.sweep, direction=state.direction,
            atr=atr, m5_frame=frames.get("M5"),
            disp_min_atr=atr_thresh["disp_min_atr"],
            volume_spike_min=atr_thresh["volume_spike_min"])
        if _verdict_dict(disp, "displacement") is None:
            return state
        if disp.valid is True:
            state.state = INDUCEMENT_DISPLACEMENT
            state.displacement = asdict(disp)
            state.bars_in_state = 0
            state.log("STATE 2 -> STATE 3: " + disp.log)
            return state
        if disp.complete is True or disp.hard is True:
            state.log("STATE 2: " + disp.log + " — back to STATE 1")
            state.state = HTF_ZONE_APPROACH
            state.sweep = {}
            state.sweep_confirmed = False
            state.displacement = {}
            state.bars_in_state = 0
            return state
        # Awaiting more bars; the sweep itself ages out after
        # 12 M15 bars without displacement.
        sweep_pos = state.sweep.get("bar_pos", -1)
        if not _exact_int(sweep_pos):
            sweep_pos = -1
        if sweep_pos >= 0 and (len(entry) - 1 - sweep_pos) \
                > SWEEP_MAX_AGE_M15:
            state.log("sweep without displacement (aged out) — "
                      "back to STATE 1")
            state.state = HTF_ZONE_APPROACH
            state.sweep = {}
            state.sweep_confirmed = False
            state.displacement = {}
            state.bars_in_state = 0
        return state

    # ---- STATE 3 INDUCEMENT_DISPLACEMENT ----
    if state.state == INDUCEMENT_DISPLACEMENT:
        disp = evaluate_displacement(
            entry, sweep=state.sweep, direction=state.direction,
            atr=atr, m5_frame=frames.get("M5"),
            disp_min_atr=atr_thresh["disp_min_atr"],
            volume_spike_min=atr_thresh["volume_spike_min"])
        if _verdict_dict(disp, "displacement") is None:
            return state
        if disp.valid is True:
            state.displacement = asdict(disp)
            if disp.inducement_taken is False:
                state.stronger_confirm = True
                state.log("inducement not taken, weaker — needs "
                          "stronger FVG confirm")
            if disp.strength == "weak":
                state.stronger_confirm = True
            state.state = LTF_CONFIRMATION
            state.bars_in_state = 0
            state.log("STATE 3 -> STATE 4: " + disp.log)
            return state
        if disp.complete is True or disp.hard is True:
            state.log("STATE 3: " + disp.log + " — back to STATE 1")
            state.state = HTF_ZONE_APPROACH
            state.sweep = {}
            state.sweep_confirmed = False
            state.displacement = {}
            state.bars_in_state = 0
            return state
        return state

    # ---- STATE 4 LTF_CONFIRMATION ----
    if state.state == LTF_CONFIRMATION:
        conf = evaluate_confirmation(
            entry, displacement=state.displacement,
            direction=state.direction, atr=atr)
        if not isinstance(getattr(conf, "decision", None), str) \
                or not isinstance(getattr(conf, "log", None), str) \
                or not _valid_subdict(asdict(conf),
                                      context="confirm"):
            return state
        state.confirm = asdict(conf)
        if conf.decision in ("confirm", "wait_retracement",
                             "complex_pullback"):
            if conf.decision == "complex_pullback":
                state.complex_pullback = True
            # Opposing zone + risk tier (never gates — the tier
            # decides size/management, the opposing zone moves
            # TPs).  The entry zone tier is computed from the
            # HTF zone itself (score / touches / displacement /
            # TF / volume).
            entry_tier = risk_tier(state.zone or {})
            plan = evaluate_entry(
                entry, confirmation=conf,
                displacement=state.displacement,
                sweep=state.sweep, direction=state.direction,
                atr=atr, zone=state.zone,
                opposite_levels=None,
                m5_frame=frames.get("M5"),
                m1_frame=frames.get("M1"),
                dxy_frame=frames.get("DXY"),
                silver_frame=frames.get("SILVER"),
                late_confirm=bool(state.late_confirm),
                risk_tier=entry_tier)
            plan_ok = getattr(plan, "valid", None) is True \
                and _is_num(getattr(plan, "entry_price", None)) \
                and _is_num(getattr(plan, "stop", None)) \
                and _is_num(getattr(plan, "tp1", None)) \
                and _is_num(getattr(plan, "tp2", None)) \
                and (getattr(plan, "tp3", None) is None
                     or _is_num(plan.tp3)) \
                and isinstance(getattr(plan, "entry_type", None),
                               str) \
                and isinstance(getattr(plan, "log", None), str) \
                and (conf.choch_extreme is None
                     or _is_num(conf.choch_extreme)) \
                and not _geometry_poisoned(
                    {"price": plan.entry_price, "stop": plan.stop,
                     "targets": [plan.tp1, plan.tp2, plan.tp3]},
                    state.direction)
            if plan_ok:
                # Opposing-zone TP adjustment on the entry plan
                # (management recomputes it for its own ladder
                # in mark_entered).  The opposing zone is the
                # nearest ACTIVE MAJOR zone beyond the entry
                # in the trade direction.
                opp = opposing_zone_for(
                    zones, entry_price=plan.entry_price,
                    direction=state.direction)
                tp_adj = {}
                if opp:
                    tp_adj = adjust_tps(
                        entry_price=plan.entry_price,
                        stop=plan.stop,
                        direction=state.direction,
                        opposing=opp, atr=atr,
                        tp1=plan.tp1, tp2=plan.tp2, tp3=plan.tp3,
                        tp1_pct=0.50, tp2_pct=0.25, tp3_pct=0.25)
                    if _is_num(tp_adj.get("tp2")):
                        plan.tp2 = _num(tp_adj["tp2"])
                    if _is_num(tp_adj.get("tp3")):
                        plan.tp3 = _num(tp_adj["tp3"])
                    else:
                        plan.tp3 = None
                    plan.rr_tp2 = abs(plan.tp2 - plan.entry_price) \
                        / abs(plan.entry_price - plan.stop) \
                        if plan.entry_price != plan.stop else 0.0
                if opp and not _valid_subdict(
                        opp, context="opposing"):
                    opp, tp_adj = {}, {}
                state.opposing = dict(opp or {})
                state.entry_tier = entry_tier \
                    if isinstance(entry_tier, str) else ""
                opp_level = _num((opp or {}).get("level"))
                state.opposing_atr = (
                    (opp_level - plan.entry_price)
                    * state.direction / atr
                    if opp_level is not None and atr > 0 else 0.0)
                state.tp_adjustment = dict(tp_adj or {}) \
                    if _valid_subdict(tp_adj or {},
                                      context="tp_adjustment") \
                    else {}
                state.state = ENTRY
                state.entry = {
                    "price": plan.entry_price, "stop": plan.stop,
                    "targets": [plan.tp1, plan.tp2, plan.tp3],
                    "entry_type": plan.entry_type,
                    "plan": asdict(plan),
                    "invalidation": conf.choch_extreme}
                state.invalidation = conf.choch_extreme
                state.bars_in_state = 0
                state.log(plan.log)
                if tp_adj:
                    state.log(tp_adj.get("log", "")
                              if isinstance(tp_adj.get("log"), str)
                              else "")
                state.log(f"Zone tier: {entry_tier}")
                # Unified fractal: the style is DERIVED from the
                # HTF zone TF + trigger TF + target distance —
                # never hardcoded per playbook.  One engine, all
                # horizons.
                style = derive_style(
                    str(state.zone.get("tf", "")), entry_tf,
                    abs(plan.tp2 - plan.entry_price) / atr
                    if atr > 0 else None)
                state.log(f"style={style} (zone "
                          f"{state.zone.get('tf')} -> trigger "
                          f"{entry_tf})")
            else:
                state.log(f"STATE 5 entry invalid: "
                          f"{plan.invalid_reason} — back to STATE 1")
                return _fresh_start(state.regime)
            return state
        if conf.decision in ("wait_fvg", "wait_structure"):
            state.log("STATE 4: " + conf.log)
            return state
        if conf.decision in ("stale", "mitigated"):
            state.log("STATE 4: " + conf.log
                      + " — back to STATE 3 (await new FVG)")
            state.state = INDUCEMENT_DISPLACEMENT
            state.confirm = {}
            state.bars_in_state = 0
            return state
        # missed / invalid -> back to STATE 1, never chase.
        state.log("STATE 4: " + conf.log + " — back to STATE 1")
        return _fresh_start(state.regime)

    # ---- STATE 5 ENTRY ----
    if state.state == ENTRY:
        # Chain complete: the runner's gates (score, confluence,
        # manipulation, cost, margin) decide the order.  The
        # machine holds ENTRY until marked entered or invalidated.
        # Invalidation: close back through the CHoCH extreme, or
        # close THROUGH the confirm FVG's far side (level failed).
        fvg = state.confirm.get("fvg") or {}
        through_fvg = False
        if isinstance(fvg, dict) and fvg:
            bottom, top = _num(fvg.get("bottom")), _num(fvg.get("top"))
            if bottom is not None and top is not None:
                if state.direction > 0 and price < bottom:
                    through_fvg = True
                if state.direction < 0 and price > top:
                    through_fvg = True
        if (state.invalidation is not None and (
                (state.direction > 0 and price < state.invalidation)
                or (state.direction < 0
                    and price > state.invalidation))) \
                or through_fvg:
            state.log("entry invalidated before fill — back to "
                      "STATE 1")
            state.state = HTF_ZONE_APPROACH
            state.entry = {}
            state.confirm = {}
            state.invalidation = None
            state.bars_in_state = 0
        return state

    if state.state == MANAGEMENT:
        ok, reason = narrative_invalidation(state, frames)
        if ok:
            state.state = EXIT
            state.exit_reason = reason
            state.log(f"management invalidation: {reason}")
            return state
        # STATE 6 bar-close bookkeeping (breakeven / partials
        # / trailing / time-stop / upgrade) from the plan
        # attached by mark_entered.  Invalidation above is
        # authoritative; evaluate_management is told the
        # position is not invalidated (fvg_mitigated=False
        # with through recomputed inside is consistent:
        # invalidation already ruled out).  Elapsed H1 is
        # bars_in_state: advance() is called once per H1
        # close by the runner, so one refresh is one H1 bar.
        # Volume is not known on the bar-close path, so the
        # upgrade gate (needs volume) stays for the tick path.
        if state.management and state.entry:
            fvg = state.confirm.get("fvg") or {}
            struct = None
            if isinstance(fvg, dict) and fvg:
                struct = _num(fvg.get("bottom")) \
                    if state.direction > 0 else _num(fvg.get("top"))
            action = evaluate_management(
                plan=state.management,
                direction=state.direction,
                entry_price=_num(state.entry.get("price")),
                stop=_num(state.entry.get("stop")),
                current_price=price,
                elapsed_h1=state.bars_in_state,
                atr=atr, atr_ratio=state.atr_ratio,
                choch_extreme=state.invalidation,
                fvg_mitigated=False,
                structure_level=struct,
                already_taken=tuple(state.management.get(
                    "partials_taken", ())),
                current_sl=state.management.get(
                    "trailing_stop"))
            if not _valid_subdict(getattr(action, "plan", None),
                                  context="management"):
                return state
            state.management = action.plan
            if action.breakeven is True \
                    and not state.management.get(
                    "breakeven_moved"):
                state.management["breakeven_moved"] = True
                state.log("STATE 6: breakeven due")
            taken = list(state.management.get("partials_taken", []))
            partials = action.partials \
                if isinstance(action.partials, list) else []
            newly = [t for t in partials
                     if isinstance(t, str) and t not in taken]
            if newly:
                state.management["partials_taken"] = taken + newly
                state.log("STATE 6: partials hit: "
                          + ", ".join(newly))
            if _is_num(action.new_sl):
                state.management["trailing_stop"] = _num(
                    action.new_sl)
                state.log(f"STATE 6: trailing SL -> "
                          f"{action.new_sl:.2f}")
            if action.exit == "time_stop":
                state.state = EXIT
                state.exit_reason = "time_stop"
                state.log("STATE 6: time stop — exit")
            for line in action.log \
                    if isinstance(action.log, list) else []:
                state.log(line)
        return state

    return state


def mark_entered(state: NarrativeState, *, entry_price: float,
                 stop: float, targets: list) -> NarrativeState:
    """Runner calls this on fill: ENTRY -> MANAGEMENT.

    Attaches the differentiated management plan (clean vs
    late confirm, entry-zone risk tier, opposing-zone TP
    adjustment, Dynamic ATR time-stop scaling) so the runner
    manages from one plan, not ad-hoc rules.

    Strict fill: bool/str numerics, a wrong-side stop or
    target, char-split targets, an invalid plan, or a poisoned
    state refuse the fill and hold ENTRY — the management plan
    is built and validated BEFORE any state mutation, so a
    refused fill never leaves a half-entered machine.  A None
    target leg is a missing leg (dropped); a non-finite leg is
    dropped the same way, but a coerced leg refuses.
    """
    if not isinstance(state, NarrativeState):
        return NarrativeState()
    if not _exact_int(state.state) or state.state != ENTRY:
        return state

    def _refuse(why: str) -> NarrativeState:
        state.log(f"fill refused: {why} — holding ENTRY")
        return state

    price, stop_v = _num(entry_price), _num(stop)
    if price is None or stop_v is None:
        return _refuse("entry/stop not honest finite numbers")
    if not _exact_int(state.direction) \
            or state.direction not in (1, -1):
        return _refuse("direction is not exactly +/-1")
    if (price - stop_v) * state.direction <= 0:
        return _refuse("stop on the wrong side of entry")
    if targets is None:
        targets = []
    if not isinstance(targets, (list, tuple)):
        return _refuse("targets is not a list")
    clean_targets = []
    for t in targets:
        if t is None:
            continue
        if isinstance(t, float) and not math.isfinite(t):
            continue  # missing leg, honestly absent
        leg = _num(t)
        if leg is None:
            return _refuse("target leg is not an honest number")
        clean_targets.append(leg)
    if _geometry_poisoned(
            {"price": price, "stop": stop_v,
             "targets": clean_targets}, state.direction):
        return _refuse("targets on the wrong side or unordered")
    if not _valid_subdict(state.entry, context="entry"):
        return _refuse("entry plan is poisoned")
    plan = state.entry.get("plan")
    if plan is not None and (not isinstance(plan, dict)
                             or (plan and plan.get("valid")
                                 is not True)):
        return _refuse("entry plan is not valid")
    if type(state.late_confirm) is not bool \
            or type(state.high_vol) is not bool:
        return _refuse("confirm flags are not booleans")
    if state.entry_tier not in ("", "GREEN", "YELLOW", "RED"):
        return _refuse("entry tier is unknown")
    opposing = {} if state.opposing is None else state.opposing
    if not _valid_subdict(opposing, context="opposing"):
        return _refuse("opposing zone is poisoned")
    if opposing and not _is_num(opposing.get("level")):
        return _refuse("opposing zone has no honest level")
    if not _is_num(state.atr_value) or state.atr_value < 0 \
            or not _is_num(state.atr_ratio) or state.atr_ratio < 0 \
            or not isinstance(state.atr_regime, str):
        return _refuse("ATR bookkeeping is poisoned")
    # Management ladder: clean 1.0x TP 1R/2R/3R vs late
    # 0.5x TP 0.75R/1.5R/2R, then the entry-zone tier
    # (most conservative ladder wins), then the opposing
    # zone moves TPs (never aborts).
    mgmt = asdict(plan_management(
        direction=state.direction, entry_price=price,
        stop=stop_v, late_confirm=state.late_confirm,
        high_vol=state.high_vol))
    if state.entry_tier:
        mgmt = apply_tier_to_management(
            mgmt, state.entry_tier, entry_price=price,
            stop=stop_v, direction=state.direction)
    if not _valid_subdict(mgmt, context="management") \
            or not _is_num(mgmt.get("tp1")) \
            or not _is_num(mgmt.get("tp2")):
        return _refuse("management plan is invalid")
    adj_log = ""
    if opposing and state.atr_value > 0:
        tp_adj = adjust_tps(
            entry_price=price, stop=stop_v,
            direction=state.direction, opposing=opposing,
            atr=state.atr_value,
            tp1=mgmt["tp1"], tp2=mgmt["tp2"],
            tp3=mgmt.get("tp3"),
            tp1_pct=mgmt["tp1_pct"], tp2_pct=mgmt["tp2_pct"],
            tp3_pct=mgmt.get("tp3_pct", 0.0))
        if not isinstance(tp_adj, dict) \
                or not _is_num(tp_adj.get("tp1")) \
                or not _is_num(tp_adj.get("tp2")):
            return _refuse("opposing-zone adjustment is invalid")
        mgmt["tp1"] = _num(tp_adj["tp1"])
        mgmt["tp2"] = _num(tp_adj["tp2"])
        mgmt["tp3"] = _num(tp_adj.get("tp3"))
        for key in ("tp1_pct", "tp2_pct", "tp3_pct",
                    "trail_cap_price", "trail_lock_r"):
            if _is_num(tp_adj.get(key)):
                mgmt[key] = _num(tp_adj[key])
        # Keep the R multiples consistent with the
        # adjusted prices.
        _r = abs(price - stop_v)
        if _r > 0:
            for _k in ("tp1", "tp2", "tp3"):
                if mgmt.get(_k) is not None:
                    mgmt[f"{_k}_r"] = (
                        mgmt[_k] - price) * state.direction / _r
        for key in ("exit_all_at_tp2", "allow_runner"):
            if type(tp_adj.get(key)) is bool:
                mgmt[key] = tp_adj[key]
        if isinstance(tp_adj.get("log"), str):
            mgmt["tp_adjustment_log"] = tp_adj["log"]
            adj_log = tp_adj["log"]
    # Dynamic ATR Regime: time-stop scales with the ATR
    # ratio at fill (never above baseline, never below
    # 3 H1).  SL is locked at fill — ATR never widens it.
    if state.atr_ratio > 1.0:
        base_stop = mgmt.get("time_stop_h1", 12)
        if not _exact_int(base_stop):
            return _refuse("management time stop is invalid")
        scaled = scaled_time_stop(base_stop, state.atr_ratio)
        if not _exact_int(scaled):
            return _refuse("management time stop is invalid")
        mgmt["time_stop_h1"] = scaled
    mgmt["atr_ratio"] = state.atr_ratio
    mgmt["atr_regime"] = state.atr_regime
    if not _valid_subdict(mgmt, context="management"):
        return _refuse("management plan is invalid")
    # Commit only now: a refused fill above mutated nothing
    # but the log.
    state.state = MANAGEMENT
    state.entry = {**state.entry, "price": price,
                   "stop": stop_v, "targets": clean_targets}
    state.management = mgmt
    state.bars_in_state = 0
    if adj_log:
        state.log(adj_log)
    state.log(f"filled at {price:.1f} — MANAGEMENT")
    state.log(mgmt.get("log", "")
              if isinstance(mgmt.get("log"), str) else "")
    return state


def mark_exited(state: NarrativeState, *, reason: str,
                r: float | None = None) -> NarrativeState:
    """Runner calls this on TP / SL / time stop: -> EXIT.

    Strict: a bool/str/non-finite R is unknown (None), never
    coerced; the reason is single-line text or "unknown"."""
    if not isinstance(state, NarrativeState):
        state = NarrativeState()
    state.state = EXIT
    state.exit_reason = _single_line(reason, "unknown")
    state.exit_r = _num(r)
    state.log(f"exit: {state.exit_reason} R={state.exit_r}")
    return state


def finalize_exit(state: NarrativeState, *, reason: str,
                  partials: list | None = None,
                  final_r: float = 0.0,
                  pnl_dollars: float | None = None,
                  exit_price: float | None = None
                  ) -> tuple[NarrativeState, dict]:
    """STATE 7 Exit/Journal — the canonical runner path on exit.

    Journals the full narrative chain (``live/exit.py``), logs
    ``STATE 7 EXIT: <reason>, R=<r>, -> STATE 0``, and resets the
    machine to STATE 0 IDLE.  The reset clears the setup (zone,
    sweep, displacement, confirm, entry, management, opposing,
    TP adjustment, invalidation, late/high-vol flags) but KEEPS
    the regime, the exit reason/R, and the journal entry (on
    ``last_exit_journal``).  The zone cache lives in the
    ZoneStore, not in this state — nothing to clear there.

    ``partials`` is a list of ``{"fraction": f, "r": r}`` for each
    partial already banked; ``final_r`` is the R of the final
    exit on the remainder (measured against the SL locked at
    fill, never a recalculated one).  Returns (idle_state,
    journal_entry).
    """
    if not isinstance(state, NarrativeState):
        state = NarrativeState()
    canon = normalize_exit_reason(
        reason if isinstance(reason, str) else "unknown")
    total = realized_r(partials, final_r)
    journal = build_journal_entry(
        state, reason=canon, realized=total,
        pnl_dollars=_num(pnl_dollars),
        exit_price=_num(exit_price),
        partials=partials if isinstance(partials, list) else None)
    regime = state.regime if isinstance(state.regime, str) \
        else "unknown"
    idle = NarrativeState(
        regime=regime, exit_reason=canon, exit_r=_num(total))
    idle.last_exit_journal = journal \
        if isinstance(journal, dict) else {}
    idle.narrative = [x for x in state.narrative
                      if isinstance(x, str)] \
        if isinstance(state.narrative, list) else []
    idle.log(f"STATE 7 EXIT: {canon}, R={total:.2f}, -> STATE 0")
    return idle, journal


def narrative_invalidation(state: NarrativeState,
                           frames: dict) -> tuple[bool, str]:
    """Management invalidation: close back through the CHoCH
    extreme AND the confirm FVG mitigated.  Both required —
    one alone is noise, not invalidation.

    A poisoned invalidation level fails CLOSED (invalidated):
    NaN comparisons are all False, so reading it as "not
    through" would hold a dead position forever.  A partial /
    junk confirm FVG likewise fails closed once price is
    through.  A junk price/direction fabricates nothing."""
    if not isinstance(state, NarrativeState) \
            or not _exact_int(state.state) \
            or state.state != MANAGEMENT:
        return False, ""
    if not _exact_int(state.direction) \
            or state.direction not in (1, -1):
        return False, ""
    inv = state.invalidation
    if inv is not None and not _is_num(inv):
        return True, "invalidation level unreadable — fail closed"
    clean = _validate_frames(frames)
    if not clean:
        return False, ""
    _tf, entry = _entry_frame(clean)
    if entry is None or inv is None:
        return False, ""
    price = _num(entry["close"].iloc[-1])
    if price is None:
        return False, ""
    through = (state.direction > 0 and price < inv) or \
        (state.direction < 0 and price > inv)
    if not through:
        return False, ""
    fvg = state.confirm.get("fvg") \
        if isinstance(state.confirm, dict) else None
    if fvg is None or fvg == {}:
        # No FVG recorded (e.g. breakout-stop entry): the
        # FVG condition is vacuous — the CHoCH break alone
        # invalidates.  Behaviour preserved from before the
        # STATE 6 refactor.
        return True, ("close back through CHoCH extreme "
                      "(no confirm FVG recorded)")
    if not isinstance(fvg, dict) or not _is_num(fvg.get("top")) \
            or not _is_num(fvg.get("bottom")) \
            or fvg["top"] < fvg["bottom"]:
        return True, ("close back through CHoCH extreme, "
                      "confirm FVG unreadable — fail closed")
    c = entry["close"].to_numpy(dtype=float)
    mitigated = bool(np.any((c >= fvg["bottom"])
                            & (c <= fvg["top"])))
    ok, reason = check_invalidation(
        through_choch=through, fvg_mitigated=mitigated)
    if not ok:
        return False, ""
    return True, reason


def chain_check(state: NarrativeState | dict,
                direction: int) -> tuple[bool, str]:
    """Gate 0e: does this signal carry a COMPLETE narrative chain?

    Only playbooks with ``requires_narrative_chain`` are checked.
    The chain is complete at ENTRY / MANAGEMENT, at the signal's
    direction.  Everything earlier is 'chain incomplete' — the
    pattern fired alone, which never trades.

    Exact ints only: "5", 5.0, True and inf are not states, and
    "1", 1.0, True are not directions — coercion never opens
    the gate, and junk never crashes it."""
    if isinstance(state, NarrativeState):
        st, d = state.state, state.direction
    elif isinstance(state, dict):
        st, d = state.get("state", IDLE), state.get("direction", 0)
    else:
        st, d = None, None
    if _exact_int(direction) and direction in (1, -1) \
            and _exact_int(st) and st in (ENTRY, MANAGEMENT) \
            and _exact_int(d) and d == direction:
        return True, "narrative chain complete"
    name = STATE_NAMES.get(st, "?") if _exact_int(st) else "?"
    asked = f"{direction:+d}" if _exact_int(direction) else "?"
    return False, (f"narrative chain incomplete: {name} "
                   f"(need ENTRY at direction {asked})")


def amd_for_state(state: NarrativeState) -> str:
    """AMD narrative mapping for the current state (exact int
    state only; junk is unknown, never a coerced phase)."""
    value = state.state if isinstance(state, NarrativeState) \
        else None
    if not _exact_int(value):
        return "unknown"
    if value in (IDLE, HTF_ZONE_APPROACH):
        return "accumulation"
    if value == LIQUIDITY_SWEEP:
        return "manipulation"
    if value in (INDUCEMENT_DISPLACEMENT, LTF_CONFIRMATION,
                 ENTRY, MANAGEMENT, EXIT):
        return "distribution"
    return "unknown"
