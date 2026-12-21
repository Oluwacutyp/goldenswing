"""Judge5 slice B (desk) degenerate/forged-input audit.

Failing-first on bc6687b: homoglyph RED demoted HIGH->MEDIUM and
superseded, explicit not-ready/future desk states planned, book
scenarios with invalidated standing / no direction / same-side
pairs took, unknown-ts entries and corrupt-magnitude bars earned
MISSED verdicts, a pre-confirmation close booked a win, impossible
DeskStats aggregates stood, dead scenarios covered coverage gaps,
and identity-less journal rows restored under a forged label.
"""
import json
import math

import pandas as pd
import pytest

from goldenswing.execution import desks
from goldenswing.execution import judgment_book as jb
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    OpportunityLedger,
    SetupLifecycle,
    TradeLifecycle,
    classify_trade_risk,
)

# Cyrillic small em (looks like m) / capital Ie (looks like E).
HOMO_M = "\u043c"
HOMO_E = "\u0415"


def _prop(**kw):
    base = {"playbook": "qm_m5", "direction": 1, "entry": 4300.0,
            "stop": 4290.0, "tp1": 4320.0,
            "invalidation": "close below 4292",
            "invalidation_level": 4292.0}
    base.update(kw)
    return DeskProposal(**base)


# ------------------------------------------------ consolidated desk
def test_red_homoglyph_is_still_red():
    risk = classify_trade_risk(_prop(opposing_zone=f"R{HOMO_E}D"))
    assert risk.risk_class == "HIGH"
    assert "opposing_red" in risk.factors


def test_red_homoglyph_does_not_supersede_high_active():
    desk = ConsolidatedDesk()
    assert desk.evaluate(_prop(htf_agrees=False)).decision == "PROPOSE"
    newcomer = _prop(playbook="other", direction=-1, stop=4310.0,
                     tp1=4280.0, invalidation_level=4308.0,
                     opposing_zone=f"R{HOMO_E}D")
    # True RED is HIGH, equal to the active: held, never superseding.
    assert desk.evaluate(newcomer).decision == "HOLD"


def test_playbook_homoglyph_is_same_identity():
    desk = ConsolidatedDesk()
    assert desk.evaluate(_prop()).decision == "PROPOSE"
    desk.close_active(f"q{HOMO_M}_m5")
    other = _prop(playbook="other")
    assert desk.evaluate(other).decision == "PROPOSE"


def test_stop_beyond_half_entry_is_degenerate():
    p = _prop(stop=2000.0, tp1=9000.0, invalidation_level=0.0)
    assert p.degenerate_reason()
    assert ConsolidatedDesk().evaluate(p).decision == "REJECT"


def test_review_missed_unknown_ts_never_judges():
    led = OpportunityLedger()
    entry = led.record(_prop(), "REJECT", "x", "LOW")
    entry.ts = math.inf  # restored unknown-ts stamp
    assert led.review_missed([4325.0], [4295.0]) == []
    assert led.stats()["missed"] == 0


def test_review_corrupt_magnitude_bar_earns_no_verdict():
    led = OpportunityLedger()
    led.record(_prop(), "REJECT", "x", "LOW")
    assert led.review_missed([1e9], [4295.0]) == []
    led2 = OpportunityLedger()
    e = led2.record(_prop(), "REJECT", "x", "LOW")
    assert led2.review_missed_bars([(e.ts + 10, 1e9, 4295.0)]) == []
    assert led2.stats()["missed"] == 0


def test_lifecycle_close_before_confirmation_books_nothing():
    for events in ((), ("SETUP",)):
        desk = ConsolidatedDesk()
        lc = TradeLifecycle(desk.evaluate(_prop()))
        for ev in events:
            lc.advance(ev)
        lc.advance("CLOSED", r=2.0)
        lc.advance("CLOSED", r=2.0)
        assert desk.ledger.stats()["closed"] == 0


def test_setup_invalidation_beyond_broker_stop_rejected():
    with pytest.raises(ValueError):
        SetupLifecycle(setup_id="s", playbook="ob", direction=1,
                       entry=4300.0, invalidation=4200.0,
                       broker_stop=4290.0, target=4330.0,
                       ob_top=4310.0, ob_bottom=4290.0)


def test_setup_far_away_ob_rejected():
    with pytest.raises(ValueError):
        SetupLifecycle(setup_id="s", playbook="ob", direction=1,
                       entry=4300.0, invalidation=4290.0,
                       broker_stop=4285.0, target=4330.0,
                       ob_top=2.0, ob_bottom=1.0)


def test_restore_identityless_playbook_is_unknown(tmp_path):
    path = tmp_path / "j.jsonl"
    rows = [
        {"type": "desk_ledger_entry", "entry_id": "e1",
         "ts": 1700000000, "playbook": "!!!", "direction": 1,
         "entry": 4300, "stop": 4290, "tp1": 4320,
         "decision": "PROPOSE", "reason": "x", "risk_class": "LOW"},
        {"type": "desk_ledger_outcome", "outcome_id": "o1",
         "playbook": "!!!", "risk_class": "LOW", "r": 2.0,
         "result": "win"},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows))
    stats = OpportunityLedger(path).stats()
    assert stats["evaluated"] == 1 and stats["closed"] == 1
    assert "!!!" not in stats["by_playbook"]
    assert stats["by_playbook"]["unknown"]["closed"] == 1


# ------------------------------------------------ desks
def test_desk_stats_impossible_aggregate_resets():
    # One win can sum at most _R_MAX; the loss cannot add.
    st = desks.DeskStats(n=2, wins=1, sum_r=1.5e6)
    assert (st.n, st.wins, st.sum_r) == (0, 0, 0.0)
    st = desks.DeskStats(n=2, wins=1, sum_r=-1.5e6)
    assert (st.n, st.wins, st.sum_r) == (0, 0, 0.0)


def _state(**kw):
    s = {"bias": 1, "regime_confidence": 0.9,
         "volatility": {"atr": 10.0},
         "phase": {"range_high": 4400.0, "range_low": 4200.0},
         "swings": {"confirmed_low": {"price": 4280.0},
                    "confirmed_high": {"price": 4350.0}},
         "momentum": {"velocity_atr": 1.0},
         "last_structure_event": {"kind": "bos", "direction": 1},
         "last_close": "2026-12-13T00:00:00Z",
         "readiness": "ready", "freshness_s": 60.0}
    s.update(kw)
    return s


def _sit(**over):
    per = {tf: _state() for tf in
           ("D1", "H4", "H2", "H1", "M15", "M5", "M1")}
    per.update(over)
    return {"per_tf": per}


def _ev(situation, **kw):
    kw.setdefault("price", 4300.0)
    kw.setdefault("spread", 0.24)
    kw.setdefault("utc_hour", 10)
    return desks.evaluate_desk("intraday", situation=situation, **kw)


def test_desk_explicit_not_ready_states_do_not_vote():
    assert _ev(_sit()).plan is not None
    assert _ev(_sit(D1=_state(readiness="not_ready"))).plan is None
    assert _ev(_sit(M15=_state(readiness="collecting"))).plan is None


def test_desk_future_or_stale_freshness_does_not_vote():
    assert _ev(_sit(M15=_state(freshness_s=-99999.0))).plan is None
    assert _ev(_sit(M15=_state(freshness_s=1e9))).plan is None
    assert _ev(_sit(M15=_state(freshness_s="fresh"))).plan is None


def test_desk_future_trigger_close_does_not_plan():
    ev = _ev(_sit(M15=_state(last_close="2999-01-01T00:00:00Z")),
             as_of=pd.Timestamp("2026-12-13T01:00:00Z"))
    assert ev.plan is None


def test_desk_junk_trigger_time_sanitized():
    ev = _ev(_sit(M15=_state(last_close={"x": 1})))
    assert ev.plan is not None
    assert ev.plan["trigger_time"] is None


# ------------------------------------------------ judgment book
def _sc(sid, **kw):
    d = {"scenario_id": sid, "state": "triggered", "direction": 1,
         "s1": {"decision": "take", "expected_r": 1.0,
                "confidence": 0.8}}
    d.update(kw)
    return d


_CFG = jb.BookJudgmentConfig()


def test_lone_invalidated_standing_abstains():
    rec = jb.judge_lone_triggered(
        _sc("A", standing={"state": "invalidated", "p": 0.01}),
        ts=1, situation_id="s", cfg=_CFG)
    assert rec["verdict"] == "abstain"


def test_lone_thesis_invalidated_abstains():
    rec = jb.judge_lone_triggered(
        _sc("A", thesis_invalidated={"reason": "x"}),
        ts=1, situation_id="s", cfg=_CFG)
    assert rec["verdict"] == "abstain"


def test_lone_directionless_abstains():
    for direction in (0, None, True, 2, "2", "junk"):
        rec = jb.judge_lone_triggered(
            _sc("A", direction=direction),
            ts=1, situation_id="s", cfg=_CFG)
        assert rec["verdict"] == "abstain", direction
    # Judge11b vocabulary: plain-English / numeric-string
    # direction is the direction it names ("long" with exact
    # evidence takes in test_judge11b), so these are NOT
    # directionless — a lone triggered take stands.
    for direction in ("1", "+1", "-1", "long", "short"):
        rec = jb.judge_lone_triggered(
            _sc("A", direction=direction),
            ts=1, situation_id="s", cfg=_CFG)
        assert rec["verdict"] == "take", direction


def test_pair_same_direction_is_not_competing():
    b = _sc("B", s1={"decision": "take", "expected_r": 0.5,
                     "confidence": 0.8})
    rec = jb.judge_pair(_sc("A"), b, ts=1, situation_id="s", cfg=_CFG)
    assert rec["verdict"] == "abstain"


def test_pair_sid_spelling_variant_is_self_pair():
    b = _sc(" A\u200b", direction=-1,
            s1={"decision": "take", "expected_r": 0.5,
                "confidence": 0.8})
    rec = jb.judge_pair(_sc("A"), b, ts=1, situation_id="s", cfg=_CFG)
    assert rec["verdict"] == "abstain"
    assert rec["take_scenario_id"] is None


def test_pair_invalidated_standing_winner_abstains():
    b = _sc("B", direction=-1,
            s1={"decision": "take", "expected_r": 0.5,
                "confidence": 0.8})
    rec = jb.judge_pair(
        _sc("A", standing={"state": "invalidated"}), b,
        ts=1, situation_id="s", cfg=_CFG)
    assert rec["verdict"] == "abstain"


def test_pair_shared_evidence_group_spelling_variants():
    a = _sc("A", evidence_groups=["Structure Group"])
    b = _sc("B", direction=-1, evidence_groups=["structure_group\u200b"],
            s1={"decision": "take", "expected_r": 0.5,
                "confidence": 0.8})
    rec = jb.judge_pair(a, b, ts=1, situation_id="s", cfg=_CFG)
    assert any("shared evidence" in r for r in rec["reasons"])


_SIT = {"per_tf": {"H1": {"readiness": "ready", "bias": 1,
                          "structure_phase": "trend"}},
        "relationships": []}


def test_dead_scenario_does_not_cover_configuration():
    cfg = jb.configurations_of(_SIT)[0]
    dead = {"state": "invalidated", "direction": 1,
            "clocks": {"formation_tf": "H1"}}
    assert jb.configuration_covered(cfg, [dead]) is False
    live = dict(dead, state="triggered")
    assert jb.configuration_covered(cfg, [live]) is True


def test_coverage_junk_cycle_never_fabricates_gap():
    tracker = jb.CoverageTracker()
    for _ in range(5):
        records, strongest = tracker.observe(
            _SIT, [], ts=None, situation_id=None, cfg=_CFG)
        assert records == [] and strongest is None


def test_evaluate_book_duplicate_identity_does_not_cover():
    dead = {"scenario_id": "D", "state": "triggered", "direction": 1,
            "clocks": {"formation_tf": "H1"}}

    class Book:
        def __init__(self):
            self.relationships = {}

        def live(self):
            return [dict(dead), dict(dead)]

    tracker = jb.CoverageTracker()
    extras = {}
    for i in range(3):
        _, extras = jb.evaluate_book(
            Book(), ts=f"T{i}", situation_id=f"s{i}",
            situation=_SIT, tracker=tracker, cfg=_CFG)
    assert "coverage_gap" in extras


# ------------------------------------------------ composed rehearsal
def test_composed_desk_flow_and_corrupt_variant():
    # Realistic: intraday desk plan -> consolidated desk -> lifecycle.
    ev = _ev(_sit())
    assert ev.plan is not None
    plan = ev.plan
    desk = ConsolidatedDesk()
    proposal = DeskProposal(
        playbook="intraday_desk", direction=plan["dir"],
        entry=plan["entry"], stop=plan["sl"], tp1=plan["tp"],
        invalidation="close back through the M15 swing",
        invalidation_level=plan["sl"] + 1.0, spread=0.24)
    decision = desk.evaluate(proposal)
    assert decision.decision == "PROPOSE"
    lc = TradeLifecycle(decision)
    for event in ("SETUP", "CONFIRMED", "ACTIVATED"):
        lc.advance(event)
    lc.advance("CLOSED", r=1.5)
    stats = desk.ledger.stats()
    assert stats["evaluated"] == 1 and stats["proposed"] == 1
    assert stats["closed"] == 1 and stats["expectancy"] == 1.5
    assert stats["win_rate"] == 1.0

    # Corrupt variant: not-ready trigger state plans nothing, and a
    # homoglyph-RED huge-stop proposal is refused; totals stay honest.
    assert _ev(_sit(M15=_state(readiness="not_ready"))).plan is None
    corrupt = _prop(playbook="corrupt", stop=2000.0, tp1=9000.0,
                    invalidation_level=0.0,
                    opposing_zone=f"R{HOMO_E}D")
    assert desk.evaluate(corrupt).decision == "REJECT"
    stats = desk.ledger.stats()
    assert stats["evaluated"] == 2 and stats["proposed"] == 1
    assert stats["closed"] == 1 and stats["expectancy"] == 1.5
