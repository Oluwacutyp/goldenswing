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

import re
from dataclasses import dataclass, field

import pandas as pd

from .data import (
    TF_MINUTES,
    finite_number,
    is_stale,
    plain_dict,
    plain_list,
    plain_str,
    plain_tf,
    safe_text,
    to_utc,
)
from .timeframe import STRUCTURES, TimeframeState, state_claim_ok

KINDS = ("alignment", "pullback", "conflict", "reversal_attempt",
         "sweep_confirmation", "sequence", "range_test",
         "stale_or_missing")

# Plain-phrase dissent (reader13c): the typed kind and its
# plain words are one claim — a stale_or_missing whose
# description says "aligned, both uptrend", or an alignment
# whose text claims a genuine conflict, mints the reading
# the kind refused.  Strong claim phrases only, negation
# ("no disagreement", "not a conflict") is not a claim, and
# a reversal naming its deeper-pullback alternative is the
# generated honest phrasing.
_PHRASE_CLAIMS = (
    ("alignment", re.compile(
        r"\b(?:aligned|alignment|agrees with|in agreement"
        r"|both (?:uptrend|downtrend|ranging))\b")),
    ("conflict", re.compile(
        r"\b(?:genuine conflict|timeframes? (?:conflict"
        r"|disagree)|in conflict)\b")),
    ("stale_or_missing", re.compile(
        r"\b(?:stale/missing|no relationship is claimed"
        r"|absent read)\b")),
    ("reversal_attempt", re.compile(r"\breversal attempt\b")),
    ("sweep_confirmation", re.compile(
        r"\b(?:sweep confirmation|confirmed sweep)\b")),
    ("range_test", re.compile(r"\btesting the range\b")),
    ("pullback", re.compile(r"\bpullback\b")),
)
_PHRASE_ALLOWED = {("reversal_attempt", "pullback")}


def _phrase_claims(text: str) -> set:
    low = " " + text.casefold() + " "
    claims = set()
    for kind, pat in _PHRASE_CLAIMS:
        for m in pat.finditer(low):
            before = low[max(0, m.start() - 24):m.start()]
            if re.search(r"\b(?:no|not|never|n't)\s+"
                         r"(?:\w+\s+){0,2}$", before):
                continue
            claims.add(kind)
    return claims


def _phrase_dissent(kind: str, *texts: str) -> bool:
    claims = set()
    for t in texts:
        claims |= _phrase_claims(t)
    return any(c != kind and (kind, c) not in _PHRASE_ALLOWED
               for c in claims)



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
            v = safe_text(getattr(self, name), 2000,
                          multiline=True)
            if v is None:
                raise ValueError(
                    f"relationship {name} must be bounded text")
            object.__setattr__(self, name, v)
        conf = finite_number(self.confidence)
        if conf is None or not 0 <= conf <= 1:
            raise ValueError("relationship confidence must be 0..1")
        # Confidence coherence (intel9b): a named relationship
        # with zero evidence present claims nothing, and an
        # absent read is never certain — stale_or_missing is
        # the engine's 0.5 "no claim", not a finding.
        if self.kind == "stale_or_missing" and conf > 0.5:
            raise ValueError(
                "stale_or_missing confidence must be <= 0.5")
        if self.kind != "stale_or_missing" and conf == 0:
            raise ValueError(
                "named relationship confidence must be > 0")
        if _phrase_dissent(self.kind, self.description,
                           self.evidence):
            raise ValueError(
                "relationship plain phrase dissents from "
                f"its kind {self.kind!r}")
        object.__setattr__(self, "confidence", conf)
        object.__setattr__(self, "timestamp", to_utc(self.timestamp))
        if self.expiry is not None:
            object.__setattr__(self, "expiry", to_utc(self.expiry))
            if self.expiry < self.timestamp:
                raise ValueError("relationship expiry precedes it")

    def as_dict(self) -> dict:
        # Re-validate: a forged kind/confidence is refused,
        # not serialized into the record.
        # Read once into a normalized copy: a forged flip
        # subclass must not validate as one confidence and
        # serialize as another (intel7b).
        clean = Relationship(
            kind=self.kind, from_tf=self.from_tf, to_tf=self.to_tf,
            description=self.description, evidence=self.evidence,
            confidence=self.confidence, timestamp=self.timestamp,
            expiry=self.expiry)
        return {
            "kind": clean.kind,
            "from_tf": clean.from_tf,
            "to_tf": clean.to_tf,
            "description": clean.description,
            "evidence": clean.evidence,
            "confidence": clean.confidence,
            "timestamp": clean.timestamp.isoformat(),
            "expiry": (clean.expiry.isoformat()
                       if clean.expiry is not None else None),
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
        seen = set()
        for r in self.relationships:
            # One claim per pair, any kind: alignment +
            # conflict for one pair mints both readings of
            # one sample (intel8b).
            key = (r.from_tf, r.to_tf)
            if key in seen:
                # Duplicate/conflicting claims for one pair
                # inflate the record (intel7b).
                raise ValueError(
                    "explanation duplicate relationship "
                    f"{key}")
            seen.add(key)
        # One explanation, one decision instant: relationships
        # stamped a year apart are two readings spliced into
        # one record (intel9b).
        if len({r.timestamp for r in self.relationships}) > 1:
            raise ValueError(
                "explanation relationships span instants")
        plain = safe_text(self.plain_language, 20000,
                          allow_empty=True, multiline=True)
        if plain is None:
            raise ValueError(
                "explanation plain_language must be bounded text")
        self.plain_language = plain
        kinds = {r.kind for r in self.relationships}
        claims = _phrase_claims(plain)
        if claims and not claims <= kinds and not (
                not kinds and claims <= {"stale_or_missing"}) \
                and not (
                kinds == {"reversal_attempt"}
                and claims <= {"reversal_attempt", "pullback"}):
            raise ValueError(
                "explanation plain_language dissents from "
                "its relationships")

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
    """A normalized state that may ground a claim for ``tf``,
    or None.  Fields are read ONCE into a plain copy (a forged
    flip subclass cannot validate as one fact and claim
    another, intel7b).  Forged structure/regime/quality/clock/
    numbers is an absent read, never a conflict.  A future
    last close, a coverage-impossible claim (trend regime on
    3 bars,
    uptrend with ATR 0), or a "missing" state carrying a read
    grounds nothing."""
    if not isinstance(state, TimeframeState):
        return None
    try:
        clean = TimeframeState(
            symbol=state.symbol, timeframe=state.timeframe,
            as_of=state.as_of, last_close_ts=state.last_close_ts,
            last_close=state.last_close,
            structure=state.structure, regime=state.regime,
            atr=state.atr, swings=state.swings,
            levels=state.levels, n_bars=state.n_bars,
            data_quality=state.data_quality, source=state.source,
            provenance=state.provenance)
    except Exception:  # noqa: BLE001 - a flipping property
        return None  # raising anything is an absent read
    if clean.timeframe != plain_tf(tf):
        return None
    if clean.data_quality == "missing":
        # Constructor already enforces the missing shape.
        return clean
    if clean.last_close_ts > clean.as_of:
        return None  # future evidence (== as_of is the
        # just-closed instant; inside the forming window is
        # an unclosed bar claimed fresh, intel8b)
    if not state_claim_ok(clean):
        return None
    return clean


def _coherent(hi, lo) -> bool:
    """Two reads may be compared only when they are the same
    symbol at the same decision instant, each fresh on its
    own clock.  A 2020 H4 beside a 2026 M5, an EURUSD H4
    beside an XAUUSD M5, or a stale last close dressed ok
    claims nothing."""
    if not (plain_str(hi.symbol) == plain_str(lo.symbol)
            and to_utc(hi.as_of) == to_utc(lo.as_of)
            and not is_stale(hi.last_close_ts, hi.timeframe,
                             hi.as_of)
            and not is_stale(lo.last_close_ts, lo.timeframe,
                             lo.as_of)):
        return False
    # Same instrument, same instant: prices a third of the
    # instrument apart (3900 vs 2500), or ATRs orders of
    # magnitude apart, are two different tapes filed as one
    # market — no alignment is minted from them (reader11c).
    # Bounds are generous: a real H4/M5 pair sits far inside.
    hi_p, lo_p = finite_number(hi.last_close), \
        finite_number(lo.last_close)
    hi_a, lo_a = finite_number(hi.atr), finite_number(lo.atr)
    if hi_p is not None and lo_p is not None:
        bound = max(0.05 * min(hi_p, lo_p),
                    20 * max(hi_a or 0.0, lo_a or 0.0))
        if abs(hi_p - lo_p) > bound:
            return False
    return not (hi_a and lo_a
                and max(hi_a, lo_a) / min(hi_a, lo_a) > 50)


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
    # Identical object under two clocks is one sample filed
    # twice, never two independent reads agreeing (intel8b).
    seen_ids = {}
    for tf, st in list(valid.items()):
        raw = states.get(tf)
        if st is not None and id(raw) in seen_ids:
            valid[tf] = None
            valid[seen_ids[id(raw)]] = None
        elif st is not None:
            seen_ids[id(raw)] = tf
    # A copied swing/level list filed under two clocks is
    # one sample, not two independent reads agreeing
    # (intel9b).  The copy may be epsilon-respelled past the
    # old 1e-6 rounding, time-shifted by the lower clock's
    # step, a subset of the higher clock's pivots, or hidden
    # beside an extra level — each escape minted alignment
    # (reader11c).  Swings and levels are compared as their
    # own lists; an exact copy of any size, or an approximate
    # subset of two or more, is one voice.
    def _approx_subset(small, big, tol):
        used_idx = set()
        for item in small:
            hit = None
            for j, other in enumerate(big):
                if j in used_idx or other["kind"] != item["kind"]:
                    continue
                if abs(other["price"] - item["price"]) <= 0.05 \
                        and abs((other["ts"] - item["ts"])
                                .total_seconds()) <= tol:
                    hit = j
                    break
            if hit is None:
                return False
            used_idx.add(hit)
        return True

    def _copied(a_tf, a, b_tf, b):
        tol = min(TF_MINUTES[a_tf], TF_MINUTES[b_tf]) * 60
        # Swings copied as levels (high->resistance,
        # low->support) are the same pivots wearing the
        # other list's kinds (reader12c): compare the
        # kind-mapped lists across names too.
        _kind_map = {"high": "resistance", "low": "support",
                     "resistance": "high", "support": "low"}
        pairs = [("swings", "swings"), ("levels", "levels"),
                 ("swings", "levels"), ("levels", "swings")]
        for name_a, name_b in pairs:
            left = list(getattr(a, name_a))
            right = [{**i, "kind": _kind_map.get(
                i["kind"], i["kind"])}
                for i in getattr(b, name_b)] \
                if name_a != name_b else list(
                    getattr(b, name_b))
            if not left or not right:
                continue
            exact = sorted(
                (i["kind"], i["ts"], round(i["price"], 6))
                for i in left) == sorted(
                (i["kind"], i["ts"], round(i["price"], 6))
                for i in right)
            if exact:
                return True
            if min(len(left), len(right)) >= 2 and (
                    _approx_subset(left, right, tol)
                    or _approx_subset(right, left, tol)):
                return True
        return False

    present = [(tf, st) for tf, st in valid.items()
               if st is not None]
    for i, (tf_a, st_a) in enumerate(present):
        for tf_b, st_b in present[i + 1:]:
            if _copied(tf_a, st_a, tf_b, st_b):
                valid[tf_a] = None
                valid[tf_b] = None
    used = [st for st in valid.values() if st is not None]
    # Per-pair timestamps (intel7b): an unrelated valid/forged
    # state at a far-future as_of must not poison every
    # relationship's timestamp.  A coherent pair shares one
    # decision instant; an absent pair is stamped at the
    # earlier valid side (never the later).
    def readable_as_of(st):
        try:
            return to_utc(st.as_of)
        except Exception:  # noqa: BLE001 - junk is absent
            return None

    # Junk extra states neither set the timestamp nor get
    # their flipping properties read (intel8b).
    stamps = [st.as_of for st in used] + [
        t for t in (readable_as_of(states.get(tf))
                    for tf in valid) if t is not None]
    fallback = min(stamps) if stamps else None

    def pair_ts(hi, lo):
        sides = [st.as_of for st in (hi, lo) if st is not None]
        return min(sides) if sides else fallback

    rels: list[Relationship] = []
    for hi_tf, lo_tf in pairs:
        if hi_tf not in states and lo_tf not in states:
            continue
        hi, lo = valid.get(hi_tf), valid.get(lo_tf)
        if hi is None or lo is None or not _coherent(hi, lo):
            if hi_tf in states and lo_tf in states \
                    and pair_ts(hi, lo) is not None:
                rels.append(_absent_pair(
                    hi_tf, lo_tf, pair_ts(hi, lo),
                    "stale/missing/invalid/incoherent"))
            continue
        rels.append(_pair_relation(hi, lo, hi.as_of))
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
            confidence=0.7, timestamp=h4.as_of))
    elif "H4" in states and "M5" in states and not any(
            r.from_tf == "H4" and r.to_tf == "M5" for r in rels):
        # Both clocks present but no sequence shape: name the
        # pair honestly (reversal_attempt / alignment / absent)
        # instead of dropping it — "no timeframe pair is
        # present" was false with H4+M5 in hand, and opposite
        # trends are information, not silence.
        if h4 is not None and m5 is not None \
                and _coherent(h4, m5):
            rels.append(_pair_relation(h4, m5, h4.as_of))
        elif not rels and pair_ts(h4, m5) is not None:
            rels.append(_absent_pair("H4", "M5",
                                     pair_ts(h4, m5),
                                     "stale/missing/invalid/"
                                     "incoherent"))
    if not rels:
        return RelationshipExplanation(
            relationships=[],
            plain_language="No timeframe pair is present — no "
                           "relationship is claimed from absent "
                           "reads.")
    # One explanation, one instant (intel9b): per-pair stamps
    # from incoherent states are normalized to the earliest
    # relationship instant, never spliced into one record
    # claiming agreement across decision instants.
    if len({r.timestamp for r in rels}) > 1:
        stamp = min(r.timestamp for r in rels)
        rels = [Relationship(
            kind=r.kind, from_tf=r.from_tf, to_tf=r.to_tf,
            description=r.description, evidence=r.evidence,
            confidence=r.confidence, timestamp=stamp,
            expiry=r.expiry if r.expiry is None
            or r.expiry >= stamp else None) for r in rels]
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
