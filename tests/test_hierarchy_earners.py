"""Hierarchy earners registration (hierarchy lane 2026-12-12).

Shapes dead solo earned in HTF bias -> setup -> LTF trigger
sequence (Heikin Ashi included); registered live, registry
65 -> 70.  Without threaded frames producers return [].
"""
import numpy as np
import pandas as pd

from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES, spec_for)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import (
    CisdHaHierPlaybook, CloudHaHierPlaybook, CloudHierM1Playbook,
    FibHierM1Playbook, MacdHierM1Playbook, heikin_ashi)

EARNERS = {
    "macd_hier_m1": MacdHierM1Playbook,
    "cisd_ha_hier": CisdHaHierPlaybook,
    "cloud_hier_m1": CloudHierM1Playbook,
    "cloud_ha_hier": CloudHaHierPlaybook,
    "fib_hier_m1": FibHierM1Playbook,
}


def _frame(n=400, start="2026-01-01", freq="5min"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = 4000 + np.cumsum(np.random.default_rng(7).normal(0, 1, n))
    return pd.DataFrame(
        {"open": c, "high": c + 1, "low": c - 1, "close": c},
        index=idx)


def test_hierarchy_earners_registered_native_m5():
    for name, cls in EARNERS.items():
        assert name in PLAYBOOK_NAMES
        spec = spec_for(name)
        assert spec.playbook_class is cls
        assert spec.native_tf == "M5"
        assert cls().name == name


def test_no_threaded_frames_no_candidates():
    df = _frame()
    ctx = EngineContext(df=df, states=[], years=0.1)
    for cls in EARNERS.values():
        assert cls().candidates(ctx) == []


def test_heikin_ashi_shape():
    df = _frame(50).reset_index(names="time")
    ha_o, ha_h, ha_l, ha_c = heikin_ashi(df)
    assert len(ha_c) == 50
    assert (ha_h >= np.maximum(ha_o, ha_c) - 1e-9).all()
    assert (ha_l <= np.minimum(ha_o, ha_c) + 1e-9).all()
