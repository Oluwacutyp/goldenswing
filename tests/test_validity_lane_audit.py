"""Validity lane audit: non-finite evidence must abstain
(neutral), never argue; one producer, one voice in rejudge;
persisted weights cannot be poisoned to dominance."""
import math

from goldenswing.execution.validity import (
    Evidence,
    EvidenceWeights,
    ValidityState,
    gather_evidence,
    rejudge,
)

NAN = float("nan")
INF = float("inf")


def test_nan_evidence_is_neutral_not_support():
    assert Evidence("bias_alignment", NAN).value == 0.0
    assert Evidence("x", INF).value == 0.0
    assert Evidence("x", -INF).value == 0.0
    assert Evidence("x", 0.0, force=NAN).force == 0.0
    assert Evidence("x", 0.0, force=INF).force == 0.0


def test_rejudge_nan_evidence_does_not_raise_conviction():
    st = ValidityState(prior=0.6)
    before = st.conviction
    v = rejudge(st, [Evidence("bias_alignment", NAN)],
                EvidenceWeights())
    assert math.isfinite(v.conviction)
    assert v.conviction <= before


def test_rejudge_nan_force_keeps_finite_conviction():
    st = ValidityState(prior=0.6)
    v = rejudge(st, [Evidence("invalidation_breach", -1.0,
                              force=NAN)], EvidenceWeights())
    assert math.isfinite(v.conviction)


def test_persisted_nan_weight_not_dominant():
    w = EvidenceWeights.from_dict(
        {"weights": {"bias_alignment": NAN, "structure": INF,
                     "age": 5.0}, "outcomes": 3})
    assert w.weight("bias_alignment") == 1.2  # default kept
    assert w.weight("structure") == 1.0
    assert w.weight("age") == 0.0


def test_weight_clamped_finite():
    assert EvidenceWeights(weights={"x": -2.0}).weight("x") >= 0.05
    assert EvidenceWeights(weights={"x": NAN}).weight("x") == 1.0
    assert EvidenceWeights(weights={"x": 99.0}).weight("x") <= 4.0


def test_nan_prior_and_logodds_default_alive():
    st = ValidityState(prior=NAN)
    assert st.alive and math.isfinite(st.conviction)
    st = ValidityState(log_odds=NAN)
    assert st.alive and math.isfinite(st.conviction)
    assert ValidityState.from_score(NAN).prior == 0.6
    assert ValidityState.from_score(INF).prior == 0.6


def test_duplicate_evidence_one_voice():
    one = ValidityState(prior=0.6)
    v1 = rejudge(one, [Evidence("structure", -1.0)],
                 EvidenceWeights())
    many = ValidityState(prior=0.6)
    v4 = rejudge(many, [Evidence("structure", -1.0)] * 4,
                 EvidenceWeights())
    assert v4.conviction == v1.conviction
    assert len(v4.movers) == 1


def test_volatility_and_rescore_nan_abstain():
    ev = gather_evidence({"direction": 1, "atr_ratio": NAN,
                          "recent_move_atr": NAN})
    assert not [e for e in ev if e.name == "volatility"]
    ev = gather_evidence({"direction": 1, "current_score": NAN,
                          "score_floor": 50.0})
    assert not [e for e in ev if e.name == "rescore"]


def test_learn_no_learnable_evidence_no_outcome():
    w = EvidenceWeights()
    assert w.learn([Evidence("age", 0.0)], conviction=0.6,
                   outcome_valid=True) == {}
    assert w.outcomes == 0


def test_age_weight_zero_and_neutral_lives():
    st = ValidityState(prior=0.9)
    for _ in range(500):
        v = rejudge(st, [Evidence("age", 0.0)],
                    EvidenceWeights())
    assert v.alive and abs(v.conviction - 0.5) < 0.01
