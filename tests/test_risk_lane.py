"""Risk lane 2026-12-12: Kelly breakeven dilution, live floating
drawdown latch, streak throttle evidence shape."""
from goldenswing.execution.risk import RiskGuards
from goldenswing.live.sizing import kelly_fraction


def _rows(wins, losses, zeros=0, win_r=1.5, loss_r=1.0):
    # Distinct dict per trade: one aliased row object is ONE
    # journal trade (size9a), never wins-many.
    return ([{"r_net": win_r} for _ in range(wins)]
            + [{"r_net": -loss_r} for _ in range(losses)]
            + [{"r_net": 0.0} for _ in range(zeros)])


def test_breakeven_trades_do_not_dilute_kelly():
    base = kelly_fraction(_rows(10, 10), cap=0.02)
    with_zeros = kelly_fraction(_rows(10, 10, zeros=20), cap=0.02)
    assert with_zeros["payoff"] == base["payoff"]
    assert with_zeros["win_rate"] == base["win_rate"]
    assert with_zeros["fraction"] == base["fraction"]
    assert with_zeros["decided"] == 20


def test_all_breakeven_falls_to_floor():
    ev = kelly_fraction(_rows(0, 0, zeros=25), cap=0.02)
    assert ev["fraction"] == 0.005
    assert ev["decided"] == 0


def test_live_equity_drawdown_latches_before_new_trade(tmp_path):
    g = RiskGuards(tmp_path / "risk.json")
    g.note_balance(1000.0)
    d = g.check_new_trade(balance=1000.0, equity=840.0,
                          open_risk_money=0.0, new_risk_money=10.0,
                          open_count=0)
    assert not d.allowed
    assert g.halted
    assert g.state["halt_causes"] == ["drawdown"]


def test_equity_above_limit_does_not_latch(tmp_path):
    g = RiskGuards(tmp_path / "risk.json")
    g.note_balance(1000.0)
    d = g.check_new_trade(balance=1000.0, equity=900.0,
                          open_risk_money=0.0, new_risk_money=10.0,
                          open_count=0)
    assert d.allowed
    assert not g.halted
