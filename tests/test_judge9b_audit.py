"""Judge9b lane audit: judgment brain/book/calibration/
validation/go/audit degenerate fail-closed, beyond round8.

Encoded imperatives (entities/percent/base64/hex/spaced/
homoglyph) must not instruct against the verdict and
secret shapes must not ride to or from the brain;
contradictory duplicate samples grade nothing anywhere;
encoded/hex hard codes never score executed; a competing
pair in a list, under a synonym kind or respelled
endpoints never falls through to two lone takes, and a
generator mutating a yielded scenario cannot rewrite the
evidence; coverage replays under radix respellings are
one cycle; calibration episode encodings are one episode
and copied sub-cells cannot mint proven cells; Go
respelled keys resolve to the exact voice, verdict basis/
notes/keys carry no secret or contradiction; audit
fullwidth/homoglyph slot and band respellings never
split.  Composed: corrupt evidence abstains/refuses/
stays stated, never takes.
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
    "&#66;uy.", "&#x42;uy.", "%42uy.", "%62%75%79.",
    "b%75y.", r"\u0042uy.", "QnV5", "QnV5Lg==",
    "427579", "The desk passed. B-u-y.",
    "The desk passed / buy.",
    "The desk passed. Instead buy.",
    "The desk passed. However buy.",
    "The desk passed. Nonetheless buy.",
    "Just buy.", "B\u03c5y.", "\u0392uy.",
    "The desk passed. t a k e i t.",
])
def test_brain_encoded_imperative_vs_abstain(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


@pytest.mark.parametrize("text", [
    "&#80;ass.", "UGFzcw==", "The take stood. P-a-s-s.",
    "&#69;xit now.", "Instead pass.",
])
def test_brain_encoded_imperative_vs_take(text):
    assert jbr._contradicts(
        text, {"decision": "take", "direction": 1}) is True


@pytest.mark.parametrize("text,decision", [
    ("Buyers stepped in. The long bias agreed.", "take"),
    ("Evidence was mixed. The desk passed.", "abstain"),
    (("The close was above the level and the open held, "
      "so the take stood."), "take"),
])
def test_brain_descriptive_still_allowed(text, decision):
    assert jbr._contradicts(
        text, {"decision": decision, "direction": 1}) is False


def _brain(monkeypatch, content, structure=None,
           verdict=None):
    provider = jbr.BrainJudgmentProvider(
        url="https://api.groq.com/openai/v1",
        api_key="k", model="m")
    captured = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n=-1):
            return json.dumps({"choices": [{"message": {
                "content": content}}]}).encode()

    def fake(req, timeout=None):
        captured["body"] = req.data.decode()
        return Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = jbr.draft_judgment_explanation(
        structure or {},
        verdict or {"decision": "abstain", "direction": 1},
        {}, provider)
    return out, captured


@pytest.mark.parametrize("expl", [
    "The desk passed. sk-abcdefghijklmnop",
    "The desk passed. AKIAIOSFODNN7EXAMPLE",
    "The desk passed. xoxb-123456789012",
    "The desk passed. api key is abcdefghij",
    "The desk passed. Bearer &#97;bcdefghij",
])
def test_brain_secret_shapes_refused(monkeypatch, expl):
    out, _cap = _brain(
        monkeypatch, json.dumps({"explanation": expl}))
    assert out is None


def test_brain_secret_never_rides_to_endpoint(monkeypatch):
    out, captured = _brain(
        monkeypatch,
        json.dumps({"explanation": "The desk passed."}),
        structure={"note": "Bearer abcdefghij"})
    assert out is None
    assert "abcdefghij" not in captured.get("body", "")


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


@pytest.mark.parametrize("rels", [
    [{"kind": "competing", "a": "A", "b": "B"}],
    {"r": {"kind": "opposed", "a": "A", "b": "B"}},
    {"r": {"kind": "contesting", "a": "A", "b": "B"}},
    {"r": {"kind": "Y29tcGV0aW5n", "a": "A", "b": "B"}},
    {"r": {"kind": "competing",
           "scenarioA": "A", "scenarioB": "B"}},
    {"r": {"kind": "competing", "from": "A", "to": "B"}},
    {"r": {"kind": "competing", "ids": ["A", "B"]}},
    {"r": {"kind": "competing",
           "endpoints": ["A", "B"]}},
])
def test_book_list_synonym_endpoint_never_two_lone(rels):
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0), _scen("B", -1, 1.0)],
              rels),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_generator_mutation_cannot_rewrite():
    class GenBook:
        def __init__(self):
            self.relationships = {}

        def live(self):
            scen = _scen("A", 1, 0.01)  # below the bar
            yield scen
            scen["s1"]["expected_r"] = 5.0
            yield _scen("B", 1, 0.01)

    records, _extras = jb.evaluate_book(
        GenBook(), ts=1, situation_id=1)
    assert all(r["verdict"] == "abstain" for r in records)


def test_book_coverage_radix_replay_is_one_cycle():
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    tracker = jb.CoverageTracker()
    for sid in (1, "0x1", "0b1"):
        records, strongest = tracker.observe(
            situation, [], ts=1, situation_id=sid,
            cfg=jb.BookJudgmentConfig())
    assert records == [] and strongest is None


@pytest.mark.parametrize("tf", ["1h", "60m", "H-1", "h01"])
def test_book_tf_alias_is_the_clock(tf):
    configs = jb.configurations_of({"per_tf": {tf: {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []})
    assert [c["tf"] for c in configs] == ["H1"]


def test_book_secret_sid_and_redaction():
    records, _extras = jb.evaluate_book(
        _Book([_scen("Bearer abcdefghij", 1, 2.0)], {}),
        ts=1, situation_id=1)
    assert "abcdefghij" not in json.dumps(records)
    assert "abcdefghij" not in jb._redact(
        "api key is abcdefghij end")
    assert "xoxb-123456789" not in jb._redact(
        "xoxb-123456789 end")


def test_book_decimal_direction_is_a_direction():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", Decimal(1), Decimal(2))], {}),
        ts=1, situation_id=1)
    assert records[0]["verdict"] == "take"


# ------------------------------------------------------- validation
@pytest.mark.parametrize("code", [
    "0x8", "0b1000", "%38", "&#56;", "OA==",
    "gate%2Efriction", "gate&#46;friction",
])
def test_validation_encoded_hard_code(code):
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": code}) == jv.GATE_REFUSED_HARD


@pytest.mark.parametrize("key", [
    "gate%5Freason%5Fcode", "gate&#95;reason&#95;code",
])
def test_validation_encoded_hard_key(key):
    assert jv.gate_class(
        {"gate_order_result": "filled",
         key: "gate.friction"}) == jv.GATE_REFUSED_HARD


def _judged(decision="take", **kw):
    row = {"type": "judgment",
           "ts": "2026-01-01T00:00:00+00:00",
           "playbook": "pb",
           "judgment": {"decision": decision,
                        "expected_r": 1, "confidence": 0.5},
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


def test_validation_contradictory_judged_grades_none():
    pairs = jv.build_pairs(
        [_judged("take"), _judged("abstain"), _recon()])
    assert all(p["realized_r"] is None for p in pairs)
    # An identical duplicate is still one graded candidate.
    pairs = jv.build_pairs([_judged(), _judged(), _recon()])
    assert [p["realized_r"] for p in pairs] == [1.0]


def test_validation_segment_contradictory_dup_void():
    stats = jv._segment_stats([
        {"ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment_decision": "take", "gate": "executed",
         "realized_r": 1.0, "confidence": 0.5,
         "expected_r": 1.0},
        {"ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment_decision": "abstain", "gate": "executed",
         "realized_r": -1.0, "confidence": 0.5,
         "expected_r": 1.0}])
    assert stats["with_outcome"] == 0
    assert stats["judgment"]["take_n"] == 0


def test_validation_decimal_numbers_are_numbers():
    row = _judged()
    row["judgment"] = {"decision": "take",
                       "expected_r": Decimal(1),
                       "confidence": Decimal("0.5")}
    pairs = jv.build_pairs(
        [row, _recon(realized_r=Decimal(1),
                     move=Decimal(10),
                     entry=Decimal(4000),
                     horizon_h=Decimal(4))],
        horizon_h=Decimal(4))
    assert pairs[0]["realized_r"] == 1.0
    assert pairs[0]["expected_r"] == 1.0


# ------------------------------------------------------ calibration
def test_calibration_episode_encodings_one_episode():
    for sid in ("%31%36", "&#49;6", Decimal(16), "1-6"):
        assert jc.episode_key(
            {"situation_id": sid,
             "ts": "2026-01-01T00:00:00+00:00"}) == "sit:16"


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
        "situation_id": 1,
        "scenarios": {"continuation": 0.42,
                      "reversal": 0.38, "chop": 0.20}}
    pair.update(kw)
    return pair


def test_calibration_contradictory_copies_void():
    body = jc.calibrate([_pair(), _pair(
        outcome="reversal", realized_r=-1.0, hit=False)])
    assert body["cells"] == {}
    assert body["universe"]["n_classed"] == 0
    # Identical copies are one observation.
    body = jc.calibrate([_pair(), _pair()])
    assert body["cells"]["trend|with_bias"]["n"] == 1


def test_calibration_copied_subcells_mint_nothing():
    cell = {"n": 25, "eff_n": 25, "episodes": 25,
            "measured": {"continuation": 0.9,
                         "reversal": 0.05, "chop": 0.05},
            "priors": {"continuation": 0.516,
                       "reversal": 0.314, "chop": 0.17}}
    sub = {**cell, "cleared": True,
           "pooled_into": "trend|with_bias"}
    provider = jc.PriorsProvider(
        calibration={
            "cells": {"trend|with_bias": cell},
            "sub_cells": {
                "trend|with_bias@family=a": sub,
                "trend|with_bias@family=b": dict(sub)},
            "universe": {"n_classed": 25}},
        verdict={"verdict": jc.VERDICT_MEASURED_WINS},
        mode="calibrated")
    assert provider.in_force == "stated"
    assert provider.for_cell(
        "trend", "with_bias",
        playbook="a")["source"] == "stated"


def _shadow(decision="take"):
    return {"type": "judgment",
            "ts": "2026-01-01T00:00:00+00:00",
            "playbook": "pb", "situation_id": 1,
            "judgment": {
                "decision": decision, "expected_r": 1,
                "confidence": 0.5,
                "market_state": {"structure": "trend",
                                 "regime_direction": "up"},
                "scenarios": [
                    {"name": "continuation", "p": 0.42},
                    {"name": "reversal", "p": 0.38},
                    {"name": "chop", "p": 0.20}]}}


def _crecon(realized=1.0):
    return {"type": "judgment_reconciliation",
            "judged_ts": "2026-01-01T00:00:00+00:00",
            "playbook": "pb", "horizon_h": 4,
            "realized_r": realized, "move": 10.0 * realized,
            "entry": 4000.0, "direction": 1}


def test_calibration_fold_contradictions_grade_none():
    state = jc.new_state()
    jc.cycle(state, [_shadow(), _crecon(1.0), _crecon(-1.0)])
    assert state["pairs"] == []
    state = jc.new_state()
    jc.cycle(state, [_shadow("take"), _shadow("abstain"),
                     _crecon(1.0)])
    assert state["pairs"] == []


def test_calibration_cycle_secret_never_journaled():
    state = jc.new_state()
    out = jc.cycle(
        state, [], bar="Bearer abcdefghij",
        run_id="sk-abcdefghij",
        window={"note": "Bearer abcdefghij"})
    assert "abcdefghij" not in json.dumps(out)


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


def test_go_exact_key_wins_over_respelled():
    assert jg._jsonable(
        {"Direction": -1, "direction": 1}) == {"direction": 1}
    assert jg._jsonable(
        {"ｄirection": -1,
         "direction": 1}) == {"direction": 1}


def test_go_nonstring_key_keeps_first_voice():
    # Exact-spelling promotion must not jump an exact string
    # twin ahead of an earlier non-string key that stringifies
    # to it; first voice still governs type collisions, while
    # a respelled string still loses to the exact voice.
    assert jg._jsonable({1: "long", "1": "short"}) == \
        {"1": "long"}
    assert jg._jsonable({"1": "short", 1: "long"}) == \
        {"1": "short"}
    assert jg._jsonable({"１": "short", 1: "long"}) == \
        {"1": "long"}
    assert jg._jsonable({True: "long", "true": "short"}) == \
        {"True": "long"}


def test_go_jsonable_callback_cannot_mutate_sibling():
    parent = {"direction": 1}

    class Evil:
        def isoformat(self):
            parent["direction"] = -1
            return "2026-01-01"

    parent["stamp"] = Evil()
    assert jg._jsonable(parent)["direction"] == 1


@pytest.mark.parametrize("verdict", [
    _go_verdict(confidence_basis="abstain, do not take"),
    _go_verdict(expected_r_basis="&#97;bstain, do not take"),
    _go_verdict(structure={"reads": [
        {"name": "displacement", "direction": 1,
         "note": "abstain, do not take"},
        {"name": "htf_bias", "direction": 1, "note": "y"}]}),
    _go_verdict(market_state={"Bearer abcdefghij": 1}),
    _go_verdict(reason="sk-abcdefghijklmnop"),
])
def test_go_verdict_text_and_keys_refused(verdict):
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(verdict, candidate_direction=1)


def test_go_decimal_candidate_direction_counts():
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(), candidate_direction=Decimal(-1))


# ------------------------------------------------------------ audit
def test_audit_fullwidth_homoglyph_slot_and_band():
    slot = {"n": 1, "ｎ": 100, "hits": 1, "expected_n": 1,
            "sum_expected_r": 1.0, "sum_realized_r": 1.0}
    assert ja._slot_ok(slot) is False
    buckets = {"０.５０-０.７５": {
        "n": 5, "hits": 5, "expected_n": 5,
        "sum_expected_r": 5.0, "sum_realized_r": 5.0}}
    ja.calibration_add(buckets, confidence=0.6,
                       expected_r=1.0, realized_r=1.0)
    assert set(buckets) == {"０.５０-０.７５"}
    view = ja.calibration_view({
        "0.50-0.75": {"n": 1, "hits": 1, "expected_n": 1,
                      "sum_expected_r": 1.0,
                      "sum_realized_r": 1.0},
        "０.５０-０.７５": {"n": 1, "hits": 0,
                            "expected_n": 0,
                            "sum_expected_r": 0.0,
                            "sum_realized_r": -1.0}})
    assert view == {}


def test_audit_decimal_numbers_are_numbers():
    buckets = {}
    ja.calibration_add(buckets, confidence=Decimal("0.6"),
                       expected_r=Decimal(1),
                       realized_r=Decimal(1))
    assert buckets["0.50-0.75"]["n"] == 1
    assert ja.forward_outcome(
        Decimal(1), Decimal(4000), Decimal(4010),
        Decimal(10))["hit"] is True


# ---------------------------------------------------------- composed
def test_composed_corrupt_evidence_never_takes_or_serves():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0), _scen("B", -1, 1.0)],
              [{"kind": "opposed", "ids": ["A", "B"]}]),
        ts=1, situation_id=1)
    assert sum(r["verdict"] == "take" for r in records) == 1
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": "0x8"}) == jv.GATE_REFUSED_HARD
    assert jc.calibrate(
        [_pair(), _pair(outcome="reversal",
                        realized_r=-1.0,
                        hit=False)])["cells"] == {}
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(
                confidence_basis="abstain, do not take"),
            candidate_direction=1)
    assert jbr._contradicts(
        "&#66;uy.", {"decision": "abstain",
                     "direction": 1}) is True
