"""Trend-lane degenerate-input audit pins.

Every case here fabricated a direction, a fill, a score or a
crash before the fix: corrupt bars poisoned recursions forever,
negative indices wrapped into the future, unknown modes booked
horizon exits, NaN conviction passed the earner gate, a future
trendline anchor was ingested on a past confirmation stamp.
Clean behaviour is pinned by the neighbour suites.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pandas as pd

from goldenswing.features.config import FeatureConfig
from goldenswing.features.trendlines import _Builder
from goldenswing.live.macrotrend import compute_macrotrend, ema_bias
from goldenswing.live.trend_momentum import (
    PreparedFrame,
    first_bar_after,
    last_visible_bar,
    pullback_geometry,
)
from goldenswing.playbooks import macd_momentum as mm
from goldenswing.playbooks import trend_following as tf
from goldenswing.playbooks import trendline_retest as tl
from goldenswing.playbooks.trend_momentum import TrendImpulsePullbackPlaybook


def _frame(n=300, start=2000.0, step=1.0, freq="15min"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq,
                        tz="UTC")
    c = start + step * np.arange(n)
    return pd.DataFrame(
        {"open": c - 0.5, "high": c + 1.0, "low": c - 1.0,
         "close": c}, index=idx)


# -- macrotrend ----------------------------------------------------

def test_macrotrend_corrupt_last_close_is_absent():
    df = _frame(60)
    df.iloc[-1, df.columns.get_loc("close")] = np.inf
    assert ema_bias(df, 20) == 0
    df.iloc[-1, df.columns.get_loc("close")] = -5.0
    assert ema_bias(df, 20) == 0


def test_macrotrend_corrupt_mid_bar_does_not_kill_bias():
    df = _frame(60)
    df.iloc[30, df.columns.get_loc("close")] = np.nan
    assert ema_bias(df, 20) == 1


def test_macrotrend_degenerate_period_and_frames():
    df = _frame(60)
    for period in (0, -5, float("nan"), True, "20"):
        assert ema_bias(df, period) == 0
    bad = df.copy()
    bad["close"] = ["x"] * len(bad)
    assert ema_bias(bad, 20) == 0
    assert compute_macrotrend("junk").d1_ema == 0
    assert compute_macrotrend(None).alignment_level == 1.0


# -- live trend momentum -------------------------------------------

def test_prepared_frame_corrupt_bar_absent_not_poison():
    df = _frame(60)
    df.iloc[40, df.columns.get_loc("high")] = np.inf
    prep = PreparedFrame(df)
    assert not np.isfinite(prep.c[40])
    assert prep.atr(59) is not None and prep.atr(59) > 0
    assert prep.velocity(59, 1) is not None


def test_prepared_frame_missing_or_string_columns_absent():
    assert PreparedFrame(pd.DataFrame({"close": [1.0]})).n == 0
    df = _frame(10)
    df["close"] = ["x"] * 10
    assert PreparedFrame(df).n == 0
    assert PreparedFrame(_frame(60), swing_n=0).swing_n >= 1


def test_momentum_direction_and_index_refused():
    prep = PreparedFrame(_frame(60))
    for direction in (0, 2, -2, True):
        assert prep.momentum_at(59, direction)["net_atr"] is None
        assert prep.velocity(59, direction) is None
        assert not prep.body_dominated(59, direction)
    for j in (-1, 60, 10_000):
        assert prep.momentum_at(j, 1)["window"] == 0
        assert not prep.body_dominated(j, 1)


def test_visibility_no_wrap_no_unknown_tf_no_unsorted():
    f = _frame(10, freq="1h")
    t = _frame(40, freq="15min")
    assert last_visible_bar(f, -1, t, formation_tf="H1", trigger_tf="M15") == -1
    assert last_visible_bar(f, 99, t, formation_tf="H1", trigger_tf="M15") == -1
    assert last_visible_bar(f, 5, t, formation_tf="XX", trigger_tf="M15") == -1
    assert first_bar_after(f, -1, t, formation_tf="H1", trigger_tf="M15") == len(t)
    shuffled = t.iloc[::-1]
    assert last_visible_bar(f, 5, shuffled, formation_tf="H1", trigger_tf="M15") == -1


def test_pullback_geometry_degenerate_absent():
    prep = PreparedFrame(_frame(60))
    seq = {"impulse": {"direction": 1, "extreme_price": 2100.0,
                       "leg": 50.0, "origin_price": 2000.0},
           "pullback": {"extreme_price": 2050.0}}
    out = pullback_geometry(prep, seq, {"close": float("nan")}, at_bar=59)
    assert out["targets"] == [] and out["entry"] == 0.0
    out = pullback_geometry(prep, "junk", {"close": 2080.0}, at_bar=59)
    assert out["targets"] == []


# -- trend following ------------------------------------------------

def test_tf_ema_corrupt_bar_absent():
    x = 2000.0 + np.arange(60, dtype=float)
    x[30] = np.nan
    out = tf.ema(x, 10)
    assert np.isfinite(out[-1])
    x[30] = np.inf
    assert np.isfinite(tf.ema(x, 10)[-1])
    assert np.isnan(tf.ema(x, -1)).all()
    assert np.isnan(tf.ema(x, 0)).all()


def test_tf_gate_and_simulate_refuse_degenerate():
    df = _frame(300)
    ctx = tf.TrendContext({"M15": df, "H1": df, "H4": df,
                           "D1": df}, "M15")
    assert ctx.gate_dir(-1, "score4") == 0
    assert ctx.gate_dir(10, "nope") == 0
    base = {"kind": "trend_pullback_zone", "index": 100,
            "direction": 1, "entry": 2100.0, "stop": 2090.0,
            "target": 2120.0}
    assert tf.simulate_exit(
        ctx, tf.Trigger(**{**base, "direction": 0}),
        "trail") is None
    assert tf.simulate_exit(
        ctx, tf.Trigger(**base), "nope") is None
    assert tf.simulate_exit(
        ctx, tf.Trigger(**{**base, "entry": float("nan")}),
        "trail") is None
    assert tf.simulate_exit(
        ctx, tf.Trigger(**{**base, "index": -5}), "trail") is None
    assert tf.simulate_exit(
        ctx, tf.Trigger(**base), "trail", spread=-5.0) is None


def test_tf_earner_nan_conviction_refused():
    earner = tf.TrendBreakoutHoldPlaybook()
    ok, _ = earner._check_evidence(
        {"trend_score": float("nan")}, 1)
    assert not ok
    ok, _ = earner._check_evidence("junk", 1)
    assert not ok


def test_tf_asof_unknown_tf_and_unsorted_htf():
    entry = _frame(5)
    htf = _frame(5, freq="1h")
    vals = np.arange(5, dtype=float)
    assert (tf._asof(htf, vals, "XX", entry, "M15") == 0).all()
    shuffled = htf.iloc[::-1]
    out = tf._asof(shuffled, vals[::-1], "H1", entry, "M15")
    assert np.isfinite(out).all()


# -- MACD engine ------------------------------------------------------

def test_macd_params_degenerate_fall_back():
    p = mm.MacdParams(fast_length=-1, efficiency_length=0,
                      adx_di_length=0, trend_slope_lookback=-3,
                      quality_mode="nope",
                      enable_reversal="false",
                      fixed_stop_pips=-10,
                      atr_tp_r=(1.0,),
                      min_abs_strength=float("nan"))
    assert p.fast_length == 12 and p.efficiency_length == 20
    assert p.adx_di_length == 14
    assert p.trend_slope_lookback == 3
    assert p.quality_mode == "Strict"
    assert p.enable_reversal is False
    assert p.fixed_stop_pips == 1000
    assert len(p.atr_tp_r) == 3
    assert p.min_abs_strength == 1.0
    # valid params untouched
    assert mm.MacdParams(fast_length=8).fast_length == 8


def test_macd_grade_and_scores_finite_only():
    assert mm.grade_of(float("inf")) == "C"
    assert mm.grade_of(float("nan")) == "C"
    assert mm.regime_state_of(float("inf")) == "CHOP"
    assert mm._sma(np.ones(3), 0).shape == (3,)
    assert np.isnan(mm._sma(np.ones(3), -1)).all()
    assert np.isnan(mm._wma(np.ones(10), 0)).all()


def test_macd_run_machine_empty_and_degenerate_gates():
    e = np.zeros(0)
    out = mm.run_machine(e, e, e, e)
    assert out["dashboard"]["momentum"] == "NEUTRAL"
    df = _frame(300)
    o, h, l, c = (df[k].to_numpy(float)
                  for k in ("open", "high", "low", "close"))
    out = mm.run_machine(o, h, l, c,
                         bias=np.full(300, np.nan),
                         retest_long=np.ones(3, dtype=bool))
    assert out["stats"]["closed"] >= 0
    c2 = c.copy()
    c2[150] = np.inf
    out = mm.run_machine(o, h, l, c2)
    assert all(math.isfinite(s["entry"])
               for s in out["signals"])


def test_macd_retest_and_bias_degenerate():
    df = _frame(300)
    c = df["close"].to_numpy(float)
    atr = np.full(300, np.inf)
    lo, sh = mm.retest_series(df["open"].to_numpy(float),
                              df["high"].to_numpy(float),
                              df["low"].to_numpy(float), c, atr)
    assert not lo.any() and not sh.any()
    lo, sh = mm.retest_series(c, c, c, c, np.ones(300), window=-5)
    assert not lo.any()
    assert (mm.bias_series(df, df, df, entry_minutes=-15)
            == 0).all()


def test_macd_check_live_signal_total():
    earner = mm.MacdMomentumPlaybook()
    ctx = SimpleNamespace(instrument="XAUUSDm")
    for cand in ({"direction": 2, "entry": 2100.0, "stop": 2090.0,
                  "targets": [2110.0], "score": 90.0, "grade": "A",
                  "setup_type": "reversal"},
                 {"direction": 1, "entry": float("nan"),
                  "stop": 2090.0, "targets": [2110.0],
                  "score": 90.0, "grade": "A",
                  "setup_type": "reversal"},
                 {"direction": 1, "entry": "x", "stop": 2090.0,
                  "targets": [2110.0], "score": 90.0, "grade": "A",
                  "setup_type": "reversal"}):
        ok, _ = earner.check_live_signal(None, ctx, cand)
        assert not ok
    assert "no direction" in mm.dashboard_line({"bias": 5})


# -- trendline retest -------------------------------------------------

def test_soft_gate_unmeasured_bias_blocks():
    for bias in (float("nan"), 5, True, 0, "1"):
        blocked, _ = tl.soft_regime_gate(
            SimpleNamespace(daily_bias=bias))
        assert blocked
    blocked, _ = tl.soft_regime_gate(
        SimpleNamespace(daily_bias=1))
    assert not blocked


def test_trendline_import_and_check_total():
    earner = tl.TrendlineRetestPlaybook()
    earner.import_state({"processed": float("inf"),
                        "pending": [{"junk": 1}, "x"]})
    assert earner._processed == -1 and earner._pending == []
    earner.import_state("junk")
    assert earner._processed == -1
    state = SimpleNamespace(daily_bias=1)
    ctx = SimpleNamespace(states=[state] * 5,
                          instrument="XAUUSDm")
    sig = SimpleNamespace(index=-1, direction=1, atr=2.0,
                          entry=2100.0, stop=2090.0)
    ok, _ = earner.check_live_signal(sig, ctx)
    assert not ok
    sig = SimpleNamespace(index=2, direction=0, atr=2.0,
                          entry=2100.0, stop=2090.0)
    ok, _ = earner.check_live_signal(sig, ctx)
    assert not ok
    assert earner.live_signal(None, 5, _frame(10)) == []


def test_trendline_verdict_short_states_absent():
    out = tl.trendline_verdict(_frame(10), [])
    assert out["n_lines"] == 0 and out["active_lines"] == []


def test_builder_future_anchor_refused():
    df = _frame(100)
    builder = _Builder(df, FeatureConfig())
    future = SimpleNamespace(kind="low", index=90,
                             confirmed_at=12, price=1900.0)
    past = SimpleNamespace(kind="low", index=10,
                           confirmed_at=12, price=1905.0)
    state = SimpleNamespace(
        index=50, atr=2.0, close=2050.0,
        recent_swing_highs=(), recent_swing_lows=(future, past),
        daily_bias=1)
    out = builder.update(50, state)
    for line in out.active:
        assert line.anchor2_index <= 50
    assert builder.update(-1, state).active == ()
    assert builder.update(10_000, state).active == ()


# -- trend momentum playbook ------------------------------------------

def test_trend_momentum_import_total():
    earner = TrendImpulsePullbackPlaybook()
    earner.import_state({"processed": float("inf")})
    assert earner._processed == -1
    earner.import_state("junk")
    assert earner._processed == -1
    earner.import_state({"processed": -99})
    assert earner._processed == -1
