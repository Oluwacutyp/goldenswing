"""Monday2 lane 2026-12-13: the risk guard's day is the NY
trading day, not the UTC calendar day.

The engine's trading day opens 18:00 ET (day_context's own
convention; the style ceiling already resets on it).  The risk
guards rolled on the UTC date, so the day anchor reset and a
latched drawdown halt CLEARED at UTC midnight — one hour after
the Sunday open in winter, two in summer, mid-session every
day.  A 15% loss in the Sunday-evening hour halted, then
midnight UTC re-anchored at the post-loss balance and allowed
another 15% in the same Monday session: the sole hard halt
could be spent twice per trading day.
"""
from datetime import date, datetime, timezone

from goldenswing.execution.risk import RiskConfig, RiskGuards
from goldenswing.live.market_hours import trading_day


def _dt(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_trading_day_boundaries():
    # Winter: Sunday 18:00 ET = 23:00Z opens Monday's day.
    assert trading_day(_dt("2026-12-13T22:59")) == date(2026, 12, 13)
    assert trading_day(_dt("2026-12-13T23:00")) == date(2026, 12, 14)
    assert trading_day(_dt("2026-12-14T00:30")) == date(2026, 12, 14)
    assert trading_day(_dt("2026-12-14T22:59")) == date(2026, 12, 14)
    assert trading_day(_dt("2026-12-14T23:00")) == date(2026, 12, 15)
    # Summer: Sunday 18:00 ET = 22:00Z.
    assert trading_day(_dt("2026-07-12T21:59")) == date(2026, 7, 12)
    assert trading_day(_dt("2026-07-12T22:00")) == date(2026, 7, 13)
    # Degenerate clock is absent, never a guessed day.
    assert trading_day("junk") is None
    assert trading_day(12345) is None


def test_drawdown_halt_survives_utc_midnight_same_session(tmp_path):
    clock = [_dt("2026-12-13T23:30")]  # Sunday open +30min
    g = RiskGuards(tmp_path / "r.json", RiskConfig(),
                   today_fn=lambda: clock[0])
    g.note_balance(10_000.0)
    assert g.state["day"] == "2026-12-14"  # Monday trading day
    g.record_outcome(-1_600.0, 8_400.0)    # -16% in the first hour
    assert g.halted
    clock[0] = _dt("2026-12-14T00:30")     # UTC midnight passed
    g.note_balance(8_400.0)
    assert g.halted, "halt cleared mid-session at UTC midnight"
    assert g.state["day_start_balance"] == 10_000.0
    decision = g.check_new_trade(balance=8_400.0, open_risk_money=0.0,
                                 new_risk_money=100.0, open_count=0)
    assert not decision.allowed
    # Monday 17:00 ET close, Tuesday session opens 23:00Z: the
    # drawdown halt belongs to Monday and clears for Tuesday.
    clock[0] = _dt("2026-12-14T23:30")
    g.note_balance(8_400.0)
    assert not g.halted
    assert g.state["day"] == "2026-12-15"
    assert g.state["day_start_balance"] == 8_400.0


def test_week_anchor_rolls_at_sunday_open_not_utc_midnight(tmp_path):
    clock = [_dt("2026-12-11T21:00")]  # Friday session
    g = RiskGuards(tmp_path / "r.json", RiskConfig(),
                   today_fn=lambda: clock[0])
    g.note_balance(10_000.0)
    friday_week = g.state["week"]
    clock[0] = _dt("2026-12-13T23:30")  # Sunday open: new week
    g.note_balance(10_500.0)
    assert g.state["week"] != friday_week
    assert g.state["week_start_balance"] == 10_500.0
    clock[0] = _dt("2026-12-14T00:30")  # UTC midnight: same week
    g.note_balance(9_000.0)
    assert g.state["week_start_balance"] == 10_500.0


def test_date_clock_injection_unchanged(tmp_path):
    # A bare date from an injected clock is that day, verbatim
    # (replay_checkpoint / existing tests rely on the seam).
    g = RiskGuards(tmp_path / "r.json", RiskConfig(),
                   today_fn=lambda: date(2026, 12, 11))
    g.note_balance(10_000.0)
    assert g.state["day"] == "2026-12-11"
