"""The D1+H4 anchor (gs-core v0.3 port): the one cross-timeframe rule the
data supports, inside the Python engine's judgment record.

Reference: gs-core/src/relations.rs ``relate()`` (anchor = D1+H4 continuous
biases agree in sign, each |bias| > 0.15) and
gs-core/reference/relations_research.py (sweep & reclaim against H4 bias,
train -0.40 ATR, test -0.45 ATR — the only reliably significant hypothesis).

The Python engine's snapshot carries DISCRETE D1/H4 bias (-1/0/1), not the
Rust continuous bias — so the Python anchor is: side = sign agreement of
the discrete biases (both ±1 and equal — exactly the Rust rule with
|bias| = 1 > 0.15); strength = mean D1/H4 regime_confidence when measured,
else None (never invented).

These tests pin:
- ``compute_anchor``: side / strength / action / reason for every shape
  (with, against, no anchor, no direction, anchor-independent);
- the anchor block on the judgment structure AND the verdict's market_state
  (always present, never a second vote — the existing ``htf_bias`` read
  already votes the D1+H4 agreement once);
- an abstain against the anchor NAMES the anchor in its reason;
- a take with the anchor does not (take reasons are untouched);
- the ``anchor_independent`` flag rides the snapshot so both rungs read it
  from the same JSON;
- strict mode (Go + Python) agrees on an anchor-bearing verdict.
"""
from __future__ import annotations

import pytest

from goldenswing.execution.judgment import (
    evaluate_judgment,
    measure_decision_structure,
    verdict_from_structure,
)
from goldenswing.execution.judgment_go import (
    evaluate_judgment_rung,
    go_available,
)
from goldenswing.execution.market_context import (
    build_market_context_snapshot,
    compute_anchor,
)


# ------------------------------------------------------------ fixtures
def _candidate(**kw):
    base = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
            "targets": [3920.0], "score": 72.0,
            "asymmetry_score": 72.0, "sleeve_base_score": 60.0,
            "score_components": None, "factors": [], "index": 5}
    base.update(kw)
    return base


def _evidence(*, market_context=None, observed=None, inferred=None):
    return {
        "supporting": [], "contradictory": [],
        "evidence_groups": {}, "independent_evidence_groups": [],
        "observed": observed or {
            "entry": 3900.0, "stop": 3890.0, "stop_dist": 10.0,
            "session_bucket": "overlap"},
        "inferred": inferred or {
            "score_total": 72.0, "score_flipped": False,
            "regime": "clean_trend", "posture": "TREND_PULLBACK",
            "journey_state": "with_journey", "room_r": 2.0},
        **({"market_context": market_context}
           if market_context is not None else {}),
    }


def _decision(**kw):
    base = {"result": "accepted", "reason_code": None,
            "order_result": "filled",
            "floor_result": {"floor": 55.0, "total": 72.0,
                             "path": "INTRADAY_CONTINUATION"}}
    base.update(kw)
    return base


_TREND_CTX = {"regime": "up/clean_trend/normal/accumulation/overlap",
              "posture": "TREND_PULLBACK", "day_type": "trend",
              "adr_pct": 40.0, "adr_state": "open", "session": "overlap",
              "smt": None}


def _snapshot(*, d1=1, h4=1, conf_d1=0.8, conf_h4=0.6,
              independent=False, playbook="qm_m5"):
    """A hand-built MarketContextSnapshot (v1 shape) with the D1/H4
    biases and regime confidences the anchor reads."""
    per_tf = {}
    for tf, bias, conf in (("D1", d1, conf_d1), ("H4", h4, conf_h4)):
        per_tf[tf] = {
            "bar_timestamp": "2026-09-11T08:00:00+00:00",
            "freshness_s": 60.0, "bias": bias,
            "direction_word": "up" if bias == 1 else "down",
            "structure_phase": "clean_trend",
            "regime_label": "up/clean_trend/normal/accumulation/overlap",
            "regime_confidence": conf,
            "volatility_state": "normal", "volatility_atr_ratio": 1.0,
            "momentum_band": "normal", "momentum_displacement": None,
            "phase_label": None, "readiness": "ready", "bars": 100,
        }
    return {
        "version": 1, "situation_id": "sit-anchor-test",
        "created_at": "2026-09-11T08:40:00+00:00",
        "as_of": "2026-09-11T08:40:00+00:00",
        "max_bar_ts": "2026-09-11T08:00:00+00:00",
        "per_tf": per_tf, "relationships": [],
        "bias_d1": d1, "bias_h4": h4,
        "tf_agreement": {"agree": ["D1", "H4"], "conflict": [],
                         "absent": [], "majority": 1, "note": ""},
        "confluence": {"score": 2, "votes": {}, "note": ""},
        "role_map": None, "playbook": playbook,
        "excluded_tfs": [], "anchor_independent": independent,
    }


# ------------------------------------------------------------ compute_anchor
def test_anchor_agreement_up_has_side_and_strength():
    a = compute_anchor(bias_d1=1, bias_h4=1, regime_conf_d1=0.8,
                       regime_conf_h4=0.6, direction=1)
    assert a["side"] == 1
    assert a["strength"] == pytest.approx(0.7)
    assert a["d1_bias"] == 1 and a["h4_bias"] == 1
    assert a["action"] == "with"
    assert "D1+H4 anchor +1" in a["reason"]


def test_anchor_agreement_down_against_a_long():
    a = compute_anchor(bias_d1=-1, bias_h4=-1, regime_conf_d1=0.9,
                       regime_conf_h4=0.7, direction=1)
    assert a["side"] == -1
    assert a["strength"] == pytest.approx(0.8)
    assert a["action"] == "against"
    assert "against" in a["reason"]


def test_anchor_disagreement_is_no_anchor():
    a = compute_anchor(bias_d1=1, bias_h4=-1, direction=1)
    assert a["side"] == 0
    assert a["strength"] is None
    assert a["action"] == "no_anchor"
    assert "do not agree" in a["reason"]


def test_anchor_absent_bias_is_no_anchor():
    a = compute_anchor(bias_d1=None, bias_h4=1, direction=-1)
    assert a["side"] == 0
    assert a["action"] == "no_anchor"


def test_anchor_strength_none_when_confidence_unmeasured():
    a = compute_anchor(bias_d1=1, bias_h4=1, regime_conf_d1=None,
                       regime_conf_h4=None, direction=1)
    assert a["side"] == 1
    # Strength is a measurement, never invented.
    assert a["strength"] is None
    assert "strength unmeasured" in a["reason"]


def test_anchor_strength_uses_measured_half_only():
    a = compute_anchor(bias_d1=1, bias_h4=1, regime_conf_d1=0.8,
                       regime_conf_h4=None, direction=1)
    assert a["strength"] == pytest.approx(0.8)


def test_anchor_no_direction_when_candidate_has_none():
    a = compute_anchor(bias_d1=1, bias_h4=1, direction=0)
    assert a["side"] == 1
    assert a["action"] == "no_direction"


def test_anchor_independent_playbook_names_it():
    a = compute_anchor(bias_d1=-1, bias_h4=-1, direction=1,
                       anchor_independent=True)
    assert a["side"] == -1
    assert a["action"] == "independent"
    assert "independent" in a["reason"]


# ------------------------------------------------------------ structure + verdict
def test_anchor_block_rides_structure_and_market_state():
    mc = _snapshot()
    structure = measure_decision_structure(
        candidate=_candidate(), evidence=_evidence(market_context=mc),
        context=_TREND_CTX, decision=_decision())
    assert structure.anchor["side"] == 1
    assert structure.anchor["strength"] == pytest.approx(0.7)
    assert structure.anchor["action"] == "with"
    assert structure.to_dict()["anchor"] == structure.anchor
    verdict = verdict_from_structure(structure, _candidate())
    assert verdict["market_state"]["anchor"] == structure.anchor
    # The anchor adds NO second vote: the D1+H4 agreement is one
    # htf_bias read, exactly as before.
    htf = [r for r in structure.reads if r[0] == "htf_bias"]
    assert len(htf) == 1 and htf[0][1] == 1


def test_anchor_from_observed_biases_when_no_snapshot():
    structure = measure_decision_structure(
        candidate=_candidate(),
        evidence=_evidence(observed={
            "entry": 3900.0, "stop": 3890.0, "stop_dist": 10.0,
            "bias_d1": -1, "bias_h4": -1,
            "session_bucket": "overlap"}),
        context=_TREND_CTX, decision=_decision())
    assert structure.anchor["side"] == -1
    # No snapshot, no regime confidence: strength unmeasured.
    assert structure.anchor["strength"] is None
    assert structure.anchor["action"] == "against"


def test_abstain_against_the_anchor_names_it():
    mc = _snapshot(d1=1, h4=1)
    verdict = evaluate_judgment(
        candidate=_candidate(direction=-1, entry=3900.0, stop=3910.0,
                             targets=[3880.0]),
        decision=_decision(), evidence=_evidence(market_context=mc),
        context=_TREND_CTX)
    assert verdict["decision"] == "abstain"
    assert "fights the measured direction" in verdict["reason"]
    assert "D1+H4 anchor +1 against" in verdict["reason"]
    assert verdict["market_state"]["anchor"]["action"] == "against"


def test_take_with_the_anchor_does_not_name_it_in_the_reason():
    import pandas as pd

    def _frame(closes, *, rng=2.0):
        rows = [{"open": c - 0.2, "high": c + rng / 2,
                 "low": c - rng / 2, "close": c, "volume": 100}
                for c in closes]
        return pd.DataFrame(rows)

    mc = _snapshot(d1=1, h4=1)
    up = _frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    verdict = evaluate_judgment(
        candidate=_candidate(), decision=_decision(),
        evidence=_evidence(market_context=mc), context=_TREND_CTX,
        frames={"H1": up}, entry_tf="H1")
    assert verdict["decision"] == "take"
    assert verdict["market_state"]["anchor"]["action"] == "with"
    # Take reasons are untouched by the anchor clause.
    assert "anchor" not in verdict["reason"]


def test_abstain_for_an_independent_playbook_does_not_name_it():
    mc = _snapshot(d1=1, h4=1, independent=True)
    verdict = evaluate_judgment(
        candidate=_candidate(direction=-1, entry=3900.0, stop=3910.0,
                             targets=[3880.0]),
        decision=_decision(), evidence=_evidence(market_context=mc),
        context=_TREND_CTX)
    assert verdict["decision"] == "abstain"
    assert verdict["market_state"]["anchor"]["action"] == "independent"
    assert "anchor" not in verdict["reason"]


# ------------------------------------------------------------ snapshot flag
def test_snapshot_carries_anchor_independent_from_the_registry(
        monkeypatch):
    from goldenswing.execution import playbook_registry as reg
    from goldenswing.playbooks.base import Playbook

    # Strict spec identity: a live concrete Playbook subclass
    # whose declared name matches the spec name.
    class _Dummy(Playbook):
        name = "sweep_test"
        live = True
        # Spec construction now refuses junk gate attrs: a
        # live playbook must declare what it fishes for.
        description = "anchor-independence probe"
        context_description = "probe context"

        def candidates(self, ctx):
            return []

        def check_live_signal(self, signal, ctx, context=None):
            # Declared gate (round8: the inherited base pass
            # registers nothing) — a probe never trades.
            return False, "anchor probe: no live gate facts"

    spec = reg.PlaybookSpec(
        name="sweep_test", playbook_class=_Dummy, native_tf="M5",
        route="native", anchor_independent=True)
    # _BY_NAME is an immutable mappingproxy; swap in a copy
    # carrying the probe spec (monkeypatch restores the original).
    from types import MappingProxyType

    monkeypatch.setattr(
        reg, "_BY_NAME",
        MappingProxyType({**reg._BY_NAME, "sweep_test": spec}))
    # A minimal situation dict (the builder only reads per_tf +
    # relationships + id); the flag comes from the registry.
    situation = {
        "situation_id": "sit-flag-test",
        "created_at": "2026-09-11T08:40:00+00:00",
        "per_tf": {},
        "relationships": [],
    }
    snap = build_market_context_snapshot(
        situation, as_of="2026-09-11T08:40:00+00:00",
        direction=1, playbook="sweep_test")
    assert snap is not None
    assert snap["anchor_independent"] is True
    snap2 = build_market_context_snapshot(
        situation, as_of="2026-09-11T08:40:00+00:00",
        direction=1, playbook="qm_m5")
    assert snap2["anchor_independent"] is False


# ------------------------------------------------------------ strict-mode Go parity
def test_strict_mode_agrees_on_an_anchor_bearing_verdict(monkeypatch):
    if not go_available():
        pytest.skip("Go judgment binary absent — build it first")
    monkeypatch.setenv("GS_JUDGMENT_STRICT", "1")
    mc = _snapshot(d1=1, h4=1)
    verdict = evaluate_judgment_rung(
        candidate=_candidate(direction=-1, entry=3900.0, stop=3910.0,
                             targets=[3880.0]),
        decision=_decision(), evidence=_evidence(market_context=mc),
        context=_TREND_CTX)
    assert verdict["decision"] == "abstain"
    assert verdict["market_state"]["anchor"]["side"] == 1
    assert "D1+H4 anchor +1 against" in verdict["reason"]
