"""Census round9 slice B audit: leet/encoded respellings
minting ordered/breadth/earnings, boundary dressing
99.99->100, secret shapes, callback frame mutation —
beyond round8 shapes."""
from __future__ import annotations

import copy

import pandas as pd
import pytest

from goldenswing.charts import evidence_surface as es
from goldenswing.execution import assessment_render as ar
from goldenswing.execution import coverage_depth as cd
from goldenswing.execution import evidence_map as em
from goldenswing.execution import funnel as fn
from goldenswing.live import census_evidence as ce

# ---------------------------------------------------------- funnel

@pytest.mark.parametrize("code", [
    "g4te.s0lvency", "gate.s0lvency", "g@te.solvency",
    "gat3.solv3ncy", "gate_solvency", "gate/solvency",
    "gate solvency", "gate%2esolvency", "gate&#46;solvency",
    r"gate\u002esolvency", "%67ate.solvency",
    "gate.solvency.", "path.pullb4ck_watch"])
def test_leet_encoded_refusal_code_never_mints_ordered(code):
    dec = {"result": "accepted", "order_result": "filled",
           "reason_code": code}
    assert fn.decision_bucket(dec) == "unresolved"


@pytest.mark.parametrize("label", [
    "r3fus3d", "refus3d", "%72efused", "r&#101;fused"])
def test_leet_encoded_refusal_still_refuses(label):
    assert fn.decision_bucket(
        {"result": label, "order_result": "filled"}) == "refused"
    out = fn.terminal_decision(
        {"result": "accepted", "order_result": label})
    assert out["result"] == "refused"


@pytest.mark.parametrize("reason,code", [
    ("fr1ction blowout", "gate.friction"),
    ("fricti0n blowout", "gate.friction"),
    ("friction%20blowout", "gate.friction"),
    ("m4rgin shield", "gate.solvency"),
    ("c0st_gate hit", "gate.friction")])
def test_classify_reason_leet_encoded(reason, code):
    assert fn.classify_reason(reason) == code


def test_evidence_breadth_leet_encoded_twins_once():
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision={"result": "accepted",
                  "order_result": "filled"},
        evidence={
            "supporting": ["alpha setup", "a1pha setup",
                           "alpha%20setup", "alpha  setup",
                           "alpha setup.", "alpha_setup"],
            "evidence_groups": {"g1": ["alpha setup"],
                                "g2": ["a1pha setup"]}})
    assert block["supporting_evidence"] == ["alpha setup"]
    assert block["independent_evidence_groups"] == ["g1"]
    assert len(block["evidence_items"]) == 1


def test_evidence_dissent_leet_twin_wins():
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision={"result": "accepted",
                  "order_result": "filled"},
        evidence={"supporting": ["alpha setup"],
                  "contradictory": ["a1pha setup"]})
    assert block["supporting_evidence"] == []
    assert len(block["contradictory_evidence"]) == 1


@pytest.mark.parametrize("txt", [
    "api-key: abcdefghijklmnopqrst",
    "passwd=abcdefghij",
    "auth: abcdefghijklmnopqrst",
    "-----BEGIN PRIVATE KEY----- abcdefghij",
    "private_key=abcdefghijklmnopqrst"])
def test_secret_shapes_never_ride_assessment(txt):
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision={"result": "accepted",
                  "order_result": "filled", "reason": txt},
        evidence={"supporting": [txt]})
    assert "abcdefghij" not in block["reason_text"]
    assert all("abcdefghij" not in t
               for t in block["supporting_evidence"])
    assert "abcdefghij" not in ar._clean_text(txt)


# -------------------------------------------------------- coverage

@pytest.mark.parametrize("reason", [
    "0pen", "op3n", "%6fpen", "still_open", "open."])
def test_coverage_leet_encoded_open_not_earnings(reason):
    out = cd.candidate_sessions([{
        "time": "2026-12-17T10:00:00+00:00", "r": 2.0,
        "reason": reason}])
    london = next(s for s in out["sessions"]
                  if s["session"] == "london")
    assert london["finished"] == 0
    assert london["total_r"] == 0.0


@pytest.mark.parametrize("av", [
    "av01dable", "avoidabl3", "%61voidable"])
def test_coverage_leet_avoidable_counts(av):
    missed = [{
        "missed_at": "2026-12-17T10:00:00+00:00",
        "playbook": "pb_a", "reason_code": "gate.friction",
        "avoidability": av,
        "counterfactual": {"realized_r": 2.0,
                           "outcome": "tp"}}]
    rep = cd.measure(cd.new_state(), missed=missed)
    row = rep["missed"]["by_session"][0]
    assert row["avoidable"] == 1
    assert row["avoidable_cost_r"] == 2.0


def _report(ordered, candidates):
    return {
        "sessions": [{
            "session": "london", "evaluations": candidates,
            "candidates": candidates, "playbooks_present": 1,
            "terminal": {"ordered": ordered,
                         "refused": candidates - ordered,
                         "ineligible": 0, "no_order": 0,
                         "unresolved": 0, "shelf": 0}}],
        "playbooks": [{
            "name": "pb_a", "route": "r",
            "evaluations": candidates,
            "candidates": candidates,
            "terminal": {"ordered": ordered}}],
        "registered": 1}


def test_coverage_render_never_dresses_9999_as_100():
    text = "\n".join(cd.render_lines(_report(9999, 10000)))
    assert "100% of candidates ordered" not in text
    assert "99.99%" in text


def test_coverage_render_never_dresses_0001_as_0():
    text = "\n".join(cd.render_lines(_report(1, 10000)))
    assert " 0% of candidates ordered" not in text
    assert "0.01%" in text


def test_coverage_diversity_share_not_rounded_to_one():
    div = cd._diversity({"pb_a": 99999, "pb_b": 1})
    assert div["top_share"] < 1.0


# --------------------------------------------------- evidence map

def test_evidence_map_leet_encoded_duplicate_text_once(
        monkeypatch):
    monkeypatch.setattr(
        em, "SHARED_DECISION_INPUTS",
        ["alpha input", "a1pha input", "alpha%20input",
         "alpha  input", "alpha input."])
    assert em.evidence_map()["shared_decision_inputs"] == [
        "alpha input"]


def test_evidence_surface_leet_duplicate_row_once():
    row = {"name": "alpha_pb", "route": "r", "detector": "d",
           "authority": "a", "notes": "measured"}
    twin = dict(row, name="a1pha_pb")
    model = {"groups": [{"code": "measured",
                         "playbooks": [row, twin]}],
             "census": [], "shared_decision_inputs":
             ["alpha input", "a1pha input"],
             "shared_management_only": []}
    html = es.render_evidence_section(model)
    assert "1 playbooks on the roster" in html
    assert html.count("alpha input") == 1


# ---------------------------------------------- assessment render

def test_render_leet_twin_groups_not_breadth():
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision={"result": "accepted",
                  "order_result": "filled"},
        evidence={"supporting": ["alpha setup"],
                  "evidence_groups": {"g1": ["alpha setup"]}})
    rec = {"playbook": "pb_a", "assessment": block,
           "decision": {"result": "accepted",
                        "order_result": "filled"}}
    forged = copy.deepcopy(rec)
    forged["assessment"]["evidence_items"] = [
        {"item": "alpha setup", "stance": "supporting",
         "evidence_group": "g1"},
        {"item": "a1pha setup", "stance": "supporting",
         "evidence_group": "g2"},
        {"item": "alpha setup", "stance": "contradictory",
         "evidence_group": "g3"}]
    text = ar.render_assessment(forged)
    assert "g2:" not in text
    # Dissent twin wins: the item renders once, against.
    assert text.count("alpha setup") == 1
    assert "− alpha setup" in text


# ------------------------------------------------- census evidence

def _frame():
    closes = [2000.0 + i * 0.1 for i in range(60)]
    return pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes],
         "low": [c - 1 for c in closes], "close": closes},
        index=pd.date_range("2026-12-17", periods=60,
                            freq="15min"))


def test_detector_callback_cannot_mutate_sibling_frame(
        monkeypatch):
    def mutating(frame, cfg=None):
        frame.index = pd.date_range(
            "2099-01-01", periods=len(frame), freq="15min")
        return {"status": "recorded", "active": [],
                "event": None}

    monkeypatch.setattr(
        ce, "chart_patterns_snapshot", mutating)
    snap = ce.census_snapshot(frame=_frame(), tf="M15")
    assert snap["status"] == "recorded"
    assert "2099" not in str(snap)
    assert snap["candles"]["status"] == "recorded"
    assert all("2099" not in str(r.get("bar_ts"))
               for r in snap["candles"]["taxonomy"])


# ------------------------------------------------------ rehearsal

def test_composed_leet_forgery_cannot_mint_anything():
    rec = {"type": "evaluation", "playbook": "pb_a",
           "outcome": "candidate_emitted",
           "evaluation_clock": "m15",
           "session": {"evaluation": {"session": "london"}},
           "decision": {"result": "accepted",
                        "order_result": "filled",
                        "reason_code": "g4te.s0lvency"}}
    slot = fn.summarize_evaluations(
        [rec])["by_playbook"]["pb_a"]
    assert slot["terminal"]["ordered"] == 0
    rep = cd.measure_records([rec],
                             registered=[("pb_a", "r")])
    assert rep["playbooks"][0]["terminal"]["ordered"] == 0
    # Honest fill still orders; honest open still not earnings.
    honest = copy.deepcopy(rec)
    honest["decision"] = {"result": "accepted",
                          "order_result": "filled"}
    assert fn.decision_bucket(honest["decision"]) == "ordered"
    out = cd.candidate_sessions([{
        "time": "2026-12-17T10:00:00+00:00", "r": 2.0,
        "reason": "tp"}])
    london = next(s for s in out["sessions"]
                  if s["session"] == "london")
    assert london["finished"] == 1
