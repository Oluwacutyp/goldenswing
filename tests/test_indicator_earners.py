"""Indicators lane earners: registry, set_frames contract,
fail-closed without frames."""
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import (
    AdxHaHierPlaybook,
    BbSqueezeHierM1Playbook,
    CciHierM1Playbook,
    DonchianHierM1Playbook,
    KeltnerHierM1Playbook,
    PocHierM1Playbook,
    Rsi50HierM1Playbook,
    RsiCrossHierM1Playbook,
    StochHierM1Playbook,
    VwapHierM1Playbook,
)

CLASSES = (RsiCrossHierM1Playbook, Rsi50HierM1Playbook,
           StochHierM1Playbook, CciHierM1Playbook,
           VwapHierM1Playbook, PocHierM1Playbook,
           KeltnerHierM1Playbook, BbSqueezeHierM1Playbook,
           DonchianHierM1Playbook, AdxHaHierPlaybook)


def test_indicator_earners_registered():
    for cls in CLASSES:
        assert cls.name in PLAYBOOK_NAMES
        assert hasattr(cls, "set_frames")


def test_indicator_earners_fail_closed_without_frames():
    import pandas as pd
    df = pd.DataFrame({"time": pd.date_range(
        "2026-01-01", periods=400, freq="5min", tz="UTC"),
        "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0})
    ctx = EngineContext(df=df, states=[], years=1.0,
                        instrument="XAUUSD")
    for cls in CLASSES:
        assert cls().candidates(ctx) == []
