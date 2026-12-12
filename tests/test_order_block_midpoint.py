"""order_block midpoint limit entry (quality lane 2026-12-12)."""
from goldenswing.playbooks.order_block import _Engine


def test_setup_entry_is_zone_midpoint():
    ob = {"direction": 1, "top": 110.0, "bottom": 100.0,
          "ob_idx": 1, "formed_idx": 2}
    s = _Engine._setup(ob, a=10.0, t=3)
    assert s["entry"] == 105.0
    assert s["invalidation"] == 100.0
    assert s["stop"] < 100.0
    ob2 = dict(ob, direction=-1)
    s2 = _Engine._setup(ob2, a=10.0, t=3)
    assert s2["entry"] == 105.0
    assert s2["invalidation"] == 110.0
    assert s2["stop"] > 110.0
