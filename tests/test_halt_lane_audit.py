"""Halt latch recovery — owner live evidence 2026-12-14.

Day start 30.92, halt latched at 20.1% drawdown, equity recovered
to 56.14 (manual trade in profit) yet engine took nothing.
"""
from datetime import date, timedelta

from goldenswing.execution.risk import RiskConfig, RiskGuards
from goldenswing.live.preflight import run_preflight

DAY1 = date(2026, 12, 13)


def _guards(tmp_path, today=DAY1):
    return RiskGuards(tmp_path / "risk.json", RiskConfig(),
                      kill_switch_path=tmp_path / "KILL",
                      today_fn=lambda: today)


def _check(g, balance, equity=None):
    return g.check_new_trade(balance=balance, equity=equity,
                             open_risk_money=0.0, new_risk_money=0.1,
                             open_count=0, unstopped_positions=0)


def _latched(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(30.92)
    d = _check(g, balance=24.70, equity=24.70)  # -20.1%
    assert not d.allowed and g.halted
    return g


def test_recovered_equity_clears_latch_owner_figures(tmp_path):
    g = _latched(tmp_path)
    # Balance still low (manual trade open), equity 56.14 in profit.
    d = _check(g, balance=24.70, equity=56.14)
    assert d.allowed, d.reason
    assert not g.halted
    assert g.state["peak_drawdown_pct"] >= 0.20
    assert "56.14" in g.state["halt_cleared_note"]


def test_genuinely_breached_holds_with_numbers(tmp_path):
    g = _latched(tmp_path)
    d = _check(g, balance=24.70, equity=24.70)
    assert not d.allowed
    for token in ("24.70", "30.92", "20.1%", "clears"):
        assert token in d.reason, d.reason


def test_hysteresis_no_flap(tmp_path):
    g = _latched(tmp_path)
    # Recovered only to -12% (inside 15% limit, above 10% clear
    # threshold): latch holds, no flap.
    eq = 30.92 * 0.88
    assert not _check(g, balance=eq, equity=eq).allowed
    assert g.halted
    # Above -10%: clears. A dip back to -12% does not re-latch
    # (only a fresh >=15% breach does).
    eq2 = 30.92 * 0.95
    assert _check(g, balance=eq2, equity=eq2).allowed
    assert not g.halted
    eq3 = 30.92 * 0.88
    assert _check(g, balance=eq3, equity=eq3).allowed
    assert not g.halted


def test_note_equity_clears_at_startup_and_anchors(tmp_path):
    g = _latched(tmp_path)
    g.note_equity(56.14)
    assert not g.halted
    # Fresh day anchors on equity, not balance.
    g2 = _guards(tmp_path, today=DAY1 + timedelta(days=1))
    g2.note_equity(56.14)
    assert g2.state["day_start_balance"] == 56.14


def test_mixed_cause_drawdown_recovery_keeps_streak_halt(tmp_path):
    g = RiskGuards(tmp_path / "risk.json",
                   RiskConfig(max_consecutive_losses=1),
                   today_fn=lambda: DAY1)
    g.note_balance(100.0)
    g.record_outcome(-20.0, 80.0)
    assert set(g.state["halt_causes"]) == {
        "drawdown", "consecutive_losses"}
    d = _check(g, balance=80.0, equity=120.0)
    assert not d.allowed and g.halted
    assert g.state["halt_causes"] == ["consecutive_losses"]


def test_preflight_shows_numbers_and_clear_condition():
    snap = {"risk": {"halted": True,
                     "halt_reason": "daily drawdown hit (20.1% from "
                                    "day start 30.92 >= 15%)",
                     "halt_causes": ["drawdown"],
                     "day_start_balance": 30.92,
                     "equity": 24.70, "balance": 24.70,
                     "peak_drawdown_pct": 0.201,
                     "max_drawdown_pct": 0.15,
                     "consecutive_losses": 0,
                     "max_consecutive_losses": 6}}
    checks = {c.name: c for c in run_preflight(snap)}
    detail = checks["risk halt"].detail
    for token in ("24.70", "30.92", "20.1%", "peak", "clears"):
        assert token in detail, detail
