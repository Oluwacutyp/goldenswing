"""Judge4a degenerate fail-closed audit (slice A).

NaN/inf/bool/string/huge/negative/empty/duplicate/aliasing/
forged aggregates must never manufacture take/trust/pass in
judgment, judgment_book, judgment_thesis,
judgment_validation or judgment_calibration.
"""
from __future__ import annotations

import copy
import json
from typing import ClassVar

import pytest

from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_book as JB
from goldenswing.execution import judgment_calibration as JC
from goldenswing.execution import judgment_thesis as JT
from goldenswing.execution import judgment_validation as JV

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
TAKE_READS = [("displacement", 1, "x"), ("htf_bias", 1, "y")]


def _verdict(reads=TAKE_READS, cand=None, **kw):
    return J.verdict_from_structure(
        J.DecisionStructure(reads=list(reads), **kw),
        cand or dict(CAND))


# ------------------------------------------------------------ judgment
@pytest.mark.parametrize("conf", [
    # Stated against-evidence in a junk shape was ignored.
    {"direction": 1, "score": 3, "pieces": ["a", "b", "c"],
     "against": "rel:x rel:y rel:z"},
    {"direction": 1, "score": 3, "pieces": ["a", "b", "c"],
     "against": [1, 2, 3]},
    {"direction": 1, "score": 3, "pieces": ["a", "b", "c"],
     "against": {"x": 1}},
    # One piece spelled three ways is one piece, not two/three.
    {"direction": 1, "score": 2, "pieces": ["a", " A "],
     "against": []},
    {"direction": 1, "score": 3,
     "pieces": ["a", "b", "c", ""],
     "against": []},
])
def test_confluence_junk_or_duplicate_pieces_never_vote(conf):
    assert J._confluence_votes(conf, 1) == 0


def test_confluence_duplicate_against_spellings_count_once():
    conf = {"direction": -1, "score": 0,
            "against": ["rel:a", " rel:a ", "REL:A"]}
    assert J._confluence_votes(conf, 1) == 0
    clean = {"direction": 1, "score": 2, "pieces": ["a", "b"],
             "against": ["rel:x"]}
    assert J._confluence_votes(clean, 1) == 1


def test_measure_string_numbers_are_absent_not_coerced():
    structure = J.measure_decision_structure(
        candidate=dict(CAND),
        evidence={"observed": {"stop_dist": "10",
                               "session_bucket": "london"},
                  "inferred": {"score_total": "72",
                               "floor": "50", "room_r": "2"}},
        context={"regime": "up/trend/normal/trend/london",
                 "adr_pct": "40"},
        decision={"floor_result": {"floor": "51",
                                   "total": "73"}})
    assert structure.asymmetry_total is None
    assert structure.asymmetry_floor is None
    assert structure.adr_pct is None
    verdict = J.evaluate_judgment(
        candidate=dict(CAND),
        decision={"floor_result": {"floor": "51",
                                   "total": "73"}},
        evidence={}, context={})
    assert verdict["floor_result"] == {"floor": None,
                                       "total": None}


def test_verdict_junk_structure_abstains():
    for junk in (None, {}, "junk", 42):
        out = J.verdict_from_structure(junk, dict(CAND))
        assert out["decision"] == "abstain"
    assert _verdict()["decision"] == "take"


def test_chart_reads_forged_objects_never_crash_or_alias():
    class Boom:
        def to_dict(self):
            raise RuntimeError("boom")

    class Junk:
        def to_dict(self):
            return {"x": object()}

    structure = J.DecisionStructure(
        reads=list(TAKE_READS),
        chart_reads={"H1": Boom(), "M5": Junk(),
                     "M1": {"bias": 1}})
    out = structure.to_dict()
    json.dumps(out)
    assert out["chart_reads"].get("M1") == {"bias": 1}
    measured = J.measure_decision_structure(
        candidate=dict(CAND), evidence={}, context={},
        reader={"chart_reads": {"H1": Boom()},
                "tf_agreement": {}, "confluence": {}})
    json.dumps(measured.to_dict())


def test_cyclic_journal_blocks_are_sanitised():
    situation = {"phase": "trend"}
    situation["self"] = situation
    out = _verdict(situation=situation)
    json.dumps(out)
    assert out["decision"] == "take"


# ------------------------------------------------------------ book
def _scen(sid, er=1.0, state="triggered", conf=0.9):
    return {"scenario_id": sid, "direction": 1, "state": state,
            "evidence_groups": [],
            "s1": {"decision": "take", "expected_r": er,
                   "confidence": conf, "reason": "r"}}


@pytest.mark.parametrize("state", ["invalidated", "expired",
                                   "closed", "", None, 42])
def test_book_dead_scenario_never_takes(state):
    pair = JB.judge_pair(_scen("a", 2.0, state), _scen("b", 1.0),
                         ts=1, situation_id="s",
                         cfg=JB.BookJudgmentConfig())
    assert pair["verdict"] == "abstain"
    lone = JB.judge_lone_triggered(
        _scen("a", 2.0, state), ts=1, situation_id="s",
        cfg=JB.BookJudgmentConfig())
    assert lone["verdict"] == "abstain"
    assert lone["take_scenario_id"] is None


def test_book_self_relationship_never_lone_takes():
    class Book:
        relationships: ClassVar = {"r": {"kind": "competing",
                               "a": "a", "b": "a"}}

        def live(self):
            return [_scen("a", 2.0)]

    records, extras = JB.evaluate_book(Book(), ts=1)
    assert all(r["verdict"] != "take" for r in records)
    assert extras["judgment"]["lone_taken"] == 0


def test_book_coverage_stamps_are_journalable():
    tracker = JB.CoverageTracker()
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    # Junk ts stamps journal as None, but the cycles still
    # need readable distinct identities: a cycle with NO
    # readable identity (ts and situation_id both junk) never
    # advances the window -- persistence cannot be proven
    # from junk cycles (judge5b fabricated-gap pin).
    records, strongest = [], None
    for i in range(3):
        records, strongest = tracker.observe(
            situation, [], ts=object(),
            situation_id=f"s{i}",
            cfg=JB.BookJudgmentConfig(coverage_window=3))
    json.dumps(records)
    json.dumps(strongest)
    assert records[0]["first_seen_ts"] is None
    assert records[0]["ts"] is None
    assert records[0]["situation_id"] == "s2"
    junk = JB.CoverageTracker()
    for _ in range(3):
        records, strongest = junk.observe(
            situation, [], ts=object(),
            situation_id={"x": [1]},
            cfg=JB.BookJudgmentConfig(coverage_window=3))
        assert records == [] and strongest is None


def test_book_junk_tracker_never_crashes_or_fabricates():
    class Book:
        relationships: ClassVar = {}

        def live(self):
            return [_scen("a", 2.0)]

    class Tracker:
        def observe(self, *a, **kw):
            return "junk", {"forged": True}

    records, extras = JB.evaluate_book(
        Book(), ts=1, situation={"per_tf": {}},
        tracker=Tracker())
    assert extras["judgment"]["lone_taken"] == 1
    assert all(isinstance(r, dict) for r in records)


# ------------------------------------------------------------ validation
def _judged(ts="2026-01-01T00:00:00", pb="p", dec="take"):
    return {"type": "judgment", "ts": ts, "playbook": pb,
            "intended_tf": {"junk": 1},
            "judgment": {"decision": dec, "expected_r": 1.0,
                         "confidence": 0.6,
                         "reason_category": {"junk": 1}},
            "gate_result": "refused",
            "gate_reason_code": ["junk"]}


def _recon(ts="2026-01-01T00:00:00", pb="p", r=1.0, move=10.0):
    return {"type": "judgment_reconciliation",
            "judged_ts": ts, "playbook": pb, "horizon_h": 4,
            "realized_r": r, "move": move, "entry": 3900.0,
            "direction": 1}


def test_validation_identical_duplicates_are_one_candidate():
    records = [_judged(), copy.deepcopy(_judged()), _recon()]
    pairs = JV.build_pairs(records)
    assert len(pairs) == 1
    assert pairs[0]["realized_r"] == 1.0
    json.dumps(pairs)
    assert pairs[0]["intended_tf"] is None
    assert pairs[0]["reason_category"] is None
    assert pairs[0]["gate_reason_code"] is None


def test_validation_segment_hit_and_exclusion_not_believed():
    seg = JV._segment_stats([{
        "realized_r": -1.0, "hit": True,
        "judgment_decision": "take", "gate": "executed",
        "confidence": 0.5, "expected_r": 1.0,
        "r_excluded": "degenerate_stop"}])
    assert seg["with_outcome"] == 0
    assert seg["judgment"]["take_n"] == 0
    assert seg["pending"] >= 0
    seg2 = JV._segment_stats([{
        "realized_r": -1.0, "hit": True,
        "judgment_decision": "take", "gate": "executed",
        "confidence": 0.5, "expected_r": 1.0}])
    assert seg2["judgment"]["take_hit_rate"] == 0.0


def test_validation_render_forged_ready_is_insufficient():
    result = JV.validate([])
    result["verdict"] = "ready_for_owner_decision"
    rendered = JV.render_markdown(result)
    assert "beat the gate stack" not in rendered
    assert "insufficient" in rendered.lower()
    result2 = JV.validate([])
    result2["evaluation"]["judgment"]["take_n"] = "999"
    assert "insufficient" in JV.render_markdown(
        result2).lower()


def test_gate_class_whitespace_and_case():
    assert JV.gate_class(
        {"gate_order_result": " Filled "}) == "executed"
    assert JV.gate_class(
        {"gate_result": " Accepted "}) == "executed"


# ------------------------------------------------------------ calibration
def _shadow(ts="2026-01-01T00:00:00", pb="p"):
    return {"type": "judgment", "ts": ts, "playbook": pb,
            "judgment": {
                "decision": "take", "expected_r": 1.0,
                "confidence": 0.6,
                "market_state": {"structure": "trend",
                                 "regime_direction": "up"},
                "scenarios": [
                    {"name": "continuation", "p": 0.5},
                    {"name": "reversal", "p": 0.3},
                    {"name": "chop", "p": 0.2}]}}


def test_calibration_duplicate_direction_first_wins():
    later = {**_recon(), "direction": -1}
    pairs = JC.build_calibration_pairs(
        [_shadow(), _recon(), later])
    assert len(pairs) == 1
    assert pairs[0]["direction"] == 1
    assert pairs[0]["rel_dir"] == "with_bias"
    dup = JC.build_calibration_pairs(
        [_shadow(), copy.deepcopy(_shadow()), _recon()])
    assert len(dup) == 1


def test_calibration_duplicate_scenario_names_void_probs():
    shadow = _shadow()
    shadow["judgment"]["scenarios"].append(
        {"name": "continuation", "p": 0.99})
    pairs = JC.build_calibration_pairs([shadow, _recon()])
    assert pairs[0]["scenarios"] == {}


def test_calibration_compact_sign_mismatch_excluded():
    pair = JC._compact_pair(
        _shadow(), {"realized_r": 1.0, "move": -10.0,
                    "entry": 3900.0, "direction": 1,
                    "hit": True})
    assert pair["realized_r"] is None
    assert pair["outcome"] is None
    assert pair["r_excluded"] == "sign_mismatch"
    assert pair["hit"] is None


def test_calibration_cycle_damaged_junk_and_aliasing():
    state = JC.new_state()
    window = {"x": [1]}
    out = JC.cycle(state, [_shadow(), _recon()],
                   damaged_lines="5", window=window,
                   bar=object(), run_id={"y": 1})
    assert out == []
    assert state["damaged_cycles"] == 1
    assert state["pairs"] == []

    state = JC.new_state()
    out = JC.cycle(state, [_shadow(), _recon()],
                   window=window, bar=object(),
                   run_id={"y": 1})
    window["x"].append(2)
    json.dumps(out)
    assert out[0]["window_meta"] == {"x": [1]}
    assert out[0]["bar"] is None
    assert out[0]["run_id"] is None


def test_provider_version_and_n_consistency():
    cal = {"cells": {"trend|with_bias": {
        "priors": {"continuation": 0.5, "reversal": 0.3,
                   "chop": 0.2},
        "eff_n": 50, "n": 2}}, "sub_cells": {}}
    provider = JC.PriorsProvider(
        calibration=cal, verdict={"verdict": "measured_wins"},
        mode="calibrated", version="v" * 10000)
    got = provider.for_cell("trend", "with_bias")
    # n < eff_n is impossible: raw count cannot be below the
    # episode-collapsed count.
    assert got["source"] == "stated"


# ------------------------------------------------------------ thesis
def _assessment(**over):
    a = JT.assess_market(context={
        "regime": "up/clean_trend/normal/expansion/london"})
    a.update(over)
    return a


def test_thesis_junk_smt_is_not_evidence():
    base = JT.assess_market(context={
        "regime": "up/trend/normal/trend/london"})
    junk = JT.assess_market(context={
        "regime": "up/trend/normal/trend/london",
        "smt": "hello world"})
    assert junk["evidence_quality"] == base["evidence_quality"]
    assert junk["analytical_confidence"] == \
        base["analytical_confidence"]


def test_thesis_candidate_geometry_degenerate_and_duplicates():
    assert JT._candidate_geometry({
        "direction": 1, "entry": 3900.0,
        "stop": 3899.9999999, "targets": [3920.0]}) is None
    assert JT._candidate_geometry({
        "direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0, 3920.0]}) is None
    plan = JT.build_plan(
        assessment=_assessment(),
        candidate={"direction": 1, "entry": 3900.0,
                   "stop": 3890.0,
                   "targets": [3950.0, 3910.0]})
    assert plan["target"] == 3910.0


def test_thesis_forged_assessment_why_and_inputs():
    a = _assessment()
    a["scenarios"][0]["why"] = ["x" * 100000] * 100
    assert JT.ThesisKeeper().update(a, ts=1700000000.0) == []
    a = _assessment()
    a["inputs"]["junk"] = {"deep": [1] * 1000}
    assert JT.ThesisKeeper().update(a, ts=1700000000.0) == []
    a = _assessment()
    a["inputs"]["adr_pct"] = "40"
    assert JT.ThesisKeeper().update(a, ts=1700000000.0) == []


def test_thesis_forged_active_never_crashes_or_flows():
    keeper = JT.ThesisKeeper()
    keeper.active = {"direction": 1, "children": []}
    assert keeper.gate_check(
        playbook="p", direction=1,
        entry=3900.0)["verdict"] == "independent"
    keeper.active = "junk"
    assert keeper.update(_assessment(), ts=1700000000.0) == []
    assert keeper.status()["active"] is False
    assert keeper.adopt_child(
        {"direction": 1, "entry": 3900.0, "stop": 3890.0},
        "p", 1700000000.0) is None


def test_thesis_restore_standing_forgery_rejected():
    keeper = JT.ThesisKeeper()
    keeper.update(
        _assessment(), ts=1700000000.0,
        candidate={"direction": 1, "entry": 3900.0,
                   "stop": 3890.0, "targets": [3920.0],
                   "playbook": "p"}, playbook="p")
    snap = keeper.snapshot()
    assert snap["active"] is not None
    JT.ThesisKeeper().restore(copy.deepcopy(snap))

    bad = copy.deepcopy(snap)
    bad["active"]["standing"] = {
        "scenarios": {"bullish": 0.9}, "winner": "bearish",
        "margin": "junk", "regime": {"x": 1}}
    bad["active"]["peak_p"] = 0.01
    bad["active"]["standing_p"] = 0.99
    with pytest.raises(JT.ThesisStateError):
        JT.ThesisKeeper().restore(bad)

    bad2 = copy.deepcopy(snap)
    child = copy.deepcopy(bad2["active"]["children"][0])
    bad2["active"]["children"].append(child)
    with pytest.raises(JT.ThesisStateError):
        JT.ThesisKeeper().restore(bad2)
