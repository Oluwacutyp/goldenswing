"""Indicator-depth lane: 13 new hierarchy earners registered,
evidence complete, unthreaded produces nothing."""
from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import (
    AoHierM1Playbook,
    AroonHierM1Playbook,
    BbReversionCounterM1Playbook,
    EmaCrossHierM1Playbook,
    HullHaHierPlaybook,
    MacdHistHierM1Playbook,
    ObvHaHierPlaybook,
    PivotHierM1Playbook,
    RocHierM1Playbook,
    SarHierM1Playbook,
    SupertrendHierM1Playbook,
    TsiHierM1Playbook,
    WilliamsHierM1Playbook,
)

NEW = {
    "supertrend_hier_m1", "ema_cross_hier_m1", "williams_hier_m1",
    "aroon_hier_m1", "sar_hier_m1", "hull_ha_hier", "roc_hier_m1",
    "tsi_hier_m1", "ao_hier_m1", "macd_hist_hier_m1",
    "bb_reversion_counter_m1", "pivot_hier_m1", "obv_ha_hier",
}
CLASSES = [SupertrendHierM1Playbook, EmaCrossHierM1Playbook,
           WilliamsHierM1Playbook, AroonHierM1Playbook,
           SarHierM1Playbook, HullHaHierPlaybook, RocHierM1Playbook,
           TsiHierM1Playbook, AoHierM1Playbook,
           MacdHistHierM1Playbook, BbReversionCounterM1Playbook,
           PivotHierM1Playbook, ObvHaHierPlaybook]


def test_registry_125_new_earners_present():
    assert len(PLAYBOOK_NAMES) == 139  # indicator-depth +13  # Paul setups lane +4 additive = 129
    assert NEW <= set(PLAYBOOK_NAMES)
    assert NEW <= set(PLAYBOOK_EVIDENCE)


def test_unthreaded_produces_nothing():
    import pandas as pd
    ctx = EngineContext(df=pd.DataFrame(), states=[], years=1.0,
                        instrument="XAUUSD")
    for cls in CLASSES:
        assert cls().candidates(ctx) == []
