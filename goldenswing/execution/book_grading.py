"""Book-vs-S1 PAIRED GRADING (MarketSituation Pass 9).

Every scenario in the book is born stamped with the
situation it was formed under (``formed_situation_id`` —
Pass 0/1's snapshot id) and dies with a journaled close
reason.  Until this pass, nothing ever paired the two:
the book knew what it proposed and how each thesis ended,
but not WHICH market pictures produced theses that
survived.  Judgment's belief about that was assertion.

This module is the pairing.  For every closed scenario it
reads, from the journal's own records:

- the scenario's terminal fact (its ``close_reason``,
  verbatim from the book): ``invalidated`` — the thesis
  died by its own stated terms; ``filled`` — the scenario
  entered and its trade completed; ``expired`` — its
  validity window ran out unresolved; ``superseded`` /
  ``rejected`` / ``merged`` — closed by bookkeeping, and
  any other reason reads ``other``, counted, never
  silently renamed;
- the situation snapshot it was formed under, folded from
  the journal's ``situation`` snapshot records by id, and
  the CELL that snapshot describes for this scenario: its
  formation timeframe's structure phase, the scenario's
  direction against that timeframe's measured bias
  (with / against / flat / neutral), and the relationship
  kind live between its formation and trigger clocks.

Grades land per family and per cell:

- THESIS SURVIVAL = the share of graded closes that were
  NOT invalidated — a thesis survives when the market
  never proved it wrong inside its own terms (it filled,
  expired standing, or was superseded), and dies only on
  ``invalidated``.  The full outcome distribution rides
  beside the rate, so the definition is checkable from
  the record itself.
- A family or cell below the stated floor (20 graded
  closes) reads ``insufficient_data`` — its distribution
  is still reported, but no survival rate is dressed up
  as measured.
- Degenerate scenarios (geometry with no measurable risk:
  entry or stop absent, entry == stop, no targets) are
  excluded from every grade and counted beside them —
  their survival is undefined, not zero.
- A scenario whose formation situation was never folded
  (it predates this grading's window, or its snapshot
  scrolled past the carried set) is UNPAIRED: counted in
  its family's totals and in the unpaired count, graded
  into its family's outcome distribution, but into NO
  cell — the pairing is the mechanism, and an unpaired
  scenario is a stated fact, never a dropped row.
- Per family, the S1 cross-tab: of the graded scenarios
  S1 (the per-candidate Judgment core) took vs abstained
  on, how many were invalidated — the book's outcomes
  graded against S1's own calls, paired per scenario.

POSTURE: grading only.  Nothing here feeds a decision,
moves a parameter, or touches authority — the record is
evidence for the owner and for later passes, in the §G
discipline.  The cycle host is the unified self-audit
(same windows, same cadence, same state file, own key);
the runner feeds it the book's closed scenarios (the
book's persisted state is their durable form) and it
dedupes by scenario identity, so re-feeding is harmless.
"""
from __future__ import annotations

import copy
import math
from datetime import datetime, timezone


def _exact_sign(value) -> int:
    """Exactly +-1 (bool/string/fraction is no direction)."""
    if isinstance(value, bool):
        return 0
    if value in (1, -1) and isinstance(value, (int, float)):
        return int(value)
    return 0


def _count(value) -> int:
    """A non-negative exact count; junk reads 0.  String
    counts ("5") coerced through int() — a corrupt state
    file could inflate a grade."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return min(max(0, value), 10 ** 12)
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer() and value >= 0:
        return min(int(value), 10 ** 12)
    return 0


def _valid_id(value) -> bool:
    """0 is an identity, not absence (journal4c); bool and
    empty string are no identity."""
    return (isinstance(value, int)
            and not isinstance(value, bool)) or (
            isinstance(value, str) and bool(value))


def _damaged(value) -> bool:
    # Fail closed, exactly as book_evaluation._damaged: only
    # an exact zero/empty is an undamaged window.  A stated
    # "false" string is junk type, never parsed into a
    # boolean — corrupt is absent, not coerced (battery34:
    # "false" graded a window the sibling cycle degraded).
    return value not in (None, False, 0, 0.0, "")

#: Journal record type for one grading snapshot.
RECORD_TYPE = "book_grading"

#: Graded closes required before a family or cell survival
#: rate reads as measured (the house floor — E3 trust and
#: the promotion evaluations use the same 20).
MIN_GRADED = 20

#: Carried formation snapshots (one situation per H1 close:
#: the cap is months of snapshots) and folded scenario ids.
_SITUATION_CAP = 1500
_FOLDED_CAP = 8000

#: The book's terminal vocabulary (scenario_book's close
#: reasons).  A reason outside this set grades as "other".
KNOWN_OUTCOMES = ("invalidated", "expired", "filled",
                  "superseded", "rejected", "merged")

_PAIRING_BASIS = (
    "each closed scenario paired by its "
    "formed_situation_id to the journal's situation "
    "snapshot record of that id; the cell is the "
    "snapshot's formation-timeframe structure phase, the "
    "scenario's direction against that timeframe's "
    "measured bias, and the engine relationship kind "
    "between its formation and trigger clocks.  Thesis "
    "survival = graded closes not invalidated, over all "
    "graded closes; degenerate geometry excluded and "
    "counted; scenarios whose snapshot was never folded "
    "are unpaired — counted, graded into family totals, "
    "into no cell")


# ------------------------------------------------------------ state

def new_state() -> dict:
    """The standing state (rides inside the S3 audit state
    file, under its own key): carried formation snapshots,
    folded scenario identities, and the per-family /
    per-cell aggregates (counters only — the distributions
    are the state)."""
    return {
        "cycles": 0,
        "damaged_cycles": 0,
        "situations": {},
        "folded": [],
        "families": {},
        "cells": {},
        "totals": {
            "closed_seen": 0, "graded": 0,
            "degenerate_excluded": 0, "unpaired": 0,
            "cell_unknown": 0},
        "window_start": None,
        "last_snapshot": None,
        "last_journaled": None,
        "last_cycle_bar": None,
    }


def _aggregate() -> dict:
    return {"graded": 0,
            "outcomes": {name: 0 for name in
                         KNOWN_OUTCOMES + ("other",)}}


def _family_slot(state: dict, family: str) -> dict:
    if not isinstance(state["families"].get(family), dict):
        state["families"].pop(family, None)
    slot = state["families"].setdefault(family, {
        **_aggregate(),
        "degenerate_excluded": 0, "unpaired": 0,
        "cell_unknown": 0,
        "s1": {"take": {"graded": 0, "invalidated": 0},
               "abstain": {"graded": 0, "invalidated": 0},
               "none": 0},
    })
    # Persisted junk counts never crash or inflate a grade.
    slot["graded"] = _count(slot.get("graded"))
    outcomes_in = slot.get("outcomes")
    outcomes_in = outcomes_in if isinstance(outcomes_in, dict) \
        else {}
    slot["outcomes"] = {
        name: _count(outcomes_in.get(name))
        for name in KNOWN_OUTCOMES + ("other",)}
    for field in ("degenerate_excluded", "unpaired",
                  "cell_unknown"):
        slot[field] = _count(slot.get(field))
    if not isinstance(slot.get("s1"), dict):
        slot["s1"] = {"take": {"graded": 0, "invalidated": 0},
                      "abstain": {"graded": 0, "invalidated": 0},
                      "none": 0}
    for arm_name in ("take", "abstain"):
        arm = slot["s1"].get(arm_name)
        if not isinstance(arm, dict):
            arm = slot["s1"][arm_name] = {"graded": 0,
                                         "invalidated": 0}
        arm["graded"] = _count(arm.get("graded"))
        arm["invalidated"] = min(arm["graded"],
                                 _count(arm.get("invalidated")))
    slot["s1"]["none"] = _count(slot["s1"].get("none"))
    return slot


# ------------------------------------------------------------ pairing

def _fold_situations(state: dict, records: list[dict]
                     ) -> None:
    """Carry the compact cell-source of each journaled
    situation snapshot, keyed by its id (the full snapshot
    is the journal's; the grading needs only what a cell
    is made of)."""
    situations: dict = state["situations"]
    if not isinstance(records, (list, tuple)):
        records = []
    for row in records:
        if not isinstance(row, dict):
            continue
        if row.get("type") != "situation" \
                or row.get("kind") != "situation_snapshot":
            continue
        situation = row.get("situation")
        if not isinstance(situation, dict):
            continue
        sid = row.get("situation_id")
        if sid is None:
            sid = situation.get("situation_id")
        if not _valid_id(sid):
            continue
        if str(sid) in situations:
            # A snapshot is immutable history: a duplicate id
            # rewriting bias/phase re-paired every scenario
            # formed under the original.  First wins.
            continue
        per_tf = {}
        raw_per_tf = situation.get("per_tf")
        for tf, tf_state in (raw_per_tf.items()
                             if isinstance(raw_per_tf, dict)
                             else []):
            if not isinstance(tf, str) \
                    or not isinstance(tf_state, dict) \
                    or len(per_tf) >= 32:
                continue
            bias = tf_state.get("bias")
            phase = tf_state.get("structure_phase")
            per_tf[tf] = {
                "bias": bias if _exact_sign(bias) or bias in (0, 0.0)
                and not isinstance(bias, bool) else None,
                "structure_phase": phase[:64]
                if isinstance(phase, str) else None}
        rels = []
        raw_rels = situation.get("relationships")
        for rel in raw_rels if isinstance(
                raw_rels, (list, tuple)) else []:
            if isinstance(rel, dict) and len(rels) < 128:
                rels.append({
                    field: (rel.get(field)[:64]
                            if isinstance(rel.get(field), str)
                            else None)
                    for field in ("htf", "ltf", "kind",
                                  "source")})
        snap_ts = row.get("ts")
        situations[str(sid)] = {
            "per_tf": per_tf, "relationships": rels,
            "ts": snap_ts[:64] if isinstance(snap_ts, str)
            and snap_ts else None}
    overflow = len(situations) - _SITUATION_CAP
    if overflow > 0:
        for key in list(situations)[:overflow]:
            del situations[key]


def _cell_of(scenario: dict, snap: dict) -> str | None:
    """The situation cell a scenario was formed in, from
    its OWN declared clocks and the paired snapshot — or
    None when the snapshot carries no state for the
    scenario's formation timeframe (the cell is then
    unmeasurable, stated as such)."""
    clocks = scenario.get("clocks")
    if not isinstance(clocks, dict):
        clocks = {}
    ftf = clocks.get("formation_tf")
    ttf = clocks.get("trigger_tf")
    if not isinstance(ftf, str) or not ftf:
        return None
    per_tf = snap.get("per_tf") if isinstance(snap, dict) else None
    tf_state = per_tf.get(ftf) if isinstance(per_tf, dict) else None
    if not isinstance(tf_state, dict):
        return None
    direction = _exact_sign(scenario.get("direction"))
    raw_bias = tf_state.get("bias")
    bias = _exact_sign(raw_bias)
    if direction == 0:
        alignment = "neutral"
    elif raw_bias is None or isinstance(raw_bias, bool) or (
            bias == 0 and raw_bias not in (0, 0.0)):
        alignment = "unknown"
    elif bias == 0:
        alignment = "flat"
    elif bias == direction:
        alignment = "with"
    else:
        alignment = "against"
    rel_kind = "none"
    rels = snap.get("relationships")
    for rel in rels if isinstance(rels, (list, tuple)) else []:
        if not isinstance(rel, dict):
            continue
        if rel.get("source") not in (None, "engine"):
            continue
        if rel.get("htf") == ftf and rel.get("ltf") == ttf \
                and rel.get("kind"):
            rel_kind = str(rel["kind"])
            break
    phase = tf_state.get("structure_phase")
    phase = phase[:64] if isinstance(phase, str) and phase \
        else "unknown"
    return f"{ftf}:{phase}:{alignment}:rel={rel_kind}"


def _is_degenerate(scenario: dict) -> bool:
    """Geometry with no measurable risk cannot be graded:
    a survival read needs an invalidation price distinct
    from the entry and at least one target."""
    geometry = scenario.get("geometry")
    if not isinstance(geometry, dict):
        return True
    def _price(value):
        if isinstance(value, bool) \
                or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) \
            and 0 < number <= 10 ** 7 else None

    entry_f = _price(geometry.get("entry"))
    stop_f = _price(geometry.get("stop"))
    if entry_f is None or stop_f is None or entry_f == stop_f:
        return True
    # Sub-tick risk distance is no measurable geometry
    # (gold tick 0.01) — excluded, never graded as survival.
    if abs(entry_f - stop_f) < 0.01:
        return True
    targets = geometry.get("targets")
    if not isinstance(targets, (list, tuple)) or not targets \
            or len(targets) > 64:
        return True
    for target in targets:
        target_f = _price(target)
        if target_f is None or abs(target_f - entry_f) < 0.01:
            return True
    return False


def _instant(value):
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        ts = datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts if 1980 <= ts.year <= 2100 else None


def _after(snap_ts, closed_ts) -> bool:
    """Snapshot instant after close instant (lookahead).
    String order lies across UTC offsets; when both stamps
    parse, instants decide.  Unparseable stamps keep the old
    string rule only when both are plain strings."""
    snap_i, closed_i = _instant(snap_ts), _instant(closed_ts)
    if snap_i is not None and closed_i is not None:
        return snap_i > closed_i
    return isinstance(snap_ts, str) and isinstance(
        closed_ts, str) and snap_ts > closed_ts


def _grade_one(state: dict, scenario: dict) -> None:
    raw_family = scenario.get("family")
    family = (raw_family[:256] if isinstance(raw_family, str)
              and raw_family else
              str(raw_family) if isinstance(raw_family, int)
              and not isinstance(raw_family, bool) else "?")
    slot = _family_slot(state, family)
    totals = state["totals"]
    totals["closed_seen"] = _count(totals.get("closed_seen")) + 1
    closed_ts = scenario.get("closed_ts")
    if isinstance(closed_ts, str) and closed_ts and (
            not isinstance(state.get("window_start"), str)
            or closed_ts < state["window_start"]):
        state["window_start"] = closed_ts
    if _is_degenerate(scenario):
        totals["degenerate_excluded"] = _count(
            totals.get("degenerate_excluded")) + 1
        slot["degenerate_excluded"] = _count(
            slot.get("degenerate_excluded")) + 1
        return
    reason = str(scenario.get("close_reason") or "")
    outcome = reason if reason in KNOWN_OUTCOMES else "other"
    slot["graded"] += 1
    slot["outcomes"][outcome] += 1
    totals["graded"] = _count(totals.get("graded")) + 1
    # S1 cross-tab: what the per-candidate core said about
    # this scenario, graded by what the book recorded.
    s1 = scenario.get("s1")
    decision = (s1 or {}).get("decision") \
        if isinstance(s1, dict) else None
    if decision in ("take", "abstain"):
        arm = slot["s1"][decision]
        arm["graded"] += 1
        if outcome == "invalidated":
            arm["invalidated"] += 1
    else:
        slot["s1"]["none"] = _count(slot["s1"].get("none")) + 1
    # The situation pairing.
    sid = scenario.get("formed_situation_id")
    snap = state["situations"].get(str(sid)) \
        if _valid_id(sid) else None
    if isinstance(snap, dict) and _after(
            snap.get("ts"), scenario.get("closed_ts")):
        # A snapshot timestamped after the scenario closed
        # cannot be the picture it was formed under
        # (journal4c lookahead pairing): unpaired, no cell.
        snap = None
    if snap is None:
        totals["unpaired"] = _count(totals.get("unpaired")) + 1
        slot["unpaired"] = _count(slot.get("unpaired")) + 1
        return
    cell = _cell_of(scenario, snap)
    if cell is None:
        totals["cell_unknown"] = _count(
            totals.get("cell_unknown")) + 1
        slot["cell_unknown"] = _count(
            slot.get("cell_unknown")) + 1
        return
    if not isinstance(state["cells"].get(cell), dict):
        state["cells"].pop(cell, None)
    cell_slot = state["cells"].setdefault(cell, _aggregate())
    cell_slot["graded"] = _count(cell_slot.get("graded"))
    cell_outcomes = cell_slot.get("outcomes")
    cell_outcomes = cell_outcomes if isinstance(
        cell_outcomes, dict) else {}
    cell_slot["outcomes"] = {
        name: _count(cell_outcomes.get(name))
        for name in KNOWN_OUTCOMES + ("other",)}
    cell_slot["graded"] += 1
    cell_slot["outcomes"][outcome] += 1


# ------------------------------------------------------------ snapshot

def _row(slot: dict) -> dict:
    if not isinstance(slot, dict):
        slot = {}
    graded = _count(slot.get("graded"))
    outcomes_in = slot.get("outcomes")
    outcomes_in = outcomes_in if isinstance(outcomes_in, dict) \
        else {}
    outcomes = {name: _count(outcomes_in.get(name))
                for name in KNOWN_OUTCOMES + ("other",)}
    invalidated = min(graded, outcomes["invalidated"])
    # A distribution that does not sum to graded is corrupt
    # state: report it, never dress it as measured.
    consistent = sum(outcomes.values()) == graded
    return {
        "graded": graded,
        "outcomes": outcomes,
        "invalidated": invalidated,
        # An inconsistent distribution (outcomes do not sum
        # to graded — e.g. 30 invalidated over 25 graded) is
        # corrupt state: survival is absent, never a clamped
        # 0.0 dressed as a measured rate (battery34).
        "survival_rate": (
            round((graded - invalidated) / graded, 4)
            if graded and consistent else None),
        "status": ("measured" if graded >= MIN_GRADED
                   and consistent else "insufficient_data"),
    }


def _s1_snapshot(slot) -> dict:
    """Sanitized deep copy — the snapshot aliased the
    standing s1 dict, so mutating a report rewrote state."""
    s1 = slot.get("s1") if isinstance(slot, dict) else None
    s1 = s1 if isinstance(s1, dict) else {}
    out = {}
    for arm_name in ("take", "abstain"):
        arm = s1.get(arm_name)
        arm = arm if isinstance(arm, dict) else {}
        graded = _count(arm.get("graded"))
        out[arm_name] = {
            "graded": graded,
            "invalidated": min(graded,
                               _count(arm.get("invalidated")))}
    out["none"] = _count(s1.get("none"))
    return out


def _totals_snapshot(totals_in) -> dict:
    if not isinstance(totals_in, dict):
        return {}
    totals = {k: _count(v) for k, v in totals_in.items()}
    closed = totals.get("closed_seen", 0)
    graded = totals.get("graded", 0)
    degenerate = totals.get("degenerate_excluded", 0)
    if graded + degenerate != closed \
            or totals.get("unpaired", 0) > graded \
            or totals.get("cell_unknown", 0) > graded:
        # Forged/corrupt totals are withheld, never dressed
        # as measured counts beside honest family rows.
        return {k: None for k in totals}
    return totals


def snapshot(state: dict) -> dict:
    """The grading table over the standing state: per
    family (with its S1 cross-tab and pairing counts) and
    per situation cell."""
    if not isinstance(state, dict):
        state = new_state()
    families: dict[str, dict] = {}
    families_in = state.get("families")
    for family, slot in sorted(
            (families_in.items()
             if isinstance(families_in, dict) else []),
            key=lambda kv: str(kv[0])):
        row = _row(slot)
        row.update({
            "degenerate_excluded": _count(
                slot.get("degenerate_excluded")
                if isinstance(slot, dict) else 0),
            "unpaired": _count(slot.get("unpaired")
                               if isinstance(slot, dict) else 0),
            "cell_unknown": _count(
                slot.get("cell_unknown")
                if isinstance(slot, dict) else 0),
            "s1": _s1_snapshot(slot),
        })
        families.setdefault(str(family), row)
    cells_in = state.get("cells")
    cells: dict[str, dict] = {}
    for key, slot in sorted(
            (cells_in.items()
             if isinstance(cells_in, dict) else []),
            key=lambda kv: str(kv[0])):
        cells.setdefault(str(key), _row(slot))
    window_start = state.get("window_start")
    return {
        "floors": {"min_graded": MIN_GRADED},
        "pairing_basis": _PAIRING_BASIS,
        "window_start": window_start
        if isinstance(window_start, str) else None,
        "totals": _totals_snapshot(state.get("totals")),
        "families": families,
        "cells": cells,
    }


# ------------------------------------------------------------ the cycle

def cycle(*, state: dict, records: list[dict],
          closed_scenarios: list[dict] | None = None,
          now=None, damaged_lines: int = 0,
          window: dict | None = None,
          run_id: str | None = None,
          bar: str | None = None) -> dict | None:
    """One grading cycle (the self-audit's contract): fold
    the window's situation snapshots, grade every closed
    scenario not yet folded, and return the journal record
    when the table changed — or None.  The FIRST cycle
    always journals.  A damaged window degrades the cycle
    (counted, nothing folded)."""
    if not isinstance(state, dict):
        raise TypeError("state must be a dict")
    for key, value in new_state().items():
        state.setdefault(key, value)
    for key in ("situations", "families", "cells", "totals"):
        if not isinstance(state.get(key), dict):
            state[key] = new_state()[key]
    for field in ("closed_seen", "graded",
                  "degenerate_excluded", "unpaired",
                  "cell_unknown"):
        state["totals"][field] = _count(
            state["totals"].get(field))
    if not isinstance(state.get("window_start"), str):
        state["window_start"] = None
    if _damaged(damaged_lines):
        state["damaged_cycles"] = _count(
            state.get("damaged_cycles")) + 1
        return None
    _fold_situations(state, records)
    folded_in = state.get("folded")
    # Insertion order is the dedupe memory (journal4c): the
    # old sorted() cap evicted by spelling, so a just-graded
    # scenario whose id sorted early was forgotten instantly
    # and re-graded on re-feed.  FIFO evicts the oldest.
    folded_list: list[str] = []
    folded: set = set()
    for item in folded_in if isinstance(
            folded_in, (list, tuple)) else []:
        if _valid_id(item) and str(item) not in folded:
            folded.add(str(item))
            folded_list.append(str(item))
    scenarios = closed_scenarios if isinstance(
        closed_scenarios, (list, tuple)) else []
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            continue
        sid = scenario.get("scenario_id")
        if not _valid_id(sid) or str(sid) in folded:
            continue
        folded.add(str(sid))
        folded_list.append(str(sid))
        _grade_one(state, scenario)
    state["folded"] = folded_list[-_FOLDED_CAP:]
    snap = snapshot(state)
    state["last_snapshot"] = copy.deepcopy(snap)
    state["last_cycle_bar"] = bar if isinstance(bar, str) else None
    if snap == state.get("last_journaled"):
        return None
    state["cycles"] = _count(state.get("cycles")) + 1
    state["last_journaled"] = copy.deepcopy(snap)
    return {
        "type": RECORD_TYPE,
        "bar": bar if isinstance(bar, str) else None,
        "run_id": run_id if isinstance(run_id, str) else None,
        "window": copy.deepcopy(window)
        if isinstance(window, dict) else None,
        **copy.deepcopy(snap),
        "note": (
            "Book-vs-S1 paired grading: every closed "
            "scenario's outcome paired to the situation "
            "snapshot it was formed under — thesis survival "
            "per family and per situation cell, degenerate "
            "geometry excluded and counted, unpaired "
            "scenarios counted, never dropped.  Grading "
            "only: this record feeds no decision and moves "
            "no authority."),
    }


def evaluate_closed(records: list[dict],
                    closed_scenarios: list[dict], *,
                    now=None) -> dict:
    """One-shot grading over a complete record list + the
    book's closed scenarios: the same fold the live cycle
    performs, over a fresh state."""
    state = new_state()
    cycle(state=state, records=records,
          closed_scenarios=closed_scenarios, now=now)
    return state["last_snapshot"]


# ------------------------------------------------------------ rendering

def _pct(value) -> str:
    if isinstance(value, bool):
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{v:.0%}" if math.isfinite(v) and 0.0 <= v <= 1.0 \
        else "—"


def render_lines(state: dict) -> list[str]:
    """The /status block, plain words first: per family,
    the graded count, the invalidated count, and the
    survival rate — or insufficient_data with the n
    named."""
    if not isinstance(state, dict):
        state = {}
    snap = state.get("last_snapshot")
    if not isinstance(snap, dict) or not snap:
        return [("book grading (Pass 9): no grading cycle "
                 "has run yet — thesis survival per family "
                 "and per situation cell lands here once the "
                 "self-audit cycle journals it")]
    totals_in = snap.get("totals")
    totals_in = totals_in if isinstance(totals_in, dict) else {}
    totals = {k: _count(totals_in.get(k)) for k in
              ("graded", "unpaired", "degenerate_excluded")}
    lines = [
        (f"book grading (Pass 9): {totals.get('graded', 0)} "
         f"closed scenarios graded against the situation "
         f"they were formed under · "
         f"{totals.get('unpaired', 0)} unpaired (snapshot "
         f"never folded) · "
         f"{totals.get('degenerate_excluded', 0)} degenerate "
         f"excluded · floor {MIN_GRADED} graded for a "
         f"measured rate")]
    damaged = _count(state.get("damaged_cycles"))
    if damaged:
        lines.append(
            f"  journal damage degraded {damaged} cycle(s) "
            "— those windows were not graded, never guessed")
    families = snap.get("families")
    families = families if isinstance(families, dict) else {}
    for family, row in families.items():
        if not isinstance(row, dict):
            continue
        row = {**row, "graded": _count(row.get("graded"))}
        outcomes_in = row.get("outcomes")
        outcomes_in = outcomes_in if isinstance(
            outcomes_in, dict) else {}
        outcomes = {k: _count(outcomes_in.get(k)) for k in
                    ("invalidated", "filled", "expired")}
        # Measured is derived, never believed (journal4c): a
        # forged snapshot dressed 1 graded close at 500%
        # survival as measured.
        outcomes_all = row.get("outcomes")
        outcomes_all = outcomes_all if isinstance(
            outcomes_all, dict) else {}
        rate = row.get("survival_rate")
        measured = (
            row.get("status") == "measured"
            and row.get("graded", 0) >= MIN_GRADED
            and isinstance(rate, (int, float))
            and not isinstance(rate, bool)
            and math.isfinite(float(rate))
            and 0.0 <= float(rate) <= 1.0
            and sum(_count(outcomes_all.get(name))
                    for name in KNOWN_OUTCOMES + ("other",))
            == row.get("graded", 0))
        if measured:
            head = (f"  {family}: survival "
                    f"{_pct(row.get('survival_rate'))} over "
                    f"{row.get('graded')} graded "
                    f"(invalidated {outcomes.get('invalidated', 0)}, "
                    f"filled {outcomes.get('filled', 0)}, "
                    f"expired {outcomes.get('expired', 0)})")
        else:
            head = (f"  {family}: not enough data yet — "
                    f"{row.get('graded', 0)}/{MIN_GRADED} "
                    f"graded closes (invalidated "
                    f"{outcomes.get('invalidated', 0)}, filled "
                    f"{outcomes.get('filled', 0)}, expired "
                    f"{outcomes.get('expired', 0)})")
        s1 = _s1_snapshot(row)
        take = s1["take"]
        abstain = s1["abstain"]
        if take.get("graded") or abstain.get("graded"):
            head += (
                f" · S1 took {take.get('graded', 0)} "
                f"({take.get('invalidated', 0)} invalidated), "
                f"abstained {abstain.get('graded', 0)} "
                f"({abstain.get('invalidated', 0)} "
                f"invalidated)")
        lines.append(head)
    cells = snap.get("cells")
    cells = cells if isinstance(cells, dict) else {}
    measured_cells = [
        key for key, row in cells.items()
        if isinstance(row, dict)
        and row.get("status") == "measured"
        and _count(row.get("graded")) >= MIN_GRADED
        and isinstance(row.get("survival_rate"), (int, float))
        and not isinstance(row.get("survival_rate"), bool)
        and 0.0 <= float(row["survival_rate"]) <= 1.0]

    def _rate(row):
        value = row.get("survival_rate")
        return float(value) if isinstance(value, (int, float)) \
            and not isinstance(value, bool) \
            and math.isfinite(float(value)) else 0.0

    thin_cells = len(cells) - len(measured_cells)
    if measured_cells:
        best = max(measured_cells, key=lambda key: (
            _rate(cells[key]), _count(cells[key].get("graded"))))
        row = {**cells[best],
               "graded": _count(cells[best].get("graded"))}
        lines.append(
            f"  most durable cell: {best} — survival "
            f"{_pct(row.get('survival_rate'))} over "
            f"{row.get('graded')} graded")
    if thin_cells:
        lines.append(
            f"  {thin_cells} situation cell(s) below the "
            f"floor — distributions in the journal record, "
            f"rates not dressed up as measured")
    return lines
