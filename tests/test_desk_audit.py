"""Desk audit 2026-12-12: lifecycle never loses an outcome,
ledger expectancy splits by risk class, attainable factor live."""
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    TradeLifecycle,
    classify_trade_risk,
)


def _proposal(**kw):
    base = {"playbook": "qm_m15", "direction": 1, "entry": 3700.0,
            "stop": 3690.0, "tp1": 3716.0,
            "invalidation": "close beyond 3691"}
    base.update(kw)
    return DeskProposal(**base)


def test_close_from_confirmed_records_outcome():
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_proposal())
    lc = TradeLifecycle(decision)
    lc.advance("setup"); lc.advance("confirmed")
    lc.advance("closed", r=-1.0)  # fill advance was swallowed
    assert desk.ledger.outcomes()[0].r == -1.0


def test_tp1_implies_activation_and_duplicate_idempotent():
    desk = ConsolidatedDesk()
    lc = TradeLifecycle(desk.evaluate(_proposal()))
    lc.advance("setup"); lc.advance("confirmed")
    lc.advance("tp1"); lc.advance("tp1")  # duplicate, no raise
    lc.advance("closed", r=1.5)
    assert desk.ledger.outcomes()[0].result == "win"


def test_stats_split_by_risk_class():
    desk = ConsolidatedDesk()
    desk.ledger.record_outcome("qm_m15", "LOW", 2.0)
    desk.ledger.record_outcome("qm_m15", "HIGH", -1.0)
    stats = desk.ledger.stats()
    assert stats["by_risk_class"]["LOW"]["expectancy"] == 2.0
    assert stats["by_risk_class"]["HIGH"]["win_rate"] == 0.0
    assert stats["by_playbook"]["qm_m15"]["closed"] == 2


def test_attainable_below_floor_is_high():
    risk = classify_trade_risk(_proposal(attainable_r=1.2))
    assert risk.risk_class == "HIGH"
    assert "fill_below_floor" in risk.factors
