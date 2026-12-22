"""Scenario book (MarketSituation program, Pass 2 — SPEC §4).

The book is the union of the two machines it generalises:

- ``judgment_thesis.ThesisKeeper`` — ONE market thesis with
  versions, children, invalidation terms evaluated as data and
  an atomic state snapshot beside the journal (WS4 pattern);
- ``setup_lifecycle.SetupLifecycleStore`` — MANY persisted
  setups with stable identity (``candidate_lifecycle.
  instance_key`` lineage) and journaled transitions.

A SCENARIO is the thesis superset (SPEC §4.1): one hypothesis —
from a playbook candidate, a §G shadow scan, or the S2 market
thesis itself — carrying its family, direction, horizon, its
OWN clocks (formation / refinement / trigger / entry /
management), geometry, invalidation terms, validity window,
evidence groups, a parent link, a version history, and — once
its trade is open — its own frozen management context.

The book holds MANY scenarios at once: long and short, same or
different timeframes, parented and independent (SPEC §4.3).
Opposing scenarios coexist; the only pair the book singles out
is the COMPETING pair (same horizon, same region, opposite
directions), which it MARKS — resolving competing pairs is
Judgment v2's job (Pass 3), never the book's.

SHADOW DISCIPLINE (Pass 2): the book proposes, relates, scores
and journals BESIDE the live paths.  Judgment's governing
decision path is untouched: governed routes still read the
legacy thesis path, the lifecycle store still owns setup
transitions (the book MIRRORS them — it never originates one),
and no order path reads the book.  Scores journaled here are
the legacy machinery's own outputs — the five-scenario
assessor's probabilities (``judgment_thesis.assess_market``)
mapped onto each scenario's side, and the S1 verdict
(``judgment.evaluate_judgment``) of the scenario's originating
candidate, attached by the runner from the funnel's own tap.
Nothing is re-derived and nothing is invented: a scenario whose
candidate was never S1-evaluated carries ``s1 = None``.

Persistence is the SetupLifecycleStore pattern: one atomic JSON
snapshot beside the journal (tmp + fsync + rename), written on
every mutation.  A state file that cannot be trusted raises
``ScenarioBookStateError`` — the runner disables the book for
the run with a loud note rather than starting from a
guessed-empty book while a state file exists (the WS4 rule).
"""
from __future__ import annotations

import copy
import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from ..state_io import (
    atomic_write_text,
    loads_state_json,
    read_state_text,
    secret_bearing,
)
from .judgment_thesis import (
    DEFAULT_RECOVER_BAND,
    DEFAULT_WEAKEN_DROP,
)
from .playbook_registry import KNOWN_TFS as _KNOWN_CLOCKS
from .playbook_registry import MANAGEMENT_HORIZONS, spec_for
from .setup_lifecycle import (
    STAGE_ARMED,
    STAGE_DETECTED,
    STAGE_EVALUATED,
    STAGE_EXPIRED,
    STAGE_FILLED,
    STAGE_INVALIDATED,
    STAGE_REJECTED,
    STAGE_SUBMITTED,
    STAGE_TRIGGER_FIRED,
    TERMINAL_STAGES,
    TrackedSetup,
)

#: Durable book state envelope (the ThesisStateStore rule: a
#: file that is not exactly this kind/version is not book state
#: and is never guessed at).
STATE_KIND = "scenario_book_state"
STATE_VERSION = 1
STATE_KEYS = ("seq", "scenarios", "closed", "relationships")

#: Cap on the closed list (2026-12-05: the list was append-only,
#: so every restart's warmup persisted a book that grew without
#: bound — snapshot() deepcopied the whole book per mutation and
#: save() fsynced it twice per touch, which is what stuck qm_m5
#: warmup for 300s+ on the live box).  The journal remains the
#: full audit; the seen-instance set (10k cap) remains the
#: primary re-routing guard, so pruning an ancient closed record
#: cannot re-fire it.  500 covers several restarts of closes.
CLOSED_CAP = 500

#: Book states (SPEC §4.1).
SCENARIO_STATES = ("proposed", "forming", "armed", "triggered",
                   "entered", "managing", "closed")
#: States in which a scenario is a live hypothesis.
LIVE_STATES = frozenset({"proposed", "forming", "armed",
                         "triggered", "entered", "managing"})
#: States that count as OPEN EXPOSURE for the cycle record
#: (SPEC §4.3: the book reports, it grants no capacity).
POSITION_STATES = frozenset({"entered", "managing"})

#: Lifecycle stage -> book state.  Stages absent here are
#: journal-only dispositions (they extend the scenario's
#: history without moving its state): execution_evaluated and
#: order_submitted happen INSIDE "triggered"; trigger_observed
#: is the WS3 shadow marker, not a stage at all.
STAGE_TO_STATE = {
    STAGE_DETECTED: "proposed",
    STAGE_ARMED: "armed",
    STAGE_TRIGGER_FIRED: "triggered",
    STAGE_FILLED: "entered",
}
#: Terminal lifecycle stage -> close_reason (SPEC §4.1's enum,
#: extended with the lifecycle's own "rejected" — §4.1 adopts
#: the lifecycle vocabulary wholesale, and "rejected" is one of
#: its terminal names).
STAGE_TO_CLOSE_REASON = {
    STAGE_FILLED: None,  # a fill ENTERS; it does not close
    STAGE_REJECTED: "rejected",
    STAGE_EXPIRED: "expired",
    STAGE_INVALIDATED: "invalidated",
}

#: The S2 market thesis mirrored as a book scenario: its family
#: name and declared clocks (the thesis cycle is H1-driven; its
#: plan's management horizon is a policy id, not a horizon word,
#: so the scenario declares the cycle's own horizon).
THESIS_FAMILY = "judgment_thesis"
THESIS_HORIZON = "intraday"
THESIS_CLOCKS = {"formation_tf": "H1", "refinement_tf": None,
                 "trigger_tf": "H1", "entry_tf": "H1",
                 "management_tf": "H1"}
#: Thesis close status -> book close_reason.
THESIS_CLOSE_REASONS = {"invalidated": "invalidated",
                        "expired": "expired",
                        "superseded": "superseded"}


class ScenarioBookStateError(RuntimeError):
    """Book state cannot be safely read, written or trusted.

    Raised with the specific gap named — the runner journals it
    and disables the book for the run rather than starting from
    a guessed-empty book."""


class ScenarioBookStore:
    """Durable book state: one atomic JSON snapshot beside the
    journal — the SetupLifecycleStore / ThesisStateStore
    pattern (tmp write + fsync + rename, so a crash mid-write
    never leaves a torn file as the state of record).  The book
    writes on every mutation; this class owns only the file and
    its envelope."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.exists()

    def save(self, state: dict) -> None:
        if not isinstance(state, dict):
            raise ScenarioBookStateError(
                "book state is not a state object")
        payload = dict(dict.items(state))
        payload["saved_ts"] = time.time()
        try:
            text = json.dumps(payload, default=str,
                              allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ScenarioBookStateError(
                f"book state is not serializable: {exc}"
            ) from exc
        try:
            # Unique mkstemp tmp via the seam (win5c): the
            # fixed "<name>.json.tmp" was a symlink write-
            # through and a two-writer collision.
            atomic_write_text(self.path, text)
        except (OSError, ValueError) as exc:
            raise ScenarioBookStateError(
                f"book state write failed: {exc}") from exc

    def load(self) -> dict:
        try:
            raw = read_state_text(self.path)
        except OSError as exc:
            raise ScenarioBookStateError(
                f"book state unreadable: {exc}") from exc
        try:
            state = loads_state_json(raw)
        except ValueError as exc:
            raise ScenarioBookStateError(
                f"book state is torn (invalid JSON: {exc})"
            ) from exc
        if not isinstance(state, dict):
            raise ScenarioBookStateError(
                "book state is not a state object "
                f"(got {type(state).__name__})")
        if type(state.get("kind")) is not str \
                or state.get("kind") != STATE_KIND:
            # Never echo the stated kind/version: a forged
            # state file's fields are untrusted content and
            # may be secret-shaped (journal8c).
            raise ScenarioBookStateError(
                f"book state kind is not {STATE_KIND!r}")
        # True == 1 and 1.0 == 1: exact int only (journal7c).
        if type(state.get("version")) is not int \
                or state.get("version") != STATE_VERSION:
            raise ScenarioBookStateError(
                f"book state version is not {STATE_VERSION}")
        missing = [k for k in STATE_KEYS if k not in state]
        if missing:
            raise ScenarioBookStateError(
                "book state is missing keys: "
                + ", ".join(missing))
        return state


@dataclass(frozen=True)
class ScenarioBookConfig:
    """Standing discipline, mirroring the thesis keeper's
    stated constants: a scenario whose assessed standing erodes
    this far from its peak is WEAKENED (journaled, new version,
    scenario stands); recovery to within the band of the peak
    clears the weakened state."""
    weaken_drop: float = DEFAULT_WEAKEN_DROP
    recover_band: float = DEFAULT_RECOVER_BAND

    def __post_init__(self):
        # Degenerate discipline knobs fall back to the
        # measured defaults: weaken_drop=-1 weakened on any
        # score, NaN recover_band never recovered (judge6c).
        for name, default in (
                ("weaken_drop", DEFAULT_WEAKEN_DROP),
                ("recover_band", DEFAULT_RECOVER_BAND)):
            value = getattr(self, name)
            if type(value) not in (int, float) \
                    or not math.isfinite(float(value)) \
                    or not 0.0 <= float(value) <= 1.0:
                object.__setattr__(self, name, float(default))
            else:
                object.__setattr__(self, name, float(value))


def _check_ladder(prices) -> None:
    """A ladder is strictly monotonic with no epsilon
    duplicates: [102, 101] / [101, 101] / a planned
    objective behind TP1 are incoherent rungs (judge9c).
    Direction is the caller's check; monotonic either way
    is this function's."""
    if len(prices) < 2:
        return
    from itertools import pairwise
    diffs = [b - a for a, b in pairwise(prices)]
    if any(abs(d) <= max(prices[0], 1.0) * 1e-5 for d in diffs) \
            or not (all(d > 0 for d in diffs)
                    or all(d < 0 for d in diffs)):
        raise ValueError("a target is not a price")


def targets_as_prices(targets) -> list[float]:
    """Targets in any shape the producers emit, as a price list.

    The Hot Scalp candidate carries its targets as a staged
    TABLE (tp1/tp2 prices plus the open runner marker and, when
    a continuation plan exists, the planned objective and its
    kind) — iterating that dict yields the LABELS ('tp1', 'tp2',
    'runner'), so a bare ``float(x)`` on it raises
    ``could not convert string to float: 'tp1'`` and the scenario
    never reaches the book.  A dict is read for its NUMERIC
    values (prices) in insertion order, skipping the markers;
    a list/tuple is coerced element-wise (a non-numeric element
    there is corrupt data and raises, as before); a single
    number becomes one target; None/empty becomes [].
    """
    def _one(raw):
        # Exact numbers only: "102" string-coerced into a
        # price, and a hostile __float__ could raise past
        # TypeError/ValueError (judge6c).
        if type(raw) not in (int, float):
            return None
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        return value if math.isfinite(value) \
            and 0 < value <= 1e7 else None

    if targets is None:
        return []
    if isinstance(targets, dict):
        # Canonical rung keys only, in rung order: keys were
        # ignored entirely, so {"tp2":105,"TP1":101,
        # "junk":999} minted a 3-rung ladder with TP1 the
        # far rung (judge7c duplicate/respelled kind keys).
        # runner/plan_kind are markers; any other key is
        # not a rung and mints nothing.
        stored = {k: v for k, v in list(dict.items(targets))
                  if type(k) is str}
        _rungs = ("tp1", "tp2", "tp3")
        _present = [r for r in _rungs
                    if stored.get(r) is not None]
        if _present and _present != list(
                _rungs[:len(_present)]):
            raise ValueError("a target is not a price")
        if stored.get("planned_objective") is not None \
                and not _present:
            # Planned objective alone posed as TP1 (judge9c
            # rung gap in new dress).
            raise ValueError("a target is not a price")
        prices = []
        for rung in ("tp1", "tp2", "tp3", "planned_objective"):
            if rung not in stored:
                continue
            raw = stored[rung]
            if raw is None or isinstance(raw, (str, bytes)):
                continue  # staged-table marker / absent rung
            value = _one(raw)
            if value is None:
                # A numeric corrupt rung (NaN/inf/huge) is
                # not a marker: the gate must see it fail,
                # never silently drop to the next rung.
                raise ValueError("a target is not a price")
            prices.append(value)
        _check_ladder(prices)
        return prices
    if isinstance(targets, (list, tuple)):
        stored_list = (list.__getitem__(targets, slice(65))
                       if isinstance(targets, list) else
                       list(tuple.__getitem__(targets, slice(65))))
        if len(stored_list) > 64:
            raise ValueError("a target is not a price")
        out = []
        for raw in stored_list:
            if isinstance(raw, bool):
                raise TypeError("a target is not a price")
            value = _one(raw)
            if value is None:
                raise ValueError("a target is not a price")
            out.append(value)
        _check_ladder(out)
        return out
    if isinstance(targets, bool):
        raise TypeError("a target is not a price")
    value = _one(targets)
    if value is None:
        raise ValueError("a target is not a price")
    return [value]


def scenario_geometry_reason(*, entry, stop, targets,
                             direction) -> str | None:
    """None when a scenario's geometry is sane, else the reason.

    Sane means: entry and stop are finite and different; the stop
    sits on the correct side (long: stop below entry; short:
    stop above entry); at least one target exists; every target
    sits ahead of entry in the trade direction.  Targets are
    read through targets_as_prices, so a Hot Scalp staged table
    is judged on its prices, not its labels.  A scenario that
    fails this never reaches the book and can never reach an
    order — the promotion gate's per-scenario check.
    """
    import math

    def _price(v):
        if type(v) not in (int, float):
            return None
        try:
            out_v = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        return out_v if math.isfinite(out_v) \
            and 0 < out_v <= 1e7 else None

    entry_f = _price(entry)
    stop_f = _price(stop)
    if entry_f is None or stop_f is None:
        return "entry/stop are not finite positive prices"
    if type(direction) not in (int, float) \
            or direction not in (1, -1):
        return "direction is not +1/-1"
    d = int(direction)
    if abs(entry_f - stop_f) <= entry_f * 1e-5:
        # Epsilon stop/target geometry is no geometry
        # (judge6c: 1e-12 away read sane).
        return "stop equals / epsilon-close to entry"
    if d > 0 and not stop_f < entry_f:
        return "stop is not below entry for a long"
    if d < 0 and not stop_f > entry_f:
        return "stop is not above entry for a short"
    try:
        prices = targets_as_prices(targets)
    except (TypeError, ValueError):
        return "targets are not prices"
    if not prices:
        return "no target"
    for target in prices:
        if not math.isfinite(target) or target <= 0:
            return "a target is not a finite positive price"
        if (target - entry_f) * d <= entry_f * 1e-5:
            return "a target is not ahead of entry"
    # Nearest first in the trade direction: [110, 101] made
    # the far rung TP1 (judge9c).
    from itertools import pairwise
    if any((b - a) * d <= 0 for a, b in pairwise(prices)):
        return "targets are not nearest-first"
    if prices and abs(prices[-1] - entry_f) \
            / abs(entry_f - stop_f) > 1000.0:
        return "target R is foreign-scale"
    if abs(entry_f - stop_f) > entry_f * 0.5 or any(
            not 0.1 <= price / entry_f <= 10.0
            for price in prices):
        # A stop half the price away / a 10x target is
        # another instrument's geometry (judge10c).
        return "geometry is foreign-scale"
    return None


def _span(scenario: dict) -> tuple[float, float] | None:
    """The scenario's price span [lo, hi] over entry, stop and
    targets — the region its trade occupies.  Incomplete
    geometry -> None (the pair is independent unless a parent
    link declares otherwise; absent stays absent).  Non-finite
    or non-positive points are corrupt, never span endpoints:
    a NaN span compares False to everything and would mark
    every pair independent."""
    geo = dict.get(scenario, "geometry")
    if not isinstance(geo, dict):
        return None
    points = [dict.get(geo, "entry"), dict.get(geo, "stop")]
    targets = dict.get(geo, "targets")
    if isinstance(targets, list):
        # No 64-target truncation: the far rung past the
        # slice hid the competing region (judge10c).
        points += list.__getitem__(targets, slice(1000000))
    elif isinstance(targets, tuple):
        points += list(tuple.__getitem__(
            targets, slice(1000000)))
    elif targets is not None:
        return None
    vals = []
    for raw in points:
        if raw is None:
            continue
        if type(raw) not in (int, float):
            # A corrupt point is incomplete geometry, never
            # a partial span that marks pairs independent
            # (judge10c).
            return None
        value = float(raw)
        if not (math.isfinite(value) and 0 < value <= 1e7):
            return None
        vals.append(value)
    if len(vals) < 2:
        return None
    return (min(vals), max(vals))

def _spans_overlap(a: tuple[float, float],
                   b: tuple[float, float]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def pair_relationship(a: dict, b: dict) -> tuple[str, dict]:
    """The deterministic relationship between two live
    scenarios (SPEC §4.2(b)), with the evidence fields that
    decided it.  Priority: a DECLARED parent link outranks
    geometry; competing (same horizon + same region + opposite
    directions) outranks conflicting (opposite directions,
    shared region, different horizons)."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return "independent", {"reason": "corrupt scenario"}
    span_a, span_b = _span(a), _span(b)
    overlap = bool(span_a and span_b
                   and _spans_overlap(span_a, span_b))
    geo_a = dict.get(a, "geometry") if isinstance(
        dict.get(a, "geometry"), dict) else {}
    geo_b = dict.get(b, "geometry") if isinstance(
        dict.get(b, "geometry"), dict) else {}
    zone_a = dict.get(geo_a, "zone_id")
    zone_b = dict.get(geo_b, "zone_id")
    # Zone identity is an exact bounded string: 1 == True
    # shared a zone neither scenario declared (judge6c).
    shared_zone = bool(_canon_word(zone_a)) \
        and _canon_word(zone_a) == _canon_word(zone_b)
    region = overlap or shared_zone

    def _dir(sc):
        value = dict.get(sc, "direction")
        if type(value) is int and value in (1, -1):
            return value
        return 0

    def _id(sc, key):
        value = dict.get(sc, key)
        return value if isinstance(value, str) \
            and value.strip() else None

    dir_a, dir_b = _dir(a), _dir(b)
    horizon_a = dict.get(a, "horizon")
    horizon_b = dict.get(b, "horizon")
    horizon_a = _canon_word(horizon_a)
    horizon_b = _canon_word(horizon_b)
    # Truncating at 64 merged distinct horizons into a
    # competing pair (judge10c).
    horizon_a = horizon_a if 0 < len(horizon_a) <= 64 else None
    horizon_b = horizon_b if 0 < len(horizon_b) <= 64 else None
    evidence = {
        "span_a": list(span_a) if span_a else None,
        "span_b": list(span_b) if span_b else None,
        "overlap": overlap,
        "shared_zone": shared_zone,
        "directions": [dir_a, dir_b],
        "horizons": [horizon_a, horizon_b],
    }
    id_a, id_b = _id(a, "scenario_id"), _id(b, "scenario_id")
    if id_a is not None and id_b is not None \
            and _canon_id(id_a) == _canon_id(id_b):
        # A scenario never competes with itself (judge9c).
        return "independent", evidence
    if id_a is not None and id_b is not None and id_a != id_b and (
            _id(a, "parent_scenario_id") == id_b
            or _id(b, "parent_scenario_id") == id_a):
        return "parent_child", evidence
    if dir_a and dir_b and dir_a == -dir_b:
        if not region:
            return "independent", evidence
        if horizon_a is not None and horizon_a == horizon_b:
            return "competing", evidence
        return "conflicting", evidence
    if dir_a and dir_a == dir_b:
        if not region:
            return "independent", evidence
        def _entry(geo):
            value = dict.get(geo, "entry")
            if type(value) not in (int, float):
                return None
            out = float(value)
            return out if math.isfinite(out) and out > 0 else None

        entry_b, entry_a = _entry(geo_b), _entry(geo_a)
        clocks_a = dict.get(a, "clocks") if isinstance(
            dict.get(a, "clocks"), dict) else {}
        clocks_b = dict.get(b, "clocks") if isinstance(
            dict.get(b, "clocks"), dict) else {}
        clock_a = dict.get(clocks_a, "formation_tf")
        clock_b = dict.get(clocks_b, "formation_tf")
        nested = bool(
            clock_a in _KNOWN_CLOCKS and clock_b in _KNOWN_CLOCKS
            and clock_a != clock_b and (
                (span_a and entry_b is not None
                 and span_a[0] <= entry_b <= span_a[1])
                or (span_b and entry_a is not None
                    and span_b[0] <= entry_a <= span_b[1])))
        return ("nested" if nested else "aligned"), evidence
    return "independent", evidence


#: Extras may enrich a scenario (provenance, strategy, zone)
#: but never rewrite its identity or lifecycle: an extras dict
#: carrying state/ticket/scenario_id would fabricate a position
#: the book never mirrored.
_RESERVED_SCENARIO_KEYS = frozenset({
    "scenario_id", "family", "route", "authority", "direction",
    "horizon", "clocks", "state", "close_reason", "geometry",
    "invalidation", "validity", "parent_scenario_id",
    "thesis_id", "thesis_version", "management",
    "management_context", "thesis_invalidated", "ticket",
    "alert_id", "setup_stage", "standing", "version",
    "history", "relationships", "created_ts", "updated_ts",
    # Judgment/evidence/score are minted by note_judgment /
    # the funnel tap, never by proposal extras (judge7c:
    # extras={"s1": {"decision": "take"}} forged the S1
    # verdict and evidence groups at birth and on refresh).
    "s1", "evidence_groups", "counter_evidence_groups",
    "score", "thesis_scenario", "formed_situation_id",
    "closed_ts"})

_CLOSE_REASONS = frozenset({
    "rejected", "expired", "invalidated", "filled",
    "superseded"})


def _exact_int(value) -> int | None:
    # Stored value only: a lying subclass __int__/__float__
    # must not mint a ticket/version (journal7c).
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        number = float.__float__(value)
        if math.isfinite(number) and number.is_integer():
            return int(number)
    return None


def _clean_ticket(value) -> int | None:
    ticket = _exact_int(value)
    return ticket if ticket is not None \
        and 0 < ticket <= 10 ** 18 else None


def _identity_key(value) -> str:
    """Compact identity for an evidence group: separator /
    invisible / fullwidth respellings ("structure.group",
    "structure/group", "STRUCTURE_GROUP", soft-hyphen) are
    one group, never two votes (judge7c)."""
    import unicodedata
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize(
        "NFKD", _decode_encoded(str.__str__(value)))
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = text.translate(_CONFUSABLES).strip().lower()
    return "".join(c for c in text if c.isalnum())


def _prob_or_none(value):
    """Probability in [0, 1] or None — huge/bool/string/NaN
    is absent, never a rendered 500% (size5b)."""
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) \
        and 0.0 <= number <= 1.0 else None


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u0442": "t", "\u0432": "b",
    "\u043d": "h", "\u1d04": "c", "\u029f": "l",
    "\u1d0f": "o", "\u1d07": "e", "\u017f": "s",
    "\u026a": "i"})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b",
                       "@": "a", "$": "s"})


def _decode_encoded(text: str) -> str:
    """Percent/HTML/literal-escape spellings are the word
    they encode (journal8c)."""
    for _ in range(3):
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
        decoded = re.sub(
            r"&#x([0-9A-Fa-f]{1,6});",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else " ",
            decoded)
        decoded = re.sub(
            r"&#([0-9]{1,7});",
            lambda m: chr(int(m.group(1)))
            if int(m.group(1)) <= 0x10FFFF else " ", decoded)
        decoded = re.sub(
            r"\\u([0-9A-Fa-f]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    return text


def _canon_word(value) -> str:
    if type(value) is not str:
        return ""
    if value.isascii() and value == value.lower() \
            and value == value.strip() and "%" not in value \
            and "&" not in value and "\\" not in value:
        return value
    text = unicodedata.normalize(
        "NFKD", _decode_encoded(value))
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = text.translate(_CONFUSABLES)
    return " ".join(text.split()).casefold()


def _vocab_word(value, known) -> str:
    """Vocabulary with leet folded only into the known set
    (journal8c): "invalidat3d" closes, unknown words keep
    their spelling."""
    word = _canon_word(value)
    if word not in known:
        leet = word.translate(_LEET)
        if leet in known:
            return leet
    return word


def _canon_id(value) -> str:
    """Compact scenario identity: respellings (case, padding,
    zero-width, separators) are one scenario, never a twin
    competing with itself (journal7c)."""
    return _identity_key(value)


_SECRET_KEY = re.compile(
    r"token|secret|password|passwd|pwd|api[_-]?key|"
    r"private[_-]?key|credential|authorization|bearer",
    re.IGNORECASE)
_SECRET_TEXT = re.compile(
    r"(?i)\b(?:t[0o]ken|s3cret|p[a4]ssw[o0]rd|passwd|pwd|"
    r"api[_\- ]?key|authorization|bearer|credential)"
    r"\s*(?:[:=]|%3d)\s*\S+"
    r"|\b(?:t[0o]ken|s3cret|password|passwd|pwd|"
    r"api[_\- ]?key|authorization|bearer)\s+\S+"
    r"|\b(?:sk|pk)[-_][A-Za-z0-9_-]{6,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{10,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{6,}"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}")


def _redact_text(value, cap=512):
    if type(value) is not str:
        return ""
    return _SECRET_TEXT.sub("<redacted>", value[:cap])


def _secret_key_name(key) -> bool:
    if type(key) is not str:
        return True
    compact = "".join(
        ch for ch in _canon_word(key).translate(_LEET)
        if ch.isalnum())
    # Synonym vocabulary (journal11c): passphrase / hmac /
    # seed_phrase / otp / mnemonic / recovery / wallet /
    # jwt restored and re-journaled beside the old spellings.
    return compact in ("auth", "session", "private",
                       "cookie", "pin", "jwt", "hmac",
                       "otp", "totp") or any(
        word in compact for word in (
            "token", "secret", "password", "passwd", "pwd",
            "passphrase", "passcode", "apikey", "privatekey",
            "credential", "authorization", "bearer",
            "sessionkey", "sessionid", "accesskey",
            "authkey", "authcode", "accesscode",
            "backupcode", "recoverycode", "seedphrase",
            "signingkey", "walletkey", "masterkey",
            "mnemonic", "keystore", "cookie"))


def _clean_label_text(value, cap=256) -> str:
    """A stored label: single-line, format-free, secret
    shapes redacted (journal8c)."""
    if type(value) is not str:
        return ""
    text = _redact_text(value, cap)
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    return " ".join(text.split())[:cap]


def _clean_deep(value, depth=0):
    """Bounded deep copy with secret keys dropped and secret
    strings redacted at every depth (journal8c)."""
    if depth > 4:
        return None
    if type(value) is str:
        return _redact_text(value)
    if isinstance(value, dict):
        items = list(dict.items(value))
        if len(items) > 64:
            # Truncation hid dissent/secret keys past the
            # slice (judge10c).
            return None
        return {
            k: _clean_deep(v, depth + 1)
            for k, v in items
            if type(k) is str and not _secret_key_name(k)}
    if isinstance(value, (list, tuple)):
        stored = (list.__getitem__(value, slice(65))
                  if isinstance(value, list)
                  else list(tuple.__getitem__(
                      value, slice(65))))
        if len(stored) > 64:
            return None
        return [_clean_deep(item, depth + 1)
                for item in stored]
    if type(value) in (int, float, bool) or value is None:
        return value
    return None


def _clean_s1(value):
    """An S1 verdict as trusted shape, or None: decision in
    vocabulary, expected_r/confidence bounded exact numbers,
    reason redacted.  A forged/restored s1 with expected_r
    999 took pairs it never earned (journal7c)."""
    if not isinstance(value, dict):
        return None
    raw = dict(dict.items(value))
    decision = _canon_word(raw.get("decision"))
    if decision not in ("take", "abstain"):
        return None
    expected = raw.get("expected_r")
    if type(expected) in (int, float) \
            and math.isfinite(float(expected)) \
            and abs(float(expected)) <= 20.0:
        expected = float(expected)
    else:
        expected = None
    confidence = _prob_or_none(raw.get("confidence")) \
        if type(raw.get("confidence")) in (int, float) else None
    return {"decision": decision, "expected_r": expected,
            "confidence": confidence,
            "reason": _redact_text(raw.get("reason"))
            if type(raw.get("reason")) is str else None}


def _secret_scan(node) -> bool:
    """Iterative secret scan, no depth blind spot (judge9c:
    a secret nested at depth 7 restored and re-journaled);
    node-bounded, oversized counts as secret-bearing.  The
    shared seam vocabulary (journal11c) judges synonym /
    encoded keys and secret-dress text beside the local
    stricter bare-word keys."""
    if secret_bearing(node):
        return True
    stack, seen_nodes = [node], 0
    while stack:
        seen_nodes += 1
        if seen_nodes > 100000:
            return True
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in dict.items(cur):
                if _secret_key_name(k):
                    return True
                stack.append(v)
        elif isinstance(cur, (list, tuple)):
            stack.extend(
                list.__getitem__(cur, slice(10000))
                if isinstance(cur, list) else
                list(tuple.__getitem__(cur, slice(10000))))
        elif type(cur) is str and _SECRET_TEXT.search(cur):
            return True
    return False


@dataclass
class ScenarioBook:
    """The generalized keeper: many concurrent scenarios,
    each with its own clocks, related to each other, journaled
    end to end.  Methods return the journal records they
    produced; the runner appends them verbatim (the
    ThesisKeeper contract).  The book never originates a
    lifecycle transition and never reads a decision path — it
    mirrors, relates, scores and reports."""

    store: ScenarioBookStore | None = field(
        default=None, repr=False, compare=False)
    config: ScenarioBookConfig = field(
        default_factory=ScenarioBookConfig)
    scenarios: dict = field(default_factory=dict)
    closed: list = field(default_factory=list)
    relationships: dict = field(default_factory=dict)
    _seq: int = 0

    def __post_init__(self):
        if self.store is not None and self.store.exists():
            self.restore(self.store.load())

    # -- persistence -------------------------------------------

    def snapshot(self) -> dict:
        """The book's state, by reference — NO deepcopy.

        The book mutates on the pump/main thread only, and save()
        serializes the snapshot immediately, so a copy buys
        nothing and costs O(book) per mutation (2026-12-05: the
        deepcopy was 14s of a 35s warmup profile).  restore()
        keeps its deepcopy — it runs once at startup.
        """
        return {
            "kind": STATE_KIND,
            "version": STATE_VERSION,
            "seq": self._seq,
            "scenarios": self.scenarios,
            "closed": self.closed,
            "relationships": self.relationships,
        }

    @staticmethod
    def _validate_state(state: dict) -> None:
        def gap(msg: str) -> None:
            raise ScenarioBookStateError(
                f"book state invalid: {msg}")

        if not isinstance(state, dict):
            gap("state is not a mapping")
        state = dict(dict.items(state))
        # The envelope snapshot() always writes (judge10c:
        # restore() accepted a kindless / wrong-version
        # state load() would refuse).
        if state.get("kind") != STATE_KIND \
                or type(state.get("kind")) is not str:
            gap("state kind is not the book envelope")
        if type(state.get("version")) is not int \
                or state.get("version") != STATE_VERSION:
            gap("state version is not the book envelope")
        # Shapes the book never writes (judge9c): extra
        # top-level keys / a secret saved_ts restored and
        # re-journaled.
        if set(state) - {"kind", "version", "seq", "scenarios",
                         "closed", "relationships",
                         "saved_ts"}:
            gap("state carries unknown top-level keys")
        saved_ts = state.get("saved_ts")
        if saved_ts is not None and (
                type(saved_ts) not in (int, float)
                or not math.isfinite(float(saved_ts))
                or not 0 <= float(saved_ts) <= 4102444800):
            gap("'saved_ts' is corrupt")
        seq = state.get("seq")
        if type(seq) is not int or seq < 0:
            gap("'seq' is not a non-negative int")
        scenarios = state.get("scenarios")
        if not isinstance(scenarios, dict):
            gap("'scenarios' is not a mapping")
        scenarios = dict(dict.items(scenarios))
        for sid, sc in scenarios.items():
            if type(sid) is not str or not sid.strip() \
                    or len(sid) > 512 \
                    or not isinstance(sc, dict) \
                    or dict.get(sc, "scenario_id") != sid \
                    or type(dict.get(sc, "scenario_id")) is not str:
                gap(f"scenario {sid!r} is not a record keyed "
                    "by its own id")
            sc = dict(dict.items(sc))
            scenarios[sid] = sc
            for key in ("family", "direction", "state",
                        "clocks", "geometry", "version",
                        "history", "standing"):
                if key not in sc:
                    gap(f"scenario {sid!r} missing '{key}'")
            if type(sc.get("state")) is not str \
                    or sc.get("state") not in LIVE_STATES:
                gap(f"scenario {sid!r} state is not a live state")
            if type(sc.get("family")) is not str \
                    or not sc["family"].strip() \
                    or len(sc["family"]) > 128:
                gap(f"scenario {sid!r} family is corrupt")
            if sc.get("direction") not in (1, -1, 0) \
                    or isinstance(sc.get("direction"), bool):
                gap(f"scenario {sid!r} direction is corrupt")
            if not isinstance(sc.get("clocks"), dict) \
                    or not isinstance(sc.get("geometry"), dict) \
                    or not isinstance(sc.get("standing"), dict):
                gap(f"scenario {sid!r} clocks/geometry/"
                    "standing is corrupt")
            version = _exact_int(sc.get("version"))
            if version is None or version < 1:
                gap(f"scenario {sid!r} version is corrupt")
            if not isinstance(sc.get("history"), list) or any(
                    not isinstance(h, dict)
                    for h in list.__getitem__(
                        sc["history"], slice(100000))):
                gap(f"scenario {sid!r} history is corrupt")
            ticket = sc.get("ticket")
            if ticket is not None \
                    and _clean_ticket(ticket) is None:
                gap(f"scenario {sid!r} ticket is corrupt")
            # Forged standing/position/horizon restored as
            # fact (judge6c: entered with no ticket, p=5,
            # peak_p=99).
            standing = sc.get("standing") or {}
            for key in ("p", "peak_p"):
                if standing.get(key) is not None \
                        and _prob_or_none(standing.get(key)) \
                        is None:
                    gap(f"scenario {sid!r} standing {key} "
                        "is corrupt")
            if sc.get("state") in POSITION_STATES \
                    and _clean_ticket(ticket) is None:
                gap(f"scenario {sid!r} is a position with "
                    "no broker ticket")
            if sc.get("state") in POSITION_STATES and not (
                    isinstance(sc.get("management_context"),
                               dict)
                    and _clean_ticket(
                        dict.get(sc["management_context"],
                                 "ticket"))
                    == _clean_ticket(ticket)):
                # Entered without its frozen context is a
                # shape the book never writes (judge9c).
                gap(f"scenario {sid!r} is a position with "
                    "no frozen management context")
            if sc.get("horizon") is not None and (
                    not isinstance(sc.get("horizon"), str)
                    or not sc["horizon"].strip()
                    or len(sc["horizon"]) > 64):
                gap(f"scenario {sid!r} horizon is corrupt")
            if any(not (v in _KNOWN_CLOCKS or v is None)
                   for v in (sc.get("clocks") or {}).values()):
                gap(f"scenario {sid!r} clocks are corrupt")
            score = sc.get("score")
            if score is not None and (
                    isinstance(score, bool)
                    or not isinstance(score, (int, float))
                    or not math.isfinite(float(score))
                    or abs(float(score)) > 1000.0):
                gap(f"scenario {sid!r} score is corrupt")
            if type(sc.get("direction")) is not int:
                gap(f"scenario {sid!r} direction is corrupt")
            # Forged restore beyond judge6c: entered WITH a
            # ticket but insane geometry, peak below p,
            # junk standing state, respelled clock roles,
            # duplicate/both-sides evidence groups and a
            # self-parent all restored as fact (judge7c).
            if sc.get("direction") == 0 \
                    and sc.get("family") != THESIS_FAMILY:
                gap(f"scenario {sid!r} directionless "
                    "non-thesis scenario")
            if sc.get("direction") in (1, -1):
                # Insane geometry restores for no live
                # directional scenario (journal8c), not only
                # positions: the proposal gate would refuse
                # it, and judgment must never take it.  An
                # armed sleeve scenario may legitimately
                # carry no targets yet.
                geo = sc.get("geometry") or {}
                _geo_reason = scenario_geometry_reason(
                    entry=geo.get("entry"),
                    stop=geo.get("stop"),
                    targets=geo.get("targets"),
                    direction=sc.get("direction"))
                if _geo_reason is not None and not (
                        _geo_reason == "no target"
                        and sc.get("state") == "armed"):
                    gap(f"scenario {sid!r} geometry is insane")
            # Version/history/ts jointly possible (journal8c):
            # version 999 over a one-entry history, or a
            # created stamp after updated / in year 9999, is
            # forged state, never a book that ran.
            if version > 1 and not sc.get("history"):
                gap(f"scenario {sid!r} version/history "
                    "is impossible")
            _hist_versions = [
                _exact_int(dict.get(h, "version"))
                for h in sc.get("history") or []]
            if any(v is None or v < 1 or v > version
                   for v in _hist_versions) \
                    or _hist_versions != sorted(
                        _hist_versions) \
                    or (_hist_versions
                        and _hist_versions[-1] != version
                        and sc.get("family")
                        != THESIS_FAMILY):
                gap(f"scenario {sid!r} version/history "
                    "is impossible")
            if version > 1 and sc.get("family") \
                    != THESIS_FAMILY and set(_hist_versions) \
                    != set(range(1, version + 1)):
                # Bumps advance by one and append: version
                # 999 over a [999] / [1, 999] history is a
                # chain the book never wrote (judge10c).
                # Thesis mirrors jump with keeper revisions.
                gap(f"scenario {sid!r} version/history "
                    "is impossible")
            # Close / position-only facts on a live scenario
            # are shapes the book never writes (judge10c).
            if sc.get("close_reason") is not None \
                    or sc.get("closed_ts") is not None:
                gap(f"scenario {sid!r} is live with close facts")
            if sc.get("state") not in POSITION_STATES and (
                    sc.get("management_context") is not None
                    or sc.get("thesis_invalidated")
                    is not None):
                gap(f"scenario {sid!r} carries position-only "
                    "facts before entry")
            _geo_keys = set(sc.get("geometry") or {})
            if _geo_keys - {"entry", "stop", "targets",
                            "zone_id"}:
                gap(f"scenario {sid!r} geometry carries "
                    "fields the book never writes")
            _zone = (sc.get("geometry") or {}).get("zone_id")
            if _zone is not None and (
                    type(_zone) is not str or len(_zone) > 256):
                gap(f"scenario {sid!r} zone_id is corrupt")
            for _label in ("route", "authority",
                           "setup_stage", "thesis_id",
                           "alert_id"):
                _value = sc.get(_label)
                if _value is not None and (
                        type(_value) is not str
                        or len(_value) > 512):
                    gap(f"scenario {sid!r} {_label} is corrupt")
            if sc.get("management") is not None and not \
                    isinstance(sc.get("management"), dict):
                gap(f"scenario {sid!r} management is corrupt")
            if sc.get("validity") is not None and not \
                    isinstance(sc.get("validity"), dict):
                gap(f"scenario {sid!r} validity is corrupt")
            _inv = sc.get("invalidation")
            if isinstance(_inv, dict) \
                    and _inv.get("price") is not None \
                    and (sc.get("geometry") or {}).get(
                        "stop") is not None \
                    and _inv.get("price") != (
                        sc.get("geometry") or {}).get("stop"):
                gap(f"scenario {sid!r} invalidation price "
                    "disagrees with its stop")
            def _stamp_ok(value):
                if value is None:
                    return True
                if type(value) in (int, float):
                    # Bar-index / epoch caller stamps are
                    # opaque instants the book has always
                    # carried.
                    return math.isfinite(float(value)) \
                        and abs(float(value)) <= 10 ** 15
                if type(value) is not str:
                    return False
                text = value.strip()
                # Caller bar stamps ("T0") are opaque labels
                # the book has always carried; ISO-shaped
                # stamps must be real, bounded instants.
                if len(text) >= 10 and text[:4].isdigit() \
                        and text[4:5] == "-":
                    from datetime import datetime
                    try:
                        parsed = datetime.fromisoformat(
                            text.replace("Z", "+00:00"))
                    except ValueError:
                        return False
                    return 2000 <= parsed.year <= 2100
                return len(text) <= 128

            if not _stamp_ok(sc.get("created_ts")) \
                    or not _stamp_ok(sc.get("updated_ts")):
                gap(f"scenario {sid!r} timestamps are corrupt")
            _created = sc.get("created_ts")
            _updated = sc.get("updated_ts")
            if type(_created) is str and type(_updated) is str \
                    and len(_created) >= 10 \
                    and len(_updated) >= 10 \
                    and _created[:4].isdigit() \
                    and _updated[:4].isdigit() \
                    and _created > _updated:
                gap(f"scenario {sid!r} created after updated")
            # Secret-bearing state never restores (journal8c):
            # it would re-journal on every summary/save.
            if _secret_scan(sc):
                gap(f"scenario {sid!r} carries secret "
                    "material")
            _p = _prob_or_none(standing.get("p"))
            _peak = _prob_or_none(standing.get("peak_p"))
            if _p is not None and _peak is None:
                gap(f"scenario {sid!r} standing p with no peak")
            if _p is not None and _peak is not None \
                    and _peak < _p:
                gap(f"scenario {sid!r} standing peak < p")
            if standing.get("state") not in (
                    None, "intact", "weakened"):
                gap(f"scenario {sid!r} standing state "
                    "is corrupt")
            if any(k not in ("context_tf", "formation_tf",
                             "refinement_tf", "trigger_tf",
                             "entry_tf", "management_tf",
                             "invalidation_tf")
                   for k in (sc.get("clocks") or {})):
                gap(f"scenario {sid!r} clock roles "
                    "are corrupt")
            if sc.get("parent_scenario_id") == sid:
                gap(f"scenario {sid!r} parents itself")
            def _group_keys(raw, _sid=sid):
                if raw is None:
                    return set()
                if not isinstance(raw, list) \
                        or len(raw) > 64 or any(
                        type(g) is not str for g in raw):
                    gap(f"scenario {_sid!r} evidence groups "
                        "are corrupt")
                keys = [_identity_key(g) for g in raw]
                if len(set(keys)) != len(keys):
                    gap(f"scenario {_sid!r} evidence groups "
                        "carry duplicate identities")
                return set(keys)

            _for = _group_keys(sc.get("evidence_groups"))
            _against = _group_keys(
                sc.get("counter_evidence_groups"))
            if _for & _against:
                gap(f"scenario {sid!r} evidence group "
                    "funds both sides")
        tickets = [_clean_ticket(sc.get("ticket"))
                   for sc in scenarios.values()
                   if sc.get("ticket") is not None]
        if len(set(tickets)) != len(tickets):
            gap("two live scenarios carry the same ticket")
        # Respelled twins ("s1" / "s1\u200b") are one scenario
        # competing with itself (journal7c); a forged s1
        # verdict or a duplicated alert identity restored as
        # fact mints takes/positions the book never mirrored.
        canon_ids = [_canon_id(sid) for sid in scenarios]
        if len(set(canon_ids)) != len(canon_ids):
            gap("'scenarios' carries respelled duplicate ids")
        alert_ids = [
            _canon_id(sc.get("alert_id"))
            if type(sc.get("alert_id")) is str
            else str(sc.get("alert_id"))
            for sc in scenarios.values()
            if sc.get("alert_id") is not None]
        if len(set(alert_ids)) != len(alert_ids):
            gap("two live scenarios carry the same alert_id")
        for sid, sc in scenarios.items():
            raw_s1 = sc.get("s1")
            if raw_s1 is not None:
                cleaned = _clean_s1(raw_s1)
                raw_map = dict(dict.items(raw_s1)) \
                    if isinstance(raw_s1, dict) else {}
                if cleaned is None or (
                        raw_map.get("expected_r") is not None
                        and cleaned["expected_r"] is None) or (
                        raw_map.get("confidence") is not None
                        and cleaned["confidence"] is None):
                    gap(f"scenario {sid!r} s1 verdict "
                        "is corrupt")
            context = sc.get("management_context")
            if isinstance(context, dict) \
                    and context.get("ticket") is not None \
                    and _clean_ticket(context.get("ticket")) \
                    != _clean_ticket(sc.get("ticket")):
                gap(f"scenario {sid!r} management context "
                    "ticket does not match its ticket")
        closed = state.get("closed")
        if not isinstance(closed, list):
            gap("'closed' is not a list of scenario records")
        closed = list.__getitem__(closed, slice(100001))
        if len(closed) > 100000 or any(
                not isinstance(c, dict)
                or type(dict.get(c, "scenario_id")) is not str
                or not dict.get(c, "scenario_id").strip()
                for c in closed):
            gap("'closed' is not a list of scenario records")
        closed = [dict(dict.items(c)) for c in closed]
        closed_ids = [c["scenario_id"] for c in closed]
        if len(set(closed_ids)) != len(closed_ids):
            gap("'closed' carries duplicate scenario ids")
        if set(closed_ids) & set(scenarios):
            gap("a scenario is both live and closed")
        canon_closed = [_canon_id(cid) for cid in closed_ids]
        if len(set(canon_closed)) != len(canon_closed) \
                or set(canon_closed) & set(canon_ids):
            gap("'closed' carries respelled duplicate ids")
        _live_tickets = {
            _clean_ticket(sc.get("ticket"))
            for sc in scenarios.values()
            if sc.get("ticket") is not None}
        _closed_tickets = []
        for record in closed:
            # Exact state/reason words: respelled "Closed"
            # is a shape the book never writes (judge10c).
            if record.get("state") is not None \
                    and record.get("state") != "closed":
                gap("a closed scenario is not in closed state")
            reason = record.get("close_reason")
            if reason is not None and reason not in (
                    "invalidated", "expired", "filled",
                    "superseded", "rejected", "merged"):
                gap("a closed scenario close_reason is corrupt")
            # Fields a closed record carries must be the
            # book's own shapes (judge10c: a closed record
            # claiming an S1 take at 999R / insane geometry
            # restored as history).
            if record.get("direction") is not None and (
                    type(record.get("direction")) is not int
                    or record.get("direction")
                    not in (1, -1, 0)):
                gap("a closed scenario direction is corrupt")
            if record.get("direction") in (1, -1) \
                    and isinstance(record.get("geometry"),
                                   dict):
                _geo = record["geometry"]
                _reason = scenario_geometry_reason(
                    entry=_geo.get("entry"),
                    stop=_geo.get("stop"),
                    targets=_geo.get("targets"),
                    direction=record["direction"])
                if _reason is not None \
                        and _reason != "no target":
                    gap("a closed scenario geometry is insane")
            if record.get("s1") is not None:
                _cleaned_s1 = _clean_s1(record["s1"])
                _raw_s1 = dict(dict.items(record["s1"])) \
                    if isinstance(record["s1"], dict) else {}
                if _cleaned_s1 is None or (
                        _raw_s1.get("expected_r") is not None
                        and _cleaned_s1["expected_r"] is None):
                    gap("a closed scenario s1 is corrupt")
            _closed_score = record.get("score")
            if _closed_score is not None and (
                    isinstance(_closed_score, bool)
                    or not isinstance(_closed_score,
                                      (int, float))
                    or not math.isfinite(float(_closed_score))
                    or abs(float(_closed_score)) > 1000.0):
                gap("a closed scenario score is corrupt")
            _closed_version = record.get("version")
            if _closed_version is not None:
                _cv = _exact_int(_closed_version)
                _chist = record.get("history")
                _chist_versions = [
                    _exact_int(dict.get(h, "version"))
                    for h in _chist] if isinstance(
                        _chist, list) else []
                if _cv is None or _cv < 1 or (
                        _cv > 1 and record.get("family")
                        != THESIS_FAMILY and _chist_versions
                        and set(_chist_versions)
                        != set(range(1, _cv + 1))):
                    gap("a closed scenario version/history "
                        "is impossible")
            # Closed records re-journal on summary/save: a
            # secret-bearing / ticket-aliasing closed record
            # is forged state (judge9c).
            if _secret_scan(record):
                gap("a closed scenario carries secret material")
            if record.get("ticket") is not None:
                _ct = _clean_ticket(record.get("ticket"))
                if _ct is None or _ct in _live_tickets \
                        or _ct in _closed_tickets:
                    gap("a closed scenario ticket aliases "
                        "another scenario")
                _closed_tickets.append(_ct)
        if seq < len(scenarios) + min(len(closed),
                                      CLOSED_CAP):
            # Every live/closed scenario was a proposal that
            # advanced seq (journal8c): seq 0 beside a live
            # scenario is forged bookkeeping.
            gap("'seq' is below the scenario count")
        relationships = state.get("relationships")
        if not isinstance(relationships, dict):
            gap("'relationships' is not a mapping of records")
        relationships = {
            k: dict(dict.items(v)) if isinstance(v, dict) else v
            for k, v in dict.items(relationships)}
        if len(relationships) > 100000 or any(
                not isinstance(v, dict)
                or type(v.get("a")) is not str
                or type(v.get("b")) is not str
                or v.get("a") not in scenarios
                or v.get("b") not in scenarios
                or v.get("a") == v.get("b")
                or v.get("kind") not in (
                    "parent_child", "competing",
                    "conflicting", "nested", "aligned",
                    "independent")
                or _secret_scan(v)
                for v in relationships.values()):
            gap("'relationships' is not a mapping of records")
        # A forged kind restored as fact (two longs marked
        # "competing"), a reversed duplicate pair overwrote
        # its twin on rekey, and a parent cycle a<->b
        # restored whole (judge8c).  Kind is recomputed from
        # the scenarios themselves; one unordered pair once;
        # parent chains must terminate.
        _seen_pairs = set()
        for v in relationships.values():
            _pair = frozenset((v.get("a"), v.get("b")))
            if _pair in _seen_pairs:
                gap("'relationships' carries a duplicate pair")
            _seen_pairs.add(_pair)
            _kind, _ev = pair_relationship(
                scenarios[v.get("a")], scenarios[v.get("b")])
            if v.get("kind") != _kind:
                # Forged or merely stale (geometry moved
                # since the last refresh): the claimed kind
                # is dropped, never restored as fact — and
                # the book itself survives either way.
                v["kind"] = _kind
        for sid, sc in scenarios.items():
            _seen_chain = {sid}
            _parent = sc.get("parent_scenario_id")
            if _parent is not None and (
                    type(_parent) is not str
                    or (_parent not in scenarios
                        and _parent not in closed_ids)):
                gap(f"scenario {sid!r} parent exists nowhere")
            while _parent is not None:
                if _parent in _seen_chain:
                    gap(f"scenario {sid!r} parent chain "
                        "cycles")
                _seen_chain.add(_parent)
                _parent_sc = scenarios.get(_parent)
                if _parent_sc is None:
                    break
                _parent = _parent_sc.get("parent_scenario_id")
        if len(scenarios) > 10000:
            gap("'scenarios' is oversized")
    def restore(self, state: dict) -> dict:
        """Rebuild the book from a validated snapshot.  A
        closed scenario restores as HISTORY — it never comes
        back live — and live scenarios restore with their
        versions, standing and frozen management contexts
        intact."""
        self._validate_state(state)
        self._seq = int(state["seq"])
        self.scenarios = copy.deepcopy(state["scenarios"])
        self.closed = copy.deepcopy(state["closed"])
        # A book file written before the cap (or by a run that
        # closed a storm) restores pruned to the cap — the file
        # is re-saved on the next persist.
        if len(self.closed) > CLOSED_CAP:
            self.closed = self.closed[-CLOSED_CAP:]
        # Rekey to the collision-free pair key: persisted
        # "a|b" keys collided for ids containing "|" (journal7c).
        self.relationships = {}
        for rel in copy.deepcopy(
                state["relationships"]).values():
            if isinstance(rel, dict) and rel.get("a") \
                    and rel.get("b"):
                # Only the fields the book writes; extras
                # (evidence/ticket forgeries) never restore.
                self.relationships[self._pair_key(
                    rel["a"], rel["b"])] = {
                    "a": rel["a"], "b": rel["b"],
                    "kind": pair_relationship(
                        self.scenarios[rel["a"]],
                        self.scenarios[rel["b"]])[0]}
        return {
            "seq": self._seq,
            "live": len(self.scenarios),
            "closed_total": len(self.closed),
            "live_ids": sorted(self.scenarios),
            "state_saved_ts": state.get("saved_ts")
            if type(state.get("saved_ts")) in (int, float)
            else None,
        }

    def _persist(self) -> None:
        if self.store is not None:
            self.store.save(self.snapshot())

    # -- lookups -------------------------------------------------

    def get(self, scenario_id: str) -> dict | None:
        sc = self.scenarios.get(scenario_id)
        return copy.deepcopy(sc) if sc is not None else None

    def live(self) -> list[dict]:
        return [copy.deepcopy(self.scenarios[sid])
                for sid in sorted(self.scenarios)]

    def scenario_for_ticket(self, ticket) -> dict | None:
        """Pass 6: the live POSITION scenario carrying a broker
        ticket (a copy, read-only) — the manager's lookup when
        it enacts what the book knows about a position (the
        frozen management context, a thesis-invalidation mark).
        None when no live position scenario carries it."""
        wanted = _clean_ticket(ticket)
        if wanted is None:
            return None
        for sid in sorted(self.scenarios):
            scenario = self.scenarios[sid]
            if scenario["state"] not in POSITION_STATES:
                continue
            if _clean_ticket(scenario.get("ticket")) == wanted:
                return copy.deepcopy(scenario)
        return None

    # -- internals ------------------------------------------------

    def _bump(self, scenario: dict, ts, kind: str,
              detail: str = "", **extra) -> None:
        """One material change: a new version + a history entry
        (prior versions' facts are never overwritten — the
        history IS the version chain)."""
        scenario["version"] = (
            _exact_int(scenario.get("version")) or 1) + 1
        scenario["updated_ts"] = ts
        entry = {"version": scenario["version"], "ts": ts,
                 "kind": kind,
                 "detail": _redact_text(detail)
                 if type(detail) is str else ""}
        for _k, _v in extra.items():
            entry[_k] = _redact_text(_v, 128) \
                if type(_v) is str else _v
        scenario["history"].append(entry)

    def _transition_record(self, scenario: dict, *, ts,
                           from_state: str, stage: str,
                           detail: str,
                           situation_id) -> dict:
        return {
            "type": "scenario_transition",
            "ts": ts,
            "scenario_id": scenario["scenario_id"],
            "family": scenario.get("family"),
            "from_state": from_state,
            "to_state": scenario["state"],
            "close_reason": scenario.get("close_reason"),
            "stage": _clean_label_text(stage, 64)
            if type(stage) is str else "",
            "detail": _redact_text(detail)
            if type(detail) is str else "",
            "version": scenario["version"],
            "situation_id": _redact_text(situation_id, 128)
            if type(situation_id) is str else situation_id
            if type(situation_id) in (int, float)
            and not isinstance(situation_id, bool) else None,
        }

    def _close(self, scenario: dict, *, ts, close_reason: str,
               stage: str, detail: str,
               situation_id) -> dict:
        from_state = scenario["state"]
        scenario["state"] = "closed"
        scenario["close_reason"] = close_reason
        scenario["closed_ts"] = ts
        self._bump(scenario, ts, "closed",
                   detail or close_reason, stage=stage)
        self.closed.append(scenario)
        # Append-only was the leak: every closed scenario made
        # every future persist slower forever.  Keep the most
        # recent CLOSED_CAP; the journal is the full audit.
        if len(self.closed) > CLOSED_CAP:
            del self.closed[:-CLOSED_CAP]
        del self.scenarios[scenario["scenario_id"]]
        return self._transition_record(
            scenario, ts=ts, from_state=from_state, stage=stage,
            detail=detail, situation_id=situation_id)

    # -- proposals (the deterministic bridge) ---------------------

    def _clocks_for_setup(self, setup: TrackedSetup) -> dict:
        spec = spec_for(setup.playbook)
        management = setup.management \
            if isinstance(setup.management, dict) else {}
        mgmt_tf = management.get(
            "management_context_timeframe") or None
        if mgmt_tf not in _KNOWN_CLOCKS:
            mgmt_tf = None
        clocks = {
            "formation_tf": (spec.native_tf if spec is not None
                             else mgmt_tf or setup.trigger_tf),
            "refinement_tf": (spec.refinement_tf
                              if spec is not None else None),
            "trigger_tf": setup.trigger_tf,
            "entry_tf": setup.trigger_tf,
            "management_tf": mgmt_tf or setup.trigger_tf,
        }
        if spec is not None and spec.clocks:
            clocks.update(dict(spec.clocks))
        # Pass 7a: a setup whose SIGNAL declares its own
        # scenario clocks (the volatility-expansion family:
        # the formation clock varies per instance, so the
        # detector states the instance's clocks on its
        # context) — the instance's declaration wins over
        # the route defaults.  No other family's signals
        # carry the key; their clocks are untouched.
        live_context = setup.live_context \
            if isinstance(setup.live_context, dict) else {}
        declared = live_context.get("scenario_clocks")
        if isinstance(declared, dict):
            # A declared clock is a known timeframe or it does
            # not override: junk would route the scenario onto
            # a clock nothing dispatches on.
            clocks.update({k: v for k, v in declared.items()
                           if k in clocks
                           and (v in _KNOWN_CLOCKS
                                or (k == "refinement_tf"
                                    and v is None))})
        return clocks

    def propose_from_setup(self, setup: TrackedSetup, *, ts,
                           situation_id=None,
                           authority: str = "live",
                           evidence_groups=None, s1=None
                           ) -> list[dict]:
        """A tracked setup becomes a book scenario (identity =
        the setup's instance key — the same setup is the same
        scenario across rescans and restarts; re-proposal of a
        live scenario is a refresh, never a duplicate)."""
        existing = self.scenarios.get(setup.setup_id) \
            if type(setup.setup_id) is str else None
        if existing is not None:
            return self._refresh_from_setup(
                existing, setup, ts=ts,
                situation_id=situation_id)
        if type(setup.setup_id) is str and any(
                _canon_id(sid) == _canon_id(setup.setup_id)
                for sid in list(self.scenarios)
                + [c.get("scenario_id") for c in self.closed]):
            return []  # respelled twin of a known scenario
        if any(c.get("scenario_id") == setup.setup_id
               for c in self.closed):
            # A terminal life stays as the audit of the first
            # life (the lifecycle store's own rule).
            return []
        spec = spec_for(setup.playbook)
        if type(setup.setup_id) is not str \
                or not setup.setup_id.strip() \
                or len(setup.setup_id) > 512 \
                or _exact_int(setup.direction) not in (1, -1):
            raise ValueError("setup identity/direction corrupt")
        # Exact numbers only: a string/Decimal/bool score or
        # entry price coerced into geometry the gate then
        # blessed (journal7c).
        _score = float(setup.score) \
            if type(setup.score) in (int, float) else math.nan
        # Mutated-after-construction junk crashed the bridge
        # (validity_bars="x" int(), string targets) or stored
        # a score the restore validator rejects (1e308), and
        # respelled evidence groups duplicated (judge8c).
        try:
            _targets = targets_as_prices(setup.targets)
        except (TypeError, ValueError):
            _targets = None
        _validity_bars = _exact_int(setup.validity_bars)
        if not math.isfinite(_score) or abs(_score) > 1000.0 \
                or _targets is None \
                or _validity_bars is None \
                or not 0 <= _validity_bars <= 10 ** 6 \
                or type(setup.entry_ref) not in (int, float) \
                or type(setup.invalidation) not in (int, float):
            return [{
                "type": "scenario_refused", "ts": ts,
                "scenario_id": _redact_text(setup.setup_id, 512)
                if type(setup.setup_id) is str else None,
                "family": _clean_label_text(setup.playbook, 128)
                if type(setup.playbook) is str else None,
                "route": _clean_label_text(setup.route, 128)
                if type(setup.route) is str else None,
                "reason": "score is not a finite number",
                "geometry": {},
                "note": "corrupt setup refused — never "
                        "proposed, never orderable"}]
        self._seq += 1
        # Pass 7b: a setup whose SIGNAL declares its own
        # horizon (the trend / momentum family: the horizon
        # follows the instance's formation clock — swing on
        # D1, intraday on H4) — the instance's declaration
        # wins over the registry default, the same rule the
        # scenario_clocks read below applies.  No other
        # family's setups carry the key; their horizons are
        # untouched.
        _declared_horizon = (
            setup.live_context.get("management_horizon")
            if isinstance(setup.live_context, dict) else None)
        scenario = {
            "scenario_id": setup.setup_id,
            "family": _clean_label_text(setup.playbook, 128)
            if type(setup.playbook) is str else "unknown",
            "route": _clean_label_text(setup.route, 128)
            if type(setup.route) is str else None,
            "authority": _clean_label_text(authority, 64)
            if type(authority) is str else "live",
            "direction": int(setup.direction),
            "horizon": (
                str(_declared_horizon)
                if _declared_horizon in MANAGEMENT_HORIZONS
                else (spec.management_horizon
                      if spec is not None else "intraday")),
            "clocks": self._clocks_for_setup(setup),
            "state": "proposed",
            "close_reason": None,
            "geometry": {
                "entry": float(setup.entry_ref),
                "stop": float(setup.invalidation),
                "targets": _targets,
                "zone_id": None},
            "invalidation": {
                "price": float(setup.invalidation),
                "terms": [f"close beyond invalidation "
                          f"{float(setup.invalidation):.2f} "
                          f"(setup lifecycle upkeep)"]},
            "validity": {
                "formed_bar_ts": _redact_text(
                    setup.formation_ts, 128)
                if type(setup.formation_ts) is str
                else setup.formation_ts
                if type(setup.formation_ts) in (int, float)
                else None,
                "touch_ts": _redact_text(setup.touch_ts, 128)
                if type(setup.touch_ts) is str
                else setup.touch_ts
                if type(setup.touch_ts) in (int, float)
                else None,
                "expires_ts": _redact_text(setup.expiry_ts, 128)
                if type(setup.expiry_ts) is str
                else setup.expiry_ts
                if type(setup.expiry_ts) in (int, float)
                else None,
                "validity_bars": _validity_bars},
            "formed_situation_id": _redact_text(
                situation_id, 128)
            if type(situation_id) is str else situation_id
            if type(situation_id) in (int, float)
            and not isinstance(situation_id, bool) else None,
            "parent_scenario_id": None,
            "thesis_id": _redact_text(setup.thesis_id, 512)
            if type(setup.thesis_id) is str else None,
            "thesis_version": _exact_int(setup.thesis_version),
            "evidence_groups": (
                [] if isinstance(evidence_groups,
                                 (list, tuple))
                and len(list(
                    list.__getitem__(
                        evidence_groups, slice(65))
                    if isinstance(evidence_groups, list)
                    else list(tuple.__getitem__(
                        evidence_groups, slice(65))))) > 64
                else list({ _identity_key(g): _redact_text(
                           g.strip(), 256)
                       for g in (
                           list.__getitem__(
                               evidence_groups, slice(64))
                           if isinstance(evidence_groups, list)
                           else list(tuple.__getitem__(
                               evidence_groups, slice(64))))
                       if type(g) is str and g.strip()
                       and _identity_key(g)
                       and not _secret_scan(g)}.values())[:64]
                if isinstance(evidence_groups, (list, tuple))
                else []),
            "counter_evidence_groups": [],
            "management": _clean_deep(setup.management or {})
            or {},
            "management_context": None,
            "thesis_invalidated": None,
            "ticket": _clean_ticket(setup.ticket),
            "alert_id": _redact_text(setup.alert_id, 512)
            if type(setup.alert_id) is str else None,
            "setup_stage": _clean_label_text(setup.stage, 64)
            if type(setup.stage) is str else None,
            "score": _score,
            "standing": {"p": None, "peak_p": None,
                         "state": "intact"},
            "s1": _clean_s1(s1) if s1 is not None else None,
            "version": 1,
            "history": [{"version": 1, "ts": ts,
                         "kind": "proposed",
                         "detail": "scenario proposed from "
                                   "tracked setup"}],
            "relationships": [],
            "created_ts": ts,
            "updated_ts": ts,
        }
        _reason = scenario_geometry_reason(
            entry=scenario["geometry"]["entry"],
            stop=scenario["geometry"]["stop"],
            targets=scenario["geometry"]["targets"],
            direction=scenario["direction"])
        if _reason is not None:
            # The promotion gate's per-scenario check: an
            # insane geometry is refused with a journaled
            # reason — it never reaches the book and can never
            # reach an order.
            return [{
                "type": "scenario_refused",
                "ts": ts,
                "scenario_id": _redact_text(setup.setup_id, 512),
                "family": _clean_label_text(setup.playbook, 128)
                if type(setup.playbook) is str else None,
                "route": _clean_label_text(setup.route, 128)
                if type(setup.route) is str else None,
                "reason": _reason,
                "geometry": dict(scenario["geometry"]),
                "note": ("insane geometry refused — never "
                         "proposed, never orderable")}]
        self.scenarios[setup.setup_id] = scenario
        self._resolve_parent(scenario)
        records = [self._transition_record(
            scenario, ts=ts, from_state=None,
            stage=STAGE_DETECTED,
            detail="scenario proposed from tracked setup",
            situation_id=situation_id)]
        self._persist()
        return records

    def _resolve_parent(self, scenario: dict) -> None:
        """Parent identity: a scenario born under the live S2
        thesis (its setup carries the WS3 thesis link) parents
        to the thesis's book scenario when the book holds it."""
        thesis_id = scenario.get("thesis_id")
        if thesis_id and thesis_id in self.scenarios:
            scenario["parent_scenario_id"] = thesis_id
        elif scenario.get("parent_scenario_id") \
                and scenario["parent_scenario_id"] \
                not in self.scenarios \
                and not any(
                    c.get("scenario_id")
                    == scenario["parent_scenario_id"]
                    for c in self.closed):
            scenario["parent_scenario_id"] = None

    def _refresh_from_setup(self, scenario: dict,
                            setup: TrackedSetup, *, ts,
                            situation_id=None) -> list[dict]:
        changed = False
        _thesis_id = _redact_text(setup.thesis_id, 512) \
            if type(setup.thesis_id) is str else None
        if scenario.get("thesis_id") != _thesis_id:
            scenario["thesis_id"] = _thesis_id
            scenario["thesis_version"] = _exact_int(
                setup.thesis_version)
            self._resolve_parent(scenario)
            changed = True
        clean_ticket = _clean_ticket(setup.ticket)
        if clean_ticket is not None \
                and scenario.get("ticket") != clean_ticket \
                and _clean_ticket(scenario.get("ticket")) is None:
            # An entered scenario's ticket is its broker
            # identity (frozen in the management context): a
            # refresh swapping it re-pointed reconciliation
            # at a different trade — note_position already
            # refused the swap (judge8c).
            scenario["ticket"] = clean_ticket
            changed = True
        _alert = _redact_text(setup.alert_id, 512) \
            if type(setup.alert_id) is str else None
        if _alert is not None \
                and scenario.get("state") not in POSITION_STATES \
                and scenario.get("alert_id") != _alert:
            # Entered alert identity is frozen with the
            # management context (judge9c swap).
            scenario["alert_id"] = _alert
            changed = True
        if changed:
            self._bump(scenario, ts, "refreshed",
                       "setup facts refreshed (thesis link / "
                       "ticket)")
            self._persist()
        return []

    def sync_setup(self, setup: TrackedSetup, *, ts,
                   stage: str | None = None, detail: str = "",
                   situation_id=None) -> list[dict]:
        """Mirror one lifecycle transition (or fact refresh)
        into the book.  The lifecycle store owns the transition;
        the book follows it — a stage the store refused (unknown
        / already terminal) never moves the book either, because
        the runner calls this only with the store's accepted
        event."""
        scenario = self.scenarios.get(setup.setup_id) \
            if type(setup.setup_id) is str else None
        if scenario is None:
            return self.propose_from_setup(
                setup, ts=ts, situation_id=situation_id)
        stage = stage if type(stage) is str else setup.stage
        if stage not in STAGE_TO_STATE \
                and stage not in TERMINAL_STAGES \
                and stage not in (STAGE_EVALUATED,
                                  STAGE_SUBMITTED,
                                  STAGE_TRIGGER_FIRED):
            return []
        records = self._refresh_from_setup(
            scenario, setup, ts=ts, situation_id=situation_id)
        scenario["setup_stage"] = stage
        if stage in TERMINAL_STAGES:
            reason = STAGE_TO_CLOSE_REASON.get(stage)
            if reason is not None:
                records.append(self._close(
                    scenario, ts=ts, close_reason=reason,
                    stage=stage, detail=detail,
                    situation_id=situation_id))
                self._persist()
                return records
        target = STAGE_TO_STATE.get(stage)
        _order = {name: i for i, name in enumerate(
            SCENARIO_STATES)}
        if target is not None and _order.get(target, -1) \
                < _order.get(scenario["state"], 99):
            # Forward only (sync_scenario's rule): an
            # entered/managing position regressed to armed
            # on a stale stage replay (judge7c).
            return records
        if target is not None and target != scenario["state"]:
            from_state = scenario["state"]
            scenario["state"] = target
            if target == "entered":
                self._freeze_management_context(scenario, ts)
            self._bump(scenario, ts, "transition", detail,
                       stage=stage)
            records.append(self._transition_record(
                scenario, ts=ts, from_state=from_state,
                stage=stage, detail=detail,
                situation_id=situation_id))
            self._persist()
        elif stage not in STAGE_TO_STATE:
            # Journal-only disposition (evaluated / submitted /
            # trigger observed): history carries it, state
            # stands.
            scenario["history"].append(
                {"version": scenario["version"], "ts": ts,
                 "kind": "stage",
                 "stage": _clean_label_text(stage, 64),
                 "detail": _redact_text(detail)
                 if type(detail) is str else ""})
            scenario["updated_ts"] = ts
            self._persist()
        return records

    def _freeze_management_context(self, scenario: dict,
                                   ts) -> None:
        """At entry the scenario's management context becomes
        ITS OWN: a frozen copy of the declared management block
        plus the fill facts.  From here on nothing outside this
        scenario — a thesis flip, a rival scenario, a book
        cycle — may rewrite it (SPEC §4.1 / A2 capability 7);
        only the scenario's own state advances."""
        if scenario.get("management_context") is not None:
            return
        scenario["management_context"] = {
            **copy.deepcopy(scenario.get("management") or {}),
            "ticket": scenario.get("ticket"),
            "alert_id": scenario.get("alert_id"),
            "entry": (scenario.get("geometry") or {})
            .get("entry"),
            "frozen_ts": ts,
            "frozen_from_scenario_version":
                scenario.get("version"),
        }

    # -- proposals from non-lifecycle candidates (Pass 3) --------
    # The book's population completes: the synchronous native
    # routes (qm_m5 / qm_d1) and the Hot Scalp sleeve never
    # pass through the setup lifecycle store, so their
    # candidates arrive here directly, keyed by the identity
    # their own funnel records carry (the candidate_lifecycle
    # instance key; the sleeve's stable setup id).  Same
    # discipline as the lifecycle bridge: the book MIRRORS the
    # candidate and its disposition — it originates neither.

    def propose_scenario(self, scenario_id: str, *, ts,
                         family: str, route: str | None,
                         direction: int, horizon: str,
                         clocks: dict, geometry: dict,
                         invalidation_terms,
                         validity: dict | None = None,
                         situation_id=None,
                         authority: str = "live",
                         management: dict | None = None,
                         score: float = 0.0,
                         initial_state: str = "proposed",
                         stage: str = "candidate_emitted",
                         detail: str = "scenario proposed "
                                       "from candidate",
                         extras: dict | None = None
                         ) -> list[dict]:
        """A non-lifecycle candidate becomes a book scenario
        (identity = the candidate's own stable key — the same
        candidate is the same scenario across re-evaluations
        and restarts; re-proposal of a live scenario is a
        refresh, never a duplicate, and of a closed one a
        no-op: a terminal life stays as the audit of the
        first life)."""
        if type(scenario_id) is not str \
                or not scenario_id.strip() \
                or len(scenario_id) > 512:
            raise ValueError("scenario_id is not an identity")
        if type(initial_state) is not str \
                or initial_state not in LIVE_STATES:
            raise ValueError(
                f"initial_state is not a live state: "
                f"{initial_state!r}")
        if not isinstance(geometry, dict):
            raise TypeError("geometry is not a mapping")
        # Identity vocabulary is exact (judge6c): direction
        # True stored as long, family=123 / horizon=["x"] /
        # clocks ZZZ / terms="close beyond" (iterated into
        # per-character terms) all reached the book.
        if type(direction) is not int \
                or direction not in (1, -1):
            raise ValueError("direction is not exactly +/-1")
        if type(family) is not str \
                or not family.strip() or len(family) > 128:
            raise ValueError("family is not a bounded name")
        if route is not None and (type(route) is not str
                                  or len(route) > 128):
            raise ValueError("route is not a bounded name")
        if type(horizon) is not str \
                or not horizon.strip() or len(horizon) > 64:
            raise ValueError("horizon is not a bounded name")
        if type(authority) is not str \
                or not authority.strip() \
                or len(authority) > 64:
            raise ValueError("authority is not a bounded name")
        if not isinstance(clocks, dict) or any(
                type(k) is not str
                or k not in ("context_tf", "formation_tf",
                          "refinement_tf", "trigger_tf",
                          "entry_tf", "management_tf",
                          "invalidation_tf")
                or not ((type(v) is str and v in _KNOWN_CLOCKS)
                        or (k == "refinement_tf" and v is None))
                for k, v in dict.items(clocks)):
            raise ValueError("clocks are not known clock roles")
        _stored_terms = (
            list.__getitem__(invalidation_terms, slice(33))
            if isinstance(invalidation_terms, list) else
            list(tuple.__getitem__(invalidation_terms, slice(33)))
            if isinstance(invalidation_terms, tuple) else None)
        if _stored_terms is None \
                or len(_stored_terms) > 32 or any(
                    type(term) is not str
                    or len(term) > 500
                    for term in _stored_terms):
            raise TypeError(
                "invalidation_terms is not a list of terms")
        if initial_state in POSITION_STATES:
            # A position is minted by a broker ticket / fill,
            # never by proposal.
            raise ValueError(
                "initial_state cannot be a position state")
        zone_id = dict.get(geometry, "zone_id")
        if zone_id is not None and (
                type(zone_id) is not str
                or len(zone_id) > 256):
            raise ValueError("zone_id is not a bounded name")
        if extras is not None and not isinstance(extras, dict):
            raise TypeError("extras is not a mapping")

        def _extra_key(k) -> bool:
            if not isinstance(k, str) or not k.strip() \
                    or len(k) > 128:
                return False
            # Respelled reserved keys ("state ", "State",
            # zero-width, soft-hyphen, fullwidth,
            # "management-context") rode beside the real
            # field: identity is compact alphanumeric.
            import unicodedata
            text = unicodedata.normalize(
                "NFKC", str.__str__(k)).strip().lower()
            _confusable = {
                "\u0430": "a", "\u0435": "e", "\u043e": "o",
                "\u0440": "p", "\u0441": "c", "\u0445": "x",
                "\u0443": "y", "\u0455": "s", "\u0456": "i",
                "\u0458": "j", "\u04bb": "h"}
            canon = "".join(
                _confusable.get(c, c) for c in text
                if c.isalnum())
            reserved = {"".join(c for c in name if c.isalnum())
                        for name in _RESERVED_SCENARIO_KEYS}
            return canon not in reserved

        def _secret_key(k) -> bool:
            # Compact identity: "api key" / "api.key" /
            # fullwidth respellings evaded the secret regex
            # (judge8c).
            import unicodedata
            canon = "".join(
                c for c in unicodedata.normalize(
                    "NFKC", str.__str__(k)).casefold()
                if c.isalnum())
            return any(word in canon for word in (
                "token", "secret", "password", "passwd", "pwd",
                "apikey", "privatekey", "credential",
                "authorization", "bearer"))

        def _clean_extra_value(v, depth=0):
            # Nested extras carried secrets and reserved
            # fields one level down ({"note": {"api_key": …}},
            # {"deep": {"s1": …}}) straight into the book
            # (judge8c).  Bounded, redacted, reserved/secret
            # keys dropped at every depth.
            if depth > 4:
                return None
            if type(v) is str:
                return _redact_text(v)
            if isinstance(v, dict):
                items = list(dict.items(v))
                if len(items) > 64:
                    return None
                return {
                    kk: _clean_extra_value(vv, depth + 1)
                    for kk, vv in items
                    if _extra_key(kk) and not _secret_key(kk)}
            if isinstance(v, (list, tuple)):
                stored = (
                    list.__getitem__(v, slice(65))
                    if isinstance(v, list)
                    else list(tuple.__getitem__(v, slice(65))))
                if len(stored) > 64:
                    return None
                return [_clean_extra_value(item, depth + 1)
                        for item in stored]
            if type(v) in (int, float, bool) or v is None:
                return v
            return None

        clean_extras = {}
        _extras_items = list(dict.items(extras or {}))
        if len(_extras_items) > 64:
            _extras_items = []
        for k, v in _extras_items:
            if not _extra_key(k) or _secret_key(k):
                continue
            # Secret-named extras and secret-bearing strings
            # never land in the book/journal (journal7c).
            clean_extras[k] = _clean_extra_value(v)
        existing = self.scenarios.get(scenario_id)
        if existing is None and any(
                _canon_id(sid) == _canon_id(scenario_id)
                for sid in list(self.scenarios)
                + [c.get("scenario_id") for c in self.closed]):
            return []  # respelled twin of a known scenario
        if existing is not None:
            # Contradictory re-proposal (judge9c): same id,
            # opposite direction/geometry is not a refresh —
            # its extras must not land on the live scenario.
            _geo = existing.get("geometry") or {}
            _new_targets = geometry.get("targets")
            if existing.get("direction") != direction \
                    or _geo.get("entry") != geometry.get("entry") \
                    or _geo.get("stop") != geometry.get("stop"):
                return []
            changed = False
            for key, value in clean_extras.items():
                if existing.get(key) != value:
                    existing[key] = copy.deepcopy(value)
                    changed = True
            if changed:
                self._bump(existing, ts, "refreshed",
                           "candidate facts refreshed")
                self._persist()
            return []
        if any(c.get("scenario_id") == scenario_id
               for c in self.closed):
            return []
        self._seq += 1
        scenario = {
            "scenario_id": scenario_id,
            "family": _clean_label_text(family, 128),
            "route": _clean_label_text(route, 128)
            if route is not None else None,
            "authority": _clean_label_text(authority, 64),
            "direction": int(direction),
            "horizon": _clean_label_text(horizon, 64),
            "clocks": dict(dict.items(clocks or {})),
            "state": initial_state,
            "close_reason": None,
            "geometry": {
                "entry": dict.get(geometry, "entry"),
                "stop": dict.get(geometry, "stop"),
                "targets": (
                    list.__getitem__(
                        dict.get(geometry, "targets"), slice(65))
                    if isinstance(
                        dict.get(geometry, "targets"), list)
                    else list(tuple.__getitem__(
                        dict.get(geometry, "targets"), slice(65)))
                    if isinstance(
                        dict.get(geometry, "targets"), tuple)
                    else dict.get(geometry, "targets")),
                "zone_id": _redact_text(zone_id, 256)
                if type(zone_id) is str else None},
            "invalidation": {
                "price": dict.get(geometry, "stop"),
                "terms": [_redact_text(term)
                          for term in _stored_terms]},
            "validity": (_clean_deep(validity) or {
                "formed_bar_ts": None, "touch_ts": None,
                "expires_ts": None, "validity_bars": None})
            if isinstance(validity, dict) else {
                "formed_bar_ts": None, "touch_ts": None,
                "expires_ts": None, "validity_bars": None},
            "formed_situation_id": _redact_text(
                situation_id, 128)
            if type(situation_id) is str else situation_id
            if type(situation_id) in (int, float)
            and not isinstance(situation_id, bool) else None,
            "parent_scenario_id": None,
            "thesis_id": None,
            "thesis_version": None,
            "evidence_groups": [],
            "counter_evidence_groups": [],
            "management": _clean_deep(management or {}) or {},
            "management_context": None,
            "thesis_invalidated": None,
            "ticket": None,
            "alert_id": None,
            "setup_stage": None,
            "score": (float(score)
                      if type(score) in (int, float)
                      and math.isfinite(float(score))
                      and abs(float(score)) <= 1000.0
                      else 0.0),
            "standing": {"p": None, "peak_p": None,
                         "state": "intact"},
            "s1": None,
            "version": 1,
            "history": [{"version": 1, "ts": ts,
                         "kind": "proposed",
                         "detail": _redact_text(detail)
                         if type(detail) is str else ""}],
            "relationships": [],
            "created_ts": ts,
            "updated_ts": ts,
        }
        for key, value in clean_extras.items():
            scenario[key] = copy.deepcopy(value)
        _reason = scenario_geometry_reason(
            entry=scenario["geometry"]["entry"],
            stop=scenario["geometry"]["stop"],
            targets=scenario["geometry"]["targets"],
            direction=scenario["direction"])
        if _reason == "no target" and initial_state == "armed":
            # An armed sleeve setup has no targets YET by
            # design — its targets arrive at trigger time, when
            # the candidate event syncs them in as a geometry
            # patch.  Refusing it here would mean no sleeve
            # setup could ever be mirrored armed (the sleeve
            # only knows its targets at trigger), so the book
            # could never hold the armed leg of a sleeve life.
            # The scenario is not orderable until triggered,
            # and the trigger sync still has to bring targets.
            _reason = None
        if _reason is not None:
            # Same gate as the lifecycle bridge: an insane
            # geometry is refused with a journaled reason.
            return [{
                "type": "scenario_refused",
                "ts": ts,
                "scenario_id": scenario_id,
                "family": _clean_label_text(family, 128),
                "route": _clean_label_text(route, 128)
                if route is not None else None,
                "reason": _reason,
                "geometry": dict(scenario["geometry"]),
                "note": ("insane geometry refused — never "
                         "proposed, never orderable")}]
        self.scenarios[scenario_id] = scenario
        records = [self._transition_record(
            scenario, ts=ts, from_state=None, stage=stage,
            detail=detail, situation_id=situation_id)]
        # The transition record for a scenario born past
        # "proposed" (a sleeve setup is born armed) must name
        # the state it was born into.
        records[0]["to_state"] = initial_state
        self._persist()
        return records

    def sync_scenario(self, scenario_id: str, *, ts,
                      to_state: str | None = None,
                      close_reason: str | None = None,
                      stage: str = "", detail: str = "",
                      situation_id=None,
                      geometry_patch: dict | None = None
                      ) -> list[dict]:
        """Mirror one disposition of a non-lifecycle scenario:
        a state move, a terminal close, a geometry refinement
        (a sleeve trigger naming its targets), or — with none
        of those — a journal-only history note.  The mirror
        never invents a transition the source did not make:
        an unknown or already-closed scenario is a no-op, and
        a junk state/reason/patch moves nothing."""
        scenario = self.scenarios.get(scenario_id)
        if scenario is None:
            return []
        # Respelled vocabulary is the same disposition: an
        # "Invalidated" close must land, never leave the
        # scenario live (journal7c).
        if to_state is not None:
            to_state = _vocab_word(to_state, set(LIVE_STATES))
            if to_state not in LIVE_STATES:
                return []
        if close_reason is not None:
            close_reason = _vocab_word(
                close_reason, set(_CLOSE_REASONS))
            if close_reason not in _CLOSE_REASONS:
                return []
        # A resolved (entered/managing) scenario cannot
        # regress to a pre-entry state, and its filled
        # entry/stop cannot be rewritten by a later patch —
        # that would widen the owner stop on the record
        # while the frozen management context says otherwise.
        if scenario["state"] in POSITION_STATES \
                and to_state is not None \
                and to_state not in POSITION_STATES:
            return []
        # Forward only, and a position state is minted by a
        # broker ticket / lifecycle fill — never by a sync
        # claiming "managing" with no ticket (judge6c:
        # proposed -> managing, triggered -> armed both
        # landed).
        _order = {name: i for i, name in enumerate(
            SCENARIO_STATES)}
        if to_state is not None:
            if to_state in POSITION_STATES \
                    and scenario["state"] not in POSITION_STATES:
                return []
            if _order.get(to_state, -1) \
                    < _order.get(scenario["state"], 99):
                return []
        records: list[dict] = []
        if geometry_patch:
            if not isinstance(geometry_patch, dict):
                geometry_patch = None
            patch = {}
            if isinstance(geometry_patch, dict):
                _dup_patch = set()
                for k, v in dict.items(geometry_patch):
                    canon = _canon_word(k)
                    if canon in ("entry", "stop", "targets",
                                 "zone_id"):
                        if canon in patch:
                            # Ambiguous respelled patch keys
                            # are unreadable evidence
                            # (journal8c): the patch is
                            # refused whole, a close/state
                            # move in the same sync still
                            # lands.
                            _dup_patch.add(canon)
                        else:
                            patch[canon] = v
                if _dup_patch:
                    patch = {}
            if "zone_id" in patch and patch["zone_id"] is not None \
                    and (not isinstance(patch["zone_id"], str)
                         or len(patch["zone_id"]) > 256):
                patch = {}  # junk patch refused; close still lands
            elif isinstance(patch.get("zone_id"), str):
                # Zone identity is a label, secret shapes
                # redacted like at proposal (judge10c: the
                # patch stored it verbatim).
                patch["zone_id"] = _redact_text(
                    patch["zone_id"], 256)
            if scenario["state"] in POSITION_STATES:
                current = scenario.get("geometry") or {}
                if any(k in patch and patch[k] != current.get(k)
                       for k in ("entry", "stop")):
                    return []
            if not patch:
                geometry_patch = None
                merged = None
            else:
                merged = {**(scenario.get("geometry") or {}),
                          **copy.deepcopy(patch)}
            if merged is not None:
                reason = scenario_geometry_reason(
                    entry=merged.get("entry"),
                    stop=merged.get("stop"),
                    targets=merged.get("targets"),
                    direction=scenario.get("direction"))
                if reason == "no target" \
                        and scenario["state"] == "armed" \
                        and close_reason is None \
                        and to_state in (None, "armed"):
                    reason = None
                if reason is not None and close_reason is None \
                        and to_state is None:
                    # A refinement that makes the geometry
                    # insane is refused whole: the book never
                    # carries a geometry the proposal gate
                    # would refuse.  With a close/state move
                    # in the same sync, the patch is refused
                    # but the disposition still lands.
                    return []
                if reason is None:
                    geometry = scenario.setdefault("geometry", {})
                    changed = False
                    for key, value in patch.items():
                        if geometry.get(key) != value:
                            geometry[key] = copy.deepcopy(value)
                            changed = True
                    if changed and to_state is None \
                            and close_reason is None:
                        self._bump(scenario, ts, "refreshed",
                                   detail or "geometry refined",
                                   stage=stage)
                        self._persist()
        if close_reason is not None:
            records.append(self._close(
                scenario, ts=ts, close_reason=close_reason,
                stage=stage, detail=detail,
                situation_id=situation_id))
            self._persist()
            return records
        if to_state is not None and to_state != scenario["state"]:
            from_state = scenario["state"]
            scenario["state"] = to_state
            if to_state == "entered":
                self._freeze_management_context(scenario, ts)
            self._bump(scenario, ts, "transition", detail,
                       stage=stage)
            records.append(self._transition_record(
                scenario, ts=ts, from_state=from_state,
                stage=stage, detail=detail,
                situation_id=situation_id))
            self._persist()
        elif geometry_patch is None:
            scenario["history"].append(
                {"version": scenario["version"], "ts": ts,
                 "kind": "stage",
                 "stage": _clean_label_text(stage, 64)
                 if type(stage) is str else "",
                 "detail": _redact_text(detail)
                 if type(detail) is str else ""})
            scenario["updated_ts"] = ts
            self._persist()
        return records
    def note_position(self, scenario_id: str, ticket: int, *,
                      ts, situation_id=None) -> list[dict]:
        """Attach a broker ticket the runner resolved for this
        scenario (the step-17 open-identity map: alert_id ->
        setup key).  A scenario whose trade is open becomes
        ENTERED with its management context frozen — the same
        transition a lifecycle fill produces — so the cycle's
        position reconciliation can carry it from there.
        Re-noting the same ticket is a no-op."""
        scenario = self.scenarios.get(scenario_id)
        if scenario is None:
            return []
        ticket = _clean_ticket(ticket)
        if ticket is None:
            return []
        if scenario.get("ticket") == ticket \
                and scenario["state"] in POSITION_STATES:
            return []
        # One broker ticket, one scenario: noting a ticket
        # another live scenario carries would alias the
        # position (one close, two filled scenarios), and
        # swapping an entered scenario's ticket re-points
        # reconciliation at a different trade.
        for other_id, other in self.scenarios.items():
            if other_id != scenario_id \
                    and _clean_ticket(other.get("ticket")) == ticket:
                return []
        if scenario["state"] in POSITION_STATES \
                and _clean_ticket(scenario.get("ticket")) \
                is not None:
            return []
        if scenario["state"] in ("proposed", "forming",
                                 "armed", "triggered"):
            geo = scenario.get("geometry") or {}
            if scenario_geometry_reason(
                    entry=geo.get("entry"),
                    stop=geo.get("stop"),
                    targets=geo.get("targets"),
                    direction=scenario.get("direction")) \
                    is not None:
                # A ticket cannot mint a position over
                # insane geometry (judge7c restored /
                # hand-edited book).
                return []
        scenario["ticket"] = ticket
        if scenario["state"] in ("proposed", "forming",
                                 "armed", "triggered"):
            from_state = scenario["state"]
            scenario["state"] = "entered"
            self._freeze_management_context(scenario, ts)
            self._bump(scenario, ts, "transition",
                       "broker position open for this "
                       "scenario (ticket resolved from the "
                       "open-identity map)",
                       stage="position_open")
            self._persist()
            return [self._transition_record(
                scenario, ts=ts, from_state=from_state,
                stage="position_open",
                detail="broker position open",
                situation_id=situation_id)]
        scenario["history"].append(
            {"version": scenario["version"], "ts": ts,
             "kind": "ticket_noted", "ticket": ticket})
        scenario["updated_ts"] = ts
        self._persist()
        return []

    def note_judgment(self, scenario_id: str, *, ts, s1=None,
                      groups_for=None, groups_against=None
                      ) -> list[dict]:
        """Attach the funnel's own S1 verdict for this
        scenario's originating candidate (the runner's
        judgment tap) plus the correlation groups S1's weighing
        assigned to each side.  Enrichment, journaled in the
        scenario's history — never a state change."""
        scenario = self.scenarios.get(scenario_id)
        if scenario is None:
            return []
        # Validate everything before mutating anything: a
        # junk groups_against returned [] AFTER s1/groups_for
        # had already landed (judge6c partial mutation).
        def _groups(raw):
            if raw is None:
                return None
            if not isinstance(raw, (list, tuple)):
                return False
            raw = (list.__getitem__(raw, slice(65))
                   if isinstance(raw, list) else
                   list(tuple.__getitem__(raw, slice(65))))
            if len(raw) > 64:
                return False
            out, seen = [], set()
            for g in raw:
                if type(g) is not str or not g.strip() \
                        or len(g) > 256 or _secret_scan(g):
                    continue
                # One identity per correlation group:
                # respellings are one vote, first spelling
                # displayed (the summary's rule, at intake;
                # compact identity judge7c).
                key = _identity_key(g)
                if key and key not in seen:
                    seen.add(key)
                    out.append(_redact_text(g.strip()))
            return out

        clean_for = _groups(groups_for)
        clean_against = _groups(groups_against)
        if clean_for is False or clean_against is False:
            return []
        # A group cannot fund both sides of one scenario —
        # including against the groups already on record when
        # only one side is supplied (journal7c).
        existing_for = {_identity_key(g) for g in
                        scenario.get("evidence_groups") or []
                        if type(g) is str}
        existing_against = {_identity_key(g) for g in
                            scenario.get(
                                "counter_evidence_groups") or []
                            if type(g) is str}
        # Both sides supplied is a fresh weighing: for wins
        # over against (judge7c).  One side supplied must not
        # fund against the side already on record.
        if clean_for is not None and clean_against is None:
            clean_for = [g for g in clean_for
                         if _identity_key(g)
                         not in existing_against]
        if clean_against is not None:
            blocked = ({_identity_key(g) for g in clean_for}
                       if clean_for is not None
                       else existing_for)
            clean_against = [
                g for g in clean_against
                if _identity_key(g) not in blocked]
        if s1 is not None:
            scenario["s1"] = _clean_s1(s1)
        if clean_for is not None:
            scenario["evidence_groups"] = clean_for
        if clean_against is not None:
            scenario["counter_evidence_groups"] = clean_against
        self._bump(scenario, ts, "judgment_noted",
                   "S1 verdict + evidence groups attached from "
                   "the funnel tap")
        self._persist()
        return []

    # -- the S2 thesis, mirrored -----------------------------------

    def sync_thesis(self, active: dict | None, *, ts,
                    closed_theses=(),
                    situation_id=None) -> list[dict]:
        """Mirror the ThesisKeeper's live thesis as a book
        scenario and close the mirrors of theses that closed
        this cycle.  The keeper stays the authority for the
        thesis lifecycle (its order-boundary gate is untouched);
        the book's mirror is how OTHER scenarios parent to it
        and how the book's relationships see it."""
        records: list[dict] = []
        _closed_in = closed_theses or ()
        if isinstance(_closed_in, list):
            _closed_in = list.__getitem__(
                _closed_in, slice(10001))
        elif isinstance(_closed_in, tuple):
            _closed_in = list(tuple.__getitem__(
                _closed_in, slice(10001)))
        elif isinstance(_closed_in, (str, bytes, dict)):
            _closed_in = []
        else:
            # Generator exhaustion (judge9c): materialize
            # bounded, never iterate a string per character.
            try:
                _closed_in = [item for _, item in zip(
                    range(10001), _closed_in)]
            except BaseException:  # noqa: BLE001
                _closed_in = []
        if len(_closed_in) > 10000:
            _closed_in = []
        for thesis in _closed_in:
            if not isinstance(thesis, dict):
                continue
            scenario = self.scenarios.get(thesis.get("id"))
            if scenario is None:
                continue
            status_word = _vocab_word(
                thesis.get("status"),
                set(THESIS_CLOSE_REASONS))
            reason = THESIS_CLOSE_REASONS.get(
                status_word, "invalidated")
            records.append(self._close(
                scenario, ts=ts, close_reason=reason,
                stage=f"thesis_{status_word}"[:64],
                detail=_redact_text(thesis.get("close_reason"))
                if type(thesis.get("close_reason")) is str
                else "",
                situation_id=situation_id))
            if status_word == "invalidated":
                # Pass 6: a thesis INVALIDATION marks every
                # live POSITION scenario parented to it — the
                # scenario's thesis is done on the keeper's own
                # named conditions.  The book marks; it does
                # not close the scenario (its broker position
                # may still be open): the manager enacts the
                # thesis exit the frozen plan declares, and the
                # position reconciliation closes the scenario
                # when the trade is actually complete.
                for child in list(self.scenarios.values()):
                    if child["scenario_id"] == thesis.get("id"):
                        continue
                    if child["state"] not in POSITION_STATES:
                        continue
                    if child.get("thesis_id") != thesis.get("id") \
                            and child.get(
                                "parent_scenario_id") \
                            != thesis.get("id"):
                        continue
                    if child.get("thesis_invalidated"):
                        continue
                    child["thesis_invalidated"] = {
                        "ts": ts,
                        "thesis_id": thesis.get("id"),
                        "detail": _redact_text(
                            thesis.get("close_reason"))
                        if type(thesis.get(
                            "close_reason")) is str else ""}
                    child["history"].append({
                        "version": child["version"], "ts": ts,
                        "kind": "thesis_invalidated",
                        "detail": "parent thesis invalidated — "
                                  "the frozen plan's thesis exit "
                                  "is armed for the manager"})
                    records.append({
                        "type": "scenario_thesis_invalidated",
                        "ts": ts,
                        "scenario_id": child["scenario_id"],
                        "family": child.get("family"),
                        "version": child["version"],
                        "thesis_id": thesis.get("id"),
                        "ticket": child.get("ticket"),
                        "detail": _redact_text(
                            thesis.get("close_reason"))
                        if type(thesis.get(
                            "close_reason")) is str else "",
                        "situation_id": situation_id})
        if isinstance(active, dict):
            active = dict(dict.items(active))
            tid = active.get("id")
            if type(tid) is not str or not tid.strip() \
                    or len(tid) > 512:
                self._persist()
                return records
            if tid not in self.scenarios and any(
                    _canon_id(sid) == _canon_id(tid)
                    for sid in list(self.scenarios)
                    + [c.get("scenario_id")
                       for c in self.closed]):
                # A respelled thesis id minted a twin mirror
                # competing with itself (judge8c).
                self._persist()
                return records
            scenario = self.scenarios.get(tid)
            if scenario is None:
                self._seq += 1
                plan = active.get("plan")
                if not isinstance(plan, dict):
                    plan = {}
                else:
                    plan = dict(dict.items(plan))
                _thesis_dir = active.get("direction") \
                    if type(active.get("direction")) is int \
                    and active.get("direction") in (1, -1) else 0
                if _thesis_dir and scenario_geometry_reason(
                        entry=plan.get("entry"),
                        stop=plan.get("invalidation_price"),
                        targets=([plan.get("target")]
                                 if plan.get("target")
                                 is not None else []),
                        direction=_thesis_dir) is not None:
                    # Insane thesis plan geometry is absent,
                    # never mirrored as fact (judge9c).
                    plan = {}
                scenario = {
                    "scenario_id": tid,
                    "family": THESIS_FAMILY,
                    "route": "judgment_thesis",
                    "authority": "live",
                    "direction": (active.get("direction")
                                  if type(active.get(
                                      "direction")) is int
                                  and active.get("direction")
                                  in (1, -1) else 0),
                    "horizon": THESIS_HORIZON,
                    "clocks": dict(THESIS_CLOCKS),
                    "state": "forming",
                    "close_reason": None,
                    "geometry": {
                        "entry": plan.get("entry"),
                        "stop": plan.get("invalidation_price"),
                        "targets": ([plan.get("target")]
                                    if plan.get("target")
                                    is not None else []),
                        "zone_id": None},
                    "invalidation": {
                        "price": plan.get("invalidation_price"),
                        "terms": [
                            _redact_text(dict.get(c, "text"))
                            for c in (
                                list.__getitem__(
                                    active.get("invalidation"),
                                    slice(32))
                                if isinstance(
                                    active.get("invalidation"),
                                    list) else
                                list(tuple.__getitem__(
                                    active.get("invalidation"),
                                    slice(32)))
                                if isinstance(
                                    active.get("invalidation"),
                                    tuple) else [])
                            if isinstance(c, dict)
                            and type(dict.get(c, "text")) is str]},
                    "validity": {
                        "formed_bar_ts": None,
                        "touch_ts": None,
                        "expires_ts": None,
                        "validity_bars": None},
                    "formed_situation_id": _redact_text(
                        situation_id, 128)
                    if type(situation_id) is str
                    else situation_id
                    if type(situation_id) in (int, float)
                    and not isinstance(situation_id, bool)
                    else None,
                    # A superseded thesis the book does not
                    # hold is not a parent: writing it made
                    # the book's own snapshot unrestorable
                    # (judge10c).
                    "parent_scenario_id": (
                        active.get("supersedes")
                        if type(active.get("supersedes")) is str
                        and active.get("supersedes") != tid
                        and (active.get("supersedes")
                             in self.scenarios
                             or any(
                                 c.get("scenario_id")
                                 == active.get("supersedes")
                                 for c in self.closed))
                        else None),
                    "thesis_id": tid,
                    "thesis_scenario": _clean_label_text(
                        active.get("scenario"), 64)
                    if type(active.get("scenario")) is str
                    else None,
                    "thesis_version": _exact_int(
                        active.get("version")),
                    "evidence_groups": [],
                    "counter_evidence_groups": [],
                    "management": {},
                    "management_context": None,
                    "thesis_invalidated": None,
                    "ticket": None,
                    "alert_id": None,
                    "setup_stage": None,
                    "score": 0.0,
                    "standing": {
                        "p": _prob_or_none(
                            active.get("winner_p")),
                        # peak below p restored as fact and
                        # the book's own restore then rejected
                        # it (judge8c): peak is at least p.
                        "peak_p": (max(
                            _prob_or_none(
                                active.get("winner_p")) or 0.0,
                            _prob_or_none(
                                active.get("peak_p")) or 0.0)
                            if _prob_or_none(
                                active.get("winner_p"))
                            is not None
                            or _prob_or_none(
                                active.get("peak_p"))
                            is not None else None),
                        "state": (_vocab_word(
                            active.get("state"),
                            {"intact", "weakened"})
                            if _vocab_word(
                                active.get("state"),
                                {"intact", "weakened"})
                            in ("intact", "weakened")
                            else "intact")},
                    "s1": None,
                    "version": (min(max(_exact_int(
                        active.get("version")) or 1, 1), 10 ** 9)),
                    "history": [{
                        "version": (min(max(_exact_int(
                            active.get("version")) or 1, 1),
                            10 ** 9)),
                        "ts": ts, "kind": "proposed",
                        "detail": "S2 market thesis mirrored "
                                  "into the book"}],
                    "relationships": [],
                    "created_ts": ts,
                    "updated_ts": ts,
                }
                self.scenarios[tid] = scenario
                records.append(self._transition_record(
                    scenario, ts=ts, from_state=None,
                    stage="thesis_created",
                    detail="S2 market thesis mirrored into "
                           "the book",
                    situation_id=situation_id))
                # Children proposed before their parent was
                # mirrored adopt it now.
                for other in self.scenarios.values():
                    if other.get("thesis_id") == tid \
                            and other["scenario_id"] != tid:
                        other["parent_scenario_id"] = tid
            else:
                standing = scenario["standing"]
                scenario["thesis_scenario"] = \
                    _clean_label_text(
                        active.get("scenario"), 64) \
                    if type(active.get("scenario")) is str \
                    else None
                standing["p"] = _prob_or_none(
                    active.get("winner_p"))
                _peak = _prob_or_none(active.get("peak_p"))
                if standing["p"] is not None:
                    _peak = max(standing["p"], _peak or 0.0)
                standing["peak_p"] = _peak
                standing["state"] = (
                    _vocab_word(active.get("state"),
                                {"intact", "weakened"})
                    if _vocab_word(active.get("state"),
                                   {"intact", "weakened"})
                    in ("intact", "weakened")
                    else standing.get("state")
                    if standing.get("state")
                    in ("intact", "weakened") else "intact")
                # Version never regresses (journal8c): a
                # junk/negative keeper version keeps the
                # book's current version, so its own
                # snapshot still restores.
                _thesis_version = max(
                    _exact_int(scenario.get("version")) or 1,
                    min(max(
                        _exact_int(active.get("version"))
                        or 1, 1), 10 ** 9))
                scenario["thesis_version"] = _thesis_version
                if _thesis_version != (_exact_int(
                        scenario.get("version")) or 1):
                    scenario["version"] = _thesis_version
                    scenario["history"].append({
                        "version": scenario["version"],
                        "ts": ts, "kind": "thesis_revision",
                        "detail": "thesis version advanced "
                                  "(keeper revision)"})
                scenario["updated_ts"] = ts
        self._persist()
        return records

    # -- relationships ----------------------------------------------

    def _pair_key(self, a: str, b: str) -> str:
        first, second = sorted((a, b))
        return f"{len(first)}:{first}|{len(second)}:{second}"

    def refresh_relationships(self, *, ts,
                              situation_id=None) -> list[dict]:
        """Recompute scenario-pair relationships over the live
        book (SPEC §4.2(b)); a kind CHANGE journals a
        ``scenario_relationship`` record with both ids and the
        deciding evidence.  Pairs involving a scenario that has
        since closed journal one final ``ended`` record."""
        records: list[dict] = []
        live_ids = sorted(self.scenarios)
        current: dict[str, tuple[str, str, dict]] = {}
        for i, a_id in enumerate(live_ids):
            for b_id in live_ids[i + 1:]:
                kind, evidence = pair_relationship(
                    self.scenarios[a_id], self.scenarios[b_id])
                current[self._pair_key(a_id, b_id)] = (
                    a_id, b_id, kind, evidence)
        for key, (a_id, b_id, kind, evidence) in current.items():
            previous = self.relationships.get(key)
            if not isinstance(previous, dict):
                previous = None
            if previous is None or previous.get("kind") != kind:
                records.append({
                    "type": "scenario_relationship",
                    "ts": ts, "a": a_id, "b": b_id,
                    "kind": kind,
                    "previous_kind": (previous or {}).get(
                        "kind"),
                    "evidence": evidence,
                    "situation_id": situation_id})
            self.relationships[key] = {
                "a": a_id, "b": b_id, "kind": kind}
        for key in list(self.relationships):
            if key not in current:
                old = self.relationships.pop(key)
                if not isinstance(old, dict):
                    old = {}
                records.append({
                    "type": "scenario_relationship",
                    "ts": ts, "a": old.get("a"),
                    "b": old.get("b"), "kind": "ended",
                    "previous_kind": old.get("kind"),
                    "evidence": {"reason": "a scenario in the "
                                           "pair left the live "
                                           "book"},
                    "situation_id": situation_id})
        # Each scenario carries its side of every live pair.
        for scenario in self.scenarios.values():
            scenario["relationships"] = []
        for (a_id, b_id, kind, _ev) in current.values():
            self.scenarios[a_id]["relationships"].append(
                {"other_id": b_id, "kind": kind})
            self.scenarios[b_id]["relationships"].append(
                {"other_id": a_id, "kind": kind})
        if records:
            self._persist()
        return records

    # -- the cycle: positions, shadow scores, summary ----------------

    def _note_positions(self, open_tickets, *, ts,
                        situation_id) -> list[dict]:
        records: list[dict] = []
        # A junk ticket in the broker list means the list
        # itself cannot be trusted: closing a position because
        # its ticket failed to parse would fabricate a close.
        _tickets_in = open_tickets or ()
        if isinstance(_tickets_in, list):
            raw_tickets = list.__getitem__(
                _tickets_in, slice(100001))
        elif isinstance(_tickets_in, tuple):
            raw_tickets = list(tuple.__getitem__(
                _tickets_in, slice(100001)))
        elif isinstance(_tickets_in, (str, bytes, dict)):
            return []
        else:
            try:
                raw_tickets = [t for _, t in zip(
                    range(100001), _tickets_in)]
            except BaseException:  # noqa: BLE001
                return []
        if len(raw_tickets) > 100000:
            # Truncation must not close a position whose
            # ticket sits past the slice (judge9c).
            return []
        if any(_clean_ticket(t) is None for t in raw_tickets):
            return []
        open_set = {_clean_ticket(t) for t in raw_tickets}
        for scenario in list(self.scenarios.values()):
            if scenario["state"] not in POSITION_STATES:
                continue
            ticket = _clean_ticket(scenario.get("ticket"))
            if ticket is None:
                # No broker identity recorded — the book cannot
                # verify this position either way, so it does
                # not move the scenario on absence of evidence.
                continue
            if ticket in open_set:
                if scenario["state"] == "entered":
                    scenario["state"] = "managing"
                    self._bump(scenario, ts, "transition",
                               "broker position open — scenario "
                               "is managing its trade",
                               stage="position_open")
                    records.append(self._transition_record(
                        scenario, ts=ts, from_state="entered",
                        stage="position_open", detail="",
                        situation_id=situation_id))
            else:
                records.append(self._close(
                    scenario, ts=ts, close_reason="filled",
                    stage="position_closed",
                    detail="broker position no longer open — "
                           "the scenario's trade is complete",
                    situation_id=situation_id))
        if records:
            self._persist()
        return records

    def _score_scenarios(self, assessment: dict, *, ts,
                         situation_id) -> list[dict]:
        """The legacy five-scenario assessor scores every live
        book scenario: each scenario's standing is the
        assessor's probability for ITS side (bullish for long,
        bearish for short, range for directionless), tracked
        against its own peak with the thesis keeper's
        weaken/recover discipline — one scenario may weaken
        while another strengthens in the same cycle, and both
        facts land on the record."""
        records: list[dict] = []
        if not isinstance(assessment, dict):
            return []
        # A mutated config with NaN bars never weakens/recovers
        # honestly (journal7c): revalidate at use.
        self.config = ScenarioBookConfig(
            weaken_drop=getattr(self.config, "weaken_drop", None),
            recover_band=getattr(
                self.config, "recover_band", None))
        assessment = dict(dict.items(assessment))
        probs: dict = {}
        _seen_sides: set = set()
        raw_scenarios = assessment.get("scenarios")
        if isinstance(raw_scenarios, list):
            raw_scenarios = list.__getitem__(
                raw_scenarios, slice(65))
        elif isinstance(raw_scenarios, tuple):
            raw_scenarios = list(tuple.__getitem__(
                raw_scenarios, slice(65)))
        else:
            raw_scenarios = []
        if len(raw_scenarios) > 64:
            # Truncation hid the dissenting sides past the
            # slice and evaded the sum check (judge10c).
            raw_scenarios = []
        for entry in raw_scenarios:
            if not isinstance(entry, dict):
                continue
            entry = dict(dict.items(entry))
            name = _canon_word(entry.get("name"))
            raw_p = entry.get("p")
            if not name or name in _seen_sides:
                continue
            # Duplicate side: junk first poisons it; an
            # honest respelling does not resurrect (judge9c).
            _seen_sides.add(name)
            # A probability outside [0, 1] or non-finite is
            # corrupt: it must not poison standing/peak (a
            # NaN peak never recovers, a p=5 peak weakens
            # every honest later score).
            if type(raw_p) not in (int, float):
                continue
            try:
                p_value = float(raw_p)
            except OverflowError:
                continue
            if not math.isfinite(p_value) \
                    or not 0.0 <= p_value <= 1.0:
                continue
            probs[name] = p_value
        _known_sides = {"bullish", "bearish", "range"}
        if _known_sides <= set(probs) and sum(
                probs[side] for side in _known_sides) \
                > 1.0 + 1e-6:
            # Contradictory assessment (judge9c): three
            # sides at 0.9 scored a long at 0.9.
            probs = {}
        scores = []
        for scenario in sorted(
                self.scenarios.values(),
                key=lambda s: s["scenario_id"]):
            if scenario["state"] not in LIVE_STATES:
                continue
            direction = scenario.get("direction")
            direction = direction if direction in (1, -1) \
                and not isinstance(direction, bool) else 0
            side = _canon_word(
                scenario.get("thesis_scenario")) or (
                "bullish" if direction > 0
                else "bearish" if direction < 0
                else "range")
            p = probs.get(side)
            standing = scenario["standing"]
            if not isinstance(standing, dict):
                standing = {"p": None, "peak_p": None,
                            "state": "intact"}
                scenario["standing"] = standing
            p_before = _prob_or_none(standing.get("p"))
            trend = "flat"
            if p is not None and p_before is not None:
                if p > p_before + 1e-9:
                    trend = "up"
                elif p < p_before - 1e-9:
                    trend = "down"
            if p is not None:
                peak = _prob_or_none(standing.get("peak_p"))
                p_before = _prob_or_none(p_before)
                peak = p if peak is None else max(float(peak), p)
                standing["peak_p"] = peak
                if standing.get("state") == "intact" \
                        and p_before is not None \
                        and peak - p >= self.config.weaken_drop:
                    standing["state"] = "weakened"
                    standing["p"] = p
                    facts = [
                        f"assessed standing eroded: peak "
                        f"{peak:.6f} -> {p:.6f} (drop "
                        f"{peak - p:.6f} >= weaken drop "
                        f"{self.config.weaken_drop})"]
                    self._bump(
                        scenario, ts, "weakened",
                        "; ".join(facts))
                    records.append({
                        "type": "scenario_weakened",
                        "ts": ts,
                        "scenario_id": scenario["scenario_id"],
                        "family": scenario.get("family"),
                        "version": scenario["version"],
                        "evidence": {
                            "p_before": p_before,
                            "p_after": p,
                            "peak_p": peak,
                            "facts": facts},
                        "situation_id": situation_id})
                elif standing.get("state") == "weakened" \
                        and p >= peak - self.config.recover_band:
                    standing["state"] = "intact"
                    standing["p"] = p
                    scenario["history"].append({
                        "version": scenario["version"],
                        "ts": ts, "kind": "recovered",
                        "p_after": p, "peak_p": peak})
                else:
                    standing["p"] = p
            scores.append({
                "scenario_id": scenario["scenario_id"],
                "family": scenario.get("family"),
                "state": scenario["state"],
                "direction": direction,
                "side": side,
                "p": p,
                "p_before": p_before,
                "trend": trend,
                "standing_state": standing.get("state"),
                "s1": copy.deepcopy(scenario.get("s1")),
            })
        records.append({
            "type": "scenario_scores",
            "ts": ts,
            "situation_id": situation_id,
            "assessment": {
                # Winner facts must agree with the scored
                # probabilities (judge10c: winner_p dressed
                # against its own probs).
                "winner": _clean_label_text(
                    assessment.get("winner"), 64)
                if type(assessment.get("winner")) is str
                and _canon_word(assessment.get("winner"))
                in probs
                and _prob_or_none(assessment.get("winner_p"))
                is not None
                and abs(_prob_or_none(
                    assessment.get("winner_p"))
                    - probs[_canon_word(
                        assessment.get("winner"))]) <= 1e-6
                else None,
                "winner_p": _prob_or_none(
                    assessment.get("winner_p"))
                if _canon_word(assessment.get("winner"))
                in probs
                and _prob_or_none(assessment.get("winner_p"))
                is not None
                and abs(_prob_or_none(
                    assessment.get("winner_p"))
                    - probs[_canon_word(
                        assessment.get("winner"))]) <= 1e-6
                else None,
                "margin": _prob_or_none(
                    assessment.get("margin"))
                if _canon_word(assessment.get("winner"))
                in probs
                and _prob_or_none(assessment.get("winner_p"))
                is not None
                and abs(_prob_or_none(
                    assessment.get("winner_p"))
                    - probs[_canon_word(
                        assessment.get("winner"))]) <= 1e-6
                else None,
                "direction": assessment.get("direction")
                if type(assessment.get("direction")) is int
                and assessment.get("direction") in (1, -1, 0)
                else None,
                "probabilities": probs},
            "scores": scores})
        self._persist()
        return records

    def _summary_record(self, *, ts, situation_id,
                        extras: dict | None = None) -> dict:
        by_state: dict[str, int] = {}
        by_horizon: dict[str, int] = {}
        by_authority: dict[str, int] = {}
        exposure: dict[str, dict] = {}
        group_funders: dict[str, list[str]] = {}
        group_names: dict[str, str] = {}
        rows = []
        for scenario in self.live():
            by_state[scenario["state"]] = \
                by_state.get(scenario["state"], 0) + 1
            _horizon_word = _canon_word(
                scenario.get("horizon"))
            horizon_key = _horizon_word \
                if 0 < len(_horizon_word) <= 64 else "unknown"
            by_horizon[horizon_key] = \
                by_horizon.get(horizon_key, 0) + 1
            _authority_word = _canon_word(
                scenario.get("authority"))
            authority_key = _authority_word \
                if 0 < len(_authority_word) <= 64 else "unknown"
            by_authority[authority_key] = \
                by_authority.get(authority_key, 0) + 1
            if scenario["state"] in POSITION_STATES:
                slot = exposure.setdefault(
                    horizon_key, {"long": 0, "short": 0})
                if scenario.get("direction") == 1:
                    slot["long"] += 1
                elif scenario.get("direction") == -1:
                    slot["short"] += 1
            groups = scenario.get("evidence_groups")
            for group in groups if isinstance(
                    groups, (list, tuple)) else []:
                if isinstance(group, str) and group.strip():
                    # Spelling variants of one group are one
                    # group (judge5b identity): the summary
                    # must not count "Structure Group" and
                    # "structure_group" as two votes.  First
                    # spelling is the displayed name.
                    if _secret_scan(group):
                        continue
                    key = _identity_key(group)
                    name = group_names.setdefault(
                        key or group,
                        _redact_text(group.strip(), 256))
                    funders = group_funders.setdefault(name, [])
                    if scenario["scenario_id"] not in funders:
                        funders.append(scenario["scenario_id"])
            rows.append({
                "scenario_id": _redact_text(
                    scenario["scenario_id"], 512),
                "family": _redact_text(
                    scenario.get("family"), 128)
                if type(scenario.get("family")) is str
                else None,
                "state": scenario["state"]
                if type(scenario["state"]) is str else None,
                "direction": scenario.get("direction")
                if type(scenario.get("direction")) is int
                else None,
                "horizon": _redact_text(
                    scenario.get("horizon"), 64)
                if type(scenario.get("horizon")) is str
                else None,
                "authority": _redact_text(
                    scenario.get("authority"), 64)
                if type(scenario.get("authority")) is str
                else None,
                "parent_scenario_id": _redact_text(
                    scenario.get("parent_scenario_id"), 512)
                if type(scenario.get(
                    "parent_scenario_id")) is str else None,
                "version": _exact_int(scenario.get("version"))})
        competing = [
            {"a": _redact_text(rel["a"], 512),
             "b": _redact_text(rel["b"], 512)}
            for rel in list(self.relationships.values())
            if isinstance(rel, dict)
            and dict.get(rel, "kind") == "competing"
            and type(dict.get(rel, "a")) is str
            and type(dict.get(rel, "b")) is str]
        summary = {
            "type": "scenario_book",
            "ts": ts,
            "situation_id": situation_id,
            "open": len(rows),
            "closed_total": len(self.closed),
            "by_state": by_state,
            "by_horizon": by_horizon,
            "by_authority": by_authority,
            "exposure_by_horizon": exposure,
            "competing_pairs": competing,
            # One vote per correlation group, extended across
            # the book (SPEC §5.2 rule 3): the summary counts
            # each group ONCE however many scenarios it funds,
            # and names the sharing so double-counting is
            # visible, never silent.
            "evidence_groups": {
                "distinct": len(group_funders),
                "shared": {g: ids for g, ids
                           in group_funders.items()
                           if len(ids) > 1}},
            "scenarios": rows}
        # Pass 3: the book-judgment cycle's account rides the
        # summary — its outcome counts always, its strongest
        # coverage gap when one is active — so the per-H1
        # summary is the book's complete account of itself.
        if isinstance(extras, dict):
            extras = dict(dict.items(extras))
            if isinstance(extras.get("judgment"), dict):
                # Counts are jointly bounded (journal8c):
                # taken/abstained cannot exceed the pairs /
                # lone scenarios they count.
                raw_j = dict(dict.items(extras["judgment"]))

                def _cnt(name):
                    value = _exact_int(raw_j.get(name))
                    return min(max(value or 0, 0), 10 ** 6)

                pairs = _cnt("pairs")
                lone = _cnt("lone_triggered")
                summary["judgment"] = {
                    "pairs": pairs,
                    "pairs_taken": min(
                        _cnt("pairs_taken"), pairs),
                    "pairs_abstained": min(
                        _cnt("pairs_abstained"), pairs),
                    "lone_triggered": lone,
                    "lone_taken": min(
                        _cnt("lone_taken"), lone),
                    "lone_abstained": min(
                        _cnt("lone_abstained"), lone)}
            if isinstance(extras.get("coverage_gap"), dict):
                raw_g = dict(dict.items(
                    extras["coverage_gap"]))
                summary["coverage_gap"] = {
                    "config_key": _redact_text(
                        raw_g.get("config_key"), 256)
                    if type(raw_g.get("config_key")) is str
                    else None,
                    "label": _redact_text(
                        raw_g.get("label"), 256)
                    if type(raw_g.get("label")) is str
                    else None,
                    "first_seen_ts": _redact_text(
                        raw_g.get("first_seen_ts"), 128)
                    if type(raw_g.get("first_seen_ts")) is str
                    else raw_g.get("first_seen_ts")
                    if type(raw_g.get("first_seen_ts"))
                    in (int, float) else None,
                    "first_situation_id": _redact_text(
                        raw_g.get("first_situation_id"), 128)
                    if type(raw_g.get(
                        "first_situation_id")) is str
                    else raw_g.get("first_situation_id")
                    if type(raw_g.get("first_situation_id"))
                    in (int, float) else None,
                    "cycles": min(max(
                        _exact_int(raw_g.get("cycles")) or 0,
                        0), 10000)}
        return summary

    def cycle(self, *, ts, situation_id=None, assessment=None,
              open_tickets=None,
              summary_extras: dict | None = None) -> list[dict]:
        """One book cycle (H1 close, per SPEC §5.1's cadence):
        reconcile open positions, score every live scenario
        with the assessor (shadow), refresh pair relationships,
        and journal the book summary.  Returns every record the
        cycle produced, in production order."""
        records: list[dict] = []
        if open_tickets is not None:
            records += self._note_positions(
                open_tickets, ts=ts, situation_id=situation_id)
        if assessment is not None:
            records += self._score_scenarios(
                assessment, ts=ts, situation_id=situation_id)
        records += self.refresh_relationships(
            ts=ts, situation_id=situation_id)
        records.append(self._summary_record(
            ts=ts, situation_id=situation_id,
            extras=summary_extras))
        return records
