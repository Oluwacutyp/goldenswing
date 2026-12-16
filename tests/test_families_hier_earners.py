"""Families lane: hierarchy-composed family earner wired live +
formation-clock validation (invalid tf must not crash the scan)."""
import numpy as np
import pandas as pd

from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import (
    AUCTION_SPECS,
    PLAYBOOK_NAMES,
    REVERSION_SPECS,
    SESSION_SPECS,
    TREND_SPECS,
    VOL_SPECS,
)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.registered_earners import AuctionRejectionHierPlaybook


def test_registry_109_with_families_hier_earner():
    assert len(PLAYBOOK_NAMES) == 133  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 = 109  # Paul setups lane +4 additive = 129
    assert "auction_rejection_hier" in PLAYBOOK_NAMES
    assert "auction_rejection_hier" in PLAYBOOK_EVIDENCE


def test_families_are_13():
    specs = (VOL_SPECS + TREND_SPECS + AUCTION_SPECS
             + REVERSION_SPECS + SESSION_SPECS)
    assert len(specs) == 13


def _frame(n=60):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    c = np.linspace(4000, 4010, n)
    return pd.DataFrame(
        {"open": c, "high": c + 1, "low": c - 1, "close": c,
         "tick_volume": [100] * n}, index=idx)


def test_unthreaded_produces_nothing():
    ctx = EngineContext(df=_frame(50), states=[], years=0.0)
    assert AuctionRejectionHierPlaybook().candidates(ctx) == []


def test_invalid_formation_tf_does_not_crash():
    # Families lane defect: set_formation with a clock outside the
    # family's ladder made _trigger_tf raise KeyError mid-scan
    # (trend/auction), killing that evaluation.
    from goldenswing.execution.playbook_registry import AUCTION_SPECS as A
    from goldenswing.execution.playbook_registry import REVERSION_SPECS as R
    from goldenswing.execution.playbook_registry import SESSION_SPECS as S
    from goldenswing.execution.playbook_registry import TREND_SPECS as T
    df = _frame()
    for spec in T + A + R + S:
        pb = spec.playbook_class()
        pb.set_formation(df, "M1")  # not a formation clock
        if hasattr(pb, "set_htf_frame"):
            pb.set_htf_frame(df, "H4")
        if hasattr(pb, "set_formation_tf"):
            pb.set_formation_tf("M15")
        pb.candidates(EngineContext(df=df, states=[], years=0.0))
        pb.live_signal([], len(df) - 1, df)
