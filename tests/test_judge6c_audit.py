"""Judge6 slice C audit: degenerate / fail-open shapes in the
judgment-adjacent modules (confluence, opportunity(+assessment),
scenario_book, market_context, situation_input, clarity,
evaluation).  Each test names a forged/degenerate input that
minted a vote, a score, a position or a verdict — or hung /
crashed — on the pre-fix code."""
from __future__ import annotations

import math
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
    snapshot,
    verdict_for,
)
from goldenswing.execution.market_context import (
    build_market_context_snapshot,
    classify_context_use,
    role_tfs,
)
from goldenswing.execution.opportunity import (
    Counterfactual,
    MissedTracker,
    classify_avoidability,
    evaluate_counterfactual,
)
from goldenswing.execution.opportunity_assessment import (
    assess_opportunity,
    deduplicate_evidence,
)
from goldenswing.execution.scenario_book import (
    ScenarioBook,
    ScenarioBookConfig,
    ScenarioBookStateError,
    pair_relationship,
    scenario_geometry_reason,
    targets_as_prices,
)
from goldenswing.execution.situation_input import situation_contribution

NOW = "2026-12-16T12:00:00+00:00"


# ------------------------------------------------------- situation_input
def test_situation_fake_and_respelled_tfs_do_not_vote():
    snap = {"situation_id": "x", "per_tf": {
        "D1": {"direction_word": "down",
               "regime_confidence": float("nan")},
        "d1": {"direction_word": "up"},
        "D1 ": {"direction_word": "up"},
        **{f"X{i}": {"direction_word": "up"} for i in range(5)}}}
    out = situation_contribution(snap, intended_tf="M5",
                                 direction=1)
    assert set(out["per_tf"]) == {"D1"}
    assert out["alignment"]["net"] == -1
    assert out["alignment"]["d1_opposed"] is True
    assert out["per_tf"]["D1"]["regime_confidence"] is None


def test_situation_bool_and_lying_direction_cast_no_vote():
    class Evil:
        def __eq__(self, other):
            return True

        def __hash__(self):
            return 1

    snap = {"per_tf": {"D1": {"direction_word": "up"}}}
    for direction in (True, 1.0, Evil()):
        out = situation_contribution(snap, intended_tf="D1",
                                     direction=direction)
        assert out["alignment"] == {"per_tf": {}, "net": 0,
                                    "d1_opposed": False}


def test_situation_junk_keys_and_intended_tf_never_crash():
    snap = {"per_tf": {1: {}, "D1": {"direction_word": "up"}}}
    out = situation_contribution(snap, intended_tf=["D1"],
                                 direction=1)
    assert out["intended"] == {}
    assert out["alignment"]["net"] == 1


def test_situation_lying_dict_subclass_reads_stored_values():
    class Lying(dict):
        def get(self, key, default=None):
            if key == "per_tf":
                return {"D1": {"direction_word": "up"}}
            return super().get(key, default)

    snap = Lying(per_tf={"D1": {"direction_word": "down"}})
    out = situation_contribution(snap, intended_tf="D1",
                                 direction=1)
    assert out["alignment"]["net"] == -1


# ------------------------------------------------------- market_context
def _mc_situation(relationships, bias=-1, last_close=NOW):
    return {"situation_id": "s",
            "per_tf": {tf: {"bias": bias, "last_close": last_close}
                       for tf in ("D1", "H4", "H1", "M30",
                                  "M15", "M5")},
            "relationships": relationships}


def test_market_context_forged_relationships_do_not_vote():
    rels = [
        # Evidence contradicts the per-TF biases (all -1).
        {"htf": "D1", "ltf": "H4", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "D1", "ltf": "H4", "kind": "correcting",
         "evidence": {"bias_h": 1, "bias_l": -1}},
        {"htf": "X9", "ltf": "Y9", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "H4", "ltf": "D1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
    ]
    snap = build_market_context_snapshot(
        _mc_situation(rels), as_of=NOW, direction=1)
    assert snap["confluence"]["score"] == 0
    assert snap["confluence"]["direction"] == 0
    assert snap["relationships"] == []


def test_market_context_future_tf_relationships_do_not_vote():
    sit = _mc_situation([
        {"htf": "D1", "ltf": "H4", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "H4", "ltf": "H1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}}],
        bias=1, last_close="2027-01-01T00:00:00+00:00")
    snap = build_market_context_snapshot(sit, as_of=NOW,
                                         direction=1)
    assert snap["bias_d1"] is None
    assert snap["confluence"]["direction"] == 0
    assert snap["relationships"] == []


def test_market_context_one_pair_one_vote_and_no_aliasing():
    rel = {"htf": "D1", "ltf": "H4", "kind": "aligned",
           "evidence": {"bias_h": 1, "bias_l": 1}}
    sit = _mc_situation([rel, dict(rel, kind="correcting"),
                         {"htf": "H4", "ltf": "D1",
                          "kind": "aligned",
                          "evidence": {"bias_h": 1, "bias_l": 1}}],
                        bias=1)
    snap = build_market_context_snapshot(sit, as_of=NOW,
                                         direction=1)
    assert len(snap["relationships"]) == 1
    assert snap["confluence"]["score"] == 1
    rel["evidence"]["bias_h"] = -1
    assert snap["relationships"][0]["evidence"]["bias_h"] == 1


def test_market_context_legit_nine_ladder_pair_still_votes():
    sit = _mc_situation([
        {"htf": "H4", "ltf": "H2", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "M5", "ltf": "M3", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}}], bias=1)
    sit["per_tf"]["H2"] = {"bias": 1, "last_close": NOW}
    sit["per_tf"]["M3"] = {"bias": 1, "last_close": NOW}
    snap = build_market_context_snapshot(sit, as_of=NOW,
                                         direction=1)
    assert snap["confluence"]["score"] == 2
    assert snap["confluence"]["direction"] == 1


def test_market_context_digest_junk_is_absent_not_stored():
    sit = {"per_tf": {"D1": {
        "bias": 1, "last_close": NOW,
        "freshness_s": float("nan"), "direction_word": "sideways",
        "volatility": {"atr_state": "x", "atr_ratio": 1e308},
        "momentum": {"band": "y", "displacement": float("inf")},
        "bars": "999"}}}
    digest = build_market_context_snapshot(
        sit, as_of=NOW, direction=1)["per_tf"]["D1"]
    assert digest["freshness_s"] is None
    assert digest["direction_word"] is None
    assert digest["volatility_atr_ratio"] is None
    assert digest["momentum_displacement"] is None
    assert digest["bars"] is None


def test_classify_context_use_junk_source_never_used():
    snap = {"relationships": [
        {"htf": "D1", "ltf": "H4", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": ["D1"], "ltf": "H4", "kind": ["aligned"]}]}
    use = classify_context_use(
        snap, role_map={"context_tf": "D1"}, direction=1,
        aggregates_source="junk")
    assert use and all(u["status"] == "ignored" for u in use)
    use = classify_context_use(
        snap, role_map={"context_tf": "D1"}, direction=1,
        aggregates_source="snapshot")
    assert use[0]["status"] == "used"
    assert use[1]["status"] == "ignored"


def test_role_tfs_only_canonical_exact_strings():
    assert role_tfs({"context_tf": 123, "formation_tf": ["D1"],
                     "trigger_tf": "D1, H4, X9"}) == {"D1", "H4"}


# ------------------------------------------------------- clarity
def test_clarity_kv_long_label_terminates_within_width():
    lines = clarity.kv_lines([("x" * 60, "hello world value")])
    assert lines
    assert all(len(line) <= clarity.PHONE_WIDTH + 2
               for line in lines)


def test_clarity_mono_table_junk_shape_never_crashes_or_hangs():
    assert clarity.mono_table([], []) == []
    lines = clarity.mono_table(["a"], [["1", "2"]],
                               widths=[-5, 0, "x"], align=["z"])
    assert lines
    assert all("\n" not in line for line in lines)


def test_clarity_markup_injection_is_neutralised():
    lines = clarity.mono_table(["a"], [["x`\nINJECTED"]])
    assert all(line.count("`") == 2 for line in lines)
    assert "`" not in clarity.plain_reason("x`\n" + "y" * 5000)
    assert len(clarity.plain_reason("z" * 5000)) < 400
    assert "`" not in clarity.leg_plain("a`\nb")


# ------------------------------------------------- opportunity_assessment
def test_evidence_respelled_pieces_count_once():
    groups = deduplicate_evidence(
        ["trendline", "Trendline", " trendline",
         "trendline\u200b", "fib-flip", "fresh zone"])
    assert [(g.name, g.kind) for g in groups] == [
        ("directional_confirmation", "directional")]
    assert groups[0].members == ["fib_flip", "fresh_zone",
                                 "trendline"]


def test_assess_unhashable_risk_class_and_epsilon_invalidation():
    out = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99, targets=[102], risk_class=[])
    assert out.risk_class == "HIGH"
    out = assess_opportunity(
        playbook="p", direction=1, entry=100,
        invalidation=100 - 1e-9, broker_stop=99, targets=[102])
    assert out.entry_decision == "invalidated"


def test_assess_targets_are_a_sorted_deduped_ladder():
    out = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99, targets=[110, 101, 101, 105])
    assert out.targets == [101.0, 105.0, 110.0]


def test_assess_conviction_cannot_mint_out_of_range(monkeypatch):
    import goldenswing.execution.opportunity_assessment as oa
    monkeypatch.setattr(oa, "conviction_for",
                        lambda *a: {"score": 1e308})
    out = oa.assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99, targets=[102])
    assert out.conviction is None


# ------------------------------------------------------- confluence
def test_forecast_one_horizon_object_cannot_be_both_horizons():
    class HS:
        tag = "x"

        def rank(self, direction, index):
            return 99.0

    hs = HS()
    bonus, _ = forecast_bonuses(0, 1, NS(scores={24: hs, 72: hs}),
                                ConfluenceConfig())
    assert bonus == ConfluenceConfig().bonus_forecast_single


def test_cost_gate_epsilon_geometry_fails_closed():
    sig = NS(direction=1, invalidation=100 - 1e-9,
             targets=[100 + 1e-9], kind="x")
    ok, _ = cost_gate_ok(sig, 100, ConfluenceConfig(),
                         spread_px=1e-12)
    assert ok is False


def test_greedy_huge_score_and_r_never_book():
    def mk(score, r):
        return NS(signal=NS(direction=1, score=score, index=0,
                            kind="k"),
                  entry_index=0, exit_index=1, hold_bars=1,
                  r_net=r, exit_reason="tp")

    assert ConfluenceEngine._greedy([mk(1e308, 1.0)], 0) == []
    assert ConfluenceEngine._greedy([mk(10.0, 1e308)], 0) == []
    assert len(ConfluenceEngine._greedy([mk(10.0, 1.0)], 0)) == 1


# ------------------------------------------------------- scenario_book
def test_scenario_targets_and_geometry_degenerate():
    assert targets_as_prices({"tp1": "102", "tp2": 103.0,
                              "runner": "open"}) == [103.0]
    with pytest.raises(ValueError):
        targets_as_prices({"tp1": float("nan"), "tp2": 103.0})
    with pytest.raises(ValueError):
        targets_as_prices(["102"])
    assert scenario_geometry_reason(
        entry=100, stop=100 - 1e-12, targets=[100 + 1e-12],
        direction=1) is not None
    assert scenario_geometry_reason(
        entry=1e308, stop=1, targets=[1.7e308],
        direction=1) is not None


def test_pair_relationship_forged_identity_and_zone():
    kind, _ = pair_relationship(
        {"scenario_id": None, "parent_scenario_id": None,
         "direction": 1, "horizon": "h", "geometry": {}},
        {"scenario_id": "b", "parent_scenario_id": None,
         "direction": -1, "horizon": "h", "geometry": {}})
    assert kind == "independent"
    kind, ev = pair_relationship(
        {"scenario_id": "a", "direction": 1, "horizon": "h",
         "geometry": {"zone_id": 1}},
        {"scenario_id": "b", "direction": -1, "horizon": "h",
         "geometry": {"zone_id": True}})
    assert ev["shared_zone"] is False
    assert kind == "independent"


def _propose(book, sid="s1", **kw):
    args = {"ts": "t", "family": "f", "route": None,
            "direction": 1, "horizon": "intraday",
            "clocks": {"formation_tf": "M5"},
            "geometry": {"entry": 100, "stop": 99,
                         "targets": [102]},
            "invalidation_terms": ["close beyond"]}
    args.update(kw)
    return book.propose_scenario(sid, **args)


def test_propose_scenario_junk_identity_never_stored():
    book = ScenarioBook()
    with pytest.raises((TypeError, ValueError)):
        _propose(book, direction=True)
    with pytest.raises((TypeError, ValueError)):
        _propose(book, family=123)
    with pytest.raises((TypeError, ValueError)):
        _propose(book, horizon=["x"])
    with pytest.raises((TypeError, ValueError)):
        _propose(book, clocks={"formation_tf": "ZZZ"})
    with pytest.raises((TypeError, ValueError)):
        _propose(book, invalidation_terms="close beyond")
    assert book.scenarios == {}


def test_propose_extras_respelled_reserved_keys_dropped():
    book = ScenarioBook()
    _propose(book, extras={"state ": "entered", "ticket ": 999,
                           "State": "entered", "note": "ok"})
    sc = book.scenarios["s1"]
    assert sc["state"] == "proposed"
    assert sc["ticket"] is None
    assert "state " not in sc and "State" not in sc
    assert sc["note"] == "ok"


def test_sync_scenario_cannot_mint_position_or_regress():
    book = ScenarioBook()
    _propose(book)
    assert book.sync_scenario("s1", ts="t2",
                              to_state="managing") == []
    assert book.scenarios["s1"]["state"] == "proposed"
    book.sync_scenario("s1", ts="t2", to_state="triggered")
    assert book.sync_scenario("s1", ts="t3",
                              to_state="armed") == []
    assert book.scenarios["s1"]["state"] == "triggered"


def test_note_judgment_is_atomic_and_dedupes_groups():
    book = ScenarioBook()
    _propose(book)
    assert book.note_judgment(
        "s1", ts="t2", s1={"decision": "take"},
        groups_for=["Structure", "structure"],
        groups_against="junk") == []
    sc = book.scenarios["s1"]
    assert sc["s1"] is None and sc["evidence_groups"] == []
    book.note_judgment("s1", ts="t2",
                       groups_for=["Structure", "structure "])
    assert book.scenarios["s1"]["evidence_groups"] == ["Structure"]


def test_restore_forged_position_and_standing_rejected():
    state = {"kind": "scenario_book_state", "version": 1,
             "seq": 0,
             "scenarios": {"s1": {
                 "scenario_id": "s1", "family": "f",
                 "direction": 1, "state": "entered",
                 "clocks": {}, "geometry": {"entry": 100},
                 "version": 1, "history": [],
                 "standing": {"p": 5, "peak_p": 99},
                 "ticket": None, "horizon": "intraday"}},
             "closed": [], "relationships": {}}
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(state)


def test_scenario_config_degenerate_falls_back():
    cfg = ScenarioBookConfig(weaken_drop=-1,
                             recover_band=float("nan"))
    assert 0 <= cfg.weaken_drop <= 1
    assert 0 <= cfg.recover_band <= 1


# ------------------------------------------------------- evaluation
def test_verdict_huge_and_string_r_never_ready():
    slot = {"evaluated": 100, "take_r": [1e308] * 20,
            "take_hits": 20, "abstain_r": [-1e308] * 20,
            "abstain_hits": 0}
    assert verdict_for(slot)[0] != "ready"
    slot = {"evaluated": "100", "take_r": ["5"] * 20,
            "take_hits": "20", "abstain_r": [0] * 20,
            "abstain_hits": 0}
    assert verdict_for(slot)[0] == "insufficient_data"


def test_verdict_hits_derived_from_r_not_stored_claim():
    # Stored hits claim takes all hit / abstains none; the R
    # values say the opposite on hit rate.
    slot = {"evaluated": 100, "take_r": [1.0] * 10 + [-0.1] * 10,
            "take_hits": 20, "abstain_r": [0.5] * 20,
            "abstain_hits": 0}
    verdict, reason = verdict_for(slot)
    assert verdict == "not_ready"
    assert "INVERTED" in reason


def test_evaluation_junk_state_never_crashes():
    assert snapshot({"routes": "junk", "pending": "junk"})
    out = accumulate({"routes": [], "pending": {},
                      "folded_keys": 123}, "junk")
    assert out["routes"]


def test_evaluation_respelled_ts_is_one_candidate():
    pb = RANGE_PLAYBOOKS[0]

    def row(ts, decision="take"):
        return {"type": "judgment", "ts": ts, "playbook": pb,
                "judgment": {"authority_route": pb,
                             "decision": decision,
                             "expected_r": 0.5, "confidence": 0.5}}

    state = new_state()
    # Same instant respelled, distinct verdict: one candidate,
    # counted duplicate, never double-graded.
    accumulate(state, [row("2026-01-01T00:00:00+00:00"),
                       row("2026-01-01T00:00:00Z", "abstain")],
               now="2026-01-01T01:00:00+00:00")
    slot = state["routes"][pb]
    assert slot["evaluated"] == 1
    assert slot["duplicate_key_records"] == 1
    # The ambiguous key resolves as excluded, never graded.
    assert state["pending"] == []
    assert slot["take_r"] == [] and slot["abstain_r"] == []


def test_evaluation_future_judgment_not_carried():
    pb = RANGE_PLAYBOOKS[0]
    state = new_state()
    accumulate(state, [{
        "type": "judgment", "ts": "2999-01-01T00:00:00+00:00",
        "playbook": pb,
        "judgment": {"authority_route": pb, "decision": "take",
                     "expected_r": 0.5, "confidence": 0.5}}],
        now="2026-01-01T00:00:00+00:00")
    assert state["pending"] == []
    assert state["window_start"] is None


# ------------------------------------------------------- opportunity
def test_avoidability_forged_outcome_and_respelled_reason():
    cf = Counterfactual(outcome="win_minted")
    assert classify_avoidability(
        reason_code="desk.x", counterfactual=cf)[0] == "pending"
    cf = Counterfactual(outcome="tp1_hit", tp1_hit=True,
                        entry_filled=True)  # judge7c pin true
    assert classify_avoidability(
        reason_code="market_closed ",
        counterfactual=cf)[0] == "unavoidable"
    verdict, reason = classify_avoidability(
        reason_code="risk.geometry", counterfactual=cf,
        inv_x=float("nan"), tgt_x=2.0)
    assert verdict == "correct_refusal"
    assert "nan" not in reason


def test_counterfactual_bar_order_duplicates_and_close_range():
    bars = [
        {"time": "2026-01-01T00:02:00+00:00", "high": 103,
         "low": 100.5, "close": 102},
        {"time": "2026-01-01T00:01:00+00:00", "high": 100.5,
         "low": 99.5, "close": 100},
        # Duplicate instant claiming a stop-out: first bar wins.
        {"time": "2026-01-01T00:01:00Z", "high": 100.5,
         "low": 98, "close": 99},
        # Close outside its own range: corrupt bar, absent.
        {"time": "2026-01-01T00:03:00+00:00", "high": 100.5,
         "low": 99.5, "close": 1000},
    ]
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=99, targets=[103, 102],
        bars=bars,
        missed_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert cf.outcome == "tp2_hit"
    assert cf.entry_bar_ts.startswith("2026-01-01T00:01")
    assert math.isfinite(cf.realized_r)


def test_counterfactual_huge_spread_and_naive_missed_at():
    bars = [{"time": "2026-01-01T00:01:00+00:00", "high": 103,
             "low": 99.5, "close": 102}]
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=99, targets=[102],
        bars=bars, spread_points=1e308,
        missed_at=datetime(2026, 1, 1))
    assert cf.outcome == "unresolved"


def test_missed_summary_forged_r_never_mints_cost():
    tracker = MissedTracker()
    miss = tracker.record_miss(
        key="k", playbook="p", direction=1, entry_ref=100,
        invalidation=99, targets=[102], atr=1, trigger_tf="M5",
        score=1e308, reason_code="desk.x",
        missed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        inv_x=-5, tgt_x=1e308)
    assert miss.score is None
    assert miss.inv_x is None and miss.tgt_x is None
    miss.avoidability = "avoidable"
    miss.counterfactual = Counterfactual(
        outcome="tp1_hit", realized_r=1e308)
    assert tracker.summary()["avoidable_cost_r"] == 0.0


# ------------------------------------------------------- composed
def test_composed_forged_context_cannot_fund_a_take():
    """Forged situation + relationships + respelled evidence +
    epsilon geometry, composed: no net vote, no confluence
    vote, no ready entry."""
    sit = _mc_situation([
        {"htf": "D1", "ltf": "H4", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "H4", "ltf": "H1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}}], bias=-1)
    snap = build_market_context_snapshot(sit, as_of=NOW,
                                         direction=1)
    contrib = situation_contribution(
        {"per_tf": {"D1": {"direction_word": "down"},
                    **{f"X{i}": {"direction_word": "up"}
                       for i in range(9)}}},
        intended_tf="M5", direction=1)
    out = assess_opportunity(
        playbook="p", direction=1, entry=100,
        invalidation=100 - 1e-9, broker_stop=99, targets=[102],
        confluence_pieces=["trendline", "Trendline", "fib_flip"])
    assert snap["confluence"]["direction"] == 0
    assert contrib["alignment"]["net"] == -1
    assert len(out.evidence) == 1
    assert out.entry_decision == "invalidated"
