"""Battery14 pins: scalar targets refuse (not crash); chase cap
named on both sides."""
from goldenswing.execution.executor import (
    OrderRequest,
    validate_order_request,
)
from goldenswing.execution.mt5 import select_order_type

BASE = {"symbol": "XAUUSDm", "direction": 1, "volume": 0.01,
        "stop_loss": 3720.0, "entry_ref": 3738.0,
        "take_profit": 3760.0}


def test_scalar_targets_refused_not_crash():
    # orderpath2 magnitude check iterated targets before the
    # shape check: targets=3760.0 raised TypeError.
    for junk in (3760.0, 3760, "3760", None, {3760.0: 1}):
        r = validate_order_request(
            OrderRequest(**BASE, targets=junk))
        assert r is not None and not r.ok and r.reason_code


def test_huge_target_in_list_still_refused():
    r = validate_order_request(
        OrderRequest(**BASE, targets=[3760.0, 1e308]))
    assert r is not None and r.reason_code == "order.invalid_price"


def test_chase_cap_named_both_sides():
    kind, lvl, why = select_order_type(
        direction=1, price=4010.0, entry_ref=4000.0, atr=10.0,
        intent_family="market")
    assert kind == "limit" and lvl == 4000.0
    assert "chase cap" in why
    kind, lvl, why = select_order_type(
        direction=-1, price=3990.0, entry_ref=4000.0, atr=10.0,
        intent_family="market")
    assert kind == "limit" and lvl == 4000.0
    assert "chase cap" in why
    # Within cap: market family still goes market.
    assert select_order_type(
        direction=-1, price=3996.0, entry_ref=4000.0, atr=10.0,
        intent_family="market")[0] == "market"
