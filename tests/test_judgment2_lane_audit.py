"""Judgment lane 2 audit: degenerate direction/reads/config
never fabricate a take, a bonus, or a confluence vote."""
from types import SimpleNamespace

from goldenswing.confluence import (
    ConfluenceConfig,
    ConfluenceEngine,
    _signal_bonuses,
    cost_gate_ok,
    forecast_agreement,
    trap_bonuses,
)
from goldenswing.execution.judgment import (
    DecisionStructure,
    measure_decision_structure,
    verdict_from_structure,
)
from goldenswing.execution.market_context import (
    build_market_context_snapshot,
    compute_anchor,
)
from goldenswing.v2_confluence.engine import (
    ConfluenceZone,
    Factor,
    dedupe_cross_category,
    is_high_quality,
    score_confluence,
)

TAKE = [("displacement", 1, "x"), ("htf_bias", 1, "y")]
CAND = {"direction": 1, "entry": 100.0, "stop": 90.0}


def _verdict(reads=TAKE, **cand):
    return verdict_from_structure(
        DecisionStructure(reads=reads), {**CAND, **cand})


def test_direction_exactly_pm1():
    for bad in (1.9, True, "1", "x", float("nan"), float("inf"), 2):
        assert _verdict(direction=bad)["decision"] == "abstain"
    assert _verdict(direction=1.0)["decision"] == "take"


def test_reversal_string_false_not_reversal():
    reads = [("displacement", 1, "x"), ("htf_bias", -1, "y"),
             ("tf_agreement", -1, "z")]
    assert _verdict(reads, reversal="false")["decision"] == "abstain"
    assert _verdict(reads, reversal=True)["decision"] == "take"


def test_negative_prices_no_trade():
    assert _verdict(entry=-100.0, stop=-110.0)["decision"] == "abstain"


def test_malformed_and_bool_reads_no_evidence():
    assert _verdict([("displacement", True, "x"),
                     ("htf_bias", True, "y")])["decision"] == "abstain"
    assert _verdict([("displacement", 1)])["decision"] == "abstain"
    assert _verdict("junk")["decision"] == "abstain"
    # A read stated in BOTH directions contradicts itself and
    # votes neither way (judge8a): displacement drops out,
    # leaving htf_bias alone — no reaction, below the
    # 2-read floor, abstain (first-voice-wins took this).
    assert _verdict([("displacement", 1, "x"),
                     ("displacement", -1, "y"),
                     ("htf_bias", 1, "z")])["decision"] == "abstain"
    # Distinct agreeing reads still take.
    assert _verdict([("displacement", 1, "x"),
                     ("htf_bias", 1, "z")])["decision"] == "take"


def test_expected_r_finite_positive_only():
    for kw in ({"room_r": float("nan")}, {"room_r": -2.0},
               {"target_level": float("inf")}):
        v = verdict_from_structure(
            DecisionStructure(reads=TAKE, **kw), CAND)
        assert v["expected_r"] is None


def test_measure_junk_inputs_total():
    s = measure_decision_structure(
        candidate={"direction": "x", "targets": "123"},
        evidence="junk", context=None, frames="junk",
        reader="junk", decision="junk")
    assert s.reads == [] and s.target_level is None
    s = measure_decision_structure(
        candidate={**CAND, "targets": [95.0, 120.0]},
        evidence={"observed": {"bias_d1": True, "bias_h4": True}},
        context={})
    assert s.target_level == 120.0  # behind-entry masks nothing
    assert s.reads == []  # bool bias is no bias


def test_anchor_confidence_share_only():
    a = compute_anchor(bias_d1=1, bias_h4=1,
                       regime_conf_d1=float("inf"), direction=1)
    assert a["strength"] is None
    a = compute_anchor(bias_d1=True, bias_h4=True,
                       regime_conf_d1=5, direction=True)
    assert a["side"] == 0 and a["action"] == "no_direction"
    a = compute_anchor(bias_d1=1, bias_h4=1, regime_conf_d1=0.8,
                       regime_conf_h4=0.6, direction=1,
                       anchor_independent="false")
    assert a["strength"] == 0.7 and a["action"] == "with"


def test_snapshot_confluence_duplicate_pair_counts_once():
    rel = {"htf": "D1", "ltf": "H4", "kind": "aligned",
           "evidence": {"bias_h": 1, "bias_l": 1}}
    # A directional kind needs measured TF states behind it
    # (judge8c: aligned with no states is unchecked evidence
    # and drops) — give D1/H4 bias-1 states closed by as_of.
    sit = {"per_tf": {
               "D1": {"bias": 1,
                      "last_close": "2026-09-15T00:00:00+00:00"},
               "H4": {"bias": 1,
                      "last_close": "2026-09-16T04:00:00+00:00"}},
           "relationships": [rel, dict(rel)]}
    snap = build_market_context_snapshot(
        sit, as_of="2026-09-16T08:15:00+00:00", direction=1)
    assert len(snap["relationships"]) == 1
    assert snap["confluence"]["score"] == 1
    assert snap["confluence"]["direction"] == 0


def test_snapshot_unparseable_as_of_excludes_all():
    sit = {"per_tf": {"D1": {"bias": 1,
                             "last_close": "2999-01-01T00:00:00+00:00"}},
           "relationships": "junk"}
    snap = build_market_context_snapshot(sit, as_of="junk",
                                         direction=1)
    assert snap["bias_d1"] is None
    assert "D1" in snap["excluded_tfs"]
    assert snap["relationships"] == []


def _sig(**kw):
    base = {"direction": 1, "invalidation": 90.0,
            "targets": [120.0], "kind": "x"}
    base.update(kw)
    return SimpleNamespace(**base)


def test_cost_gate_degenerate_config_still_gates():
    tight = _sig(invalidation=99.99, targets=[100.05])
    for cfg in (ConfluenceConfig(cost_bps=float("nan")),
                ConfluenceConfig(cost_bps=-100.0),
                ConfluenceConfig(min_net_tp1_r=float("nan"))):
        ok, _ = cost_gate_ok(tight, 100.0, cfg)
        assert not ok
    cfg = ConfluenceConfig()
    cfg.cost_bps = float("nan")  # mutated after construction
    assert not cost_gate_ok(tight, 100.0, cfg)[0]
    assert cost_gate_ok(_sig(), 100.0, ConfluenceConfig())[0]
    assert not cost_gate_ok(_sig(direction=True), 100.0,
                            ConfluenceConfig())[0]
    assert not cost_gate_ok(_sig(invalidation=110.0), 100.0,
                            ConfluenceConfig())[0]


def test_config_sanitized_to_defaults():
    cfg = ConfluenceConfig(bonus_aoc=float("inf"),
                           forecast_top_pct=200.0,
                           magnet_tol_atr=-1.0)
    assert cfg.bonus_aoc == 4.0
    assert cfg.forecast_top_pct == 10.0
    assert cfg.magnet_tol_atr == 0.5


def test_forecast_top_pct_degenerate_no_agreement():
    hs = SimpleNamespace(tag="a", rank=lambda d, i: 0.0)
    table = SimpleNamespace(scores={24: hs, 72: hs})
    assert forecast_agreement(0, 1, table, top_pct=200.0)[0] == 0
    assert forecast_agreement(0, 0, table)[0] == 0
    assert forecast_agreement(0, 1, table, top_pct=10.0)[0] == 0


def test_negative_index_no_future_bonus_or_session():
    state = SimpleNamespace(session="london", features=None,
                            atr=1.0, close=100.0, active_fvgs=[])
    ctx = SimpleNamespace(states=[state])
    sig = SimpleNamespace(kind="x", factors=[], entry_ref=100.0)
    assert _signal_bonuses(-1, 1, sig, ctx,
                           ConfluenceConfig()) == (0.0, [])
    pb = SimpleNamespace(session_scope="london")
    assert not ConfluenceEngine._session_allowed(pb, -1, ctx)[0]
    assert ConfluenceEngine._session_allowed(pb, 0, ctx)[0]


def test_trap_direction_zero_no_short_bonus():
    ctx = SimpleNamespace(trap_features=None, df=None)
    assert trap_bonuses(0, 0, "trendline_retest", ctx,
                        ConfluenceConfig())[0] == 0.0


def test_v2_degenerate_no_fabricated_zone():
    z = score_confluence(
        100.0,
        structure=[Factor("structure", 5000.0, 1, "support")],
        fib=[Factor("fib", -5000.0, 2, "0.618")],
        atr=float("inf"))
    assert z.score == 0 and z.top == z.bottom == 100.0
    z = score_confluence(float("nan"), atr=1.0)
    assert z.score == 0 and z.mid == 0.0
    z = score_confluence(
        100.0, structure=[Factor("junk", 100.0, 1, "x")], atr=10.0)
    assert z.score == 0
    assert not is_high_quality(ConfluenceZone(1, 0, 0.5, 0),
                               min_factors=-1)


def test_v2_dedupe_never_mutates_inputs():
    f1 = Factor("fvg", 100.0, 1, "bullish")
    f2 = Factor("structure", 100.0, 1, "support")
    out1, _ = dedupe_cross_category([f1, f2])
    out2, _ = dedupe_cross_category([f1, f2])
    assert f1.label == "bullish"
    assert out1[0].label == out2[0].label == "bullish+support"


def test_v2_score_is_pillars_not_factor_count():
    z = score_confluence(
        100.0,
        structure=[Factor("structure", 99.0, 1, "support"),
                   Factor("structure", 101.0, 2, "support")],
        atr=10.0, tol_atr=0.3)
    assert z.score == 1
