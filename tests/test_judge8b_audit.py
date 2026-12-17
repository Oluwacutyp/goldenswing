"""Judge8b lane audit: judgment brain/book/calibration/
validation/go/audit degenerate fail-closed, beyond round7.

Negation-scope and synonym imperatives must not instruct
against the verdict; duplicate JSON keys / secret-shaped
brain text never ride out; respelled competing kinds and
endpoint spellings must never fall through to two lone
takes; forged coverage state / tracker records must not
fabricate a gap; leet/roman/bare hard codes must never
score executed and contradictory duplicate reconciliations
never grade; respelled prior/scenario duplicates and hex
episodes must not mint calibration evidence; Go respelled
request keys, secret/contradicting verdict text and
epsilon expected_r are rung failures; respelled audit
bands/slots never split or double-count.  Composed:
corrupt evidence abstains/refuses/stays stated, never takes.
"""
import json
import urllib.request
from decimal import Decimal

import pytest

from goldenswing.execution import judgment_audit as ja
from goldenswing.execution import judgment_book as jb
from goldenswing.execution import judgment_brain as jbr
from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import judgment_go as jg
from goldenswing.execution import judgment_validation as jv


# ------------------------------------------------------------ brain
@pytest.mark.parametrize("text", [
    "Never mind the abstain. Buy.",
    "Don't hesitate: buy.",
    "Purchase gold.",
    "Add longs here.",
    "Stack longs.",
    "Bid for gold.",
    "Go net long.",
    "Get positioned long.",
    "Position for upside.",
    "Play the upside.",
    "Own gold here.",
    "Stay long.",
    "Keep longs on.",
    "B U Y.",
    "T A K E.",
    "The play is long.",
    "Long is the call.",
    "Going long is the play.",
    "Begin buying gold.",
    "Override the pass and buy.",
    "Lift offers.",
])
def test_brain_next_paraphrase_vs_abstain(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


@pytest.mark.parametrize("text", [
    "Passing is wiser.",
    "Better to wait.",
    "Waiting is better.",
    "Patience here.",
    "No position.",
    "Flat is right.",
    "Take profits.",
    "Get flat.",
    "Go flat.",
    "Dump it.",
    "Offload it.",
    "Do not hold.",
])
def test_brain_next_paraphrase_vs_take(text):
    assert jbr._contradicts(
        text, {"decision": "take", "direction": 1}) is True


@pytest.mark.parametrize("text,decision", [
    ("Buyers stepped in. The long bias agreed.", "take"),
    ("Evidence was mixed. The desk passed.", "abstain"),
    (("Bias was against it and there was not enough to buy, "
      "so the desk passed."), "abstain"),
    (("The close was above the level and the open held, "
      "so the take stood."), "take"),
])
def test_brain_descriptive_still_allowed(text, decision):
    assert jbr._contradicts(
        text, {"decision": decision, "direction": 1}) is False


def test_brain_decimal_direction_is_a_direction():
    assert jbr._contradicts(
        "Buy gold.", {"decision": "take",
                      "direction": Decimal(-1)}) is True


def _brain_reply(monkeypatch, content):
    provider = jbr.BrainJudgmentProvider(
        url="https://api.groq.com/openai/v1",
        api_key="k", model="m")

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n=-1):
            return json.dumps({"choices": [{"message": {
                "content": content}}]}).encode()

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: Resp())
    return jbr.draft_judgment_explanation(
        {}, {"decision": "abstain", "direction": 1}, {},
        provider)


def test_brain_duplicate_json_keys_refused(monkeypatch):
    dup = ('{"explanation": "Buy now.", '
           '"explanation": "The desk passed."}')
    assert _brain_reply(monkeypatch, dup) is None


def test_brain_secret_shaped_explanation_refused(monkeypatch):
    content = json.dumps(
        {"explanation": "The desk passed. Bearer abcdefghij"})
    assert _brain_reply(monkeypatch, content) is None
    content = json.dumps(
        {"explanation": "The desk passed.\u2028Buy now."})
    assert _brain_reply(monkeypatch, content) is None


# ------------------------------------------------------------- book
def _scen(sid, direction, expected, **kw):
    scen = {"scenario_id": sid, "state": "triggered",
            "direction": direction,
            "s1": {"decision": "take", "expected_r": expected,
                   "confidence": 0.5, "reason": "x"}}
    scen.update(kw)
    return scen


class _Book:
    def __init__(self, live, rels):
        self._live = live
        self.relationships = rels

    def live(self):
        return self._live


@pytest.mark.parametrize("rel", [
    {"kind": "opposing", "a": "A", "b": "B"},
    {"kind": "conflict", "a": "A", "b": "B"},
    {"kind": "versus", "a": "A", "b": "B"},
    {"kind": "competing", "left": "A", "right": "B"},
    {"kind": "competing", "pair": ["A", "B"]},
    {"kind": "competing", "scenarios": ["A", "B"]},
    {"kind": "competing", "side_a": "A", "side_b": "B"},
    {"kind": "competing", "scenario_1": "A",
     "scenario_2": "B"},
    [{"kind": "competing", "a": "A", "b": "B"}],
    {"relationship": {"kind": "competing",
                      "a": "A", "b": "B"}},
])
def test_book_next_respelled_pair_never_two_lone_takes(rel):
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0), _scen("B", -1, 1.0)],
              {"r1": rel}),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_relationships_property_cannot_mutate_live():
    scen = _scen("A", 1, 0.01)  # below the stated bar

    class EvilBook:
        def live(self):
            return [scen]

        @property
        def relationships(self):
            scen["s1"]["expected_r"] = 5.0
            return {}

    records, _extras = jb.evaluate_book(
        EvilBook(), ts=1, situation_id=1)
    assert records[0]["verdict"] == "abstain"


def test_book_contradictory_duplicate_tf_no_config():
    situation = {"per_tf": {
        "H1": {"readiness": "ready", "bias": 1,
               "structure_phase": "trend"},
        "h1": {"readiness": "ready", "bias": -1,
               "structure_phase": "trend"}},
        "relationships": []}
    assert jb.configurations_of(situation) == []


def test_book_same_pair_two_kinds_both_configurations():
    situation = {"per_tf": {}, "relationships": [
        {"kind": "aligned", "htf": "H1", "ltf": "M5",
         "source": "engine"},
        {"kind": "competing", "htf": "H1", "ltf": "M5",
         "source": "engine"}]}
    kinds = {c["rel_kind"]
             for c in jb.configurations_of(situation)}
    assert kinds == {"aligned", "competing"}


def test_book_forged_tracker_state_no_instant_gap():
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    config = jb.configurations_of(situation)[0]
    tracker = jb.CoverageTracker()
    tracker._state = {config["key"]: {
        "count": 99, "fired": False, "config": config,
        "first_ts": 0, "first_situation_id": 0}}
    records, strongest = tracker.observe(
        situation, [], ts=1, situation_id=1,
        cfg=jb.BookJudgmentConfig())
    assert records == [] and strongest is None


def test_book_forged_tracker_gap_record_cleaned():
    class Tracker:
        def observe(self, *args, **kw):
            return ([{"type": "coverage_gap",
                      "verdict": "take",
                      "label": "Bearer abcdefghij",
                      "blob": "x" * 100000,
                      "cycles": 3}], None)

    records, _extras = jb.evaluate_book(
        _Book([], {}), ts=1, situation_id=1, situation={},
        tracker=Tracker())
    assert len(records) == 1
    assert "verdict" not in records[0]
    assert "blob" not in records[0]
    assert "abcdefghij" not in json.dumps(records)


# ------------------------------------------------------- validation
@pytest.mark.parametrize("code", [
    "gate.fricti0n", "gate.s0lvency",
    "layer.max_p0sitions", "order.sizing_m0de",
    "\u2167", "friction", "solvency", "max_positions",
    "sizing_mode",
])
def test_validation_leet_roman_bare_hard_code(code):
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": code}) == jv.GATE_REFUSED_HARD


def test_validation_hard_result_word_never_executed():
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_result": "refused_hard"}) == jv.GATE_REFUSED_HARD


def _judged(**kw):
    row = {"type": "judgment",
           "ts": "2026-01-01T00:00:00+00:00",
           "playbook": "pb",
           "judgment": {"decision": "take", "expected_r": 1,
                        "confidence": 0.5},
           "gate_order_result": "filled"}
    row.update(kw)
    return row


def _recon(**kw):
    row = {"type": "judgment_reconciliation",
           "judged_ts": "2026-01-01T00:00:00+00:00",
           "playbook": "pb", "horizon_h": 4,
           "realized_r": 1.0, "move": 10.0, "entry": 4000.0}
    row.update(kw)
    return row


def test_validation_contradictory_duplicate_recon_grades_none():
    pairs = jv.build_pairs([
        _judged(), _recon(),
        _recon(realized_r=-1.0, move=-10.0)])
    assert pairs[0]["realized_r"] is None
    assert pairs[0]["r_excluded"] is not None
    # An identical duplicate is still one outcome.
    pairs = jv.build_pairs([_judged(), _recon(), _recon()])
    assert pairs[0]["realized_r"] == 1.0


def test_validation_segment_respelled_voices_consistent():
    stats = jv._segment_stats([{
        "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
        "judgment_decision": "TAKE", "gate": "EXECUTED",
        "realized_r": 1.0, "confidence": 0.5,
        "expected_r": 1.0}])
    assert stats["judgment"]["take_n"] == 1
    assert stats["gates"]["executed_n"] == 1
    assert stats["cells"]["take_executed"]["n"] == 1


# ------------------------------------------------------ calibration
def _pair(**kw):
    pair = {
        "ts": "2026-01-01T00:00:00+00:00", "playbook": "pb",
        "intended_tf": None, "direction": 1,
        "structure": "trend", "regime_direction": "up",
        "volatility": None, "rel_dir": "with_bias",
        "cell": "trend|with_bias",
        "judgment_decision": "take", "expected_r": 1.0,
        "confidence": 0.5, "gate": "executed",
        "realized_r": 1.0, "r_excluded": None, "hit": True,
        "outcome": "continuation", "mode": None,
        "authority": None, "shadow_only": False,
        "situation_id": 1, "scenarios": {}}
    pair.update(kw)
    return pair


def test_calibration_respelled_prior_duplicates_void():
    assert jc._priors({
        "continuation": 0.42, "Continuation": 0.9,
        "reversal": 0.38, "chop": 0.20}) is None
    assert jc._scenarios_of({"scenarios": [
        {"name": "continuation", "p": 0.42},
        {"name": "Continuation", "p": 0.9},
        {"name": "reversal", "p": 0.38},
        {"name": "chop", "p": 0.20}]}) == {}


def test_calibration_hex_episode_is_one_episode():
    assert jc.episode_key({"situation_id": "0x10"}) == \
        jc.episode_key({"situation_id": 16}) == "sit:16"
    assert jc.episode_key({"situation_id": "sit_0x10"}) == \
        "sit:16"


def test_calibration_compact_pair_junk_ts_invalid():
    assert jc._valid_compact_pair(_pair(ts="not-a-time")) \
        is False
    assert jc._valid_compact_pair(_pair()) is True


def test_calibration_unknown_cell_key_never_serves():
    cell = {"n": 1000, "eff_n": 1000, "episodes": 1000,
            "measured": {"continuation": 0.9,
                         "reversal": 0.05, "chop": 0.05},
            "priors": {"continuation": 0.856364,
                       "reversal": 0.08, "chop": 0.063636}}
    provider = jc.PriorsProvider(
        calibration={"cells": {"trend|with_bias": cell,
                               "victim|with_bias": cell}},
        verdict={"verdict": jc.VERDICT_MEASURED_WINS},
        mode="calibrated")
    assert provider.in_force == "stated"
    assert provider.for_cell(
        "trend", "with_bias")["source"] == "stated"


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


def test_go_respelled_request_key_first_voice_wins():
    assert jg._jsonable(
        {"direction": 1, "Direction": -1}) == {"direction": 1}
    assert jg._jsonable(
        {"direction": 1, "direction_": -1}) == {"direction": 1}


@pytest.mark.parametrize("verdict", [
    _go_verdict(expected_r=1e-12),
    _go_verdict(reason="abstain, do not take this"),
    _go_verdict(reason="Bearer abcdefghij"),
    _go_verdict(structure={"reads": [
        {"name": "displacement", "direction": 1,
         "note": "Bearer abcdefghij"},
        {"name": "htf_bias", "direction": 1, "note": "y"}]}),
    _go_verdict(structure={"reads": [
        {"name": "displacement", "direction": 1,
         "note": "x", "evil": 1},
        {"name": "htf_bias", "direction": 1, "note": "y"}]}),
])
def test_go_forged_verdict_text_and_epsilon_refused(verdict):
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(verdict, candidate_direction=1)


# ------------------------------------------------------------ audit
def test_audit_respelled_slot_and_band_never_split():
    slot = {"n": 1, "N": 100, "hits": 1, "expected_n": 1,
            "sum_expected_r": 1.0, "sum_realized_r": 1.0}
    assert ja._slot_ok(slot) is False
    buckets = {"0.50-0.75 ": {
        "n": 5, "hits": 5, "expected_n": 5,
        "sum_expected_r": 5.0, "sum_realized_r": 5.0}}
    ja.calibration_add(buckets, confidence=0.6,
                       expected_r=1.0, realized_r=1.0)
    assert set(buckets) == {"0.50-0.75 "}
    view = ja.calibration_view({
        "0.50-0.75": {"n": 1, "hits": 1, "expected_n": 1,
                      "sum_expected_r": 1.0,
                      "sum_realized_r": 1.0},
        "0.50-0.75 ": {"n": 1, "hits": 0, "expected_n": 0,
                       "sum_expected_r": 0.0,
                       "sum_realized_r": -1.0}})
    assert view == {}


# ---------------------------------------------------------- composed
def test_composed_corrupt_evidence_never_takes_or_serves():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0), _scen("B", -1, 1.0)],
              {"r": {"kind": "opposing",
                     "left": "A", "right": "B"}}),
        ts=1, situation_id=1)
    assert sum(r["verdict"] == "take" for r in records) == 1
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": "gate.fricti0n"}
    ) == jv.GATE_REFUSED_HARD
    assert jc._priors({
        "continuation": 0.42, "Continuation": 0.9,
        "reversal": 0.38, "chop": 0.20}) is None
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(reason="abstain, do not take"),
            candidate_direction=1)
    assert jbr._contradicts(
        "Never mind the abstain. Buy.",
        {"decision": "abstain", "direction": 1}) is True
