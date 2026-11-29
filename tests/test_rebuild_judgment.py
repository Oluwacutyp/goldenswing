"""Rebuild judgment lane (2026-11-28): the three genuine
judgment weaknesses from the rebuild survey (SURVEY.md §8):

(a) minimum-evidence bar — a take needs at least 2 measured
    reads (a single read used to take);
(b) the asymmetry read is dropped as a vote — the score and
    floor stay on the record as evidence, never a read;
(c) a fully-retraced leg (retracement_frac == 1.0) is a
    pullback TO the level ("returned"), not a failure — it
    casts no follow-through read.

These tests were written failing-first against cf9669c6:
(1), (4) and (5) fail before the fix; (2), (3), (6) and (7)
pin behaviour that must survive it unchanged.
"""
import pandas as pd

from goldenswing.execution.funnel import CATEGORY_REGIME
from goldenswing.execution.judgment import (
    DecisionStructure,
    evaluate_judgment,
    measure_decision_structure,
    verdict_from_structure,
)


def _candidate(**kw):
    base = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
            "targets": [3920.0], "score": 72.0,
            "asymmetry_score": 72.0, "sleeve_base_score": 60.0,
            "score_components": None, "factors": [], "index": 5}
    base.update(kw)
    return base


def _evidence(*, observed=None, inferred=None):
    return {
        "supporting": [], "contradictory": [],
        "evidence_groups": {}, "independent_evidence_groups": [],
        "observed": observed or {
            "entry": 3900.0, "stop": 3890.0, "stop_dist": 10.0,
            "bias_d1": 1, "bias_h4": 1,
            "session_bucket": "overlap"},
        "inferred": inferred or {
            "score_total": 72.0, "score_flipped": False,
            "regime": "clean_trend", "posture": "TREND_PULLBACK",
            "journey_state": "with_journey", "room_r": 2.0},
    }


def _decision(**kw):
    base = {"result": "accepted", "reason_code": None,
            "order_result": "filled",
            "floor_result": {"floor": 55.0, "total": 72.0,
                             "path": "INTRADAY_CONTINUATION"}}
    base.update(kw)
    return base


_TREND_CTX = {"regime": "up/clean_trend/normal/accumulation/"
                        "overlap",
              "posture": "TREND_PULLBACK", "day_type": "trend",
              "adr_pct": 40.0, "adr_state": "open", "session": "overlap",
              "smt": None}


def _frame(closes, *, rng=2.0):
    rows = []
    for close in closes:
        rows.append({"open": close - 0.2, "high": close + rng / 2,
                     "low": close - rng / 2, "close": close,
                     "volume": 100})
    return pd.DataFrame(rows)


def _judge(candidate=None, evidence=None, context=None,
           decision=None, frames=None, entry_tf=None):
    return evaluate_judgment(
        candidate=candidate or _candidate(),
        decision=decision or _decision(),
        evidence=evidence or _evidence(),
        context=context or _TREND_CTX,
        frames=frames, entry_tf=entry_tf)


def _read_names(structure):
    return [r[0] for r in structure.reads]


# ------------------------------------------------------------ (a) minimum evidence
def test_one_read_take_becomes_thin_evidence_abstain():
    """(a) A take resting on exactly ONE measured read abstains
    — the margin (1, 0) case from SURVEY.md §8.4 (30 takes
    rested on exactly one read).  The reason names the thin
    evidence; the category is REGIME, like the other
    no-direction abstains."""
    structure = DecisionStructure(
        displacement="strong", displacement_direction=1,
        displacement_atr=2.5, phase="trend",
        reads=[("displacement", 1, "strong 2.5 ATR")])
    out = verdict_from_structure(structure, _candidate())
    assert out["decision"] == "abstain"
    assert out["reason_category"] == CATEGORY_REGIME
    assert "too little evidence" in out["reason"]
    assert "1 read measured" in out["reason"]
    assert "at least 2 measured reads" in out["reason"]


def test_two_read_take_still_takes():
    """(a) The floor is 2, not more: two measured reads behind
    the candidate (one of them a reaction read) still take."""
    structure = DecisionStructure(
        displacement="strong", displacement_direction=1,
        displacement_atr=2.5,
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=2, phase="trend",
        reads=[("displacement", 1, "strong 2.5 ATR"),
               ("acceptance", 1, "2/2 closes beyond the level")])
    out = verdict_from_structure(structure, _candidate())
    assert out["decision"] == "take"
    assert out["direction"] == 1


# ------------------------------------------------------------ (b) asymmetry is record, not vote
def test_no_asymmetry_read_score_over_floor():
    """(b) Score 72 over floor 55: the score/floor stay on the
    record, but no asymmetry read appears in structure.reads."""
    up = _frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    structure = measure_decision_structure(
        candidate=_candidate(), evidence=_evidence(),
        context=_TREND_CTX, frames={"H1": up}, entry_tf="H1",
        decision=_decision())
    assert "asymmetry" not in _read_names(structure)
    data = structure.to_dict()
    assert data["asymmetry_total"] == 72.0
    assert data["asymmetry_floor"] == 55.0
    # The floor result still rides the verdict record.
    out = _judge(frames={"H1": up}, entry_tf="H1")
    assert out["floor_result"] == {"floor": 55.0, "total": 72.0}


def test_no_asymmetry_read_score_under_floor():
    """(b) Score 40 under floor 55: the under-floor read must
    not vote against either — the score stays visible in the
    record, never a vote."""
    down = _frame([3900.0] * 17 + [3899.0, 3897.0, 3895.0])
    ev = _evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": -1,
                  "bias_h4": -1, "session_bucket": "overlap"},
        inferred={"score_total": 40.0, "score_flipped": True,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": 2.0})
    dec = _decision(floor_result={"floor": 55.0, "total": 40.0,
                                  "path": "INTRADAY_CONTINUATION"})
    structure = measure_decision_structure(
        candidate=_candidate(), evidence=ev,
        context=_TREND_CTX, frames={"H1": down}, entry_tf="H1",
        decision=dec)
    assert "asymmetry" not in _read_names(structure)
    data = structure.to_dict()
    assert data["asymmetry_total"] == 40.0
    assert data["asymmetry_floor"] == 55.0


# ------------------------------------------------------------ (c) "returned" follow-through
def test_fully_retraced_leg_is_returned_not_a_vote():
    """(c) Leg retraces EXACTLY to the entry (frac 1.0): the
    follow-through state is "returned" with direction 0 and
    NO follow-through read — and the 2-2 tie that the failed
    read used to force becomes a 2-1 take.  Frame: leg up to
    3905, last close back AT 3900; acceptance rejects (only
    1/2 closes beyond), htf_bias with."""
    frame = _frame([3900.0] * 17 + [3905.0, 3902.0, 3900.0])
    structure = measure_decision_structure(
        candidate=_candidate(), evidence=_evidence(),
        context=_TREND_CTX, frames={"H1": frame}, entry_tf="H1",
        decision=_decision())
    assert structure.retracement_frac == 1.0
    assert structure.follow_through == "returned"
    assert structure.follow_through_direction == 0
    assert "follow_through" not in _read_names(structure)
    assert _read_names(structure) == [
        "displacement", "acceptance", "htf_bias"]
    out = verdict_from_structure(structure, _candidate())
    assert out["decision"] == "take"
    assert out["direction"] == 1


def test_partially_retraced_leg_still_votes_against_and_ties():
    """(c) A partially-retraced leg (frac 0.7) KEEPS voting
    against: displacement + acceptance for, follow-through
    failed + htf_bias against = 2-2 tie abstain, exactly as
    before.  Score/floor are absent here so no asymmetry
    read can disturb the count either way."""
    frame = _frame([3900.0] * 17 + [3905.0, 3903.0, 3901.5])
    ev = _evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": -1,
                  "bias_h4": -1, "session_bucket": "overlap"},
        inferred={"score_total": None, "score_flipped": False,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": None})
    dec = _decision(floor_result={"floor": None, "total": None,
                                  "path": None})
    cand = _candidate(asymmetry_score=None)
    structure = measure_decision_structure(
        candidate=cand, evidence=ev, context=_TREND_CTX,
        frames={"H1": frame}, entry_tf="H1", decision=dec)
    assert structure.retracement_frac == 0.7
    assert structure.follow_through == "failed"
    assert ("follow_through", -1) in [
        (r[0], r[1]) for r in structure.reads]
    out = verdict_from_structure(structure, cand)
    assert out["decision"] == "abstain"
    assert "split evenly" in out["reason"]


def test_through_the_level_leg_still_votes_against():
    """(c) A leg retraced THROUGH the level (frac 1.5, last
    close below the entry) KEEPS voting against: the
    follow-through read is present with direction -1 and the
    verdict abstains."""
    frame = _frame([3900.0] * 17 + [3905.0, 3903.0, 3897.5])
    ev = _evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": -1,
                  "bias_h4": -1, "session_bucket": "overlap"},
        inferred={"score_total": None, "score_flipped": False,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": None})
    dec = _decision(floor_result={"floor": None, "total": None,
                                  "path": None})
    cand = _candidate(asymmetry_score=None)
    structure = measure_decision_structure(
        candidate=cand, evidence=ev, context=_TREND_CTX,
        frames={"H1": frame}, entry_tf="H1", decision=dec)
    assert structure.retracement_frac == 1.5
    assert structure.follow_through == "failed"
    assert ("follow_through", -1) in [
        (r[0], r[1]) for r in structure.reads]
    out = verdict_from_structure(structure, cand)
    assert out["decision"] == "abstain"


# ------------------------------------------------------------ (3) 26 Nov acceptance case
def test_26_nov_pullback_sell_reads_buy_still_takes():
    """The 26 Nov acceptance case still takes for the BUY
    candidate after (b): 4 reads — displacement, acceptance,
    follow-through, htf_bias — no asymmetry read, and the
    take survives the (a) count floor."""
    frame = _frame([3560.0] * 17 + [3564.0, 3573.0, 3576.0],
                   rng=3.0)
    buy = _candidate(direction=1, entry=3571.0, stop=3564.0,
                     targets=[3585.0], asymmetry_score=72.0)
    ev = _evidence(
        observed={"entry": 3571.0, "stop": 3578.0,
                  "stop_dist": 7.0, "bias_d1": 0, "bias_h4": 1,
                  "session_bucket": "overlap"},
        inferred={"score_total": 72.0, "score_flipped": False,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": 2.0})
    structure = measure_decision_structure(
        candidate=buy, evidence=ev, context=_TREND_CTX,
        frames={"H1": frame}, entry_tf="H1",
        decision=_decision())
    assert _read_names(structure) == [
        "displacement", "acceptance", "follow_through",
        "htf_bias"]
    out = verdict_from_structure(structure, buy)
    assert out["decision"] == "take"
    assert out["direction"] == 1
