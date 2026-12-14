"""Hierarchy2 earners: registry, earner contract, fail-closed."""
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import (
    InversionHierM1Playbook,
    OwnerShapeHaHierPlaybook,
    QmM5HierM1Playbook,
    SweepReversalHaHierPlaybook,
)

NEW = ("sweep_reversal_ha_hier", "inversion_hier_m1",
       "qm_m5_hier_m1", "owner_shape_ha_hier")
CLASSES = (SweepReversalHaHierPlaybook, InversionHierM1Playbook,
           QmM5HierM1Playbook, OwnerShapeHaHierPlaybook)


def test_registered():
    for name in NEW:
        assert name in PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 129  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # deadcensus merge +3, indicators +10 = 87  # Paul setups lane +4 additive = 129


def test_earner_contract_set_frames():
    for cls in CLASSES:
        pb = cls()
        assert hasattr(pb, "set_frames")
        pb.set_frames()  # no frames: must not raise


def test_no_frames_no_candidates():
    import pandas as pd
    df = pd.DataFrame({
        "open": [1.0] * 400, "high": [1.0] * 400,
        "low": [1.0] * 400, "close": [1.0] * 400})
    df.index = pd.date_range("2026-01-01", periods=400,
                             freq="5min", tz="UTC")
    for cls in CLASSES:
        pb = cls()
        pb.set_frames()
        ctx = EngineContext(df=df, states=[], years=0.0)
        assert pb.candidates(ctx) == []
