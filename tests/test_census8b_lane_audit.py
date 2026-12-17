"""Census round8 slice B audit: respelled refusal codes minting
ordered, count/row contradictions, future stamps, forged
evidence breadth, lying containers — beyond round7 shapes."""
from __future__ import annotations

import copy

import pandas as pd
import pytest

from goldenswing.execution import coverage_depth as cd
from goldenswing.execution import evidence_map as em
from goldenswing.execution import funnel as fn
from goldenswing.execution import unregistered_reads as ur
from goldenswing.execution.census_reads import census_reads
from goldenswing.live import census_evidence as ce

BAR = "2026-12-17T10:00:00"


def _snap():
    def un(r):
        return {"status": "unavailable", "reason": r}
    return {
        "status": "recorded", "frame": "M15", "bar_ts": BAR,
        "chart_patterns": {"status": "recorded", "active": [],
                           "event": None},
        "premium_discount": un("no read"),
        "breaker_blocks": {"status": "recorded", "count": 0,
                           "freshest": []},
        "mitigation_blocks": un("no read"),
        "relative_strength": un("no read"),
        "candles": {"status": "recorded",
                    "engulfing": {"direction": 0},
                    "taxonomy": []}}


def _status(snap):
    return census_reads(snap, 1)[1]["status"]


# ---------------------------------------------------------- funnel

@pytest.mark.parametrize("code", [
    "Gate.Solvency", "gate\uff0esolvency",
    "gate\u200b.solvency", "gate.solvency\u0301",
    "g\u0430te.solvency", "ｇａｔｅ．ｓｏｌｖｅｎｃｙ",
    "gate.solvency ", 123, ["gate.solvency"]])
def test_respelled_refusal_code_never_mints_ordered(code):
    dec = {"result": "accepted", "order_result": "filled",
           "reason_code": code}
    assert fn.decision_bucket(dec) == "unresolved"


@pytest.mark.parametrize("eligible", ["false", "true", 0, 1,
                                      "no"])
def test_junk_eligibility_beside_fill_unresolved(eligible):
    dec = {"result": "accepted", "order_result": "filled",
           "execution_eligible": eligible}
    assert fn.decision_bucket(dec) == "unresolved"
    dec["execution_eligible"] = True
    assert fn.decision_bucket(dec) == "ordered"


@pytest.mark.parametrize("label", [
    "r\u0435fused", "ｒｅｆｕｓｅｄ", "refu\u200csed",
    "refused\u0301", "refus\u00aded", "refu\u2060sed"])
def test_respelled_refusal_still_refuses(label):
    assert fn.decision_bucket(
        {"result": label, "order_result": "filled"}) == "refused"
    out = fn.terminal_decision(
        {"result": "accepted", "order_result": label})
    assert out["result"] == "refused"


@pytest.mark.parametrize("reason", [
    "ｆｒｉｃｔｉｏｎ blowout", "fric\u200ction blowout",
    "fricti\u043en blowout", "friction\u0301 blowout"])
def test_classify_reason_respelled(reason):
    assert fn.classify_reason(reason) == "gate.friction"


def test_orders_map_never_counts_contradictory_fill():
    rec = {"type": "evaluation", "playbook": "pb_a",
           "outcome": "candidate_emitted",
           "evaluation_clock": "m15",
           "decision": {"result": "refused",
                        "order_result": "filled",
                        "reason_code": "gate.solvency"}}
    slot = fn.summarize_evaluations(
        [rec])["by_playbook"]["pb_a"]
    assert slot["terminal"]["refused"] == 1
    assert slot["orders"].get("filled", 0) == 0


def test_assessment_evidence_breadth_not_forged():
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision={"result": "accepted",
                  "order_result": "filled"},
        evidence={
            "supporting": ["alpha setup", "\u0430lpha setup"],
            "contradictory": ["alpha setup"],
            "evidence_groups": {"g1": ["alpha setup"],
                                "g2": ["not present"],
                                "g3": ["also absent"]},
            "provenance": {
                "evaluated_bar_ts": "2099-01-01T00:00:00"}},
        last_bar_ts="filled PASS")
    # Same item both stances: dissent wins, counted once.
    assert block["supporting_evidence"] == []
    assert block["contradictory_evidence"] == ["alpha setup"]
    assert block["independent_evidence_groups"] == ["g1"]
    assert all(i["source_bar_ts"] is None
               for i in block["evidence_items"])


def test_assessment_scenarios_and_floor_verdict_validated():
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision={
            "result": "accepted", "order_result": "filled",
            "floor_verdict": {"line": "PASS filled 999",
                              "verdict": "refused"},
            "competing_scenarios": [
                {"scenario": "up", "status": "live"},
                {"scenario": "up", "status": "live"}]})
    assert "floor_verdict" not in block
    assert len(block["competing_scenarios"]) == 1


def test_census_marker_ancient_taxonomy_unavailable():
    census = _snap()
    census["candles"]["taxonomy"] = [{
        "name": "hammer", "direction": 1, "bars_ago": 9,
        "bar_ts": "2020-01-01T10:00:00"}]
    marks = fn._census_markers(census)
    assert "unavailable" in marks["named_candlestick_taxonomy"]


def test_census_marker_future_stamp_not_recorded():
    census = _snap()
    census["bar_ts"] = "2099-01-01T10:00:00"
    marks = fn._census_markers(census)
    assert all(v.startswith("not_recorded")
               for v in marks.values())


# ----------------------------------------------------- census reads

def test_census_count_contradicting_rows_not_recorded():
    snap = _snap()
    snap["breaker_blocks"] = {"status": "recorded",
                              "count": 1000, "freshest": []}
    assert _status(snap) == "not_recorded"
    snap["breaker_blocks"]["count"] = 2
    assert _status(snap) == "not_recorded"


def test_census_future_bar_not_recorded():
    snap = _snap()
    snap["bar_ts"] = "2099-01-01T10:00:00"
    assert _status(snap) == "not_recorded"


def test_census_eq_must_be_range_midpoint():
    snap = _snap()
    snap["premium_discount"] = {
        "status": "recorded", "zone": "discount", "eq": 2099.0,
        "range_high": 2100.0, "range_low": 2000.0,
        "allowed_direction": 1}
    assert _status(snap) == "not_recorded"
    snap["premium_discount"]["eq"] = 2050.0
    assert _status(snap) == "recorded"


@pytest.mark.parametrize("twin", [
    "ｓｔａｔｕｓ", "sta\u0301tus", "sta\u2060tus",
    "st\u0430tus"])
def test_census_respelled_twin_key_not_recorded(twin):
    snap = _snap()
    snap[twin] = "not_recorded"
    assert _status(snap) == "not_recorded"


def test_census_lying_list_subclass_snapshot_once():
    row = {"kind": "double_top", "direction": -1,
           "status": "active", "neckline": 2000.0,
           "extreme": 2010.0, "target": 1990.0,
           "formed_bar_ts": "2026-12-17T09:00:00"}

    class EvilList(list):
        def __len__(self):
            return 0

        def __iter__(self):
            yield dict(row)
            yield dict(row)

    snap = _snap()
    active = EvilList()
    list.append(active, dict(row))  # one stored pattern
    snap["chart_patterns"] = {"status": "recorded",
                              "active": active, "event": None}
    # A lying container is junk evidence, never a recorded
    # read off either its stored or its claimed rows.
    assert _status(snap) == "not_recorded"


def test_census_ancient_taxonomy_stamp_not_recorded():
    snap = _snap()
    snap["candles"]["taxonomy"] = [{
        "name": "hammer", "direction": 1, "bars_ago": 9,
        "bar_index": 5, "bar_ts": "2020-01-01T10:00:00"}]
    assert _status(snap) == "not_recorded"


def test_census_unavailable_section_payload_not_recorded():
    snap = _snap()
    snap["chart_patterns"] = {
        "status": "unavailable", "reason": "no read",
        "active": [{"kind": "double_top", "direction": -1,
                    "status": "active"}]}
    assert _status(snap) == "not_recorded"
    snap = _snap()
    snap["relative_strength"] = {
        "status": "unavailable", "reason": "no read",
        "frame": "H1",
        "dollar": {"available": True, "trend": 1,
                   "percentile": 50.0, "ratio": 1.0},
        "silver": {"available": False, "trend": None,
                   "percentile": None, "ratio": None},
        "score": None}
    assert _status(snap) == "not_recorded"


# ------------------------------------------------- census evidence

def _frame(idx):
    n = len(idx)
    closes = [2000.0 + i * 0.1 for i in range(n)]
    return pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes],
         "low": [c - 1 for c in closes], "close": closes},
        index=idx)


def test_census_evidence_future_frame_unavailable():
    frame = _frame(pd.date_range("2099-01-01", periods=30,
                                 freq="15min"))
    snap = ce.census_snapshot(frame=frame, tf="M15")
    assert snap["status"] != "recorded"
    assert _status(snap) == "not_recorded"


def test_census_evidence_taxonomy_overflow_unavailable(
        monkeypatch):
    monkeypatch.setattr(
        ce, "detect_named_patterns",
        lambda frame, window=10: [
            {"name": "hammer", "direction": 1,
             "bar_index": 29, "bars_ago": 0}] * 600)
    frame = _frame(pd.date_range("2026-12-17", periods=30,
                                 freq="15min"))
    out = ce.candles_snapshot(frame)
    assert out["status"] == "unavailable"


def test_census_evidence_section_deep_copy():
    rows = [{"name": "hammer"}]
    out = ce._section(
        lambda: {"status": "recorded", "taxonomy": rows})
    rows.append({"name": "forged"})
    assert out["taxonomy"] == [{"name": "hammer"}]


# ------------------------------------------------------- coverage

@pytest.mark.parametrize("reason", [
    "\u043epen", "ｏｐｅｎ", "op\u200cen", "open\u0301"])
def test_coverage_respelled_open_not_earnings(reason):
    out = cd.candidate_sessions([{
        "time": "2026-12-17T10:00:00+00:00", "r": 2.0,
        "reason": reason}])
    london = next(s for s in out["sessions"]
                  if s["session"] == "london")
    assert london["finished"] == 0
    assert london["total_r"] == 0.0


def test_coverage_two_clocks_contradiction_unknown():
    out = cd.candidate_matrix([{
        "playbook": "pb_a",
        "time": "2026-12-17T10:00:00+00:00",
        "entry_time": "2026-12-17T20:00:00+00:00",
        "r": 1.0, "reason": "tp"}])
    unknown = next(s for s in out["sessions"]
                   if s["session"] == "unknown")
    assert unknown["candidates"] == 1


def test_coverage_missed_respelled_avoidable():
    missed = [{
        "missed_at": "2026-12-17T10:00:00+00:00",
        "playbook": "pb_a", "reason_code": "gate.friction",
        "avoidability": "\u0430voidable",
        "counterfactual": {"realized_r": 2.0,
                           "outcome": "tp"}}]
    rep = cd.measure(cd.new_state(), missed=missed)
    row = rep["missed"]["by_session"][0]
    assert row["avoidable"] == 1
    assert row["avoidable_cost_r"] == 2.0


def test_coverage_render_denominators_reconcile():
    report = {
        "sessions": [{
            "session": "london", "evaluations": 1,
            "candidates": 1, "playbooks_present": 999,
            "terminal": {"ordered": 1, "refused": 0,
                         "ineligible": 0, "no_order": 0,
                         "unresolved": 0, "shelf": 0}}],
        "playbooks": [{
            "name": "pb_a", "route": "r", "evaluations": 1,
            "candidates": 1, "terminal": {"ordered": 1}}],
        "registered": 999999,
        "diversity": {"by_playbook": {
            "total": 999, "top": "pb_a", "top_share": 0.5,
            "effective_n": 4.0}},
        "expectancy": {"by_risk_class": [{
            "name": "LOW", "expectancy": 5.0, "closed": 0}]},
        "blind_spots": [{
            "playbook": "invented_pb", "session": "asia",
            "kind": "fire_blind", "class": "statistical"}]}
    text = "\n".join(cd.render_lines(report))
    assert "999" not in text
    assert "invented_pb" not in text
    assert "+5.00R" not in text and "5.00" not in text


def test_coverage_diversity_contradicting_slots_none():
    state = cd.new_state()
    state["sessions"]["london"] = {
        "evaluations": 10, "outcomes": {"candidate_emitted": 10},
        "candidates": 10,
        "terminal": {"ordered": 10, "refused": 0,
                     "ineligible": 0, "no_order": 0,
                     "unresolved": 0, "shelf": 0},
        "refusals_by_code": {}, "playbooks": {"pb_a": 10},
        "sessions": {}}
    rep = cd.measure(state, registered=[("pb_a", "r")])
    assert rep["diversity"]["by_session"] is None
    assert rep["diversity"]["by_playbook"] is None


# ---------------------------------------------------- evidence map

def test_evidence_map_twin_junk_row_drops_identity(monkeypatch):
    class EvilStr(str):
        def __hash__(self):
            return hash("zzz")

    rows = {"pb_a": {"route": "r", "detector": "d",
                     "authority": "a", "notes": "n"}}
    rows[EvilStr("pb_a")] = "junk"
    monkeypatch.setattr(em, "PLAYBOOK_EVIDENCE", rows)
    assert "pb_a" not in em.evidence_map()["playbooks"]


def test_evidence_map_respelled_duplicate_text_once(
        monkeypatch):
    monkeypatch.setattr(
        em, "SHARED_DECISION_INPUTS",
        ["alpha input", "\u0430lpha input", "ａlpha input"])
    assert em.evidence_map()["shared_decision_inputs"] == [
        "alpha input"]


# ---------------------------------------------------- unregistered

def test_unregistered_future_frame_no_read():
    frame = _frame(pd.date_range("2099-01-01", periods=500,
                                 freq="15min"))
    assert ur._tail({"M15": frame}, "M15") is None


# ------------------------------------------------------ rehearsal

def test_composed_snapshot_reads_funnel_coverage():
    frame = _frame(pd.date_range("2026-12-17", periods=200,
                                 freq="15min"))
    snap = ce.census_snapshot(frame=frame, tf="M15")
    assert snap["status"] == "recorded"
    assert _status(copy.deepcopy(snap)) == "recorded"
    marks = fn._census_markers(copy.deepcopy(snap))
    assert any(v.startswith("recorded")
               for v in marks.values())
    # Forge a block count the rows do not carry: both the
    # judgment read and the marker must refuse it.
    forged = copy.deepcopy(snap)
    forged["breaker_blocks"] = {"status": "recorded",
                                "count": 60, "freshest": []}
    assert _status(forged) == "not_recorded"
    marks = fn._census_markers(forged)
    assert "unavailable" in marks["legacy_smc_block"]
    # A candidate refused under a respelled code never
    # reconciles as ordered in funnel or coverage.
    rec = {"type": "evaluation", "playbook": "pb_a",
           "outcome": "candidate_emitted",
           "evaluation_clock": "m15",
           "session": {"evaluation": {"session": "london"}},
           "decision": {"result": "accepted",
                        "order_result": "filled",
                        "reason_code": "Gate.Solvency"}}
    slot = fn.summarize_evaluations(
        [rec])["by_playbook"]["pb_a"]
    assert slot["terminal"]["ordered"] == 0
    rep = cd.measure_records([rec],
                             registered=[("pb_a", "r")])
    assert rep["playbooks"][0]["terminal"]["ordered"] == 0
    assert rep["playbooks"][0]["class"] != "ordered"
