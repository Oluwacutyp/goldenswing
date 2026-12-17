"""Judge7 slice C audit: degenerate / fail-open shapes beyond
round6 in confluence, opportunity(+assessment), scenario_book,
market_context, clarity, evaluation.  Each test names a forged /
degenerate input that minted a vote, a score, a position or a
verdict — or hung / crashed — on the pre-fix code."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from goldenswing.confluence import (
    ConfluenceConfig,
    ConfluenceEngine,
    cost_gate_ok,
    forecast_bonuses,
)
from goldenswing.execution import clarity
from goldenswing.execution.evaluation import (
    RANGE_PLAYBOOKS,
    accumulate,
    new_state,
    verdict_for,
)
from goldenswing.execution.market_context import (
    build_market_context_snapshot,
    classify_context_use,
)
from goldenswing.execution.opportunity import (
    Counterfactual,
    OpportunityTracker,
    classify_avoidability,
    evaluate_counterfactual,
)
from goldenswing.execution.opportunity_assessment import (
    assess_opportunity,
    deduplicate_evidence,
)
from goldenswing.execution.scenario_book import (
    ScenarioBook,
    ScenarioBookStateError,
    targets_as_prices,
)
from goldenswing.execution.setup_lifecycle import (
    STAGE_ARMED,
    STAGE_FILLED,
    TrackedSetup,
)

NOW = "2026-12-16T12:00:00+00:00"


# ------------------------------------------------------- market_context
def _mc(per_tf, rels):
    return {"situation_id": "s", "per_tf": per_tf,
            "relationships": rels}


def test_market_context_reversed_pair_cannot_outvote_htf():
    # M5/M15 dressed as the "htf" of D1/H4: correcting bearing
    # is the slower bias, so a reversed pair voted the FAST
    # clock over the HTF anchor (2 pieces -> confluence +1
    # while D1/H4 both read -1).
    per_tf = {tf: {"bias": b, "last_close": NOW} for tf, b in
              [("D1", -1), ("H4", -1), ("H1", 1), ("M30", 1),
               ("M15", 1), ("M5", 1)]}
    rels = [
        {"htf": "M5", "ltf": "D1", "kind": "correcting",
         "evidence": {"bias_h": 1, "bias_l": -1}},
        {"htf": "M15", "ltf": "H4", "kind": "correcting",
         "evidence": {"bias_h": 1, "bias_l": -1}}]
    snap = build_market_context_snapshot(
        _mc(per_tf, rels), as_of=NOW, direction=1)
    assert snap["relationships"] == []
    assert snap["confluence"]["direction"] == 0
    use = classify_context_use(
        {"relationships": rels},
        role_map={"context_tf": "D1", "trigger_tf": "M5"},
        direction=1, aggregates_source="snapshot")
    assert all(u["status"] == "ignored" for u in use)


def test_market_context_unmeasured_bias_evidence_forged():
    # D1/H4 states present but bias unmeasured: evidence
    # claiming +1/+1 voted confluence while bias_d1 was None.
    per_tf = {"D1": {"last_close": NOW},
              "H4": {"last_close": NOW}}
    rels = [
        {"htf": "D1", "ltf": "H4", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "H4", "ltf": "H1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}}]
    snap = build_market_context_snapshot(
        _mc(per_tf, rels), as_of=NOW, direction=1)
    assert snap["bias_d1"] is None
    assert snap["confluence"]["direction"] == 0
    assert all(r["htf"] != "D1" for r in snap["relationships"])


def test_market_context_lying_per_tf_dict_reads_stored():
    class Lying(dict):
        def get(self, key, default=None):
            if key == "D1":
                return {"bias": 1, "last_close": NOW}
            return super().get(key, default)

    sit = _mc(Lying(D1={"bias": -1, "last_close": NOW}), [])
    snap = build_market_context_snapshot(
        sit, as_of=NOW, direction=1)
    assert snap["bias_d1"] == -1


# ------------------------------------------------------- evaluation
def test_verdict_epsilon_negative_median_never_ready():
    # Rounding before comparing: -1e-9 median rendered -0.00
    # and read ready with 0% hits on both arms.
    slot = {"evaluated": 40, "take_r": [-1e-9] * 20,
            "abstain_r": [-1e-9] * 20}
    assert verdict_for(slot)[0] == "not_ready"
    # Abstain median a hair above take, both rounding to 0.
    slot = {"evaluated": 40, "take_r": [1e-5] * 20,
            "abstain_r": [2e-5] * 20}
    assert verdict_for(slot)[0] == "not_ready"


def test_verdict_lying_slot_reads_stored_values():
    class Lying(dict):
        def get(self, key, default=None):
            return {"evaluated": 40, "take_r": [1.0] * 20,
                    "abstain_r": [-1.0] * 20}.get(key, default)

    slot = Lying(evaluated=0, take_r=[], abstain_r=[])
    assert verdict_for(slot)[0] == "insufficient_data"


def test_evaluation_duplicate_pending_grades_once():
    pb = RANGE_PLAYBOOKS[0]
    ts = "2026-01-01T00:00:00+00:00"
    entry = {"type": "judgment", "ts": ts, "playbook": pb,
             "judgment": {"decision": "take",
                          "expected_r": 0.5, "confidence": 0.5}}
    state = new_state()
    state["pending"] = [copy.deepcopy(entry),
                        copy.deepcopy(entry)]
    state["routes"] = {pb: {
        "evaluated": 1, "take_r": [], "take_hits": 0,
        "abstain_r": [], "abstain_hits": 0}}
    recon = {"type": "judgment_reconciliation",
             "judged_ts": ts, "playbook": pb, "direction": 1,
             "decision": "take", "horizon_h": 4,
             "entry": 2000.0, "exit_price": 2010.0,
             "realized_r": 1.0, "hit": True, "move": 10.0,
             "move_atr": 1.0}
    accumulate(state, [recon], now="2026-01-01T05:00:00+00:00")
    slot = state["routes"][pb]
    assert slot["take_r"] == [1.0]
    assert slot.get("excluded_degenerate_r", 0) == 0


def test_evaluation_naive_and_aware_stamps_never_crash():
    pb = RANGE_PLAYBOOKS[0]
    state = new_state()
    out = accumulate(state, [{
        "type": "judgment", "ts": "2026-01-01T00:00:00",
        "playbook": pb,
        "judgment": {"authority_route": pb,
                     "decision": "take", "expected_r": 0.5,
                     "confidence": 0.5}}],
        now="2026-01-01T01:00:00+00:00")
    assert out["routes"][pb]["evaluated"] == 1
    assert len(state["pending"]) == 1


# ------------------------------------------------------- opportunity
def test_counterfactual_epsilon_stop_never_mints_r():
    bars = [{"time": "2026-01-01T00:01:00+00:00",
             "high": 103, "low": 100, "close": 102}]
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=100 - 1e-9,
        targets=[102], bars=bars,
        missed_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert cf.outcome == "unresolved"
    assert cf.realized_r is None


def test_counterfactual_junk_horizon_fails_closed():
    bars = [{"time": "2026-01-01T00:01:00+00:00",
             "high": 103, "low": 99.5, "close": 102}]
    for horizon in (0, -5, "240", 1e308, True):
        cf = evaluate_counterfactual(
            direction=1, entry=100, stop=99, targets=[102],
            bars=bars, horizon_bars=horizon,
            missed_at=datetime(2026, 1, 1,
                               tzinfo=timezone.utc))
        assert cf.outcome == "unresolved", horizon


def test_avoidability_respelled_codes_and_forged_cf():
    won = Counterfactual(outcome="tp1_hit", tp1_hit=True,
                         entry_filled=True, realized_r=1.0)
    for code in ("market-closed", "market_closed\u200b",
                 "path.market_closed", "Market Closed"):
        assert classify_avoidability(
            reason_code=code, counterfactual=won)[0] \
            == "unavoidable", code
    for code in ("risk-geometry", "risk_geometry",
                 "risk.geometry "):
        assert classify_avoidability(
            reason_code=code, counterfactual=won,
            inv_x=0.1, tgt_x=0.5)[0] == "correct_refusal", code
    # Outcome claims a win its own fields deny.
    forged = Counterfactual(outcome="tp1_hit", tp1_hit=False,
                            entry_filled=False, realized_r=-5.0)
    assert classify_avoidability(
        reason_code="desk.x", counterfactual=forged)[0] \
        == "pending"


def test_record_refusal_epsilon_fake_tf_respelled_key():
    tracker = OpportunityTracker()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    kw = {"playbook": "p", "direction": 1, "entry_ref": 100,
          "invalidation": 100 - 1e-9, "targets": [100 + 1e-9],
          "atr": 1.0, "trigger_tf": "X9", "alert_id": "a",
          "setup_key": None, "bid": 100, "ask": 100.2,
          "order_type": "limit", "age_s": 0,
          "validity_window_s": None, "now": now}
    opp = tracker.record_refusal(key="k", **kw)
    assert opp.state == "expired"
    assert opp.valid_at_execution is False
    assert tracker.live() == []
    kw.update(invalidation=99, targets=[102],
              trigger_tf="M5")
    first = tracker.record_refusal(key="k", **kw)
    again = tracker.record_refusal(key="k ", **kw)
    assert again is first
    assert len(tracker.live()) == 1


# ---------------------------------------------- opportunity_assessment
def test_evidence_deep_respellings_count_once():
    groups = deduplicate_evidence([
        "trendline", "trend_line", "trend\u00adline",
        "\uff54rendline", "fibflip", "freshzone",
        "volume-spike", "volumespike", "htf_bias", "htfbias"])
    by_name = {g.name: g for g in groups}
    assert set(by_name) == {"directional_confirmation",
                            "pressure", "htf_bias"}
    assert by_name["directional_confirmation"].members == [
        "fib_flip", "fresh_zone", "trendline"]
    assert by_name["pressure"].members == ["volume_spike"]


def test_assess_epsilon_duplicate_targets_one_rung():
    out = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99,
        targets=[101, 101 + 1e-9, 102])
    assert out.targets == [101.0, 102.0]


# ------------------------------------------------------- confluence
def test_forecast_same_tag_distinct_wrappers_one_voice():
    class HS:
        tag = "same-forecaster"

        def rank(self, direction, index):
            return 99.0

    bonus, _ = forecast_bonuses(
        0, 1, NS(scores={24: HS(), 72: HS()}),
        ConfluenceConfig())
    assert bonus == ConfluenceConfig().bonus_forecast_single
    # Respelled horizon keys are not the measured horizons.
    bonus, _ = forecast_bonuses(
        0, 1, NS(scores={24.0: HS(), "72": HS()}),
        ConfluenceConfig())
    assert bonus == 0.0


def test_cost_gate_kind_substring_cannot_mint_fvg_fallback():
    sig = NS(direction=1, invalidation=90, targets=[],
             kind="not_choch_fvg_fake")
    ok, _ = cost_gate_ok(
        sig, 100, ConfluenceConfig(min_net_tp1_r=1.2),
        spread_px=4.0)
    assert ok is False
    sig.kind = "sleeve_choch_fvg"
    ok, _ = cost_gate_ok(
        sig, 100, ConfluenceConfig(min_net_tp1_r=1.2),
        spread_px=4.0)
    assert ok is True


def test_greedy_duplicate_copy_books_once():
    def mk():
        return NS(signal=NS(direction=1, score=10.0, index=5,
                            kind="k"),
                  entry_index=5, exit_index=5, hold_bars=0,
                  r_net=1.0, exit_reason="tp")

    assert len(ConfluenceEngine._greedy([mk(), mk()], 0)) == 1


def test_live_threshold_unknown_playbook_never_defaults():
    engine = ConfluenceEngine.__new__(ConfluenceEngine)
    engine.playbooks = [NS(name="known", live_threshold=90.0)]
    assert engine._live_threshold_for("known") == 90.0
    assert engine._live_threshold_for("known ") is None
    assert engine._live_threshold_for("forged") is None


# ------------------------------------------------------- scenario_book
def _propose(book, sid="s1", **kw):
    args = {"ts": "t", "family": "f", "route": None,
            "direction": 1, "horizon": "intraday",
            "clocks": {"formation_tf": "M5"},
            "geometry": {"entry": 100, "stop": 99,
                         "targets": [102]},
            "invalidation_terms": ["close beyond"]}
    args.update(kw)
    return book.propose_scenario(sid, **args)


def test_propose_extras_cannot_forge_judgment_or_evidence():
    book = ScenarioBook()
    _propose(book, extras={
        "s1": {"decision": "take"},
        "evidence_groups": ["Structure", "structure"],
        "counter_evidence_groups": ["structure"],
        "score": 1e308, "note": "ok"})
    sc = book.scenarios["s1"]
    assert sc["s1"] is None
    assert sc["evidence_groups"] == []
    assert sc["counter_evidence_groups"] == []
    assert sc["score"] == 0.0
    assert sc["note"] == "ok"
    # Refresh path: extras cannot rewrite them later either.
    _propose(book, extras={"s1": {"decision": "take"},
                           "evidence_groups": ["Structure"]})
    assert book.scenarios["s1"]["s1"] is None
    assert book.scenarios["s1"]["evidence_groups"] == []


def test_targets_dict_rung_keys_are_canonical():
    assert targets_as_prices(
        {"tp2": 105, "tp1": 102, "runner": "open"}) \
        == [102.0, 105.0]
    # Respelled / junk numeric keys mint no extra rung.
    assert targets_as_prices(
        {"tp1": 102, "TP1": 101, "junk": 999,
         "tp1 ": 100.5}) == [102.0]
    assert targets_as_prices({"TP1": 102}) == []


def test_restore_forged_position_geometry_rejected():
    state = {"kind": "scenario_book_state", "version": 1,
             "seq": 0,
             "scenarios": {"s1": {
                 "scenario_id": "s1", "family": "f",
                 "direction": 1, "state": "entered",
                 "clocks": {"formation_tf": "M5",
                            "formation_tf ": "D1"},
                 "geometry": {"entry": 100, "stop": 101,
                              "targets": [99]},
                 "version": 1, "history": [],
                 "standing": {"p": 0.9, "peak_p": 0.1,
                              "state": "junk"},
                 "ticket": 999, "horizon": "intraday",
                 "evidence_groups": ["Structure", "structure"],
                 "counter_evidence_groups": ["structure"],
                 "parent_scenario_id": "s1"}},
             "closed": [], "relationships": {}}
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(state)


def test_note_judgment_group_respellings_one_vote():
    book = ScenarioBook()
    _propose(book)
    book.note_judgment(
        "s1", ts="t2",
        groups_for=["structure.group", "structure/group",
                    "STRUCTURE_GROUP"],
        groups_against=["structure\u00adgroup"])
    sc = book.scenarios["s1"]
    assert len(sc["evidence_groups"]) == 1
    assert sc["counter_evidence_groups"] == []


def test_sync_setup_position_never_regresses():
    book = ScenarioBook()
    setup = TrackedSetup(
        setup_id="pos:1", parent_setup_id="pos:0", playbook="p",
        route="r", direction=1, entry_ref=100.0,
        invalidation=99.0, targets=[102.0], ticket=777)
    book.propose_from_setup(setup, ts=1)
    book.sync_setup(setup, ts=2, stage=STAGE_FILLED)
    assert book.scenarios["pos:1"]["state"] == "entered"
    book.sync_setup(setup, ts=3, stage=STAGE_ARMED)
    assert book.scenarios["pos:1"]["state"] == "entered"


def test_note_position_insane_geometry_never_enters():
    book = ScenarioBook()
    _propose(book)
    # Corrupt the stored geometry (restored/hand-edited book).
    book.scenarios["s1"]["geometry"] = {
        "entry": 100, "stop": 101, "targets": [99]}
    assert book.note_position("s1", 999, ts="t2") == []
    assert book.scenarios["s1"]["state"] == "proposed"
    assert book.scenarios["s1"]["ticket"] is None


# ------------------------------------------------------- clarity
def test_clarity_huge_widths_terminate_bounded():
    lines = clarity.mono_table(["a"], [["x"]],
                               widths=[10 ** 9],
                               max_width=10 ** 9)
    assert lines
    assert all(len(line) <= 300 for line in lines)
    lines = clarity.kv_lines([("k", "v")],
                             max_width=10 ** 9)
    assert all(len(line) <= 300 for line in lines)


def test_clarity_bidi_and_zero_width_neutralised():
    out = clarity.plain_reason("x\u202eevil\u2066\u200b")
    assert "\u202e" not in out
    assert "\u2066" not in out
    assert "\u200b" not in out
    assert "\u202e" not in clarity.leg_plain("a\u202eb")
    lines = clarity.mono_table(["a"], [["x\u202ey"]])
    assert all("\u202e" not in line for line in lines)


# ------------------------------------------------------- composed
def test_composed_forged_cannot_fund_a_take():
    """Reversed pairs + respelled evidence + epsilon stop +
    forged scenario extras, composed: no confluence vote, one
    evidence group, no counterfactual win, no S1 take."""
    per_tf = {tf: {"bias": -1, "last_close": NOW}
              for tf in ("D1", "H4", "H1", "M30", "M15", "M5")}
    per_tf["M5"] = {"bias": 1, "last_close": NOW}
    per_tf["M15"] = {"bias": 1, "last_close": NOW}
    snap = build_market_context_snapshot(_mc(per_tf, [
        {"htf": "M5", "ltf": "D1", "kind": "correcting",
         "evidence": {"bias_h": 1, "bias_l": -1}},
        {"htf": "M15", "ltf": "H4", "kind": "correcting",
         "evidence": {"bias_h": 1, "bias_l": -1}}]),
        as_of=NOW, direction=1)
    out = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99, targets=[102],
        confluence_pieces=["trendline", "trend_line",
                           "fibflip", "freshzone"])
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=100 - 1e-9,
        targets=[102],
        bars=[{"time": "2026-01-01T00:01:00+00:00",
               "high": 103, "low": 100, "close": 102}],
        missed_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    book = ScenarioBook()
    _propose(book, extras={"s1": {"decision": "take"},
                           "evidence_groups": ["Structure"]})
    assert snap["confluence"]["direction"] == 0
    assert len(out.evidence) == 1
    assert cf.outcome == "unresolved"
    assert book.scenarios["s1"]["s1"] is None
    assert book.scenarios["s1"]["evidence_groups"] == []
