"""Live-candidate audit regression (2026-12-12).

Every registered earner must be accounted for by a live route,
carry set_frames + evidence, and a candidates() defect must
never swallow silently into a dead-live earner.
"""
import pandas as pd

from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
    ROSTER_SPECS,
    ROSTER_SPECS_H1,
)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import MacdHierM1Playbook
from goldenswing.playbooks.registered_earners import KijunBouncePlaybook

FAMILY = {
    "vol_expansion_escape", "vol_failed_expansion",
    "trend_impulse_pullback", "trend_momentum_acceleration",
    "auction_value_acceptance", "auction_value_rejection",
    "auction_lvn_traversal", "mean_reversion_extension_fade",
    "mean_reversion_failed_continuation",
    "session_opening_breakout", "session_opening_failure",
    "session_drive_reversal", "session_asia_sweep",
    "qm_m5", "qm_m15", "qm_m15_daily", "levels_h4_sup_buy",
    "qm_d1", "levels_qm", "fvg_edge_m15"}


def test_every_registered_playbook_has_live_route():
    roster = {s.name for s in ROSTER_SPECS} | {
        s.name for s in ROSTER_SPECS_H1}
    accounted = set(MT5Runner._EARNERS) | roster | FAMILY
    assert set(PLAYBOOK_NAMES) <= accounted
    assert set(PLAYBOOK_NAMES) == set(PLAYBOOK_EVIDENCE)


def test_every_earner_has_set_frames():
    for name, (cls, _clock) in MT5Runner._EARNERS.items():
        assert hasattr(cls(), "set_frames"), name


def _frame(n=400):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.0, "volume": 1.0}, index=idx)


def test_earner_defect_never_silent():
    pb = KijunBouncePlaybook()
    f = _frame()
    pb.set_frames(f, f, f, f, m15_df=f, m1_df=f)
    pb._triggers = lambda scan: (_ for _ in ()).throw(
        RuntimeError("boom"))
    assert pb.candidates(EngineContext(
        df=f, states=[], years=0.0, instrument="XAUUSDm")) == []
    assert "boom" in pb.last_error


def test_hierarchy_defect_never_silent():
    pb = MacdHierM1Playbook()
    f = _frame()
    pb.set_frames(f, f, f, f, m15_df=f, m1_df=f)
    pb._setups = lambda fr: (_ for _ in ()).throw(
        RuntimeError("bang"))
    assert pb.candidates(EngineContext(
        df=f, states=[], years=0.0, instrument="XAUUSDm")) == []
    assert "bang" in pb.last_error
