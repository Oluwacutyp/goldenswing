"""MACD Momentum Entry Engine port tests (owner-shared 2026-12-12).

Pins the Pine semantics that matter: SMA-seeded EMA/RMA warmup,
grade/regime boundaries, thirds-ladder R arithmetic, same-bar
Stop First, cooldown + one-active-trade slot, the owner's
H1+M15 EMA200 bias gate and M1 retest definition, candidate
shape, and replay determinism.  Measured expectancy lives in
~/workspace/gs-macd-engine-verify/LANE_RECORD.md — these tests
pin machinery, not profitability.
"""
from __future__ import annotations

from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.macd_momentum import (
    DEFAULT_PARAMS,
    MacdMomentumPlaybook,
    MacdParams,
    _ema,
    _rma,
    bias_series,
    dashboard_line,
    grade_of,
    regime_state_of,
    retest_series,
    run_machine,
)


def _frame(n=4000, seed=7, drift=0.02, vol=0.8, start="2026-09-01"):
    rng = np.random.default_rng(seed)
    steps = rng.normal(drift, vol, n)
    close = 3700.0 + np.cumsum(steps)
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + rng.uniform(0, 0.5, n)
    low = np.minimum(open_, close) - rng.uniform(0, 0.5, n)
    idx = pd.date_range(start, periods=n, freq="1min", tz="UTC")
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close},
        index=idx)


def _arrays(df):
    return tuple(df[k].to_numpy(dtype=float)
                 for k in ("open", "high", "low", "close"))


# ---------------------------------------------------------- MA seeding

def test_ema_seeds_with_sma_and_is_nan_before():
    x = np.arange(1.0, 31.0)
    ema = _ema(x, 10)
    assert np.isnan(ema[:9]).all()
    assert ema[9] == pytest.approx(np.mean(x[:10]))
    alpha = 2.0 / 11.0
    assert ema[10] == pytest.approx(alpha * x[10]
                                    + (1 - alpha) * ema[9])


def test_rma_is_wilder_seeding():
    x = np.full(30, 2.0)
    rma = _rma(x, 14)
    assert np.isnan(rma[:13]).all()
    assert rma[13] == pytest.approx(2.0)
    assert rma[-1] == pytest.approx(2.0)


def test_grade_and_regime_boundaries():
    assert grade_of(85.0) == "A+"
    assert grade_of(84.99) == "A"
    assert grade_of(70.0) == "A"
    assert grade_of(55.0) == "B"
    assert grade_of(54.99) == "C"
    assert regime_state_of(65.0) == "TRENDING"
    assert regime_state_of(50.0) == "DEVELOPING"
    assert regime_state_of(49.99) == "CHOP"


# ------------------------------------------------------- trade model

def _run(df, **kw):
    o, h, l, c = _arrays(df)
    return run_machine(o, h, l, c, DEFAULT_PARAMS, **kw)


def test_thirds_ladder_r_arithmetic():
    res = _run(_frame(20000, seed=11))
    assert res["trades"], "synthetic trend must produce trades"
    for tr in res["trades"]:
        if tr["exit_reason"] == "TP3":
            # (0.5+1.0+1.5)/3 - 0.24/10
            assert tr["r_net"] == pytest.approx(0.976, abs=1e-3)
        elif tr["exit_reason"] == "SL":
            assert tr["r_net"] == pytest.approx(-1.024, abs=1e-3)
        elif tr["exit_reason"] == "CLOSED_TP1":
            # 0.5/3 - 2/3 - 0.024
            assert tr["r_net"] == pytest.approx(-0.524, abs=1e-3)
        elif tr["exit_reason"] == "CLOSED_TP2":
            # (0.5+1.0)/3 - 1/3 - 0.024
            assert tr["r_net"] == pytest.approx(0.143, abs=1e-3)
        # Fixed ladder geometry, always.
        d = tr["direction"]
        assert (tr["entry"] - tr["stop"]) * d == pytest.approx(10.0)
        dists = [(tp - tr["entry"]) * d for tp in tr["targets"]]
        assert dists == pytest.approx([5.0, 10.0, 15.0])


def test_one_active_trade_and_cooldown():
    res = _run(_frame(20000, seed=3))
    sig_idx = [s["signal_idx"] for s in res["signals"]]
    assert all(b - a >= DEFAULT_PARAMS.cooldown_bars
               for a, b in pairwise(sig_idx))
    for tr in res["trades"]:
        later = [s for s in sig_idx if s > tr["signal_idx"]]
        if later:
            # No new signal while the trade was open, nor on its
            # closing bar (tradeSlotAvailable).
            assert later[0] > tr["exit_idx"]


def test_same_bar_stop_first_books_no_targets():
    # Force a signal, then a bar spanning both stop and TP3:
    # Stop First must close at SL with zero targets reached.
    df = _frame(20000, seed=11)
    res = _run(df)
    first = res["signals"][0]
    t = first["signal_idx"]
    o, h, l, c = _arrays(df)
    h2, l2 = h.copy(), l.copy()
    h2[t + 1] = first["entry"] + 100.0
    l2[t + 1] = first["entry"] - 100.0
    res2 = run_machine(o, h2, l2, c, DEFAULT_PARAMS)
    trade = [x for x in res2["trades"] if x["signal_idx"] == t]
    assert trade and trade[0]["exit_reason"] == "SL"
    assert trade[0]["reached"] == [False, False, False]


def test_determinism():
    df = _frame(8000, seed=5)
    a = _run(df)
    b = _run(df)
    assert [(t["signal_idx"], t["r_net"]) for t in a["trades"]] == \
        [(t["signal_idx"], t["r_net"]) for t in b["trades"]]


# ------------------------------------------------- owner method gates

def test_bias_requires_both_h1_and_m15_above_ema200():
    n = 300
    idx1 = pd.date_range("2026-09-01", periods=n * 60, freq="1min",
                         tz="UTC")
    entry = pd.DataFrame({"close": np.full(n * 60, 3700.0)},
                         index=idx1)
    rising = 3600.0 + np.arange(n) * 1.0
    h1 = pd.DataFrame(
        {"close": rising},
        index=pd.date_range("2026-09-01", periods=n, freq="60min",
                            tz="UTC"))
    m15_up = pd.DataFrame(
        {"close": 3600.0 + np.arange(n * 4) * 0.25},
        index=pd.date_range("2026-09-01", periods=n * 4,
                            freq="15min", tz="UTC"))
    m15_dn = pd.DataFrame(
        {"close": 3900.0 - np.arange(n * 4) * 0.25},
        index=m15_up.index)
    assert (bias_series(entry, h1, m15_up)[-60:] == 1).all()
    # Disagreement = no direction.
    assert (bias_series(entry, h1, m15_dn)[-60:] == 0).all()


def test_bias_gate_blocks_opposite_signals():
    df = _frame(20000, seed=11)
    n = len(df)
    long_only = np.ones(n, dtype=int)
    res = _run(df, bias=long_only)
    assert all(s["direction"] == 1 for s in res["signals"])
    none = np.zeros(n, dtype=int)
    assert _run(df, bias=none)["signals"] == []


def test_retest_definition():
    n = 400
    c = np.full(n, 100.0)
    ema_flat = 100.0
    o = c.copy()
    h = c + 0.1
    l = c - 0.1
    atr = np.full(n, 1.0)
    # Price rides above EMA200, dips to touch it at bar 300,
    # closes back above: long retest true shortly after, not
    # before the touch, and expires after the window.
    c[250:] = 101.0
    o, h, l = c.copy(), c + 0.1, c - 0.1
    l[300] = ema_flat  # touch (within 0.25 ATR tolerance band)
    rl, rs = retest_series(o, h, l, c, atr, window=30)
    assert not rl[299]
    assert rl[301] and rl[330]
    assert not rl[331]
    assert not rs[301]


# ------------------------------------------------------- playbook API

def test_candidates_shape_and_context():
    df = _frame(20000, seed=11)
    pb = MacdMomentumPlaybook(use_bias_gate=False, use_retest=False)
    ctx = EngineContext(df=df, states=[], years=0.0,
                        instrument="XAUUSDm")
    cands = pb.candidates(ctx)
    assert cands
    cand = cands[0]
    assert cand.playbook == "macd_momentum"
    assert cand.base_score == cand.context["score"]
    assert cand.context["grade"] in ("A+", "A", "B", "C")
    assert cand.context["macd_engine"]["setup"] == \
        cand.context["setup_type"]
    assert len(cand.outcome.signal.targets) == 3
    ok, reason = pb.check_live_signal(
        cand.outcome.signal, ctx, cand.context)
    assert ok, reason
    # Wrong instrument trips the tripwire.
    bad = EngineContext(df=df, states=[], years=0.0,
                        instrument="EURUSD")
    ok, _ = pb.check_live_signal(cand.outcome.signal, bad,
                                 cand.context)
    assert not ok


def test_dashboard_line_plain_words():
    pb = MacdMomentumPlaybook(use_bias_gate=False, use_retest=False)
    dash = pb.dashboard_state(_frame(4000, seed=7))
    line = dashboard_line(dash)
    assert line.startswith("MACD engine:")
    assert "regime" in line and "bias" in line


def test_atr_risk_model_geometry():
    p = MacdParams(risk_model="ATR Based")
    o, h, l, c = _arrays(_frame(20000, seed=11))
    res = run_machine(o, h, l, c, p)
    assert res["trades"]
    for tr in res["trades"]:
        assert tr["stop_dist"] == pytest.approx(
            1.5 * tr["atr"], rel=1e-6)
        assert tr["tp_r"] == pytest.approx([0.5, 1.0, 1.5])
