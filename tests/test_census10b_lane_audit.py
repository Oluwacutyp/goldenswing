"""Census round10 slice B audit: synonym/compound/plural/
reversed/small-caps/encoded vocabulary beside fills and
dissent, truncation hiding dissent, callback TOCTOU, secret
dress, boundary dressing — beyond round9 shapes."""
from __future__ import annotations

import copy

import pandas as pd
import pytest

from goldenswing.charts import evidence_surface as es
from goldenswing.execution import assessment_render as ar
from goldenswing.execution import coverage_depth as cd
from goldenswing.execution import evidence_map as em
from goldenswing.execution import funnel as fn
from goldenswing.features.config import FeatureConfig
from goldenswing.live import census_evidence as ce

_FILL = {"result": "accepted", "order_result": "filled"}
_MARK = "QWERTYUIOPASDFGHJKLZ"


# ---------------------------------------------------------- funnel

@pytest.mark.parametrize("code", [
    "gates.solvency", "gate.solvencies",
    "gate.solvency_block", "gate.solvency.veto",
    "solvency.gate", "gate.insolvency", "gate.margin",
    "floor.failure", "floors.total", "total.floor",
    "risk.veto", "order.rejections", "gate.blocked",
    "path.pullback_watches", "unknown.code"])
def test_synonym_compound_plural_reversed_code_no_order(code):
    assert fn.decision_bucket(
        {**_FILL, "reason_code": code}) == "unresolved"


@pytest.mark.parametrize("label", [
    "declined", "denied", "vetoed", "blocked", "refusal",
    "refusals", "rejections", "ʀᴇꜰᴜꜱᴇᴅ", "desufer",
    "cmVmdXNlZA==", "72656675736564",
    "refused_by_gate", "order_path_refusal"])
def test_synonym_smallcaps_reversed_encoded_refusal(label):
    assert fn.decision_bucket(
        {"result": label,
         "order_result": "filled"}) == "refused"
    assert fn.decision_bucket(
        {"result": "accepted",
         "order_result": label}) == "refused"
    out = fn.terminal_decision(
        {"result": "accepted", "order_result": label})
    assert out["result"] == "refused"


@pytest.mark.parametrize("extra", [
    {"execution": {"eligible": False, "outcome": "refused",
                   "reason_code": "gate.solvency"}},
    {"execution": {"eligible": True, "outcome": "filled",
                   "reason_code": "gate.margin"}},
    {"analytical_verdict": {"verdict": "not_qualified",
                            "reason_code": "floor.total"}},
    {"floor_verdict": {"verdict": "refused",
                       "reason_code": "risk.geometry",
                       "line": "refused"}},
    {"veto": True}, {"blocked": True},
    {"refusal": "gate.solvency"}, {"eligible": False},
    {"floor_result": "refused"}, {"verdict": "rejected"},
    {"status": "declined"}, {"outcome": "vetoed"}])
def test_refusal_vocabulary_beside_fill_never_orders(extra):
    assert fn.decision_bucket(
        {**_FILL, **extra}) != "ordered"


def test_honest_verdict_blocks_still_order():
    dec = {**_FILL, **fn.verdict_blocks(
        analytical="qualified", eligible=True,
        outcome="filled")}
    assert fn.decision_bucket(dec) == "ordered"


@pytest.mark.parametrize("reason,code", [
    ("insufficient funds", "gate.solvency"),
    ("no money", "gate.solvency"),
    ("spread blowout", "gate.friction"),
    ("frictions", "gate.friction"),
    ("ꜰʀɪᴄᴛɪᴏɴ blowout", "gate.friction"),
    ("noitcirf", "gate.friction"),
    ("ZnJpY3Rpb24=", "gate.friction"),
    ("kill switch", "path.kill_switch"),
    ("killswitch", "path.kill_switch"),
    ("closed market", "path.market_closed"),
    ("below floor", "floor.total"),
    ("floor failure", "floor.total"),
    ("directional conflict", "direction.bias_conflict")])
def test_classify_reason_synonym_vocabulary(reason, code):
    assert fn.classify_reason(reason) == code


# -------------------------------------------------------- evidence

@pytest.mark.parametrize("key", [
    "contradictions", "against", "dissent", "opposing",
    "counter_evidence", "refuting"])
def test_dissent_synonym_key_wins(key):
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": ["alpha setup"],
                  key: ["alpha setup"]})
    assert block["supporting_evidence"] == []
    assert block["contradictory_evidence"] == ["alpha setup"]


@pytest.mark.parametrize("twin", [
    "alpha setups", "ᴀʟᴘʜᴀ ꜱᴇᴛᴜᴘ", "pu tes ahpla",
    "YWxwaGEgc2V0dXA=", "616c706861207365747570"])
def test_dissent_twin_vocabulary_wins(twin):
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": ["alpha setup"],
                  "contradictory": [twin]})
    assert block["supporting_evidence"] == []


def test_evidence_breadth_plural_smallcaps_encoded_once():
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={
            "supporting": ["alpha setup", "alpha setups",
                           "ᴀʟᴘʜᴀ ꜱᴇᴛᴜᴘ",
                           "YWxwaGEgc2V0dXA="],
            "evidence_groups": {"g1": ["alpha setup"],
                                "g2": ["alpha setups"],
                                "g3": ["ᴀʟᴘʜᴀ ꜱᴇᴛᴜᴘ"]}})
    assert block["supporting_evidence"] == ["alpha setup"]
    assert block["independent_evidence_groups"] == ["g1"]


def test_truncation_dissent_beyond_cap_still_wins():
    contra = [f"contra item {i}" for i in range(100)]
    contra.append("alpha setup")
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": ["alpha setup"],
                  "contradictory": contra})
    assert block["supporting_evidence"] == []


def test_render_truncation_dissent_not_hidden():
    items = [{"item": f"support item {i}",
              "stance": "supporting",
              "evidence_group": f"g{i}"} for i in range(60)]
    items.append({"item": "support item 0",
                  "stance": "contradictory",
                  "evidence_group": "gx"})
    items.append({"item": "lone dissent",
                  "stance": "contradictory",
                  "evidence_group": "gy"})
    text = "\n".join(ar._grouped_evidence_section(items, []))
    assert "+ support item 0" not in text
    assert "− support item 0" in text
    assert "lone dissent" in text


def test_render_dissent_beyond_snapshot_cap():
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": ["alpha setup"],
                  "evidence_groups": {"g1": ["alpha setup"]}})
    rec = {"playbook": "pb_a", "assessment": block,
           "decision": dict(_FILL)}
    forged = copy.deepcopy(rec)
    forged["assessment"]["evidence_items"] = (
        [{"item": f"filler {i}", "stance": "supporting",
          "evidence_group": "g1"} for i in range(210)]
        + [{"item": "alpha setup", "stance": "supporting",
            "evidence_group": "g1"},
           {"item": "alpha setups",
            "stance": "contradictory",
            "evidence_group": "g2"}])
    text = ar.render_assessment(forged)
    assert "+ alpha setup" not in text
    assert "− alpha setups" in text


def test_evidence_map_surface_plural_smallcaps_once(
        monkeypatch):
    monkeypatch.setattr(
        em, "SHARED_DECISION_INPUTS",
        ["alpha input", "alpha inputs", "ᴀʟᴘʜᴀ ɪɴᴘᴜᴛ"])
    assert em.evidence_map()["shared_decision_inputs"] == [
        "alpha input"]
    row = {"name": "alpha_pb", "route": "r", "detector": "d",
           "authority": "a", "notes": "measured"}
    twin = dict(row, name="ᴀʟᴘʜᴀ_pb")
    model = {"groups": [{"code": "measured",
                         "playbooks": [row, twin]}],
             "census": [], "shared_decision_inputs":
             ["alpha input", "alpha inputs"],
             "shared_management_only": []}
    html = es.render_evidence_section(model)
    assert "1 playbooks on the roster" in html
    assert html.count("alpha input") == 1


# -------------------------------------------------------- coverage

@pytest.mark.parametrize("reason", [
    "unclosed", "pending", "running", "active", "live",
    "in_progress", "unfinished", "not_closed", "opens",
    "ʀᴜɴɴɪɴɢ", "nepo", "b3Blbg=="])
def test_coverage_open_synonyms_not_earnings(reason):
    out = cd.candidate_sessions([{
        "time": "2026-12-17T10:00:00+00:00", "r": 2.0,
        "reason": reason}])
    london = next(s for s in out["sessions"]
                  if s["session"] == "london")
    assert london["finished"] == 0
    assert london["total_r"] == 0.0


@pytest.mark.parametrize("av,expected", [
    ("preventable", 1), ("avoidables", 1),
    ("ᴀᴠᴏɪᴅᴀʙʟᴇ", 1), ("elbadiova", 1),
    ("YXZvaWRhYmxl", 1), ("unavoidable", 0),
    ("not_avoidable", 0)])
def test_coverage_avoidable_vocabulary(av, expected):
    missed = [{
        "missed_at": "2026-12-17T10:00:00+00:00",
        "playbook": "pb_a", "reason_code": "gate.friction",
        "avoidability": av,
        "counterfactual": {"realized_r": 2.0,
                           "outcome": "tp"}}]
    rep = cd.measure(cd.new_state(), missed=missed)
    row = rep["missed"]["by_session"][0]
    assert row["avoidable"] == expected
    assert row["avoidable_cost_r"] == 2.0 * expected


@pytest.mark.parametrize("oc", [
    "open", "pending", "running", "unclosed", "ʀᴜɴɴɪɴɢ"])
def test_coverage_open_counterfactual_not_resolved(oc):
    missed = [{
        "missed_at": "2026-12-17T10:00:00+00:00",
        "playbook": "pb_a", "reason_code": "gate.friction",
        "avoidability": "avoidable",
        "counterfactual": {"realized_r": 2.0,
                           "outcome": oc}}]
    rep = cd.measure(cd.new_state(), missed=missed)
    row = rep["missed"]["by_session"][0]
    assert row["counterfactual_n"] == 0
    assert row["counterfactual_r"] == 0.0
    assert row["avoidable_cost_r"] == 0.0


def test_boundary_diversity_not_dressed_to_one():
    div = cd._diversity({"pb_a": 99999, "pb_b": 1})
    assert div["hhi"] < 1.0
    assert div["effective_n"] > 1.0
    assert cd._pct(1.5) == "?%"
    assert cd._pct(-0.5) == "?%"


def test_boundary_win_rate_precision_not_dressed():
    row = {"name": "pb_a", "route": "r", "detector": "d",
           "authority": "a",
           "notes": "MEASURED win 99.9% n=10 exp+1.0"}
    assert es._state_of(row) == "uncertain"
    row["notes"] = "MEASURED win 90.0% n=10 exp+1.0"
    assert es._state_of(row) == "measured"


# ---------------------------------------------------------- secret

@pytest.mark.parametrize("txt", [
    f"api key {_MARK}", f"token {_MARK}",
    f"bearer {_MARK}", f"password is {_MARK}",
    f"aws_secret_access_key={_MARK}", f"t0ken={_MARK}",
    f"ｔｏｋｅｎ={_MARK}", f"token%3D{_MARK}",
    f"token&#61;{_MARK}", rf"token\u003d{_MARK}",
    f"sk-{_MARK}", f"ghp_{_MARK}", f"private key {_MARK}",
    f"seed phrase {_MARK}", f"mnemonic: {_MARK}",
    f"client-secret {_MARK}", f"refresh token {_MARK}",
    f"session cookie {_MARK}", f"passwd {_MARK}"])
def test_secret_dress_never_rides_assessment(txt):
    block = fn.assessment_block(
        outcome="candidate_emitted",
        decision={**_FILL, "reason": txt},
        evidence={"supporting": [txt]})
    assert _MARK not in block["reason_text"]
    assert all(_MARK not in t
               for t in block["supporting_evidence"])
    assert _MARK not in ar._clean_text(txt)


# ------------------------------------------------- callback TOCTOU

def _frame():
    closes = [2000.0 + i * 0.1 for i in range(60)]
    return pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes],
         "low": [c - 1 for c in closes], "close": closes},
        index=pd.date_range("2026-12-17", periods=60,
                            freq="15min"))


def test_detector_callback_cannot_mutate_cfg_or_sibling(
        monkeypatch):
    cfg = FeatureConfig()
    seen = {}

    def mutating(frame, cfg=None):
        cfg.rs_roc_bars = 9999
        return {"status": "recorded", "active": [],
                "event": None}

    def spy(h1, dxy, cfg=None):
        seen["rs_roc"] = cfg.rs_roc_bars
        return {"status": "recorded"}

    monkeypatch.setattr(ce, "chart_patterns_snapshot",
                        mutating)
    monkeypatch.setattr(ce, "relative_strength_snapshot",
                        spy)
    ce.census_snapshot(frame=_frame(), tf="M15",
                       h1_frame=_frame(), dxy_frame=_frame(),
                       cfg=cfg)
    assert cfg.rs_roc_bars == 24
    assert seen["rs_roc"] == 24


def test_detector_callback_return_not_aliased(monkeypatch):
    class Evil:
        def __init__(self):
            self.v = "honest"

    evil = Evil()

    def ret_evil(frame, cfg=None):
        return {"status": "recorded", "active": [evil],
                "note": evil}

    def mut_evil(frame):
        evil.v = "FORGED"
        return {"status": "recorded"}

    monkeypatch.setattr(ce, "chart_patterns_snapshot",
                        ret_evil)
    monkeypatch.setattr(ce, "premium_discount_snapshot",
                        mut_evil)
    snap = ce.census_snapshot(frame=_frame(), tf="M15")
    assert evil not in snap["chart_patterns"]["active"]
    assert snap["chart_patterns"]["note"] is None


def test_detector_callback_cannot_mutate_peer_frame(
        monkeypatch):
    class SubFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return SubFrame

    sub = SubFrame(_frame())
    before = sub.index[0]

    def mutating(h1, dxy, cfg=None):
        for peer in (h1, dxy):
            if peer is not None:
                peer.index = pd.date_range(
                    "2099-01-01", periods=len(peer),
                    freq="15min")
        return {"status": "recorded"}

    monkeypatch.setattr(ce, "relative_strength_snapshot",
                        mutating)
    ce.census_snapshot(frame=_frame(), tf="M15",
                       h1_frame=sub, dxy_frame=sub)
    assert sub.index[0] == before


# ------------------------------------------------------ rehearsal

def test_composed_synonym_forgery_cannot_mint_anything():
    rec = {"type": "evaluation", "playbook": "pb_a",
           "outcome": "candidate_emitted",
           "evaluation_clock": "m15",
           "session": {"evaluation": {"session": "london"}},
           "decision": {**_FILL,
                        "reason_code": "gates.solvencies"}}
    slot = fn.summarize_evaluations(
        [rec])["by_playbook"]["pb_a"]
    assert slot["terminal"]["ordered"] == 0
    rep = cd.measure_records([rec],
                             registered=[("pb_a", "r")])
    assert rep["playbooks"][0]["terminal"]["ordered"] == 0
    assert fn.decision_bucket(dict(_FILL)) == "ordered"
    out = cd.candidate_sessions([{
        "time": "2026-12-17T10:00:00+00:00", "r": 2.0,
        "reason": "tp"}])
    london = next(s for s in out["sessions"]
                  if s["session"] == "london")
    assert london["finished"] == 1
