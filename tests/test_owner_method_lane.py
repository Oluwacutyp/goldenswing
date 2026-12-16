"""Owner-method lane 2026-12-12: EMA200 H1+M15 direction earner."""
import numpy as np
import pandas as pd

from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.owner_shape import (
    OwnerEmaDirPlaybook,
    OwnerShapePlaybook,
    _ema200_side_asof,
)


def _frame(n=400, start=2000.0, step=0.5, minutes=15):
    idx = pd.date_range("2026-01-01", periods=n,
                        freq=f"{minutes}min", tz="UTC")
    close = start + step * np.arange(n)
    return pd.DataFrame(
        {"open": close - 0.1, "high": close + 0.3,
         "low": close - 0.3, "close": close,
         "volume": np.ones(n)}, index=idx)


def test_registered_and_evidence():
    assert "owner_ema_dir" in PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 133  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # Paul setups lane +4 additive = 129
    assert "owner_ema_dir" in PLAYBOOK_EVIDENCE


def test_direction_mode_default_unchanged():
    assert OwnerShapePlaybook().direction_mode == "sma_all_align"
    assert OwnerEmaDirPlaybook().direction_mode == "ema200_h1_m15"
    assert OwnerEmaDirPlaybook.name == "owner_ema_dir"


def test_ema200_side_causal_last_closed():
    h1 = _frame(300, minutes=60)
    m15_times = pd.DatetimeIndex(
        [h1.index[250] + pd.Timedelta(minutes=30)])
    side = _ema200_side_asof(
        h1.reset_index(names="time"), "H1", m15_times)
    # H1 bar 250 still forming at +30m; last closed is 249, rising
    assert side[0] == 1


def test_no_frames_no_candidates():
    pb = OwnerEmaDirPlaybook()
    ctx = EngineContext(df=_frame(300), states=[], years=1.0,
                        instrument="XAUUSD")
    assert pb.candidates(ctx) == []
