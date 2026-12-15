"""Judgment (owner order 2026-11-27 — the formula core is
RETIRED, and no AI judges a trade).

"What you build is just code-set conditions you align
together for it to follow" — that shape is dead.  "You just
need to fix the code" (owner, 2026-11-27) — the brain
having to use a key is a drag, and an AI looking at the
market is not a system.  So the judgment is CODE, always.
No LLM/AI judges a trade (owner ruling 2026-10-23: LLM out
of the live decision path, explanation drafting only).

The judgment, in his words (2026-10-23): market-state
estimation → competing scenarios → evidence evaluation →
decision/abstention.

CODE (this module) — the verdict is the scenarios
competing on the market's own measured evidence:
- Market-state estimation: the measured evidence
  (``DecisionStructure``) — displacement vs absorption,
  acceptance-by-closes, follow-through, phase by structure,
  HTF bias, Asymmetry.  The measurement reads the bars at
  decision time through the organs that already measure them
  (live/displacement.py's thresholds, live/asymmetry.py's
  score, the funnel's HTF biases and regime label) — never
  a hand-set prior, weight, or bar.
- Competing scenarios: LONG and SHORT.  The evidence
  supports the scenario with more reads behind it.  A tie
  is a conflict; no reads is no evidence.  The support
  comparison is the competition — not a ratio bar.  A take
  needs at least 2 measured reads (a count floor, not a
  threshold on any one read).  The 26 Nov case is the
  proof it must be support, not unanimity: the evidence
  supported LONG 3-to-2 and the verdict followed LONG.
- Evidence evaluation: the decision follows the supported
  scenario — but only when the candle sequence has answered
  at the level (a reaction read for the candidate): a level
  is a question, the candle sequence is the answer.
  Confirmations are evidence, never vetoes.  The payoff is
  the structure's own geometry, recorded, never a verdict
  condition — "no target" is not a trade-existence fact.
- Decision/abstention: take when the supported scenario is
  the candidate's and the reaction has answered; abstain
  when the evidence supports neither, conflicts, fights
  the candidate, or the reaction has not answered.
- Hard stops ONLY for trade-existence facts.  The verdict
  must change when the evidence changes — the test proves
  it (same setup, two different market-structure inputs,
  verdict changes), and the 26 Nov screenshot case is the
  acceptance case (a pullback sell against an upward
  displacement reads BUY, not SELL).

EXPLANATION DRAFTING (execution/judgment_brain.py): a
brain, if one is configured, drafts a plain-words
explanation of a verdict ALREADY DECIDED — never the
decision.  The live order path never consults it.  The
GS_JUDGMENT_BRAIN_* env vars configure the drafting
provider only; they gate no trade decision.

Hard risk invariants stay OUTSIDE this model (the ruling):
the friction gate, RiskGuards/RiskPool and the drawdown
halt keep their own authority on the order path; a judgment
verdict never steers, sizes, gates or vetoes an order.

Evidence honesty rules (mirroring the funnel record's own
doctrine):
- Correlated evidence counts ONCE per correlation group (the
  record's ``evidence_groups``): ten prints of one detector
  are one vote, not ten.
- Counter-bias and counter-thesis evidence is WEIGHED, never
  a veto (M5 counter-D1 = penalty/evidence, never a hard
  block).
- Absent inputs stay absent: no targets -> the journey room
  is the continuation payoff; no score -> no score edge.
  Nothing is invented to fill a gap.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .census_reads import (
    CENSUS_READ_NAMES,
)
from .census_reads import (
    census_reads as _census_reads,
)
from .funnel import (
    CATEGORY_DIRECTION,
    CATEGORY_INVALID_GEOMETRY,
    CATEGORY_QUALITY,
    CATEGORY_REGIME,
)

# The displacement organ's own thresholds (live/displacement.py):
# a leg of >= 1.5 ATR in <= 3 entry bars is displacement; >= 1.0
# ATR is weak displacement.  Imported, never re-picked here.
try:
    from ..live.displacement import (
        DISP_MAX_M15_BARS,
        DISP_MIN_ATR,
        DISP_WEAK_MIN_ATR,
    )
except Exception:  # noqa: BLE001 - organ unavailable in a bare import
    DISP_MIN_ATR = 1.5
    DISP_WEAK_MIN_ATR = 1.0
    DISP_MAX_M15_BARS = 3


# ------------------------------------------------------------ helpers
#: Confidence calibration (audit P1): ``confidence`` is the share
#: of measured reads behind the supported scenario — a report of
#: how many reads agreed, not a probability.  With no
#: out-of-sample calibration of the read-share against realized
#: outcomes, a full-agreement share must not read as certainty:
#: the reported confidence is capped at this named, conservative
#: value, and the record names the cap and the missing
#: calibration in ``confidence_basis``.  The cap cannot flip a
#: verdict — confidence decides nothing.
CONFIDENCE_UNCALIBRATED_CAP = 0.75

#: Expected-R cap (judgment4 audit): the geometric payoff is
#: recorded evidence, and a degenerate stop distance (or a
#: fabricated room) must not journal an astronomical or
#: non-finite R that poisons every mean it touches.  The
#: recorded value caps here and the basis names the cap.
EXPECTED_R_CAP = 20.0


def _f(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        if value is None:
            return default
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    # NaN/inf is absent, never a measurement: a NaN entry
    # passed trade-existence (``not nan`` is False) and took.
    return out if math.isfinite(out) else default


def _exact_f(value):
    """A real measured number: exact int/float, never bool,
    never a numeric string, finite — else absent.  For the
    fields that vote or denominate R (confluence score,
    room_r), coercion fabricates evidence."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _direction(value) -> int:
    """Exactly +1/-1 (integral float ok); 1.9, True, "1", NaN
    are no direction — int() truncation fabricated a side."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value in (1, -1):
        return value
    if isinstance(value, float) and value in (1.0, -1.0):
        return int(value)
    return 0


def _bias(value):
    d = _direction(value)
    return d if d else None


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _clean_reads(reads) -> list:
    """Well-formed (name, ±1, note) reads only, first per name:
    a malformed/bool-direction/duplicate read is no evidence,
    never a crash and never a second vote."""
    if not isinstance(reads, (list, tuple)):
        return []
    out, seen = [], set()
    for r in reads:
        if not isinstance(r, (list, tuple)) or len(r) != 3:
            continue
        name, d, note = r
        if not isinstance(name, str) or not name or name in seen:
            continue
        d = _direction(d)
        if not d:
            continue
        seen.add(name)
        out.append((name, d, note if isinstance(note, str)
                    else str(note)))
    return out


def _parse_regime_label(label) -> dict:
    """The bedrock label is ``direction/structure/volatility/
    phase/session`` (live/regime.py ``label()``).  Parse what is
    there; absent parts stay None — never guessed."""
    out = {"direction": None, "structure": None,
           "volatility": None, "phase": None, "session": None}
    if not label:
        return out
    parts = str(label).split("/")
    for key, part in zip(out, parts):
        out[key] = part or None
    return out


def _structure_class(regime: dict, inferred: dict) -> str:
    structure = regime.get("structure") \
        or (inferred or {}).get("regime") or ""
    structure = str(structure).lower()
    if structure in ("clean_trend", "breakout", "trend"):
        return "trend"
    if structure in ("range", "compression", "choppy",
                     "reversal"):
        return structure
    return "unknown"


def _bias_alignment(observed: dict, direction: int) -> tuple[int, bool]:
    """(alignment in [-2, +2], d1_opposed) from the recorded HTF
    biases.  Absent bias = no vote, never an assumed one."""
    align = 0
    d1_opposed = False
    for key, is_d1 in (("bias_d1", True), ("bias_h4", False)):
        bias = _bias(_dict(observed).get(key))
        if bias is not None:
            if bias == direction:
                align += 1
            else:
                align -= 1
                if is_d1:
                    d1_opposed = True
    return align, d1_opposed


#: The timeframes that define structure for a TF-agreement read.
#: A majority computed without any of these is a lower-TF
#: majority, not a structure read.
_STRUCTURE_TFS = ("D1", "H4", "H1")

#: Reads that are CONTEXT, not the trade's own evidence: the
#: cross-timeframe agreement and the D1+H4 bias.  For a reversal
#: candidate they are evidence, never votes against — the
#: reversal's premise IS disagreement with recent structure.
_CONTEXT_READ_NAMES = ("tf_agreement", "htf_bias",
                       *CENSUS_READ_NAMES)


def _tf_agreement_votes(tf_agreement, majority: int,
                        direction: int) -> bool:
    """Whether the TF agreement votes its majority: at least
    one structure timeframe (D1/H4/H1) must sit on the
    MAJORITY side.  ``agree`` lists the TFs agreeing with
    the candidate and ``conflict`` those against it, so the
    majority side is ``agree`` when the majority is the
    candidate's direction and ``conflict`` when it is not.
    A structure TF on the other side — in conflict with the
    majority — never funds the majority's vote, a TF listed
    on both sides is no measurement, and a majority computed
    from the lower TFs alone is not a structure read."""
    if not isinstance(tf_agreement, dict) \
            or not majority or not direction:
        return False

    def _side(key):
        vals = tf_agreement.get(key)
        if not isinstance(vals, (list, tuple, set)):
            return set()
        return {v for v in vals if isinstance(v, str)}

    agree, conflict = _side("agree"), _side("conflict")
    majority_side = agree if majority == direction else conflict
    other_side = conflict if majority == direction else agree
    return any(tf in majority_side and tf not in other_side
               for tf in _STRUCTURE_TFS)


def _confluence_votes(confluence, direction: int) -> int:
    """The confluence direction that may vote, or 0.  A vote
    needs its funding score >= 2, finite and exact-typed:
    the reader's ``score`` for a vote with the candidate,
    the snapshot's ``against`` count for a vote against it
    (its ``score`` counts pieces FOR the candidate, so an
    against vote is never funded by that number).  A
    direction with a thin, absent, or degenerate score is a
    note, not a vote."""
    conf_dir = _direction(_dict(confluence).get("direction"))
    if not conf_dir:
        return 0
    if direction and conf_dir == -direction:
        against = _dict(confluence).get("against")
        funding = (len([a for a in against
                        if isinstance(a, str) and a])
                   if isinstance(against, (list, tuple))
                   else 0)
        return conf_dir if funding >= 2 else 0
    score = _exact_f(_dict(confluence).get("score"))
    return conf_dir if score is not None and score >= 2 else 0


# ------------------------------------------------------------ the measurement
#: How many recent entry-clock candles ride the chart read.
#: A presentation window, not a decision input — the verdict
#: never counts these bars; they are the record's evidence
#: of the chart at decision time.
CHART_BARS = 12


def _chart_bars(frame) -> list[dict]:
    """The entry-clock frame's recent candles as plain data
    (most recent last): time, open, high, low, close.  The
    chart the record carries — the bars themselves, not just
    the computed numbers.  [] when there is no frame."""
    if frame is None:
        return []
    try:
        tail = frame.tail(CHART_BARS)
        out = []
        for pos, (idx, row) in enumerate(tail.iterrows()):
            # A timestamp index reads as ISO; anything else
            # (a RangeIndex, a plain int) reads as its position.
            stamp = (idx.isoformat() if hasattr(idx, "isoformat")
                     else pos)
            out.append({
                "t": stamp,
                "o": round(float(row["open"]), 2),
                "h": round(float(row["high"]), 2),
                "l": round(float(row["low"]), 2),
                "c": round(float(row["close"]), 2),
            })
        return out
    except Exception:  # noqa: BLE001 - a frame that cannot be
        # read as candles is no chart, never a crash: the
        # reaction reads are absent with it, and the chart
        # is absent with them.
        return []


@dataclass
class DecisionStructure:
    """The market's own measured evidence at decision time —
    the one object the verdict reads.  Every field is a
    measurement (from the bars, the zones, the Asymmetry
    score, the HTF biases) or None (absent, never invented).

    ``reads`` is the verdict's raw material: one entry per
    measured read — (name, direction, note) — where direction
    is +1 (favours LONG), -1 (favours SHORT) or 0 (no read).
    The verdict is the scenarios competing on them: the
    scenario with more reads behind it is the one the
    evidence supports.  It never re-weighs them.  A take
    needs at least 2 measured reads (a count floor on the
    reads, not a threshold on any one read).  The Asymmetry
    score and floor are recorded as evidence only, never a
    vote; a leg retraced exactly to the entry level is a
    pullback TO the level ("returned"), not a failure."""
    # Reaction reads from the entry-clock bars (when frames given).
    displacement: str = "absent"  # absent | none | weak | strong
    displacement_direction: int = 0
    displacement_atr: float | None = None
    acceptance: str = "absent"  # absent | forming | rejected | accepted
    acceptance_direction: int = 0
    acceptance_closes: int = 0
    follow_through: str = "absent"  # absent | held | failed | returned
    follow_through_direction: int = 0
    retracement_frac: float | None = None
    # Structure reads (from the funnel's measured evidence).
    phase: str = "unknown"  # trend | range | compression | choppy | reversal | unknown
    bias_d1: int | None = None
    bias_h4: int | None = None
    asymmetry_total: float | None = None
    asymmetry_floor: float | None = None
    asymmetry_flipped: bool = False
    room_r: float | None = None
    session: str | None = None
    adr_pct: float | None = None
    # The current MarketSituation contribution, when one was
    # read into the evidence: recorded in the market-state
    # picture, never a vote on the verdict.
    situation: dict | None = None
    # The D1+H4 anchor (gs-core v0.3 port — relations.rs): the one
    # cross-timeframe rule the data supports, as a NAMED reading on
    # the record — side / strength / the biases it read / the action
    # relative to the candidate / the reason in words.  NEVER a
    # vote: the htf_bias read already votes the D1+H4 agreement
    # once (see measure_decision_structure).  Always a dict once
    # measured (None only on a hand-built structure — see
    # verdict_from_structure, which derives it then).
    anchor: dict | None = None
    # The audit-P1 market-context snapshot (execution/
    # market_context.py), when the runner built one for this
    # judgment: the versioned snapshot digest + the usage record
    # (which relationships were used / ignored / irrelevant, with
    # the reason) + which source fed the verdict's aggregates and
    # biases.  The snapshot's aggregates join ``reads`` like the
    # reader's do (see measure_decision_structure); the usage
    # record is the evidence of what the context did.
    market_context: dict | None = None
    entry_level: float | None = None
    stop_level: float | None = None
    target_level: float | None = None
    # The Paul reader's per-TF chart reads (TF -> ChartRead
    # dict), TF agreement and confluence read, when the reader
    # was run for this candidate.  Recorded as evidence on the
    # structure; the two aggregate reads (tf_agreement,
    # confluence) join ``reads`` as measured reads when they
    # vote (see measure_decision_structure) — the per-TF reads
    # themselves ride here for the journal, not as votes.
    chart_reads: dict = field(default_factory=dict)
    tf_agreement: dict = field(default_factory=dict)
    confluence: dict = field(default_factory=dict)
    # The recent entry-clock candles (the chart the record
    # carries) and the clock they belong to.  [] / None when
    # there was no frame — the reaction reads are absent
    # then, and the chart is absent with them, never invented.
    bars: list = field(default_factory=list)
    chart_tf: str | None = None
    # The census contribution (execution/census_reads.py): which
    # census families voted as reads and which stayed recorded-only
    # and why.  None when the evidence carried no census at all.
    census: dict | None = None
    reads: list = field(default_factory=list)

    def reads_for(self, direction: int) -> list:
        return [r for r in _clean_reads(self.reads)
                if r[1] == direction]

    def reads_against(self, direction: int) -> list:
        return [r for r in _clean_reads(self.reads)
                if r[1] == -direction]

    def to_dict(self) -> dict:
        """The chart read, plain data — the record's
        evidence, verbatim (the same evidence the verdict
        reads)."""
        out = {
            "displacement": self.displacement,
            "displacement_direction": self.displacement_direction,
            "displacement_atr": self.displacement_atr,
            "acceptance": self.acceptance,
            "acceptance_direction": self.acceptance_direction,
            "acceptance_closes": self.acceptance_closes,
            "follow_through": self.follow_through,
            "follow_through_direction": self.follow_through_direction,
            "retracement_frac": self.retracement_frac,
            "phase": self.phase,
            "bias_d1": self.bias_d1,
            "bias_h4": self.bias_h4,
            "asymmetry_total": self.asymmetry_total,
            "asymmetry_floor": self.asymmetry_floor,
            "asymmetry_flipped": self.asymmetry_flipped,
            "room_r": _exact_f(self.room_r),
            "session": self.session,
            "adr_pct": self.adr_pct,
            "entry_level": self.entry_level,
            "stop_level": self.stop_level,
            "target_level": self.target_level,
            "chart": {"tf": self.chart_tf, "bars": self.bars},
            "reads": [{"name": r[0], "direction": r[1],
                       "note": r[2]}
                      for r in _clean_reads(self.reads)],
            "chart_reads": {
                tf: (read.to_dict() if hasattr(read, "to_dict")
                     else read)
                for tf, read in _dict(self.chart_reads).items()},
            "tf_agreement": _dict(self.tf_agreement),
            "confluence": _dict(self.confluence),
            "anchor": self.anchor,
        }
        if self.situation:
            # The situation rides along, never a vote.
            out["situation"] = self.situation
        if self.market_context:
            # The market-context snapshot + usage record (audit
            # P1): the context the judgment actually read.
            out["market_context"] = self.market_context
        if self.census:
            # The census contribution (P1): which census families
            # voted as reads and which stayed recorded-only and why.
            out["census"] = self.census
        return out


# The reaction measure lives in live/displacement.py (the one
# definition in the repo) — the verdict and the per-TF chart
# read both call it, so a level is answered the same way on
# every clock.  Moved verbatim (Paul reader, slice 2).
from ..live.displacement import measure_reaction as _measure_reaction


def measure_decision_structure(*, candidate: dict,
                               evidence: dict | None,
                               context: dict | None,
                               frames: dict | None = None,
                               entry_tf: str | None = None,
                               decision: dict | None = None,
                               reader: dict | None = None
                               ) -> DecisionStructure:
    """Measure the market's own evidence at decision time.
    ``frames`` (TF -> bar frame) is the live path's bars;
    without them the reaction reads are absent and the
    verdict reads the funnel's measured structure only —
    never invented.  ``entry_tf`` is the playbook's own
    entry clock; the reaction is read on that frame.
    ``decision`` is the gate stack's floor result — its
    Asymmetry floor/total ride the measurement as evidence
    (the floor the funnel itself set), never as a verdict
    input.  ``reader`` is the Paul reader's measurement for
    this candidate — {"chart_reads": {TF: ChartRead},
    "tf_agreement": {...}, "confluence": {...}} — when the
    reader ran.  Its two aggregate reads join ``reads`` as
    measured reads when they vote (a strict TF majority, a
    confluence score >= 2): the take rule stays "at least 2
    measured reads + the reaction answering" — the reader's
    aggregates are measured reads like displacement or
    acceptance, not a redefinition of the rule and not a
    veto.  The per-TF reads ride the structure for the
    journal; the verdict's reaction stays the entry-TF one.
    """
    candidate = _dict(candidate)
    evidence = _dict(evidence)
    context = _dict(context)
    observed = _dict(evidence.get("observed"))
    inferred = _dict(evidence.get("inferred"))
    direction = _direction(candidate.get("direction"))
    entry = _f(candidate.get("entry"))
    stop = _f(candidate.get("stop"))

    regime = _parse_regime_label(context.get("regime"))
    phase = _structure_class(regime, inferred)
    situation = evidence.get("situation") or {}
    if not isinstance(situation, dict):
        situation = {}
    sit_phase = _dict(situation.get("intended")).get(
        "structure_phase")
    if phase == "unknown" and isinstance(sit_phase, str) \
            and sit_phase:
        phase = _structure_class({"structure": sit_phase}, {})

    # The candidate's own geometry is primary — including a
    # zero distance, which IS the invalid-geometry fact.
    if entry is not None and stop is not None:
        stop_dist = abs(entry - stop)
    else:
        stop_dist = _f(observed.get("stop_dist"))
    targets = candidate.get("targets")
    if not isinstance(targets, (list, tuple)):
        targets = []
    target_level = None
    for raw in targets:
        t = _f(raw)
        # First target AHEAD of entry: a behind-entry level is
        # not the payoff, and must not mask a real target.
        if t is not None and t > 0 and stop_dist and entry \
                and direction and (t - entry) * direction > 0:
            target_level = t
            break
    # No target ahead: target_level stays absent.  room_r is
    # an R multiple, never a price level — reading it as one
    # journaled |2.0 - 3900| / stop as a short's expected_r.

    score_total = _f(inferred.get("score_total"))
    if score_total is None:
        score_total = _f(candidate.get("asymmetry_score"))
    floor = _f(inferred.get("floor"))
    if floor is None:
        # The funnel's floor lives on the gate stack's floor
        # result — the floor the funnel itself set.
        floor_result = _dict(_dict(decision).get("floor_result"))
        floor = _f(floor_result.get("floor"))
        if score_total is None:
            score_total = _f(floor_result.get("total"))
    # The market-context snapshot (audit P1): the versioned,
    # timestamp-aligned context the runner built from the
    # situation keeper, riding evidence["market_context"].  None
    # when the runner built none — the judgment then reads
    # exactly as before.
    market_context = evidence.get("market_context")
    if not isinstance(market_context, dict):
        market_context = None
    # HTF bias: the snapshot's D1/H4 states first when measured
    # (the audit's repair — the funnel's observed biases are
    # absent for the native routes, so they read null even when
    # the situation knows the bias); observed when the snapshot
    # has none; absent when neither has one.  Absent stays
    # absent, never an assumed bias.
    bias_d1 = _bias(observed.get("bias_d1"))
    bias_h4 = _bias(observed.get("bias_h4"))
    bias_d1_source = "observed" if bias_d1 is not None else "absent"
    bias_h4_source = "observed" if bias_h4 is not None else "absent"
    if market_context is not None:
        mc_d1 = _bias(market_context.get("bias_d1"))
        if mc_d1 is not None:
            bias_d1 = mc_d1
            bias_d1_source = "snapshot"
        mc_h4 = _bias(market_context.get("bias_h4"))
        if mc_h4 is not None:
            bias_h4 = mc_h4
            bias_h4_source = "snapshot"

    # The D1+H4 anchor (gs-core v0.3 port): the one cross-timeframe
    # rule the data supports, computed from the RESOLVED biases
    # (snapshot first, observed when the snapshot has none) and the
    # snapshot's per-TF regime confidences.  A NAMED reading on the
    # record, never a vote — the htf_bias read below already votes
    # the D1+H4 agreement once (correlated evidence counts once).
    from .market_context import compute_anchor

    def _regime_conf(tf: str):
        per_tf = _dict(_dict(market_context).get("per_tf"))
        digest = _dict(per_tf.get(tf))
        return _f(digest.get("regime_confidence"))

    anchor = compute_anchor(
        bias_d1=bias_d1, bias_h4=bias_h4,
        regime_conf_d1=_regime_conf("D1"),
        regime_conf_h4=_regime_conf("H4"),
        direction=direction,
        anchor_independent=(
            _dict(market_context).get("anchor_independent")
            is True))

    structure = DecisionStructure(
        phase=phase, bias_d1=bias_d1, bias_h4=bias_h4,
        anchor=anchor,
        asymmetry_total=score_total, asymmetry_floor=floor,
        asymmetry_flipped=inferred.get("score_flipped") is True,
        room_r=_exact_f(inferred.get("room_r")),
        session=observed.get("session_bucket")
        or context.get("session"),
        adr_pct=_f(context.get("adr_pct")),
        situation=(situation if situation else None),
        entry_level=entry, stop_level=stop,
        target_level=target_level)

    # Reaction reads from the entry-clock bars (live path).
    # The entry clock is the playbook's own clock (entry_tf,
    # else the candidate's intended_tf).  When that frame is
    # not in hand there is NO measurement: the reaction reads
    # stay absent and the chart stays empty.  The clock is
    # never substituted with H1 (survey finding 2.1) — a
    # missing frame is a missing measurement, not a
    # measurement on another clock — and a candidate with no
    # timeframe at all has no entry clock to measure on, so
    # the old `or "H1"` default is gone with the fallback.
    entry_frame = None
    chart_tf = None
    if isinstance(frames, dict):
        tf = entry_tf or candidate.get("intended_tf")
        if isinstance(tf, str) and tf:
            entry_frame = frames.get(tf)
            if entry_frame is not None:
                chart_tf = tf
    # The chart the record carries: the recent entry-clock
    # candles around the level, most recent last — the bars
    # themselves, not just the computed numbers.  No frame =
    # no chart, never invented.
    structure.chart_tf = chart_tf
    structure.bars = _chart_bars(entry_frame)
    if entry is not None and stop is not None and stop_dist:
        reaction = _measure_reaction(
            entry_frame, entry=entry, stop=stop,
            direction=direction)
        structure.displacement = reaction["displacement"]
        structure.displacement_direction = reaction[
            "displacement_direction"]
        structure.displacement_atr = reaction["displacement_atr"]
        structure.acceptance = reaction["acceptance"]
        structure.acceptance_direction = reaction[
            "acceptance_direction"]
        structure.acceptance_closes = reaction[
            "acceptance_closes"]
        structure.follow_through = reaction["follow_through"]
        structure.follow_through_direction = reaction[
            "follow_through_direction"]
        structure.retracement_frac = reaction["retracement_frac"]
    else:
        structure.displacement = "absent"
        structure.acceptance = "absent"
        structure.follow_through = "absent"

    # The reads: one entry per measured read.  A read votes
    # only when it was measured; absent reads cast nothing.
    reads = []
    if structure.displacement in ("weak", "strong"):
        reads.append(("displacement",
                      structure.displacement_direction,
                      f"{structure.displacement} "
                      f"{structure.displacement_atr} ATR"))
    if structure.acceptance == "accepted":
        reads.append(("acceptance",
                      structure.acceptance_direction,
                      f"{structure.acceptance_closes}/2 closes "
                      "beyond the level"))
    elif structure.acceptance == "forming":
        # One close beyond: acceptance forming — a
        # confirming read for the displacement's
        # direction, never a vote against it.
        reads.append(("acceptance",
                      structure.acceptance_direction,
                      (f"{structure.acceptance_closes}/2 closes "
                       "beyond the level (acceptance forming)")))
    elif structure.acceptance == "rejected":
        # A rejection votes against the displacement's
        # direction: the level held, the move failed.
        if structure.displacement_direction:
            reads.append(("acceptance",
                          -structure.displacement_direction,
                          "closes rejected back inside the level"))
    if structure.follow_through == "held":
        reads.append(("follow_through",
                      structure.follow_through_direction,
                      "leg held (retraced "
                      f"{structure.retracement_frac})"))
    elif structure.follow_through == "failed":
        if structure.follow_through_direction:
            reads.append(("follow_through",
                          -structure.follow_through_direction,
                          "leg retraced "
                          f"{structure.retracement_frac}"))
    # "returned" casts no vote (see _measure_reaction): the
    # leg retraced exactly to the entry level, so there is no
    # follow-through read either way.
    # HTF bias: one read for the pair (D1 + H4 together —
    # correlated evidence counts once).
    if bias_d1 is not None or bias_h4 is not None:
        votes = [b for b in (bias_d1, bias_h4)
                 if b is not None]
        if votes and all(v == 1 for v in votes):
            reads.append(("htf_bias", 1, "D1+H4 with"))
        elif votes and all(v == -1 for v in votes):
            reads.append(("htf_bias", -1, "D1+H4 against"))
        # Split bias = no read (the timeframes disagree).
    # Asymmetry: the score and its floor stay on the record
    # as evidence (asymmetry_total / asymmetry_floor, and the
    # floor_result riding the verdict) — they are NEVER a
    # vote.  No score threshold is invented here: any
    # threshold picked would be an uncalibrated gate in
    # disguise, and the score-over-floor read is dropped.
    # The Paul reader's aggregates, when the reader ran for
    # this candidate: two measured reads, joining the count
    # floor exactly like displacement or acceptance.  A strict
    # TF majority votes its direction; a confluence score >= 2
    # votes its direction.  No majority / no confluence vote
    # is absent, never a vote against.  The per-TF chart reads
    # ride the structure for the journal (chart_reads /
    # tf_agreement / confluence) — they are not separate
    # votes, and the verdict's reaction stays the entry-TF
    # one measured above.
    # The TF agreement / confluence aggregates: the reader's when
    # the reader ran for this candidate (its chart-based
    # measurement at the level), else the snapshot's when a
    # snapshot exists (the audit's repair — the native routes
    # never get a reader, so their agreement/confluence were
    # always empty), else absent.  Exactly ONE source feeds the
    # verdict per aggregate — the snapshot never double-counts
    # the reader's measurement, and the reader never masks the
    # snapshot's.  The source is recorded on the market-context
    # block, so the record says which one the verdict read.
    reader = _dict(reader)
    reader_tf = _dict(reader.get("tf_agreement"))
    reader_cf = _dict(reader.get("confluence"))
    if reader_tf:
        tf_agreement = reader_tf
        tf_agreement_source = "reader"
    elif market_context is not None:
        tf_agreement = _dict(market_context.get("tf_agreement"))
        tf_agreement_source = "snapshot"
    else:
        tf_agreement = {}
        tf_agreement_source = "absent"
    if reader_cf:
        confluence = reader_cf
        confluence_source = "reader"
    elif market_context is not None:
        confluence = _dict(market_context.get("confluence"))
        confluence_source = "snapshot"
    else:
        confluence = {}
        confluence_source = "absent"
    chart_reads = _dict(reader.get("chart_reads"))
    structure.chart_reads = {
        tf: (read.to_dict() if hasattr(read, "to_dict") else read)
        for tf, read in chart_reads.items()}
    structure.tf_agreement = dict(tf_agreement)
    structure.confluence = dict(confluence)
    majority = _direction(tf_agreement.get("majority"))
    if majority and _tf_agreement_votes(
            tf_agreement, majority, direction):
        reads.append(("tf_agreement", majority,
                      str(tf_agreement.get("note") or
                          "TF majority agrees")))
    # A majority with the HTFs all absent does not vote (see
    # _tf_agreement_votes): the agreement still rides the
    # structure for the journal, but no read joins `reads` —
    # the verdict cannot claim a structure direction from
    # lower TFs alone.
    conf_dir = _confluence_votes(confluence, direction)
    if conf_dir:
        reads.append(("confluence", conf_dir,
                      str(confluence.get("note") or
                          "confluence votes")))
    # Census evidence: the wired census snapshot netted by
    # measurement (execution/census_reads.py).  No family
    # currently earns a read (premium/discount + named-candle
    # taxonomy demoted 2026-12-12 — failed confirmation on the
    # full inversion population), so the contribution block
    # rides the structure as recorded-only with the measured
    # reasons and `reads` is unchanged.  If a family re-earns
    # a read on fresh data, its reads join `reads` here like
    # the reader's aggregates do — evidence, never a veto.
    census_reads, census_block = _census_reads(
        evidence.get("census"), direction)
    reads.extend(census_reads)
    structure.census = census_block
    structure.reads = reads
    # The market-context record (audit P1): the snapshot digest
    # + which relationships were used / ignored / irrelevant for
    # THIS judgment, with the reason, + which source fed each
    # aggregate and bias.  Computed here — the measurement
    # decides the aggregate source, so it classifies what fed
    # the verdict.  A relationship is "used" only when the
    # snapshot fed at least one aggregate (the reader-fed case
    # records them all ignored, with the reason); the record
    # never claims a relationship fed a verdict it did not.
    if market_context is not None:
        from .market_context import classify_context_use
        aggregates_source = ("snapshot"
                             if tf_agreement_source == "snapshot"
                             or confluence_source == "snapshot"
                             else "reader")
        structure.market_context = {
            **market_context,
            "use": classify_context_use(
                market_context,
                role_map=market_context.get("role_map"),
                direction=direction,
                aggregates_source=aggregates_source),
            "tf_agreement_source": tf_agreement_source,
            "confluence_source": confluence_source,
            "bias_d1_source": bias_d1_source,
            "bias_h4_source": bias_h4_source,
        }
    return structure


# ------------------------------------------------------------ the verdict
def verdict_from_structure(structure: DecisionStructure,
                           candidate: dict) -> dict:
    """The verdict, from his definition (owner, 2026-10-23):
    market-state estimation → competing scenarios → evidence
    evaluation → decision/abstention.  No AI judges a trade;
    the code is the judgment, always.

    1. Market-state estimation is already done — the
       structure's reads are the evidence.
    2. Competing scenarios: LONG and SHORT.  The evidence
       supports the scenario with more reads behind it.  A
       tie is a conflict; no reads is no evidence.  The
       support comparison IS the competition — not a ratio
       bar.  A take needs at least 2 measured reads (a count
       floor, not a threshold on any one read).  The 26
       Nov case is the proof it must be support, not
       unanimity: the evidence supported LONG 3-to-2 and the
       verdict followed LONG.  Two guards on the comparison:
       a TF-agreement majority with the HTFs (D1/H4/H1) all
       absent does not vote at all (it is not a structure
       read); and for a reversal candidate (``reversal`` on
       the candidate) context reads against it (tf_agreement
       / htf_bias) are evidence, never votes — the reversal's
       premise IS disagreement with recent structure, so
       they cannot veto it, while reaction and confluence
       reads still count for and against.
    3. Evidence evaluation: the decision follows the
       supported scenario — but only when the candle sequence
       has answered at the level (a reaction read for the
       candidate): a level is a question, the candle sequence
       is the answer.  Confirmations are evidence, never
       vetoes.  The payoff is the structure's own geometry,
       recorded, never a verdict condition — "no target" is
       not a trade-existence fact, so it cannot abstain a
       trade.
    4. Decision/abstention: take when the supported scenario
       is the candidate's and the reaction has answered;
       abstain when the evidence supports neither, conflicts,
       fights the candidate, or the reaction has not
       answered.  Hard stops ONLY for trade-existence facts
       (no valid stop geometry here — the other hard stops
       live in the runner's safeguard stack, outside this
       module).

    ``confidence`` is the share of measured reads behind the
    supported scenario — a report for the audit's
    calibration, never a verdict input.  It decides nothing.
    """
    candidate = _dict(candidate)
    direction = _direction(candidate.get("direction"))
    # A reversal candidate (PlaybookSpec.reversal, carried on the
    # candidate by the runner): the trade is entered BECAUSE price
    # turned at the zone/level, so disagreement with recent
    # structure is the premise, not evidence against it.
    reversal = candidate.get("reversal") is True
    entry = _f(candidate.get("entry"))
    stop = _f(candidate.get("stop"))
    if entry is not None and stop is not None:
        stop_dist = abs(entry - stop)
    else:
        stop_dist = None

    market_state = {
        "structure": structure.phase,
        "bias_d1": structure.bias_d1,
        "bias_h4": structure.bias_h4,
        "displacement": structure.displacement,
        "displacement_direction":
            structure.displacement_direction,
        "displacement_atr": structure.displacement_atr,
        "acceptance": structure.acceptance,
        "follow_through": structure.follow_through,
        "retracement_frac": structure.retracement_frac,
        "session": structure.session,
        "adr_pct": structure.adr_pct,
        "asymmetry_total": structure.asymmetry_total,
        "asymmetry_floor": structure.asymmetry_floor,
        "asymmetry_flipped": structure.asymmetry_flipped,
        "room_r": _exact_f(structure.room_r),
    }
    if structure.situation:
        # Recorded in the picture, never a vote: the situation
        # rides the record exactly as the evidence carried it.
        market_state["situation"] = structure.situation
    if structure.market_context:
        # The market-context summary (audit P1): the compact
        # top-level read of the context the judgment used — the
        # full block (per-TF states, relationships, usage
        # reasons) rides the structure.  A reader of the
        # verdict's top level sees which relationships were
        # used / ignored / irrelevant without digging.
        mc = structure.market_context
        market_state["market_context"] = {
            "version": mc.get("version"),
            "situation_id": mc.get("situation_id"),
            "as_of": mc.get("as_of"),
            "tf_agreement_source": mc.get("tf_agreement_source"),
            "confluence_source": mc.get("confluence_source"),
            "bias_d1_source": mc.get("bias_d1_source"),
            "bias_h4_source": mc.get("bias_h4_source"),
            **{status: [f"{u.get('htf')}->{u.get('ltf')}"
                         for u in (mc.get("use")
                                   if isinstance(mc.get("use"),
                                                 list) else [])
                         if isinstance(u, dict)
                         and u.get("status") == status]
               for status in ("used", "ignored", "irrelevant")},
        }
    # The D1+H4 anchor (gs-core v0.3 port): always on the
    # market-state picture.  A hand-built structure (tests) carries
    # no anchor — derive it here from the structure's own biases +
    # the snapshot it carries, so the block is always present and
    # always the same reading the structure records.
    anchor = structure.anchor
    if anchor is None:
        from .market_context import compute_anchor as _compute_anchor
        mc = _dict(structure.market_context)
        per_tf = _dict(mc.get("per_tf"))

        def _conf(tf: str):
            return _f(_dict(per_tf.get(tf)).get(
                "regime_confidence"))

        anchor = _compute_anchor(
            bias_d1=structure.bias_d1, bias_h4=structure.bias_h4,
            regime_conf_d1=_conf("D1"), regime_conf_h4=_conf("H4"),
            direction=direction,
            anchor_independent=mc.get(
                "anchor_independent") is True)
    market_state["anchor"] = anchor

    # 1. Trade-existence: no direction, no entry, no stop,
    # or a zero stop distance — there is no trade to judge.
    if direction not in (1, -1) or entry is None \
            or stop is None or entry <= 0 or stop <= 0 \
            or not stop_dist or not math.isfinite(stop_dist) \
            or (entry - stop) * direction <= 0:
        return {
            "mode": "live", "rung": "code",
            "decision": "abstain", "direction": 0,
            "expected_r": None, "confidence": 0.0,
            "confidence_basis": "invalid geometry — no trade to "
                                "judge (confidence 0.0, not a "
                                "calibrated probability)",
            "expected_r_basis": "absent — no target or room "
                                "measured; not a calibrated "
                                "expectation",
            "market_state": market_state,
            "structure": structure.to_dict(),
            "reason": "invalid geometry: direction/entry/stop "
                      "missing or stop distance is zero — there "
                      "is no trade to judge",
            "reason_category": CATEGORY_INVALID_GEOMETRY,
        }

    # 2. The scenarios compete on the evidence: each
    # scenario's support is the reads favouring it.  For a
    # reversal candidate the voting reads exclude context
    # reads against the candidate (tf_agreement / htf_bias):
    # they stay on the record as evidence — the reason still
    # shows them — but they do not decide the verdict, because
    # the reversal's premise IS disagreement with recent
    # structure.  Context reads FOR the candidate still count.
    # `present` stays the count of ALL measured reads (the
    # count floor and the confidence share read the whole
    # evidence base, not just the voting reads).
    def _voting(read):
        name, d, _note = read
        return not (reversal and name in _CONTEXT_READ_NAMES
                    and d == -direction)

    # Correlated evidence counts once: a duplicated read name
    # is one vote, and a zero-direction read is no evidence —
    # neither inflates support nor the count floor.
    counted_reads = _clean_reads(structure.reads)
    voting_reads = [r for r in counted_reads if _voting(r)]
    long_support = len([r for r in voting_reads if r[1] == 1])
    short_support = len([r for r in voting_reads if r[1] == -1])
    present = len(counted_reads)
    if long_support > short_support:
        supported = 1
    elif short_support > long_support:
        supported = -1
    else:
        supported = 0
    # Whether the TF agreement had a majority that did NOT
    # vote because the HTFs are all absent (see
    # _tf_agreement_votes): the verdict names the missing
    # structure read instead of claiming a direction from it.
    _tf_ag = _dict(structure.tf_agreement)
    _tf_majority = _direction(_tf_ag.get("majority"))
    _tf_no_vote_htf = (
        bool(_tf_majority)
        and not _tf_agreement_votes(
            _tf_ag, _tf_majority, direction))
    _tf_htf_note = (
        " — TF agreement did not vote: D1/H4/H1 all absent "
        "(no measured bias), so there is no structure read"
        if _tf_no_vote_htf else "")
    # Tie-break (lane 28): the reads split evenly, but the split
    # is reaction-for vs context-against — the candle sequence
    # answered for the candidate and only the HTF bias dissents.
    # A context read is evidence, never a hard block (owner
    # ruling 2026-10-23: counter-bias is penalty/evidence,
    # never a hard block), so the reaction breaks the tie and
    # the verdict follows it.  A tie between reaction reads, or
    # a tie where the reaction answers against the candidate,
    # stays a conflict — the tie rule itself is untouched.
    # Journal footprint (30d replay, governing): 38 ties are
    # exactly this shape, all (follow_through, htf_bias) 1-1.
    tie_broken_by_reaction = False
    if supported == 0 and present > 0:
        for_reads = [r for r in voting_reads
                     if r[1] == direction]
        against_reads = [r for r in voting_reads
                         if r[1] == -direction]
        reaction_for = [r for r in for_reads if r[0] in (
            "displacement", "acceptance", "follow_through")]
        if (reaction_for and against_reads and all(
                r[0] == "htf_bias" for r in against_reads)):
            supported = direction
            tie_broken_by_reaction = True
    # The report, never an input: the share of measured
    # reads behind the supported scenario — CAPPED at the
    # uncalibrated cap (audit P1: a full-agreement share is not
    # certainty).  The basis names the share, the cap, and the
    # missing calibration.  The cap cannot flip a verdict.
    agreeing = long_support if supported == 1 \
        else short_support if supported == -1 else 0
    if present:
        confidence = round(
            min(agreeing / present, CONFIDENCE_UNCALIBRATED_CAP), 4)
        confidence_basis = (
            f"read-share {agreeing}/{present}, capped at "
            f"{CONFIDENCE_UNCALIBRATED_CAP} — uncalibrated: no "
            "out-of-sample calibration of the read-share against "
            "realized outcomes exists yet")
    else:
        confidence = 0.0
        confidence_basis = "no measured reads — confidence 0.0"

    # The payoff is the structure's own geometry: first
    # target over the structural stop.  No target -> the
    # journey room; neither -> absent, never invented.
    # Recorded as evidence only — it never gates the verdict.
    # Its basis names it geometric, not a calibrated
    # expectation of realized R (audit P1).
    expected_r = None
    expected_r_basis = ("absent — no target or room measured; "
                        "not a calibrated expectation")
    _target = _f(structure.target_level)
    _room = _exact_f(structure.room_r)
    _raw_r = None
    if _target is not None and _target > 0 and stop_dist \
            and (_target - entry) * direction > 0:
        _raw_r = abs(_target - entry) / stop_dist
        expected_r_basis = ("geometric — first structural target "
                            "over stop; not a calibrated "
                            "expectation of realized R (no "
                            "out-of-sample realized-R calibration "
                            "exists yet)")
    elif _room is not None and _room > 0:
        _raw_r = _room
        expected_r_basis = ("geometric — journey room; not a "
                            "calibrated expectation of realized R "
                            "(no out-of-sample realized-R "
                            "calibration exists yet)")
    if _raw_r is not None:
        # Finite and capped: an overflowing or degenerate
        # geometry records the cap, named — never inf/NaN
        # into the journal's R statistics.
        if not math.isfinite(_raw_r) \
                or _raw_r > EXPECTED_R_CAP:
            expected_r = EXPECTED_R_CAP
            expected_r_basis += (
                f"; capped at {EXPECTED_R_CAP:.0f}R")
        else:
            expected_r = round(_raw_r, 4)

    reaction_for = [r for r in counted_reads
                    if r[0] in ("displacement", "acceptance",
                                "follow_through")
                    and r[1] == direction]
    side = "LONG" if direction == 1 else "SHORT"
    supported_side = ("LONG" if supported == 1 else
                      "SHORT" if supported == -1 else "none")
    reads_text = "; ".join(
        f"{name} {('LONG' if d == 1 else 'SHORT' if d == -1 else '—')} "
        f"({note})" for name, d, note in counted_reads) \
        or "no reads measured"

    def _block(decision, category, reason):
        # An abstain against the anchor names it — the same
        # shape as the P1 conflict clause: the anchor is
        # evidence, and the reason says which evidence
        # the abstain stands on.
        if (decision == "abstain" and anchor
                and anchor.get("action") == "against"):
            reason += (f" — D1+H4 anchor {anchor['side']:+d} "
                       f"against the candidate")
        return {
            "mode": "live", "rung": "code",
            "decision": decision, "direction": supported,
            "expected_r": expected_r,
            "confidence": confidence,
            "confidence_basis": confidence_basis,
            "expected_r_basis": expected_r_basis,
            "market_state": market_state,
            "structure": structure.to_dict(),
            "reason": reason,
            "reason_category": category,
        }

    # The evidence supports neither side — there is no
    # scenario to follow.  When the TF agreement had a
    # majority that did not vote (HTFs all absent), the reason
    # names the missing structure read instead of claiming a
    # direction from it.
    if supported == 0 and present == 0:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"no measured direction ({reads_text}) — no reads "
            f"measured; the evidence supports neither side and "
            f"there is no trade to take{_tf_htf_note}")
    # A reversal with no voting evidence: the only measured
    # reads are context disagreement, and the reaction at the
    # level has not answered.  The reversal's confirmation is
    # its rejection at the zone — without it there is nothing
    # to take on, and the context disagreement alone never
    # vetoes a reversal.
    if reversal and supported == 0 and not voting_reads:
        return _block(
            "abstain", CATEGORY_QUALITY,
            f"no voting evidence for a reversal ({reads_text}) "
            f"— the only measured reads are context "
            f"disagreement and the reaction at the level has "
            f"not answered; a reversal needs its rejection at "
            f"the zone to confirm it{_tf_htf_note}")
    # The evidence supports both sides equally — the
    # scenarios conflict, and a conflict is a wait.
    if supported == 0:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"no measured direction ({reads_text}) — the reads "
            f"split evenly; the evidence conflicts and supports "
            f"both scenarios")
    # The supported scenario is the other side — the
    # candidate fights the market.
    if supported != direction:
        return _block(
            "abstain", CATEGORY_DIRECTION,
            f"structure reads {supported_side} "
            f"({reads_text}) — the candidate is {side} "
            f"and fights the measured direction")
    # The reaction has not answered at the level — the
    # candle sequence has not shown the move.  Context
    # alone (bias, score) never takes a trade.
    if not reaction_for:
        return _block(
            "abstain", CATEGORY_QUALITY,
            f"structure reads {side} but no reaction "
            f"read confirms it ({reads_text}) — "
            f"displacement / acceptance / follow-"
            f"through have not shown the move")
    # Minimum evidence: a take needs at least 2 measured
    # reads.  A single read — however strong — is too thin
    # to take a trade on.  This sits after the
    # fights-direction and no-reaction abstains, so those
    # keep their own reasons.
    if present < 2:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"too little evidence: {present} read measured "
            f"({reads_text}) — a take needs at least 2 "
            f"measured reads")
    # The supported scenario is the candidate's and the
    # reaction has answered: take.
    payoff_text = (f"payoff {expected_r}R to the first "
                   f"structural target") if expected_r is not None \
        else ("no first target measured — the trade rides "
              "its stop and the room")
    tie_note = (" — tie broken by the reaction read "
                "(HTF bias dissents as evidence, never a block)") \
        if tie_broken_by_reaction else ""
    return _block(
        "take", CATEGORY_QUALITY,
        f"structure reads {side}: {reads_text} — the "
        f"candidate agrees with the supported scenario on "
        f"{len(reaction_for)} reaction read(s); "
        f"{payoff_text}{tie_note}")


def evaluate_judgment(*, candidate: dict, decision: dict | None,
                      evidence: dict | None, context: dict | None,
                      frames: dict | None = None,
                      entry_tf: str | None = None,
                      reader: dict | None = None) -> dict:
    """One judgment for one evaluated candidate — the code
    verdict, the judgment, always.  Pure: same measured
    structure in, same verdict out.  The returned block is
    journaled on the ``judgment`` record, with the runner
    overstamping ``mode`` with the effective authority mode
    (see the module docstring).  ``decision`` (the gate
    stack's floor result) rides the record as evidence; it
    does not weigh the verdict — the verdict is the
    scenarios competing on the structure's reads.  ``frames``
    is the live path's bars; without them the reaction reads
    are absent and the verdict reads the funnel's measured
    structure only.  ``reader`` is the Paul reader's
    measurement for this candidate — it rides the
    measurement, exactly as the strict-mode reference
    builds it; dropping it would silently read the
    snapshot's aggregates instead.  None means the reader
    did not run: the measurement then reads the snapshot's
    aggregates when one exists, else absent — the designed
    degradation (native routes never get a reader; the
    reader can be off), and the verdict records which source
    fed each aggregate (``tf_agreement_source`` /
    ``confluence_source`` on the market-context block), so
    a reader-less verdict never claims a reader read it."""
    structure = measure_decision_structure(
        candidate=candidate, evidence=evidence,
        context=context, frames=frames, entry_tf=entry_tf,
        decision=decision, reader=reader)
    verdict = verdict_from_structure(structure, candidate)
    # The gate stack's floor result rides the record as
    # evidence (the Asymmetry score it measured, the floor
    # it set) — never a verdict input.
    floor_result = _dict(_dict(decision).get("floor_result"))
    if floor_result:
        verdict["floor_result"] = {
            "floor": _f(floor_result.get("floor")),
            "total": _f(floor_result.get("total"))}
    return verdict
