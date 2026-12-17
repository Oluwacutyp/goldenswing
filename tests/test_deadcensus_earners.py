"""Deadcensus earners registration (deadcensus lane 2026-12-12).

Every solo/single-TF dead verdict outside the hierarchy lane's
11 shapes was re-measured in hierarchy+HA; four earners wired,
registry 70 -> 74, fib_hier_m1 target upgraded to ext1618.
Without threaded frames producers return [].
"""
import numpy as np
import pandas as pd

from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES, spec_for
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import (
    FibHierM1Playbook,
    IfvgHierM1Playbook,
    RsiDivCounterM1Playbook,
    StochrsiHierM1Playbook,
    SweepReversalHaHierPlaybook,
)

EARNERS = {
    "sweep_reversal_ha_hier": SweepReversalHaHierPlaybook,
    "ifvg_hier_m1": IfvgHierM1Playbook,
    "rsi_div_counter_m1": RsiDivCounterM1Playbook,
    "stochrsi_hier_m1": StochrsiHierM1Playbook,
}


def _frame(n=400, freq="5min"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq,
                        tz="UTC")
    c = 4000 + np.cumsum(np.random.default_rng(7).normal(0, 1, n))
    return pd.DataFrame(
        {"open": c, "high": c + 1, "low": c - 1, "close": c},
        index=idx)


def test_deadcensus_earners_registered_native_m5():
    for name, cls in EARNERS.items():
        assert name in PLAYBOOK_NAMES
        spec = spec_for(name)
        assert spec.playbook_class is cls
        assert spec.native_tf == "M5"
        assert cls().name == name


def test_no_threaded_frames_no_candidates():
    ctx = EngineContext(df=_frame(), states=[], years=0.1)
    for cls in EARNERS.values():
        assert cls().candidates(ctx) == []


def test_fib_ext1618_live_signal_contract():
    pb = FibHierM1Playbook()
    ctx = EngineContext(df=_frame(), states=[], years=0.1)
    # The evidence dict is the producer's own identity claim
    # (trigger/bias/ltf_trigger, as candidates() stamps it);
    # an empty dict is absent evidence and refuses — the
    # contract under test is the ext1618 target geometry on
    # a fully-evidenced signal.
    ev = {"trigger": "fib", "bias": "ema",
          "ltf_trigger": "m1_bos"}
    ok, _ = pb.check_live_signal(None, ctx, context={
        "entry": 4000.0, "stop": 3990.0, "target": 4030.0,
        "direction": 1, "fib_hier_m1": dict(ev)})
    assert ok
    ok, why = pb.check_live_signal(None, ctx, context={
        "entry": 4000.0, "stop": 3990.0, "target": 3995.0,
        "direction": 1, "fib_hier_m1": dict(ev)})
    assert not ok and "behind entry" in why
