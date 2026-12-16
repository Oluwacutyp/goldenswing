"""Risk2 lane audit: halt/drawdown/streak degenerate paths.

Every defect here was probe-confirmed on main 1b3fd0b: a NaN
drawdown limit never halted, a streak limit reached while a
drawdown halt was latched was discarded (day roll cleared the
halt), a balance-only breach allowed new risk, NaN counts
bypassed caps, negative risk money minted exposure headroom, a
datetime clock cleared a halt a second after it latched, and a
future-dated state file rolled back over its halt.
"""
import json
from datetime import date, datetime

import pytest

from goldenswing.execution.risk import RiskConfig, RiskGuards, drawdown_snapshot

D1, D2 = date(2026, 12, 11), date(2026, 12, 12)


def _g(tmp_path, cfg=None, today=D1, raw=None, name="r.json"):
    p = tmp_path / name
    if raw is not None:
        p.write_text(json.dumps(raw), encoding="utf-8")
    return RiskGuards(p, cfg or RiskConfig(), today_fn=lambda: today)


def _chk(g, **kw):
    base = {"balance": 10_000.0, "open_risk_money": 0.0,
                "new_risk_money": 10.0, "open_count": 0}
    base.update(kw)
    return g.check_new_trade(**base)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -0.15,
                                 15, "x", True, None])
def test_degenerate_drawdown_config_defaults_not_off(tmp_path, bad):
    g = _g(tmp_path, RiskConfig(max_drawdown_pct=bad))
    assert g.cfg.max_drawdown_pct == 0.15
    g.note_balance(10_000.0)
    g.record_outcome(500.0, 10_500.0)      # profit never halts
    assert not g.halted
    g.record_outcome(-2_500.0, 8_000.0)    # -20% from day start
    assert g.halted


def test_zero_still_disables_each_leg(tmp_path):
    g = _g(tmp_path, RiskConfig(max_drawdown_pct=0.0,
                                max_consecutive_losses=0,
                                max_positions=0,
                                max_total_risk_pct=0.0))
    g.note_balance(10_000.0)
    for _ in range(10):
        g.record_outcome(-900.0, 1_000.0)
    assert not g.halted
    assert _chk(g, balance=1_000.0, open_count=99,
                new_risk_money=99_999.0).allowed


@pytest.mark.parametrize("cfg", [
    RiskConfig(max_consecutive_losses=float("nan")),
    RiskConfig(max_consecutive_losses=-1),
    RiskConfig(max_consecutive_losses=True),
    RiskConfig(max_positions=float("nan")),
    RiskConfig(max_total_risk_pct=float("nan")),
    RiskConfig(require_stops="false"),
])
def test_degenerate_caps_default(tmp_path, cfg):
    g = _g(tmp_path, cfg)
    g.note_balance(10_000.0)
    assert not _chk(g, open_count=99).allowed
    assert not _chk(g, unstopped_positions=1).allowed
    assert not _chk(g, new_risk_money=99_999.0).allowed
    for _ in range(6):
        g.record_outcome(-10.0, 10_000.0)
    assert g.halted  # default streak limit 6, not NaN-off


def test_config_mutated_after_construction_resanitized(tmp_path):
    g = _g(tmp_path)
    g.cfg.max_drawdown_pct = float("nan")
    g.note_balance(10_000.0)
    g.record_outcome(-2_000.0, 8_000.0)
    assert g.halted


def test_streak_reached_while_dd_halted_survives_day_roll(tmp_path):
    cfg = RiskConfig(max_consecutive_losses=2)
    g = _g(tmp_path, cfg)
    g.note_balance(10_000.0)
    g.record_outcome(-2_000.0, 8_000.0)   # drawdown halt, streak 1
    g.record_outcome(-10.0, 7_990.0)      # streak 2 while halted
    assert set(g.state["halt_causes"]) == {
        "drawdown", "consecutive_losses"}
    g2 = _g(tmp_path, cfg, today=D2)
    assert g2.halted  # streak cause is not day-bound


def test_balance_only_breach_latches_at_check(tmp_path):
    g = _g(tmp_path)
    g.note_balance(10_000.0)
    assert not _chk(g, balance=8_000.0).allowed  # no equity supplied
    assert g.halted and g.state["halt_causes"] == ["drawdown"]


@pytest.mark.parametrize("kw", [
    {"open_count": float("nan")}, {"open_count": "x"},
    {"open_count": 2.9}, {"open_count": -1},
    {"unstopped_positions": float("nan")},
    {"unstopped_positions": -1},
    {"open_risk_money": 99_999.0, "new_risk_money": -99_999.0},
    {"open_risk_money": -99_999.0, "new_risk_money": 99_999.0},
    {"balance": True}, {"equity": True},
    {"open_count": 99, "new_position": 0},
    {"new_position": "false"},
])
def test_check_degenerate_inputs_refused(tmp_path, kw):
    g = _g(tmp_path)
    g.note_balance(10_000.0)
    assert not _chk(g, **kw).allowed


def test_degenerate_money_is_unknown_not_crash_or_win(tmp_path):
    g = _g(tmp_path)
    g.note_balance(10_000.0)
    for _ in range(5):
        g.record_outcome(-10.0, 10_000.0)
    g.record_outcome(True, 10_000.0)   # was +1 win, streak reset
    assert g.state["consecutive_losses"] == 5
    assert g.state["day_pnl_unknown"] == 1
    g.record_outcome("x", "y")         # was TypeError
    g.record_partial("x", None)
    g.note_balance("x")
    g.note_balance(True)
    assert g.state["day_start_balance"] == 10_000.0


def test_datetime_clock_does_not_roll_every_call(tmp_path):
    clock = [datetime(2026, 12, 11, 10, 0, 0)]
    g = RiskGuards(tmp_path / "r.json", RiskConfig(),
                   today_fn=lambda: clock[0])
    g.note_balance(10_000.0)
    g.record_outcome(-2_000.0, 8_000.0)
    assert g.halted
    clock[0] = datetime(2026, 12, 11, 10, 0, 1)
    g.note_balance(8_000.0)
    assert g.halted and g.state["day"] == "2026-12-11"


def test_future_dated_state_keeps_halt(tmp_path):
    raw = {"day": "2026-12-12", "day_start_balance": 10_000.0,
           "halted": True, "halt_reason": "dd",
           "halt_causes": ["drawdown"], "consecutive_losses": 0}
    g = _g(tmp_path, today=D1, raw=raw)
    # risk5a: the future day's facts no longer govern today
    # (its anchor masked drawdown / read as a recovery), but
    # the halt itself is never cleared by the reset.
    assert g.halted and g.state["day"] == "2026-12-11"
    assert "state_corrupt" in g.state["halt_causes"]


def test_garbage_clock_falls_back_named(tmp_path):
    g = RiskGuards(tmp_path / "r.json", RiskConfig(),
                   today_fn=lambda: "x")
    assert g.clock_error and not g.halted


def test_snapshot_degenerate_absent():
    for kw in ({"day_start_balance": 10_000.0, "balance": 10_000.0,
                    "limit": -0.15},
               {"day_start_balance": 10_000.0, "balance": "x",
                    "limit": 0.15},
               {"day_start_balance": True, "balance": 0.5, "limit": 0.15},
               {"day_start_balance": 10_000.0, "balance": 1_000.0,
                    "limit": 15}):
        snap = drawdown_snapshot(**kw)
        assert snap["drawdown_pct"] is None and not snap["breached"]
    snap = drawdown_snapshot(day_start_balance=10_000.0,
                             balance=8_000.0, limit=0.15)
    assert snap["breached"] and snap["drawdown_pct"] == pytest.approx(0.2)


def test_load_integral_float_streak_kept(tmp_path):
    raw = {"day": "2026-12-11", "consecutive_losses": 6.0,
           "halted": False, "halt_causes": ["drawdown"],
           "halt_reason": "stale"}
    g = _g(tmp_path, raw=raw)
    assert g.state["consecutive_losses"] == 6
    assert g.state["halt_causes"] == [] and g.load_error is None


def test_reset_halt_restarts_streak(tmp_path):
    g = _g(tmp_path, RiskConfig(max_consecutive_losses=2))
    g.note_balance(10_000.0)
    g.record_outcome(-10.0, 9_990.0)
    g.record_outcome(-10.0, 9_980.0)
    assert g.halted
    g.reset_halt()
    g.record_outcome(0.0, 9_980.0)   # breakeven must not re-latch
    assert not g.halted
