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
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..state_io import atomic_write_text, loads_state_json, read_state_text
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
        payload = dict(state)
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
        if state.get("kind") != STATE_KIND:
            raise ScenarioBookStateError(
                f"book state kind is {state.get('kind')!r}, "
                f"expected {STATE_KIND!r}")
        if state.get("version") != STATE_VERSION:
            raise ScenarioBookStateError(
                f"book state version is "
                f"{state.get('version')!r}, expected "
                f"{STATE_VERSION}")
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
    if targets is None:
        return []
    if isinstance(targets, dict):
        prices = []
        for raw in targets.values():
            if isinstance(raw, bool) or raw is None:
                continue
            try:
                prices.append(float(raw))
            except (TypeError, ValueError):
                continue
        return prices
    if isinstance(targets, (list, tuple)):
        # Bool is not a price (True == 1.0); non-finite values
        # ride through so the geometry gate sees the corrupt
        # rung instead of reading "no target".
        if any(isinstance(x, bool) for x in targets):
            raise TypeError("a target is not a price")
        return [float(x) for x in targets]
    if isinstance(targets, bool) or isinstance(
            targets, (str, bytes)):
        raise TypeError("a target is not a price")
    return [float(targets)]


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
        if isinstance(v, (bool, str, bytes)):
            return None
        try:
            out_v = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        return out_v if math.isfinite(out_v) and out_v > 0 else None

    entry_f = _price(entry)
    stop_f = _price(stop)
    if entry_f is None or stop_f is None:
        return "entry/stop are not finite positive prices"
    if isinstance(direction, bool) \
            or not isinstance(direction, (int, float)) \
            or direction not in (1, -1):
        return "direction is not +1/-1"
    d = int(direction)
    if entry_f == stop_f:
        return "stop equals entry (no risk distance)"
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
        if d > 0 and not target > entry_f:
            return "a target is not ahead of entry for a long"
        if d < 0 and not target < entry_f:
            return "a target is not ahead of entry for a short"
    return None


def _span(scenario: dict) -> tuple[float, float] | None:
    """The scenario's price span [lo, hi] over entry, stop and
    targets — the region its trade occupies.  Incomplete
    geometry -> None (the pair is independent unless a parent
    link declares otherwise; absent stays absent).  Non-finite
    or non-positive points are corrupt, never span endpoints:
    a NaN span compares False to everything and would mark
    every pair independent."""
    geo = scenario.get("geometry")
    if not isinstance(geo, dict):
        return None
    points = [geo.get("entry"), geo.get("stop")]
    targets = geo.get("targets")
    if isinstance(targets, (list, tuple)):
        points += list(targets)
    vals = []
    for raw in points:
        if raw is None or isinstance(raw, (bool, str, bytes)):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(value) and value > 0:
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
    geo_a = a.get("geometry") if isinstance(
        a.get("geometry"), dict) else {}
    geo_b = b.get("geometry") if isinstance(
        b.get("geometry"), dict) else {}
    zone_a, zone_b = geo_a.get("zone_id"), geo_b.get("zone_id")
    shared_zone = bool(zone_a) and zone_a == zone_b
    region = overlap or shared_zone

    def _dir(sc):
        value = sc.get("direction")
        if isinstance(value, bool):
            return 0
        return value if value in (1, -1) else 0

    dir_a, dir_b = _dir(a), _dir(b)
    evidence = {
        "span_a": list(span_a) if span_a else None,
        "span_b": list(span_b) if span_b else None,
        "overlap": overlap,
        "shared_zone": shared_zone,
        "directions": [dir_a, dir_b],
        "horizons": [a.get("horizon"), b.get("horizon")],
    }
    if a.get("scenario_id") != b.get("scenario_id") and (
            a.get("parent_scenario_id") == b.get("scenario_id")
            or b.get("parent_scenario_id")
            == a.get("scenario_id")):
        return "parent_child", evidence
    if dir_a and dir_b and dir_a == -dir_b:
        if not region:
            return "independent", evidence
        if a.get("horizon") == b.get("horizon"):
            return "competing", evidence
        return "conflicting", evidence
    if dir_a and dir_a == dir_b:
        if not region:
            return "independent", evidence
        entry_b = geo_b.get("entry")
        entry_a = geo_a.get("entry")
        clocks_a = a.get("clocks") if isinstance(
            a.get("clocks"), dict) else {}
        clocks_b = b.get("clocks") if isinstance(
            b.get("clocks"), dict) else {}
        clock_a = clocks_a.get("formation_tf")
        clock_b = clocks_b.get("formation_tf")
        nested = False
        try:
            if span_a and entry_b is not None \
                    and span_a[0] <= float(entry_b) <= span_a[1] \
                    and clock_a != clock_b:
                nested = True
            if span_b and entry_a is not None \
                    and span_b[0] <= float(entry_a) <= span_b[1] \
                    and clock_a != clock_b:
                nested = True
        except (TypeError, ValueError):
            nested = False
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
    "history", "relationships", "created_ts", "updated_ts"})

_CLOSE_REASONS = frozenset({
    "rejected", "expired", "invalidated", "filled",
    "superseded"})


def _exact_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer():
        return int(value)
    return None


def _clean_ticket(value) -> int | None:
    ticket = _exact_int(value)
    return ticket if ticket is not None and ticket > 0 else None


def _prob_or_none(value):
    """Probability in [0, 1] or None — huge/bool/string/NaN
    is absent, never a rendered 500% (size5b)."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) \
        and 0.0 <= number <= 1.0 else None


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

        seq = state.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) \
                or seq < 0:
            gap(f"'seq' is not a non-negative int (got {seq!r})")
        scenarios = state.get("scenarios")
        if not isinstance(scenarios, dict):
            gap("'scenarios' is not a mapping")
        for sid, sc in scenarios.items():
            if not isinstance(sid, str) or not sid.strip() \
                    or not isinstance(sc, dict) \
                    or sc.get("scenario_id") != sid:
                gap(f"scenario {sid!r} is not a record keyed "
                    "by its own id")
            for key in ("family", "direction", "state",
                        "clocks", "geometry", "version",
                        "history", "standing"):
                if key not in sc:
                    gap(f"scenario {sid!r} missing '{key}'")
            if sc.get("state") not in LIVE_STATES:
                gap(f"scenario {sid!r} state is "
                    f"{sc.get('state')!r}, not a live state")
            if not isinstance(sc.get("family"), str) \
                    or not sc["family"].strip():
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
                    for h in sc["history"]):
                gap(f"scenario {sid!r} history is corrupt")
            ticket = sc.get("ticket")
            if ticket is not None \
                    and _clean_ticket(ticket) is None:
                gap(f"scenario {sid!r} ticket is corrupt")
        tickets = [_clean_ticket(sc.get("ticket"))
                   for sc in scenarios.values()
                   if sc.get("ticket") is not None]
        if len(set(tickets)) != len(tickets):
            gap("two live scenarios carry the same ticket")
        closed = state.get("closed")
        if not isinstance(closed, list) \
                or any(not isinstance(c, dict)
                       or not isinstance(
                           c.get("scenario_id"), str)
                       or not c["scenario_id"].strip()
                       for c in closed):
            gap("'closed' is not a list of scenario records")
        closed_ids = [c["scenario_id"] for c in closed]
        if len(set(closed_ids)) != len(closed_ids):
            gap("'closed' carries duplicate scenario ids")
        if set(closed_ids) & set(scenarios):
            gap("a scenario is both live and closed")
        relationships = state.get("relationships")
        if not isinstance(relationships, dict) or any(
                not isinstance(v, dict) for v in
                relationships.values()):
            gap("'relationships' is not a mapping of records")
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
        self.relationships = copy.deepcopy(
            state["relationships"])
        return {
            "seq": self._seq,
            "live": len(self.scenarios),
            "closed_total": len(self.closed),
            "live_ids": sorted(self.scenarios),
            "state_saved_ts": state.get("saved_ts"),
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
                 "kind": kind, "detail": detail}
        entry.update(extra)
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
            "stage": stage,
            "detail": detail,
            "version": scenario["version"],
            "situation_id": situation_id,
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
        existing = self.scenarios.get(setup.setup_id)
        if existing is not None:
            return self._refresh_from_setup(
                existing, setup, ts=ts,
                situation_id=situation_id)
        if any(c.get("scenario_id") == setup.setup_id
               for c in self.closed):
            # A terminal life stays as the audit of the first
            # life (the lifecycle store's own rule).
            return []
        spec = spec_for(setup.playbook)
        if not isinstance(setup.setup_id, str) \
                or not setup.setup_id.strip() \
                or _exact_int(setup.direction) not in (1, -1):
            raise ValueError("setup identity/direction corrupt")
        try:
            _score = float(setup.score or 0.0)
        except (TypeError, ValueError, OverflowError):
            _score = math.nan
        if isinstance(setup.score, bool) \
                or not math.isfinite(_score):
            return [{
                "type": "scenario_refused", "ts": ts,
                "scenario_id": setup.setup_id,
                "family": setup.playbook, "route": setup.route,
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
            "family": setup.playbook,
            "route": setup.route,
            "authority": authority,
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
                "targets": targets_as_prices(setup.targets),
                "zone_id": None},
            "invalidation": {
                "price": float(setup.invalidation),
                "terms": [f"close beyond invalidation "
                          f"{float(setup.invalidation):.2f} "
                          f"(setup lifecycle upkeep)"]},
            "validity": {
                "formed_bar_ts": setup.formation_ts,
                "touch_ts": setup.touch_ts,
                "expires_ts": setup.expiry_ts,
                "validity_bars": int(setup.validity_bars)},
            "formed_situation_id": situation_id,
            "parent_scenario_id": None,
            "thesis_id": setup.thesis_id,
            "thesis_version": setup.thesis_version,
            "evidence_groups": list(evidence_groups or []),
            "counter_evidence_groups": [],
            "management": copy.deepcopy(setup.management or {}),
            "management_context": None,
            "thesis_invalidated": None,
            "ticket": _clean_ticket(setup.ticket),
            "alert_id": setup.alert_id,
            "setup_stage": setup.stage,
            "score": float(setup.score or 0.0),
            "standing": {"p": None, "peak_p": None,
                         "state": "intact"},
            "s1": copy.deepcopy(s1) if s1 is not None else None,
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
                "scenario_id": setup.setup_id,
                "family": setup.playbook,
                "route": setup.route,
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
        if scenario.get("thesis_id") != setup.thesis_id:
            scenario["thesis_id"] = setup.thesis_id
            scenario["thesis_version"] = setup.thesis_version
            self._resolve_parent(scenario)
            changed = True
        clean_ticket = _clean_ticket(setup.ticket)
        if clean_ticket is not None \
                and scenario.get("ticket") != clean_ticket:
            scenario["ticket"] = clean_ticket
            changed = True
        if setup.alert_id is not None \
                and scenario.get("alert_id") != setup.alert_id:
            scenario["alert_id"] = setup.alert_id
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
        scenario = self.scenarios.get(setup.setup_id)
        if scenario is None:
            return self.propose_from_setup(
                setup, ts=ts, situation_id=situation_id)
        stage = stage or setup.stage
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
                 "kind": "stage", "stage": stage,
                 "detail": detail})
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
        if not isinstance(scenario_id, str) \
                or not scenario_id.strip():
            raise ValueError("scenario_id is not an identity")
        if initial_state not in LIVE_STATES:
            raise ValueError(
                f"initial_state is not a live state: "
                f"{initial_state!r}")
        if not isinstance(geometry, dict):
            raise TypeError("geometry is not a mapping")
        clean_extras = {
            k: v for k, v in (extras or {}).items()
            if k not in _RESERVED_SCENARIO_KEYS}
        existing = self.scenarios.get(scenario_id)
        if existing is not None:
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
            "family": family,
            "route": route,
            "authority": authority,
            "direction": int(direction),
            "horizon": horizon,
            "clocks": dict(clocks or {}),
            "state": initial_state,
            "close_reason": None,
            "geometry": {
                "entry": geometry.get("entry"),
                "stop": geometry.get("stop"),
                "targets": list(geometry.get("targets") or []),
                "zone_id": geometry.get("zone_id")},
            "invalidation": {
                "price": geometry.get("stop"),
                "terms": list(invalidation_terms or [])},
            "validity": dict(validity or {
                "formed_bar_ts": None, "touch_ts": None,
                "expires_ts": None, "validity_bars": None}),
            "formed_situation_id": situation_id,
            "parent_scenario_id": None,
            "thesis_id": None,
            "thesis_version": None,
            "evidence_groups": [],
            "counter_evidence_groups": [],
            "management": copy.deepcopy(management or {}),
            "management_context": None,
            "thesis_invalidated": None,
            "ticket": None,
            "alert_id": None,
            "setup_stage": None,
            "score": (float(score)
                      if not isinstance(score, bool)
                      and isinstance(score, (int, float))
                      and math.isfinite(float(score))
                      else 0.0),
            "standing": {"p": None, "peak_p": None,
                         "state": "intact"},
            "s1": None,
            "version": 1,
            "history": [{"version": 1, "ts": ts,
                         "kind": "proposed",
                         "detail": detail}],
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
                "family": family,
                "route": route,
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
        if to_state is not None and to_state not in LIVE_STATES:
            return []
        if close_reason is not None \
                and close_reason not in _CLOSE_REASONS:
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
        records: list[dict] = []
        if geometry_patch:
            if not isinstance(geometry_patch, dict):
                return []
            patch = {k: v for k, v in geometry_patch.items()
                     if k in ("entry", "stop", "targets",
                              "zone_id")}
            if scenario["state"] in POSITION_STATES:
                current = scenario.get("geometry") or {}
                if any(k in patch and patch[k] != current.get(k)
                       for k in ("entry", "stop")):
                    return []
            if not patch:
                return []
            merged = {**(scenario.get("geometry") or {}),
                      **copy.deepcopy(patch)}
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
            if reason is not None:
                # A refinement that makes the geometry insane
                # is refused whole: the book never carries a
                # geometry the proposal gate would refuse.
                return []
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
                 "kind": "stage", "stage": stage,
                 "detail": detail})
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
        if s1 is not None:
            scenario["s1"] = copy.deepcopy(s1)
        if groups_for is not None:
            if not isinstance(groups_for, (list, tuple)):
                return []
            scenario["evidence_groups"] = [
                g for g in groups_for
                if isinstance(g, str) and g.strip()]
        if groups_against is not None:
            if not isinstance(groups_against, (list, tuple)):
                return []
            scenario["counter_evidence_groups"] = [
                g for g in groups_against
                if isinstance(g, str) and g.strip()]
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
        for thesis in closed_theses or ():
            if not isinstance(thesis, dict):
                continue
            scenario = self.scenarios.get(thesis.get("id"))
            if scenario is None:
                continue
            reason = THESIS_CLOSE_REASONS.get(
                thesis.get("status"), "invalidated")
            records.append(self._close(
                scenario, ts=ts, close_reason=reason,
                stage=f"thesis_{thesis.get('status')}",
                detail=str(thesis.get("close_reason") or ""),
                situation_id=situation_id))
            if thesis.get("status") == "invalidated":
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
                        "detail": str(
                            thesis.get("close_reason") or "")}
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
                        "detail": str(
                            thesis.get("close_reason") or ""),
                        "situation_id": situation_id})
        if isinstance(active, dict):
            tid = active.get("id")
            if not isinstance(tid, str) or not tid.strip():
                self._persist()
                return records
            scenario = self.scenarios.get(tid)
            if scenario is None:
                self._seq += 1
                plan = active.get("plan")
                if not isinstance(plan, dict):
                    plan = {}
                scenario = {
                    "scenario_id": tid,
                    "family": THESIS_FAMILY,
                    "route": "judgment_thesis",
                    "authority": "live",
                    "direction": (active.get("direction")
                                  if active.get("direction")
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
                            c.get("text") for c in (
                                active.get("invalidation")
                                if isinstance(
                                    active.get("invalidation"),
                                    (list, tuple)) else [])
                            if isinstance(c, dict)]},
                    "validity": {
                        "formed_bar_ts": None,
                        "touch_ts": None,
                        "expires_ts": None,
                        "validity_bars": None},
                    "formed_situation_id": situation_id,
                    "parent_scenario_id":
                        active.get("supersedes"),
                    "thesis_id": tid,
                    "thesis_scenario":
                        active.get("scenario"),
                    "thesis_version":
                        active.get("version"),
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
                        "p": active.get("winner_p"),
                        "peak_p": active.get("peak_p"),
                        "state": active.get("state")
                        or "intact"},
                    "s1": None,
                    "version": (_exact_int(
                        active.get("version")) or 1),
                    "history": [{
                        "version": (_exact_int(
                            active.get("version")) or 1),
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
                    active.get("scenario")
                standing["p"] = active.get("winner_p")
                standing["peak_p"] = active.get("peak_p")
                standing["state"] = active.get("state") \
                    or standing.get("state") or "intact"
                scenario["thesis_version"] = \
                    active.get("version")
                if (_exact_int(active.get("version")) or 1) \
                        != (_exact_int(
                            scenario.get("version")) or 1):
                    scenario["version"] = (
                        _exact_int(active.get("version")) or 1)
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
        return "|".join(sorted((a, b)))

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
        raw_tickets = list(open_tickets or ())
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
        probs: dict = {}
        for entry in assessment.get("scenarios") or []:
            if not isinstance(entry, dict):
                continue
            name, raw_p = entry.get("name"), entry.get("p")
            if not isinstance(name, str) or name in probs:
                continue
            # A probability outside [0, 1] or non-finite is
            # corrupt: it must not poison standing/peak (a
            # NaN peak never recovers, a p=5 peak weakens
            # every honest later score).
            if isinstance(raw_p, bool) or not isinstance(
                    raw_p, (int, float)):
                continue
            try:
                p_value = float(raw_p)
            except OverflowError:
                continue
            if not math.isfinite(p_value) \
                    or not 0.0 <= p_value <= 1.0:
                continue
            probs[name] = p_value
        scores = []
        for scenario in sorted(
                self.scenarios.values(),
                key=lambda s: s["scenario_id"]):
            if scenario["state"] not in LIVE_STATES:
                continue
            direction = scenario.get("direction")
            direction = direction if direction in (1, -1) \
                and not isinstance(direction, bool) else 0
            side = scenario.get("thesis_scenario") or (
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
                        f"{peak:.4f} -> {p:.4f} (drop "
                        f"{peak - p:.4f} >= weaken drop "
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
                "winner": assessment.get("winner")
                if isinstance(assessment.get("winner"), str)
                else None,
                "winner_p": _prob_or_none(
                    assessment.get("winner_p")),
                "margin": _prob_or_none(
                    assessment.get("margin")),
                "direction": assessment.get("direction")
                if assessment.get("direction") in (1, -1, 0)
                and not isinstance(
                    assessment.get("direction"), bool)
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
            by_horizon[scenario.get("horizon")] = \
                by_horizon.get(scenario.get("horizon"), 0) + 1
            by_authority[scenario.get("authority")] = \
                by_authority.get(scenario.get("authority"),
                                 0) + 1
            if scenario["state"] in POSITION_STATES:
                slot = exposure.setdefault(
                    scenario.get("horizon"),
                    {"long": 0, "short": 0})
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
                    from .judgment_book import _identity_key
                    key = _identity_key(group)
                    name = group_names.setdefault(
                        key or group, group)
                    funders = group_funders.setdefault(name, [])
                    if scenario["scenario_id"] not in funders:
                        funders.append(scenario["scenario_id"])
            rows.append({
                "scenario_id": scenario["scenario_id"],
                "family": scenario.get("family"),
                "state": scenario["state"],
                "direction": scenario.get("direction"),
                "horizon": scenario.get("horizon"),
                "authority": scenario.get("authority"),
                "parent_scenario_id":
                    scenario.get("parent_scenario_id"),
                "version": scenario.get("version")})
        competing = [
            {"a": rel["a"], "b": rel["b"]}
            for rel in self.relationships.values()
            if rel.get("kind") == "competing"]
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
        if extras:
            if extras.get("judgment") is not None:
                summary["judgment"] = extras["judgment"]
            if extras.get("coverage_gap") is not None:
                summary["coverage_gap"] = \
                    extras["coverage_gap"]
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
