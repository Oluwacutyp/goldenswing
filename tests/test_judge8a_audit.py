"""Judgment round8 slice A audit: degenerate inputs beyond
round7 must fail closed.

Headline shapes: a contradictory duplicate read dropping
the dissent so a tie takes, leet-respelled dissent reads,
reaction reads contradicting their own measured fields
(ATR/closes/retracement), structure levels contradicting
the candidate they claim to price, unbounded bar stamps,
respelled "calibrated" status journaling a forged mint,
negated answers in new dress ("not present", refuted,
"divergence: 0"), regime labels respelled by separator /
synonym bypassing invalidation, duplicate child identities
under case/separator/leet respelling, junk gate timestamps
claiming registration, and restore shapes the keeper
itself can never write (winner_p/peak_p 0.99, conviction
log-odds 50, an active thesis carrying close/orphan
markers, last_emit after the thesis it stamps).
"""
import copy
import json

import pytest

from goldenswing.execution import conviction as C
from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_thesis as T

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
BULL = {"regime": "up/clean_trend/normal/trend/london"}
TAKE_READS = [("displacement", 1, "x"), ("acceptance", 1, "y")]


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


def _verdict(reads, **kw):
    return J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw), CAND)


# ------------------------------------------------- duplicate / leet reads
def test_contradictory_duplicate_read_never_drops_dissent():
    # Support first, the same read dissenting second: the
    # name contradicts itself, so it votes neither way and
    # the 1-1 remainder is a conflict, never a take.
    verdict = _verdict([
        ("displacement", 1, "support"),
        ("displacement", -1, "dissent"),
        ("acceptance", 1, "y"),
        ("tf_agreement", -1, "dissent")])
    assert verdict["decision"] == "abstain"
    names = [r["name"] for r in verdict["structure"]["reads"]]
    assert "displacement" not in names
    # Same-direction duplicates still count once.
    verdict = _verdict([
        ("displacement", 1, "x"), ("displacement", 1, "x"),
        ("acceptance", 1, "y")])
    assert verdict["decision"] == "take"


def test_leet_dissent_read_is_the_same_read():
    verdict = _verdict([
        ("displacement", 1, "x"), ("acceptance", 1, "y"),
        ("fo11ow_through", -1, "dissent"),
        ("htf_bias", -1, "dissent")])
    assert verdict["decision"] == "abstain"
    # Identity cuts both ways: a leet support read is the
    # displacement read a reader sees.
    verdict = _verdict([
        ("disp1acement", 1, "x"), ("accept4nce", 1, "y")])
    assert verdict["decision"] == "take"


# ------------------------------------------- reaction field contradictions
@pytest.mark.parametrize("reads,kw", [
    # "strong" displacement on a 0.2 ATR leg.
    (TAKE_READS, {"displacement": "strong",
                      "displacement_direction": 1,
                      "displacement_atr": 0.2}),
    # "weak" displacement below the weak floor.
    (TAKE_READS, {"displacement": "weak",
                      "displacement_direction": 1,
                      "displacement_atr": 0.2}),
    # Accepted on one close is forming, on 99 is forged.
    (TAKE_READS, {"acceptance": "accepted",
                      "acceptance_direction": 1,
                      "acceptance_closes": 1}),
    (TAKE_READS, {"acceptance": "accepted",
                      "acceptance_direction": 1,
                      "acceptance_closes": 99}),
    # Forming on two closes is accepted, not forming.
    (TAKE_READS, {"acceptance": "forming",
                      "acceptance_direction": 1,
                      "acceptance_closes": 2}),
    # Held through a 99% retracement.
    ([("displacement", 1, "x"), ("follow_through", 1, "y")],
     {"follow_through": "held",
          "follow_through_direction": 1,
          "retracement_frac": 0.99}),
])
def test_reaction_read_contradicting_its_field_never_votes(
        reads, kw):
    verdict = _verdict(list(reads), **kw)
    assert verdict["decision"] == "abstain"
    assert len(verdict["structure"]["reads"]) < 2
    _strict(verdict)


def test_forged_failed_dissent_never_votes_either():
    # Failed on a 10% retracement contradicts itself: the
    # dissent is no evidence, exactly like a forged support.
    verdict = _verdict(
        [("displacement", 1, "x"), ("acceptance", 1, "y"),
         ("follow_through", -1, "dissent"),
         ("htf_bias", -1, "dissent")],
        follow_through="failed", follow_through_direction=1,
        retracement_frac=0.1)
    assert verdict["decision"] == "take"
    names = [r["name"] for r in verdict["structure"]["reads"]]
    assert "follow_through" not in names


def test_structure_levels_contradicting_candidate_price_nothing():
    verdict = _verdict(
        list(TAKE_READS), entry_level=100.0, stop_level=99.0,
        target_level=4100.0, room_r=5.0)
    # The reads still judge; the payoff claimed for a
    # different candidate's geometry journals nothing.
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] is None


def test_unbounded_bar_stamp_never_journals():
    struct = J.DecisionStructure(
        reads=list(TAKE_READS),
        bars=[{"t": 2, "o": 3900.0, "h": 3901.0,
               "l": 3899.0, "c": 3900.0},
              {"t": 10 ** 30, "o": 3900.0, "h": 3901.0,
               "l": 3899.0, "c": 3900.0},
              {"t": -5, "o": 3900.0, "h": 3901.0,
               "l": 3899.0, "c": 3900.0}])
    bars = struct.to_dict()["chart"]["bars"]
    assert [b["t"] for b in bars] == [2]


# ------------------------------------------------------------ conviction
@pytest.mark.parametrize("status", [
    "cаlibrated", "cali\u200bbrated", "ｃａｌｉｂｒａｔｅｄ",
    "ca1ibrated", "cálibrated", "measured calibrated",
    "fixed — calibrated", "flаt", "uncаlibrated",
    "calibrated (measured)", "ok",
])
def test_respelled_calibrated_status_never_journals_forged(status):
    forged = C.ConvictionResult(
        "inversion", 90.0, 0.99, 1.9, "Q4", 670, status)
    record = forged.as_dict()
    assert record["conviction"] == pytest.approx(0.90)
    assert record["multiplier"] == 1.0
    assert record["n"] == 0
    assert record["bin"] == "unmeasured"


# ------------------------------------------------------ negated answers
@pytest.mark.parametrize("text", [
    "not present: divergence",
    "divergence. Not present.",
    "divergence? not present",
    "divergence: 0",
    "divergence: n/a",
    "divergence refuted",
    "divergence disproven",
    "divergence debunked",
    "divergence imaginary",
    "divergence illusory",
    "divergence nonexistent",
    "divergence non-existent",
    "divergence wasn't there",
    "divergence ain't present",
    "divergence hardly present",
    "confirmation refuted",
])
def test_negated_answer_new_dress_never_funds(text):
    assessment = T.assess_market(context={"smt": text}, flow={})
    assert all(not s["why"] for s in assessment["scenarios"])
    assert assessment["evidence_quality"] == 0.0
    assert T._valid_assessment(assessment)


def test_honest_answer_still_funds():
    for text in ("divergence present", "divergence. Present.",
                 "divergence? yes", "SMT divergence"):
        assessment = T.assess_market(
            context={"smt": text}, flow={})
        assert any(s["why"] for s in assessment["scenarios"]), text


# ------------------------------------------------- regime label respelling
@pytest.mark.parametrize("regime", [
    "down.trend.normal.trend.london",
    "down|trend|normal|trend|london",
    "down trend normal trend london",
    "downward/trend/normal/trend/london",
    "bearish/trend/normal/trend/london",
])
def test_respelled_regime_still_invalidates(regime):
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    assessment = T.assess_market(
        context={"regime": regime}, flow={})
    assert assessment["direction"] == -1
    events = keeper.update(assessment, ts=1_000_100.0)
    assert any(e["event"] == "thesis_invalidated"
               for e in events)


# ------------------------------------------------------ child identity
def test_respelled_child_identity_is_one_child():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    for playbook in ("OB", "o b", "0b", "оb"):
        event = keeper.adopt_child(
            CAND, playbook, ts=1_000_100.0)
        assert event is None, playbook
    assert len(keeper.active["children"]) == 1
    gate = keeper.gate_check(
        playbook="OB", direction=1, entry=3900.0, atr=5.0,
        ts=1_000_200.0)
    assert gate["verdict"] == "child" and gate["registered"]


def test_gate_junk_ts_never_claims_registered():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    for ts in (float("nan"), float("inf"), "1000050", True):
        gate = keeper.gate_check(
            playbook="ob", direction=1, entry=3900.0, atr=5.0,
            ts=ts)
        assert gate["registered"] is False, ts
    # Before the thesis existed there is no child verdict.
    gate = keeper.gate_check(
        playbook="other", direction=1, entry=3900.0, atr=5.0,
        ts=999_000.0)
    assert gate["verdict"] == "independent"


# ---------------------------------------------------------------- restore
def _keeper_snapshot():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    return keeper.snapshot()


@pytest.mark.parametrize("mutate", [
    lambda b: b["active"].update(winner_p=0.99),
    lambda b: b["active"].update(peak_p=0.99),
    lambda b: b["active"].update(
        conviction=0.99, conviction_log_odds=50.0,
        conviction_prior=0.99, conviction_cycles=999),
    lambda b: b["active"].update(
        conviction=0.99, conviction_log_odds=0.0,
        conviction_prior=0.6, conviction_cycles=3),
    lambda b: b["active"].update(close_reason="closed"),
    lambda b: b["active"]["children"][0].update(
        orphaned_ts=1_000_010.0, orphan_status="invalidated"),
    lambda b: b.update(last_emit=2_000_000.0),
    lambda b: b["active"]["children"].append(
        dict(b["active"]["children"][0], playbook="OB")),
])
def test_restore_refuses_unwritable_state(mutate):
    bad = copy.deepcopy(_keeper_snapshot())
    mutate(bad)
    with pytest.raises(T.ThesisStateError):
        T.ThesisKeeper().restore(bad)


# -------------------------------------------------------------- composed
def test_composed_honest_take_and_degenerate_cannot_fund():
    verdict = _verdict(
        [("displacement", 1, "x"), ("acceptance", 1, "y"),
         ("htf_bias", 1, "z")],
        displacement="strong", displacement_direction=1,
        displacement_atr=1.8, acceptance="accepted",
        acceptance_direction=1, acceptance_closes=2,
        bias_d1=1, bias_h4=1, entry_level=3900.0,
        stop_level=3890.0, target_level=3920.0)
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] == pytest.approx(2.0)
    _strict(verdict)

    degenerate = _verdict([
        ("displacement", 1, "x"), ("displacement", -1, "d"),
        ("fo11ow_through", -1, "d"), ("acceptance", 1, "y")])
    assert degenerate["decision"] == "abstain"

    result = C.calibrated_conviction(
        "inversion", 90.0, mode="calibrated")
    assert result.as_dict()["status"] == "calibrated"
    forged = C.ConvictionResult(
        "inversion", 90.0, 0.99, 1.9, "Q4", 670, "cаlibrated")
    assert forged.as_dict()["multiplier"] == 1.0

    keeper = T.ThesisKeeper()
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_000.0, candidate=CAND, playbook="ob")
    assert events[0]["event"] == "thesis_created"
    events = keeper.update(
        T.assess_market(
            context={"regime": "down.trend.normal.trend.london",
                     "smt": "divergence refuted"}, flow={}),
        ts=1_000_100.0)
    assert any(e["event"] == "thesis_invalidated"
               for e in events)
    _strict(events)
