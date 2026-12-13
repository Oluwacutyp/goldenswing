"""SMC-depth lane 2026-12-12: BPR hierarchy earner + precedence
bug regression (M15-shape hierarchy earners returned [] always).
"""
import numpy as np
import pandas as pd

from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES, spec_for
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import (
    BprHierM1Playbook,
    IfvgHierM1Playbook,
    _prep_frame,
    bpr_setups,
)


def test_bpr_registered_native_m5():
    assert "bpr_hier_m1" in PLAYBOOK_NAMES
    spec = spec_for("bpr_hier_m1")
    assert spec.playbook_class is BprHierM1Playbook
    assert spec.native_tf == "M5"


def _frame(n, freq, seed=3):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq,
                        tz="UTC")
    c = 4000 + np.cumsum(
        np.random.default_rng(seed).normal(0, 2, n))
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2, "low": c - 2,
         "close": c})


def test_m15_shape_earner_not_unconditionally_empty():
    # Regression: operator precedence made every M15-shape
    # hierarchy earner return [] even with frames threaded.
    m5 = _frame(2000, "5min")
    pb = IfvgHierM1Playbook()
    pb.set_frames(m5_df=m5, m15_df=_frame(1000, "15min"),
                  m1_df=_frame(5000, "1min"),
                  h4_df=_frame(500, "4h"), d1_df=_frame(300, "1D"))
    ctx = EngineContext(
        df=m5.set_index(pd.DatetimeIndex(m5["time"])),
        states=[], years=0.1)
    # Must reach setup collection (may legitimately find none on
    # synthetic data, but must not early-return on shape alone):
    called = []
    orig = pb._setups
    pb._setups = lambda fr: called.append(1) or orig(fr)
    pb.candidates(ctx)
    assert called


def test_bpr_setups_shape():
    f = _prep_frame("M15", _frame(1000, "15min"))
    for t, d, stop, price in bpr_setups(f):
        assert d in (1, -1)
        assert (price - stop) * d > 0
