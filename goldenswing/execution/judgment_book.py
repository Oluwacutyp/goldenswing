"""Judgment over the scenario book (MarketSituation Pass 3 —
SPEC §5.1/§5.2 as scoped by the pass brief, plus AMENDMENTS-1
§A6 coverage gaps).

Pass 2 built the book: many coexisting scenarios, competing
pairs MARKED, never resolved.  This module is the reader the
spec always intended for it — a book-level cycle that runs
once per H1 close, beside the governing paths, and journals
what Judgment WOULD do with the whole book:

- every COMPETING pair is resolved on the record: the higher
  S1 expected_r wins the pair (a tie inside the stated epsilon
  abstains both), the winner must still clear the same stated
  bars S1 uses (``min_expected_r`` / ``min_confidence`` — the
  runner's judgment config, unchanged), the loser is capped
  at MONITOR with the reason ``competing_pair_lost``, and a
  pair neither side of which clears the bars ABSTAINS with
  the closest scenario named (§5.2 rules 2 + 4);
- every TRIGGERED scenario standing alone (in no competing
  pair) is judged on its own S1 verdict: TAKE when S1 took
  it, ABSTAIN otherwise, with S1's own reason carried
  verbatim — the assessor's vocabulary, not a paraphrase;
- the book's evidence-group discipline (§5.2 rule 3) is
  cited, never double-counted: when both sides of a pair are
  funded by the same correlation group, the record says so —
  one vote, not two.

And the coverage instrument (AMENDMENTS-1 §A6): situation
states and relationship configurations that persist across
the stated window (``COVERAGE_WINDOW_CYCLES`` consecutive
book cycles) with NO live scenario proposing into them
journal a ``coverage_gap`` record naming the configuration
concretely.  The cycle names the strongest uncovered
configuration for the book summary — the "nineteenth
opportunity" made visible: what none of the specialists
described.

SHADOW DISCIPLINE (Pass 3): every record here is evidence.
Governed routes keep their legacy authority until Pass 5;
nothing in this module is read by any decision path, and the
forecast E3 gate is untouched — forecasts are not an input
here at all.  A scenario with no S1 verdict on record is
UNJUDGEABLE and the record says so: absent stays absent,
never invented.

Determinism (D9): this module is a pure function of the
book's recorded state, the latest situation and the tracker
state — same inputs, same records out.
"""
from __future__ import annotations

import copy
import math
import unicodedata
from dataclasses import dataclass

#: Two scenarios whose S1 expected_r values sit within this
#: distance of each other are a TIE for pair resolution
#: (§5.2 rule 2's "stated epsilon"): the pair abstains both
#: rather than letting noise pick a side.
PAIR_EPSILON = 0.02

#: The stated persistence window for a coverage gap
#: (AMENDMENTS-1 §A6): a situation configuration must be
#: present — and uncovered — on this many CONSECUTIVE book
#: cycles (the book cycle is the H1 close, so the default is
#: three hours of unchanged, unaddressed market structure)
#: before it journals as a gap.
COVERAGE_WINDOW_CYCLES = 3

#: Timeframe weight for "strongest configuration" ranking:
#: a gap on a slower clock outranks one on a faster clock.
_TF_WEIGHT = {"D1": 8, "H4": 7, "H2": 6, "H1": 5, "M30": 4,
              "M15": 3, "M5": 2, "M3": 1, "M1": 0}
_TF_ORDER = ("D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1")


@dataclass(frozen=True)
class BookJudgmentConfig:
    """The stated bars, shared with S1 by construction: the
    runner builds this from the same config fields
    ``_judgment_evaluate`` reads (``judgment_min_expected_r``
    / ``judgment_min_confidence``), so the book judges against
    the desk's bar, never a second one."""
    min_expected_r: float = 0.05
    min_confidence: float = 0.15
    pair_epsilon: float = PAIR_EPSILON
    coverage_window: int = COVERAGE_WINDOW_CYCLES

    def __post_init__(self) -> None:
        # Validated (judgment4 audit): a NaN/inf/bool/string
        # bar compares False against everything, so every
        # winner "clears" it.  A degenerate field falls back
        # to the stated default — the desk's bar, never a
        # silently absent one.
        clean = _validated_fields(
            self.min_expected_r, self.min_confidence,
            self.pair_epsilon, self.coverage_window)
        for name, value in clean.items():
            object.__setattr__(self, name, value)


def _exact_f(value):
    """Exact int/float, never bool/string, finite — else None."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


def _validated_fields(min_expected_r, min_confidence,
                      pair_epsilon, coverage_window) -> dict:
    er = _exact_f(min_expected_r)
    conf = _exact_f(min_confidence)
    eps = _exact_f(pair_epsilon)
    window = coverage_window
    return {
        # A negative bar takes negative-EV winners; the desk's
        # bar is a floor at/above zero (intel4c).
        "min_expected_r": (er if er is not None
                           and 0.0 <= er <= 20.0 else 0.05),
        "min_confidence": (conf if conf is not None
                           and 0.0 <= conf <= 1.0 else 0.15),
        "pair_epsilon": (eps if eps is not None
                         and 0.0 <= eps <= 20.0
                         else PAIR_EPSILON),
        "coverage_window": (window if isinstance(window, int)
                            and not isinstance(window, bool)
                            and 1 <= window <= 10000
                            else COVERAGE_WINDOW_CYCLES),
    }


def _clean_cfg(cfg) -> BookJudgmentConfig:
    """The config the judgment actually reads: re-validated
    at use, so a duck-typed or mutated config with NaN bars
    cannot take.  Anything unreadable is the stated default."""
    if cfg is None:
        return BookJudgmentConfig()
    return BookJudgmentConfig(**_validated_fields(
        getattr(cfg, "min_expected_r", None),
        getattr(cfg, "min_confidence", None),
        getattr(cfg, "pair_epsilon", None),
        getattr(cfg, "coverage_window", None)))


# ------------------------------------------------------------ inputs

def _s1_view(scenario: dict) -> dict | None:
    """The scenario's S1 verdict, in the fields the book
    judges with — or None when the scenario was never
    S1-evaluated (absent stays absent).  Numbers are exact:
    NaN/inf/bool/string expected_r or confidence is absent
    evidence, never coerced — a NaN expected_r compared
    False against every bar and won pairs."""
    if not isinstance(scenario, dict):
        return None
    s1 = scenario.get("s1")
    if not isinstance(s1, dict):
        return None
    confidence = _exact_f(s1.get("confidence"))
    if confidence is not None \
            and not 0.0 <= confidence <= 1.0:
        confidence = None
    expected = _exact_f(s1.get("expected_r"))
    if expected is not None and abs(expected) > 20.0:
        expected = None  # beyond the geometry cap: forged
    decision = s1.get("decision")
    reason = s1.get("reason")
    return {
        "expected_r": expected,
        "confidence": confidence,
        "decision": (decision if isinstance(decision, str)
                     else None),
        "reason": (reason[:512] if isinstance(reason, str)
                   else None),
    }


def _text_or_none(value, cap=128):
    return value[:cap] if isinstance(value, str) and value else None


def _stamp_or_none(value):
    """A journalable ts / situation_id: str or exact finite
    number, else None — an object() ts made the record
    unjournalable."""
    if isinstance(value, str):
        return value[:128]
    if isinstance(value, int) and not isinstance(value, bool):
        return value if abs(value) <= 10 ** 18 else None
    return _exact_f(value)


def _bars_failed(view: dict, cfg: BookJudgmentConfig) -> list:
    """The stated bars this S1 view fails — absent numbers
    fail, they never pass by comparing False."""
    failed = []
    if view["expected_r"] is None \
            or view["expected_r"] < cfg.min_expected_r:
        failed.append(
            f"expected_r {view['expected_r']} "
            f"< {cfg.min_expected_r:+.2f}R")
    if view["confidence"] is None \
            or view["confidence"] < cfg.min_confidence:
        failed.append(
            f"confidence {view['confidence']} "
            f"< {cfg.min_confidence:.2f}")
    return failed


def _side_of(scenario: dict) -> str:
    """The assessor side this scenario stands on — the same
    rule the book's scorer uses (the thesis scenario name for
    the mirrored thesis; bullish / bearish / range by
    direction)."""
    if not isinstance(scenario, dict):
        return "range"
    named = scenario.get("thesis_scenario")
    if named in ("bullish", "bearish", "range", "reversal",
                 "continuation"):
        return named
    d = _exact_f(scenario.get("direction"))
    return ("bullish" if d == 1.0 else
            "bearish" if d == -1.0 else "range")


def _groups_of(scenario) -> list:
    """Evidence groups: a list/tuple of names only — a bare
    string is not its characters, unhashables are dropped."""
    raw = scenario.get("evidence_groups") \
        if isinstance(scenario, dict) else None
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for g in raw:
        if isinstance(g, str) and g.strip() \
                and g.strip() not in out:
            out.append(g.strip()[:128])
    return out


def _standing_of(scenario) -> dict:
    st = scenario.get("standing") \
        if isinstance(scenario, dict) else None
    return st if isinstance(st, dict) else {}


#: Scenario states that are still live proposals (the book's
#: own LIVE_STATES vocabulary).  A dead/unknown/missing state
#: is not a candidate the book may take (judge4a: an
#: "invalidated" winner and an "expired" lone both took).
_LIVE_STATES = ("proposed", "forming", "armed", "triggered",
                "entered", "managing")


def _visible(value: str) -> str:
    """Text with invisible format characters removed."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", value)
        if unicodedata.category(ch) != "Cf")


def _sid_of(scenario):
    """The scenario's canonical identity: padding and
    zero-width spellings are the SAME scenario (judge5b:
    "A" vs " A\u200b" dodged the self-pair and duplicate
    checks and took).  Overlong ids are unreadable."""
    sid = scenario.get("scenario_id") \
        if isinstance(scenario, dict) else None
    if not isinstance(sid, str):
        return None
    sid = _visible(sid).strip()
    return sid if sid and len(sid) <= 512 else None


def _unjudgeable(scenario) -> str | None:
    """Why a scenario may not take regardless of its S1
    numbers (judge5b): no exact direction, an assessor
    standing outside the book's own vocabulary
    (intact/weakened — an "invalidated" standing took), or a
    recorded thesis invalidation.  Weakened stands, per the
    book's discipline; absent standing is absent."""
    if _exact_f(scenario.get("direction")) not in (1.0, -1.0):
        return "direction is not exactly +/-1"
    standing = _standing_of(scenario)
    if standing.get("state") not in (None, "intact", "weakened"):
        return (f"assessor standing state "
                f"{standing.get('state')!r} is not intact/weakened")
    thesis_inv = scenario.get("thesis_invalidated")
    if thesis_inv:
        return "thesis invalidation is on record"
    return None


def _inputs_block(scenario: dict) -> dict:
    """What the judgment read off one scenario — cited on the
    record so the verdict is reconstructable from the journal
    alone (the version judged is named: a scenario revised
    after the judgment never rewrites what was judged)."""
    scenario = scenario if isinstance(scenario, dict) else {}
    view = _s1_view(scenario)
    standing = _standing_of(scenario)
    version = scenario.get("version")
    direction = _exact_f(scenario.get("direction"))
    assessor_p = _exact_f(standing.get("p"))
    return {
        "scenario_id": _sid_of(scenario),
        "family": _text_or_none(scenario.get("family")),
        "version": (version if isinstance(version, int)
                    and not isinstance(version, bool)
                    and 0 <= version <= 10 ** 9 else None),
        "state": _text_or_none(scenario.get("state")),
        "direction": (direction if direction in (-1.0, 0.0, 1.0)
                      else None),
        "expected_r": (view or {}).get("expected_r"),
        "confidence": (view or {}).get("confidence"),
        "s1_decision": (view or {}).get("decision"),
        "assessor_side": _side_of(scenario),
        "assessor_p": (assessor_p if assessor_p is not None
                       and 0.0 <= assessor_p <= 1.0 else None),
        "standing_state": _text_or_none(standing.get("state")),
        "evidence_groups": _groups_of(scenario),
    }


def _bars_text(cfg: BookJudgmentConfig) -> str:
    return (f"stated bars: expected_r >= "
            f"{cfg.min_expected_r:+.2f}R, confidence >= "
            f"{cfg.min_confidence:.2f}")


# ------------------------------------------------------------ pairs

def judge_pair(a: dict, b: dict, *, ts, situation_id,
               cfg: BookJudgmentConfig) -> dict:
    """Resolve one competing pair (§5.2 rule 2 + rule 4).

    Higher S1 expected_r wins the pair; a tie inside the
    epsilon abstains both; the winner must clear the stated
    bars or the pair abstains with the winner named as the
    closest.  The loser of a taken pair is capped at MONITOR
    with reason ``competing_pair_lost`` — marked, never
    silently dropped."""
    cfg = _clean_cfg(cfg)
    a = a if isinstance(a, dict) else {}
    b = b if isinstance(b, dict) else {}
    va, vb = _s1_view(a), _s1_view(b)
    a_id, b_id = _sid_of(a), _sid_of(b)
    def _gkey(g):
        return "".join(
            ch for ch in _visible(g).casefold()
            if ch.isalnum())
    _b_keys = {_gkey(g) for g in _groups_of(b)}
    shared = sorted({g for g in _groups_of(a)
                     if _gkey(g) in _b_keys})
    reasons: list[str] = []
    if shared:
        reasons.append(
            "shared evidence groups fund both sides: "
            + ", ".join(shared)
            + " — one vote per group across the book, not two "
              "(§5.2 rule 3)")
    verdicts: dict[str, str] = {}
    take_id = None
    closest_id = None
    for sc in (a, b):
        standing = _standing_of(sc)
        if standing.get("state") in ("weakened",
                                     "invalidated"):
            reasons.append(
                f"assessor standing: {_sid_of(sc)} "
                f"{standing['state']} (p "
                f"{_exact_f(standing.get('p'))}, peak "
                f"{_exact_f(standing.get('peak_p'))}) — "
                f"the assessor's "
                f"own read of this scenario's thesis")
    if a.get("state") not in _LIVE_STATES \
            or b.get("state") not in _LIVE_STATES:
        verdict = "abstain"
        verdicts = {x: "abstain"
                    for x in (a_id, b_id) if x is not None}
        reasons.append(
            "a pair side is not in a live scenario state "
            f"({a.get('state')!r} / {b.get('state')!r}) "
            "-- abstain")
    elif a_id is None or b_id is None or a_id == b_id:
        # Self-pair / unreadable identity: one scenario cannot
        # compete with itself and take.
        verdict = "abstain"
        verdicts = {x: "abstain"
                    for x in (a_id, b_id) if x is not None}
        reasons.append(
            "pair identity unreadable or self-pair — abstain")
    elif _unjudgeable(a) is not None or _unjudgeable(b) is not None:
        verdict = "abstain"
        verdicts = {a_id: "abstain", b_id: "abstain"}
        reasons.append(
            "a pair side may not take: "
            + "; ".join(
                f"{sid}: {why}" for sid, why in (
                    (a_id, _unjudgeable(a)),
                    (b_id, _unjudgeable(b))) if why)
            + " — abstain both")
    elif _exact_f(a.get("direction")) \
            == _exact_f(b.get("direction")):
        # Competing is opposite directions by the book's own
        # definition; a same-side pair is a forged pairing.
        verdict = "abstain"
        verdicts = {a_id: "abstain", b_id: "abstain"}
        reasons.append(
            "pair sides stand in the same direction — not a "
            "competing pair, abstain both")
    elif va is None or vb is None:
        missing = [sid for sid, v in ((a_id, va), (b_id, vb))
                   if v is None]
        verdict = "abstain"
        verdicts = {a_id: "abstain", b_id: "abstain"}
        reasons.append(
            "unscored: " + ", ".join(missing)
            + " carries no S1 verdict on record — the pair "
              "cannot be resolved from absent evidence")
    elif va["expected_r"] is None or vb["expected_r"] is None:
        verdict = "abstain"
        verdicts = {a_id: "abstain", b_id: "abstain"}
        reasons.append(
            "an S1 verdict without an expected_r (invalid "
            "geometry at judgment time) cannot win a pair — "
            "abstain both")
    else:
        ea, eb = va["expected_r"], vb["expected_r"]
        reasons.append(
            f"expected_r: {a_id} {ea:+.2f}R vs {b_id} "
            f"{eb:+.2f}R (Δ {abs(ea - eb):.2f}R, pair epsilon "
            f"{cfg.pair_epsilon:.2f}R)")
        reasons.append(
            f"confidence: {a_id} {va['confidence']} vs "
            f"{b_id} {vb['confidence']}")
        if abs(ea - eb) <= cfg.pair_epsilon:
            verdict = "abstain"
            verdicts = {a_id: "abstain", b_id: "abstain"}
            closest_id = a_id if ea >= eb else b_id
            reasons.append(
                "tie inside the pair epsilon — abstain both "
                "rather than let noise pick a side (§5.2 "
                "rule 2)")
        else:
            winner, loser = (a, b) if ea > eb else (b, a)
            w_view = va if winner is a else vb
            w_id, l_id = _sid_of(winner), _sid_of(loser)
            closest_id = w_id
            failed = _bars_failed(w_view, cfg)
            if w_view["decision"] != "take":
                # The winner's own S1 verdict is respected:
                # winning the pair never overrides an S1
                # abstention on the winner itself.
                failed.append(
                    f"S1 decision {w_view['decision']!r} "
                    f"is not take")
            if failed:
                verdict = "abstain"
                verdicts = {a_id: "abstain", b_id: "abstain"}
                reasons.append(
                    f"pair winner {w_id} does not clear the "
                    f"book's bars ({'; '.join(failed)}) — "
                    f"abstain both; {w_id} named closest")
            else:
                verdict = "take"
                take_id = w_id
                verdicts = {w_id: "take", l_id: "monitor"}
                reasons.append(
                    f"{w_id} wins the pair and clears the "
                    f"book's bars ({_bars_text(cfg)}); {l_id} "
                    f"is capped at MONITOR "
                    f"(competing_pair_lost)")
    return {
        "type": "book_judgment",
        "ts": _stamp_or_none(ts),
        "scope": "competing_pair",
        "pair": [a_id, b_id],
        "verdict": verdict,
        "take_scenario_id": take_id,
        "closest_scenario_id": closest_id,
        "verdicts": verdicts,
        "loser_reason": ("competing_pair_lost"
                         if take_id is not None else None),
        "reasons": reasons,
        "inputs": {a_id: _inputs_block(a),
                   b_id: _inputs_block(b)},
        "relationship_kinds": ["competing"],
        "thresholds": {
            "min_expected_r": cfg.min_expected_r,
            "min_confidence": cfg.min_confidence,
            "pair_epsilon": cfg.pair_epsilon},
        "situation_id": _stamp_or_none(situation_id),
    }


def judge_lone_triggered(scenario: dict, *, ts, situation_id,
                         cfg: BookJudgmentConfig) -> dict:
    """Judge one TRIGGERED scenario that stands in no
    competing pair: its own S1 verdict is the evidence — TAKE
    when S1 took it (the bars were cleared inside S1's own
    evaluation, against these same thresholds), ABSTAIN
    otherwise, with S1's reason carried verbatim."""
    cfg = _clean_cfg(cfg)
    scenario = scenario if isinstance(scenario, dict) else {}
    sid = _sid_of(scenario)
    view = _s1_view(scenario)
    reasons: list[str] = []
    standing = _standing_of(scenario)
    if standing.get("state") in ("weakened", "invalidated"):
        reasons.append(
            f"assessor standing: {sid} {standing['state']} "
            f"(p {_exact_f(standing.get('p'))}, peak "
            f"{_exact_f(standing.get('peak_p'))}) — the "
            f"assessor's own read of this scenario's thesis")
    closest_id = None
    if sid is None:
        verdict = "abstain"
        reasons.append("scenario identity unreadable — abstain")
    elif scenario.get("state") != "triggered":
        verdict = "abstain"
        closest_id = sid
        reasons.append(
            f"scenario state {scenario.get('state')!r} is not "
            "triggered — a lone take needs a triggered "
            "scenario, never a dead or merely proposed one")
    elif _unjudgeable(scenario) is not None:
        verdict = "abstain"
        closest_id = sid
        reasons.append(
            f"scenario may not take: {_unjudgeable(scenario)}"
            " — abstain")
    elif view is None:
        verdict = "abstain"
        reasons.append(
            "no S1 verdict on record — this scenario was "
            "never S1-evaluated; absent stays absent")
    elif view["decision"] == "take" \
            and not _bars_failed(view, cfg):
        verdict = "take"
        closest_id = sid
        if view.get("reason"):
            reasons.append(f"S1: {view['reason']}")
        reasons.append(
            f"triggered and standing alone; clears the book's "
            f"bars ({_bars_text(cfg)}) on its own S1 verdict")
    elif view["decision"] == "take":
        # S1 said take, but its own numbers do not clear the
        # stated bars (or are absent/degenerate): the bars
        # are enforced here, never assumed cleared upstream.
        verdict = "abstain"
        closest_id = sid
        if view.get("reason"):
            reasons.append(f"S1: {view['reason']}")
        reasons.append(
            "triggered and standing alone; S1 took it but "
            "its numbers do not clear the book's bars ("
            + "; ".join(_bars_failed(view, cfg))
            + ") — abstain with it named closest")
    else:
        verdict = "abstain"
        closest_id = sid
        if view.get("reason"):
            reasons.append(f"S1: {view['reason']}")
        reasons.append(
            "triggered and standing alone, but its S1 verdict "
            "did not take it — the book abstains with it named "
            "closest")
    return {
        "type": "book_judgment",
        "ts": _stamp_or_none(ts),
        "scope": "lone_triggered",
        "pair": None,
        "verdict": verdict,
        "take_scenario_id": sid if verdict == "take" else None,
        "closest_scenario_id": closest_id,
        "verdicts": {sid: verdict},
        "loser_reason": None,
        "reasons": reasons,
        "inputs": {sid: _inputs_block(scenario)},
        "relationship_kinds": [],
        "thresholds": {
            "min_expected_r": cfg.min_expected_r,
            "min_confidence": cfg.min_confidence,
            "pair_epsilon": cfg.pair_epsilon},
        "situation_id": _stamp_or_none(situation_id),
    }


# ------------------------------------------------------------ coverage

def configurations_of(situation: dict) -> list[dict]:
    """The market configurations the current situation
    presents, in the concrete vocabulary a gap record names:
    per-TF measured states (ready TFs with a measured bias)
    and the relationship engine's pair kinds (the hierarchy
    comparison row is not a configuration of the engine's own
    read; ``independent`` is the absence of a relationship —
    there is nothing to propose INTO it)."""
    out: list[dict] = []
    situation = situation if isinstance(situation, dict) else {}
    per_tf = situation.get("per_tf")
    per_tf = per_tf if isinstance(per_tf, dict) else {}
    for tf in _TF_ORDER:
        state = per_tf.get(tf)
        if not isinstance(state, dict) \
                or state.get("readiness") != "ready":
            continue
        bias_f = _exact_f(state.get("bias"))
        if bias_f not in (-1.0, 0.0, 1.0):
            continue
        bias = int(bias_f)
        phase = state.get("structure_phase")
        if not isinstance(phase, str) or not phase.strip() \
                or len(phase) > 64:
            continue
        phase = " ".join(_visible(phase).split())
        if not phase or len(phase) > 64:
            continue
        out.append({
            "key": f"tf:{tf}:bias={bias:+d}:phase={phase}",
            "kind": "tf",
            "tf": tf, "bias": bias, "phase": phase,
            "label": f"{tf} measured state: bias "
                     f"{bias:+d}, structure phase {phase}"})
    seen_pairs = set()
    rels = situation.get("relationships")
    for rel in rels if isinstance(rels, (list, tuple)) else []:
        if not isinstance(rel, dict):
            continue
        if rel.get("source") not in (None, "engine"):
            continue
        kind = rel.get("kind")
        if not isinstance(kind, str) or not kind.strip() \
                or len(kind.strip()) > 64:
            continue
        kind = " ".join(_visible(kind).split())
        if not kind or len(kind) > 64:
            continue
        if kind == "independent":
            continue
        pair = (rel.get("htf"), rel.get("ltf"))
        if pair[0] not in _TF_ORDER or pair[1] not in _TF_ORDER \
                or pair[0] == pair[1]:
            continue
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        out.append({
            "key": f"rel:{pair[0]}->{pair[1]}:{kind}",
            "kind": "relationship",
            "htf": pair[0], "ltf": pair[1], "rel_kind": kind,
            "label": f"{pair[0]}->{pair[1]} relationship: "
                     f"{kind}"})
    return out


def configuration_covered(config: dict, live: list[dict]
                            ) -> bool:
    """A configuration is covered when a LIVE scenario
    proposes into it: for a TF state, a scenario formed (or
    triggered) on that TF in the state's direction (any
    direction covers a flat read — a range scenario is a
    proposal into a range); for a relationship, a scenario
    whose clocks trade across the pair (formed on the slower
    TF, entered/triggered on the faster)."""
    if not isinstance(config, dict) \
            or config.get("kind") not in ("tf", "relationship"):
        return False
    if config.get("kind") == "tf" and (
            isinstance(config.get("bias"), bool)
            or config.get("bias") not in (-1, 0, 1)):
        return False
    for scenario in live if isinstance(
            live, (list, tuple)) else []:
        if not isinstance(scenario, dict):
            continue
        if "state" in scenario and scenario.get("state") \
                not in _LIVE_STATES:
            continue  # a dead scenario proposes into nothing
        clocks = scenario.get("clocks")
        clocks = clocks if isinstance(clocks, dict) else {}
        if config.get("kind") == "tf":
            if config.get("tf") not in (
                    clocks.get("formation_tf"),
                    clocks.get("trigger_tf")):
                continue
            d = _exact_f(scenario.get("direction"))
            if config.get("bias") == 0 or (
                    d in (1.0, -1.0)
                    and int(d) == config.get("bias")):
                return True
        else:
            if clocks.get("formation_tf") != config.get("htf"):
                continue
            if config.get("ltf") in (clocks.get("entry_tf"),
                                     clocks.get("trigger_tf")):
                return True
    return False


def _strength(config: dict, cycles: int) -> tuple:
    """Strongest-first ordering for uncovered configurations:
    relationship configurations outrank single-TF states (the
    cross-timeframe read is the program's point), longer
    persistence outranks shorter, slower clocks outrank
    faster.  Lower tuple = stronger."""
    if config["kind"] == "relationship":
        return (0, -cycles, -_TF_WEIGHT.get(config["htf"], 0),
                config["key"])
    return (1, -cycles, -_TF_WEIGHT.get(config["tf"], 0),
            config["key"])


class CoverageTracker:
    """Per-configuration persistence across book cycles.

    The tracker is the cycle's memory: a configuration earns
    a ``coverage_gap`` record when it has been present AND
    uncovered for the stated window of consecutive cycles,
    and fires ONCE per episode — the episode ends when the
    configuration breaks (leaves the situation) or becomes
    covered.  State is in-memory (held by the runner): a
    restart restarts the window, which is the honest posture
    for an observation instrument — the gap record itself,
    once journaled, is durable."""

    def __init__(self):
        self._state: dict[str, dict] = {}
        self._last_cycle = None

    def _strongest(self):
        if not isinstance(getattr(self, "_state", None), dict):
            return None
        window = getattr(self, "_window", 3)
        active = [(_strength(e["config"], e["count"]), e)
                  for e in self._state.values()
                  if e["count"] >= window and e.get("fired")]
        if not active:
            return None
        active.sort(key=lambda item: item[0])
        entry = active[0][1]
        return {"config_key": entry["config"]["key"],
                "label": entry["config"]["label"],
                "first_seen_ts": entry["first_ts"],
                "first_situation_id":
                    entry["first_situation_id"],
                "cycles": entry["count"]}

    def observe(self, situation: dict, live: list[dict], *,
                ts, situation_id,
                cfg: BookJudgmentConfig
                ) -> tuple[list[dict], dict | None]:
        """One book cycle's coverage read.  Returns the NEW
        gap records fired this cycle and the strongest ACTIVE
        gap (fired, still persisting) for the book summary —
        or None when no gap is active."""
        cfg = _clean_cfg(cfg)
        if not isinstance(self._state, dict):
            self._state = {}
        self._state = {
            k: e for k, e in self._state.items()
            if isinstance(k, str) and isinstance(e, dict)
            and isinstance(e.get("count"), int)
            and not isinstance(e.get("count"), bool)
            and isinstance(e.get("config"), dict)
            and e["config"].get("key") == k}
        # Re-feeding the same cycle (same ts + situation id)
        # is one observation, not persistence: it must not
        # advance the window toward a fabricated gap.
        cycle_key = (_stamp_or_none(ts),
                     _stamp_or_none(situation_id))
        if cycle_key == (None, None):
            # No readable cycle identity: persistence cannot
            # be proven, so the window never advances on
            # junk cycles (judge5b fabricated a gap from
            # three ts=None/situation_id=None observes).
            return [], self._strongest()
        if cycle_key == self._last_cycle:
            return [], self._strongest()
        self._last_cycle = cycle_key
        configs = configurations_of(situation)
        present: dict[str, dict] = {}
        for config in configs:
            if configuration_covered(config, live):
                # Covered: any episode for this configuration
                # ends — silently; the gap record (if fired)
                # stands as the history of the blind spot.
                self._state.pop(config["key"], None)
                continue
            entry = self._state.get(config["key"])
            if entry is None:
                entry = {"count": 0,
                         "first_ts": _stamp_or_none(ts),
                         "first_situation_id":
                             _stamp_or_none(situation_id),
                         "fired": False, "config": config}
                self._state[config["key"]] = entry
            entry["count"] += 1
            entry["config"] = config
            present[config["key"]] = entry
        # A configuration that left the situation ends its
        # episode without firing.
        for key in list(self._state):
            if key not in present:
                self._state.pop(key, None)
        records: list[dict] = []
        active: list[tuple[tuple, dict]] = []
        self._window = cfg.coverage_window
        for key, entry in present.items():
            if entry["count"] < cfg.coverage_window:
                continue
            if not entry["fired"]:
                entry["fired"] = True
                records.append({
                    "type": "coverage_gap",
                    "ts": _stamp_or_none(ts),
                    "config_key": key,
                    "configuration": copy.deepcopy(
                        entry["config"]),
                    "label": entry["config"]["label"],
                    "first_seen_ts": entry["first_ts"],
                    "first_situation_id":
                        entry["first_situation_id"],
                    "cycles": entry["count"],
                    "window": cfg.coverage_window,
                    "situation_id": _stamp_or_none(
                        situation_id),
                    "detail": "this configuration has "
                              "persisted uncovered across "
                              "the stated window — no live "
                              "scenario proposes into it",
                })
            active.append((_strength(entry["config"],
                                      entry["count"]), entry))
        strongest = None
        if active:
            active.sort(key=lambda item: item[0])
            entry = active[0][1]
            strongest = {
                "config_key": entry["config"]["key"],
                "label": entry["config"]["label"],
                "first_seen_ts": entry["first_ts"],
                "first_situation_id":
                    entry["first_situation_id"],
                "cycles": entry["count"],
            }
        return records, strongest


# ------------------------------------------------------------ the cycle

def evaluate_book(book, *, ts, situation_id=None,
                  situation=None, tracker=None,
                  cfg: BookJudgmentConfig | None = None
                  ) -> tuple[list[dict], dict]:
    """One book-judgment cycle (H1 close): resolve every
    competing pair, judge every lone triggered scenario, and
    read coverage against the current situation.  Returns
    (records, summary_extras) — the extras ride the book's
    own summary record (``scenario_book``), so the cycle's
    outcome counts and its strongest gap are part of the
    book's per-H1 account, not a side channel."""
    cfg = _clean_cfg(cfg)
    try:
        live_raw = book.live()
    except Exception:  # noqa: BLE001 - unreadable book
        live_raw = []
    if isinstance(live_raw, (str, bytes, dict)) \
            or live_raw is None \
            or not hasattr(live_raw, "__iter__"):
        live_raw = []
    live = [sc for sc in live_raw if isinstance(sc, dict)]
    by_id: dict = {}
    dup_ids: set = set()
    for sc in live:
        sid = _sid_of(sc)
        if sid is None:
            continue
        if sid in by_id:
            dup_ids.add(sid)
        else:
            by_id[sid] = sc
    for sid in dup_ids:
        by_id.pop(sid, None)  # ambiguous identity: unjudgeable
    records: list[dict] = []
    counts = {"pairs": 0, "pairs_taken": 0, "pairs_abstained": 0,
              "lone_triggered": 0, "lone_taken": 0,
              "lone_abstained": 0}
    paired_ids: set[str] = set()
    seen_pairs: set = set()
    rels = getattr(book, "relationships", None)
    rels = rels if isinstance(rels, dict) else {}
    for key in sorted(rels, key=lambda k: str(k)):
        rel = rels[key]
        if not isinstance(rel, dict) \
                or rel.get("kind") != "competing":
            continue
        a = by_id.get(_sid_of({"scenario_id": rel.get("a")}))
        b = by_id.get(_sid_of({"scenario_id": rel.get("b")}))
        if a is None or b is None:
            # Ambiguous/missing partner: the surviving side
            # was in a competing pair — never lone-taken.
            for side in (rel.get("a"), rel.get("b")):
                canon = _sid_of({"scenario_id": side})
                if canon is not None:
                    paired_ids.add(canon)
            continue
        pair_key = frozenset((_sid_of(a), _sid_of(b)))
        if len(pair_key) < 2 or pair_key in seen_pairs:
            # A self-relationship still marks the scenario as
            # paired: it must never fall through to a lone
            # take (judge4a).
            paired_ids.update(
                x for x in (_sid_of(a), _sid_of(b))
                if x is not None)
            continue
        seen_pairs.add(pair_key)
        paired_ids.update((_sid_of(a), _sid_of(b)))
        record = judge_pair(a, b, ts=ts,
                            situation_id=situation_id, cfg=cfg)
        records.append(record)
        counts["pairs"] += 1
        counts["pairs_taken" if record["verdict"] == "take"
               else "pairs_abstained"] += 1
    seen_lone: set = set()
    for scenario in live:
        if scenario.get("state") != "triggered":
            continue
        sid = _sid_of(scenario)
        if sid is None or sid in paired_ids or sid in dup_ids \
                or sid in seen_lone:
            continue
        seen_lone.add(sid)
        record = judge_lone_triggered(
            scenario, ts=ts, situation_id=situation_id, cfg=cfg)
        records.append(record)
        counts["lone_triggered"] += 1
        counts["lone_taken" if record["verdict"] == "take"
               else "lone_abstained"] += 1
    extras: dict = {"judgment": counts}
    if tracker is not None and situation is not None \
            and callable(getattr(tracker, "observe", None)):
        try:
            # Coverage reads the deduplicated, identified
            # live set: a duplicated identity is ambiguous
            # and covers nothing (judge5b).
            gap_records, strongest = tracker.observe(
                situation, list(by_id.values()), ts=ts,
                situation_id=situation_id, cfg=cfg)
        except Exception:  # noqa: BLE001 - junk tracker
            gap_records, strongest = [], None
        if isinstance(gap_records, (list, tuple)):
            records += [r for r in gap_records
                        if isinstance(r, dict)]
        if isinstance(strongest, dict) and strongest:
            extras["coverage_gap"] = strongest
    return records, extras
