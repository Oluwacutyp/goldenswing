"""The ONE opportunity-assessment contract.

Three confluence systems existed and were NOT unified (owner case
2026-12-11):

1. ``goldenswing/confluence.py`` — the Phase 9 engine: ranks
   candidates by playbook base score + context bonuses.
2. ``goldenswing/live/tf_reader.py`` — the reader's confluence
   pieces (trendline / fib_flip / fresh_zone / ...) + descent
   routing.
3. ``goldenswing/v2_confluence/engine.py`` — 4-pillar scoring with
   independence guarantees (within-category clustering, cross-
   category same-bar merge).  It was NOT referenced from any
   execution/live path at all — dead code with the right idea.

Every execution/live path that evaluates an opportunity now calls
:func:`assess_opportunity` — the single contract.  The desk's
``evaluate()`` calls it for every proposal, so the assessment is
one system, not three parallel ones.

Two rules the case forced, enforced here:

* Deduplicate correlated evidence.  trendline + fib_flip +
  fresh_zone are NOT three independent directional confirmations
  — they are three readings of "price is at a level".  They form
  ONE directional-confirmation group and count once.  And
  fresh_zone is NOT evidence of buying pressure: an untested zone
  says nothing about who is buying.  (The v2 engine's
  independence rules — same-bar merge, within-category clustering
  — are the mechanism; this module is where they are APPLIED.)
* Conviction is calibrated (``conviction.py``), never the
  placeholder base score.  Risk is the desk's classification.
  The two are separate fields on the assessment — conviction is
  not risk, risk is not conviction.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..v2_confluence.engine import Factor, dedupe_cross_category
from .conviction import conviction_for

#: Evidence pieces that are all the SAME directional-confirmation
#: story ("price is at a level") — they count as ONE group, never
#: one confirmation each.  (Owner case 2026-12-11.)
DIRECTIONAL_GROUP = ("trendline", "fib_flip", "fresh_zone")

#: Pieces that count as buying/selling PRESSURE evidence.  A fresh
#: zone is deliberately NOT here: an untested zone is not evidence
#: of who is buying.
PRESSURE_PIECES = ("displacement", "volume_spike", "delta_buy",
                   "delta_sell", "absorption")


@dataclass
class EvidenceGroup:
    """One independent evidence group (deduplicated)."""

    name: str
    kind: str  # "directional" | "pressure" | "structure" | "other"
    members: list[str] = field(default_factory=list)


def deduplicate_evidence(pieces: list[str]) -> list[EvidenceGroup]:
    """Collapse correlated confluence pieces into independent groups.

    The reader's ``pieces`` list counted every piece as one
    confirmation.  Here, the correlated level-readings
    (trendline / fib_flip / fresh_zone) collapse into a single
    "directional" group, and fresh_zone never appears as pressure
    evidence.  Unknown pieces pass through as their own "other"
    group (never silently dropped, never double-counted).
    """
    pieces = [str(p) for p in (pieces or [])]
    groups: list[EvidenceGroup] = []
    directional = sorted(set(pieces) & set(DIRECTIONAL_GROUP))
    if directional:
        groups.append(EvidenceGroup(
            name="directional_confirmation", kind="directional",
            members=directional))
    pressure = sorted(set(pieces) & set(PRESSURE_PIECES))
    if pressure:
        groups.append(EvidenceGroup(
            name="pressure", kind="pressure", members=pressure))
    rest = sorted(set(pieces) - set(DIRECTIONAL_GROUP)
                  - set(PRESSURE_PIECES))
    for p in rest:
        groups.append(EvidenceGroup(
            name=p, kind="other", members=[p]))
    return groups


@dataclass
class OpportunityAssessment:
    """One opportunity, assessed once, by the single contract."""

    playbook: str
    direction: int
    entry: float
    invalidation: float
    broker_stop: float
    targets: list[float]
    #: Calibrated conviction (0-100) or None when unmeasured.
    conviction: float | None
    conviction_evidence: dict | None
    #: Desk risk class (LOW / MEDIUM / HIGH) — separate from conviction.
    risk_class: str
    risk_reasons: list[str]
    #: Entry decision: "ready" | "wait_for_confirmation" |
    #: "wait_for_reclaim" | "invalidated" | "re_entry_candidate".
    entry_decision: str
    #: Deduplicated evidence groups.
    evidence: list[EvidenceGroup]
    #: Independent v2 factors (same-bar merged).
    independent_factors: int
    #: The v2 merge notes (what was deduplicated and why).
    merged_notes: list[str]


def assess_opportunity(*, playbook: str, direction: int,
                       entry: float, invalidation: float,
                       broker_stop: float,
                       targets: list[float] | None = None,
                       session: str = "unknown",
                       regime: str = "unknown",
                       confluence_pieces: list[str] | None = None,
                       v2_factors: list[Factor] | None = None,
                       first_touch_declared: bool = False,
                       lower_tf_confirmed: bool = False,
                       lower_tf_measured: bool = False,
                       risk_class: str = "MEDIUM",
                       risk_reasons: list[str] | None = None,
                       ) -> OpportunityAssessment:
    """Assess one opportunity through the single contract.

    ``lower_tf_confirmed`` is whether a lower TF confirmed at the
    confluence zone; ``lower_tf_measured`` is whether the lower
    TFs could be read at all.  When the lower TFs were NOT
    measured (absent frames — a partial stack), there is nothing
    to wait for and the entry decision is "ready" (degraded-data
    fallback, never a block on missing data).  When they were
    measured and none confirmed, the entry decision is
    "wait_for_confirmation" — unless first-touch execution is
    declared AND validated for the cell.  (Owner case 2026-12-11.)
    """
    from .consolidated_desk import DeskProposal, classify_trade_risk
    from .conviction import first_touch_validated

    conv = conviction_for(playbook, session, regime)
    evidence = deduplicate_evidence(confluence_pieces or [])
    factors = list(v2_factors or [])
    survivors, merged = dedupe_cross_category(factors)
    # Risk: the desk's classifier, from the grounded factors —
    # never from the conviction score.  The proposal carries the
    # neutral defaults for the factors the caller did not measure;
    # the caller may pass risk_reasons to override the class.
    if risk_reasons is None:
        _tp1 = (targets or [entry])[0]
        _proposal = DeskProposal(
            playbook=playbook, direction=int(direction),
            entry=float(entry), stop=float(broker_stop),
            tp1=float(_tp1))
        _assessment = classify_trade_risk(_proposal)
        risk_class = _assessment.risk_class
        risk_reasons = list(_assessment.factors)
    # Entry decision: confirmation first, always — but only when
    # the lower TFs were actually measured.  Unmeasured lower TFs
    # (absent frames) mean there is nothing to wait for.
    if (not lower_tf_measured or lower_tf_confirmed
            or first_touch_declared
            and first_touch_validated(playbook, session, regime)):
        entry_decision = "ready"
    else:
        entry_decision = "wait_for_confirmation"
    return OpportunityAssessment(
        playbook=playbook, direction=int(direction),
        entry=float(entry), invalidation=float(invalidation),
        broker_stop=float(broker_stop),
        targets=[float(t) for t in (targets or [])],
        conviction=(conv["score"] if conv else None),
        conviction_evidence=conv,
        risk_class=risk_class,
        risk_reasons=list(risk_reasons or []),
        entry_decision=entry_decision,
        evidence=evidence,
        independent_factors=len(survivors),
        merged_notes=list(merged))
