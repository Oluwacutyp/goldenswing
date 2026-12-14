"""Risk/sizing degenerate round 4 audit (failing-first).

Headline: the exec4 inflated-equity guard (equity > 20x balance is
a broken read) lived ONLY in check_new_trade.  record_outcome,
record_partial and note_equity still trusted any positive equity:
a cents/unit-error equity of 1e9 against an 8k balance cleared a
latched 20% drawdown halt as a "recovery", and prevented the
latch on the partial leg that breached.  Plus: Kelly crashed on
non-iterable rows, drawdown_snapshot emitted inf percentages,
RiskPool state emitted inf budget and a mutated friction_frac
minted full headroom under an open layer, a guards.cfg replaced
with None/junk crashed check, a persisted state_corrupt cause
with halted=false allowed new risk, Decimal money past float
range sized/emitted inf at the float boundary, and the drawdown
reason printed "inf%".
"""
import json
import math
from decimal import Decimal

from goldenswing.execution.risk import RiskGuards, drawdown_snapshot, gold_spec
from goldenswing.live.sizing import RiskPool, kelly_fraction, size_for_risk


def _guards(tmp_path):
    return RiskGuards(tmp_path / "risk.json")


def _latched(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10000.0)
    g.record_outcome(-2000.0, 8000.0)
    assert g.halted
    return g


# ------------------------------------------------ inflated equity
def test_inflated_equity_outcome_never_clears_halt(tmp_path):
    g = _latched(tmp_path)
    g.record_outcome(10.0, 8010.0, equity=1e9)
    assert g.halted
    assert g.state["last_equity"] != 1e9


def test_inflated_equity_note_never_clears_halt(tmp_path):
    g = _latched(tmp_path)
    assert g.note_equity(1e9, balance=8000.0) is False
    assert g.halted


def test_inflated_equity_partial_never_prevents_latch(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(10000.0)
    g.record_partial(-2000.0, 8000.0, equity=1e9)
    assert g.halted


def test_sane_equity_recovery_still_clears(tmp_path):
    g = _latched(tmp_path)
    assert g.note_equity(9500.0, balance=8000.0) is True
    assert not g.halted


# ------------------------------------------------------------- kelly
def test_kelly_non_iterable_rows_cold_start():
    for rows in (123, 1.5, object()):
        out = kelly_fraction(rows, cap=0.02)
        assert out["fraction"] == 0.01
        assert out["n"] == 0


# ---------------------------------------------------------- snapshot
def test_snapshot_overflow_never_inf():
    out = drawdown_snapshot(day_start_balance=5e-324,
                            balance=-1e308, limit=0.15)
    assert out["breached"] is True
    for v in (out["drawdown_pct"], out["distance_pct"]):
        assert v is None or math.isfinite(v)


def test_drawdown_reason_never_inf_percent(tmp_path):
    g = _guards(tmp_path)
    g.note_balance(5e-324)
    g.record_outcome(-1.0, -1e308)
    assert g.halted
    assert "inf" not in g.state["halt_reason"]


# -------------------------------------------------------------- pool
def test_pool_state_never_inf():
    pool = RiskPool(Decimal("1e400"))
    state = pool.state()
    assert all(math.isfinite(state[k])
               for k in ("budget", "consumed", "headroom"))


def test_pool_mutated_friction_never_mints_headroom():
    pool = RiskPool(1000)
    assert pool.authorize("a", 1, 3700, 3690, 1, gold_spec())
    pool.friction_frac = Decimal(-100)
    pool.move_stop("a", 3699)
    # Layer still open with ~100 raw risk: headroom must stay
    # under budget, never refund past the layer's own risk.
    assert pool.consumption() >= 100
    assert pool.headroom() <= 900


def test_size_for_risk_decimal_past_float_range_declines():
    out = size_for_risk(Decimal("1e400"), 10, gold_spec())
    assert not out.ok
    out = size_for_risk(100, Decimal("1e-400"), gold_spec())
    assert not out.ok


# ------------------------------------------------------------ guards
def test_guards_cfg_replaced_with_junk_never_crashes(tmp_path):
    for junk in (None, object(), "cfg"):
        g = _guards(tmp_path)
        g.cfg = junk
        decision = g.check_new_trade(
            balance=1000.0, open_risk_money=0.0,
            new_risk_money=1.0, open_count=0)
        assert decision.allowed


def test_persisted_corrupt_cause_without_halt_fails_closed(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(
        {"halted": False, "halt_causes": ["state_corrupt"],
         "halt_reason": "corrupt"}))
    g = RiskGuards(path)
    assert g.halted
    assert not g.check_new_trade(
        balance=1000.0, open_risk_money=0.0,
        new_risk_money=1.0, open_count=0).allowed
