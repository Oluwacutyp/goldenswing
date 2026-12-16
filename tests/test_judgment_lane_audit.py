"""Judgment lane audit (2026-12-12): confluence majority,
trade-existence finiteness, payoff direction, read counting."""
import math

from goldenswing.execution.judgment import DecisionStructure, verdict_from_structure
from goldenswing.execution.judgment_calibration import classify_outcome
from goldenswing.execution.market_context import _snapshot_confluence

_PAIRS = [("D1", "H4"), ("H4", "H1"), ("H1", "M15"),
          ("D1", "H1"), ("H4", "M15"), ("M15", "M5")]


def _rels(biases):
    # Distinct pairs: one unordered pair counts once in
    # confluence (judgment2 dedupe), so repeating D1->H4
    # minted a single piece however many copies were listed
    # and the majority fixtures below never voted.
    return [{"htf": htf, "ltf": ltf, "kind": "aligned",
             "evidence": {"bias_h": bias, "bias_l": bias}}
            for (htf, ltf), bias in zip(_PAIRS, biases)]


def _verdict(reads, **cand):
    base = {"direction": 1, "entry": 100.0, "stop": 90.0}
    base.update(cand)
    return verdict_from_structure(
        DecisionStructure(reads=reads), base)


TAKE_READS = [("displacement", 1, "x"), ("htf_bias", 1, "y")]


def test_confluence_majority_against_votes_against():
    rels = _rels([1, 1, -1, -1, -1, -1])
    out = _snapshot_confluence(rels, role_map=None, direction=1)
    assert out["direction"] == -1


def test_confluence_tie_no_vote():
    rels = _rels([1, 1, -1, -1])
    out = _snapshot_confluence(rels, role_map=None, direction=1)
    assert out["direction"] == 0


def test_confluence_majority_for_still_votes_for():
    rels = _rels([1, 1, 1, -1, -1])
    out = _snapshot_confluence(rels, role_map=None, direction=1)
    assert out["direction"] == 1


def test_nan_entry_abstains():
    v = _verdict(TAKE_READS, entry=float("nan"))
    assert v["decision"] == "abstain"


def test_inf_stop_abstains():
    v = _verdict(TAKE_READS, stop=float("inf"))
    assert v["decision"] == "abstain"


def test_stop_on_profit_side_abstains():
    v = _verdict(TAKE_READS, stop=110.0)
    assert v["decision"] == "abstain"
    v = _verdict([("displacement", -1, "x"),
                  ("htf_bias", -1, "y")],
                 direction=-1, stop=90.0)
    assert v["decision"] == "abstain"


def test_target_behind_entry_is_not_payoff():
    s = DecisionStructure(reads=TAKE_READS, target_level=95.0)
    v = verdict_from_structure(
        s, {"direction": 1, "entry": 100.0, "stop": 90.0})
    assert v["expected_r"] is None


def test_zero_direction_read_not_evidence():
    v = _verdict([("displacement", 1, "x"),
                  ("confluence", 0, "c")])
    assert v["decision"] == "abstain"


def test_duplicate_read_name_counts_once():
    v = _verdict([("displacement", 1, "x"),
                  ("displacement", 1, "x"),
                  ("htf_bias", -1, "y"),
                  ("tf_agreement", -1, "t")])
    # 1 for vs 2 against once deduped: fights direction.
    assert v["decision"] == "abstain"


def test_classify_outcome_nan_unclassed():
    assert classify_outcome(float("nan")) is None
    assert classify_outcome(float("inf")) is None
    assert classify_outcome(1.0) == "continuation"
    assert math.isfinite(1.0)
