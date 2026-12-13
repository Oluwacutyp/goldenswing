"""Sizing lane audit 2026-12-13: degenerate inputs decline/sanitize,
never size at the cap, raise in the order path, or mint headroom."""
import math
from decimal import Decimal

import pytest

from goldenswing.execution.consolidated_desk import size_for_trade
from goldenswing.execution.desks import daily_loss_state, desk_risk_cap
from goldenswing.execution.risk import SymbolSpec, gold_spec, size_position
from goldenswing.live.min_lot import evaluate_min_lot
from goldenswing.live.sizing import (
    RiskPool,
    VolumeConstraints,
    kelly_fraction,
    quantize_down,
    size_for_risk,
)

SPEC = gold_spec()
NAN, INF = float("nan"), float("inf")


@pytest.mark.parametrize("bad", [NAN, INF, -INF, True, None, "junk"])
def test_size_for_risk_degenerate_declines(bad):
    assert not size_for_risk(bad, 10, SPEC).ok
    assert not size_for_risk(100, bad, SPEC).ok


def test_size_for_risk_degenerate_constraints_decline():
    for cons in (
            VolumeConstraints(Decimal(60), Decimal(50),
                              Decimal("0.01")),  # min > max: was 60 lots
            VolumeConstraints(Decimal(-1), Decimal(50),
                              Decimal("0.01")),
            VolumeConstraints(Decimal("0.01"), Decimal(50),
                              Decimal("NaN")),
            VolumeConstraints(Decimal("0.01"), Decimal(50),
                              Decimal("0.01"), Decimal("NaN"))):
        assert not size_for_risk(100, 10, SPEC, constraints=cons).ok
    cons = VolumeConstraints(Decimal("0.01"), Decimal(50),
                             Decimal("0.01"), Decimal(1))
    assert not size_for_risk(100, 10, SPEC, constraints=cons,
                             open_volume=NAN).ok
    assert not size_for_risk(100, 10, SPEC, constraints=cons,
                             open_volume=-5).ok
    with pytest.raises(ValueError):
        quantize_down(Decimal("NaN"), Decimal("0.01"))


def test_kelly_degenerate_params_sanitize():
    rows = [{"r_net": 1.0}] * 15 + [{"r_net": -1.0}] * 10
    for kw in ({"cap": NAN}, {"cap": INF}, {"cap": -1},
               {"cap": 0.02, "floor": NAN}, {"cap": 0.02, "floor": 0.05},
               {"cap": 0.02, "kelly_mult": INF},
               {"cap": 0.02, "kelly_mult": -1}):
        f = kelly_fraction(rows, **kw)["fraction"]
        assert math.isfinite(f) and 0 < f <= 0.02
    for cold in (NAN, INF, -0.5):
        f = kelly_fraction([], cap=0.02, cold_start=cold)["fraction"]
        assert math.isfinite(f) and 0 < f <= 0.02
    assert kelly_fraction(None, cap=0.02)["source"] == "cold_start"
    bool_rows = kelly_fraction([{"r_net": True}] * 25, cap=0.02)
    assert bool_rows["skipped"] == 25


def test_risk_pool_degenerate():
    for budget in (NAN, INF, -100, "x", None, True):
        pool = RiskPool(budget)
        assert not pool.authorize("a", 0.01, 4300, 4290, 1, SPEC)
        assert pool.headroom() == 0
    pool = RiskPool(100, friction_frac=INF)
    assert pool.authorize("a", 0.01, 4300, 4290, 1, SPEC)
    pool.move_stop("a", 4300)
    assert pool.consumption() == Decimal("0.500")  # default reserve
    assert not RiskPool(100).authorize("a", 0.01, 4300, 4290, 1.5, SPEC)
    assert not RiskPool(100).authorize("a", 0.01, 4300, 4290, True, SPEC)
    assert not RiskPool(100).authorize(
        "a", 0.01, 4300, 4290, 1, SymbolSpec("X", 1, 0))


def test_desk_and_daily_degenerate():
    assert desk_risk_cap(NAN, 0.02) == 0.0
    assert desk_risk_cap(INF, INF) == 0.0
    assert desk_risk_cap(-1, -1) == 0.0
    assert desk_risk_cap(0.01, 0.02) == 0.005
    assert daily_loss_state(NAN)["halt"] is True
    assert size_for_trade(balance="x", risk_pct=0.01, entry=4300,
                          stop=4290) == 0.0
    assert size_for_trade(balance=1000, risk_pct=5, entry=4300,
                          stop=4290) == 0.0


def test_min_lot_shield_degenerate():
    base = {"sl_distance": 10, "target_risk": 1, "equity": 1000}
    assert evaluate_min_lot(**base, free_margin=NAN)["decision"] == "skip"
    assert evaluate_min_lot(**{**base, "sl_distance": 0})["decision"] \
        == "skip"
    assert evaluate_min_lot(**{**base, "target_risk": -5})["decision"] \
        == "skip"
    fast = {"sl_distance": 100, "target_risk": 1, "equity": 100,
                "mode": "fixed_lots", "open_trades": 1}
    assert evaluate_min_lot(**fast)["decision"] == "skip"
    assert evaluate_min_lot(**{**fast, "open_trades": NAN})["decision"] \
        == "skip"


def test_size_position_degenerate():
    bad = SymbolSpec("X", 1, 0.01, volume_min=0, volume_max=50,
                     volume_step=0)
    assert not size_position(balance=1000, risk_pct=0.01, entry=4300,
                             stop=4290, spec=bad).ok
    assert not size_position(balance="1000", risk_pct=0.01, entry=4300,
                             stop=4290, spec=SPEC).ok
    assert SPEC.risk_per_lot(NAN) == 0.0
    assert SPEC.money_for_move(10, NAN) == 0.0
