"""Desk lane audit 2026-12-12: degenerate proposals, outcome
poisoning, lifecycle late outcome, ledger flood bounds, corrupt
review bars.  Failing-first against main 799df0f."""
import math

from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    OpportunityLedger,
    SetupLifecycle,
    TradeLifecycle,
    classify_trade_risk,
)

NAN = float("nan")
INF = float("inf")


def P(**kw):
    d = {"playbook": "x", "direction": 1, "entry": 3700.0,
         "stop": 3690.0, "tp1": 3720.0,
         "invalidation": "close below 3690"}
    d.update(kw)
    return DeskProposal(**d)


def test_nan_geometry_never_low_risk():
    for kw in ({"entry": NAN}, {"stop": NAN}, {"tp1": NAN},
               {"tp1": INF}, {"attainable_r": NAN},
               {"direction": 2}, {"direction": 0},
               {"stop": 3710.0}, {"tp1": 3695.0}):
        assert classify_trade_risk(P(**kw)).risk_class == "HIGH", kw


def test_degenerate_proposal_hard_rejected_recorded():
    desk = ConsolidatedDesk()
    for kw in ({"entry": NAN}, {"stop": INF}, {"tp1": NAN},
               {"direction": 0}, {"stop": 3700.0},
               {"stop": 3710.0}, {"tp1": 3700.0},
               {"open_positions": NAN},
               {"consecutive_losses": -1}):
        dec = desk.evaluate(P(**kw))
        assert dec.decision == "REJECT", kw
    assert desk.ledger.stats()["rejected"] == 9
    assert desk.evaluate(P()).decision == "PROPOSE"


def test_nan_outcome_does_not_poison_expectancy():
    led = OpportunityLedger()
    led.record_outcome("x", "LOW", 2.0)
    led.record_outcome("x", "LOW", NAN)
    led.record_outcome("x", "LOW", INF)
    s = led.stats()
    assert math.isfinite(s["expectancy"]) and s["expectancy"] == 2.0
    assert s["closed"] == 1 and s["unknown_outcomes"] == 2
    assert s["by_risk_class"]["LOW"]["closed"] == 1


def test_lifecycle_close_then_late_r_records_once():
    desk = ConsolidatedDesk()
    lc = TradeLifecycle(desk.evaluate(P()))
    for e in ("SETUP", "CONFIRMED", "ACTIVATED"):
        lc.advance(e)
    lc.advance("CLOSED")
    lc.advance("CLOSED", r=2.0)
    lc.advance("CLOSED", r=2.0)
    s = desk.ledger.stats()
    assert s["closed"] == 1 and s["expectancy"] == 2.0


def test_ledger_flood_bounded_counters_true():
    desk = ConsolidatedDesk()
    for i in range(20000):
        desk.evaluate(P(playbook=f"p{i % 105}",
                        entry=3700 + i * 100, stop=3690 + i * 100,
                        tp1=3720 + i * 100))
    s = desk.ledger.stats()
    assert s["evaluated"] == 20000
    assert len(desk.ledger.entries()) <= 2 * OpportunityLedger.RETAIN_CAP
    assert s["dropped_unreviewed"] > 0


def test_review_corrupt_bars_earn_no_verdict():
    led = OpportunityLedger()
    led.record(P(), "REJECT", "cap", "LOW")
    assert led.review_missed([NAN], [NAN]) == []
    assert led.entries()[0].reviewed is False
    assert led.review_missed_bars([(9e18, NAN, NAN)]) == []
    assert led.entries()[0].reviewed is False
    reviews = led.review_missed([3725.0], [3695.0])
    assert reviews[0].verdict == "MISSED"


def test_setup_corrupt_bar_and_expired_terminal():
    s = SetupLifecycle(setup_id="s", playbook="x", direction=1,
                       entry=3700, invalidation=3690, broker_stop=3685,
                       target=3730, ob_top=3700, ob_bottom=3690)
    assert s.on_bar({"low": NAN, "high": NAN, "close": NAN},
                    conviction=NAN) == "READY"
    assert s.on_bar({"low": 3695, "high": 3705, "close": 3700},
                    conviction=0.1) == "EXPIRED"
    assert s.on_bar({"low": 3680, "high": 3695,
                     "close": 3685}) == "EXPIRED"


def test_restore_dedupes_entry_and_outcome(tmp_path):
    path = tmp_path / "desk.jsonl"
    led = OpportunityLedger(path)
    led.record(P(), "REJECT", "cap", "LOW")
    led.record_outcome("x", "LOW", 1.5)
    lines = path.read_text(encoding="utf-8")
    path.write_text(lines + lines, encoding="utf-8")  # replayed append
    led2 = OpportunityLedger(path)
    s = led2.stats()
    assert s["evaluated"] == 1 and s["closed"] == 1
    assert s["expectancy"] == 1.5
