"""NaN-class sweep: max(lo, min(hi, nan)) returns hi in Python —
full support / max score / max size from a corrupt read. Every
clamp seam must treat non-finite as neutral/absent, never maximal.
"""
import math

NAN = float("nan")
INF = float("inf")


def test_finite_clamp_seam():
    from goldenswing.finite import clamp_finite
    assert clamp_finite(NAN, -1.0, 1.0, 0.0) == 0.0
    assert clamp_finite(INF, -1.0, 1.0, 0.0) == 0.0
    assert clamp_finite(-INF, 0.0, 100.0, 50.0) == 50.0
    assert clamp_finite(2.0, -1.0, 1.0, 0.0) == 1.0
    assert clamp_finite(-2.0, -1.0, 1.0, 0.0) == -1.0
    assert clamp_finite(0.5, -1.0, 1.0, 0.0) == 0.5
    assert clamp_finite(None, -1.0, 1.0, 0.0) == 0.0


def test_conviction_score_nan_is_neutral_not_max():
    from goldenswing.execution.conviction import _score
    assert _score(NAN) == 50.0
    assert _score(INF) == 50.0
    assert _score(1.0) == 80.0


def test_asymmetry_clamp01_nan_is_zero():
    from goldenswing.live.asymmetry import _clamp01
    assert _clamp01(NAN) == 0.0
    assert _clamp01(INF) == 0.0
    assert _clamp01(0.5) == 0.5


def test_qm_clamp_nan_is_zero():
    from goldenswing.playbooks.qm_m5 import _clamp
    assert _clamp(NAN) == 0.0
    assert _clamp(0.5) == 0.5


def test_candle_evidence_nan_total_is_neutral(monkeypatch):
    import goldenswing.live.candle_evidence as ce
    monkeypatch.setitem(ce.BIAS_WEIGHTS, "M15", {"hammer": NAN})
    val, _ = ce.candle_value("M15", [("hammer", 1)], 1)
    assert val == 0.0


def test_evidence_score_nan_category_is_neutral():
    from goldenswing.live.evidence import EvidenceItem, score_evidence
    item = EvidenceItem(
        key="k", label="l", source="s", observed_at="2026-01-01",
        timeframe="M5", category="structure", correlation_group="g",
        stance="supports", strength=1.0)
    # weights already fail closed by raising; never maximal support
    import pytest
    with pytest.raises(ValueError):
        score_evidence([item], {"structure": NAN})


def test_validity_sigmoid_logit_nan_neutral():
    from goldenswing.execution.validity import _logit, _sigmoid
    assert _sigmoid(NAN) == 0.5
    assert _logit(NAN) == 0.0
    assert _sigmoid(0.0) == 0.5


def test_kelly_fraction_nan_full_is_floor_not_cap():
    # min(max(nan, floor), cap) == cap: corrupt Kelly sized maximally.
    from goldenswing.live.sizing import kelly_fraction
    rows = [{"r_net": NAN}, {"r_net": 2.0}, {"r_net": -1.0},
            {"r_net": 2.0}, {"r_net": -1.0}]
    out = kelly_fraction(rows, cap=0.02, min_n=2)
    assert math.isfinite(out["fraction"])
    assert out["fraction"] <= 0.02
