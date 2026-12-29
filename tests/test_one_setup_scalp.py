"""One-setup scalping department: bias -> 5m break -> proof.

Paper only: live_allowed False, no order path, no profit claim.
"""
from datetime import datetime, timedelta, timezone

from goldenswing.scalping import (
    Bar, Guardrails, ScalpConfig, evaluate, higher_timeframe_bias,
    live_allowed, replay, scan,
)

T0 = datetime(2026, 12, 29, 14, 0, tzinfo=timezone.utc)


def series(start, step, n, minutes=1, wick=0.05):
    bars = []
    for i in range(n):
        o = start + step * i
        c = o + step
        bars.append(Bar(T0 + timedelta(minutes=minutes * i), o,
                        max(o, c) + wick, min(o, c) - wick, c))
    return bars


def long_bias():
    bars = series(100.0, 0.5, 40, minutes=5)
    b = bars[25]  # support rejection wick, closes back up
    bars[25] = Bar(b.time, b.open, b.high, b.close - 2.0, b.close)
    return bars


def short_bias():
    bars = series(140.0, -0.5, 40, minutes=5)
    b = bars[25]  # resistance rejection wick, closes back down
    bars[25] = Bar(b.time, b.open, b.close + 2.0, b.low, b.close)
    return bars


def breakout_setup(up=True):
    base = series(100.0, 0.1, 30) if up else series(103.0, -0.1, 30)
    last = base[-1]
    if up:
        base.append(Bar(last.time + timedelta(minutes=1),
                        last.close, last.close + 0.35,
                        last.close - 0.02, last.close + 0.3))
    else:
        base.append(Bar(last.time + timedelta(minutes=1),
                        last.close, last.close + 0.02,
                        last.close - 0.35, last.close - 0.3))
    return base


def test_live_never_allowed():
    assert live_allowed is False


def test_bias_long_short_neutral():
    assert higher_timeframe_bias(long_bias()) == "long"
    assert higher_timeframe_bias(short_bias()) == "short"
    assert higher_timeframe_bias(series(100.0, 0.0, 40)) == "neutral"


def test_long_break_plan_geometry_and_checklist():
    plan = evaluate(long_bias(), breakout_setup(up=True), spread=0.01)
    assert plan is not None and plan.direction == "long"
    assert plan.invalidation < plan.entry < plan.target
    assert plan.reward_r == ScalpConfig().target_r
    assert plan.ok, plan.checklist
    assert plan.live_allowed is False


def test_short_break_mirrored():
    plan = evaluate(short_bias(), breakout_setup(up=False), spread=0.01)
    assert plan is not None and plan.direction == "short"
    assert plan.target < plan.entry < plan.invalidation


def test_counter_bias_break_refused():
    # Downward 5m break under long bias: no setup, ever.
    assert evaluate(long_bias(), breakout_setup(up=False)) is None


def test_no_break_no_setup():
    assert evaluate(long_bias(), series(100.0, 0.01, 31)) is None


def test_spread_filter_named_not_silent():
    plan = evaluate(long_bias(), breakout_setup(up=True), spread=10.0)
    assert plan is not None and not plan.ok
    failed = [n for n, p, _ in plan.checklist if not p]
    assert "spread" in failed


def test_session_filter_named():
    bars = breakout_setup(up=True)
    night = [Bar(b.time.replace(hour=3), b.open, b.high, b.low, b.close)
             for b in bars]
    plan = evaluate(long_bias(), night)
    assert plan is not None and not plan.ok
    assert "session_ours" in [n for n, p, _ in plan.checklist if not p]


def test_guardrails_lockout_cooldown_streak():
    g = Guardrails(max_trades_per_day=3, daily_loss_limit_r=2.0,
                   cooldown_minutes=30, max_consecutive_losses=2)
    assert g.may_trade(T0)[0]
    g.record(T0, -1.0)
    ok, reasons = g.may_trade(T0 + timedelta(minutes=5))
    assert not ok and "cooldown" in reasons
    g.record(T0 + timedelta(hours=1), -1.0)
    ok, reasons = g.may_trade(T0 + timedelta(hours=2))
    assert not ok
    assert "daily_loss_lockout" in reasons
    assert "loss_streak_pause" in reasons
    # Next day resets.
    assert g.may_trade(T0 + timedelta(days=1))[0]


def test_replay_no_lookahead_costs_and_stats():
    m1 = breakout_setup(up=True)
    last = m1[-1]
    # Continuation bars after the break reach target.
    for i in range(1, 8):
        o = last.close + 0.2 * (i - 1)
        m1.append(Bar(last.time + timedelta(minutes=i), o,
                      o + 0.25, o - 0.02, o + 0.2))
    bias = [Bar(b.time - timedelta(days=2), b.open, b.high, b.low,
                b.close) for b in long_bias()]
    result = replay(bias, m1, spread=0.01, slippage=0.01)
    assert result.sample >= 1
    trade = result.trades[0]
    assert trade.entry_time > T0  # enters bar after its trigger
    assert trade.exit_reason in ("target", "timeout", "invalidation")
    assert result.winrate is not None
    assert result.max_drawdown_r >= 0
    assert result.live_allowed is False
    assert "live_allowed=False" in result.summary()


def test_replay_empty_sample_no_claim():
    result = replay(long_bias(), series(100.0, 0.01, 40))
    assert result.sample == 0 and result.winrate is None
    assert "no claim" in result.summary()


def test_scanner_alerts_only_aligned():
    alerts = scan({
        "XAUUSD": {"bias_bars": long_bias(),
                   "trigger_bars": breakout_setup(up=True), "spread": 0.01},
        "EURUSD": {"bias_bars": long_bias(),
                   "trigger_bars": breakout_setup(up=False), "spread": 0.01},
        "US30": {"bias_bars": long_bias(),
                 "trigger_bars": breakout_setup(up=True), "spread": 10.0},
    })
    assert [s for s, _ in alerts] == ["XAUUSD"]



def test_default_clocks_5m_bias_1m_trigger():
    cfg = ScalpConfig()
    assert cfg.bias_timeframe_minutes == 5
    assert cfg.trigger_timeframe_minutes == 1
    assert cfg.target_r >= 2.5


def test_three_confirmations_breakeven_retest():
    plan = evaluate(long_bias(), breakout_setup(up=True), spread=0.01)
    assert plan is not None and plan.ok, plan.checklist
    assert plan.confirmations == 3
    assert plan.breakeven_level == plan.broken_level
    assert plan.retest_entry == plan.broken_level


def test_position_size_fixed_pct_prop_cap():
    from goldenswing.scalping import position_size
    # 0.5% of 10000 = 50 risk / 0.5 distance = 100 units
    assert position_size(10000, 0.5) == 100.0
    # prop daily drawdown spent -> no size
    assert position_size(10000, 0.5,
                         daily_drawdown_used_pct=2.0) == 0.0


def test_guardrail_journal_records():
    g = Guardrails()
    g.record(T0, 3.0)
    assert g.journal and g.journal[0][1] == 3.0
