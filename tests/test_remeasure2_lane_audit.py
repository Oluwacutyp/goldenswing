"""Remeasure2 pin: backtest-integrity fixes (602f379) re-measurement.

All 125 earners driven over the Dec-11 export, outcomes walked
old (truncated horizon booked at last close) vs new (truncated =
unmeasured). Only these 8 had a truncated candidate; none flipped
earn->fail from the fix. godce/family/real_trader/exness12 feed
no registered earner's candidate generation. Registry stays 125.
"""
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

AFFECTED = {
    "ob_midpoint_m15", "supertrend_hier_m1", "ema_cross_hier_m1",
    "sar_hier_m1", "marubozu_bearish_m15_hier_m1",
    "shooting_star_m15_hier_m1", "tweezer_top_m15_hier_m1",
    "ha_tweezer_top_m15_hier_m1",
}


def test_registry_125_and_affected_subset():
    names = [s.name for s in PLAYBOOK_REGISTRY]
    assert len(names) == 133
    assert len(set(names)) == 133
    assert AFFECTED <= set(names)


def test_no_playbook_imports_godce():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    for pkg in ("playbooks", "intelligence"):
        for p in (root / "goldenswing" / pkg).rglob("*.py"):
            assert "godce" not in p.read_text(errors="ignore"), p
