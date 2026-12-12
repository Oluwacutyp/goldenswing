"""Trend-following composed system: causality, exits, gate, earner."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.owner_method import Trigger
from goldenswing.playbooks.trend_following import (
    TrendBreakoutHoldPlaybook,
    TrendContext,
    ema,
    gen_entries,
    run_variant,
    simulate_exit,
)


def _frame(n, start, minutes, drift=0.35, amp=6.0, period=40,
           start_date="2026-01-01"):
    t = np.arange(n)
    close = start + drift * t + amp * np.sin(2 * np.pi * t / period)
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + 1.2
    low = np.minimum(open_, close) - 1.2
    times = pd.date_range(start_date, periods=n,
                          freq=f"{minutes}min", tz="UTC")
    return pd.DataFrame({"time": times, "open": open_, "high": high,
                         "low": low, "close": close})


def _frames(h1_n=900):
    return {"D1": _frame(320, 2000, 1440, drift=2.0, amp=30,
                         period=30, start_date="2025-01-01"),
            "H4": _frame(700, 2600, 240, drift=0.8, amp=15,
                         period=36, start_date="2025-09-01"),
            "H1": _frame(h1_n, 3000, 60),
            "M15": _frame(2000, 3100, 15, drift=0.09, amp=3,
                          period=48),
            "M5": _frame(4000, 3150, 5, drift=0.03, amp=1.5,
                         period=60)}


def test_ema_and_trend_score_shape():
    x = np.arange(300, dtype=float)
    e = ema(x, 50)
    assert np.isnan(e[48]) and np.isfinite(e[49])
    ctx = TrendContext(_frames(), "H1")
    assert ctx.score.shape == (900,)
    assert np.abs(ctx.score).max() <= 4.5
    # strong synthetic uptrend must read positive late
    assert ctx.score[-1] > 2.5
    assert ctx.gate_dir(len(ctx.df) - 1, "primary") == 1


def test_entries_causal_truncation_stability():
    frames = _frames()
    full = gen_entries(TrendContext(frames, "H1"), "primary")
    cut = 700
    trunc_frames = dict(frames)
    trunc_frames["H1"] = frames["H1"].iloc[:cut].reset_index(drop=True)
    trunc = gen_entries(TrendContext(trunc_frames, "H1"), "primary")
    for method in full:
        a = [(t.index, t.direction) for t in full[method]
             if t.index < cut - 30]
        b = [(t.index, t.direction) for t in trunc[method]
             if t.index < cut - 30]
        assert a == b, method


def test_exit_modes_stop_first_and_tail():
    frames = _frames()
    ctx = TrendContext(frames, "H1")
    i = 500
    entry = float(ctx.c[i])
    trig = Trigger("t", i, 1, entry, entry - 5.0, entry + 10.0)
    for mode in ("fixed15", "fixed2", "fixed3", "trail", "choch",
                 "trail_choch", "fixed2_choch"):
        r = simulate_exit(ctx, trig, mode)
        assert r is not None and r["exit"] > i
        assert r["mfe"] >= 0
    stats = run_variant(ctx, [trig], "fixed2")
    assert stats["n"] == 1 and "giveback" in stats


def test_earner_shape_and_no_frames_no_signal():
    pb = TrendBreakoutHoldPlaybook()
    assert pb.target_r == 3.0
    frames = _frames()
    pb.set_frames(frames["M5"], frames["H1"], frames["H4"],
                  frames["D1"])
    pairs = pb._triggers(frames["H1"])
    for trig, ev in pairs:
        risk = abs(trig.entry - trig.stop)
        assert abs(abs(trig.target - trig.entry) - 3 * risk) < 1e-9
        assert abs(ev["trend_score"]) >= 2.5
    ok, _why = pb._check_evidence(
        {"trend_score": 1.0, "exit_mode": "fixed3"}, 1)
    assert not ok
