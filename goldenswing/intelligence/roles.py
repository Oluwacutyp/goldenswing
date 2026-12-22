"""Strategy-specific timeframe-role maps (blueprint §6).

Each setup instance stores an IMMUTABLE role map.  Later stages
(pending tracking, re-evaluation, chart rendering, position
management, journaling) consume the stored map — they never look
the clocks up again from a family default.

Exact blueprint §6 names:
- ``context_tf`` — broader market environment
- ``formation_tf`` — where the opportunity develops
- ``refinement_tf`` (optional) — where the setup becomes more precise
- ``trigger_tf`` — where the actual triggering condition occurs
- ``entry_tf`` — where execution is assessed
- ``management_tf`` — where the trade is monitored
- ``invalidation_tf`` — the conditions that invalidate the thesis
  (may reference more than one clock; stored as a single string,
  comma-separated if several)
- ``expected_horizon`` — how long the thesis is expected to take
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .data import TF_MINUTES, plain_str, plain_tf, safe_text

# A pure-duration horizon ("30m", "30 min", "0.5h") is one
# identity in canonical minutes; free-text horizons ("M5
# scalp, 30-120 min", "multi-day") stay as declared.
_PURE_HORIZON_RE = re.compile(
    r"^([+-]?[0-9]+(?:\.[0-9]+)?)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|week|weeks)$",
    re.IGNORECASE)
_RANGE_HORIZON_RE = re.compile(
    r"^(-?[0-9]+(?:\.[0-9]+)?)\s*(?:-|–|—|to)\s*"
    r"(-?[0-9]+(?:\.[0-9]+)?)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|week|weeks)$",
    re.IGNORECASE)
_HORIZON_UNIT_MINUTES = {
    "s": 1 / 60, "sec": 1 / 60, "secs": 1 / 60,
    "second": 1 / 60, "seconds": 1 / 60, "m": 1.0, "min": 1.0,
    "mins": 1.0, "minute": 1.0, "minutes": 1.0, "h": 60.0,
    "hr": 60.0, "hrs": 60.0, "hour": 60.0, "hours": 60.0,
    "d": 1440.0, "day": 1440.0, "days": 1440.0,
    "w": 10080.0, "week": 10080.0, "weeks": 10080.0}
# Plain-English duration dress (reader12c): "half an hour",
# "two hours", "1h30m", "about 30 min", "30min-2h" and a
# unitless "30-120" are the same horizon as their canonical
# minutes, not a second identity — and "about 0 min" is the
# impossible zero, not a free-text thesis.
_WORD_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2,
                 "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                 "eleven": 11, "twelve": 12}
_APPROX_PREFIX_RE = re.compile(
    r"^(?:about|approx\.?|approximately|around|roughly|~)\s+",
    re.IGNORECASE)
_APPROX_SUFFIX_RE = re.compile(
    r"\s+(?:approx\.?|approximately|or so|ish)$",
    re.IGNORECASE)
_COMPOUND_HORIZON_RE = re.compile(
    r"^([0-9]+(?:\.[0-9]+)?)\s*h(?:ours?|rs?)?\s*"
    r"([0-9]+(?:\.[0-9]+)?)\s*m(?:in(?:ute)?s?)?$",
    re.IGNORECASE)
_RANGE_UNITS_RE = re.compile(
    r"^([+-]?[0-9]+(?:\.[0-9]+)?)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|week|weeks)\s*"
    r"(?:-|–|—|to)\s*"
    r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|week|weeks)$",
    re.IGNORECASE)
_RANGE_BARE_RE = re.compile(
    r"^([+-]?[0-9]+(?:\.[0-9]+)?)\s*(?:-|–|—|to)\s*"
    r"([+-]?[0-9]+(?:\.[0-9]+)?)$", re.IGNORECASE)
_WORD_HORIZON_RE = re.compile(
    r"^(half\s+)?(a|an|one|two|three|four|five|six|seven|"
    r"eight|nine|ten|eleven|twelve)\s+"
    r"(minute|minutes|hour|hours|day|days|week|weeks)$",
    re.IGNORECASE)


@dataclass(frozen=True)
class TimeframeRoleMap:
    """Immutable per-setup timeframe-role map (blueprint §6)."""
    context_tf: str
    formation_tf: str
    refinement_tf: str | None
    trigger_tf: str
    entry_tf: str
    management_tf: str
    invalidation_tf: str
    expected_horizon: str

    def __post_init__(self):
        # Capture each field ONCE: a flipping property must not
        # validate as one clock and store/cohere as another
        # (intel7a TOCTOU).  Exact clocks only, stored plain: a
        # list/W1 entry_tf crashed or silently disabled
        # closed-bar filtering, and a lying str subclass
        # claiming "M5" over another value serialized as that
        # other clock (intel6a).
        raw = {name: getattr(self, name) for name in (
            "context_tf", "formation_tf", "refinement_tf",
            "trigger_tf", "entry_tf", "management_tf",
            "invalidation_tf", "expected_horizon")}
        clocks = {}
        for name in ("context_tf", "formation_tf", "trigger_tf",
                     "entry_tf", "management_tf"):
            plain = plain_tf(raw[name])
            if plain is None:
                raise ValueError(
                    f"role map {name} must be a known timeframe, "
                    f"got {raw[name]!r}")
            clocks[name] = plain
            object.__setattr__(self, name, plain)
        refinement = None
        if raw["refinement_tf"] is not None:
            refinement = plain_tf(raw["refinement_tf"])
            if refinement is None:
                raise ValueError(
                    f"role map refinement_tf {raw['refinement_tf']!r}")
            object.__setattr__(self, "refinement_tf", refinement)
        inv = plain_str(raw["invalidation_tf"])
        parts = [p.strip() for p in inv.split(",")] \
            if inv is not None else []
        if not parts or not all(plain_tf(p) for p in parts) \
                or len(set(parts)) != len(parts):
            raise ValueError(f"role map invalidation_tf {inv!r}")
        # Canonical order: "M5,H4" is the same map as "H4,M5",
        # not a second identity (intel8b).
        parts.sort(key=lambda part: -TF_MINUTES[part])
        object.__setattr__(self, "invalidation_tf", ",".join(parts))
        horizon = safe_text(raw["expected_horizon"], 128)
        if horizon is None or not horizon.strip():
            raise ValueError(
                "role map expected_horizon must be bounded text")
        # Canonical: a respelled " 30m " is the same horizon,
        # not a second identity; pure durations canonicalize
        # to minutes ("30 min" / "0.5h" == "30m", intel9b),
        # and an impossible pure duration (zero/negative,
        # shorter than the entry clock, beyond a year) is
        # refused, never stored as a thesis horizon.
        horizon = " ".join(horizon.split())
        # Unicode decimal digits are the same duration in
        # another script: "٣٠m" is 30m, and "٠m" is the
        # impossible zero, not a free-text thesis (reader11c).
        horizon = "".join(
            str(unicodedata.decimal(c)) if c.isdecimal() else c
            for c in horizon)
        horizon = _APPROX_SUFFIX_RE.sub(
            "", _APPROX_PREFIX_RE.sub("", horizon))
        _word = _WORD_HORIZON_RE.match(horizon)
        if _word:
            _mins = _WORD_NUMBERS[_word.group(2).lower()] \
                * _HORIZON_UNIT_MINUTES[
                    _word.group(3).lower()]
            if _word.group(1):
                _mins /= 2
            horizon = f"{_mins:g}m"
        _compound = _COMPOUND_HORIZON_RE.match(horizon)
        if _compound:
            _mins = float(_compound.group(1)) * 60 \
                + float(_compound.group(2))
            horizon = f"{_mins:g}m"
        _range_units = _RANGE_UNITS_RE.match(horizon)
        if _range_units:
            _lo = float(_range_units.group(1)) \
                * _HORIZON_UNIT_MINUTES[
                    _range_units.group(2).lower()]
            _hi = float(_range_units.group(3)) \
                * _HORIZON_UNIT_MINUTES[
                    _range_units.group(4).lower()]
            horizon = f"{_lo:g}-{_hi:g} min"
        _range_bare = _RANGE_BARE_RE.match(horizon)
        if _range_bare:
            horizon = (f"{float(_range_bare.group(1)):g}-"
                       f"{float(_range_bare.group(2)):g} min")
        ranged = _RANGE_HORIZON_RE.match(horizon)
        if ranged:
            unit = _HORIZON_UNIT_MINUTES[ranged.group(3).lower()]
            lo = float(ranged.group(1)) * unit
            hi = float(ranged.group(2)) * unit
            if not TF_MINUTES[clocks["entry_tf"]] <= lo < hi \
                    <= 366 * 1440:
                raise ValueError(
                    f"role map expected_horizon {horizon!r} "
                    "impossible for its entry clock")
            # One identity: "30 - 120 min" / "0.5-2h" and
            # "30-120 min" are the same horizon.
            horizon = f"{lo:g}-{hi:g} min"
        pure = _PURE_HORIZON_RE.match(horizon)
        if pure:
            minutes = float(pure.group(1)) \
                * _HORIZON_UNIT_MINUTES[pure.group(2).lower()]
            if not TF_MINUTES[clocks["entry_tf"]] <= minutes \
                    <= 366 * 1440:
                raise ValueError(
                    f"role map expected_horizon {horizon!r} "
                    "impossible for its entry clock")
            horizon = f"{minutes:g}m"
        object.__setattr__(self, "expected_horizon", horizon)
        # Clock coherence (every registered map satisfies it):
        # context is the broadest clock, formation inside it,
        # trigger inside formation, entry assessed on the
        # trigger clock, managed/invalidated on the formation
        # clock, refinement between trigger and context.  An
        # M1-context/D1-formation/D1-entry map is incoherent,
        # not a strategy.
        m = TF_MINUTES
        if not (m[clocks["context_tf"]] >= m[clocks["formation_tf"]]
                >= m[clocks["trigger_tf"]]
                and clocks["entry_tf"] == clocks["trigger_tf"]
                and clocks["management_tf"] == clocks["formation_tf"]
                and all(m[clocks["entry_tf"]] <= m[p]
                        <= m[clocks["context_tf"]] for p in parts)):
            raise ValueError(
                "role map clocks incoherent: "
                f"{clocks['context_tf']}/{clocks['formation_tf']}/"
                f"{clocks['trigger_tf']}/{clocks['entry_tf']}/"
                f"{clocks['management_tf']}/{inv}")
        if refinement is not None and not (
                m[clocks["trigger_tf"]] <= m[refinement]
                <= m[clocks["context_tf"]]):
            raise ValueError(
                "role map refinement_tf outside trigger..context")

    def as_dict(self) -> dict:
        # Re-validate AND serialize the clean copy: fields
        # forged past frozen=True (lying subclasses claiming
        # another clock/horizon) read as their underlying plain
        # values, and a flipping property cannot validate as
        # one map and serialize as another (intel7a).
        clean = TimeframeRoleMap(
            context_tf=self.context_tf,
            formation_tf=self.formation_tf,
            refinement_tf=self.refinement_tf,
            trigger_tf=self.trigger_tf, entry_tf=self.entry_tf,
            management_tf=self.management_tf,
            invalidation_tf=self.invalidation_tf,
            expected_horizon=self.expected_horizon)
        return {
            "context_tf": clean.context_tf,
            "formation_tf": clean.formation_tf,
            "refinement_tf": clean.refinement_tf,
            "trigger_tf": clean.trigger_tf,
            "entry_tf": clean.entry_tf,
            "management_tf": clean.management_tf,
            "invalidation_tf": clean.invalidation_tf,
            "expected_horizon": clean.expected_horizon,
        }
