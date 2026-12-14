"""Trend registration + trend-management organ (2026-12-12)."""
import numpy as np
import pandas as pd

from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
    ROUTE_NATIVE,
    spec_for,
)
from goldenswing.live.trend_management import evaluate
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.trend_following import (
    TrendBreakoutHoldPlaybook,
    TrendCombinedChochPlaybook,
    TrendEmaBounceTrailPlaybook,
)
from tests.test_trend_following import _frames

NAMES = ("trend_breakout_hold", "trend_combined_choch",
         "trend_ema_bounce_trail")


def test_trend_earners_registered_native():
    assert len(PLAYBOOK_NAMES) == 129  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # deadcensus merge +3, indicators +10 = 87  # Paul setups lane +4 additive = 129
    for name in NAMES:
        spec = spec_for(name)
        assert spec is not None and spec.route == ROUTE_NATIVE
        assert spec.entry_thesis == "market"
        assert name in PLAYBOOK_EVIDENCE
    assert spec_for("trend_breakout_hold").native_tf == "H1"
    assert spec_for("trend_combined_choch").native_tf == "M15"
    assert spec_for("trend_ema_bounce_trail").native_tf == "M5"


def _swing_frame():
    # Uptrend with a confirmed HL, then a close through it.
    n = 80
    t = np.arange(n)
    close = 3000 + 2.0 * t + 8 * np.sin(2 * np.pi * t / 20)
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + 1.0
    low = np.minimum(open_, close) - 1.0
    times = pd.date_range("2026-01-01", periods=n, freq="15min",
                          tz="UTC")
    return pd.DataFrame({"time": times, "open": open_,
                         "high": high, "low": low, "close": close})


def test_organ_trail_only_tightens_and_choch_exits():
    frame = _swing_frame()
    v = evaluate(frame, direction=1, current_stop=2900.0,
                 mode="trail", bars_since_entry=10)
    assert v["action"] in ("trail", "hold")
    if v["action"] == "trail":
        assert v["new_stop"] > 2900.0
        assert abs(v["new_stop"] - (v["swing"] - 0.10 * v["atr"])) \
            < 1e-9
    # A stop already beyond the candidate never widens.
    v2 = evaluate(frame, direction=1, current_stop=99999.0,
                  mode="trail", bars_since_entry=10)
    assert v2["action"] == "hold"
    # Crash the last close through the last HL: CHoCH exit.
    crashed = frame.copy()
    crashed.loc[crashed.index[-1], "close"] = 2500.0
    crashed.loc[crashed.index[-1], "low"] = 2490.0
    v3 = evaluate(crashed, direction=1, current_stop=2900.0,
                  mode="choch", bars_since_entry=10)
    assert v3["action"] == "exit" and "CHoCH" in v3["reason"]
    # Entry-bar guard: no CHoCH exit in the first 2 bars.
    v4 = evaluate(crashed, direction=1, current_stop=2900.0,
                  mode="choch", bars_since_entry=2)
    assert v4["action"] != "exit"
    # Unknown mode fails closed to hold.
    v5 = evaluate(frame, direction=1, current_stop=2900.0,
                  mode="bogus", bars_since_entry=10)
    assert v5["action"] == "hold"


def test_management_shapes_stamp_opt_in():
    frames = _frames()
    for cls, tf, mode in (
            (TrendCombinedChochPlaybook, "M15", "choch"),
            (TrendEmaBounceTrailPlaybook, "M5", "trail")):
        pb = cls()
        pb.set_frames(frames["M5"], frames["H1"], frames["H4"],
                      frames["D1"])
        ctx = EngineContext(df=frames[tf], states=[], years=0.0)
        for cand in pb.candidates(ctx):
            assert cand.context["trend_management"]["mode"] == mode
            lc = cand.outcome.signal.live_context
            assert lc["trend_management"]["mode"] == mode
            ev = cand.context[cls.name]
            assert ev["exit_mode"] == mode
            assert abs(ev["trend_score"]) >= 2.5


def test_breakout_hold_no_management_opt_in():
    frames = _frames()
    pb = TrendBreakoutHoldPlaybook()
    assert pb.management_mode is None and pb.target_r == 3.0
    pb.set_frames(frames["M5"], frames["H1"], frames["H4"],
                  frames["D1"])
    ctx = EngineContext(df=frames["H1"], states=[], years=0.0)
    for cand in pb.candidates(ctx):
        assert "trend_management" not in cand.context
