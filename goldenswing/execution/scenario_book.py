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
import functools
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
from .playbook_registry import (
    MANAGEMENT_HORIZONS,
    PLAYBOOK_NAMES,
    spec_for,
)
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
        if not _j15_is_mapping(state):
            raise ScenarioBookStateError(
                "book state is not a state object")
        # The book's own snapshot is plain dict/list: keep
        # save shallow (persist-cost pin); only container
        # dress is plain-rendered.
        payload = dict(dict.items(state)) \
            if type(state) is dict else _j15_plain(state)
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
            exact = _j14_exact(value)
            if exact is None or not 0 <= exact <= 1:
                object.__setattr__(self, name, float(default))
            elif type(value) is float or type(value) is int:
                object.__setattr__(self, name, float(value))
            else:
                # Fraction discipline knob kept exact: a
                # hair inside the band never rounds across
                # the weaken/recover threshold (judgment14b).
                object.__setattr__(self, name, exact)


def _check_ladder(prices) -> None:
    """A ladder is strictly monotonic with no epsilon
    duplicates: [102, 101] / [101, 101] / a planned
    objective behind TP1 are incoherent rungs (judge9c).
    Direction is the caller's check; monotonic either way
    is this function's."""
    if len(prices) < 2:
        return
    from itertools import pairwise
    exact = [_j14_exact(v) for v in prices]
    if any(v is None for v in exact):
        raise ValueError("a target is not a price")
    diffs = [b - a for a, b in pairwise(exact)]
    from fractions import Fraction as _Fraction
    if any(abs(d) <= max(exact[0], _Fraction(1))
           * _Fraction(1, 100000) for d in diffs) \
            or not (all(d > 0 for d in diffs)
                    or all(d < 0 for d in diffs)):
        raise ValueError("a target is not a price")


def _targets_exact(targets):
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
        # TypeError/ValueError (judge6c).  Fraction prices
        # read exact (judgment14b hair at the epsilon).
        exact = _j14_exact(raw)
        if exact is None or not 0 < exact <= 10 ** 7:
            return None
        # Exact Fraction/Decimal hair (judgment15b): the
        # ladder/geometry judge reads this, never a float
        # rendering that rounds across the epsilon.
        return exact

    if targets is None:
        return []
    if _j15_is_mapping(targets):
        # Canonical rung keys only, in rung order: keys were
        # ignored entirely, so {"tp2":105,"TP1":101,
        # "junk":999} minted a 3-rung ladder with TP1 the
        # far rung (judge7c duplicate/respelled kind keys).
        # runner/plan_kind are markers; any other key is
        # not a rung and mints nothing.
        # Exact rung keys only (judge7c pin): a respelled
        # or synonym rung key mints no rung -- stricter
        # than resolving encoded dress into a target.
        stored = {}
        for k, v in _j15_items(targets) or []:
            if type(k) is not str:
                continue
            if k in stored and stored[k] != v:
                # Dissenting rung in a later layer
                # (judgment15b) is unreadable, never the
                # dressed first read.
                raise ValueError("a target is not a price")
            stored[k] = v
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
    if not isinstance(targets, (list, tuple, dict, str,
                                bytes, set, frozenset,
                                int, float)) \
            and targets is not None \
            and _j14_exact(targets) is None:
        # Generator/deque targets materialize bounded
        # (judgment14b/15b): refusing left a generator
        # object in the refused record, unjournalable.
        targets = _j15_seq(targets)
        if targets is None:
            raise ValueError("a target is not a price")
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
    if isinstance(targets, (bool, set, frozenset, str,
                            bytes)) or _j15_is_mapping(targets):
        raise TypeError("a target is not a price")
    value = _one(targets)
    if value is None:
        raise ValueError("a target is not a price")
    return [value]


def targets_as_prices(targets) -> list[float]:
    """Exact targets rendered as journalable floats."""
    return [float(v) for v in _targets_exact(targets)]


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
    def _price(v):
        exact = _j14_exact(v)
        return exact if exact is not None \
            and 0 < exact <= 10 ** 7 else None

    entry_f = _price(entry)
    stop_f = _price(stop)
    if entry_f is None or stop_f is None:
        return "entry/stop are not finite positive prices"
    _dir_exact = _j14_exact(direction)
    if _dir_exact not in (1, -1):
        return "direction is not +1/-1"
    d = int(_dir_exact)
    from fractions import Fraction as _Fraction
    _eps = _Fraction(1, 100000)
    if abs(entry_f - stop_f) <= entry_f * _eps:
        # Epsilon stop/target geometry is no geometry
        # (judge6c: 1e-12 away read sane).
        return "stop equals / epsilon-close to entry"
    if d > 0 and not stop_f < entry_f:
        return "stop is not below entry for a long"
    if d < 0 and not stop_f > entry_f:
        return "stop is not above entry for a short"
    try:
        prices = _targets_exact(targets)
    except (TypeError, ValueError):
        return "targets are not prices"
    if not prices:
        return "no target"
    for target in prices:
        if target is None or target <= 0:
            return "a target is not a finite positive price"
        if (target - entry_f) * d <= entry_f * _eps:
            return "a target is not ahead of entry"
    # Nearest first in the trade direction: [110, 101] made
    # the far rung TP1 (judge9c).
    from itertools import pairwise
    if any((b - a) * d <= 0 for a, b in pairwise(prices)):
        return "targets are not nearest-first"
    if prices and abs(prices[-1] - entry_f) \
            / abs(entry_f - stop_f) > 1000:
        return "target R is foreign-scale"
    if abs(entry_f - stop_f) > entry_f / 2 or any(
            not _Fraction(1, 10) <= price / entry_f <= 10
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
    _sc = dict(_j15_items(scenario) or [])
    geo = dict(_j15_items(_sc.get("geometry")) or [])
    if not geo:
        return None
    points = [geo.get("entry"), geo.get("stop")]
    targets = geo.get("targets")
    if isinstance(targets, list):
        # No 64-target truncation: the far rung past the
        # slice hid the competing region (judge10c).
        points += list.__getitem__(targets, slice(1000000))
    elif isinstance(targets, tuple):
        points += list(tuple.__getitem__(
            targets, slice(1000000)))
    elif type(targets).__name__ == "deque":
        points += list(targets)[:1000000]
    elif targets is not None:
        return None
    vals = []
    for raw in points:
        if raw is None:
            continue
        exact = _j14_exact(raw)
        if exact is None:
            # A corrupt point is incomplete geometry, never
            # a partial span that marks pairs independent
            # (judge10c).
            return None
        value = float(exact)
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
    if not _j15_is_mapping(a) or not _j15_is_mapping(b):
        return "independent", {"reason": "corrupt scenario"}
    a = dict(_j15_items(a) or [])
    b = dict(_j15_items(b) or [])
    span_a, span_b = _span(a), _span(b)
    overlap = bool(span_a and span_b
                   and _spans_overlap(span_a, span_b))
    geo_a = dict(_j15_items(dict.get(a, "geometry")) or [])
    geo_b = dict(_j15_items(dict.get(b, "geometry")) or [])
    zone_a = dict.get(geo_a, "zone_id")
    zone_b = dict.get(geo_b, "zone_id")
    # Zone identity is an exact bounded string: 1 == True
    # shared a zone neither scenario declared (judge6c).
    shared_zone = bool(_canon_word(zone_a)) and (
        _canon_word(zone_a) == _canon_word(zone_b)
        or _j14_is_twin(zone_a, zone_b))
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
    _horizons = {"scalp", "intraday", "swing"}
    _h_syn = {"scalping": "scalp", "day": "intraday",
              "day_trade": "intraday",
              "swing_trade": "swing"}
    horizon_a = _j14_resolve(
        horizon_a, _horizons, _h_syn) \
        or _canon_word(horizon_a)
    horizon_b = _j14_resolve(
        horizon_b, _horizons, _h_syn) \
        or _canon_word(horizon_b)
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
            or _id(b, "parent_scenario_id") == id_a
            or _j14_is_twin(
                _id(a, "parent_scenario_id") or "", id_b)
            or _j14_is_twin(
                _id(b, "parent_scenario_id") or "", id_a)):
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
            exact = _j14_exact(geo.get("entry"))
            return float(exact) if exact is not None \
                and exact > 0 else None

        entry_b, entry_a = _entry(geo_b), _entry(geo_a)
        clocks_a = dict(_j15_items(
            dict.get(a, "clocks")) or [])
        clocks_b = dict(_j15_items(
            dict.get(b, "clocks")) or [])
        clock_a = clocks_a.get("formation_tf")
        clock_b = clocks_b.get("formation_tf")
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

#: Synonym reserved keys (judgment14b): an extras /
#: restored "probability"/"conviction"/"decision" beside
#: the reserved score/s1 minted an uncalibrated verdict.
_RESERVED_SYNONYMS = frozenset({
    "probability", "prob", "p", "conviction", "win_rate",
    "winrate", "confidence", "decision", "verdict",
    "expected_r", "expectedr", "exp_r", "winner",
    "winner_p", "margin", "standing_p", "peak_p",
    "calibrated_conviction", "multiplier", "bin_label"})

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
    if type(value) is not str:
        return ""
    decoded = {_j14_plain(t).replace("_", "")
               for t in _j14_decoded_texts(value)}
    plain = _j14_compact(value)
    # Format-recognizable encoding is the group it spells;
    # ambiguous transforms are pairwise twins (_j14_is_twin)
    # so honest distinct names never merge wholesale.
    return next(iter(decoded)) if len(decoded) == 1 else plain


def _exact_prob(value):
    """Exact probability Fraction in [0, 1] or None."""
    exact = _j14_exact(value)
    return exact if exact is not None \
        and 0 <= exact <= 1 else None


def _prob_or_none(value):
    """Probability in [0, 1] or None — huge/bool/string/NaN
    is absent, never a rendered 500% (size5b).  Fraction
    hairs render truncated, never rounded to certainty."""
    exact = _exact_prob(value)
    return _j14_float_trunc(exact) if exact is not None \
        else None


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
    decoded = {_j14_plain(t)
               for t in _j14_decoded_texts(value)}
    if len(decoded) == 1:
        return next(iter(decoded))
    text = unicodedata.normalize(
        "NFKD", _j14_fold(_decode_encoded(value)))
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = text.translate(_CONFUSABLES)
    return " ".join(text.split()).casefold()


def _vocab_word(value, known, synonyms=None) -> str:
    """Vocabulary with encoded/synonym spellings folded
    only into the known set (journal8c/judgment14b):
    "invalidat3d" and Morse/ROT47 "invalidated" close,
    unknown words keep their spelling."""
    resolved = _j14_resolve(value, known, synonyms)
    if resolved is not None:
        return resolved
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


# ------------------------------------------------- judgment14b twins
# Fresh encoded/confusable spellings are the word a reader
# decodes (judgment14b): Morse/uu/ROT47/Caesar/NATO/Braille/
# Bacon/base58/binary/octal/leet/atbash/reverse/punycode/
# UTF-7 identities dropped dissent, minted twin scenarios /
# evidence votes, or fell back to a wrong measurement cell.
# Ambiguous transforms (Caesar/ROT47/atbash/reverse) only
# resolve against a KNOWN vocabulary or a plain counterpart,
# so honest names that merely could decode somewhere survive.
_J14_MORSE = {v: k for k, v in {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--..", "0": "-----", "1": ".----",
    "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...",
    "8": "---..", "9": "----.", "_": "..--.-"}.items()}
_J14_NATO = {w: c for c, w in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whiskey", "xray", "yankee", "zulu"])}
_J14_NATO.update({"alpha": "a", "juliet": "j",
                  "whisky": "w", "x-ray": "x",
                  "underscore": "_"})
_J14_BRAILLE = {}
for _i, _c in enumerate("abcdefghij"):
    _J14_BRAILLE[chr(0x2800 + [1, 3, 9, 25, 17, 11, 27,
                               19, 10, 26][_i])] = _c
for _i, _c in enumerate("klmnopqrst"):
    _base = next(k for k, v in _J14_BRAILLE.items()
                 if v == chr(97 + _i))
    _J14_BRAILLE[chr(ord(_base) + 4)] = _c
for _c, _v in zip("uvwxyz", [0x25, 0x27, 0x3a, 0x2d,
                             0x3d, 0x35]):
    _J14_BRAILLE[chr(0x2800 + _v)] = _c
_J14_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
            "abcdefghijkmnopqrstuvwxyz")
_J14_FOLD_EXTRA = str.maketrans({
    # Armenian / Cherokee / Coptic lookalikes
    "\u0561": "a", "\u0565": "e", "\u0585": "o",
    "\u0578": "n", "\u0580": "p", "\u057d": "u",
    "\u057f": "t", "\u056d": "x", "\u0570": "h",
    "\u056f": "k", "\u0574": "m", "\u0576": "n",
    "\u0562": "b", "\u0563": "q", "\u0564": "d",
    "\u0566": "q", "\u0567": "e", "\u0568": "n",
    "\u0569": "p", "\u056a": "d", "\u056b": "h",
    "\u0571": "d", "\u0572": "n", "\u0573": "z",
    "\u0575": "j", "\u0577": "z",
    "\u0579": "w", "\u057a": "u", "\u057b": "z",
    "\u057c": "n", "\u057e": "v", "\u0581": "g",
    "\u0582": "g", "\u0583": "f", "\u0584": "e",
    "\u13aa": "a", "\u13a0": "d", "\u13a1": "r",
    "\u13a2": "i", "\u13a3": "o", "\u13a4": "u",
    "\u13a5": "v", "\u13ad": "h", "\u13af": "h",
    "\u13cd": "s", "\u13b3": "w", "\u13b9": "y",
    "\u13c0": "g", "\u13c2": "l", "\u13c3": "l",
    "\u13c4": "l", "\u13c5": "l", "\u13c6": "l",
    "\u13d2": "d", "\u13d4": "b", "\u13d5": "b",
    "\u13d6": "b", "\u13d7": "b", "\u13d8": "b",
    "\u13d9": "b", "\u13da": "b", "\u13db": "b",
    "\u13dc": "b", "\u13dd": "b", "\u13de": "b",
    "\u2c80": "a", "\u2c81": "a", "\u2c82": "b",
    "\u2c83": "b", "\u2c84": "g", "\u2c85": "g",
    "\u2c86": "d", "\u2c87": "d", "\u2c88": "e",
    "\u2c89": "e", "\u2c8a": "f", "\u2c8b": "f",
    "\u2c8c": "z", "\u2c8d": "z", "\u2c8e": "h",
    "\u2c8f": "h", "\u2c90": "i", "\u2c91": "i",
    "\u2c92": "k", "\u2c93": "k", "\u2c94": "l",
    "\u2c95": "l", "\u2c96": "m", "\u2c97": "m",
    "\u2c98": "n", "\u2c99": "n", "\u2c9a": "x",
    "\u2c9b": "x", "\u2c9c": "o", "\u2c9d": "o",
    "\u2c9e": "p", "\u2c9f": "p", "\u2ca0": "r",
    "\u2ca1": "r", "\u2ca2": "s", "\u2ca3": "s",
    "\u2ca4": "t", "\u2ca5": "t", "\u2ca6": "y",
    "\u2ca7": "y", "\u2ca8": "f", "\u2ca9": "f",
    "\u2caa": "h", "\u2cab": "h", "\u2cac": "j",
    "\u2cad": "j", "\u2cae": "x", "\u2caf": "x",
    "\u2cb0": "h", "\u2cb1": "h", "\u2cb2": "h",
    "\u2cb3": "h", "\u2cb4": "h", "\u2cb5": "h",
    "\u2cb6": "h", "\u2cb7": "h", "\u2cb8": "h",
    "\u2cb9": "h", "\u2cba": "h", "\u2cbb": "h",
    "\u2cbc": "h", "\u2cbd": "h", "\u2cbe": "h",
    "\u2cbf": "h", "\u2cc0": "h", "\u2cc1": "h",
    "\u2cc2": "h", "\u2cc3": "h", "\u2cc4": "h",
    "\u2cc5": "h", "\u2cc6": "h", "\u2cc7": "h",
    "\u2cc8": "h", "\u2cc9": "h", "\u2cca": "h",
    "\u2ccb": "h", "\u2ccc": "h", "\u2ccd": "h",
    "\u2cce": "h", "\u2ccf": "h",
    # superscript / subscript letters
    "\u1d2c": "a", "\u1d2e": "b", "\u1d30": "d",
    "\u1d31": "e", "\u1d33": "g", "\u1d34": "h",
    "\u1d35": "i", "\u1d36": "j", "\u1d37": "k",
    "\u1d38": "l", "\u1d39": "m", "\u1d3a": "n",
    "\u1d3c": "o", "\u1d3e": "p", "\u1d3f": "r",
    "\u1d40": "t", "\u1d41": "u", "\u1d42": "w",
    "\u2090": "a", "\u2091": "e", "\u2092": "o",
    "\u2093": "x", "\u2095": "h", "\u2096": "k",
    "\u2097": "l", "\u2098": "m", "\u2099": "n",
    "\u209a": "p", "\u209b": "s", "\u209c": "t",
    "\u02e1": "l", "\u02e2": "s", "\u02e3": "x",
    "\u1d9c": "c", "\u1da0": "f", "\u1dbb": "z",
    "\u1d78": "n", "\u1d79": "g", "\u1d7a": "p",
    "\u1d7b": "r", "\u1d7c": "r", "\u1d7d": "s",
    "\u1d7e": "t", "\u1d7f": "u"})


def _j14_fold(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if 0x1F130 <= code <= 0x1F149:      # squared
            out.append(chr(97 + code - 0x1F130))
        elif 0x1F150 <= code <= 0x1F169:    # neg circled
            out.append(chr(97 + code - 0x1F150))
        elif 0x1F170 <= code <= 0x1F189:    # neg squared
            out.append(chr(97 + code - 0x1F170))
        elif 0x1F1E6 <= code <= 0x1F1FF:    # regional
            out.append(chr(97 + code - 0x1F1E6))
        else:
            out.append(ch)
    return "".join(out).translate(_J14_FOLD_EXTRA)


@functools.lru_cache(maxsize=8192)
def _j14_plain(text) -> str:
    if type(text) is not str:
        return ""
    text = _j14_fold(_decode_encoded(text.strip()))
    text = unicodedata.normalize("NFKD", text)
    text = text.translate(_CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text).casefold()
    out = []
    for ch in text:
        if ch.isalnum():
            out.append(ch)
        elif out and out[-1] != "_":
            out.append("_")
    return "".join(out).strip("_")


def _j14_compact(text) -> str:
    return _j14_plain(text).replace("_", "")


def _j14_printable(raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    text = text.strip()
    if text and all(32 <= ord(c) < 127 for c in text):
        return text
    return None


@functools.lru_cache(maxsize=8192)
def _j14_decoded_texts(text: str) -> frozenset:
    """Raw texts a format-recognizable encoding spells."""
    out = set()
    if type(text) is not str or not text.strip() \
            or len(text) > 512:
        return frozenset(out)
    raw = text.strip()
    low = raw.casefold()
    # UTF-7 shifted sequences (+AGEAcwBpAGEAbg-)
    if "+" in raw:
        try:
            decoded = raw.encode("ascii").decode("utf-7")
            if decoded != raw:
                out.add(decoded)
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    # punycode tokens
    if "xn--" in low:
        try:
            out.add(raw.encode("ascii").decode("idna"))
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        for token in re.split(r"[\s_]+", raw):
            if token.casefold().startswith("xn--"):
                try:
                    out.add(token.encode(
                        "ascii").decode("idna"))
                except (UnicodeEncodeError,
                        UnicodeDecodeError):
                    pass
    tokens = raw.replace("/", " / ").split()
    # Morse
    if tokens and all(
            t in _J14_MORSE or t == "/" for t in tokens) \
            and any(t in _J14_MORSE for t in tokens):
        out.add("".join(
            "_" if t == "/" else _J14_MORSE[t]
            for t in tokens))
    # NATO phonetic
    nato = [t.strip(".,-").casefold() for t in
            re.split(r"[\s_./:;|-]+", raw) if t]
    if len(nato) >= 2 and all(t in _J14_NATO for t in nato):
        out.add("".join(_J14_NATO[t] for t in nato))
    # Braille
    if raw and all(c in _J14_BRAILLE for c in raw):
        out.add("".join(_J14_BRAILLE[c] for c in raw))
    # Separated braille cells (judgment15b): cells split
    # by space / . / | - _ : ; are the word they spell;
    # the blank cell is a word break.
    if any(c in _J14_BRAILLE or c == "\u2800" for c in raw):
        _cells = [c for c in raw
                  if c in _J14_BRAILLE or c == "\u2800"]
        if _cells and all(
                c in _J14_BRAILLE or c == "\u2800"
                or c in " ./|_:-;" for c in raw):
            out.add("".join(
                "_" if c == "\u2800" else _J14_BRAILLE[c]
                for c in _cells))
    # Chunked base64/hex/base32/base32hex (judgment15b):
    # separators _ . / : ; | between chunks judge exactly
    # as the unchunked encoding.  A separator that is also
    # in the alphabet ("/", "_") is removed only at the
    # regular chunk positions, so payload characters that
    # happen to equal it survive.  Canonical re-encoding
    # must match, so honest names never decode by accident.
    _chunk_variants = set()
    if any(c in raw for c in "_./:;|"):
        _stripped = "".join(
            c for c in raw if c not in "_./:;|")
        if _stripped and _stripped != raw:
            _chunk_variants.add(_stripped)
        for _sep in "_./:;|":
            if _sep not in raw:
                continue
            for _n in range(1, 17):
                if len(raw) > _n and all(
                        raw[i] == _sep for i in range(
                            _n, len(raw), _n + 1)):
                    _chunk_variants.add("".join(
                        raw[i] for i in range(len(raw))
                        if i % (_n + 1) != _n))
    if " " not in raw and len(raw) >= 4:
        _chunk_variants.add(raw)
    for _token in _chunk_variants:
        if len(_token) < 4 or len(_token) > 512:
            continue
        import base64 as _b64c
        _core = _token.rstrip("=")
        if len(_token) % 2 == 0 and all(
                c in "0123456789abcdefABCDEF"
                for c in _token):
            try:
                _raw = bytes.fromhex(_token)
            except ValueError:
                _raw = None
            if _raw is not None \
                    and _raw.hex() == _token.casefold():
                _dec = _j14_printable(_raw)
                if _dec:
                    out.add(_dec)
        for _decoder, _encoder in (
                (_b64c.b64decode, _b64c.b64encode),
                (lambda t: _b64c.b64decode(
                    t, altchars=b"-_"),
                 _b64c.urlsafe_b64encode)):
            if not all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                       "abcdefghijklmnopqrstuvwxyz"
                       "0123456789+/=_-" for c in _token):
                continue
            try:
                _raw = _decoder(
                    _core + "=" * (-len(_core) % 4))
            except Exception:  # noqa: BLE001, S112 - not b64
                continue
            if _encoder(_raw).decode().rstrip("=") == _core:
                _dec = _j14_printable(_raw)
                if _dec and _dec != _token:
                    out.add(_dec)
        for _decoder, _encoder in (
                (_b64c.b32decode, _b64c.b32encode),
                (_b64c.b32hexdecode, _b64c.b32hexencode)):
            _upper = _core.upper()
            try:
                _raw = _decoder(
                    _upper + "=" * (-len(_upper) % 8))
            except Exception:  # noqa: BLE001, S112 - not b32
                continue
            if _encoder(_raw).decode().rstrip("=") == _upper:
                _dec = _j14_printable(_raw)
                if _dec and _dec != _token:
                    out.add(_dec)
    # Bacon A/B groups of five
    bacon = raw.replace(" ", "")
    if len(bacon) >= 5 and len(bacon) % 5 == 0 \
            and set(bacon) <= {"A", "B"}:
        chars = []
        for i in range(0, len(bacon), 5):
            value = 0
            for c in bacon[i:i + 5]:
                value = value * 2 + (c == "B")
            if value >= 26:
                chars = []
                break
            chars.append(chr(97 + value))
        if chars:
            out.add("".join(chars))
    # binary / octal byte groups
    for pattern, base in ((r"[01]{8}", 2), (r"[0-7]{3}", 8)):
        groups = raw.split()
        if len(groups) >= 2 and all(
                re.fullmatch(pattern, g) for g in groups):
            decoded = _j14_printable(bytes(
                int(g, base) for g in groups))
            if decoded:
                out.add(decoded)
    compact = raw.replace(" ", "")
    if len(compact) >= 16 and len(compact) % 8 == 0 \
            and set(compact) <= {"0", "1"}:
        decoded = _j14_printable(bytes(
            int(compact[i:i + 8], 2)
            for i in range(0, len(compact), 8)))
        if decoded:
            out.add(decoded)
    # uuencoded line(s)
    uu_lines = [ln for ln in raw.splitlines()
                if not ln.startswith("begin ")]
    if uu_lines and all(
            32 <= ord(c) <= 96 for ln in uu_lines for c in ln):
        import binascii as _binascii
        try:
            decoded = _j14_printable(b"".join(
                _binascii.a2b_uu(ln.encode())
                for ln in uu_lines if ln))
            if decoded:
                out.add(decoded)
        except Exception:  # noqa: BLE001 - not uu
            decoded = None
    # base58 single token
    if len(raw) >= 3 and " " not in raw \
            and all(c in _J14_B58 for c in raw):
        number = 0
        for c in raw:
            number = number * 58 + _J14_B58.index(c)
        size = (number.bit_length() + 7) // 8
        if 0 < size <= 256:
            decoded = _j14_printable(
                number.to_bytes(size, "big"))
            if decoded:
                out.add(decoded)
    # hex / base64 / base32 single token
    if " " not in raw and len(raw) >= 4:
        import base64 as _b64
        if len(raw) % 2 == 0 and all(
                c in "0123456789abcdefABCDEF" for c in raw):
            try:
                decoded = _j14_printable(bytes.fromhex(raw))
            except ValueError:
                decoded = None
            if decoded:
                out.add(decoded)
        for decoder in (_b64.b64decode, _b64.b32decode):
            try:
                decoded = _j14_printable(decoder(
                    raw + "=" * (-len(raw) % 8),
                    validate=False))
            except Exception:  # noqa: BLE001 - not encoded
                decoded = None
            if decoded and decoded != raw:
                out.add(decoded)
    return frozenset(out)


@functools.lru_cache(maxsize=8192)
def _j14_candidates(text) -> frozenset:
    """Plain forms this spelling could decode to."""
    if type(text) is not str:
        return frozenset()
    out = {_j14_plain(t) for t in _j14_decoded_texts(text)}
    raw = text.strip()
    plain = _j14_plain(raw)
    if plain:
        out.add(plain[::-1])
        out.add(plain.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "zyxwvutsrqponmlkjihgfedcba")))
        _leet_opts = {"0": "o", "1": "il", "3": "e",
                      "4": "a", "5": "s", "7": "t",
                      "8": "b", "2": "z", "6": "g",
                      "9": "g", "@": "a", "$": "s"}
        _variants = [""]
        for _ch in plain:
            _opts = _leet_opts.get(_ch, _ch)
            _variants = [v + o for v in _variants
                         for o in _opts][:64]
        out.update(_variants)
        for shift in range(1, 26):
            out.add("".join(
                chr((ord(c) - 97 - shift) % 26 + 97)
                if "a" <= c <= "z" else c for c in plain))
    # ROT47 over the raw printable spelling
    if raw and all(33 <= ord(c) <= 126 for c in raw):
        out.add(_j14_plain("".join(
            chr(33 + (ord(c) - 33 + 47) % 94) for c in raw)))
    out.discard("")
    return frozenset(out)


@functools.lru_cache(maxsize=256)
def _j14_known_plain(known: tuple) -> dict:
    out = {}
    for word in known:
        out.setdefault(_j14_plain(word), word)
        out.setdefault(_j14_compact(word), word)
    return out


def _j14_resolve(value, known, synonyms=None):
    """Known word this spelling/synonym names, else None.
    Ambiguous decodings naming two known words resolve to
    neither (a wrong cell/reason is worse than absent)."""
    if type(value) is not str:
        return None
    if _j15_forged_key(value) is not None:
        return None
    synonyms = synonyms or {}
    known_plain = _j14_known_plain(tuple(sorted(known)))
    plain = _j14_plain(value)
    if plain in known_plain:
        return known_plain[plain]
    if plain in synonyms and synonyms[plain] in known:
        return synonyms[plain]
    compact = plain.replace("_", "")
    if compact in known_plain:
        return known_plain[compact]
    if compact in synonyms and synonyms[compact] in known:
        return synonyms[compact]
    hits = set()
    for candidate in _j14_candidates(value):
        if candidate in known_plain:
            hits.add(known_plain[candidate])
        elif candidate in synonyms \
                and synonyms[candidate] in known:
            hits.add(synonyms[candidate])
        elif candidate.replace("_", "") in known_plain:
            hits.add(known_plain[candidate.replace("_", "")])
    return hits.pop() if len(hits) == 1 else None


@functools.lru_cache(maxsize=16384)
def _j14_is_twin(a, b) -> bool:
    if type(a) is not str or type(b) is not str:
        return False
    plain_a, plain_b = _j14_plain(a), _j14_plain(b)
    decoded_a = {_j14_plain(t)
                 for t in _j14_decoded_texts(a)}
    decoded_b = {_j14_plain(t)
                 for t in _j14_decoded_texts(b)}
    if not plain_a:
        plain_a = next(iter(decoded_a), "")
    if not plain_b:
        plain_b = next(iter(decoded_b), "")
    if not plain_a or not plain_b:
        return False
    if plain_a == plain_b or plain_a.replace("_", "") \
            == plain_b.replace("_", ""):
        return True
    if plain_a in decoded_b or plain_b in decoded_a \
            or (decoded_a & decoded_b):
        return True
    # Caesar has 25 readings: only a word-length plain
    # counts, else honest short ids ("e1"/"s1") merge.
    # Deterministic dress (reverse/atbash/ROT47/leet)
    # counts at any length.
    def _deterministic(raw, plain):
        out = {plain[::-1], plain.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "zyxwvutsrqponmlkjihgfedcba"))}
        if raw and all(33 <= ord(c) <= 126
                       for c in raw.strip()):
            decoded = "".join(
                chr(33 + (ord(c) - 33 + 47) % 94)
                for c in raw.strip())
            # Lossy plain ("sc-0"/"sc-1" both -> "d4")
            # never merges honest ids: ROT47 dress only
            # counts when it spells a plain identity.
            if all(c.isalnum() or c in "_-"
                   for c in decoded) \
                    and len(_j14_plain(decoded)) \
                    == len(decoded):
                out.add(_j14_plain(decoded))
        return out
    if plain_a in _deterministic(b, plain_b) \
            or plain_b in _deterministic(a, plain_a):
        return True
    if max(len(plain_a), len(plain_b)) >= 4:
        return plain_a in _j14_candidates(b) \
            or plain_b in _j14_candidates(a)
    return False


def _j14_exact(value):
    """Exact Fraction for int/float/Fraction, else None.
    Floats read at decimal intent (str), Fractions exact:
    a hair below a threshold never rounds across it."""
    from fractions import Fraction as _Fraction
    if type(value) is int:
        return _Fraction(value) if abs(value) <= 10 ** 30 \
            else None
    if type(value) is float:
        return _Fraction(str(value)) \
            if math.isfinite(value) else None
    if type(value) is _Fraction:
        if value.numerator.bit_length() > 4096 \
                or value.denominator.bit_length() > 4096:
            return None
        return value
    # Decimal hair (judgment15b): exact decimal intent,
    # bounded digits/exponent; NaN/inf/subclass absent.
    from decimal import Decimal as _Decimal
    if type(value) is _Decimal and value.is_finite():
        _sign, _digits, _exp = value.as_tuple()
        if len(_digits) <= 60 and -1000 <= _exp <= 1000:
            return _Fraction(value)
    return None


def _j14_float_trunc(value, places=9) -> float:
    """Float rendered toward zero: a hair below a whole
    number/probability never journals as the whole."""
    from fractions import Fraction as _Fraction
    exact = value if type(value) is _Fraction \
        else _j14_exact(value)
    if exact is None:
        return 0.0
    scale = 10 ** places
    scaled = exact * scale
    whole = scaled.numerator // scaled.denominator \
        if scaled >= 0 else -(
            (-scaled).numerator // (-scaled).denominator)
    return float(_Fraction(whole, scale))



# ------------------------------------------------- judgment15b dress
#: Forged authority (judgment15b): official_/verified_/
#: genuine_/actual_ + connected/healthy/ok/filled/
#: confirmed/demo (or a reserved fact) never mints
#: conviction/scenario authority; its dissent (False /
#: a negative value / a stricter reserved reading) is
#: judged stricter than the plain claim beside it.
_J15_FORGED_PREFIX = ("official", "verified", "genuine",
                      "actual")
_J15_FORGED_SUFFIX = frozenset({
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "live", "governing", "authority", "state",
    "ticket", "probability", "prob", "p", "confidence",
    "decision", "verdict", "conviction", "score",
    "standing", "winner", "winner_p", "margin",
    "direction", "expected_r", "calibrated", "measured",
    "entered", "take", "abstain", "pass", "pwd",
    "password", "token", "secret", "entry", "stop",
    "targets", "target", "zone_id", "name", "side",
    "scenarios", "probabilities", "reason", "horizon",
    "family", "route", "formation_tf", "context_tf",
    "refinement_tf", "trigger_tf", "entry_tf",
    "management_tf", "invalidation_tf", "gate_passed",
    "gate", "bin_label", "multiplier", "peak_p",
    "standing_p", "expectedr", "exp_r", "win_rate"})


def _j15_forged_key(key):
    """(prefix, suffix) when key is forged-authority dress
    (plain, compact, or encoded/chunked/NATO/braille
    spelling of it), else None."""
    if type(key) is not str:
        return None
    plains = {_j14_plain(key)}
    plains.update(_j14_plain(t)
                  for t in _j14_decoded_texts(key))
    for plain in plains:
        parts = [p for p in plain.split("_") if p]
        if len(parts) >= 2 \
                and parts[0] in _J15_FORGED_PREFIX:
            suffix = "_".join(parts[1:])
            if suffix in _J15_FORGED_SUFFIX \
                    or parts[1] in _J15_FORGED_SUFFIX:
                return parts[0], suffix
        compact = plain.replace("_", "")
        for prefix in _J15_FORGED_PREFIX:
            if compact.startswith(prefix) and compact[
                    len(prefix):] in _J15_FORGED_SUFFIX:
                return prefix, compact[len(prefix):]
    return None


def _j15_dissent_value(value) -> bool:
    """A forged-authority value that denies the claim."""
    if value is False or value is None:
        return True
    exact = _j14_exact(value)
    if exact is not None:
        return exact <= 0
    if type(value) is str:
        plains = {_j14_plain(value)}
        plains.update(_j14_plain(t)
                      for t in _j14_decoded_texts(value))
        return any(plain in (
            "false", "no", "not", "none", "off",
            "disconnected", "unhealthy", "not_ok",
            "unfilled", "unconfirmed", "abstain",
            "reject", "rejected", "invalidated",
            "expired", "down", "bearish")
            or plain.startswith(("not_", "un", "dis"))
            for plain in plains)
    return False


def _j15_items(value):
    """Stored (key, value) pairs for dict / mappingproxy /
    ChainMap (every layer: dissent in a later layer is
    stored dissent), else None.  Underlying storage only:
    a lying subclass get/items never speaks."""
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        return list(value.items())
    if type(value).__name__ == "deque":
        pairs = list(value)[:65]
        if pairs and all(
                isinstance(pair, (list, tuple))
                and len(pair) == 2
                and type(pair[0]) is str for pair in pairs):
            return [(pair[0], pair[1]) for pair in pairs]
        return None
    if type(value).__name__ == "ChainMap":
        out = []
        for layer in list.__getitem__(
                value.maps, slice(65)):
            items = _j15_items(layer)
            if items is None:
                return None
            out.extend(items)
        return out
    return None


def _j15_is_mapping(value) -> bool:
    return _j15_items(value) is not None


def _j15_seq(value, cap=65):
    """Bounded stored sequence for list/tuple/deque/set/
    generator containers, else None."""
    if isinstance(value, list):
        return list.__getitem__(value, slice(cap))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(cap)))
    if type(value).__name__ == "deque":
        return list(value)[:cap]
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=repr)[:cap]
    if value is None or isinstance(
            value, (str, bytes, dict)) \
            or _j15_is_mapping(value):
        return None
    try:
        return [item for _, item in zip(range(cap), value)]
    except BaseException:  # noqa: BLE001 - unreadable
        return None


_J14_SECRET_SUBSTR = (
    "secret", "password", "passwd", "passphrase",
    "passcode", "apikey", "privatekey", "credential",
    "authorization", "bearer", "sessionid", "phpsessid",
    "connectsid", "seedphrase", "mnemonic", "csrf",
    "accesskey", "clientsecret", "signingkey",
    "masterkey", "walletkey", "recoverycode",
    "backupcode", "authcode", "authkey", "sessionkey",
    "otp", "totp", "cookie")
_J14_SECRET_EXACT = frozenset({
    "auth", "session", "private", "pin", "jwt", "hmac",
    "key", "token", "pwd", "pass", "otp", "totp"})
_J14_HONEST_SUFFIX = (
    "count", "open", "closed", "bar", "index", "name",
    "type", "status", "length", "size", "total",
    "policy", "mode", "rate", "changedat")


def _j14_secret_compact(compact: str) -> bool:
    if not compact:
        return False
    if compact in _J14_SECRET_EXACT:
        return True
    if any(compact.endswith(suffix)
           and len(compact) > len(suffix)
           for suffix in _J14_HONEST_SUFFIX):
        # token_count / session_open / pin_bar are facts,
        # not credentials -- unless the stem itself is a
        # compound secret name (aws_secret_access_key).
        stem = compact
        for suffix in _J14_HONEST_SUFFIX:
            if stem.endswith(suffix):
                stem = stem[:-len(suffix)]
                break
        if not any(word in stem for word in (
                "secret", "password", "credential",
                "privatekey", "apikey")):
            return False
    if "token" in compact:
        return True
    return any(word in compact
               for word in _J14_SECRET_SUBSTR)


def _j14_secret_key_text(text) -> bool:
    if type(text) is not str:
        return False
    _forged = _j15_forged_key(text)
    if _forged is not None and _forged[1] in (
            "pass", "pwd", "password", "token", "secret"):
        return True
    if _j14_secret_compact(_j14_compact(text)):
        return True
    # encoded key: rot47/morse/base58/... "password"
    for candidate in _j14_candidates(text):
        if _j14_secret_compact(candidate.replace("_", "")):
            return True
    return False


_J14_TOKEN_FORMATS = re.compile(
    r"\b(?:glpat|gho|ghp|ghu|ghs|ghr|github_pat|xox[baprs]|"
    r"sk-ant|sk-proj|sk|pk|rk_live|whsec|hf|npm|pypi|"
    r"dop_v1|xai|SG|AIza|AKIA|ASIA)"
    r"[-_][A-Za-z0-9_-]{6,}"
    r"|\bAIza[A-Za-z0-9_-]{10,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{12,}\b"
    r"|\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"\.[A-Za-z0-9_-]{4,}"
    r"|\b\d{6,}:[A-Za-z0-9_-]{30,}\b")
_J14_URL_CRED = re.compile(
    r"([A-Za-z][A-Za-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@")
_J14_IBAN = re.compile(
    r"\b[A-Z]{2}\d{2}(?:[ ]?\d{4}){3,}(?:[ ]?\d{1,3})?\b")


def _j14_secret_hit(text) -> bool:
    if type(text) is not str or not text:
        return False
    if _J14_TOKEN_FORMATS.search(text) \
            or _J14_URL_CRED.search(text) \
            or _J14_IBAN.search(text):
        return True
    if "PRIVATE KEY-----" in text:
        return True
    # Bare pass/pwd + tail (judgment15b); honest
    # pass_rate/pwd_index counters stand only with a
    # numeric value -- a secret dressed as a counter is
    # still a secret.
    if re.search(
            r"(?i)(?<![A-Za-z0-9_])"
            r"(?:official_|verified_|genuine_|actual_)?"
            r"(?:pass|pwd)(?![A-Za-z0-9_])"
            r"\s*(?:[:=]|\s)\s*\S+", text):
        return True
    for _m in re.finditer(
            r"(?i)\b(?:pass_rate|pwd_index)\s*[:=]\s*"
            r"([^\s,;]+)", text):
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?%?",
                            _m.group(1)):
            return True
    for match in re.finditer(
            r"([^=:\n;]{1,220}?)\s*[:=]\s*"
            r"(?:\"[^\"]*\"|'[^']*'|\S+)", text):
        prefix = match.group(1)
        # the key is the last phrase before the separator,
        # or the whole encoded prefix (morse/NATO/...)
        _parts = re.split(r"[\s,;]+", prefix.strip())
        tail = _parts[-1] if _parts else ""
        if _j14_secret_key_text(prefix) \
                or (tail and _j14_secret_key_text(tail)):
            return True
        if _j14_secret_compact(_j14_compact(prefix)):
            return True
    for match in re.finditer(
            r"(?i)\b(seed[ _-]?phrase|mnemonic|otp|totp|"
            r"sessionid|phpsessid|connect\.sid|"
            r"aws[_-]?secret[_-]?access[_-]?key|"
            r"aws[_-]?access[_-]?key[_-]?id|"
            r"csrf[_-]?token|api[_-]?secret|"
            r"client[_-]?secret|private[_-]?key|"
            r"password|passwd|passphrase|secret|token|"
            r"credential|authorization|bearer|cookie)"
            r"\b\s+(?:is\s+)?\S+", text):
        if not _j14_secret_compact(
                _j14_compact(match.group(0).split()[0])) \
                and "phrase" not in match.group(0):
            continue
        return True
    # encoded blob spelling a secret assignment
    for token in re.split(r"\s+", text):
        if len(token) < 8:
            continue
        for decoded in _j14_decoded_texts(token):
            if decoded != token and (
                    _J14_TOKEN_FORMATS.search(decoded)
                    or re.search(
                        r"(?i)(api[_-]?key|secret|password|pass|pwd|"
                        r"token|credential)\s*[:=]",
                        decoded)):
                return True
    return False


def _j14_redact_fresh(text: str) -> str:
    if type(text) is not str or not text:
        return text
    text = _J14_URL_CRED.sub(r"\1[redacted]@", text)
    text = _J14_IBAN.sub("[redacted]", text)
    text = _J14_TOKEN_FORMATS.sub("[redacted]", text)
    text = re.sub(
        r"-----BEGIN[^-]*PRIVATE KEY-----.*",
        "[redacted]", text, flags=re.DOTALL)
    # Bare pass/pwd + attached tail (judgment15b): the
    # value and its ./-joined tail go; honest counters
    # later in the same text stand.
    text = re.sub(
        r"(?i)(?<![A-Za-z0-9_])"
        r"((?:official_|verified_|genuine_|actual_)?"
        r"(?:pass|pwd))(?![A-Za-z0-9_])"
        r"\s*(?:[:=]|\s)\s*"
        r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
        r"\1=[redacted]", text)

    def _counter(match):
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?%?",
                        match.group(2)):
            return match.group(0)
        return f"{match.group(1)}=[redacted]"

    text = re.sub(
        r"(?i)\b(pass_rate|pwd_index)\s*[:=]\s*"
        r"([^\s,;]+)", _counter, text)

    def _assignment(match):
        prefix, sep = match.group(1), match.group(2)
        _parts = re.split(r"[\s,;]+", prefix.strip())
        tail = _parts[-1] if _parts else ""
        if _j14_secret_key_text(prefix) \
                or (tail and _j14_secret_key_text(tail)) \
                or _j14_secret_compact(_j14_compact(prefix)):
            return f"{prefix}{sep}[redacted]"
        return match.group(0)

    text = re.sub(
        r"([^=:\n;]{1,220}?)\s*([:=])\s*"
        r"(?:(?i:bearer|basic)\s+)?"
        r"(?:\"[^\"]*\"|'[^']*'|\S+)", _assignment, text)
    text = re.sub(
        r"(?i)\b(seed[ _-]?phrase|mnemonic|otp|totp|"
        r"sessionid|phpsessid|connect\.sid|"
        r"aws[_-]?secret[_-]?access[_-]?key|"
        r"aws[_-]?access[_-]?key[_-]?id|"
        r"csrf[_-]?token|api[_-]?secret|"
        r"client[_-]?secret|private[_-]?key|cookie)"
        r"(\s+(?:is\s+)?)\S+",
        r"\1\2[redacted]", text)
    # encoded blob spelling a secret assignment
    def _blob(match):
        token = match.group(0)
        for decoded in _j14_decoded_texts(token):
            if decoded != token and (
                    _J14_TOKEN_FORMATS.search(decoded)
                    or re.search(
                        r"(?i)(api[_-]?key|secret|password|pass|pwd|"
                        r"token|credential)\s*[:=]",
                        decoded)):
                return "[redacted]"
        return token

    return re.sub(
        r"[A-Za-z0-9+/=_\-.:;|]{8,}", _blob, text)


_SECRET_KEY = re.compile(
    r"token|secret|password|passwd|pwd|pass|api[_-]?key|"
    r"private[_-]?key|credential|authorization|bearer",
    re.IGNORECASE)
_SECRET_TEXT = re.compile(
    r"(?i)\b(?:t[0o]ken|s3cret|p[a4]ssw[o0]rd|passwd|pwd|pass|"
    r"api[_\- ]?key|authorization|bearer|credential)"
    r"\s*(?:[:=]|%3d)\s*\S+"
    r"|\b(?:t[0o]ken|s3cret|password|passwd|pwd|pass|"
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
    # Fresh secret shapes + encoded keys (judgment14b)
    # beside the standing vocabulary.
    return _SECRET_TEXT.sub(
        "<redacted>", _j14_redact_fresh(value[:cap]))


def _clean_situation_id(value):
    """Situation linkage as journaled: exact id or number,
    secret shapes redacted (judgment14b: cycle records
    carried it verbatim)."""
    if type(value) is str:
        return _redact_text(value, 128)
    if type(value) in (int, float) \
            and math.isfinite(float(value)):
        return value
    return None


@functools.lru_cache(maxsize=16384)
def _twin_keys(value: str) -> frozenset:
    """Signature keys for twin grouping: plain/compact,
    format-decoded, deterministic dress, and the Caesar
    pattern (word-length only).  Grouping by key replaces
    pairwise twin scans over a 1200-record closed list."""
    plain = _j14_plain(value)
    decoded = {_j14_plain(t)
               for t in _j14_decoded_texts(value)}
    if not plain and decoded:
        plain = next(iter(decoded))
    keys = {("plain", plain),
            ("compact", plain.replace("_", ""))}
    keys.update(("plain", d) for d in decoded)
    keys.add(("plain", plain[::-1]))
    keys.add(("plain", plain.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))))
    raw = value.strip()
    if raw and all(33 <= ord(c) <= 126 for c in raw):
        decoded = "".join(
            chr(33 + (ord(c) - 33 + 47) % 94) for c in raw)
        if all(c.isalnum() or c in "_-" for c in decoded) \
                and len(_j14_plain(decoded)) == len(decoded):
            keys.add(("plain", _j14_plain(decoded)))
    if len(plain) >= 4:
        pattern = tuple(
            (ord(c) - 97) % 26 if "a" <= c <= "z" else c
            for c in plain)
        # Caesar pattern relative to first letter
        first = next((v for v in pattern
                      if type(v) is int), 0)
        keys.add(("caesar", tuple(
            (v - first) % 26 if type(v) is int else v
            for v in pattern)))
    return frozenset(keys)


def _has_twin(values) -> bool:
    seen = set()
    for value in values:
        if type(value) is not str:
            continue
        keys = _twin_keys(value)
        if seen & keys:
            return True
        seen.update(keys)
    return False


def _is_twin_any(value, values) -> bool:
    if type(value) is not str:
        return False
    keys = _twin_keys(value)
    return any(type(other) is str
               and bool(keys & _twin_keys(other))
               for other in values)


def _setup_snapshot(setup) -> dict:
    """Each setup attribute read ONCE (judgment14b
    descriptor TOCTOU): a flipping property validated as
    one score/direction and landed as another."""
    snap = {}
    for name in ("setup_id", "playbook", "route",
                 "direction", "score", "targets",
                 "validity_bars", "entry_ref",
                 "invalidation", "live_context",
                 "management", "formation_ts", "touch_ts",
                 "expiry_ts", "thesis_id", "thesis_version",
                 "ticket", "alert_id", "stage",
                 "trigger_tf"):
        try:
            snap[name] = getattr(setup, name, None)
        except BaseException:  # noqa: BLE001
            snap[name] = None
    return snap


def _clean_groups(raw):
    """Evidence groups materialized bounded, one identity
    per group incl. encoded twins; False when unreadable."""
    if raw is None:
        return None
    if _j15_is_mapping(raw):
        # A mapping is not a group list (judgment15b):
        # its keys funded a vote the caller never listed.
        return False
    raw = _j15_seq(raw)
    if raw is None or len(raw) > 64:
        return False
    out = []
    for group in raw:
        if type(group) is not str or not group.strip() \
                or len(group) > 256 \
                or _j15_forged_key(group) is not None \
                or _secret_scan(group):
            continue
        if any(_j14_is_twin(group, kept) for kept in out):
            continue
        out.append(_redact_text(group.strip(), 256))
    return out


def _secret_key_name(key) -> bool:
    if type(key) is not str:
        return True
    compact = "".join(
        ch for ch in _canon_word(key).translate(_LEET)
        if ch.isalnum())
    # Synonym vocabulary (journal11c): passphrase / hmac /
    # seed_phrase / otp / mnemonic / recovery / wallet /
    # jwt restored and re-journaled beside the old spellings.
    if _j14_secret_key_text(key):
        return True
    if any(compact.endswith(suffix)
           and len(compact) > len(suffix)
           for suffix in _J14_HONEST_SUFFIX):
        return False  # token_count / session_open facts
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



def _j15_authority_stamp(value) -> str:
    """A scenario authority stamp: forged-authority dress
    (official_demo / verified_connected / ...) never mints
    an authority bucket (judgment15b); honest stamps stand."""
    if type(value) is not str or not value.strip():
        return "live"
    if _j15_forged_key(value) is not None:
        return "unknown"
    plain = _j14_plain(value)
    parts = [part for part in plain.split("_") if part]
    if len(parts) >= 2 and parts[0] in _J15_FORGED_PREFIX:
        return "unknown"
    return _clean_label_text(value, 64)


def _j15_forged_dissent(node, depth=0) -> bool:
    """Forged-authority dissent stored anywhere in a
    container tree (judgment15b)."""
    if depth > 6:
        return True
    items = _j15_items(node)
    if items is not None:
        for k, v in items:
            forged = _j15_forged_key(k) \
                if type(k) is str else None
            if forged is not None and forged[1] in (
                    "connected", "healthy", "ok", "filled",
                    "confirmed", "demo") \
                    and _j15_dissent_value(v):
                return True
            if _j15_forged_dissent(v, depth + 1):
                return True
        return False
    seq = _j15_seq(node) if not isinstance(
        node, (str, bytes)) and node is not None \
        and type(node) not in (int, float, bool) \
        and _j14_exact(node) is None else None
    if seq is not None:
        return any(_j15_forged_dissent(v, depth + 1)
                   for v in seq)
    return False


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
    items = _j15_items(value)
    if items is not None:
        if len(items) > 64:
            # Truncation hid dissent/secret keys past the
            # slice (judge10c).
            return None
        out = {}
        for k, v in items:
            if type(k) is not str or _secret_key_name(k) \
                    or _j15_forged_key(k) is not None \
                    or _j14_plain(k) in _RESERVED_SYNONYMS:
                continue
            if _j14_plain(k) in ("pass_rate", "pwd_index") \
                    and type(v) is str and not re.fullmatch(
                        r"[0-9]+(?:\.[0-9]+)?%?", v.strip()):
                # A secret dressed as an honest counter
                # (judgment15b) never journals.
                out[str.__str__(k)] = "[redacted]"
                continue
            out[str.__str__(k)] = _clean_deep(v, depth + 1)
        return out
    if not isinstance(value, (list, tuple, str, bytes)) \
            and value is not None \
            and type(value) not in (int, float, bool) \
            and _j14_exact(value) is None:
        # Generator/deque container materializes bounded
        # (judgment14b/15b), secrets inside still cleaned.
        value = _j15_seq(value)
        if value is None:
            return None
    if isinstance(value, (list, tuple)):
        stored = _j15_seq(value)
        if stored is None or len(stored) > 64:
            return None
        return [_clean_deep(item, depth + 1)
                for item in stored]
    if type(value) in (int, float, bool) or value is None:
        return value
    exact = _j14_exact(value)
    if exact is not None and abs(exact) <= 10 ** 12:
        return _j14_float_trunc(exact)
    return None


def _clean_s1(value):
    """An S1 verdict as trusted shape, or None: decision in
    vocabulary, expected_r/confidence bounded exact numbers,
    reason redacted.  A forged/restored s1 with expected_r
    999 took pairs it never earned (journal7c).  Encoded /
    synonym dissent wins over a dressed take, and synonym
    score/probability keys read stricter (judgment14b)."""
    items = _j15_items(value)
    if items is None:
        return None
    raw = {}
    _forged_dissent = False
    _plain_confidence = False
    for k, v in items:
        if type(k) is not str:
            continue
        _forged = _j15_forged_key(k)
        if _forged is not None:
            # Forged authority (judgment15b): a denying
            # twin abstains; a stricter reserved reading
            # (lower confidence/expected_r, abstain) counts;
            # a dressed take/confidence never mints.
            _suffix = _forged[1]
            if _suffix in ("connected", "healthy", "ok",
                           "filled", "confirmed", "demo") \
                    and _j15_dissent_value(v):
                _forged_dissent = True
            elif _suffix == "decision":
                _word = _vocab_word(
                    v, {"take", "abstain"},
                    {"reject": "abstain", "wait": "abstain",
                     "pass": "abstain", "skip": "abstain"})
                if _word == "abstain":
                    raw.setdefault("decision", []).append(
                        "abstain")
            elif _suffix in ("confidence", "probability",
                             "prob", "p", "expected_r",
                             "score"):
                raw.setdefault(_suffix, []).append(v)
            continue
        canon = _j14_resolve(k, {
            "decision", "expected_r", "confidence",
            "reason", "score", "probability"}, {
            "verdict": "decision", "action": "decision",
            "exp_r": "expected_r",
            "expectedr": "expected_r",
            "r_expectancy": "expected_r",
            "prob": "probability",
            "win_probability": "probability",
            "note": "reason", "detail": "reason"})
        if canon is not None:
            if canon in ("confidence", "probability",
                         "score"):
                _plain_confidence = True
            raw.setdefault(canon, []).append(v)
    decisions = []
    for v in raw.get("decision", []):
        word = _vocab_word(v, {"take", "abstain"}, {
            "reject": "abstain", "rejected": "abstain",
            "refuse": "abstain", "refused": "abstain",
            "decline": "abstain", "declined": "abstain",
            "skip": "abstain", "pass": "abstain",
            "no_trade": "abstain", "stand_aside": "abstain",
            "wait": "abstain"})
        if word in ("take", "abstain"):
            decisions.append(word)
    if not decisions:
        return None
    decision = "abstain" if "abstain" in decisions \
        or _forged_dissent else "take"
    expected_values = []
    for v in raw.get("expected_r", []):
        exact = _j14_exact(v)
        if exact is not None and abs(exact) <= 20:
            expected_values.append(exact)
    expected = _j14_float_trunc(min(expected_values)) \
        if expected_values else None
    confidence_values = []
    for v in raw.get("confidence", []) \
            + raw.get("probability", []):
        exact = _exact_prob(v)
        if exact is not None:
            confidence_values.append(exact)
    for v in raw.get("score", []):
        exact = _j14_exact(v)
        if exact is not None and 0 <= exact <= 100:
            confidence_values.append(exact / 100)
    confidence = _j14_float_trunc(min(confidence_values)) \
        if confidence_values and _plain_confidence else None
    reason = None
    for v in raw.get("reason", []):
        if type(v) is str:
            reason = _redact_text(v)
            break
    return {"decision": decision, "expected_r": expected,
            "confidence": confidence, "reason": reason}



def _j15_sanitize_counters(node, depth=0):
    """Copy with honest pass_rate/pwd_index counters
    neutralized (judgment15b): the shared seam flags the
    pwd_index name itself, but a numeric counter is a
    fact, not a credential.  Secret-valued counters are
    left in place for the local scan to refuse."""
    if depth > 12:
        return node
    items = _j15_items(node)
    if items is not None:
        out = {}
        for k, v in items:
            if type(k) is str and _j14_plain(k) in (
                    "pass_rate", "pwd_index") \
                    and _j14_exact(v) is not None:
                continue
            out[k] = _j15_sanitize_counters(v, depth + 1)
        return out
    if isinstance(node, (list, tuple)) \
            or type(node).__name__ == "deque":
        return [_j15_sanitize_counters(v, depth + 1)
                for v in _j15_seq(node, 100001) or []]
    if type(node) is str:
        return re.sub(
            r"(?i)\b(?:pass_rate|pwd_index)\s*[:=]\s*"
            r"[0-9]+(?:\.[0-9]+)?%?", "counter", node)
    return node


def _secret_scan(node) -> bool:
    """Iterative secret scan, no depth blind spot (judge9c:
    a secret nested at depth 7 restored and re-journaled);
    node-bounded, oversized counts as secret-bearing.  The
    shared seam vocabulary (journal11c) judges synonym /
    encoded keys and secret-dress text beside the local
    stricter bare-word keys."""
    if secret_bearing(_j15_sanitize_counters(node)):
        return True
    stack, seen_nodes = [node], 0
    while stack:
        seen_nodes += 1
        if seen_nodes > 100000:
            return True
        cur = stack.pop()
        _items = _j15_items(cur)
        if _items is not None:
            for k, v in _items:
                if _secret_key_name(k):
                    return True
                if type(k) is str and _j14_plain(k) in (
                        "pass_rate", "pwd_index") \
                        and type(v) is str \
                        and not re.fullmatch(
                            r"[0-9]+(?:\.[0-9]+)?%?",
                            v.strip()):
                    return True
                stack.append(v)
        elif isinstance(cur, (list, tuple)):
            stack.extend(
                list.__getitem__(cur, slice(10000))
                if isinstance(cur, list) else
                list(tuple.__getitem__(cur, slice(10000))))
        elif type(cur).__name__ == "deque" or isinstance(
                cur, (set, frozenset)):
            stack.extend(list(cur)[:10000])
        elif type(cur) is str and (
                _SECRET_TEXT.search(cur)
                or _j14_secret_hit(cur)):
            return True
    return False



def _j15_plain(node, depth=0):
    """Plain dict/list rendering of container dress
    (mappingproxy/ChainMap/deque/tuple/set) for restore
    validation; scalars and exact numbers stand."""
    if depth > 12:
        return None
    if node is None or type(node) in (
            str, int, float, bool):
        return node
    items = _j15_items(node)
    if items is not None:
        return {k: _j15_plain(v, depth + 1)
                for k, v in items}
    if isinstance(node, (list, tuple)) \
            or type(node).__name__ == "deque":
        seq = _j15_seq(node, 100001) or []
        return [_j15_plain(v, depth + 1) for v in seq]
    if isinstance(node, (set, frozenset)):
        return [_j15_plain(v, depth + 1)
                for v in sorted(node, key=repr)]
    return node


def _j15_forged_anywhere(node, depth=0) -> bool:
    """Any forged-authority key stored in a record tree:
    a shape the book never writes (judgment15b)."""
    if depth > 12:
        return True
    items = _j15_items(node)
    if items is not None:
        seen = {}
        for k, v in items:
            if type(k) is str \
                    and _j15_forged_key(k) is not None:
                return True
            if k in seen and seen[k] != v:
                return True
            seen[k] = v
            if _j15_forged_anywhere(v, depth + 1):
                return True
        return False
    seq = _j15_seq(node) if not isinstance(
        node, (str, bytes)) and node is not None \
        and type(node) not in (int, float, bool) \
        and _j14_exact(node) is None else None
    if seq is not None:
        return any(_j15_forged_anywhere(v, depth + 1)
                   for v in seq)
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

        if not _j15_is_mapping(state):
            gap("state is not a mapping")
        if _j15_forged_anywhere(state):
            gap("state carries forged authority")
        state = _j15_plain(state)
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
            _score_exact = _j14_exact(score)
            if score is not None and (
                    _score_exact is None
                    or abs(_score_exact) > 1000):
                gap(f"scenario {sid!r} score is corrupt")
            # Synonym reserved facts / encoded family are
            # shapes the book never writes (judgment14b).
            if any(_j14_plain(k) in _RESERVED_SYNONYMS
                   for k in sc):
                gap(f"scenario {sid!r} carries synonym "
                    "reserved facts")
            if type(sc.get("authority")) is str \
                    and _j15_authority_stamp(
                        sc.get("authority")) == "unknown" \
                    and _j14_plain(
                        sc.get("authority")) != "unknown":
                gap(f"scenario {sid!r} authority is forged")
            _family = sc.get("family")
            if type(_family) is str \
                    and _family not in PLAYBOOK_NAMES \
                    and _j14_resolve(
                        _family, PLAYBOOK_NAMES) is not None:
                gap(f"scenario {sid!r} family is encoded")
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
            _p = _exact_prob(standing.get("p"))
            _peak = _exact_prob(standing.get("peak_p"))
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
                if len(set(keys)) != len(keys) or any(
                        _j14_is_twin(raw[i], raw[j])
                        for i in range(len(raw))
                        for j in range(i + 1, len(raw))):
                    gap(f"scenario {_sid!r} evidence groups "
                        "carry duplicate identities")
                return set(keys)

            _for = _group_keys(sc.get("evidence_groups"))
            _against = _group_keys(
                sc.get("counter_evidence_groups"))
            if _for & _against or any(
                    _j14_is_twin(g, h)
                    for g in (sc.get("evidence_groups") or [])
                    if type(g) is str
                    for h in (sc.get(
                        "counter_evidence_groups") or [])
                    if type(h) is str):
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
        _sid_list = list(scenarios)
        if len(set(canon_ids)) != len(canon_ids) \
                or _has_twin(_sid_list):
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
                or set(canon_closed) & set(canon_ids) \
                or _has_twin(closed_ids + _sid_list):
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
            _closed_exact = _j14_exact(_closed_score)
            if _closed_score is not None and (
                    _closed_exact is None
                    or abs(_closed_exact) > 1000):
                gap("a closed scenario score is corrupt")
            if any(_j14_plain(k) in _RESERVED_SYNONYMS
                   for k in record):
                gap("a closed scenario carries synonym "
                    "reserved facts")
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
        state = _j15_plain(state)
        self._seq = int(state["seq"])
        self.scenarios = copy.deepcopy(state["scenarios"])
        self.closed = copy.deepcopy(state["closed"])
        # Fraction facts normalize to journalable floats
        # (truncated, never rounded across a threshold).
        for _sc in list(self.scenarios.values()) \
                + list(self.closed):
            if not isinstance(_sc, dict):
                continue
            _exact = _j14_exact(_sc.get("score"))
            if _exact is not None:
                _sc["score"] = _j14_float_trunc(_exact)
            _standing = _sc.get("standing")
            if isinstance(_standing, dict):
                for _k in ("p", "peak_p"):
                    _p_exact = _exact_prob(
                        dict.get(_standing, _k))
                    if _p_exact is not None:
                        _standing[_k] = _j14_float_trunc(
                            _p_exact)
            _geo = _sc.get("geometry")
            if isinstance(_geo, dict):
                for _k in ("entry", "stop"):
                    _g_exact = _j14_exact(dict.get(_geo, _k))
                    if _g_exact is not None:
                        _geo[_k] = float(_g_exact)
                _targets = dict.get(_geo, "targets")
                if isinstance(_targets, (list, tuple)):
                    _geo["targets"] = [
                        float(_j14_exact(t))
                        if _j14_exact(t) is not None else t
                        for t in _targets]
            if _sc.get("s1") is not None:
                _sc["s1"] = _clean_s1(_sc["s1"])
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

    def _resolve_live_id(self, scenario_id):
        """Live id this spelling names (exact, else unique
        encoded twin), else None."""
        if type(scenario_id) is not str:
            return None
        if scenario_id in self.scenarios:
            return scenario_id
        hits = [sid for sid in self.scenarios
                if _j14_is_twin(scenario_id, sid)]
        return hits[0] if len(hits) == 1 else None

    def get(self, scenario_id: str) -> dict | None:
        resolved = self._resolve_live_id(scenario_id)
        sc = self.scenarios.get(resolved) \
            if resolved is not None else None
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

    def _clocks_for_setup(self, snap: dict) -> dict:
        playbook = snap.get("playbook")
        family = _j14_resolve(playbook, PLAYBOOK_NAMES) \
            if type(playbook) is str else None
        spec = spec_for(family or playbook) \
            if type(playbook) is str else None
        management = dict(_j15_items(
            snap.get("management")) or [])
        mgmt_tf = _j14_resolve(
            management.get("management_context_timeframe"),
            _KNOWN_CLOCKS) or None
        trigger_tf = _j14_resolve(
            snap.get("trigger_tf"), _KNOWN_CLOCKS) \
            or snap.get("trigger_tf")
        clocks = {
            "formation_tf": (spec.native_tf if spec is not None
                             else mgmt_tf or trigger_tf),
            "refinement_tf": (spec.refinement_tf
                              if spec is not None else None),
            "trigger_tf": trigger_tf,
            "entry_tf": trigger_tf,
            "management_tf": mgmt_tf or trigger_tf,
        }
        if spec is not None and spec.clocks:
            clocks.update(dict(spec.clocks))
        live_context = dict(_j15_items(
            snap.get("live_context")) or [])
        declared = live_context.get("scenario_clocks")
        if _j15_is_mapping(declared):
            for key, value in _j15_items(declared) or []:
                role = _j14_resolve(key, {
                    "context_tf", "formation_tf",
                    "refinement_tf", "trigger_tf",
                    "entry_tf", "management_tf",
                    "invalidation_tf"})
                clock = _j14_resolve(value, _KNOWN_CLOCKS)
                if role in clocks and (
                        clock is not None
                        or (role == "refinement_tf"
                            and value is None)):
                    clocks[role] = clock
        return clocks

    def propose_from_setup(self, setup: TrackedSetup, *, ts,
                           situation_id=None,
                           authority: str = "live",
                           evidence_groups=None, s1=None,
                           _snap=None
                           ) -> list[dict]:
        """A tracked setup becomes a book scenario (identity =
        the setup's instance key — the same setup is the same
        scenario across rescans and restarts; re-proposal of a
        live scenario is a refresh, never a duplicate)."""
        snap = _snap if isinstance(_snap, dict) \
            else _setup_snapshot(setup)
        existing = self.scenarios.get(snap["setup_id"]) \
            if type(snap["setup_id"]) is str else None
        if existing is not None:
            return self._refresh_from_setup(
                existing, snap, ts=ts,
                situation_id=situation_id)
        if type(snap["setup_id"]) is str and _is_twin_any(
                snap["setup_id"],
                list(self.scenarios)
                + [dict.get(c, "scenario_id")
                   for c in self.closed
                   if isinstance(c, dict)]):
            return []  # respelled twin of a known scenario
        if any(c.get("scenario_id") == snap["setup_id"]
               for c in self.closed):
            # A terminal life stays as the audit of the first
            # life (the lifecycle store's own rule).
            return []
        spec = spec_for(_j14_resolve(
            snap["playbook"], PLAYBOOK_NAMES)
            or snap["playbook"]) if type(
            snap["playbook"]) is str else None
        if type(snap["setup_id"]) is not str \
                or not snap["setup_id"].strip() \
                or len(snap["setup_id"]) > 512 \
                or _secret_scan(snap["setup_id"]) \
                or _exact_int(snap["direction"]) not in (1, -1):
            raise ValueError("setup identity/direction corrupt")
        # Exact numbers only: a string/Decimal/bool score or
        # entry price coerced into geometry the gate then
        # blessed (journal7c).
        _score_exact = _j14_exact(snap["score"])
        _score = _j14_float_trunc(_score_exact) \
            if _score_exact is not None else math.nan
        # Mutated-after-construction junk crashed the bridge
        # (validity_bars="x" int(), string targets) or stored
        # a score the restore validator rejects (1e308), and
        # respelled evidence groups duplicated (judge8c).
        try:
            _setup_exact_targets = _targets_exact(
                snap["targets"])
            _targets = [float(v)
                        for v in _setup_exact_targets]
        except (TypeError, ValueError):
            _setup_exact_targets = None
            _targets = None
        _validity_bars = _exact_int(snap["validity_bars"])
        if not math.isfinite(_score) or abs(_score) > 1000.0 \
                or _targets is None \
                or _validity_bars is None \
                or not 0 <= _validity_bars <= 10 ** 6 \
                or _j14_exact(snap["entry_ref"]) is None \
                or _j14_exact(snap["invalidation"]) is None:
            return [{
                "type": "scenario_refused", "ts": ts,
                "scenario_id": _redact_text(snap["setup_id"], 512)
                if type(snap["setup_id"]) is str else None,
                "family": _clean_label_text(snap["playbook"], 128)
                if type(snap["playbook"]) is str else None,
                "route": _clean_label_text(snap["route"], 128)
                if type(snap["route"]) is str else None,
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
        _live = dict(_j15_items(snap["live_context"])
                     or [])
        _declared_horizon = _j14_resolve(
            _live.get("management_horizon"),
            MANAGEMENT_HORIZONS,
            {"scalping": "scalp", "day_trade": "intraday",
             "swing_trade": "swing"})
        scenario = {
            "scenario_id": snap["setup_id"],
            "family": (_j14_resolve(
                snap["playbook"], PLAYBOOK_NAMES)
                or _clean_label_text(snap["playbook"], 128))
            if type(snap["playbook"]) is str else "unknown",
            "route": _clean_label_text(snap["route"], 128)
            if type(snap["route"]) is str else None,
            "authority": _j15_authority_stamp(authority),
            "direction": int(snap["direction"]),
            "horizon": (
                _declared_horizon
                or (spec.management_horizon
                    if spec is not None else "intraday")),
            "clocks": self._clocks_for_setup(snap),
            "state": "proposed",
            "close_reason": None,
            "geometry": {
                "entry": float(_j14_exact(snap["entry_ref"])),
                "stop": float(_j14_exact(snap["invalidation"])),
                "targets": _targets,
                "zone_id": None},
            "invalidation": {
                "price": float(_j14_exact(snap["invalidation"])),
                "terms": [f"close beyond invalidation "
                          f"{float(_j14_exact(snap['invalidation'])):.2f} "
                          f"(setup lifecycle upkeep)"]},
            "validity": {
                "formed_bar_ts": _redact_text(
                    snap["formation_ts"], 128)
                if type(snap["formation_ts"]) is str
                else snap["formation_ts"]
                if type(snap["formation_ts"]) in (int, float)
                else None,
                "touch_ts": _redact_text(snap["touch_ts"], 128)
                if type(snap["touch_ts"]) is str
                else snap["touch_ts"]
                if type(snap["touch_ts"]) in (int, float)
                else None,
                "expires_ts": _redact_text(snap["expiry_ts"], 128)
                if type(snap["expiry_ts"]) is str
                else snap["expiry_ts"]
                if type(snap["expiry_ts"]) in (int, float)
                else None,
                "validity_bars": _validity_bars},
            "formed_situation_id": _redact_text(
                situation_id, 128)
            if type(situation_id) is str else situation_id
            if type(situation_id) in (int, float)
            and not isinstance(situation_id, bool) else None,
            "parent_scenario_id": None,
            "thesis_id": _redact_text(snap["thesis_id"], 512)
            if type(snap["thesis_id"]) is str else None,
            "thesis_version": _exact_int(snap["thesis_version"]),
            "evidence_groups": (
                _clean_groups(evidence_groups) or []),
            "counter_evidence_groups": [],
            "management": _clean_deep(snap["management"] or {})
            or {},
            "management_context": None,
            "thesis_invalidated": None,
            "ticket": _clean_ticket(snap["ticket"]),
            "alert_id": _redact_text(snap["alert_id"], 512)
            if type(snap["alert_id"]) is str else None,
            "setup_stage": _clean_label_text(snap["stage"], 64)
            if type(snap["stage"]) is str else None,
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
            entry=snap["entry_ref"],
            stop=snap["invalidation"],
            targets=_setup_exact_targets
            if _setup_exact_targets is not None
            else scenario["geometry"]["targets"],
            direction=scenario["direction"])
        if _reason is not None:
            # The promotion gate's per-scenario check: an
            # insane geometry is refused with a journaled
            # reason — it never reaches the book and can never
            # reach an order.
            return [{
                "type": "scenario_refused",
                "ts": ts,
                "scenario_id": _redact_text(snap["setup_id"], 512),
                "family": _clean_label_text(snap["playbook"], 128)
                if type(snap["playbook"]) is str else None,
                "route": _clean_label_text(snap["route"], 128)
                if type(snap["route"]) is str else None,
                "reason": _reason,
                "geometry": dict(scenario["geometry"]),
                "note": ("insane geometry refused — never "
                         "proposed, never orderable")}]
        self.scenarios[snap["setup_id"]] = scenario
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
                            snap: dict, *, ts,
                            situation_id=None) -> list[dict]:
        changed = False
        _thesis_id = _redact_text(snap["thesis_id"], 512) \
            if type(snap["thesis_id"]) is str else None
        if scenario.get("thesis_id") != _thesis_id:
            scenario["thesis_id"] = _thesis_id
            scenario["thesis_version"] = _exact_int(
                snap["thesis_version"])
            self._resolve_parent(scenario)
            changed = True
        clean_ticket = _clean_ticket(snap["ticket"])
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
        _alert = _redact_text(snap["alert_id"], 512) \
            if type(snap["alert_id"]) is str else None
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
        snap = _setup_snapshot(setup)
        resolved = self._resolve_live_id(snap["setup_id"])
        scenario = self.scenarios.get(resolved) \
            if resolved is not None else None
        if scenario is None:
            return self.propose_from_setup(
                setup, ts=ts, situation_id=situation_id,
                _snap=snap)
        stage = stage if type(stage) is str else snap["stage"]
        stage = _vocab_word(stage, {
            STAGE_DETECTED, STAGE_ARMED, STAGE_TRIGGER_FIRED,
            STAGE_EVALUATED, STAGE_SUBMITTED, STAGE_FILLED,
            STAGE_REJECTED, STAGE_EXPIRED,
            STAGE_INVALIDATED}, {
            "detected": STAGE_DETECTED,
            "armed": STAGE_ARMED,
            "triggered": STAGE_TRIGGER_FIRED,
            "evaluated": STAGE_EVALUATED,
            "submitted": STAGE_SUBMITTED,
            "void": STAGE_INVALIDATED,
            "broken": STAGE_INVALIDATED,
            "refused": STAGE_REJECTED,
            "timed_out": STAGE_EXPIRED})
        if stage not in STAGE_TO_STATE \
                and stage not in TERMINAL_STAGES \
                and stage not in (STAGE_EVALUATED,
                                  STAGE_SUBMITTED,
                                  STAGE_TRIGGER_FIRED):
            return []
        records = self._refresh_from_setup(
            scenario, snap, ts=ts, situation_id=situation_id)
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
                or len(scenario_id) > 512 \
                or _secret_scan(scenario_id):
            raise ValueError("scenario_id is not an identity")
        initial_state = _vocab_word(
            initial_state, set(LIVE_STATES))
        if initial_state not in LIVE_STATES:
            raise ValueError(
                "initial_state is not a live state")
        if not _j15_is_mapping(geometry):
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
        family = _j14_resolve(family, PLAYBOOK_NAMES) \
            or family
        horizon = _j14_resolve(
            horizon, {"scalp", "intraday", "swing"},
            {"scalping": "scalp", "day": "intraday",
             "day_trade": "intraday",
             "swing_trade": "swing"}) or horizon
        if not _j15_is_mapping(clocks):
            raise TypeError("clocks are not known clock roles")
        _clocks = {}
        for k, v in _j15_items(clocks) or []:
            role = _j14_resolve(k, {
                "context_tf", "formation_tf",
                "refinement_tf", "trigger_tf", "entry_tf",
                "management_tf", "invalidation_tf"})
            clock = _j14_resolve(v, _KNOWN_CLOCKS)
            if role is None or role in _clocks or not (
                    clock is not None
                    or (role == "refinement_tf"
                        and v is None)):
                raise ValueError(
                    "clocks are not known clock roles")
            _clocks[role] = clock
        clocks = _clocks
        _stored_terms = None
        if not isinstance(invalidation_terms,
                          (str, bytes)) \
                and not _j15_is_mapping(invalidation_terms):
            _stored_terms = _j15_seq(invalidation_terms, 33)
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
        _geo_raw = {}
        for _k, _v in _j15_items(geometry) or []:
            _canon = _j14_resolve(_k, {
                "entry", "stop", "targets", "zone_id"}, {
                "entry_price": "entry",
                "stop_loss": "stop",
                "invalidation_price": "stop",
                "target": "targets",
                "zone": "zone_id"})
            if _canon is not None:
                if _canon in _geo_raw:
                    raise ValueError(
                        "geometry carries duplicate fields")
                _geo_raw[_canon] = _v
        geometry = _geo_raw
        zone_id = dict.get(geometry, "zone_id")
        if zone_id is not None and (
                type(zone_id) is not str
                or len(zone_id) > 256):
            raise ValueError("zone_id is not a bounded name")
        if extras is not None \
                and not _j15_is_mapping(extras):
            raise TypeError("extras is not a mapping")

        def _extra_key(k) -> bool:
            if type(k) is not str or not k.strip() \
                    or len(k) > 128:
                return False
            # Encoded/synonym reserved keys (judgment14b);
            # forged-authority keys never mint (15b).
            if _j15_forged_key(k) is not None:
                return False
            if _j14_plain(k) in _RESERVED_SYNONYMS:
                return False
            _reserved_all = (
                _RESERVED_SCENARIO_KEYS
                | _RESERVED_SYNONYMS)
            if _j14_resolve(k, _reserved_all) is not None:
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
            return _secret_key_name(k)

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
            items = _j15_items(v)
            if items is not None:
                if len(items) > 64:
                    return None
                out = {}
                for kk, vv in items:
                    if not _extra_key(kk) \
                            or _secret_key(kk):
                        continue
                    if _j14_plain(kk) in (
                            "pass_rate", "pwd_index") \
                            and type(vv) is str \
                            and not re.fullmatch(
                                r"[0-9]+(?:\.[0-9]+)?%?",
                                vv.strip()):
                        out[str.__str__(kk)] = "[redacted]"
                        continue
                    out[str.__str__(kk)] = \
                        _clean_extra_value(vv, depth + 1)
                return out
            if not isinstance(v, (list, tuple, str, bytes)) \
                    and v is not None \
                    and type(v) not in (int, float, bool) \
                    and _j14_exact(v) is None:
                v = _j15_seq(v)
                if v is None:
                    return None
            if isinstance(v, (list, tuple)):
                stored = _j15_seq(v)
                if stored is None or len(stored) > 64:
                    return None
                return [_clean_extra_value(item, depth + 1)
                        for item in stored]
            if type(v) in (int, float, bool) or v is None:
                return v
            exact = _j14_exact(v)
            return _j14_float_trunc(exact) \
                if exact is not None \
                and abs(exact) <= 10 ** 12 else None

        clean_extras = {}
        _extras_items = _j15_items(extras) or []
        if len(_extras_items) > 64:
            _extras_items = []
        for k, v in _extras_items:
            if not _extra_key(k) or _secret_key(k):
                continue
            if _j14_plain(k) in ("pass_rate", "pwd_index") \
                    and type(v) is str \
                    and not re.fullmatch(
                        r"[0-9]+(?:\.[0-9]+)?%?", v.strip()):
                clean_extras[str.__str__(k)] = "[redacted]"
                continue
            # Secret-named extras and secret-bearing strings
            # never land in the book/journal (journal7c).
            clean_extras[str.__str__(k)] = \
                _clean_extra_value(v)
        existing = self.scenarios.get(scenario_id)
        if extras is not None \
                and _j15_forged_dissent(extras):
            # Forged-authority dissent (judgment15b) reads
            # stricter than the proposal beside it: no new
            # scenario, no refresh of a live one.
            if existing is not None:
                return []
            return [{
                "type": "scenario_refused",
                "ts": ts,
                "scenario_id": scenario_id,
                "family": _clean_label_text(family, 128),
                "route": _clean_label_text(route, 128)
                if route is not None else None,
                "reason": "forged authority dissent",
                "geometry": {},
                "note": ("forged authority dissent refused "
                         "— never proposed, never orderable")}]
        if existing is None and _is_twin_any(
                scenario_id,
                list(self.scenarios)
                + [dict.get(c, "scenario_id")
                   for c in self.closed
                   if isinstance(c, dict)]):
            return []  # encoded twin of a known scenario
        if existing is not None:
            # Contradictory re-proposal (judge9c): same id,
            # opposite direction/geometry is not a refresh —
            # its extras must not land on the live scenario.
            _geo = existing.get("geometry") or {}
            if existing.get("direction") != direction \
                    or _j14_exact(_geo.get("entry")) \
                    != _j14_exact(geometry.get("entry")) \
                    or _j14_exact(_geo.get("stop")) \
                    != _j14_exact(geometry.get("stop")):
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
        if any(dict.get(c, "scenario_id") == scenario_id
               for c in self.closed
               if isinstance(c, dict)):
            return []
        # Exact targets captured once (judgment15b): a
        # generator/deque/Decimal target judges exact and
        # renders float, never consumed twice.
        try:
            _exact_targets = _targets_exact(
                geometry.get("targets"))
        except (TypeError, ValueError):
            _exact_targets = None

        def _stored_targets(geo):
            if _exact_targets is not None:
                return [float(v) for v in _exact_targets]
            raw = dict.get(geo, "targets")
            seq = _j15_seq(raw) if not isinstance(
                raw, (str, bytes)) \
                and not _j15_is_mapping(raw) else None
            if seq is not None:
                return seq
            return raw

        self._seq += 1
        scenario = {
            "scenario_id": scenario_id,
            "family": _clean_label_text(family, 128),
            "route": _clean_label_text(route, 128)
            if route is not None else None,
            "authority": _j15_authority_stamp(authority),
            "direction": int(direction),
            "horizon": _clean_label_text(horizon, 64),
            "clocks": dict(dict.items(clocks or {})),
            "state": initial_state,
            "close_reason": None,
            "geometry": {
                "entry": (float(_j14_exact(
                    dict.get(geometry, "entry")))
                    if _j14_exact(
                        dict.get(geometry, "entry"))
                    is not None
                    else dict.get(geometry, "entry")),
                "stop": (float(_j14_exact(
                    dict.get(geometry, "stop")))
                    if _j14_exact(dict.get(geometry, "stop"))
                    is not None
                    else dict.get(geometry, "stop")),
                "targets": _stored_targets(geometry),
                "zone_id": _redact_text(zone_id, 256)
                if type(zone_id) is str else None},
            "invalidation": {
                "price": (float(_j14_exact(
                    dict.get(geometry, "stop")))
                    if _j14_exact(dict.get(geometry, "stop"))
                    is not None
                    else dict.get(geometry, "stop")),
                "terms": [_redact_text(term)
                          for term in _stored_terms]},
            "validity": (_clean_deep(validity) or {
                "formed_bar_ts": None, "touch_ts": None,
                "expires_ts": None, "validity_bars": None})
            if _j15_is_mapping(validity) else {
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
            "score": (_j14_float_trunc(_j14_exact(score))
                      if _j14_exact(score) is not None
                      and abs(_j14_exact(score)) <= 1000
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
            entry=geometry.get("entry"),
            stop=geometry.get("stop"),
            targets=_exact_targets
            if _exact_targets is not None
            else scenario["geometry"]["targets"],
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
                "geometry": _clean_deep(
                    scenario["geometry"]) or {},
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
        resolved = self._resolve_live_id(scenario_id)
        scenario = self.scenarios.get(resolved) \
            if resolved is not None else None
        if scenario is None:
            return []
        # Encoded/synonym vocabulary is the same
        # disposition: a Morse/ROT47 "invalidated" close
        # must land, never leave the scenario live (14b).
        if to_state is not None:
            to_state = _vocab_word(to_state, set(LIVE_STATES))
            if to_state not in LIVE_STATES:
                return []
        if close_reason is not None:
            close_reason = _vocab_word(
                close_reason, set(_CLOSE_REASONS), {
                    "void": "invalidated",
                    "invalid": "invalidated",
                    "broken": "invalidated",
                    "thesis_dead": "invalidated",
                    "thesis_invalidated": "invalidated",
                    "timed_out": "expired",
                    "timeout": "expired",
                    "stale": "expired",
                    "ttl_expired": "expired",
                    "refused": "rejected",
                    "declined": "rejected",
                    "reject": "rejected",
                    "replaced": "superseded",
                    "supplanted": "superseded",
                    "position_closed": "filled",
                    "completed": "filled"})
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
            if not _j15_is_mapping(geometry_patch):
                geometry_patch = None
            patch = {}
            if _j15_is_mapping(geometry_patch):
                _dup_patch = set()
                for k, v in _j15_items(geometry_patch) or []:
                    canon = _j14_resolve(k, {
                        "entry", "stop", "targets",
                        "zone_id"}, {
                        "entry_price": "entry",
                        "stop_loss": "stop",
                        "invalidation_price": "stop",
                        "target": "targets",
                        "zone": "zone_id"})
                    if canon is not None:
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
            # Exact Fraction/Decimal patch values judge
            # exact (judgment15b), store as floats.
            _patch_exact = {}
            for _k in ("entry", "stop"):
                if _k in patch and _j14_exact(
                        patch[_k]) is not None:
                    _patch_exact[_k] = _j14_exact(patch[_k])
                    patch[_k] = float(_patch_exact[_k])
            if "targets" in patch:
                try:
                    _patch_exact["targets"] = \
                        _targets_exact(patch["targets"])
                    patch["targets"] = [
                        float(v) for v in
                        _patch_exact["targets"]]
                except (TypeError, ValueError):
                    pass
            if scenario["state"] in POSITION_STATES:
                current = scenario.get("geometry") or {}
                if any(k in patch and _j14_exact(patch[k])
                       != _j14_exact(current.get(k))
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
                    entry=_patch_exact.get(
                        "entry", merged.get("entry")),
                    stop=_patch_exact.get(
                        "stop", merged.get("stop")),
                    targets=_patch_exact.get(
                        "targets", merged.get("targets")),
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
        resolved = self._resolve_live_id(scenario_id)
        scenario = self.scenarios.get(resolved) \
            if resolved is not None else None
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
            if other_id != resolved \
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
        resolved = self._resolve_live_id(scenario_id)
        scenario = self.scenarios.get(resolved) \
            if resolved is not None else None
        if scenario is None:
            return []
        # Validate everything before mutating anything: a
        # junk groups_against returned [] AFTER s1/groups_for
        # had already landed (judge6c partial mutation).
        # A callback generator tampering with the live
        # record mid-read is restored (judgment15b): the
        # judgment that lands is the cleaned input over
        # the record as it stood before the read.
        _before = copy.deepcopy(scenario)
        _groups = _clean_groups
        clean_for = _groups(groups_for)
        clean_against = _groups(groups_against)
        clean_s1 = _clean_s1(s1) if s1 is not None else None
        if self.scenarios.get(resolved) is not scenario:
            self.scenarios[resolved] = scenario
        if scenario != _before:
            scenario.clear()
            scenario.update(copy.deepcopy(_before))
        if clean_for is False or clean_against is False:
            return []
        # A group cannot fund both sides of one scenario —
        # including against the groups already on record when
        # only one side is supplied (journal7c).
        existing_for = [g for g in
                        scenario.get("evidence_groups") or []
                        if type(g) is str]
        existing_against = [g for g in
                            scenario.get(
                                "counter_evidence_groups") or []
                            if type(g) is str]
        # Both sides supplied is a fresh weighing: for wins
        # over against (judge7c).  One side supplied must not
        # fund against the side already on record.
        if clean_for is not None and clean_against is None:
            clean_for = [g for g in clean_for
                         if not any(
                             _j14_is_twin(g, h)
                             for h in existing_against)]
        if clean_against is not None:
            blocked = (clean_for if clean_for is not None
                       else existing_for)
            clean_against = [
                g for g in clean_against
                if not any(_j14_is_twin(g, h)
                           for h in blocked)]
        if s1 is not None:
            scenario["s1"] = clean_s1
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
        if isinstance(_closed_in, (str, bytes)) \
                or _j15_is_mapping(_closed_in):
            _closed_in = []
        else:
            # Generator/deque exhaustion (judge9c/15b):
            # materialize bounded, never iterate a string
            # per character.
            _closed_in = _j15_seq(_closed_in, 10001) or []
        if len(_closed_in) > 10000:
            _closed_in = []
        for thesis in _closed_in:
            if not _j15_is_mapping(thesis):
                continue
            thesis = dict(_j15_items(thesis) or [])
            _tid = thesis.get("id")
            _resolved = self._resolve_live_id(_tid)
            scenario = self.scenarios.get(_resolved) \
                if _resolved is not None else None
            if scenario is None:
                continue
            status_word = _vocab_word(
                thesis.get("status"),
                set(THESIS_CLOSE_REASONS), {
                    "void": "invalidated",
                    "broken": "invalidated",
                    "thesis_dead": "invalidated",
                    "timed_out": "expired",
                    "stale": "expired",
                    "replaced": "superseded"})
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
                            and not _j14_is_twin(
                                child.get("thesis_id") or "",
                                thesis.get("id") or "") \
                            and child.get(
                                "parent_scenario_id") \
                            != thesis.get("id") \
                            and not _j14_is_twin(
                                child.get(
                                    "parent_scenario_id")
                                or "", thesis.get("id") or ""):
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
                        "situation_id": _clean_situation_id(situation_id)})
        if _j15_is_mapping(active):
            _raw_items = _j15_items(active) or []
            active = {}
            _prob_values = {"winner_p": [], "peak_p": []}
            _thesis_dissent = False
            for _k, _v in _raw_items:
                _forged = _j15_forged_key(_k) \
                    if type(_k) is str else None
                if _forged is not None:
                    if _forged[1] in (
                            "connected", "healthy", "ok",
                            "filled", "confirmed", "demo") \
                            and _j15_dissent_value(_v):
                        _thesis_dissent = True
                    elif _forged[1] in (
                            "probability", "prob", "p",
                            "confidence"):
                        _exact = _exact_prob(_v)
                        if _exact is not None:
                            _prob_values["winner_p"].append(
                                _exact)
                    continue
                _canon = _j14_resolve(_k, {
                    "id", "status", "close_reason", "plan",
                    "direction", "invalidation",
                    "supersedes", "scenario", "version",
                    "winner_p", "peak_p", "state"}, {
                    "thesis_id": "id",
                    "probability": "winner_p",
                    "winner_probability": "winner_p",
                    "p": "winner_p",
                    "peak_probability": "peak_p",
                    "side": "scenario",
                    "standing_state": "state"})
                if _canon in _prob_values:
                    _exact = _exact_prob(_v)
                    if _exact is not None:
                        _prob_values[_canon].append(_exact)
                if _canon is not None \
                        and _canon not in active:
                    active[_canon] = _v
            # Synonym probabilities read stricter: winner
            # takes the min, peak the min of its claims.
            for _k, _values in _prob_values.items():
                if _values:
                    active[_k] = _j14_float_trunc(
                        min(_values))
            tid = active.get("id")
            if type(tid) is not str or not tid.strip() \
                    or len(tid) > 512 \
                    or _secret_scan(tid):
                self._persist()
                return records
            if tid not in self.scenarios and _is_twin_any(
                    tid, list(self.scenarios)
                    + [dict.get(c, "scenario_id")
                       for c in self.closed
                       if isinstance(c, dict)]):
                # A respelled thesis id minted a twin mirror
                # competing with itself (judge8c).
                self._persist()
                return records
            scenario = self.scenarios.get(tid)
            if _thesis_dissent:
                # Forged-authority dissent (judgment15b):
                # the mirror closes invalidated, never
                # stands on the dressed claim.
                if scenario is not None:
                    records.append(self._close(
                        scenario, ts=ts,
                        close_reason="invalidated",
                        stage="thesis_invalidated",
                        detail="forged authority dissent",
                        situation_id=situation_id))
                    self._persist()
                return records
            if scenario is None:
                self._seq += 1
                plan = active.get("plan")
                if not _j15_is_mapping(plan):
                    plan = {}
                else:
                    _plan_items = _j15_items(plan) or []
                    plan = {}
                    for _k, _v in _plan_items:
                        _canon = _j14_resolve(_k, {
                            "entry", "invalidation_price",
                            "target"}, {
                            "entry_price": "entry",
                            "stop": "invalidation_price",
                            "stop_loss": "invalidation_price",
                            "take_profit": "target"})
                        if _canon is not None \
                                and _canon not in plan:
                            plan[_canon] = _v
                    for _k in ("entry",
                               "invalidation_price",
                               "target"):
                        if _j14_exact(plan.get(_k)) \
                                is not None:
                            plan[_k] = float(
                                _j14_exact(plan[_k]))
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
                                 dict.get(c, "scenario_id")
                                 == active.get("supersedes")
                                 for c in self.closed
                                 if isinstance(c, dict)))
                        else None),
                    "thesis_id": tid,
                    "thesis_scenario": (
                        _j14_resolve(
                            active.get("scenario"),
                            {"bullish", "bearish", "range"},
                            {"bull": "bullish",
                             "long": "bullish",
                             "up": "bullish",
                             "bear": "bearish",
                             "short": "bearish",
                             "down": "bearish",
                             "sideways": "range",
                             "flat": "range",
                             "neutral": "range"})
                        or _clean_label_text(
                            active.get("scenario"), 64))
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
                            {"intact", "weakened"},
                            {"eroded": "weakened",
                             "degraded": "weakened",
                             "stable": "intact"})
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
                scenario["thesis_scenario"] = (
                    _j14_resolve(
                        active.get("scenario"),
                        {"bullish", "bearish", "range"},
                        {"bull": "bullish",
                         "long": "bullish", "up": "bullish",
                         "bear": "bearish",
                         "short": "bearish",
                         "down": "bearish",
                         "sideways": "range",
                         "flat": "range",
                         "neutral": "range"})
                    or _clean_label_text(
                        active.get("scenario"), 64)) \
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
                                {"intact", "weakened"},
                                {"eroded": "weakened",
                                 "degraded": "weakened",
                                 "stable": "intact"})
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
                    "situation_id": _clean_situation_id(situation_id)})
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
                    "situation_id": _clean_situation_id(situation_id)})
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
        if not _j15_is_mapping(assessment):
            return []
        # Callback tamper restored (judgment15b): standings
        # as they stood before the assessment is read.
        _standing_before = {
            sid: copy.deepcopy(sc.get("standing"))
            for sid, sc in self.scenarios.items()
            if isinstance(sc, dict)}
        # A mutated config with NaN bars never weakens/recovers
        # honestly (journal7c): revalidate at use.  Each knob
        # read once (descriptor TOCTOU, judgment14b).
        _config = self.config
        self.config = ScenarioBookConfig(
            weaken_drop=getattr(_config, "weaken_drop", None),
            recover_band=getattr(_config, "recover_band", None))
        # Assessment keys: encoded/synonym spellings are the
        # field they name; synonym probabilities beside the
        # plain one read stricter, never dressed (14b).
        _side_syn = {
            "bull": "bullish", "long": "bullish",
            "up": "bullish", "bull_case": "bullish",
            "bear": "bearish", "short": "bearish",
            "down": "bearish", "bear_case": "bearish",
            "sideways": "range", "flat": "range",
            "neutral": "range", "ranging": "range"}
        _known_sides = {"bullish", "bearish", "range"}
        _raw_items = _j15_items(assessment) or []
        assessment = {}
        _winner_ps, _margins = [], []
        _forged_winner = []
        _forged_dissent_all = False
        for _k, _v in _raw_items:
            _forged = _j15_forged_key(_k) \
                if type(_k) is str else None
            if _forged is not None:
                # Forged authority (judgment15b): never
                # mints winner/winner_p/margin/direction;
                # a denying twin poisons the assessment, a
                # dressed winner naming another side
                # dissents from the plain winner.
                if _forged[1] in (
                        "connected", "healthy", "ok",
                        "filled", "confirmed", "demo") \
                        and _j15_dissent_value(_v):
                    _forged_dissent_all = True
                elif _forged[1] == "winner":
                    _forged_winner.append(_j14_resolve(
                        _v, _known_sides, _side_syn))
                continue
            _canon = _j14_resolve(_k, {
                "scenarios", "winner", "winner_p",
                "margin", "direction", "probabilities"}, {
                "sides": "scenarios",
                "winner_side": "winner",
                "winner_probability": "winner_p",
                "probability": "winner_p",
                "winner_margin": "margin"})
            if _canon == "winner_p":
                _exact = _exact_prob(_v)
                if _exact is not None:
                    _winner_ps.append(_exact)
            elif _canon == "margin":
                _exact = _exact_prob(_v)
                if _exact is not None:
                    _margins.append(_exact)
            if _canon is not None and _canon not in assessment:
                assessment[_canon] = _v
        if _winner_ps:
            assessment["winner_p"] = min(_winner_ps)
        if _margins:
            assessment["margin"] = min(_margins)
        # Exact probabilities per side; a duplicate/synonym
        # side or probability key disagreeing poisons the
        # side (dressed dissent never scores the high read).
        exact_probs: dict = {}
        _poisoned: set = set()

        def _offer(side, exact):
            if side is None or exact is None:
                if side is not None:
                    _poisoned.add(side)
                return
            if side in exact_probs \
                    and exact_probs[side] != exact:
                _poisoned.add(side)
            else:
                exact_probs.setdefault(side, exact)

        raw_scenarios = assessment.get("scenarios")
        if raw_scenarios is None or isinstance(
                raw_scenarios, (str, bytes)) \
                or _j15_is_mapping(raw_scenarios):
            raw_scenarios = []
        else:
            raw_scenarios = _j15_seq(raw_scenarios) or []
        if len(raw_scenarios) > 64:
            # Truncation hid the dissenting sides past the
            # slice and evaded the sum check (judge10c).
            raw_scenarios = []
            exact_probs = {}
            _poisoned = set(_known_sides)
        for entry in raw_scenarios:
            _entry_items = _j15_items(entry)
            if _entry_items is None:
                continue
            side, values = None, []
            _entry_dissent = False
            _plain_value = False
            for _k, _v in _entry_items:
                _forged = _j15_forged_key(_k) \
                    if type(_k) is str else None
                if _forged is not None:
                    if _forged[1] in (
                            "connected", "healthy", "ok",
                            "filled", "confirmed", "demo") \
                            and _j15_dissent_value(_v):
                        _entry_dissent = True
                    elif _forged[1] in (
                            "probability", "prob", "p",
                            "confidence"):
                        # Stricter reading only: beside a
                        # plain p it disagrees/poisons or
                        # agrees; alone it mints nothing
                        # (values with no plain p poison).
                        values.append(_exact_prob(_v))
                    continue
                _canon = _j14_resolve(_k, {
                    "name", "p", "score"}, {
                    "side": "name", "scenario": "name",
                    "probability": "p", "prob": "p",
                    "confidence": "p",
                    "win_probability": "p"})
                if _canon == "name":
                    side = _j14_resolve(
                        _v, _known_sides, _side_syn)
                elif _canon == "p":
                    _plain_value = True
                    values.append(_exact_prob(_v))
                elif _canon == "score":
                    _plain_value = True
                    _exact = _j14_exact(_v)
                    values.append(
                        _exact / 100 if _exact is not None
                        and 0 <= _exact <= 100 else None)
            if side is None:
                continue
            if _entry_dissent or not values \
                    or not _plain_value:
                _poisoned.add(side)
            for _value in values:
                _offer(side, _value)
        _prob_dict = assessment.get("probabilities")
        if _j15_is_mapping(_prob_dict):
            for _k, _v in _j15_items(_prob_dict) or []:
                _offer(_j14_resolve(
                    _k, _known_sides, _side_syn),
                    _exact_prob(_v))
        if _forged_dissent_all:
            exact_probs = {}
        for _side in _poisoned:
            exact_probs.pop(_side, None)
        # Restore callback-tampered standings before scoring.
        for _sid, _standing in _standing_before.items():
            _sc = self.scenarios.get(_sid)
            if isinstance(_sc, dict) \
                    and _sc.get("standing") != _standing:
                _sc["standing"] = copy.deepcopy(_standing)
        from fractions import Fraction as _Fraction
        if _known_sides <= set(exact_probs) and sum(
                exact_probs[side] for side in _known_sides) \
                > 1 + _Fraction(1, 10 ** 6):
            # Contradictory assessment (judge9c): three
            # sides at 0.9 scored a long at 0.9.  Exact sum:
            # a Fraction hair over tolerance still counts.
            exact_probs = {}
        probs = {side: _j14_float_trunc(value)
                 for side, value in exact_probs.items()}
        weaken = _j14_exact(self.config.weaken_drop)
        recover = _j14_exact(self.config.recover_band)
        scores = []
        for scenario in sorted(
                self.scenarios.values(),
                key=lambda s: s["scenario_id"]):
            if scenario["state"] not in LIVE_STATES:
                continue
            direction = scenario.get("direction")
            direction = direction if type(direction) is int \
                and direction in (1, -1) else 0
            side = _j14_resolve(
                scenario.get("thesis_scenario"),
                _known_sides, _side_syn) or (
                "bullish" if direction > 0
                else "bearish" if direction < 0
                else "range")
            exact_p = exact_probs.get(side)
            p = probs.get(side)
            standing = scenario.get("standing")
            if not isinstance(standing, dict):
                standing = {"p": None, "peak_p": None,
                            "state": "intact"}
                scenario["standing"] = standing
            p_before_exact = _exact_prob(
                dict.get(standing, "p"))
            p_before = _j14_float_trunc(p_before_exact) \
                if p_before_exact is not None else None
            trend = "flat"
            if exact_p is not None \
                    and p_before_exact is not None:
                if exact_p > p_before_exact \
                        + _Fraction(1, 10 ** 9):
                    trend = "up"
                elif exact_p < p_before_exact \
                        - _Fraction(1, 10 ** 9):
                    trend = "down"
            if exact_p is not None:
                peak_exact = _exact_prob(
                    dict.get(standing, "peak_p"))
                peak_exact = exact_p if peak_exact is None \
                    else max(peak_exact, exact_p)
                peak = _j14_float_trunc(peak_exact)
                standing["peak_p"] = peak
                standing_state = _vocab_word(
                    dict.get(standing, "state"),
                    {"intact", "weakened"},
                    {"eroded": "weakened",
                     "degraded": "weakened",
                     "stable": "intact"})
                if standing_state not in (
                        "intact", "weakened"):
                    standing_state = "intact"
                if standing_state == "intact" \
                        and p_before_exact is not None \
                        and weaken is not None \
                        and peak_exact - exact_p >= weaken:
                    standing["state"] = "weakened"
                    standing["p"] = p
                    facts = [
                        f"assessed standing eroded: peak "
                        f"{peak:.6f} -> {p:.6f} (drop "
                        f"{float(peak_exact - exact_p):.6f} "
                        f">= weaken drop "
                        f"{float(weaken)})"]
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
                        "situation_id":
                            _clean_situation_id(situation_id)})
                elif standing_state == "weakened" \
                        and recover is not None \
                        and exact_p >= peak_exact - recover:
                    standing["state"] = "intact"
                    standing["p"] = p
                    scenario["history"].append({
                        "version": scenario["version"],
                        "ts": ts, "kind": "recovered",
                        "p_after": p, "peak_p": peak})
                else:
                    standing["state"] = standing_state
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
                "standing_state": dict.get(
                    standing, "state"),
                "s1": copy.deepcopy(scenario.get("s1")),
            })
        # Winner facts must agree with the scored
        # probabilities, margin with the runner-up, and
        # direction with the winner side (judge10c/14b:
        # dressed winner_p/margin/direction journaled).
        winner = _j14_resolve(
            assessment.get("winner"), _known_sides,
            _side_syn)
        winner_p_exact = assessment.get("winner_p")
        if type(winner_p_exact) is not _Fraction:
            winner_p_exact = _exact_prob(winner_p_exact)
        if any(_fw is not None and _fw != winner
               for _fw in _forged_winner):
            winner = None
        winner_ok = winner in exact_probs \
            and winner_p_exact is not None \
            and abs(winner_p_exact - exact_probs[winner]) \
            <= _Fraction(1, 10 ** 6)
        margin_exact = assessment.get("margin")
        if type(margin_exact) is not _Fraction:
            margin_exact = _exact_prob(margin_exact)
        _others = [value for side, value
                   in exact_probs.items() if side != winner]
        margin_ok = winner_ok and margin_exact is not None \
            and bool(_others) and abs(
                margin_exact
                - (exact_probs[winner] - max(_others))) \
            <= _Fraction(1, 10 ** 6)
        _dir = assessment.get("direction")
        _expected_dir = {"bullish": 1, "bearish": -1,
                         "range": 0}.get(winner)
        direction_ok = winner_ok \
            and type(_dir) is int \
            and _dir == _expected_dir
        records.append({
            "type": "scenario_scores",
            "ts": ts,
            "situation_id": _clean_situation_id(situation_id),
            "assessment": {
                "winner": winner if winner_ok else None,
                "winner_p": _j14_float_trunc(winner_p_exact)
                if winner_ok else None,
                "margin": _j14_float_trunc(margin_exact)
                if margin_ok else None,
                "direction": _dir if direction_ok else None,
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
        rows = []
        for scenario in self.live():
            by_state[scenario["state"]] = \
                by_state.get(scenario["state"], 0) + 1
            _horizon_word = _j14_resolve(
                scenario.get("horizon"),
                {"scalp", "intraday", "swing"},
                {"scalping": "scalp",
                 "day_trade": "intraday",
                 "swing_trade": "swing"}) \
                or _canon_word(scenario.get("horizon"))
            horizon_key = _horizon_word \
                if 0 < len(_horizon_word) <= 64 else "unknown"
            by_horizon[horizon_key] = \
                by_horizon.get(horizon_key, 0) + 1
            _authority_word = _j15_authority_stamp(
                scenario.get("authority")) \
                if type(scenario.get("authority")) is str \
                else "unknown"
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
            _groups = _j15_seq(groups, 10000) or []
            for group in _groups:
                if type(group) is str and group.strip():
                    # Spelling variants of one group are one
                    # group (judge5b identity): the summary
                    # must not count "Structure Group" and
                    # "structure_group" as two votes.  First
                    # spelling is the displayed name.
                    if _secret_scan(group):
                        continue
                    # Encoded twin of a counted group is
                    # the same vote (judgment14b).
                    name = next(
                        (kept for kept in group_funders
                         if _j14_is_twin(group, kept)), None)
                    if name is None:
                        name = _redact_text(
                            group.strip(), 256)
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
            "situation_id": _clean_situation_id(situation_id),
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
        if _j15_is_mapping(extras):
            _extras_items = _j15_items(extras) or []
            extras = {}
            for _k, _v in _extras_items:
                _canon = _j14_resolve(_k, {
                    "judgment", "coverage_gap"})
                if _canon is not None \
                        and _canon not in extras:
                    extras[_canon] = _v
            if _j15_is_mapping(extras.get("judgment")):
                # Counts are jointly bounded (journal8c):
                # taken/abstained cannot exceed the pairs /
                # lone scenarios they count.
                raw_j = dict(_j15_items(
                    extras["judgment"]) or [])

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
            if _j15_is_mapping(extras.get("coverage_gap")):
                raw_g = dict(_j15_items(
                    extras["coverage_gap"]) or [])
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
