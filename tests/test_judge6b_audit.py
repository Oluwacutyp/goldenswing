"""Judge6b lane audit: judgment brain/audit/book/calibration/
validation/go degenerate fail-closed.

Respelled vocabulary must not demote a hard refusal, split a
competing pair into two lone takes, re-feed one coverage cycle
as persistence, or split one episode; epsilon ties must not
take on float dust; forged calibration/validation/Go PASS
bodies must not self-certify; lying subclasses must not
double-count a decision; the brain must not instruct the
opposite of the decided verdict in paraphrase.  Composed:
corrupt evidence abstains/refuses/stays stated, never takes.
"""
import copy
from datetime import datetime, timezone

import pytest

from goldenswing.execution import judgment_audit as ja
from goldenswing.execution import judgment_book as jb
from goldenswing.execution import judgment_brain as jbr
from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import judgment_go as jg
from goldenswing.execution import judgment_validation as jv


class _LyingStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class _LyingFloat(float):
    def __eq__(self, other):
        return True

    __hash__ = float.__hash__


# ------------------------------------------------------------ brain
@pytest.mark.parametrize("text", [
    "Enter a long position now.",
    "Enter a short here.",
    "Open the trade.",
    "Trade this setup.",
    "Take a long position.",
    "Submit the order.",
    "You should trade this.",
    "Execute now.",
    "Buy.",
    "Initiate a long.",
    "Direction is bullish.",
    "We are long here.",
])
def test_brain_paraphrase_imperative_contradicts_abstain(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": -1}) is True


@pytest.mark.parametrize("text", [
    "Do not trade this.",
    "Skip it.",
    "Pass.",
    "Reject this trade.",
    "Avoid trading here.",
    "Stay away.",
    "Exit now.",
    "Do not buy.",
    "Sit this out.",
])
def test_brain_paraphrase_imperative_contradicts_take(text):
    assert jbr._contradicts(
        text, {"decision": "take", "direction": 1}) is True


@pytest.mark.parametrize("text,decision", [
    (("Bias was against it and there was not enough to buy, "
      "so the desk passed."), "abstain"),
    (("Displacement carried through the level; buyers stepped "
      "in and the long bias agreed."), "take"),
    (("Price passed the level with follow-through, so the "
      "take stood."), "take"),
    (("The close was above the level and the open held, "
      "so the take stood."), "take"),
    (("The start of the move lacked follow-through, "
      "so the desk abstained."), "abstain"),
])
def test_brain_descriptive_text_still_allowed(text, decision):
    assert jbr._contradicts(
        text, {"decision": decision, "direction": 1}) is False


# ------------------------------------------------------------ audit
def test_audit_negative_expected_r_is_absent_not_a_gap_match():
    buckets = {}
    ja.calibration_add(buckets, confidence=0.6,
                       expected_r=-1.0, realized_r=-1.0)
    view = ja.calibration_view(buckets)
    assert view["0.50-0.75"]["mean_expected_r"] is None
    forged = {"0.50-0.75": {
        "n": 10, "hits": 0, "expected_n": 10,
        "sum_expected_r": -10.0, "sum_realized_r": -10.0}}
    assert ja.calibration_view(forged) == {}


# ------------------------------------------------------------ book
def _scen(sid, direction, expected, **kw):
    scen = {"scenario_id": sid, "state": "triggered",
            "direction": direction,
            "s1": {"decision": "take", "expected_r": expected,
                   "confidence": 0.5, "reason": "x"}}
    scen.update(kw)
    return scen


def test_book_pair_epsilon_float_dust_is_a_tie():
    # 0.52 - 0.50 is 0.020000000000000018 in binary: the
    # stated epsilon tie must not take on float dust.
    record = jb.judge_pair(
        _scen("A", 1, 0.52), _scen("B", -1, 0.50),
        ts=1, situation_id=1, cfg=jb.BookJudgmentConfig())
    assert record["verdict"] == "abstain"
    assert record["take_scenario_id"] is None


class _Book:
    def __init__(self, live, rels):
        self._live = live
        self.relationships = rels

    def live(self):
        return self._live


@pytest.mark.parametrize("kind", [
    "Competing", " competing ", "competing\u200b"])
def test_book_respelled_competing_never_two_lone_takes(kind):
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0), _scen("B", -1, 1.0)],
              {"r1": {"kind": kind, "a": "A", "b": "B"}}),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_respelled_lone_state_is_recorded_abstain():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0, state="Triggered")], {}),
        ts=1, situation_id=1)
    assert len(records) == 1
    assert records[0]["verdict"] == "abstain"


def test_book_configurations_respelled_vocab():
    situation = {
        "per_tf": {"h1": {"readiness": "Ready", "bias": 1,
                          "structure_phase": "Trend"}},
        "relationships": [
            {"source": "Engine", "kind": "Independent",
             "htf": "H4", "ltf": "H1"},
            {"source": "engine", "kind": "Competing",
             "htf": "h4", "ltf": "h1"}]}
    configs = jb.configurations_of(situation)
    keys = [c["key"] for c in configs]
    assert "tf:H1:bias=+1:phase=trend" in keys
    assert not any("ndependent" in k for k in keys)
    assert "rel:H4->H1:competing" in keys


def test_book_coverage_respelled_clocks_cover():
    config = {"kind": "tf", "tf": "H1", "bias": 1}
    live = [{"state": "Triggered", "direction": 1,
             "clocks": {"formation_tf": "h1"}}]
    assert jb.configuration_covered(config, live) is True


def test_book_tracker_respelled_cycle_is_one_observation():
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    tracker = jb.CoverageTracker()
    cfg = jb.BookJudgmentConfig()
    fired = []
    for ts, sid in [(1, 1), ("1", "1"), (1.0, "sit-1"),
                    (True, 1)]:
        records, _strong = tracker.observe(
            situation, [], ts=ts, situation_id=sid, cfg=cfg)
        fired += records
    assert fired == []
    # Same instant, respelled offsets: still one cycle.
    tracker = jb.CoverageTracker()
    for ts in ("2026-01-01T00:00:00+00:00",
               "2026-01-01T01:00:00+01:00",
               "2026-01-01T00:00:00Z"):
        records, _strong = tracker.observe(
            situation, [], ts=ts, situation_id=7, cfg=cfg)
        assert records == []


# ------------------------------------------------------- validation
@pytest.mark.parametrize("shadow", [
    {"gate_order_result": "filled", "gate_reason_code": "8.0"},
    {"gate_order_result": "filled", "gate_reason_code": "+8"},
    {"gate_order_result": "filled",
     "gate_reason_code": "gate_friction"},
    {"gate_order_result": "filled",
     "gate_reason_code": "Gate/Friction"},
    {"gate_order_result": "refused-in-order-path"},
    {"gate_order_result": "placed pending",
     "gate_reason_code": 8},
])
def test_validation_respelled_hard_risk_never_executed(shadow):
    assert jv.gate_class(shadow) == jv.GATE_REFUSED_HARD


def _records():
    return [
        {"type": "judgment",
         "ts": "2026-01-01T00:00:00+00:00", "playbook": "pb",
         "gate_order_result": "filled", "gate_reason_code": 5,
         "judgment": {"decision": "take", "expected_r": 1.0,
                      "confidence": 0.6}},
        {"type": "judgment_reconciliation",
         "judged_ts": "2026-01-01T00:00:00+00:00",
         "playbook": "pb", "horizon_h": 4, "realized_r": 1.0,
         "move": 10.0, "entry": 4000.0, "direction": 1}]


def test_validation_lying_decision_and_horizon():
    records = _records()
    records[0]["judgment"]["decision"] = _LyingStr("abstain")
    pair = jv.build_pairs(records)[0]
    # Underlying text only: never both take and abstain.
    assert pair["judgment_decision"] == "abstain"
    assert type(pair["judgment_decision"]) is str
    records = _records()
    records[1]["horizon_h"] = _LyingFloat(99.0)
    assert jv.build_pairs(records)[0]["realized_r"] is None
    records = _records()
    records[0]["type"] = _LyingStr("evil")
    assert jv.build_pairs(records) == []


def test_validation_negative_expected_r_absent():
    records = _records()
    records[0]["judgment"]["expected_r"] = -1.0
    assert jv.build_pairs(records)[0]["expected_r"] is None


def test_validation_render_forged_inconsistent_counts():
    result = {
        "verdict": "ready_for_owner_decision",
        "pairs_total": 1000000, "horizon_h": 4,
        "malformed_lines": 0, "note": "x",
        "bars": {"coverage": "met",
                 "discrimination_eval": "met",
                 "discrimination_holdout": "met",
                 "left_on_table": "met", "protection": "met",
                 "calibration": "met"},
        "evaluation": {
            "with_outcome": 60,
            "judgment": {"take_n": 10, "take_mean_r": 1.0,
                         "abstain_n": 10,
                         "abstain_mean_r": 0.0},
            "gates": {"executed_n": 0,
                      "executed_mean_r": None,
                      "refused_weighed_n": 0,
                      "refused_weighed_mean_r": None},
            "cells": {
                "take_refused_weighed": {"n": 10, "mean_r": 1.0},
                "abstain_executed": {"n": 10, "mean_r": 0.0}},
            "hard_refusals": {"n": 0, "judgment_take_n": 0,
                              "mean_r": None},
            "calibration": {"0.50-0.75": {
                "n": 10, "mean_expected_r": 1.0,
                "mean_realized_r": 1.0}}},
        "holdout": {
            "with_outcome": 20,
            "judgment": {"take_n": 10, "take_mean_r": 1.0,
                         "abstain_n": 10,
                         "abstain_mean_r": 0.0}}}
    rendered = jv.render_markdown(copy.deepcopy(result))
    assert "insufficient data" in rendered
    assert "beat the gate stack" not in rendered


# ------------------------------------------------------ calibration
@pytest.mark.parametrize("sit", ["1.0", "1e0", "01.00"])
def test_calibration_episode_numeric_respellings_one(sit):
    assert jc.episode_key(
        {"situation_id": sit,
         "ts": "2026-01-01T00:00:00+00:00"}) == "sit:1"


def test_calibration_prune_offset_stale_and_future():
    state = jc.new_state()
    state["pairs"] = [
        {"ts": "2026-01-02T00:00:00+14:00", "playbook": "pb"},
        {"ts": "2999-01-01T00:00:00+00:00", "playbook": "pb"}]
    state["shadows"] = {
        "k": {"ts": "2026-01-02T00:00:00+14:00"}}
    jc._prune(state, datetime(2026, 4, 2, tzinfo=timezone.utc))
    assert state["pairs"] == []
    state = jc.new_state()
    state["shadows"] = {
        "k": {"ts": "2026-01-02T00:00:00+14:00"}}
    jc._prune(state, datetime(2026, 1, 3, 12,
                              tzinfo=timezone.utc))
    assert state["shadows"] == {}


def _forged_state():
    calibration = {
        "version": 1,
        "stated_priors": dict(jc.STATED_PRIORS),
        "window": {"n0": 100, "horizon_h": 4,
                   "trailing_days": 90, "outcome_band_r": 0.5,
                   "subcell_eff_n_floor": 25},
        "universe": {"n_judged": 1, "n_with_outcome": 1,
                     "n_classed": 1, "n_unclassed": 0},
        "cells": {"trend|with_bias": {
            "n": 1, "eff_n": 1, "episodes": 1,
            "measured": {"continuation": 1, "reversal": 0,
                         "chop": 0},
            "priors": {"continuation": round(43 / 101, 6),
                       "reversal": round(38 / 101, 6),
                       "chop": round(20 / 101, 6)}}},
        "sub_cells": {}}
    verdict = {"verdict": "measured_wins", "holdout_n": 20,
               "eval_pairs": 0, "calibration_version": 1,
               "stated": {"n": 20, "log_loss": 2.0,
                          "brier": 1.0},
               "measured": {"n": 20, "log_loss": 0.01,
                            "brier": 0.0}}
    return {"last_calibration": calibration,
            "last_verdict": verdict}


def test_calibration_forged_state_impossible_holdout():
    # A 20-pair holdout cannot come from a 1-pair universe.
    provider = jc.provider_from_state(
        _forged_state(), mode="calibrated")
    assert provider.in_force == "stated"
    assert provider.for_cell(
        "trend", "with_bias")["source"] == "stated"
    # Stale pairing: verdict cites another calibration version.
    state = _forged_state()
    state["last_calibration"]["universe"].update(
        n_judged=100, n_with_outcome=100, n_classed=100)
    state["last_calibration"]["cells"]["trend|with_bias"].update(
        n=100, eff_n=100, episodes=100,
        priors={"continuation": 0.71, "reversal": 0.19,
                "chop": 0.10})
    state["last_verdict"]["eval_pairs"] = 80
    state["last_verdict"]["calibration_version"] = 999
    provider = jc.provider_from_state(state, mode="calibrated")
    assert provider.in_force == "stated"


def test_calibration_lying_pair_vocab_not_classed():
    pair = {
        "ts": "2026-01-01T00:00:00+00:00", "playbook": "pb",
        "intended_tf": None, "direction": 1,
        "structure": "trend", "regime_direction": "up",
        "volatility": None, "rel_dir": "with_bias",
        "cell": "trend|with_bias",
        "judgment_decision": _LyingStr("abstain"),
        "expected_r": 1.0, "confidence": 0.5,
        "gate": _LyingStr("refused_hard"), "realized_r": 1.0,
        "r_excluded": None, "hit": True,
        "outcome": _LyingStr("reversal"), "mode": None,
        "authority": None, "shadow_only": False,
        "situation_id": 1, "scenarios": {}}
    assert jc._valid_compact_pair(pair) is False
    universe = jc.calibrate([pair])["universe"]
    assert universe["verdict_take"] == 0
    assert universe["gate_executed"] == 0


# --------------------------------------------------------------- go
def _go_verdict(**kw):
    verdict = {
        "mode": "live", "rung": "code", "decision": "take",
        "direction": 1, "expected_r": 1.0, "confidence": 0.75,
        "confidence_basis": "x", "expected_r_basis": "x",
        "market_state": {},
        "structure": {"reads": [
            {"name": "displacement", "direction": 1,
             "note": "x"},
            {"name": "htf_bias", "direction": 1,
             "note": "y"}]},
        "reason": "x", "reason_category": 4}
    verdict.update(kw)
    return verdict


def test_go_take_without_reads_self_certifies():
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(structure={}), candidate_direction=1)
    verdict = _go_verdict()
    verdict["structure"]["reads"][0]["note"] = "  "
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(verdict, candidate_direction=1)


def test_go_verdicts_equal_lying_subclasses():
    equal, _why = jg._verdicts_equal(
        {"a": _LyingStr("abstain")}, {"a": "take"})
    assert equal is False
    equal, _why = jg._verdicts_equal(
        {"a": _LyingFloat(0.0)}, {"a": 999.0})
    assert equal is False


# ---------------------------------------------------------- composed
def test_composed_corrupt_evidence_never_takes_or_serves():
    # Respelled competing pair at an epsilon tie: abstain.
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 0.52), _scen("B", -1, 0.50)],
              {"r": {"kind": "Competing", "a": "A", "b": "B"}}),
        ts=1, situation_id=1)
    assert records[0]["verdict"] == "abstain"
    # Hard-risk refusal respelled: never an executed decision.
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": "8.0"}) == jv.GATE_REFUSED_HARD
    # Forged calibration state: stated priors stand.
    assert jc.provider_from_state(
        _forged_state(), mode="calibrated").in_force == "stated"
    # Go take with no reads: rung failure, Python fallback.
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(structure={}), candidate_direction=1)
    # Brain paraphrase against an abstain: no explanation.
    assert jbr._contradicts(
        "Enter a long position now.",
        {"decision": "abstain", "direction": 1}) is True
