"""Judgment core S2 (owner spec approved 2026-11-02): the
five-scenario market read, the trade plan, and thesis maintenance.

S1 (judgment.py) judges ONE candidate at a time.  S2 sits above
it: on every evaluation cycle the core reads the WHOLE market —
the bedrock regime, posture, day type, ADR state, SMT and the
desk's own candidate flow — and maintains ONE live thesis:

- five competing scenarios are priced every cycle: **bullish**,
  **bearish**, **range**, **reversal**, **continuation**;
- the winner is chosen openly: it carries the evidence lines that
  fund it and the named conditions that would invalidate it;
- a directional winner becomes a THESIS with an actionable plan
  (entry conditions, invalidation, target, execution method,
  management horizon — seeded from the freshest aligned candidate
  when the desk has one, scenario-only otherwise);
- the thesis is MAINTAINED across cycles: refreshed while it
  keeps winning, invalidated the cycle its named conditions are
  observed, superseded when a rival scenario wins decisively,
  expired when validity conviction collapses under continuous
  re-judgment (owner 2026-12-12: never on a horizon clock or a
  range-challenge count — age and challenges are evidence).
  Every transition is a journal event; history is preserved,
  never silently overwritten.

REVISION (owner approval 2026-11-04, the missed-move program):
maintenance above was not enough — the Nov 3 bearish thesis
stated its own invalidation price (3944.42) and then journaled
nothing while price ran through it to 4046, because the keeper
never saw price and erosion short of a named trigger was
invisible.  The lifecycle now REVISES:

- every surviving cycle re-prices the thesis's own scenario
  against the fresh assessment; a material erosion of its
  probability from its peak (structure intact, no trigger
  fired) journals ``thesis_weakened`` — a new thesis VERSION
  (version + supersedes pointer + the exact evidence: scenario
  probabilities before/after and the facts that moved) — and
  the thesis stands, weakened, still parenting its setups;
- the thesis's stated invalidation terms are evaluated AS DATA
  every cycle: the named triggers (regime flip, structure
  break) AND the plan's ``invalidation_price`` — a price cross
  invalidates exactly like a named trigger;
- a decisive rival REPLACES the thesis: the old one closes
  ``superseded`` and the new thesis record points back at it
  (``supersedes``), so version history is a chain, not a pile;
- candidates aligned with the live thesis are adopted as its
  CHILD setups (registered on the thesis, refreshed on
  re-emission); when a thesis closes, its unfilled children are
  journaled ``thesis_orphaned`` — never silently dropped.

DEPLOYMENT (owner ruling 2026-11-04): S1 stays shadow-only.
This S2 lifecycle is DEMO-ACTIVE for its own children: the
runner's shared order boundary (``_place_live_order``) consults
``gate_check`` and journals an orphaned child's parent state
as evidence (survey 4.3: it never cuts — the desk's own path
decides) — children of a live thesis and
independent, never-parented flow pass untouched.  The keeper
still never sizes, never steers independent playbooks, and the
friction gate / risk safeguards stay outside it, untouched.
Analytical confidence and evidence quality are carried as
SEPARATE fields, never blended.  Like S1, this is the
deterministic baseline — stated priors and response constants,
no fitted probabilities — that a later learned rung must beat
on chronological walk-forward.

PERSISTENCE (WS4 episode-replay residual #1, 2026-11-04): the
replay of the Nov 3–4 episode proved the keeper's state did
not survive engine restarts — journaled assessments stop at
16:00Z on Nov 3, Nov 4 runs journaled none, and the successor
thesis was still "active" at the 06:00Z scan only because each
restarted run re-created its own keeper from nothing.  A
thesis invalidated before a restart could equally wake up
active after one.  The keeper now snapshots its FULL state
(the live thesis with its version/state/children, the closed
history, the orphan set the order boundary recognises, the id
sequence) to an atomic JSON store beside the journal — the
SetupLifecycleStore pattern: tmp + fsync + rename, written on
EVERY mutation, never flushed at shutdown — and the runner
restores it at the first thesis-layer touch of a new run,
journaling the restoration.  A state file that cannot be
trusted refuses the thesis layer loudly (named event + note);
no keeper is ever started from a guessed-empty state while a
state file exists.
"""
from __future__ import annotations

import copy
import json
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..finite import clamp_finite

SCENARIOS = ("bullish", "bearish", "range", "reversal",
             "continuation")
DIRECTIONAL = ("bullish", "bearish", "reversal", "continuation")

#: Scenario priors (stated, not fitted).
PRIORS = {"bullish": 0.22, "bearish": 0.22, "range": 0.24,
          "reversal": 0.14, "continuation": 0.18}

#: DEPRECATED horizon/challenge defaults (owner 2026-12-12):
#: kept so old configs load; neither expires a thesis.
DEFAULT_TTL_HOURS = 24.0
DEFAULT_MIN_MARGIN = 0.08
DEFAULT_SWITCH_MARGIN = 0.05
DEFAULT_RANGE_CHALLENGE_LIMIT = 3
HEARTBEAT_SECONDS = 1800.0

#: Revision defaults (stated constants, like the priors): a
#: thesis whose own scenario probability falls this far from
#: its peak is WEAKENED (journaled, new version, thesis stands);
#: recovery to within the band of the peak clears the weakened
#: state.  Neither touches structure — a structural break is an
#: invalidation, never a weakening.
DEFAULT_WEAKEN_DROP = 0.10
DEFAULT_RECOVER_BAND = 0.03

#: How long after a thesis closes its orphaned children are
#: still recognised at the order boundary (the armed window: a
#: setup registered under the thesis can only be mid-flight
#: briefly — pendings arm inside an H1 window).  After it, a
#: re-emitted setup is the desk's own fresh candidate again.
ORPHAN_WINDOW_SECONDS = 3600.0

#: Child matching at the boundary uses the same at-level
#: tolerance as the Step-15 thesis-twin duplicate guard.
CHILD_MATCH_ATR_FRACTION = 0.25

#: Durable keeper state (WS4 residual #1): envelope identity
#: for the snapshot file.  A file that is not exactly this
#: kind/version is not keeper state and is never guessed at.
STATE_KIND = "judgment_thesis_state"
STATE_VERSION = 1

#: Keys a state snapshot must carry (the saved_ts stamp is
#: added by the store at write time and read opportunistically).
STATE_KEYS = ("seq", "active", "history", "last_emit",
              "range_challenges", "last_orphans",
              "orphan_close", "pending_supersedes")

#: The terminal statuses a closed thesis may carry in history.
CLOSED_THESIS_STATUSES = ("invalidated", "expired",
                          "superseded")


class ThesisStateError(RuntimeError):
    """Keeper state cannot be safely read, written or trusted.

    Raised with the SPECIFIC gap named (torn JSON, a missing
    field, an impossible status) — the runner journals it and
    disables the thesis layer for the run rather than starting
    from a guessed-empty keeper."""


class ThesisStateStore:
    """Durable keeper state: one atomic JSON snapshot beside
    the journal — the SetupLifecycleStore pattern (tmp write +
    fsync + rename, so a crash mid-write never leaves a torn
    file as the state of record).  The keeper writes on every
    mutation; this class owns only the file and its envelope.
    Semantic validation of the thesis records themselves lives
    on the keeper (``ThesisKeeper._validate_state``)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.exists()

    def save(self, state: dict) -> None:
        payload = dict(state)
        payload["saved_ts"] = time.time()
        try:
            text = json.dumps(payload, default=str)
        except (TypeError, ValueError) as exc:
            raise ThesisStateError(
                f"thesis state is not serializable: {exc}"
            ) from exc
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(
                self.path.suffix + ".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            try:  # the rename itself durable, where supported
                dfd = os.open(str(self.path.parent), os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
        except OSError as exc:
            raise ThesisStateError(
                f"thesis state write failed: {exc}") from exc

    def load(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ThesisStateError(
                f"thesis state unreadable: {exc}") from exc
        try:
            state = json.loads(raw)
        except ValueError as exc:
            raise ThesisStateError(
                f"thesis state is torn (invalid JSON: {exc})"
            ) from exc
        if not isinstance(state, dict):
            raise ThesisStateError(
                "thesis state is not a state object "
                f"(got {type(state).__name__})")
        if state.get("kind") != STATE_KIND:
            raise ThesisStateError(
                f"thesis state kind is {state.get('kind')!r}, "
                f"expected {STATE_KIND!r}")
        if state.get("version") != STATE_VERSION:
            raise ThesisStateError(
                f"thesis state version is "
                f"{state.get('version')!r}, expected "
                f"{STATE_VERSION}")
        missing = [k for k in STATE_KEYS if k not in state]
        if missing:
            raise ThesisStateError(
                "thesis state is missing keys: "
                + ", ".join(missing))
        return state


@dataclass(frozen=True)
class ThesisConfig:
    ttl_hours: float = DEFAULT_TTL_HOURS
    min_margin: float = DEFAULT_MIN_MARGIN
    switch_margin: float = DEFAULT_SWITCH_MARGIN
    range_challenge_limit: int = DEFAULT_RANGE_CHALLENGE_LIMIT
    heartbeat_seconds: float = HEARTBEAT_SECONDS
    weaken_drop: float = DEFAULT_WEAKEN_DROP
    recover_band: float = DEFAULT_RECOVER_BAND


def _parse_regime_label(label) -> dict:
    out = {"direction": None, "structure": None,
           "volatility": None, "phase": None, "session": None}
    if not label:
        return out
    parts = str(label).split("/")
    for key, part in zip(out, parts):
        out[key] = part or None
    return out


def _fund(scores: dict, why: dict, name: str, amount: float,
          line: str) -> None:
    scores[name] += amount
    if amount > 0:
        why[name].append(line)


def assess_market(*, context: dict | None,
                  flow: dict | None = None) -> dict:
    """Price the five scenarios for one evaluation cycle.

    ``context`` is the runner's decision context (regime label,
    posture, day type, ADR, session, SMT).  ``flow`` summarises
    the desk's recent candidate flow:
    ``{"evaluated_long": n, "evaluated_short": n,
       "qualified_long": n, "qualified_short": n}`` — the desk's
    own engines voting with their feet.  Absent inputs abstain.
    """
    context = context or {}
    flow = flow or {}
    regime = _parse_regime_label(context.get("regime"))
    direction_word = regime.get("direction")
    regime_dir = {"up": 1, "down": -1}.get(str(direction_word or ""))
    structure = str(regime.get("structure") or "").lower()
    phase = str(regime.get("phase") or "").lower()
    volatility = str(regime.get("volatility") or "").lower()
    posture = str(context.get("posture") or "").lower()
    adr_state = str(context.get("adr_state") or "").lower()
    adr_pct = context.get("adr_pct")
    smt = str(context.get("smt") or "").lower()

    scores = {name: 0.0 for name in SCENARIOS}
    why: dict[str, list[str]] = {name: [] for name in SCENARIOS}
    evidence_lines = 0

    if regime_dir:
        evidence_lines += 1
        side = "bullish" if regime_dir > 0 else "bearish"
        _fund(scores, why, side, 1.2,
              f"regime direction is {direction_word}")
        if structure in ("clean_trend", "breakout", "trend"):
            _fund(scores, why, "continuation", 0.9,
                  f"structure {structure} carries the direction")
    if structure in ("clean_trend", "breakout", "trend"):
        evidence_lines += 1
        _fund(scores, why, "range", -1.0, "")
    elif structure in ("range", "compression", "choppy"):
        evidence_lines += 1
        _fund(scores, why, "range", 1.2,
              f"structure is {structure}")
        _fund(scores, why, "continuation", -0.6, "")
    elif structure == "reversal":
        evidence_lines += 1
        _fund(scores, why, "reversal", 1.1,
              "structure is classified reversal")
    if phase == "manipulation":
        evidence_lines += 1
        _fund(scores, why, "reversal", 0.5,
              "phase is manipulation — moves are suspect")
    elif phase == "distribution":
        evidence_lines += 1
        _fund(scores, why, "bearish", 0.4,
              "phase is distribution")
        _fund(scores, why, "reversal", 0.3, "")
    elif phase == "accumulation":
        evidence_lines += 1
        _fund(scores, why, "bullish", 0.4,
              "phase is accumulation")
    exhausted = adr_state == "exhausted" or (
        isinstance(adr_pct, (int, float)) and adr_pct >= 90.0)
    if exhausted:
        evidence_lines += 1
        _fund(scores, why, "reversal", 0.6,
              "ADR is exhausted — the day's range is spent")
        _fund(scores, why, "continuation", -0.5, "")
        _fund(scores, why, "range", 0.3, "")
    if volatility == "spike":
        evidence_lines += 1
        _fund(scores, why, "reversal", 0.3,
              "volatility is spiking")
        _fund(scores, why, "range", -0.4, "")
    if smt:
        evidence_lines += 1
        if "diverg" in smt:
            _fund(scores, why, "reversal", 0.5,
                  f"SMT divergence ({smt})")
        elif "confirm" in smt:
            _fund(scores, why, "continuation", 0.4,
                  f"SMT confirmation ({smt})")
    if "defensive" in posture or "risk_off" in posture:
        evidence_lines += 1
        _fund(scores, why, "range", 0.3,
              f"posture is {posture}")

    ev_long = int(flow.get("evaluated_long") or 0)
    ev_short = int(flow.get("evaluated_short") or 0)
    q_long = int(flow.get("qualified_long") or 0)
    q_short = int(flow.get("qualified_short") or 0)
    total_ev = ev_long + ev_short
    if total_ev >= 3:
        evidence_lines += 1
        skew = (ev_long - ev_short) / total_ev
        if abs(skew) >= 0.2:
            side = "bullish" if skew > 0 else "bearish"
            _fund(scores, why, side, 0.25 * abs(skew) * 2,
                  f"candidate flow skews {side} "
                  f"({ev_long} long vs {ev_short} short evaluated)")
    total_q = q_long + q_short
    if total_q >= 1:
        evidence_lines += 1
        qskew = (q_long - q_short) / max(total_q, 1)
        if qskew:
            side = "bullish" if qskew > 0 else "bearish"
            _fund(scores, why, side, 0.5 * abs(qskew),
                  f"qualified flow skews {side} "
                  f"({q_long} long vs {q_short} short qualified)")

    weights = {name: PRIORS[name] * math.exp(scores[name])
               for name in SCENARIOS}
    total_w = sum(weights.values())
    probs = {name: weights[name] / total_w for name in SCENARIOS}
    ranked = sorted(SCENARIOS, key=lambda n: probs[n], reverse=True)
    winner = ranked[0]
    runner_up = ranked[1]
    margin = probs[winner] - probs[runner_up]

    if winner in ("bullish", "continuation"):
        win_dir = regime_dir if regime_dir else (
            1 if winner == "bullish" else 0)
        if winner == "bullish" and not regime_dir:
            win_dir = 1
    elif winner == "bearish":
        win_dir = regime_dir if regime_dir else -1
        if not regime_dir:
            win_dir = -1
    elif winner == "reversal":
        win_dir = -regime_dir if regime_dir else 0
    else:
        win_dir = 0

    invalidation = _invalidation_for(winner, win_dir)
    confidence = min(1.0, 0.25 + 0.6 * margin + 0.05 * evidence_lines)
    quality = min(1.0, evidence_lines / 6.0)

    return {
        "scenarios": [
            {"name": name, "p": round(probs[name], 4),
             "why": why[name]} for name in ranked],
        "winner": winner,
        "winner_p": round(probs[winner], 4),
        "margin": round(margin, 4),
        "direction": win_dir,
        "invalidation": invalidation,
        "analytical_confidence": round(confidence, 4),
        "evidence_quality": round(quality, 4),
        "inputs": {
            "regime": context.get("regime"),
            "posture": context.get("posture"),
            "day_type": context.get("day_type"),
            "adr_pct": adr_pct,
            "adr_state": context.get("adr_state"),
            "smt": context.get("smt"),
            "flow": dict(flow),
        },
    }


def _invalidation_for(winner: str, win_dir: int) -> list[dict]:
    """Named invalidation conditions for a scenario: human text
    plus the machine-checkable trigger the keeper watches."""
    if winner == "bullish":
        return [
            {"text": "regime direction turns down",
             "trigger": "regime_direction_down"},
            {"text": "structure breaks into reversal against longs",
             "trigger": "structure_reversal_against"},
        ]
    if winner == "bearish":
        return [
            {"text": "regime direction turns up",
             "trigger": "regime_direction_up"},
            {"text": "structure breaks into reversal against shorts",
             "trigger": "structure_reversal_against"},
        ]
    if winner == "continuation":
        if win_dir < 0:
            return [
                {"text": "regime direction turns up",
                 "trigger": "regime_direction_up"},
                {"text": "structure decays into range/compression",
                 "trigger": "structure_range"},
            ]
        return [
            {"text": "regime direction turns down",
             "trigger": "regime_direction_down"},
            {"text": "structure decays into range/compression",
             "trigger": "structure_range"},
        ]
    if winner == "reversal":
        return [
            {"text": "the original direction reasserts with trend "
                     "structure",
             "trigger": "trend_reasserts"},
            {"text": "structure decays into range/compression",
             "trigger": "structure_range"},
        ]
    return [
        {"text": "structure breaks out with a direction",
         "trigger": "structure_breakout"},
    ]


def _triggers_fired(thesis: dict, assessment: dict) -> list[str]:
    """Which of the thesis's invalidation triggers the new
    assessment's inputs satisfy."""
    inputs = assessment.get("inputs") or {}
    regime = _parse_regime_label(inputs.get("regime"))
    direction_word = str(regime.get("direction") or "")
    structure = str(regime.get("structure") or "").lower()
    fired = []
    for cond in thesis.get("invalidation") or []:
        trig = cond.get("trigger")
        if trig == "regime_direction_down" \
                and direction_word == "down":
            fired.append(cond["text"])
        elif trig == "regime_direction_up" \
                and direction_word == "up":
            fired.append(cond["text"])
        elif trig == "structure_reversal_against" \
                and structure == "reversal":
            fired.append(cond["text"])
        elif trig == "structure_range" \
                and structure in ("range", "compression", "choppy"):
            fired.append(cond["text"])
        elif trig == "structure_breakout" \
                and structure in ("breakout", "clean_trend", "trend"):
            fired.append(cond["text"])
        elif trig == "trend_reasserts":
            orig = thesis.get("against_direction") or 0
            if orig and direction_word == ("up" if orig > 0
                                           else "down") \
                    and structure in ("clean_trend", "breakout",
                                      "trend"):
                fired.append(cond["text"])
    return fired


_ENTRY_CONDITIONS = {
    "bullish": [
        "longs only while the regime direction stays up",
        "enter on an entry-TF zone retest that holds, or on "
        "displacement through the session high",
        "no long into a fresh bearish displacement",
    ],
    "bearish": [
        "shorts only while the regime direction stays down",
        "enter on an entry-TF zone retest that rejects, or on "
        "displacement through the session low",
        "no short into a fresh bullish displacement",
    ],
    "continuation": [
        "trade with the prevailing direction on pullbacks to the "
        "entry-TF zone",
        "stand down on acceptance against the trend",
    ],
    "reversal": [
        "counter-trend only on a confirmed sweep + reclaim (or "
        "CHoCH) at the level",
        "half conviction until structure confirms the turn",
    ],
}


def build_plan(*, assessment: dict, candidate: dict | None,
               playbook: str = "") -> dict:
    """The actionable plan for a directional thesis.  Prices and
    method come from the freshest ALIGNED candidate when the desk
    has one; without one the plan is scenario-only and says so —
    levels are never invented."""
    winner = assessment.get("winner")
    direction = int(assessment.get("direction") or 0)
    plan: dict = {
        "direction": direction,
        "entry_conditions": list(
            _ENTRY_CONDITIONS.get(winner or "", [])),
        "invalidation": [c["text"] for c in
                         assessment.get("invalidation") or []],
        "entry": None, "invalidation_price": None, "target": None,
        "execution_method": "per playbook intent",
        "management_horizon": "standard_v1",
        "playbook": "",
        "basis": "scenario only — no aligned candidate this cycle",
    }
    cand = candidate or {}
    if cand and int(cand.get("direction") or 0) == direction \
            and direction != 0:
        plan["entry"] = cand.get("entry")
        plan["invalidation_price"] = cand.get("stop")
        targets = cand.get("targets") or []
        plan["target"] = targets[0] if targets else None
        plan["playbook"] = playbook or str(
            cand.get("playbook") or "")
        intent = str(cand.get("intent") or "")
        if intent in ("market", "limit"):
            plan["execution_method"] = intent
        if plan["playbook"] == "qm_m5":
            # Slice S1: qm_m5 rides the declared ladder, not the
            # fixed bracket.
            plan["management_horizon"] = "ladder_v1"
        plan["basis"] = (f"aligned candidate "
                         f"{plan['playbook'] or 'unnamed'}")
    return plan


def _scenario_probs(assessment: dict) -> dict:
    """Scenario name -> probability from one assessment."""
    return {s.get("name"): float(s.get("p") or 0.0)
            for s in assessment.get("scenarios") or []}


def _standing_snapshot(assessment: dict) -> dict:
    """The keeper's per-cycle standing read of the market: what
    the fresh assessment says, kept on the thesis so the NEXT
    cycle's revision evidence can quote before/after exactly."""
    inputs = assessment.get("inputs") or {}
    return {"scenarios": _scenario_probs(assessment),
            "winner": assessment.get("winner"),
            "margin": assessment.get("margin"),
            "regime": inputs.get("regime")}


@dataclass
class ThesisKeeper:
    """Maintains the one live thesis across evaluation cycles.

    ``update`` returns the journal events this cycle produced
    (possibly none — a maintained thesis is quiet between
    heartbeats).  Events are dicts the runner appends verbatim
    as ``judgment_thesis`` records.
    """

    config: ThesisConfig = field(default_factory=ThesisConfig)
    active: dict | None = None
    history: list[dict] = field(default_factory=list)
    _seq: int = 0
    _last_emit: float = 0.0
    _range_challenges: int = 0
    _last_orphans: list[dict] = field(default_factory=list)
    _orphan_close: dict = field(default_factory=dict)
    _pending_supersedes: str | None = None
    #: Durable state store (WS4 residual #1): when attached,
    #: every mutation snapshots the full keeper state as it
    #: happens.  None = in-memory only (tests, the replay
    #: harness — the pre-persistence behavior, unchanged).
    store: ThesisStateStore | None = field(
        default=None, repr=False, compare=False)

    # -- persistence (WS4 residual #1) --------------------------

    def snapshot(self) -> dict:
        """The keeper's complete state as plain data: the id
        sequence, the live thesis (version, weakened state,
        children, revision chain, standing read), the closed
        history, and the orphan set + close record the order
        boundary recognises.  Everything gate_check, child_link
        and status can answer is derivable from this alone."""
        return {
            "kind": STATE_KIND,
            "version": STATE_VERSION,
            "seq": self._seq,
            "active": copy.deepcopy(self.active),
            "history": copy.deepcopy(self.history),
            "last_emit": self._last_emit,
            "range_challenges": self._range_challenges,
            "last_orphans": copy.deepcopy(self._last_orphans),
            "orphan_close": copy.deepcopy(self._orphan_close),
            "pending_supersedes": self._pending_supersedes,
        }

    @staticmethod
    def _validate_state(state: dict) -> None:
        """Refuse a snapshot that cannot reconstruct the keeper
        EXACTLY.  Every check names its gap — a torn or partial
        state is a loud ThesisStateError, never a silent fresh
        keeper pretending there were no theses."""

        def gap(msg: str) -> None:
            raise ThesisStateError(f"thesis state invalid: {msg}")

        seq = state.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) \
                or seq < 0:
            gap(f"'seq' is not a non-negative int (got {seq!r})")
        active = state.get("active")
        if active is not None:
            if not isinstance(active, dict):
                gap("'active' is not a thesis record")
            for key in ("id", "created_ts", "updated_ts",
                        "scenario", "direction", "status",
                        "version", "state", "invalidation",
                        "plan", "children", "revisions",
                        "standing"):
                if key not in active:
                    gap(f"active thesis missing '{key}'")
            if active.get("status") != "active":
                gap(f"active thesis status is "
                    f"{active.get('status')!r}, not 'active'")
            if active.get("scenario") not in SCENARIOS:
                gap(f"active thesis scenario is "
                    f"{active.get('scenario')!r}")
            if active.get("state") not in ("intact", "weakened"):
                gap(f"active thesis state is "
                    f"{active.get('state')!r}")
            version = active.get("version")
            if not isinstance(version, int) or version < 1:
                gap(f"active thesis version is {version!r}")
            if not isinstance(active.get("children"), list):
                gap("active thesis 'children' is not a list")
            for i, child in enumerate(
                    active.get("children") or []):
                if not isinstance(child, dict) \
                        or child.get("thesis_id") \
                        != active.get("id"):
                    gap(f"active thesis child #{i} does not "
                        f"carry its parent link")
            if not isinstance(active.get("revisions"), list):
                gap("active thesis 'revisions' is not a list")
        history = state.get("history")
        if not isinstance(history, list):
            gap("'history' is not a list")
        for i, thesis in enumerate(history or []):
            if not isinstance(thesis, dict) \
                    or not thesis.get("id"):
                gap(f"history thesis #{i} has no id")
            if thesis.get("status") not in \
                    CLOSED_THESIS_STATUSES:
                gap(f"history thesis #{i} status is "
                    f"{thesis.get('status')!r}, not a closed "
                    f"status")
        if not isinstance(state.get("last_emit"), (int, float)):
            gap("'last_emit' is not a timestamp")
        challenges = state.get("range_challenges")
        if not isinstance(challenges, int) or challenges < 0:
            gap(f"'range_challenges' is {challenges!r}")
        orphans = state.get("last_orphans")
        if not isinstance(orphans, list) \
                or any(not isinstance(o, dict) for o in orphans):
            gap("'last_orphans' is not a list of records")
        close = state.get("orphan_close")
        if not isinstance(close, dict):
            gap("'orphan_close' is not a record")
        if orphans and not close.get("thesis_id"):
            gap("orphaned children are recorded without their "
                "close record (orphan_close.thesis_id)")
        pending = state.get("pending_supersedes")
        if pending is not None and not isinstance(pending, str):
            gap(f"'pending_supersedes' is {pending!r}")

    def restore(self, state: dict) -> dict:
        """Rebuild this keeper from a validated snapshot and
        return the restoration summary the runner journals
        (what was restored, per-thesis status).  An invalidated
        thesis restores as HISTORY — it can never come back as
        the active thesis — and the orphan set restores with
        it, so the order boundary keeps journaling its children
        as evidence inside the window."""
        self._validate_state(state)
        self._seq = int(state["seq"])
        self.active = copy.deepcopy(state["active"])
        self.history = copy.deepcopy(state["history"])
        self._last_emit = float(state["last_emit"])
        self._range_challenges = int(state["range_challenges"])
        self._last_orphans = copy.deepcopy(state["last_orphans"])
        self._orphan_close = copy.deepcopy(state["orphan_close"])
        self._pending_supersedes = state["pending_supersedes"]
        active = self.active
        theses = [{"id": t.get("id"), "status": t.get("status")}
                  for t in self.history]
        if active is not None:
            theses.append({"id": active.get("id"),
                           "status": "active"})
        return {
            "seq": self._seq,
            "active_thesis": (
                {"id": active.get("id"),
                 "scenario": active.get("scenario"),
                 "direction": active.get("direction"),
                 "state": active.get("state"),
                 "version": active.get("version"),
                 "children": len(active.get("children") or [])}
                if active is not None else None),
            "closed_total": len(self.history),
            "theses": theses,
            "orphan_thesis_id":
                self._orphan_close.get("thesis_id"),
            "orphan_close_status":
                self._orphan_close.get("status"),
            "orphans_recognized": len(self._last_orphans),
            "state_saved_ts": state.get("saved_ts"),
        }

    def _persist(self) -> None:
        """Write the state as it happens (never a shutdown
        flush): a crash between two mutations loses at most
        the mutation in flight, and the journal holds that
        mutation's events regardless."""
        if self.store is not None:
            self.store.save(self.snapshot())

    def _new_thesis(self, assessment: dict, ts: float,
                    candidate: dict | None,
                    playbook: str) -> dict:
        self._seq += 1
        winner = assessment["winner"]
        thesis = {
            "id": f"thesis-{self._seq}",
            "created_ts": ts,
            "updated_ts": ts,
            "scenario": winner,
            "direction": int(assessment.get("direction") or 0),
            "against_direction": (
                -int(assessment.get("direction") or 0)
                if winner == "reversal" else 0),
            "winner_p": assessment.get("winner_p"),
            "invalidation": assessment.get("invalidation") or [],
            "plan": build_plan(assessment=assessment,
                               candidate=candidate,
                               playbook=playbook),
            "status": "active",
            # Revision lineage (2026-11-04): a thesis is a chain
            # of versions; ``revisions`` is its own history, and
            # ``supersedes`` points at the thesis this one
            # replaced (None for a fresh line).
            "version": 1,
            "state": "intact",
            "supersedes": None,
            "revisions": [],
            "children": [],
            "peak_p": float(assessment.get("winner_p") or 0.0),
            "standing_p": float(assessment.get("winner_p")
                                or 0.0),
            "standing": _standing_snapshot(assessment),
        }
        return thesis

    def _close(self, status: str, ts: float, reason: str,
               evidence: dict | None = None) -> dict:
        thesis = self.active or {}
        thesis["status"] = status
        thesis["closed_ts"] = ts
        thesis["close_reason"] = reason
        self.history.append(thesis)
        self.active = None
        self._range_challenges = 0
        # The closed thesis's children become the recognisable
        # orphans at the order boundary (latest close only — a
        # newer close replaces the set).
        self._last_orphans = [dict(c)
                              for c in thesis.get("children")
                              or []]
        self._orphan_close = {
            "thesis_id": thesis.get("id"), "status": status,
            "reason": reason, "ts": ts}
        event = {"event": f"thesis_{status}", "ts": ts,
                 "thesis_id": thesis.get("id"),
                 "scenario": thesis.get("scenario"),
                 "direction": thesis.get("direction"),
                 "version": thesis.get("version"),
                 "reason": reason, "thesis": thesis}
        if evidence is not None:
            event["evidence"] = evidence
        return event

    def _orphan_event(self, events: list[dict], close_event: dict,
                      ts: float) -> None:
        """Journal the closed thesis's unfilled children as
        orphaned — they lose their parent here, on the record,
        never by silence.  (Shadow children are never filled by
        construction; the order boundary journals a mid-flight
        one's orphan state as evidence — see gate_check,
        survey 4.3.)"""
        thesis = close_event.get("thesis") or {}
        children = thesis.get("children") or []
        if not children:
            return
        for child in children:
            child["orphaned_ts"] = ts
            child["orphan_status"] = thesis.get("status")
        events.append({
            "event": "thesis_orphaned", "ts": ts,
            "thesis_id": thesis.get("id"),
            "version": thesis.get("version"),
            "scenario": thesis.get("scenario"),
            "direction": thesis.get("direction"),
            "close_status": thesis.get("status"),
            "reason": thesis.get("close_reason"),
            "children": children, "count": len(children)})

    def _close_evidence(self, assessment: dict,
                        fired: list[str] | None = None,
                        price: float | None = None) -> dict:
        """The exact evidence a terminal revision carries:
        scenario probabilities before (the thesis's standing
        read) and after (the fresh assessment), plus the
        triggering facts when the close is an invalidation."""
        thesis = self.active or {}
        evidence = {
            "scenarios_before": (thesis.get("standing") or {})
            .get("scenarios"),
            "scenarios_after": _scenario_probs(assessment),
            "winner": assessment.get("winner"),
            "winner_p": assessment.get("winner_p"),
            "margin": assessment.get("margin"),
            "inputs": assessment.get("inputs"),
        }
        if fired:
            evidence["triggers_fired"] = list(fired)
        if price is not None:
            evidence["price"] = price
            evidence["invalidation_price"] = (
                (thesis.get("plan") or {})
                .get("invalidation_price"))
        return evidence

    def _price_fact(self, price: float | None) -> str | None:
        """The thesis's own stated invalidation price, evaluated
        as data: for a short thesis, price at/above the level
        breaks the premise; for a long, at/below.  No plan price
        (scenario-only thesis) -> no price term, exactly as
        before."""
        if price is None or self.active is None:
            return None
        plan = self.active.get("plan") or {}
        level = plan.get("invalidation_price")
        direction = int(self.active.get("direction") or 0)
        if level is None or direction == 0:
            return None
        try:
            px = float(price)
            lv = float(level)
        except (TypeError, ValueError):
            return None
        if (direction < 0 and px >= lv) \
                or (direction > 0 and px <= lv):
            return (f"price {px:.2f} crossed the thesis "
                    f"invalidation price {lv:.2f} "
                    f"(plan: {plan.get('basis') or 'scenario'})")
        return None

    def _register_child(self, candidate: dict | None,
                        playbook: str, ts: float) -> tuple:
        """Adopt an aligned candidate as a child of the live
        thesis.  Returns (child, is_new); a re-emission of the
        same setup refreshes its registration silently.  A
        counter-thesis or directionless candidate is never a
        child (weighed by the desk, not parented)."""
        if self.active is None or not candidate:
            return None, False
        direction = int(candidate.get("direction") or 0)
        if direction == 0 \
                or direction != int(self.active["direction"]):
            return None, False
        name = playbook or str(candidate.get("playbook") or "")
        entry = candidate.get("entry")
        stop = candidate.get("stop")
        for child in self.active["children"]:
            if child["playbook"] == name \
                    and child["direction"] == direction \
                    and child.get("entry") == entry \
                    and child.get("stop") == stop:
                child["registered_ts"] = ts
                return child, False
        child = {"playbook": name, "direction": direction,
                 "entry": entry, "stop": stop,
                 "targets": list(candidate.get("targets") or []),
                 "registered_ts": ts,
                 "thesis_id": self.active["id"],
                 "thesis_version": self.active["version"]}
        self.active["children"].append(child)
        return child, True

    def adopt_child(self, candidate: dict | None, playbook: str,
                    ts: float) -> dict | None:
        """Adopt an aligned candidate as a child of the live
        thesis and return the ``thesis_child_registered`` event
        for a NEW child (None when there is no live thesis, the
        candidate is not a child, or the child was already
        registered).  The update cycle journals the event
        itself; WS3's scan path calls this directly so a
        persisted setup instance can carry its parent link from
        birth — a later cycle re-registration of the same child
        is the silent refresh, exactly as before, so the event
        is journaled exactly once either way."""
        child, is_new = self._register_child(candidate, playbook,
                                             ts)
        if child is None or not is_new or self.active is None:
            return None
        self._persist()
        return {
            "event": "thesis_child_registered", "ts": ts,
            "thesis_id": self.active["id"],
            "version": self.active["version"],
            "scenario": self.active["scenario"],
            "direction": self.active["direction"],
            "child": child}

    def child_link(self, *, playbook: str = "", direction: int = 0,
                   entry=None, stop=None) -> dict | None:
        """The parent link for a candidate the live thesis has
        already adopted as a child — the same identity
        ``_register_child`` dedupes on (playbook, direction,
        entry, stop).  Returns {"thesis_id", "thesis_version"}
        or None.  Read-only: this never registers anything."""
        if self.active is None:
            return None
        name = playbook
        for child in self.active.get("children") or []:
            if child.get("playbook") == name \
                    and int(child.get("direction") or 0) \
                    == int(direction or 0) \
                    and child.get("entry") == entry \
                    and child.get("stop") == stop:
                return {"thesis_id": self.active["id"],
                        "thesis_version": self.active["version"]}
        return None

    def _adopt(self, events: list[dict],
               candidate: dict | None, playbook: str,
               ts: float) -> None:
        """Register the cycle's candidate under the live thesis
        (if any); a NEW child is journaled so the decision trace
        thesis -> child exists on the record."""
        event = self.adopt_child(candidate, playbook, ts)
        if event is not None:
            events.append(event)

    def _rejudge_conviction(self, assessment: dict, winner,
                            margin: float) -> str | None:
        """Validity conviction re-judgment for the live thesis
        (owner 2026-12-12).  Each cycle's assessment is evidence:
        the thesis scenario's own probability vs its prior, who
        won and by how much, range reads accumulating.  Age is
        evidence with value zero.  Returns the collapse detail
        when conviction dies, else None.  The state rides the
        thesis record so a restart resumes the same conviction.
        """
        from .validity import Evidence, EvidenceWeights, ValidityState, rejudge
        thesis = self.active
        if thesis is None:
            return None
        state = ValidityState(
            prior=float(thesis.get("conviction_prior") or 0.6),
            log_odds=thesis.get("conviction_log_odds"),
            bars_judged=int(thesis.get("conviction_cycles") or 0))
        probs = _scenario_probs(assessment)
        scenario = thesis["scenario"]
        p_now = float(probs.get(scenario) or 0.0)
        prior_p = float(PRIORS.get(scenario) or 0.2)
        evidence = [
            Evidence(
                "scenario_probability",
                clamp_finite((p_now - prior_p) * 4.0, -1.0, 1.0, 0.0),
                f"{scenario} p={p_now:.3f} vs prior "
                f"{prior_p:.2f}"),
            Evidence(
                "winner_agreement",
                0.7 if winner == scenario else
                -0.45 if winner == "range" else -0.8,
                f"winner {winner} margin {margin:.3f}"),
            Evidence(
                "range_challenges",
                -min(0.6, 0.15 * self._range_challenges),
                f"{self._range_challenges} range reads "
                "accumulated (evidence, not a count kill)"),
            Evidence("age", 0.0,
                     f"thesis age {thesis.get('age_h')}h "
                     "(evidence only)"),
        ]
        weights = EvidenceWeights.from_dict(
            thesis.get("conviction_weights"))
        verdict = rejudge(state, evidence, weights)
        thesis["conviction_prior"] = state.prior
        thesis["conviction_log_odds"] = float(state.log_odds)
        thesis["conviction_cycles"] = state.bars_judged
        thesis["conviction"] = round(verdict.conviction, 4)
        thesis["conviction_detail"] = verdict.detail
        if verdict.alive:
            return None
        return (f"validity conviction collapsed: "
                f"{verdict.kill_detail()} (thesis age "
                f"{thesis.get('age_h')}h — evidence, not the "
                "reason)")

    def _revise_standing(self, assessment: dict, ts: float,
                         events: list[dict]) -> None:
        """Revision bookkeeping for a SURVIVING thesis: track
        its scenario's standing/peak probability; on material
        erosion with structure intact, journal the weakening as
        a new version with the exact evidence.  A recovery to
        within the band of the peak clears the weakened state
        (recorded on the thesis's own revision history)."""
        cfg = self.config
        thesis = self.active
        if thesis is None:
            return
        probs = _scenario_probs(assessment)
        scenario = thesis["scenario"]
        p_now = float(probs.get(scenario) or 0.0)
        peak = float(thesis.get("peak_p") or 0.0)
        if thesis.get("state") == "intact" \
                and peak - p_now >= cfg.weaken_drop:
            facts = [
                f"{scenario} probability eroded: peak "
                f"{peak:.4f} -> {p_now:.4f} (drop "
                f"{peak - p_now:.4f} >= weaken drop "
                f"{cfg.weaken_drop})"]
            winner = assessment.get("winner")
            if winner != scenario:
                why = next((s.get("why") for s in
                            assessment.get("scenarios") or []
                            if s.get("name") == winner), None)
                facts.append(
                    f"{winner} now leads at "
                    f"p={assessment.get('winner_p')}"
                    + (f" — {why[0]}" if why else ""))
            old_regime = (thesis.get("standing") or {}) \
                .get("regime")
            new_regime = (assessment.get("inputs") or {}) \
                .get("regime")
            if old_regime != new_regime:
                facts.append(f"regime read changed: "
                             f"{old_regime} -> {new_regime}")
            thesis["version"] = int(thesis.get("version")
                                     or 1) + 1
            thesis["state"] = "weakened"
            evidence = {
                "p_before": thesis.get("standing_p"),
                "p_after": p_now, "peak_p": peak,
                "scenarios_before": (thesis.get("standing")
                                     or {}).get("scenarios"),
                "scenarios_after": probs,
                "winner": winner,
                "winner_p": assessment.get("winner_p"),
                "margin": assessment.get("margin"),
                "inputs": assessment.get("inputs"),
                "facts": facts,
                "analytical_confidence":
                    assessment.get("analytical_confidence"),
                "evidence_quality":
                    assessment.get("evidence_quality"),
            }
            thesis["revisions"].append({
                "version": thesis["version"], "ts": ts,
                "kind": "weakened", "evidence": evidence})
            events.append({
                "event": "thesis_weakened", "ts": ts,
                "thesis_id": thesis["id"],
                "version": thesis["version"],
                "supersedes_version": thesis["version"] - 1,
                "scenario": scenario,
                "direction": thesis["direction"],
                "reason": "; ".join(facts),
                "evidence": evidence})
        elif thesis.get("state") == "weakened" \
                and p_now >= peak - cfg.recover_band:
            thesis["state"] = "intact"
            thesis["revisions"].append({
                "version": thesis["version"], "ts": ts,
                "kind": "recovered", "p_after": p_now,
                "peak_p": peak})
        thesis["standing"] = _standing_snapshot(assessment)
        thesis["standing_p"] = p_now
        thesis["peak_p"] = max(peak, p_now)

    @staticmethod
    def _match_child(children: list[dict], playbook: str,
                     direction: int, entry, atr) -> dict | None:
        if entry is None:
            return None
        try:
            level = float(entry)
        except (TypeError, ValueError):
            return None
        tol = CHILD_MATCH_ATR_FRACTION * float(atr or 0.0)
        for child in children:
            if int(child.get("direction") or 0) != direction:
                continue
            if playbook and child.get("playbook") \
                    and child["playbook"] != playbook:
                continue
            child_entry = child.get("entry")
            if child_entry is None:
                continue
            if abs(float(child_entry) - level) <= tol:
                return child
        return None

    def gate_check(self, *, playbook: str = "",
                   direction: int = 0, entry=None, atr=None,
                   ts: float | None = None) -> dict:
        """The order boundary's question (demo-active ruling,
        2026-11-04): is this setup a child of the thesis
        lifecycle, and may it flow?

        - ``child``: a registered child of the LIVE thesis, or
          aligned by direction while the thesis stands — flows
          through the shared order path as today.
        - ``orphaned``: registered under a thesis that has since
          closed and still inside the orphan window — journaled
          as evidence at the order boundary (survey 4.3), never
          a refusal.  An orphan match outranks mere alignment
          with a newer thesis: the setup was born under the dead
          thesis, and a new thesis must ADOPT it through a fresh
          registration cycle (rule order below) before it can
          flow as that thesis's child.
        - ``independent``: never parented by a thesis — the
          lifecycle abstains; the desk's own path decides.
        """
        direction = int(direction or 0)
        if self.active is not None and direction:
            child = self._match_child(
                self.active.get("children") or [], playbook,
                direction, entry, atr)
            if child is not None:
                return {"verdict": "child",
                        "thesis_id": self.active["id"],
                        "version": self.active.get("version"),
                        "state": self.active.get("state"),
                        "registered": True,
                        "child": child}
        close = self._orphan_close
        if direction and close and self._last_orphans:
            if ts is None or ts - float(close.get("ts") or 0.0) \
                    <= ORPHAN_WINDOW_SECONDS:
                child = self._match_child(
                    self._last_orphans, playbook, direction,
                    entry, atr)
                if child is not None:
                    return {"verdict": "orphaned",
                            "thesis_id": close.get("thesis_id"),
                            "close_status": close.get("status"),
                            "close_reason": close.get("reason"),
                            "child": child}
        if self.active is not None and direction \
                and direction == int(self.active.get("direction")
                                     or 0):
            return {"verdict": "child",
                    "thesis_id": self.active["id"],
                    "version": self.active.get("version"),
                    "state": self.active.get("state"),
                    "registered": False,
                    "child": None}
        return {"verdict": "independent", "thesis_id": None}

    def update(self, assessment: dict, *, ts: float,
               candidate: dict | None = None,
               playbook: str = "",
               price: float | None = None) -> list[dict]:
        """One evaluation cycle (see _update_cycle); the full
        keeper state is persisted after EVERY cycle when a
        store is attached — created, weakened, invalidated and
        maintained are all state changes, and a restart must
        find the latest of them, not the last graceful exit."""
        events = self._update_cycle(
            assessment, ts=ts, candidate=candidate,
            playbook=playbook, price=price)
        self._persist()
        return events

    def _update_cycle(self, assessment: dict, *, ts: float,
                      candidate: dict | None = None,
                      playbook: str = "",
                      price: float | None = None) -> list[dict]:
        cfg = self.config
        events: list[dict] = []
        winner = assessment.get("winner")
        margin = float(assessment.get("margin") or 0.0)

        if self.active is not None:
            # Owner 2026-12-12: no horizon TTL.  Age is recorded
            # evidence; the thesis dies on invalidation facts or
            # validity conviction collapse (below), never hours.
            self.active["age_h"] = round(
                (ts - float(self.active["created_ts"])) / 3600.0, 2)
            fired = _triggers_fired(self.active, assessment)
            price_fact = self._price_fact(price)
            if price_fact:
                fired = fired + [price_fact]
            if fired:
                ev = self._close(
                    "invalidated", ts,
                    "invalidation observed: "
                    + "; ".join(fired),
                    evidence=self._close_evidence(
                        assessment, fired=fired, price=price))
                events.append(ev)
                self._orphan_event(events, ev, ts)
        if self.active is not None:
            # Revision: a surviving thesis is re-priced against
            # the fresh assessment EVERY cycle — erosion short
            # of a structural break is a weakening, journaled,
            # never silence (the Nov 3 failure mode).
            self._revise_standing(assessment, ts, events)
            collapsed = self._rejudge_conviction(
                assessment, winner, margin)
            if collapsed is not None:
                ev = self._close(
                    "expired", ts, collapsed,
                    evidence=self._close_evidence(assessment))
                events.append(ev)
                self._orphan_event(events, ev, ts)
                # fall through: a fresh thesis may form below
            elif winner == self.active["scenario"]:
                self._range_challenges = 0
                self.active["updated_ts"] = ts
                self.active["winner_p"] = assessment.get("winner_p")
                if ts - self._last_emit >= cfg.heartbeat_seconds:
                    self._last_emit = ts
                    events.append({
                        "event": "thesis_maintained", "ts": ts,
                        "thesis_id": self.active["id"],
                        "scenario": winner,
                        "direction": self.active["direction"],
                        "winner_p": assessment.get("winner_p"),
                        "version": self.active["version"],
                        "state": self.active["state"],
                        "assessment": assessment})
                self._adopt(events, candidate, playbook, ts)
                return events
            elif winner == "range":
                # Range reads are evidence against the thesis,
                # counted on the record and fed into conviction
                # above — never a challenge-count kill.
                self._range_challenges += 1
                self.active["updated_ts"] = ts
                self.active["range_challenges"] = \
                    self._range_challenges
                self._adopt(events, candidate, playbook, ts)
                return events
            elif winner in DIRECTIONAL and margin >= cfg.min_margin:
                active_p = float(self.active.get("winner_p") or 0.0)
                if float(assessment.get("winner_p") or 0.0) \
                        >= active_p + cfg.switch_margin:
                    old = self.active
                    ev = self._close(
                        "superseded", ts,
                        f"{winner} won decisively "
                        f"(p={assessment.get('winner_p')} vs "
                        f"thesis {old.get('scenario')} "
                        f"p={active_p})",
                        evidence=self._close_evidence(assessment))
                    events.append(ev)
                    self._orphan_event(events, ev, ts)
                    self._pending_supersedes = old.get("id")
                else:
                    self.active["updated_ts"] = ts
                    self._adopt(events, candidate, playbook, ts)
                    return events
            else:
                self.active["updated_ts"] = ts
                self._adopt(events, candidate, playbook, ts)
                return events

        if self.active is None and winner in DIRECTIONAL \
                and margin >= cfg.min_margin:
            thesis = self._new_thesis(assessment, ts, candidate,
                                      playbook)
            if self._pending_supersedes:
                thesis["supersedes"] = self._pending_supersedes
                self._pending_supersedes = None
            self.active = thesis
            self._last_emit = ts
            self._range_challenges = 0
            created = {
                "event": "thesis_created", "ts": ts,
                "thesis_id": thesis["id"], "scenario": winner,
                "direction": thesis["direction"],
                "winner_p": assessment.get("winner_p"),
                "version": thesis["version"],
                "reason": "; ".join(
                    (assessment.get("scenarios") or [{}])[0]
                    .get("why") or []) or winner,
                "assessment": assessment, "thesis": thesis}
            if thesis["supersedes"]:
                created["supersedes"] = thesis["supersedes"]
            events.append(created)
            # The seeding candidate is the thesis's first child.
            self._adopt(events, candidate, playbook, ts)
        return events

    def status(self) -> dict:
        if self.active is None:
            return {"active": False, "closed_total": len(self.history)}
        return {"active": True, **{
            k: self.active.get(k) for k in (
                "id", "scenario", "direction", "winner_p",
                "created_ts", "updated_ts", "status",
                "version", "state")},
            "plan": self.active.get("plan"),
            "children_open": len(self.active.get("children")
                                 or []),
            "closed_total": len(self.history)}
