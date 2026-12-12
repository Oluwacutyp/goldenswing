"""Validity as continuous re-judgment (owner corrections
2026-12-12): no bar-count expiry, no fixed checklist — conviction
moves with weighted evidence, age argues with value zero,
outcomes teach the weights."""
import pytest

from goldenswing.execution import validity as V


def _judge(state, evidence, weights=None):
    return V.rejudge(state, evidence,
                     weights or V.EvidenceWeights())


def test_neutral_evidence_never_ages_out():
    state = V.ValidityState(prior=0.6)
    for age in range(500):  # ~3 weeks of H1 bars
        verdict = _judge(state, [V.Evidence("age", 0.0,
                                            f"{age} bars")])
        assert verdict.alive
    assert state.conviction == pytest.approx(0.5, abs=0.02)


def test_sustained_contrary_evidence_collapses():
    state = V.ValidityState.from_score(90.0)  # strong at birth
    verdict = None
    for _ in range(30):
        verdict = _judge(state, [
            V.Evidence("bias_alignment", -0.8, "HTF flipped"),
            V.Evidence("structure", -0.7, "LH/LL"),
            V.Evidence("rescore", -0.7, "setup gone")])
        if not verdict.alive:
            break
    assert verdict is not None and not verdict.alive
    assert "bias_alignment" in verdict.kill_detail()


def test_supportive_evidence_raises_conviction():
    state = V.ValidityState(prior=0.5)
    for _ in range(10):
        verdict = _judge(state, [
            V.Evidence("bias_alignment", 0.8),
            V.Evidence("rescore", 0.6)])
    assert verdict.conviction > 0.7
    assert "bias_alignment" in verdict.keep_detail()


def test_overwhelming_evidence_collapses_same_bar():
    state = V.ValidityState.from_score(95.0)
    verdict = _judge(state, [
        V.Evidence("invalidation_breach", -1.0,
                   "close through invalidation", force=-4.0)])
    assert not verdict.alive
    assert "invalidation_breach" in verdict.kill_detail()


def test_age_never_learns_a_voice():
    weights = V.EvidenceWeights()
    deltas = weights.learn(
        [V.Evidence("age", 0.0), V.Evidence("rescore", -0.7)],
        conviction=0.6, outcome_valid=False)
    assert "age" not in deltas
    assert weights.weight("age") == 0.0


def test_weights_learn_from_outcomes():
    weights = V.EvidenceWeights()
    before = weights.weight("bias_alignment")
    # Bias argued for a setup that proved valid: weight grows.
    weights.learn([V.Evidence("bias_alignment", 0.8)],
                  conviction=0.5, outcome_valid=True)
    assert weights.weight("bias_alignment") > before
    # Bias argued for a setup that proved invalid: weight falls.
    mid = weights.weight("bias_alignment")
    weights.learn([V.Evidence("bias_alignment", 0.8)],
                  conviction=0.8, outcome_valid=False)
    assert weights.weight("bias_alignment") < mid
    # Bounded, sign never flips.
    for _ in range(500):
        weights.learn([V.Evidence("bias_alignment", 1.0)],
                      conviction=0.99, outcome_valid=False)
    assert V.WEIGHT_MIN <= weights.weight("bias_alignment") \
        <= V.WEIGHT_MAX


def test_weights_persist_round_trip():
    weights = V.EvidenceWeights()
    weights.learn([V.Evidence("structure", 0.5)],
                  conviction=0.5, outcome_valid=True)
    restored = V.EvidenceWeights.from_dict(weights.to_dict())
    assert restored.weight("structure") == pytest.approx(
        weights.weight("structure"))
    assert restored.outcomes == 1


def test_open_registry_new_reason_enters_at_full_voice():
    # A producer nobody shipped: registering it adds a reason a
    # setup can live or die, at weight 1.0, learnable.
    def _moon_phase(ctx):
        return V.Evidence("moon_phase", -1.0, "test producer")

    V.register_producer(_moon_phase)
    try:
        evidence = V.gather_evidence({"direction": 1,
                                      "level": 100.0})
        assert any(e.name == "moon_phase" for e in evidence)
        assert V.EvidenceWeights().weight("moon_phase") == 1.0
    finally:
        V._PRODUCERS.remove(_moon_phase)


def test_producer_crash_abstains():
    def _boom(ctx):
        raise RuntimeError("boom")

    V.register_producer(_boom)
    try:
        evidence = V.gather_evidence({"direction": 1,
                                      "level": 100.0,
                                      "age_bars": 3})
        assert any(e.name == "age" for e in evidence)
    finally:
        V._PRODUCERS.remove(_boom)


def test_invalidation_intact_is_neutral_not_support():
    evidence = V.gather_evidence({
        "direction": 1, "level": 100.0, "invalidation": 95.0,
        "price": 102.0, "atr": 2.0})
    inv = [e for e in evidence
           if e.name == "invalidation_breach"]
    assert inv and inv[0].value == 0.0
    breached = V.gather_evidence({
        "direction": 1, "level": 100.0, "invalidation": 95.0,
        "price": 94.0, "atr": 2.0})
    inv = [e for e in breached
           if e.name == "invalidation_breach"]
    assert inv and inv[0].value == -1.0 and inv[0].force < 0


def test_limit_displacement_toward_level_supports():
    # For a resting limit, displacement toward the level is
    # liquidity arriving; for a stop it is the breakout failing.
    frame = {"open": [100.0] * 10,
             "high": [101.0] * 10, "low": [97.0] * 10,
             "close": [98.0] * 10}
    base = {"direction": 1, "level": 97.0, "invalidation": 94.0,
            "price": 98.0, "atr": 2.0,
            "frames": {"H1": frame}, "entry_tf": "H1"}
    limit_ev = [e for e in V.gather_evidence(
        {**base, "kind": "limit"})
        if e.name == "opposing_displacement"]
    stop_ev = [e for e in V.gather_evidence(
        {**base, "kind": "stop"})
        if e.name == "opposing_displacement"]
    assert limit_ev[0].value > 0
    assert stop_ev[0].value < 0


def test_age_weight_stays_zero_after_persist_roundtrip():
    from goldenswing.execution.validity import EvidenceWeights
    w = EvidenceWeights.from_dict(
        {"weights": {"age": 0.0}, "outcomes": 3})
    assert w.weight("age") == 0.0


def test_volatility_producer_fed_by_runner_ctx():
    # _validity_ctx must supply atr_ratio/recent_move_atr or the
    # volatility producer abstains on every live re-judgment.
    import inspect

    from goldenswing.execution import mt5_runner
    src = inspect.getsource(mt5_runner.MT5Runner._validity_ctx)
    assert "atr_ratio" in src and "recent_move_atr" in src
