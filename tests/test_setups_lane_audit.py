"""Paul setups lane audit: additive earners, collectors causal
and fail-closed on degenerate frames."""
import numpy as np
import pandas as pd

from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks.hierarchy import _F, _norm
from goldenswing.playbooks.paul_setups import (
    FreshLevelH4Playbook,
    LeftShoulderH4M1Playbook,
    LeftShoulderRetestCounterM1Playbook,
    RbsHaHierPlaybook,
    fresh_level_setups,
    left_shoulder_setups,
    rbs_setups,
)

NEW = ("rbs_ha_hier", "left_shoulder_h4_m1", "fresh_level_h4",
       "left_shoulder_retest_counter_m1")


def _frame(n=400, seed=3, tf="M15"):
    rng = np.random.default_rng(seed)
    c = 3700 + np.cumsum(rng.normal(0, 2, n))
    o = np.roll(c, 1); o[0] = c[0]
    h = np.maximum(o, c) + rng.uniform(0.1, 1.5, n)
    lo = np.minimum(o, c) - rng.uniform(0.1, 1.5, n)
    mins = {"M15": 15, "H4": 240, "D1": 1440}[tf]
    df = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n,
                              freq=f"{mins}min", tz="UTC"),
        "open": o, "high": h, "low": lo, "close": c,
        "tick_volume": rng.uniform(100, 900, n)})
    return _F(tf, _norm(df))


def test_additive_registry_129():
    assert len(PLAYBOOK_NAMES) == 139  # Paul setups +4 additive
    for name in NEW:
        assert name in PLAYBOOK_NAMES
        assert name in PLAYBOOK_EVIDENCE
    # existing Paul QM shapes untouched
    for name in ("qm_m15_daily", "qm_m15_daily_hier", "qm_d1",
                 "poc_hier_m1"):
        assert name in PLAYBOOK_NAMES


def test_collectors_degenerate_fail_closed():
    bad = _frame()
    bad.c = np.full(len(bad.c), np.nan)
    assert rbs_setups(bad) == []
    assert left_shoulder_setups(bad) == []
    assert fresh_level_setups({"M15": bad}) == []
    assert fresh_level_setups({}) == []


def test_collectors_sound_shapes():
    m15 = _frame(2000, seed=7)
    fr = {"M15": m15, "H4": _frame(500, seed=8, tf="H4"),
          "D1": _frame(200, seed=9, tf="D1")}
    for setups in (rbs_setups(m15), left_shoulder_setups(m15),
                   left_shoulder_setups(m15, retest=True),
                   fresh_level_setups(fr),
                   fresh_level_setups(fr, poc_magnet=True)):
        for t, d, stop, price in setups:
            assert d in (1, -1)
            assert np.isfinite(stop) and np.isfinite(price)
            assert (price - stop) * d > 0


def test_earner_classes_contract():
    for cls, bias, trig in (
            (RbsHaHierPlaybook, "ha", "ha_m5"),
            (LeftShoulderH4M1Playbook, "h4_ema", "m1_bos"),
            (FreshLevelH4Playbook, "h4_ema", "setup_close"),
            (LeftShoulderRetestCounterM1Playbook,
             "ema_counter", "m1_bos")):
        pb = cls()
        assert pb.bias_kind == bias and pb.trigger_kind == trig
        assert pb.measured and ("setups lane" in pb.measured
                or "causal remeasure" in pb.measured)
        # no threaded frames -> nothing, never guessed
        from goldenswing.playbooks.base import EngineContext
        df = _frame(400).df.set_index(
            pd.DatetimeIndex(_frame(400).df["time"]))
        ctx = EngineContext(df=df, states=[], years=1.0)
        assert pb.candidates(ctx) == []
