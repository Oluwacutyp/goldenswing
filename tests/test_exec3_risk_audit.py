"""Exec3 slice C audit: sizing / risk guards / entry+friction gates.

Probe-confirmed defects: min-floor past max/limit, Kelly overflow
shapes, bogus drawdown anchors, streak never enforced in check,
entry-gate type/clock/session shapes, risk-helper overflow,
friction supplied-but-unreadable fallback, equity<=0 latching a
100% halt, and P&L accumulation overflowing to inf.
"""
import json
import math
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from goldenswing.execution.entry_gates import (
    EntryGate,
    EntryGateConfig,
    session_multiplier,
)
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    SymbolSpec,
    gold_spec,
    size_position,
)
from goldenswing.live.sizing import VolumeConstraints, kelly_fraction, size_for_risk

SPEC = gold_spec()
DAY = date(2026, 12, 14)
HUGE = 10 ** 400
NAN = float("nan")
INF = float("inf")


def _guards(tmp_path, **cfg):
    return RiskGuards(tmp_path / "risk.json", RiskConfig(**cfg),
                      kill_switch_path=tmp_path / "KILL",
                      today_fn=lambda: DAY)


def _check(g, balance=10_000.0, equity=None, **kw):
    base = {"balance": balance, "equity": equity,
            "open_risk_money": 0.0, "new_risk_money": 10.0,
            "open_count": 0, "unstopped_positions": 0}
    base.update(kw)
    return g.check_new_trade(**base)


def _evidence_finite(ev):
    for key in ("fraction", "win_rate", "payoff", "full_kelly"):
        v = ev[key]
        assert v is None or math.isfinite(v), (key, v)


# ---------------------------------------------------------- 1. min floor
def test_min_floor_never_past_volume_max():
    cons = VolumeConstraints(min_volume=Decimal("0.01"),
                             max_volume=Decimal("0.03"),
                             step=Decimal("0.05"))
    r = size_for_risk(100_000, 10, SPEC, constraints=cons)
    assert not r.ok and r.lots is None


def test_min_floor_never_past_volume_limit():
    cons = VolumeConstraints(min_volume=Decimal("0.015"),
                             max_volume=Decimal(50),
                             step=Decimal("0.01"),
                             limit=Decimal("0.019"))
    # Small risk: raw lots floor to zero, min floor would emit the
    # 0.02 step multiple — past the 0.019 limit.
    r = size_for_risk(1, 10, SPEC, constraints=cons)
    assert not r.ok and r.verdict == "decline_volume_limit"


def test_min_floor_never_past_limit_minus_open():
    cons = VolumeConstraints(min_volume=Decimal("0.01"),
                             max_volume=Decimal(50),
                             step=Decimal("0.01"),
                             limit=Decimal("0.05"))
    r = size_for_risk(1, 10, SPEC, constraints=cons,
                      open_volume=Decimal("0.045"))
    assert not r.ok and r.verdict == "decline_volume_limit"
    # Exactly fitting the remaining limit still floors to the min.
    r2 = size_for_risk(1, 10, SPEC, constraints=cons,
                       open_volume=Decimal("0.04"))
    assert r2.ok and r2.lots == Decimal("0.01") and r2.min_override


# --------------------------------------------------------------- 2. Kelly
def test_kelly_payoff_underflow_no_zero_division():
    # Distinct dicts per row (size9a aliased-row guard:
    # [row] * n is one trade, never n journal rows).
    rows = ([{"r_net": 1.0} for _ in range(15)]
            + [{"r_net": -1e308} for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    _evidence_finite(ev)
    assert ev["fraction"] == pytest.approx(0.005)  # floor
    assert ev["payoff"] == pytest.approx(1e-308)
    assert ev["full_kelly"] < -1e307  # finite, deeply negative
    # True underflow: payoff exp()s to 0, q/b would divide by
    # zero — fraction floors, full_kelly undefined (None).
    rows2 = ([{"r_net": 1e-308} for _ in range(15)]
             + [{"r_net": -1e308} for _ in range(10)])
    ev2 = kelly_fraction(rows2, cap=0.02)
    _evidence_finite(ev2)
    assert ev2["fraction"] == pytest.approx(0.005)
    assert ev2["full_kelly"] is None


def test_kelly_huge_int_row_and_cap_no_overflow():
    rows = ([{"r_net": 1.5} for _ in range(10)]
            + [{"r_net": -1.0} for _ in range(10)]
            + [{"r_net": HUGE}])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 1
    _evidence_finite(ev)
    ev2 = kelly_fraction(rows, cap=HUGE)
    _evidence_finite(ev2)
    assert 0 < ev2["fraction"] <= 0.02


def test_kelly_payoff_overflow_evidence_sanitized():
    rows = ([{"r_net": 1e308} for _ in range(15)]
            + [{"r_net": -1e-308} for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    _evidence_finite(ev)
    assert ev["payoff"] is None  # b overflowed: undefined, not inf
    assert ev["full_kelly"] == pytest.approx(0.6)


def test_kelly_both_sides_huge_no_nan_evidence():
    # Distinct dicts: [row] * n is ONE aliased trade under the
    # size9a aliasing guard, never 15 journal rows.
    rows = ([{"r_net": 1e308} for _ in range(15)]
            + [{"r_net": -1e308} for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    _evidence_finite(ev)
    assert ev["payoff"] == pytest.approx(1.0)
    assert ev["full_kelly"] == pytest.approx(0.2)


# ----------------------------------------------------- 3. drawdown anchor
def test_bogus_tiny_anchor_reanchored_before_halt_decision(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(0.01)
    d = _check(g, balance=10_000.0, equity=8_000.0)  # real -20%
    assert g.state["day_start_balance"] == 10_000.0
    assert not d.allowed and g.halted
    assert "re-anchor" in g.state["anchor_corrected_note"]


def test_persisted_bogus_anchor_reanchored(tmp_path):
    (tmp_path / "risk.json").write_text(json.dumps(
        {"day": DAY.isoformat(), "day_start_balance": 0.01,
         "halted": False, "halt_causes": []}))
    g = _guards(tmp_path)
    d = _check(g, balance=10_000.0, equity=8_000.0)
    assert g.state["day_start_balance"] == 10_000.0
    assert not d.allowed and g.halted


def test_bogus_huge_anchor_reanchored_not_latched(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(1e12)
    d = _check(g, balance=10_000.0, equity=10_000.0)
    assert d.allowed and not g.halted
    assert g.state["day_start_balance"] == 10_000.0
    assert g.state["week_start_balance"] == 10_000.0
    assert g.state["peak_balance"] == 10_000.0
    assert "re-anchor" in g.state["anchor_corrected_note"]


def test_equity_only_read_reanchors_bogus_anchor(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(1e12)
    g.note_equity(10_000.0)
    assert g.state["day_start_balance"] == 10_000.0
    assert _check(g, balance=10_000.0, equity=10_000.0).allowed


def test_reanchor_never_erases_booked_drawdown(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10_000.0)
    g.record_outcome(-100.0, 9_900.0)  # a trade booked today
    d = _check(g, balance=100.0, equity=100.0)  # 100x off anchor
    assert g.state["day_start_balance"] == 10_000.0
    assert not d.allowed and g.halted


def test_reanchor_never_unhalts(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10_000.0)
    assert not _check(g, balance=8_400.0, equity=8_400.0).allowed
    assert g.halted
    d = _check(g, balance=100.0, equity=100.0)
    assert g.state["day_start_balance"] == 10_000.0
    assert not d.allowed and g.halted


def test_balance_corroborated_equity_collapse_still_halts(tmp_path):
    # Anchor corroborated by the balance read: an equity 100x
    # below it is a real floating collapse, not a bogus anchor.
    g = _guards(tmp_path)
    g.note_balance(10_000.0)
    d = _check(g, balance=10_000.0, equity=100.0)
    assert g.state["day_start_balance"] == 10_000.0
    assert not d.allowed and g.halted


# --------------------------------------------------- 4. streak in check
def test_check_enforces_streak_after_limit_lowered(tmp_path):
    g = _guards(tmp_path)  # limit 6
    g.note_balance(10_000.0)
    for _ in range(5):
        g.record_outcome(-10.0, 10_000.0)
    assert not g.halted
    g.cfg.max_consecutive_losses = 3
    d = _check(g)
    assert not d.allowed and g.halted
    assert g.state["halt_causes"] == ["consecutive_losses"]


def test_check_enforces_persisted_streak(tmp_path):
    (tmp_path / "risk.json").write_text(json.dumps(
        {"day": DAY.isoformat(), "day_start_balance": 10_000.0,
         "consecutive_losses": 100, "halted": False,
         "halt_causes": []}))
    g = _guards(tmp_path)
    d = _check(g)
    assert not d.allowed and g.halted
    assert "consecutive_losses" in g.state["halt_causes"]


# --------------------------------------------------------- 5. entry gate
T0 = 1_699_950_000.0  # 2023-11-14 08:20 UTC


def test_fractional_caps_never_truncate_to_unlimited():
    gate = EntryGate(EntryGateConfig(max_daily_trades=0.5))
    gate.record_open(T0, "a")
    assert gate.check_new_entry(T0, "b") == (False, "cap_daily")
    gate2 = EntryGate(EntryGateConfig(max_hourly_trades=0.9))
    gate2.record_open(T0, "a")
    assert gate2.check_new_entry(T0, "b") == (False, "cap_hourly")


def test_record_close_won_is_true_only():
    for won in ("false", NAN, 1, "true"):
        gate = EntryGate(EntryGateConfig(loss_cooldown_sec=300,
                                         win_cooldown_sec=0))
        gate.record_close(T0, won)
        assert gate.check_new_entry(T0 + 10, "a") == \
            (False, "cooldown"), won
    gate = EntryGate(EntryGateConfig(loss_cooldown_sec=300,
                                     win_cooldown_sec=0))
    gate.record_close(T0, True)
    assert gate.check_new_entry(T0 + 10, "a")[0] is True


def test_trigger_and_fingerprint_type_mismatch_dedup():
    gate = EntryGate(EntryGateConfig())
    gate.record_open(T0, 123, trigger_key=456)
    assert gate.check_new_entry(T0 + 10, "123",
                                trigger_key="456") == \
        (False, "duplicate")
    assert gate.check_new_entry(T0 + 10, 123,
                                trigger_key=456) == \
        (False, "duplicate")


def test_unhashable_fingerprint_and_trigger_no_crash():
    gate = EntryGate(EntryGateConfig())
    gate.record_open(T0, ["a"], trigger_key=["t"])
    assert gate.check_new_entry(T0 + 10, ["a"],
                                trigger_key=["t"]) == \
        (False, "duplicate")


def test_revalidation_identity_type_mismatch():
    gate = EntryGate(EntryGateConfig(loss_cooldown_sec=300))
    gate.record_close(T0, False, setup_key=123, trigger_key=456)
    assert gate.check_new_entry(T0 + 10, "fp", setup_key="123",
                                trigger_key="789") == \
        (True, "revalidated")


def test_entry_gate_object_config_defaults():
    gate = EntryGate(object())
    assert gate.check_new_entry(T0, "a")[0] is True
    gate.record_open(T0, "a")
    assert gate.check_new_entry(T0 + 10, "a") == (False, "duplicate")


def test_clock_jump_backward_never_refunds_cap():
    gate = EntryGate(EntryGateConfig(max_daily_trades=1))
    gate.record_open(T0, "a")
    # Backward jump: the recorded day's count must not prune away.
    assert gate.check_new_entry(T0 - 86_400, "b") == \
        (False, "cap_daily")
    # Forward jump into a new day, record there, then jump back:
    # the forward day's cap still stands (monotonic guard).
    gate2 = EntryGate(EntryGateConfig(max_daily_trades=1))
    gate2.record_open(T0, "a")
    assert gate2.check_new_entry(T0 + 86_400, "b")[0] is True
    gate2.record_open(T0 + 86_400, "b")
    assert gate2.check_new_entry(T0, "c") == (False, "cap_daily")


def test_session_multiplier_junk_known_session_falls_back_default():
    off = datetime(2026, 1, 15, 22, 0, tzinfo=timezone.utc)
    asia = datetime(2026, 1, 15, 3, 0, tzinfo=timezone.utc)
    london = datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc)
    assert session_multiplier(off, {"off": "junk"}) == 0.7
    assert session_multiplier(off, {"off": NAN}) == 0.7
    assert session_multiplier(off, {"off": -2}) == 0.7
    assert session_multiplier(asia, {"asia": None}) == 0.8
    # A missing entry in a custom map stays the 1.0 no-op.
    assert session_multiplier(london, {"asia": 2.0}) == 1.0


# ------------------------------------------------------- 6. risk helpers
def test_risk_helpers_huge_int_no_overflow():
    assert SPEC.risk_per_lot(HUGE) == 0.0
    assert SPEC.money_for_move(HUGE, 1.0) == 0.0
    assert SPEC.money_for_move(10.0, HUGE) == 0.0
    bad = SymbolSpec(name="X", tick_value=HUGE, tick_size=0.01)
    assert bad.risk_per_lot(10.0) == 0.0
    assert bad.money_for_move(10.0, 1.0) == 0.0
    # Finite inputs whose money result overflows are unreadable.
    assert SPEC.risk_per_lot(1e308) == 0.0
    assert SPEC.money_for_move(1e308, 1e308) == 0.0


def test_size_position_none_spec_and_nonpositive_prices():
    r = size_position(balance=10_000, risk_pct=0.01, entry=2000.0,
                      stop=1990.0, spec=None)
    assert r.lots == 0.0 and r.reason
    for entry, stop in ((-2000.0, -2010.0), (0.0, -10.0),
                        (2000.0, 0.0), (-2000.0, 1990.0)):
        r = size_position(balance=10_000, risk_pct=0.01,
                          entry=entry, stop=stop, spec=SPEC)
        assert r.lots == 0.0 and r.reason, (entry, stop)


# ------------------------------------------------------------- 7. friction
def test_friction_supplied_unreadable_spread_refuses_no_fallback():
    for bad in (NAN, INF, "0.01", True):
        a = assess_entry_friction(
            entry=2000.0, stop=1990.0, spread_price=bad,
            spread_points=240, point=0.001)
        assert a.refused, bad
        assert a.spread_price is None
    # Fallback only when no price spread was supplied at all.
    ok = assess_entry_friction(entry=2000.0, stop=1990.0,
                               spread_price=None,
                               spread_points=240, point=0.001)
    assert not ok.refused
    assert ok.ratio == pytest.approx(0.024)


def test_friction_overflow_fields_finite_or_absent():
    a = assess_entry_friction(entry=2000.0, stop=1990.0,
                              spread_points=1e308, point=1e308)
    assert a.refused
    assert a.spread_price is None and a.ratio is None
    assert a.stop_distance == pytest.approx(10.0)
    b = assess_entry_friction(entry=1.0, stop=0.9999999999,
                              spread_price=1e308)
    assert b.refused and b.ratio is None
    assert math.isfinite(b.spread_price)


# ------------------------------------------------------ 8. equity <= 0
def test_check_equity_nonpositive_is_unknown_not_halt(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10_000.0)
    for equity in (0.0, -5_000.0):
        d = _check(g, balance=10_000.0, equity=equity)
        assert d.allowed and not g.halted, equity
    # The balance leg is still judged when equity is unknown.
    d = _check(g, balance=8_000.0, equity=0.0)
    assert not d.allowed and g.halted


# --------------------------------------------------------- 9. P&L overflow
def test_pnl_overflow_books_unknown_finite_state(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10_000.0)
    g.record_outcome(1e308, 10_000.0)
    g.record_outcome(1e308, 10_000.0)
    st = g.state
    assert st["day_realized"] == 1e308
    assert st["week_realized"] == 1e308
    assert st["day_pnl_unknown"] == 1
    assert st["week_pnl_unknown"] == 1
    assert math.isfinite(st["day_realized"])
    g2 = _guards(tmp_path)  # reload: no corruption, no reset
    assert g2.load_error is None
    assert g2.state["day_realized"] == 1e308
    assert g2.state["day_pnl_unknown"] == 1


def test_partial_pnl_overflow_books_unknown(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10_000.0)
    g.record_partial(-1e308, 10_000.0)
    g.record_partial(-1e308, 10_000.0)
    st = g.state
    assert st["day_realized"] == -1e308
    assert st["day_pnl_unknown"] == 1
    assert math.isfinite(st["week_realized"])


# ------------------------------------------------------------ sane anchors
def test_gold_sizing_both_sizers():
    r = size_position(balance=10_000, risk_pct=0.01, entry=2000.0,
                      stop=1990.0, spec=SPEC)
    assert r.lots == pytest.approx(0.10)
    assert r.risk_money == pytest.approx(100.0)
    r2 = size_for_risk(100, 10, SPEC)
    assert r2.ok and r2.lots == Decimal("0.10")
    assert r2.realized_risk == Decimal(100)


def test_degenerate_spec_refused_both_sizers():
    bad = SymbolSpec(name="X", tick_value=0.0, tick_size=0.01)
    assert size_position(balance=10_000, risk_pct=0.01,
                         entry=2000.0, stop=1990.0,
                         spec=bad).lots == 0.0
    assert not size_for_risk(100, 10, bad).ok


def test_halt_latch_holds_and_clears_on_recovery(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(100.0)
    assert not _check(g, balance=84.0, equity=84.0,
                      new_risk_money=1.0).allowed  # -16%
    assert g.halted
    assert not _check(g, balance=88.0, equity=88.0,
                      new_risk_money=1.0).allowed  # -12%
    assert g.halted
    assert _check(g, balance=95.0, equity=95.0,
                  new_risk_money=1.0).allowed      # -5%
    assert not g.halted


def test_streak_not_cleared_by_recovery_balance_only_never_clears(
        tmp_path):
    g = _guards(tmp_path, max_consecutive_losses=1)
    g.note_balance(100.0)
    g.record_outcome(-20.0, 80.0)  # drawdown + streak causes
    assert set(g.state["halt_causes"]) == {
        "drawdown", "consecutive_losses"}
    # Balance-only recovery evidence never clears the latch.
    assert not _check(g, balance=120.0, new_risk_money=1.0).allowed
    assert "drawdown" in g.state["halt_causes"]
    # Equity recovery clears drawdown only; streak keeps halting.
    assert not _check(g, balance=80.0, equity=120.0,
                      new_risk_money=1.0).allowed
    assert g.state["halt_causes"] == ["consecutive_losses"]


def test_cfg_mutation_nan_resanitized(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10_000.0)
    g.cfg.max_drawdown_pct = NAN
    g.cfg.max_consecutive_losses = NAN
    d = _check(g, balance=8_000.0, equity=8_000.0)  # -20% vs 15%
    assert not d.allowed and g.halted
