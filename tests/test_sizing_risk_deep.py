"""Sizing/risk deep lane (2026-12-12): non-finite inputs must fail
closed everywhere money is sized or guarded; lot-step arithmetic
must never emit a non-step size; the RiskPool ledger must never
undercount booked layers; the desk streak read must reach the
guard state (it called the ``state`` property as a method, so the
losing-streak risk factor could never fire)."""
from __future__ import annotations

import json
import math
from decimal import Decimal

import pytest

from goldenswing.execution.consolidated_desk import size_for_trade
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    SymbolSpec,
    drawdown_snapshot,
    gold_spec,
    size_position,
)
from goldenswing.live.min_lot import evaluate_min_lot
from goldenswing.live.sizing import (
    RiskPool,
    VolumeConstraints,
    kelly_fraction,
    size_for_risk,
)

NAN = float("nan")
INF = float("inf")
SPEC = gold_spec()


# ------------------------------------------------------------ size_position
@pytest.mark.parametrize("kw", [
    {"balance": NAN, "risk_pct": 0.01, "entry": 4000.0, "stop": 3990.0},
    {"balance": INF, "risk_pct": 0.01, "entry": 4000.0, "stop": 3990.0},
    {"balance": 10000.0, "risk_pct": NAN, "entry": 4000.0, "stop": 3990.0},
    {"balance": 10000.0, "risk_pct": 0.01, "entry": NAN, "stop": 3990.0},
    {"balance": 10000.0, "risk_pct": 0.01, "entry": 4000.0, "stop": INF},
])
def test_size_position_nonfinite_refused_not_raised(kw):
    r = size_position(spec=SPEC, **kw)
    assert not r.ok and r.lots == 0.0 and r.reason


def test_size_position_volume_max_step_floored():
    spec = SymbolSpec(name="X", tick_value=1.0, tick_size=0.01,
                      volume_min=0.01, volume_max=50.005,
                      volume_step=0.01)
    r = size_position(balance=10**7, risk_pct=0.02, entry=4000.0,
                      stop=3999.0, spec=spec)
    assert r.ok and r.lots == pytest.approx(50.00)


# ------------------------------------------------------------------- guards
def _guards(tmp_path, **cfg):
    g = RiskGuards(tmp_path / "s.json",
                   config=RiskConfig(**cfg) if cfg else None)
    g.note_balance(10000.0)
    return g


def test_check_new_trade_nonfinite_fails_closed(tmp_path):
    g = _guards(tmp_path)
    base = {"balance": 10000.0, "open_risk_money": 0.0,
                "new_risk_money": 100.0, "open_count": 0, "equity": 10000.0}
    for override in ({"balance": NAN}, {"balance": INF},
                     {"open_risk_money": NAN},
                     {"new_risk_money": NAN}, {"equity": NAN},
                     {"open_count": -1}):
        dec = g.check_new_trade(**{**base, **override})
        assert not dec.allowed and dec.reason, override
    assert g.check_new_trade(**base).allowed


def test_max_positions_zero_disables_like_other_guards(tmp_path):
    g = _guards(tmp_path, max_positions=0)
    dec = g.check_new_trade(balance=10000.0, open_risk_money=0.0,
                            new_risk_money=10.0, open_count=99)
    assert dec.allowed


def test_nonfinite_pnl_books_unknown_and_state_stays_valid(tmp_path):
    g = _guards(tmp_path)
    for _ in range(6):
        g.record_outcome(-100.0, 9400.0)
    assert g.halted
    g.record_outcome(NAN, 9400.0)
    g.record_partial(INF, 9400.0)
    raw = (tmp_path / "s.json").read_text()
    json.loads(raw, parse_constant=_reject_constant)
    assert math.isfinite(g.state["day_realized"])
    assert g.state["day_pnl_unknown"] == 2
    assert RiskGuards(tmp_path / "s.json").halted


def _reject_constant(value):
    raise ValueError(f"non-strict JSON constant {value}")


def test_poisoned_state_file_sanitized_on_load(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({
        "day_realized": NAN, "consecutive_losses": 6,
        "halted": True, "halt_reason": "6 consecutive losses",
        "halt_causes": ["consecutive_losses"]}))
    g = RiskGuards(path)
    assert g.halted
    assert math.isfinite(g.state["day_realized"])


def test_drawdown_snapshot_nonfinite():
    snap = drawdown_snapshot(day_start_balance=10000.0, balance=NAN,
                             limit=0.15)
    assert snap["drawdown_pct"] is None and not snap["breached"]


# -------------------------------------------------------------------- kelly
def test_kelly_skips_unusable_rows():
    # Distinct dicts: size9a counts one aliased row object
    # as one trade, so [row] * 10 is not ten journal rows.
    rows = ([{"r_net": 1.5} for _ in range(10)]
            + [{"r_net": -1.0} for _ in range(10)]
            + [{"r_net": None}, {}, {"r_net": NAN}, {"r_net": "x"}])
    ev = kelly_fraction(rows, cap=0.02)
    assert math.isfinite(ev["fraction"])
    assert ev["n"] == 20 and ev["skipped"] == 4


# --------------------------------------------------------------- size_for_risk
def test_size_for_risk_min_override_is_step_multiple():
    cons = VolumeConstraints(min_volume=Decimal("0.01"),
                             max_volume=Decimal(50),
                             step=Decimal("0.05"))
    r = size_for_risk(Decimal(30), Decimal(10), SPEC,
                      constraints=cons)  # raw 0.03 lots
    assert r.ok and r.lots == Decimal("0.05") and r.min_override


# ----------------------------------------------------------------- RiskPool
def test_pool_duplicate_layer_refused():
    pool = RiskPool(Decimal(1000))
    assert pool.authorize("L1", Decimal("0.10"), 4000, 3990, 1, SPEC)
    assert not pool.authorize("L1", Decimal("0.01"), 4000, 3990, 1, SPEC)
    assert pool.consumption() == Decimal("100.0")


@pytest.mark.parametrize("lots,direction", [
    (Decimal(0), 1), (Decimal("-0.01"), 1),
    (Decimal("0.01"), 0), (Decimal("0.01"), 2),
    (Decimal("NaN"), 1)])
def test_pool_invalid_layer_refused(lots, direction):
    pool = RiskPool(Decimal(1000))
    assert not pool.authorize("L", lots, 4000, 3990, direction, SPEC)
    assert pool.layer_ids() == []


# -------------------------------------------------------------- desk / minlot
def test_size_for_trade_nonfinite():
    assert size_for_trade(balance=NAN, risk_pct=0.01, entry=4000.0,
                          stop=3990.0) == 0.0
    assert size_for_trade(balance=10000.0, risk_pct=0.01, entry=INF,
                          stop=3990.0) == 0.0


def test_min_lot_nonfinite_skips():
    for kw in ({"sl_distance": NAN, "target_risk": 10.0, "equity": 1000.0},
               {"sl_distance": 10.0, "target_risk": 10.0, "equity": NAN},
               {"sl_distance": 10.0, "target_risk": INF, "equity": 1000.0}):
        d = evaluate_min_lot(**kw)
        assert d["decision"] == "skip" and d["lots"] == 0.0, kw
