"""Judge4b degenerate fail-closed audit (desk slice B).

NaN/inf/bool/string/huge/negative/empty/duplicate/aliasing/
forged/stale inputs must never manufacture take/trust/pass/
healthy across consolidated_desk, desks, forecast_evidence,
judgment_brain, judgment_audit and judgment_go.
"""
import math

import pytest

from goldenswing.execution import desks
from goldenswing.execution import forecast_evidence as fe
from goldenswing.execution import judgment_audit as ja
from goldenswing.execution import judgment_brain as jb
from goldenswing.execution import judgment_go as jg
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskDecision,
    DeskProposal,
    OpportunityLedger,
    RiskAssessment,
    SetupLifecycle,
    TradeLifecycle,
)


def _prop(**kw):
    base = {"playbook": "qm_m15", "direction": 1, "entry": 4300.0,
            "stop": 4290.0, "tp1": 4320.0,
            "invalidation": "close below"}
    base.update(kw)
    return DeskProposal(**base)


def _setup(**kw):
    base = {"setup_id": "s1", "playbook": "qm_m15", "direction": 1,
            "entry": 4300.0, "invalidation": 4290.0,
            "broker_stop": 4285.0, "target": 4330.0,
            "ob_top": 4301.0, "ob_bottom": 4295.0}
    base.update(kw)
    return SetupLifecycle(**base)


_BAR = {"low": 4295.0, "high": 4305.0, "close": 4300.0}


# ------------------------------------------------ consolidated_desk
def test_lifecycle_rejected_decision_books_no_outcome():
    led = OpportunityLedger()
    dec = DeskDecision("REJECT", "no", RiskAssessment("LOW"),
                       _prop(), ledger=led)
    lc = TradeLifecycle(dec)
    for ev in ("SETUP", "CONFIRMED", "ACTIVATED"):
        lc.advance(ev)
    lc.advance("CLOSED", r=2.0)
    assert led.outcomes() == []
    assert led.stats()["closed"] == 0


def test_lifecycle_proposal_aliasing_cannot_forge_playbook():
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_prop())
    assert decision.decision == "PROPOSE"
    lc = TradeLifecycle(decision)
    decision.proposal.playbook = "forged_pb"
    decision.proposal.session = "london"
    for ev in ("SETUP", "CONFIRMED", "ACTIVATED"):
        lc.advance(ev)
    lc.advance("CLOSED", r=2.0)
    out = desk.ledger.outcomes()
    assert [o.playbook for o in out] == ["qm_m15"]


def test_setup_subtick_stop_rejected():
    with pytest.raises(ValueError):
        _setup(invalidation=4299.999999999,
               broker_stop=4299.999999998,
               target=4300.000000004)


def test_setup_conviction_out_of_unit_range_is_absent():
    s = _setup()
    assert s.on_bar(dict(_BAR), conviction=5.0) == "READY"
    assert s.conviction is None
    s2 = _setup()
    assert s2.on_bar(dict(_BAR), conviction=-5.0) == "READY"
    assert s2.conviction is None
    s3 = _setup()
    assert s3.on_bar(dict(_BAR), conviction=0.1) == "EXPIRED"


def test_reclaim_candidate_requires_a_real_sweep():
    # Constructed straight into INVALIDATED: no bar ever swept
    # past invalidation, so no sweep+reclaim candidate exists.
    s = _setup(initial_state="INVALIDATED")
    assert s.reclaim_candidate(dict(_BAR)) is None
    # A genuine sweep then reclaim still produces one.
    s2 = _setup()
    assert s2.on_bar({"low": 4280.0, "high": 4295.0,
                      "close": 4288.0}) == "INVALIDATED"
    cand = s2.reclaim_candidate(dict(_BAR))
    assert cand is not None and cand["sweep_extreme"] == 4280.0


def test_review_missed_bars_duplicate_bars():
    led = OpportunityLedger()
    led.record(_prop(), "REJECT", "no", "LOW")
    entry = led.entries()[0]
    ts = entry.ts + 3600
    # Duplicate timestamps with contradictory extremes: neither
    # copy is trustworthy evidence for that instant.
    assert led.review_missed_bars(
        [(ts, 4330.0, 4295.0), (ts, 4305.0, 4280.0)]) == []
    assert led.review_missed_bars([(ts, 4330.0, 4295.0)])[0] \
        .verdict == "MISSED"


# ------------------------------------------------ desks
def test_daily_loss_huge_gain_is_not_healthy():
    for pct in (1e308, 1e9, math.inf, "5"):
        state = desks.daily_loss_state(pct)
        assert state["halt"] is True and state["warning"] is True
    assert desks.daily_loss_state(2.0)["halt"] is False


def test_scalp_cap_tiny_sanitizes_to_default():
    assert desks.effective_max_hold_secs("scalp", 0.01) == 15 * 60
    assert desks.effective_max_hold_secs("scalp", 10.0) == 600


def _state(bias=1, atr=5.0, vel=0.3):
    return {"bias": bias, "regime_confidence": 0.9,
            "volatility": {"atr": atr},
            "phase": {"range_high": 4400.0, "range_low": 4200.0},
            "swings": {"confirmed_low": {"price": 4295.0},
                       "confirmed_high": {"price": 4350.0}},
            "last_structure_event": {"kind": "bos", "direction": 1},
            "momentum": {"velocity_atr": vel},
            "last_close": "t"}


def test_intraday_momentum_huge_is_absent():
    sit = {"per_tf": {tf: _state()
                      for tf in ("D1", "H4", "H1", "M15")}}
    sit["per_tf"]["M15"] = _state(vel=1e308)
    ev = desks.evaluate_desk("intraday", situation=sit,
                             price=4300.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    sit["per_tf"]["M15"] = _state(vel=0.3)
    ev = desks.evaluate_desk("intraday", situation=sit,
                             price=4300.0, spread=0.2, utc_hour=10)
    assert ev.plan is not None


def test_desk_state_mutated_identity_fails_closed():
    ds = desks.DeskState("scalp")
    ds.desk = "junk"
    ds.record_close(-1.0, 1000.0)  # must not raise
    assert ds.in_cooldown(1000.0) is True
    ds2 = desks.DeskState("scalp")
    ds2.stats = None
    ds2.record_close(-1.0, 1000.0)  # must not raise
    assert ds2.in_cooldown(1000.0) is True


# ------------------------------------------------ forecast_evidence
def _fblock(**over):
    b = {"group": "forecast_ensemble", "horizon": 24,
         "bar_time": "2026-11-03 10:00:00", "dir_rank": 90.0,
         "opp_rank": 10.0, "move_pressure": 90.0, "lean": 80.0,
         "stance": "supporting", "trust": "trusted",
         "direction": "up",
         "fresh": True, "fresh_gate": "live",
         "fresh_gate_variant": "expanding_all", "weighed": True,
         "text": "forecast up@24h rank 90 vs dn 10 "
                 "(pressure 90, trust trusted)"}
    b.update(over)
    return b


def test_forecast_merge_text_never_on_both_sides():
    text = _fblock()["text"]
    out = fe.merge_into_evidence({"contradictory": [text]},
                                 _fblock())
    assert out["supporting"] == [text]
    assert text not in out.get("contradictory", [])


def test_forecast_block_bar_time_bounded_and_safe():
    class Evil:
        def __str__(self):
            raise RuntimeError("boom")

    class R:
        bar_time = Evil()

        def rank(self, h, w):
            return 90.0 if w == "up" else 10.0

    block = fe.forecast_block(ranks=R(), direction=1, horizon=24,
                              fresh=True)
    assert block["bar_time"] is None

    class R2(R):
        bar_time = "x" * 100_000

    block = fe.forecast_block(ranks=R2(), direction=1, horizon=24,
                              fresh=True)
    assert block["bar_time"] is None


def test_trust_state_horizon_echo_bounded():
    st = fe.trust_state({}, 10 ** 400, "up")
    assert st["state"] == "unproven" and st["horizon"] == 0
    assert fe.trust_state({}, 24, "up")["horizon"] == 24


# ------------------------------------------------ judgment_audit
def test_calibration_tiny_r_does_not_poison_bucket():
    buckets = {}
    ja.calibration_add(buckets, confidence=0.9,
                       expected_r=4e-5, realized_r=4e-5)
    view = ja.calibration_view(buckets)
    assert view["0.75-1.01"]["n"] == 1
    assert view["0.75-1.01"]["hit_rate"] == 1.0
    # The bucket stays foldable afterwards.
    ja.calibration_add(buckets, confidence=0.9,
                       expected_r=None, realized_r=1.0)
    assert ja.calibration_view(buckets)["0.75-1.01"]["n"] == 2


def test_calibration_full_bucket_refuses_fold():
    buckets = {"0.75-1.01": {"n": 10_000_000, "hits": 5_000_000,
                             "sum_expected_r": 0.0,
                             "sum_realized_r": 0.0,
                             "expected_n": 0}}
    ja.calibration_add(buckets, confidence=0.9,
                       expected_r=None, realized_r=1.0)
    assert buckets["0.75-1.01"]["n"] == 10_000_000
    assert ja.calibration_view(buckets)["0.75-1.01"]["n"] \
        == 10_000_000


# ------------------------------------------------ judgment_brain
@pytest.mark.parametrize("decision,text", [
    ("take", "Don't take this trade."),
    ("take", "Never take it; stay out."),
    ("take", "Pass this trade."),
    ("take", "Avoid this trade entirely."),
    ("abstain", "Buy it now, long it."),
    ("abstain", "Sell it, short it."),
    ("TAKE", "Abstain, pass on it."),
    ("Abstain", "Take it, go long."),
])
def test_brain_contradiction_variants(decision, text):
    assert jb._contradicts(
        text, {"decision": decision, "direction": 1}) is True


def test_brain_provider_mutated_credentials_unavailable():
    p = jb.BrainJudgmentProvider(
        url="https://api.example.com", api_key="k", model="m")
    assert p.available() is True
    p.api_key = ["x"]
    assert p.available() is False
    p.api_key = "k\r\nInjected: 1"
    assert p.available() is False
    p.api_key, p.model = "k", {"a": 1}
    assert p.available() is False
    p.model, p.url = "m", 123
    assert p.available() is False


# ------------------------------------------------ judgment_go
@pytest.mark.parametrize("verdict", [
    {"decision": "take", "direction": 0, "confidence": 0.9,
     "reason": "x"},
    {"decision": "take", "direction": 1, "confidence": 0.9,
     "expected_r": -5.0, "reason": "x"},
    {"decision": "take", "direction": 1, "confidence": 0.9,
     "expected_r": 0.0, "reason": "x"},
    {"decision": "take", "direction": 1, "confidence": 0.9},
    {"decision": "take", "direction": 1, "confidence": 0.9,
     "reason": ""},
    {"decision": "abstain", "direction": 0, "confidence": 0.0,
     "reason": "   "},
])
def test_go_verdict_impossible_take_rejected(verdict):
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(verdict)


def test_go_verdict_sound_shapes_pass():
    # Full Python-rung verdict shape (intel5c): a minimal
    # {decision, direction, confidence, expected_r, reason}
    # dict is no longer a verdict, and confidence is capped
    # at the 0.75 read-share ceiling.
    def verdict(**kw):
        v = {"mode": "live", "rung": "code",
             "decision": "take", "direction": -1,
             "confidence": 0.75, "expected_r": 2.0,
             "confidence_basis": "read-share capped",
             "expected_r_basis": "geometric",
             "market_state": {},
             "structure": {"reads": [
                 {"name": "displacement", "direction": -1,
                  "note": "x"},
                 {"name": "htf_bias", "direction": -1,
                  "note": "y"}]},
             "reason": "structure supports",
             "reason_category": 4}
        v.update(kw)
        return v

    jg._validate_go_verdict(verdict())
    jg._validate_go_verdict(verdict(
        decision="abstain", direction=-1, confidence=0.75,
        reason="not enough"))
    jg._validate_go_verdict(verdict(
        decision="abstain", direction=0, confidence=0.0,
        expected_r=None, reason="invalid geometry",
        structure={"reads": []}))
