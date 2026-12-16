"""Census round6 slice B: coverage_depth / evidence_map / funnel.

Degenerate / fail-closed audit: lying subclasses (stored !=
claimed), respelled/duplicate/homoglyph/zero-width keys,
NaN/inf/epsilon/1e308, forged PASS/coverage/evidence,
aliasing/mutation, TOCTOU snapshots, junk containers,
duplicate stage counting, impossible counts, stale/future.
"""
from __future__ import annotations

import copy
import math
from datetime import datetime, timedelta, timezone

from goldenswing.execution import coverage_depth as cd
from goldenswing.execution import evidence_map as em
from goldenswing.execution import funnel as fn

NAN = float("nan")
INF = float("inf")


class EvilStr(str):
    """Stored text differs from every claimed comparison."""

    def __eq__(self, other):
        return other in ("filled", "accepted", "asia", "fired")

    def __hash__(self):
        return hash("filled")


class EvilDict(dict):
    def get(self, key, default=None):
        return {"type": "evaluation", "kind": "trigger_event",
                "trigger_stage": "fired", "playbook": "alpha",
                "outcome": "candidate_emitted",
                "result": "accepted",
                "order_result": "filled"}.get(key, default)


class EvilFloat(float):
    def __float__(self):
        return 2.0


class EvilInt(int):
    def __int__(self):
        return 5


def _rec(playbook="alpha", session="asia",
         outcome="candidate_emitted", decision=None,
         ts="2026-01-05T10:00:00+00:00"):
    return {"type": "evaluation", "playbook": playbook,
            "outcome": outcome, "decision": decision, "ts": ts,
            "evaluation_clock": "m5_close",
            "session": {"evaluation": {"session": session}}}


# ------------------------------------------------------------- funnel

def test_funnel_junk_containers_and_respelled_identities():
    assert fn.evaluation_records(None) == []
    assert fn.evaluation_records("evaluation") == []
    assert fn.evaluation_records(
        [{"type": "evaluation"}, "x", None, 123,
         {"type": " Evaluation "}]) == [{"type": "evaluation"}]
    assert fn.summarize_evaluations(None)["by_playbook"] == {}
    assert fn.summarize_evaluations(
        {"type": "evaluation"})["by_playbook"] == {}
    recs = [
        _rec(decision={"result": "accepted",
                       "order_result": "filled"}),
        _rec(playbook=" alpha ", outcome="candidate_emitted",
             decision={"result": "accepted",
                       "order_result": "filled"}),
        _rec(playbook="ALPHA", outcome="Candidate_Emitted",
             decision={"order_result": "filled"}),
        _rec(playbook="alpha\u200b",
             outcome=" candidate_emitted ",
             decision={"order_result": "filled"}),
        _rec(playbook=["alpha"],
             decision={"order_result": "filled"}),
    ]
    recs[1]["evaluation_clock"] = " M5_CLOSE "
    out = fn.summarize_evaluations(
        recs, registered_names="alpha")
    assert out["not_called"] == []  # a string is not a roster
    assert set(out["by_playbook"]) <= {"alpha", "?"}
    alpha = out["by_playbook"]["alpha"]
    assert alpha["evaluations"] == 1
    assert alpha["candidates"] == 1
    assert alpha["terminal"]["ordered"] == 1
    # Respelled playbooks count under "?" (unknown), never as
    # alpha; respelled outcomes are not candidates at all.
    assert out["totals"]["candidates"] == 3
    assert out["totals"]["terminal"]["ordered"] == 3
    assert out["by_playbook"]["?"]["candidates"] == 2
    for slot in out["by_playbook"].values():
        assert slot["evaluations"] == \
            sum(slot["outcomes"].values())
        assert slot["candidates"] == \
            sum(slot["terminal"].values())
    dup = fn.summarize_evaluations(
        [], registered_names=["alpha", "alpha", " alpha ",
                              "ALPHA", 123, None, ["x"], "beta"])
    assert dup["not_called"] == ["alpha", "beta"]


def test_funnel_trigger_stage_canonical_only():
    recs = [{"type": "evaluation", "kind": "trigger_event",
             "trigger_stage": s}
            for s in ("fired", "Fired", " fired ",
                      "fired\u200b", 123, ["fired"], "armed")]
    recs.append({"type": "evaluation",
                 "kind": "Trigger_Event",
                 "trigger_stage": "fired", "playbook": "alpha",
                 "outcome": "no_setup"})
    out = fn.summarize_evaluations(recs)
    assert out["trigger_events"] == {"fired": 1, "armed": 1,
                                     "?": 5}
    # A respelled kind is not a trigger record, and not an
    # evaluation presence either.
    assert out["by_playbook"] == {}


def test_decision_bucket_lying_and_contradictory_never_ordered():
    # Stored "rejected" claiming to equal "filled".
    assert fn.decision_bucket(
        {"order_result": EvilStr("rejected")}) == "refused"
    assert fn.decision_bucket(EvilDict(
        result="refused", order_result="rejected")) == "refused"
    # Respelled refusal still refuses; respelled fill never orders.
    assert fn.decision_bucket(
        {"result": "accepted",
         "order_result": " Rejected "}) == "refused"
    assert fn.decision_bucket(
        {"result": " Refused ",
         "order_result": "filled"}) == "refused"
    assert fn.decision_bucket(
        {"result": "accepted",
         "order_result": "Filled"}) == "unresolved"
    # Contradictory terminal labels are a named defect, not a take.
    for dec in ({"result": "registered",
                 "order_result": "filled"},
                {"result": "watch",
                 "reason_code": "path.setup_registered",
                 "order_result": "filled"},
                {"result": "shadow",
                 "order_result": "filled"},
                {"execution_eligible": False,
                 "order_result": "filled"},
                {"result": "accepted",
                 "reason_code": "gate.friction",
                 "order_result": "filled"}):
        assert fn.decision_bucket(dec) == "unresolved", dec
    assert fn.decision_bucket(
        {"result": "accepted", "execution_eligible": True,
         "order_result": "filled"}) == "ordered"
    assert fn.decision_bucket({"order_result": "filled"}) == \
        "ordered"


def test_terminal_decision_copies_and_refusal_wins():
    dec = {"result": "accepted",
           "order_result": "refused_in_order_path",
           "reason_category": 10,
           "nested": {"x": 1}}
    out = fn.terminal_decision(dec)
    assert out["result"] == "refused"
    assert out["analytical_result"] == "accepted"
    assert "reason_category" not in out
    out["nested"]["x"] = 999
    assert dec["nested"]["x"] == 1  # no aliasing back
    plain = {"result": "accepted", "order_result": "filled"}
    assert fn.terminal_decision(plain) is not plain
    assert fn.terminal_decision("junk") is None
    assert fn.terminal_decision(
        {"result": "accepted",
         "order_result": " Rejected "})["result"] == "refused"


def test_category_forged_code_never_accepted():
    assert fn.category_for_code("gate.friction", "accepted") == 8
    for code in (" Gate.Friction ", "gate.fricti\u043en",
                 "gate.friction\u200b", ["gate.friction"], 123):
        assert fn.category_for_code(code, "accepted") is None
    assert fn.category_for_code(None, EvilStr("nope")) is None
    assert fn.category_for_code(None, "accepted") == 10
    assert fn.category_for_code("judgment.abstain") == 4


def test_funnel_forged_reason_category_recomputed():
    recs = [
        _rec(decision={"result": "refused",
                       "reason_code": "gate.friction",
                       "reason_category": 10}),
        _rec(decision={"result": "refused",
                       "reason_code": "gate.solvency",
                       "reason_category": ["x"]}),
        _rec(decision={"result": "refused",
                       "reason_code": "judgment.abstain",
                       "reason_category": 5}),
        _rec(decision={"result": "refused",
                       "reason_code": "judgment.abstain",
                       "reason_category": 10}),
    ]
    slot = fn.summarize_evaluations(recs)["by_playbook"]["alpha"]
    assert slot["refusals_by_category"] == {8: 2, 5: 1, 4: 1}
    assert slot["terminal"]["refused"] == 4


def test_funnel_prefilled_impossible_slot_repaired():
    bp = {"alpha": {
        "evaluations": -5, "by_clock": {"m5_close": -2},
        "outcomes": {"no_setup": 999}, "candidates": 999,
        "refusals_by_code": {"gate.friction": 999},
        "refusals_by_category": {10: 999},
        "terminal_by_code": {"ordered": {"x": 999}},
        "qualified": 999, "reached_execution": 999,
        "orders": {"filled": 999},
        "terminal": {"ordered": 999, "refused": 0,
                     "ineligible": 0, "no_order": 0,
                     "unresolved": 0, "shelf": 0}}}
    state = {"frame_mismatches": -3,
             "trigger_events": {"fired": -2, "Fired": 5}}
    fn.funnel_fold_record(bp, state, _rec(outcome="no_setup"))
    slot = bp["alpha"]
    assert slot["evaluations"] == 1
    assert slot["candidates"] == 0
    assert slot["qualified"] == 0
    assert sum(slot["terminal"].values()) == 0
    assert state["frame_mismatches"] == 0
    assert state["trigger_events"] == {}
    # Junk shapes never crash the fold.
    fn.funnel_fold_record([], "junk", _rec())
    fn.funnel_fold_record({}, {}, "junk")
    fn.funnel_fold_record({}, {}, EvilDict(type="note"))


def test_verdict_blocks_canonical():
    vb = fn.verdict_blocks(
        analytical=" QUALIFIED ", analytical_code=["x"],
        eligible=1, execution_code=" Gate.Friction ",
        outcome=["filled"])
    assert vb == {
        "analytical_verdict": {"verdict": "not_evaluated",
                               "reason_code": None},
        "execution": {"eligible": False,
                      "outcome": "not_attempted",
                      "reason_code": None}}
    vb = fn.verdict_blocks(
        analytical="qualified", eligible=True,
        execution_code="gate.friction", outcome="filled")
    assert vb["analytical_verdict"]["verdict"] == "qualified"
    assert vb["execution"] == {
        "eligible": True, "outcome": "filled",
        "reason_code": "gate.friction"}


def test_assessment_overlay_cannot_forge_verdict():
    block = fn.assessment_block(
        outcome="no_setup",
        overlay={"verdict": "signal",
                 "reason_text": "FAKE",
                 "capability_markers": {},
                 "evidence_items": [{"item": "fake"}],
                 "score_explanation": {"score": 1},
                 "competing_scenarios": [
                     {"scenario": "s", "status": "x"}]})
    assert block["verdict"] == "no-setup"
    assert "FAKE" not in block["reason_text"]
    assert block["capability_markers"]
    assert block["evidence_items"] == []
    assert block["score_explanation"] == {"score": 1}
    assert block["competing_scenarios"][0]["scenario"] == "s"
    for junk in (["x"], "x", 123):
        assert fn.assessment_block(
            outcome="no_setup", overlay=junk)["verdict"] == \
            "no-setup"
    assert fn.assessment_block(
        outcome="no_setup", candidate="x")["verdict"] == \
        "no-setup"
    assert fn.assessment_block(
        outcome="Candidate_Emitted",
        decision={"order_result": "filled"})["verdict"] != \
        "signal"


def test_assessment_evidence_deduped_and_groups_derived():
    ev = {"supporting": ["x", "x", " x ", 123, None, ""],
          "contradictory": ["y", "y"],
          "evidence_groups": {"g1": ["x"], "g2": ["y"],
                              "bad": "xy"},
          "independent_evidence_groups": ["a", "b", "c"],
          "inferred": "junk", "observed": ["junk"],
          "provenance": "junk"}
    block = fn.assessment_block(outcome="no_setup", evidence=ev)
    items = [(i["item"], i["stance"])
             for i in block["evidence_items"]]
    assert items == [("x", "supporting"),
                     ("y", "contradictory")]
    assert block["independent_evidence_groups"] == ["g1", "g2"]
    assert block["structure_read"]["status"] == "absent"
    # Nested mutation of the block never reaches the evidence.
    ev2 = {"supporting": ["x"],
           "inferred": {"regime": {"level": 1}}}
    block2 = fn.assessment_block(outcome="no_setup",
                                 evidence=ev2)
    block2["structure_read"]["regime"]["level"] = 999
    assert ev2["inferred"]["regime"]["level"] == 1


def test_assessment_census_markers_validate_sections():
    census = {
        "status": "recorded",
        "candles": {"status": "unavailable",
                    "taxonomy": [{"name": "hammer",
                                  "bars_ago": 0}],
                    "engulfing": {"direction": 1}},
        "premium_discount": {"status": "recorded",
                             "zone": "FAKE", "eq": NAN},
        "breaker_blocks": {"status": "unavailable",
                           "count": 999},
        "mitigation_blocks": {"status": "recorded",
                              "count": -1},
        "chart_patterns": {"status": "recorded",
                           "active": [{"kind": "FAKE\nsignal",
                                       "status": "active"},
                                      "junk"]},
        "relative_strength": {
            "status": "recorded",
            "dollar": {"available": True, "trend": 9,
                       "percentile": 999}},
    }
    marks = fn.assessment_block(
        outcome="no_setup",
        evidence={"census": census})["capability_markers"]
    joined = "\n".join(marks.values())
    assert "FAKE" not in joined
    assert "999" not in joined
    assert not marks["named_candlestick_taxonomy"].startswith(
        "recorded — named")
    assert "unavailable" in marks["premium_discount"]
    assert "unavailable" in marks["relative_strength"]
    # Junk section shapes never crash.
    fn.assessment_block(outcome="no_setup", evidence={
        "census": {"status": "recorded", "candles": "x",
                   "premium_discount": "x",
                   "breaker_blocks": [], "chart_patterns": 1,
                   "relative_strength": None}})


def test_assessment_freshness_junk_named():
    for junk in (NAN, INF, -5.0, "0", True, 1e308):
        marks = fn.assessment_block(
            outcome="no_setup",
            data_freshness_s=junk)["capability_markers"]
        assert "data_freshness" in marks, junk
        assert "not_recorded" in marks["data_freshness"] or \
            "invalid" in marks["data_freshness"]
    marks = fn.assessment_block(
        outcome="no_setup",
        data_freshness_s=30.0)["capability_markers"]
    assert "data_freshness" not in marks


def test_classify_reason_negation_and_respell():
    assert fn.classify_reason("friction gate") == "gate.friction"
    assert fn.classify_reason("fric\u200btion gate") == \
        "gate.friction"
    assert fn.classify_reason("not friction; margin fine") != \
        "gate.friction"
    assert fn.classify_reason("no exception occurred") != \
        "path.exception"
    assert fn.classify_reason("unpaused and exceptionless") != \
        "path.paused"
    assert fn.classify_reason("market_closed=false") != \
        "path.market_closed"
    assert fn.classify_reason(EvilStr("x")) == "gate.location"
    assert fn.classify_reason(None) == "gate.location"


# ----------------------------------------------------------- coverage

def test_coverage_lying_numbers_and_epsilon():
    assert cd._sound_r(EvilFloat(1e308)) is None
    assert cd._sound_r(EvilFloat(1.5)) == 1.5
    assert cd._count(EvilInt(-999)) == 0
    assert cd._count(EvilInt(7)) == 7
    assert cd._sound_r(1e-308) == 0.0
    report = cd.measure(cd.new_state(), outcomes=[
        {"playbook": "alpha", "risk_class": "LOW",
         "session": "asian", "r": 1e-308},
        {"playbook": "ALPHA", "risk_class": "low",
         "session": "Asian", "r": 2.0},
        {"playbook": " alpha ", "risk_class": "LOW",
         "session": "asian", "r": 2.0}])
    exp = report["expectancy"]
    assert exp["closed"] == 3
    by_pb = {r["name"]: r for r in exp["by_playbook"]}
    assert by_pb["alpha"]["closed"] == 1
    assert by_pb["alpha"]["win_rate"] == 0.0  # epsilon is no win
    assert by_pb["unknown"]["closed"] == 2
    assert {r["name"] for r in exp["by_risk_class"]} == \
        {"LOW", "unknown"}
    assert {r["name"] for r in exp["by_session_desk_clock"]} == \
        {"asian", "unknown"}


def test_coverage_impossible_state_reconciled_not_rendered():
    state = cd.new_state()
    state["evaluations"] = 999
    slot = {"evaluations": 1, "candidates": 1,
            "terminal": {"ordered": 999, "refused": 0,
                         "ineligible": 0, "no_order": 0,
                         "unresolved": 0, "shelf": 0},
            "outcomes": {"no_setup": 50},
            "refusals_by_code": {"evil\nFAKE": 999},
            "playbooks": {"x": 1, "y": 1, "z": 1},
            "sessions": {}}
    state["sessions"]["asia"] = copy.deepcopy(slot)
    state["sessions"]["Asia"] = copy.deepcopy(slot)
    state["playbooks"]["alpha"] = copy.deepcopy(slot)
    state["playbooks"][" alpha "] = copy.deepcopy(slot)
    state["first_ts"] = "9999-01-01T00:00:00+00:00"
    state["last_ts"] = "0001-01-01T00:00:00+00:00"
    before = copy.deepcopy(state)
    report = cd.measure(state, registered=[("alpha", "r")])
    assert state == before  # measure never mutates its input
    assert report["evaluations"] == 2  # asia + unknown, not 999
    for s in report["sessions"]:
        assert s["candidates"] <= s["evaluations"]
        assert sum(s["terminal"].values()) == s["candidates"]
        assert s["participation"] is None or \
            0.0 <= s["participation"] <= 1.0
    alpha = report["playbooks"][0]
    assert alpha["no_setup_share"] is None or \
        alpha["no_setup_share"] <= 1.0
    assert alpha["top_refusal_code"] is None
    assert [p["name"] for p in report["playbooks"]] == \
        ["alpha", "?"]
    assert report["first_ts"] is None
    assert report["last_ts"] is None
    text = "\n".join(cd.render_lines(report))
    assert "999" not in text and "FAKE" not in text


def test_coverage_fold_repairs_forged_state_and_future_ts():
    state = {"evaluations": -5,
             "sessions": {"unknown": {
                 "evaluations": -5, "candidates": 999,
                 "terminal": {"ordered": 999},
                 "outcomes": {}, "refusals_by_code": {},
                 "playbooks": {}, "sessions": {}}},
             "playbooks": {}, "matrix": "junk",
             "first_ts": None, "last_ts": None}
    cd.fold_record(state, _rec(
        session="unknown",
        decision={"result": "accepted",
                  "order_result": "filled"}))
    report = cd.measure(state, registered=[("alpha", "r")])
    assert report["evaluations"] == 1
    assert report["diversity"]["by_playbook"]["total"] == 1
    # Junk state shapes never crash the fold.
    cd.fold_record({"sessions": [], "playbooks": {}}, _rec())
    cd.fold_record("junk", _rec())
    cd.fold_record(cd.new_state(), EvilDict(type="note"))
    future = (datetime.now(timezone.utc)
              + timedelta(days=30)).isoformat()
    report = cd.measure_records([
        _rec(outcome="no_setup", ts=future),
        _rec(outcome="no_setup",
             ts="2026-01-05T10:00:00+00:00")],
        registered=[("alpha", "r")])
    assert report["last_ts"].startswith("2026-01-05")
    assert report["first_ts"].startswith("2026-01-05")


def test_coverage_junk_containers_named_absence():
    assert cd.measure_records(
        {"type": "evaluation"})["evaluations"] == 0
    assert cd.measure_records("evaluation")["evaluations"] == 0
    report = cd.measure(cd.new_state(),
                        missed={"playbook": "alpha"},
                        outcomes={"playbook": "alpha", "r": 1})
    assert report["missed"]["total"] == 0
    assert report["expectancy"]["closed"] == 0
    assert cd.candidate_sessions(
        {"time": "2026-01-05T10:00:00+00:00"})["candidates"] == 0
    assert cd.candidate_matrix("junk")["candidates"] == 0


def test_coverage_diversity_respelled_keys_not_contributors():
    div = cd._diversity({"alpha": 1, "ALPHA": 1,
                         " alpha ": 1, "alpha\u200b": 1})
    assert div["contributors"] == 2  # alpha + merged junk "?"
    assert div["total"] == 4
    assert cd._diversity({"alpha": EvilInt(3)})["total"] == 3
    assert cd._diversity({"alpha": 1e308}) is None
    assert cd._diversity({"alpha": 1e-9}) is None


def test_candidate_rows_open_and_r_contradictions():
    t = "2026-01-05T10:00:00+00:00"  # london
    rows = [
        {"playbook": "alpha", "time": t, "r": 5.0,
         "reason": 123, "exit_reason": "open"},
        {"playbook": "alpha", "time": t, "r": 5.0,
         "reason": "open\u200b"},
        {"playbook": "alpha", "time": t, "r": 5.0,
         "r_net": -1.0, "reason": "target"},
        {"playbook": "alpha", "time": t, "r": 1.0,
         "r_net": 1.0, "reason": "target"},
    ]
    out = cd.candidate_sessions(rows)
    lon = next(s for s in out["sessions"]
               if s["session"] == "london")
    assert lon["candidates"] == 4
    assert lon["finished"] == 1
    assert lon["total_r"] == 1.0
    matrix = cd.candidate_matrix(rows)
    assert matrix["playbooks"][0]["finished"] == 1


def test_bar_share_impossible_baseline_not_judged():
    t = "2026-01-05T10:00:00+00:00"
    rows = [{"playbook": "alpha", "time": t, "r": 1.0,
             "reason": "target"}] * 30
    out = cd.candidate_matrix(
        rows, bar_share={s: 1.0 for s in cd.SESSIONS})
    assert all(s["bar_share"] is None for s in out["sessions"])
    assert all(b["kind"] == "zero" for b in out["blind_spots"])
    out = cd.candidate_matrix(
        rows, bar_share={"london": EvilFloat(2.0),
                         "asia": 0.5})
    shares = {s["session"]: s["bar_share"]
              for s in out["sessions"]}
    assert shares["london"] is None
    assert shares["asia"] == 0.5


def test_render_forged_report_sanitized():
    report = cd.measure_records(
        [_rec(decision={"result": "accepted",
                        "order_result": "filled"})],
        registered=[("alpha", "r")])
    forged = copy.deepcopy(report)
    forged["verdict_line"] = "FAKE\nsignal"
    forged["sessions"][0]["participation"] = 999.0
    forged["sessions"][0]["terminal"]["ordered"] = 999
    forged["playbooks"][0]["name"] = "evil\nFAKE"
    text = "\n".join(cd.render_lines(forged))
    assert "FAKE" not in text
    assert "999" not in text
    assert cd.render_lines("junk")
    assert cd.render_lines({})


# -------------------------------------------------------- evidence map

def test_evidence_map_aliasing_and_tamper_fail_closed(monkeypatch):
    m = em.evidence_map()
    name = next(iter(m["playbooks"]))
    m["playbooks"][name]["route"] = "FORGED"
    m["census_decision"].append("chart_patterns")
    m["shared_decision_inputs"].append("FORGED")
    fresh = em.evidence_map()
    assert fresh["playbooks"][name]["route"] != "FORGED"
    assert "chart_patterns" not in fresh["census_decision"]
    assert "FORGED" not in fresh["shared_decision_inputs"]
    # A tampered global row / census overlap never emits as
    # forged evidence or a decision family.
    monkeypatch.setitem(
        em.PLAYBOOK_EVIDENCE, "evil\u200b",
        {"route": "r", "detector": "d", "authority": "a",
         "notes": "n"})
    monkeypatch.setitem(
        em.PLAYBOOK_EVIDENCE, "fvg_limit",
        {"route": "FORGED\nsignal", "detector": "d",
         "authority": "orders everywhere", "notes": "PASS",
         "extra": {"nested": 1}})
    monkeypatch.setattr(em, "CENSUS_DECISION",
                        ("chart_patterns", "chart_patterns"))
    m = em.evidence_map()
    assert "evil\u200b" not in m["playbooks"]
    assert "fvg_limit" not in m["playbooks"]
    assert m["census_decision"] == []
    assert "chart_patterns" in m["census_evidence_only"]
    for row in m["playbooks"].values():
        assert set(row) == {"route", "detector", "authority",
                            "notes"}
        assert all(isinstance(v, str) and v.strip()
                   and "\n" not in v for v in row.values())


# ------------------------------------------------------ composed shape

def test_composed_funnel_coverage_evidence_reconcile():
    recs = [
        _rec(decision={"result": "accepted",
                       "order_result": "filled",
                       "execution_eligible": True,
                       "analytical_verdict":
                           {"verdict": "qualified"}}),
        _rec(session="london", outcome="no_setup"),
        _rec(session="london",
             decision={"result": "refused",
                       "reason_code": "gate.friction",
                       "reason_category": 10}),
    ]
    summary = fn.summarize_evaluations(recs, ["alpha", "beta"])
    assert summary["not_called"] == ["beta"]
    assert summary["totals"]["candidates"] == 2
    assert summary["totals"]["terminal"]["ordered"] == 1
    assert summary["totals"]["terminal"]["refused"] == 1
    report = cd.measure_records(
        recs, registered=[("alpha", "fam"), ("beta", "fam")],
        outcomes=[{"playbook": "alpha", "risk_class": "LOW",
                   "session": "asian", "r": 1.5}])
    assert report["evaluations"] == 3
    assert sum(s["evaluations"]
               for s in report["sessions"]) == 3
    assert sum(p["evaluations"]
               for p in report["playbooks"]) == 3
    assert report["diversity"]["by_playbook"]["total"] == 1
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision=recs[0]["decision"],
        evidence={"supporting": ["structure held"],
                  "evidence_groups": {"g": ["structure held"]}})
    assert block["verdict"] == "signal"
    assert block["independent_evidence_groups"] == ["g"]
    assert em.evidence_map()["census_decision"] == []
    assert math.isfinite(
        report["expectancy"]["by_playbook"][0]["expectancy"])
