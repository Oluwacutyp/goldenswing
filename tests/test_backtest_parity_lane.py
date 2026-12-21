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

# long entry 200 stop 190 target 220 (risk 5% of entry, the
# honest scale); next bar gaps open 180
DF = pd.DataFrame({"open": [200.0, 180.0], "high": [200.0, 185.0],
                   "low": [200.0, 175.0], "close": [200.0, 182.0]})
TRIG = Trigger(kind="fvg", index=0, direction=1, entry=200.0,
               stop=190.0, target=220.0)
LIVE_R = -2.024  # (180-200)/10 - 0.24/10


def test_gap_stop_fills_at_open_every_simulator():
    assert om_sim(DF, TRIG)["r"] == LIVE_R
    assert sb_sim(DF, 0, 1, 190.0) == LIVE_R
    # Producer-coherent signal: components sum to the score,
    # grade is the score's own grade, and the index sits past
    # detect()'s 300-bar warmup (simulate() books no R for a
    # pre-warmup/forged index — round11, pinned in
    # test_play11b_audit).  Same geometry as DF, replayed on a
    # warmup-length frame: 301 flat bars at the entry, then
    # the identical gap bar.
    warm = pd.DataFrame({
        "open": [200.0] * 301 + [180.0],
        "high": [200.0] * 301 + [185.0],
        "low": [200.0] * 301 + [175.0],
        "close": [200.0] * 301 + [182.0]})
    sig = ReclaimSignal(
        index=300, direction=1, entry=200.0, stop=190.0,
        target=220.0, level=195.0, extreme=189.0,
        score=100.0, grade="A+",
        components={"depth": 15.0, "reclaim_close": 20.0,
                    "wick": 15.0, "freshness": 10.0,
                    "relvol": 10.0, "displacement": 15.0,
                    "condition": 10.0, "cleanliness": 5.0})
    assert sw_sim(warm, sig) == LIVE_R
    out = simulate_ladder(DF.high.to_numpy(float),
                          DF.low.to_numpy(float),
                          DF.close.to_numpy(float), TRIG, 230.0,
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
