"""Backtest/replay parity lane: gap-through-stop fills at the
open (live), fvg_limit grades net of spread time-ordered, and
degenerate inputs never book NaN R."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.common import simulate_exit
from goldenswing.playbooks.fib_extension import simulate_ladder
from goldenswing.playbooks.owner_method import Trigger
from goldenswing.playbooks.owner_method import simulate as om_sim
from goldenswing.playbooks.strategy_breadth import simulate as sb_sim
from goldenswing.playbooks.sweep_reclaim import ReclaimSignal
from goldenswing.playbooks.sweep_reclaim import simulate as sw_sim

# long entry 100 stop 90 target 120; next bar gaps open 80
DF = pd.DataFrame({"open": [100.0, 80.0], "high": [100.0, 85.0],
                   "low": [100.0, 75.0], "close": [100.0, 82.0]})
TRIG = Trigger(kind="fvg", index=0, direction=1, entry=100.0,
               stop=90.0, target=120.0)
LIVE_R = -2.024  # (80-100)/10 - 0.24/10


def test_gap_stop_fills_at_open_every_simulator():
    assert om_sim(DF, TRIG)["r"] == LIVE_R
    assert sb_sim(DF, 0, 1, 90.0) == LIVE_R
    sig = ReclaimSignal(index=0, direction=1, entry=100.0, stop=90.0,
                        target=120.0, level=95.0, extreme=89.0,
                        score=1.0, grade="A", components={})
    assert sw_sim(DF, sig) == LIVE_R
    out = simulate_ladder(DF.high.to_numpy(float),
                          DF.low.to_numpy(float),
                          DF.close.to_numpy(float), TRIG, 130.0,
                          open_=DF.open.to_numpy(float))
    assert out["r"] == LIVE_R


def test_common_simulate_exit_degenerate_refused():
    o = np.array([100.0, 80.0]); h = np.array([100.0, 85.0])
    l = np.array([100.0, 75.0]); c = np.array([100.0, 82.0])
    assert simulate_exit(1, 100, 90, 95, 120, o, h, l, c, 0)[0] == LIVE_R
    assert simulate_exit(1, float("nan"), 90, 95, 120,
                         o, h, l, c, 0) is None
    assert simulate_exit(1, 100, 90, 95, 120, o, h, l, c, 0,
                         spread=-5.0) is None
    assert simulate_exit(0, 100, 110, 105, 80, o, h, l, c, 0) is None
    assert simulate_exit(1, 100, 90, 95, 80, o, h, l, c, 0) is None


def test_fvg_limit_net_spread_and_time_order():
    from goldenswing.playbooks.fvg_limit import _simulate
    from goldenswing.v2_confluence.fvg import FVGZone
    # flat bars for ATR, touch bar penetrates zone top=100 bottom=95
    n = 30
    o = np.full(n, 102.0); h = np.full(n, 103.0)
    l = np.full(n, 101.0); c = np.full(n, 102.0)
    touch = 20
    l[touch] = 98.0; c[touch] = 99.0; o[touch] = 102.0; h[touch] = 102.0
    # next bar: gaps through stop AND closes below zone bottom;
    # intrabar stop (gap fill at open) must win over invalidation
    o[touch + 1] = 90.0; h[touch + 1] = 91.0
    l[touch + 1] = 89.0; c[touch + 1] = 90.0
    zone = FVGZone(top=100.0, bottom=95.0, mid=97.5, direction=1,
                   formed_idx=10, anchor_idx=9)
    sim = _simulate(zone, touch, o, h, l, c)
    assert sim is not None
    entry, stop, _target, r, _idx, reason = sim
    assert reason == "stop"
    risk = entry - stop
    assert r == (90.0 - entry) / risk - 0.24 / risk
