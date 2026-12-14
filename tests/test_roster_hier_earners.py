"""Roster lane: hierarchy-composed roster earners wired live."""
from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES, ROSTER_SPECS
from goldenswing.playbooks.registered_earners import (
    FvgMidlineHierPlaybook,
    KillzoneHierPlaybook,
)


def test_registry_109_with_roster_hier_earners():
    assert len(PLAYBOOK_NAMES) == 129  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 = 108  # Paul setups lane +4 additive = 129
    assert "fvg_midline_hier" in PLAYBOOK_NAMES
    assert "killzone_hier" in PLAYBOOK_NAMES
    assert "fvg_midline_hier" in PLAYBOOK_EVIDENCE
    assert "killzone_hier" in PLAYBOOK_EVIDENCE


def test_roster_is_16():
    assert len(ROSTER_SPECS) == 16
    names = {s.name for s in ROSTER_SPECS}
    assert "narrative" in names
    assert sum(1 for s in ROSTER_SPECS
               if s.route == "range_h4_h1") == 4


def test_unthreaded_produces_nothing():
    import pandas as pd

    from goldenswing.playbooks.base import EngineContext
    df = pd.DataFrame({
        "open": [1.0] * 50, "high": [1.1] * 50,
        "low": [0.9] * 50, "close": [1.0] * 50},
        index=pd.date_range("2026-01-01", periods=50, freq="h"))
    ctx = EngineContext(df=df, states=[], years=0.0)
    assert FvgMidlineHierPlaybook().candidates(ctx) == []
    assert KillzoneHierPlaybook().candidates(ctx) == []
