"""Multi-timeframe relationship intelligence (blueprint §5).

Independent reading and combined interpretation are separate
capabilities.  The relationship engine consumes independent
timeframe snapshots and builds TYPED relationships — not a
majority vote, not an averaged "mixed" label, and no universal
"all timeframes must align" rule.

Disagreement is information, not an automatic veto: a countertrend
M5 idea can be evaluated as a short-horizon thesis while D1/H4
remain bullish, carrying its own horizon, invalidation and risk.

Relationship kinds:
- ``alignment`` — two timeframe structures agree.
- ``pullback`` — a lower timeframe is correcting within a
  higher-timeframe move.
- ``conflict`` — a lower timeframe has invalidated or threatens a
  higher-timeframe premise.
- ``reversal_attempt`` — a lower timeframe is attempting a reversal
  against the higher-timeframe trend.
- ``sweep_confirmation`` — a liquidity sweep on one clock followed
  by structural confirmation on another.
- ``sequence`` — a higher-timeframe formation followed by the
  expected lower-timeframe displacement/shift/retest/trigger.
- ``range_test`` — a lower timeframe is trending inside a
  higher-timeframe range: it is testing the range, not yet a
  breakout and not a conflict (the higher timeframe has not
  been invalidated).
- ``stale_or_missing`` — a timeframe's read is stale or absent.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .data import finite_number, to_utc, valid_tf
from .timeframe import REGIMES, STRUCTURES, TimeframeState

KINDS = ("alignment", "pullback", "conflict", "reversal_attempt",
         "sweep_confirmation", "sequence", "range_test",
         "stale_or_missing")


@dataclass(frozen=True)
class Relationship:
    """One typed relationship between two timeframe states."""
    kind: str
    from_tf: str
    to_tf: str
    description: str
    evidence: str
    confidence: float            # 0..1, calibrated meaning: share of
                                 # the named evidence that is present
    timestamp: pd.Timestamp
    expiry: pd.Timestamp | None = None

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"unknown relationship kind {self.kind!r}")
        if not valid_tf(self.from_tf) or not valid_tf(self.to_tf):
            raise ValueError("relationship timeframes must be known")
        for name in ("description", "evidence"):
            if not isinstance(getattr(self, name), str) \
                    or not getattr(self, name):
                raise ValueError(f"relationship {name} must be text")
        conf = finite_number(self.confidence)
        if conf is None or not 0 <= conf <= 1:
            raise ValueError("relationship confidence must be 0..1")
        object.__setattr__(self, "confidence", conf)
        object.__setattr__(self, "timestamp", to_utc(self.timestamp))
        if self.expiry is not None:
            object.__setattr__(self, "expiry", to_utc(self.expiry))
            if self.expiry < self.timestamp:
                raise ValueError("relationship expiry precedes it")

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "from_tf": self.from_tf,
            "to_tf": self.to_tf,
            "description": self.description,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "timestamp": pd.Timestamp(self.timestamp).isoformat(),
            "expiry": (pd.Timestamp(self.expiry).isoformat()
                       if self.expiry is not None else None),
        }


@dataclass
class RelationshipExplanation:
    relationships: list = field(default_factory=list)
    plain_language: str = ""

    def as_dict(self) -> dict:
        rels = self.relationships if isinstance(
            self.relationships, (list, tuple)) else []
        out = []
        for r in rels:
            if isinstance(r, Relationship):
                try:
                    out.append(r.as_dict())
                except (ValueError, TypeError, AttributeError):
                    continue
        return {
            "relationships": out,
            "plain_language": (self.plain_language if isinstance(
                self.plain_language, str) else ""),
        }


def _valid_state(tf, state):
    """A state that may ground a claim for ``tf``, or None.
    Forged structure/regime/quality/clock (mutated past the
    frozen dataclass) is an absent read, never a conflict."""
    if not isinstance(state, TimeframeState) \
            or state.timeframe != tf \
            or state.structure not in STRUCTURES \
            or state.regime not in REGIMES \
            or state.data_quality not in ("ok", "stale", "missing",
                                          "gap"):
        return None
    try:
        to_utc(state.as_of)
        to_utc(state.last_close_ts)
    except (ValueError, TypeError):
        return None
    return state


def _absent_pair(hi_tf, lo_tf, as_of, why):
    return Relationship(
        kind="stale_or_missing", from_tf=hi_tf, to_tf=lo_tf,
        description=(f"{hi_tf} or {lo_tf} read is {why} — no "
                     "relationship is claimed from an absent read"),
        evidence=f"{hi_tf}/{lo_tf}: {why}",
        confidence=0.5, timestamp=as_of)


def _pair_relation(hi: TimeframeState, lo: TimeframeState,
                   as_of: pd.Timestamp) -> Relationship:
    """Classify the relationship between a higher and a lower
    timeframe state from their OWN structures (never a vote)."""
    hi_s, lo_s = hi.structure, lo.structure
    def _last(s):
        v = finite_number(s.last_close)
        return f"{v:.2f}" if v is not None else "n/a"
    ev = (f"{hi.timeframe} {hi_s}/{hi.regime} (last "
          f"{_last(hi)} @ {hi.last_close_ts}); "
          f"{lo.timeframe} {lo_s}/{lo.regime} (last "
          f"{_last(lo)} @ {lo.last_close_ts})")
    if hi.data_quality != "ok" or lo.data_quality != "ok" \
            or hi_s not in STRUCTURES or lo_s not in STRUCTURES \
            or hi_s == "unclear" or lo_s == "unclear":
        # Absent/unclear/forged reads claim nothing — in
        # particular they are not a "conflict".
        return Relationship(
            kind="stale_or_missing", from_tf=hi.timeframe,
            to_tf=lo.timeframe,
            description=(f"{hi.timeframe} or {lo.timeframe} read is "
                         "stale/missing/unclear — no relationship "
                         "is claimed from an absent read"),
            evidence=ev, confidence=0.5, timestamp=as_of)
    if hi_s in ("uptrend", "downtrend") and lo_s == hi_s:
        return Relationship(
            kind="alignment", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{lo.timeframe} agrees with {hi.timeframe}: "
                         f"both {hi_s}"),
            evidence=ev, confidence=0.8, timestamp=as_of)
    if hi_s == "range" and lo_s == "range":
        return Relationship(
            kind="alignment", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{lo.timeframe} agrees with {hi.timeframe}: "
                         f"both ranging — no disagreement to name"),
            evidence=ev, confidence=0.8, timestamp=as_of)
    if hi_s == "range" and lo_s in ("uptrend", "downtrend"):
        return Relationship(
            kind="range_test", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{lo.timeframe} is {lo_s} inside the "
                         f"{hi.timeframe} range — the lower timeframe "
                         f"is testing the range, not yet a breakout "
                         f"and not a conflict"),
            evidence=ev, confidence=0.6, timestamp=as_of)
    if hi_s in ("uptrend", "downtrend") and lo_s == "range":
        return Relationship(
            kind="pullback", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{lo.timeframe} is ranging inside the "
                         f"{hi.timeframe} {hi_s} — a pullback / "
                         f"consolidation inside the larger move"),
            evidence=ev, confidence=0.7, timestamp=as_of)
    if hi_s == "uptrend" and lo_s == "downtrend":
        return Relationship(
            kind="reversal_attempt", from_tf=hi.timeframe,
            to_tf=lo.timeframe,
            description=(f"{lo.timeframe} is downtrending against the "
                         f"{hi.timeframe} uptrend — a reversal attempt "
                         f"or a deeper pullback; not an auto-reject"),
            evidence=ev, confidence=0.6, timestamp=as_of)
    if hi_s == "downtrend" and lo_s == "uptrend":
        return Relationship(
            kind="reversal_attempt", from_tf=hi.timeframe,
            to_tf=lo.timeframe,
            description=(f"{lo.timeframe} is uptrending against the "
                         f"{hi.timeframe} downtrend — a reversal attempt "
                         f"or a deeper pullback; not an auto-reject"),
            evidence=ev, confidence=0.6, timestamp=as_of)
    return Relationship(
        kind="conflict", from_tf=hi.timeframe, to_tf=lo.timeframe,
        description=(f"{hi.timeframe} ({hi_s}) and {lo.timeframe} "
                     f"({lo_s}) disagree with no pullback shape — "
                     f"a genuine conflict to name, not average away"),
        evidence=ev, confidence=0.6, timestamp=as_of)


def explain_relationships(
        states: dict[str, TimeframeState]) -> RelationshipExplanation:
    """Build typed relationships over the independent states and a
    plain-language explanation.  Adjacent timeframe pairs are
    compared down the nine-ladder (D1→H4→H2→H1→M30→M15→M5→M3→M1)
    plus the H4→M5 sequence (formation → trigger).  Pairs are only
    built for timeframes present in ``states``."""
    if not isinstance(states, dict) or not states:
        return RelationshipExplanation(
            relationships=[],
            plain_language="No timeframe states — no relationship "
                           "is claimed from absent reads.")
    pairs = [("D1", "H4"), ("H4", "H2"), ("H2", "H1"), ("H1", "M30"),
             ("M30", "M15"), ("M15", "M5"), ("M5", "M3"), ("M3", "M1")]
    # Only valid states on known clocks ground anything; a junk
    # extra state neither crashes nor sets the timestamp.
    valid = {tf: _valid_state(tf, states.get(tf))
             for tf in {t for pair in pairs for t in pair}}
    used = [st for st in valid.values() if st is not None]
    if not used:
        return RelationshipExplanation(
            relationships=[],
            plain_language="No valid timeframe states — no "
                           "relationship is claimed from absent "
                           "reads.")
    as_of = max(to_utc(st.as_of) for st in used)
    rels: list[Relationship] = []
    for hi_tf, lo_tf in pairs:
        if hi_tf not in states and lo_tf not in states:
            continue
        hi, lo = valid.get(hi_tf), valid.get(lo_tf)
        if hi is None or lo is None:
            if hi_tf in states and lo_tf in states:
                rels.append(_absent_pair(hi_tf, lo_tf, as_of,
                                         "stale/missing/invalid"))
            continue
        rels.append(_pair_relation(hi, lo, as_of))
    # Sequence: H4 formation -> M5 trigger (the slice's own
    # thesis) — only from two present, ok, clear reads.  Both
    # missing used to claim sequence at 0.7.
    h4, m5 = valid.get("H4"), valid.get("M5")
    if h4 is not None and m5 is not None \
            and h4.data_quality == "ok" and m5.data_quality == "ok" \
            and h4.structure != "unclear" \
            and m5.structure != "unclear":
        rels.append(Relationship(
            kind="sequence", from_tf="H4", to_tf="M5",
            description=(f"H4 {h4.structure} provides the context; "
                         f"M5 {m5.structure} carries the trigger — "
                         f"the lower timeframe is acting inside the "
                         f"higher timeframe's move"),
            evidence=(f"H4 {h4.structure}/{h4.regime}; "
                      f"M5 {m5.structure}/{m5.regime}"),
            confidence=0.7, timestamp=as_of))
    if not rels:
        return RelationshipExplanation(
            relationships=[],
            plain_language="No timeframe pair is present — no "
                           "relationship is claimed from absent "
                           "reads.")
    lines = []
    for r in rels:
        lines.append(f"- {r.from_tf} → {r.to_tf} [{r.kind}]: "
                     f"{r.description}")
    plain = (
        "Market structure by timeframe, read independently and then "
        "compared:\n" + "\n".join(lines) +
        "\nDisagreement above is a named relationship, not a veto: "
        "a lower timeframe may trade its own thesis (with its own "
        "horizon and invalidation) while a higher timeframe reads "
        "differently.")
    return RelationshipExplanation(relationships=rels, plain_language=plain)
