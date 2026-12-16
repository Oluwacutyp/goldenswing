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

from .data import (
    MAX_PRICE,
    TF_MINUTES,
    clean_text,
    exact_int,
    finite_number,
    is_stale,
    plain_dict,
    plain_list,
    plain_str,
    plain_tf,
    to_utc,
)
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
        object.__setattr__(self, "kind", plain_str(self.kind))
        object.__setattr__(self, "from_tf", plain_tf(self.from_tf))
        object.__setattr__(self, "to_tf", plain_tf(self.to_tf))
        if self.kind not in KINDS:
            raise ValueError(f"unknown relationship kind {self.kind!r}")
        if self.from_tf is None or self.to_tf is None \
                or TF_MINUTES[self.from_tf] <= TF_MINUTES[self.to_tf]:
            raise ValueError(
                "relationship must run higher -> lower timeframe")
        for name in ("description", "evidence"):
            v = clean_text(getattr(self, name), 2000,
                           multiline=True)
            if v is None:
                raise ValueError(
                    f"relationship {name} must be bounded text")
            object.__setattr__(self, name, v)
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
        # Re-validate: a forged kind/confidence is refused,
        # not serialized into the record.
        Relationship(
            kind=self.kind, from_tf=self.from_tf, to_tf=self.to_tf,
            description=self.description, evidence=self.evidence,
            confidence=self.confidence, timestamp=self.timestamp,
            expiry=self.expiry)
        return {
            "kind": plain_str(self.kind),
            "from_tf": plain_tf(self.from_tf),
            "to_tf": plain_tf(self.to_tf),
            "description": plain_str(self.description),
            "evidence": plain_str(self.evidence),
            "confidence": finite_number(self.confidence),
            "timestamp": pd.Timestamp(self.timestamp).isoformat(),
            "expiry": (pd.Timestamp(self.expiry).isoformat()
                       if self.expiry is not None else None),
        }


@dataclass
class RelationshipExplanation:
    relationships: list = field(default_factory=list)
    plain_language: str = ""

    def __post_init__(self):
        rels = plain_list(self.relationships)
        if rels is None or len(rels) > 64 or not all(
                isinstance(r, Relationship) for r in rels):
            raise ValueError(
                "explanation relationships must be Relationships")
        # Copy + re-validate each: caller aliasing / forged
        # fields cannot rewrite the explanation.
        self.relationships = [
            Relationship(**{k: getattr(r, k) for k in (
                "kind", "from_tf", "to_tf", "description",
                "evidence", "confidence", "timestamp",
                "expiry")}) for r in rels]
        plain = clean_text(self.plain_language, 20000,
                           allow_empty=True, multiline=True)
        if plain is None:
            raise ValueError(
                "explanation plain_language must be bounded text")
        self.plain_language = plain

    def as_dict(self) -> dict:
        # Forged relationships/plain_language are refused by
        # name, never silently dropped or serialized.
        clean = RelationshipExplanation(
            relationships=self.relationships,
            plain_language=self.plain_language)
        return {
            "relationships": [r.as_dict()
                              for r in clean.relationships],
            "plain_language": clean.plain_language,
        }


def _valid_state(tf, state):
    """A state that may ground a claim for ``tf``, or None.
    Forged structure/regime/quality/clock/numbers (mutated past
    the frozen dataclass) is an absent read, never a conflict.
    A last close after its own as_of is future evidence."""
    if not isinstance(state, TimeframeState) \
            or plain_tf(state.timeframe) != plain_tf(tf) \
            or clean_text(state.symbol, 64) is None \
            or not clean_text(state.symbol, 64).strip() \
            or plain_str(state.structure) not in STRUCTURES \
            or plain_str(state.regime) not in REGIMES \
            or plain_str(state.data_quality) not in (
                "ok", "stale", "missing", "gap"):
        return None
    try:
        as_of = to_utc(state.as_of)
        last = to_utc(state.last_close_ts)
    except (ValueError, TypeError):
        return None
    if last > as_of:
        return None
    lc = finite_number(state.last_close)
    if state.data_quality == "missing":
        if lc is not None and not 0 < lc <= MAX_PRICE:
            return None
    elif lc is None or not 0 < lc <= MAX_PRICE:
        return None
    atr = finite_number(state.atr)
    if atr is None or not 0 <= atr <= MAX_PRICE:
        return None
    if exact_int(state.n_bars, 0, 10**9) is None:
        return None
    if state.data_quality == "ok" and state.n_bars == 0:
        return None
    return state


def _coherent(hi, lo) -> bool:
    """Two reads may be compared only when they are the same
    symbol at the same decision instant, each fresh on its
    own clock.  A 2020 H4 beside a 2026 M5, an EURUSD H4
    beside an XAUUSD M5, or a stale last close dressed ok
    claims nothing."""
    return (plain_str(hi.symbol) == plain_str(lo.symbol)
            and to_utc(hi.as_of) == to_utc(lo.as_of)
            and not is_stale(hi.last_close_ts, hi.timeframe,
                             hi.as_of)
            and not is_stale(lo.last_close_ts, lo.timeframe,
                             lo.as_of))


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
    hi_s = plain_str(hi.structure)
    lo_s = plain_str(lo.structure)
    def _last(s):
        v = finite_number(s.last_close)
        return f"{v:.2f}" if v is not None else "n/a"
    ev = (f"{plain_tf(hi.timeframe)} {hi_s}/"
          f"{plain_str(hi.regime)} (last "
          f"{_last(hi)} @ {hi.last_close_ts}); "
          f"{plain_tf(lo.timeframe)} {lo_s}/"
          f"{plain_str(lo.regime)} (last "
          f"{_last(lo)} @ {lo.last_close_ts})")
    if plain_str(hi.data_quality) != "ok" \
            or plain_str(lo.data_quality) != "ok" \
            or hi_s not in STRUCTURES or lo_s not in STRUCTURES \
            or hi_s == "unclear" or lo_s == "unclear":
        # Absent/unclear/forged reads claim nothing — in
        # particular they are not a "conflict".
        return Relationship(
            kind="stale_or_missing", from_tf=hi.timeframe,
            to_tf=lo.timeframe,
            description=(f"{plain_tf(hi.timeframe)} or {plain_tf(lo.timeframe)} read is "
                         "stale/missing/unclear — no relationship "
                         "is claimed from an absent read"),
            evidence=ev, confidence=0.5, timestamp=as_of)
    if hi_s in ("uptrend", "downtrend") and lo_s == hi_s:
        return Relationship(
            kind="alignment", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{plain_tf(lo.timeframe)} agrees with {plain_tf(hi.timeframe)}: "
                         f"both {hi_s}"),
            evidence=ev, confidence=0.8, timestamp=as_of)
    if hi_s == "range" and lo_s == "range":
        return Relationship(
            kind="alignment", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{plain_tf(lo.timeframe)} agrees with {plain_tf(hi.timeframe)}: "
                         f"both ranging — no disagreement to name"),
            evidence=ev, confidence=0.8, timestamp=as_of)
    if hi_s == "range" and lo_s in ("uptrend", "downtrend"):
        return Relationship(
            kind="range_test", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{plain_tf(lo.timeframe)} is {lo_s} inside the "
                         f"{plain_tf(hi.timeframe)} range — the lower timeframe "
                         f"is testing the range, not yet a breakout "
                         f"and not a conflict"),
            evidence=ev, confidence=0.6, timestamp=as_of)
    if hi_s in ("uptrend", "downtrend") and lo_s == "range":
        return Relationship(
            kind="pullback", from_tf=hi.timeframe, to_tf=lo.timeframe,
            description=(f"{plain_tf(lo.timeframe)} is ranging inside the "
                         f"{plain_tf(hi.timeframe)} {hi_s} — a pullback / "
                         f"consolidation inside the larger move"),
            evidence=ev, confidence=0.7, timestamp=as_of)
    if hi_s == "uptrend" and lo_s == "downtrend":
        return Relationship(
            kind="reversal_attempt", from_tf=hi.timeframe,
            to_tf=lo.timeframe,
            description=(f"{plain_tf(lo.timeframe)} is downtrending against the "
                         f"{plain_tf(hi.timeframe)} uptrend — a reversal attempt "
                         f"or a deeper pullback; not an auto-reject"),
            evidence=ev, confidence=0.6, timestamp=as_of)
    if hi_s == "downtrend" and lo_s == "uptrend":
        return Relationship(
            kind="reversal_attempt", from_tf=hi.timeframe,
            to_tf=lo.timeframe,
            description=(f"{plain_tf(lo.timeframe)} is uptrending against the "
                         f"{plain_tf(hi.timeframe)} downtrend — a reversal attempt "
                         f"or a deeper pullback; not an auto-reject"),
            evidence=ev, confidence=0.6, timestamp=as_of)
    return Relationship(
        kind="conflict", from_tf=hi.timeframe, to_tf=lo.timeframe,
        description=(f"{plain_tf(hi.timeframe)} ({hi_s}) and {plain_tf(lo.timeframe)} "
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
    states = plain_dict(states)
    if not states:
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
        if hi is None or lo is None or not _coherent(hi, lo):
            if hi_tf in states and lo_tf in states:
                rels.append(_absent_pair(
                    hi_tf, lo_tf, as_of,
                    "stale/missing/invalid/incoherent"))
            continue
        rels.append(_pair_relation(hi, lo, as_of))
    # Sequence: H4 formation -> M5 trigger (the slice's own
    # thesis) — only from two present, ok, clear, coherent
    # reads whose shapes actually sequence: the lower clock
    # acting inside the higher move (same trend, pullback
    # range inside a trend, or trending inside a range).
    # Range/range and opposite trends are not a sequence.
    h4, m5 = valid.get("H4"), valid.get("M5")
    seq_shape = h4 is not None and m5 is not None and (
        (plain_str(h4.structure) in ("uptrend", "downtrend")
         and plain_str(m5.structure) in (
             plain_str(h4.structure), "range"))
        or (plain_str(h4.structure) == "range"
            and plain_str(m5.structure) in ("uptrend", "downtrend")))
    if seq_shape and _coherent(h4, m5) \
            and plain_str(h4.data_quality) == "ok" and plain_str(m5.data_quality) == "ok":
        rels.append(Relationship(
            kind="sequence", from_tf="H4", to_tf="M5",
            description=(f"H4 {plain_str(h4.structure)} provides the "
                         f"context; M5 {plain_str(m5.structure)} "
                         "carries the trigger — "
                         f"the lower timeframe is acting inside the "
                         f"higher timeframe's move"),
            evidence=(f"H4 {plain_str(h4.structure)}/"
                      f"{plain_str(h4.regime)}; M5 "
                      f"{plain_str(m5.structure)}/"
                      f"{plain_str(m5.regime)}"),
            confidence=0.7, timestamp=as_of))
    elif "H4" in states and "M5" in states and not any(
            r.from_tf == "H4" and r.to_tf == "M5" for r in rels):
        # Both clocks present but no sequence shape: name the
        # pair honestly (reversal_attempt / alignment / absent)
        # instead of dropping it — "no timeframe pair is
        # present" was false with H4+M5 in hand, and opposite
        # trends are information, not silence.
        if h4 is not None and m5 is not None \
                and _coherent(h4, m5):
            rels.append(_pair_relation(h4, m5, as_of))
        elif not rels:
            rels.append(_absent_pair("H4", "M5", as_of,
                                     "stale/missing/invalid/"
                                     "incoherent"))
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
