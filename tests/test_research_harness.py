"""Research harness (Nexus port): splitting, leakage, friction,
walk-forward/OOS, triple-barrier, causal SMC features.

Synthetic fixtures only — real-data proof lives in
scripts/research_harness_proof.py (MT5 export), recorded in the lane
record.  The causality test is the load-bearing one: truncation
invariance on a random-walk frame, plus a deliberately leaking
feature function the checker must catch.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from goldenswing.research.harness import (
    GS_EXPORT_MEDIAN_SPREAD_USD,
    XAUUSD_POINT_USD,
    ExecutionAssumptions,
    OOSGate,
    TradeSample,
    TripleBarrierConfig,
    TripleBarrierLabeler,
    WalkForwardEngine,
    ZeroFrictionError,
    assert_causal,
    assert_no_future_decisions,
    assert_no_outcome_leakage,
    compute_backtest,
    fit_forward_stats,
    load_mt5_export,
    smc_features,
    split_temporal,
    validate_no_oos_contamination,
    walk_forward_folds,
)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
ASSUMPTIONS = ExecutionAssumptions(spread_usd=0.24)


def _samples(n, r=1.0, hold_hours=2, step_days=1, risk=10.0):
    return [TradeSample(
        sample_id=f"s{i}", playbook="test", direction=1,
        decision_ts=T0 + timedelta(days=i * step_days),
        outcome_ts=T0 + timedelta(days=i * step_days, hours=hold_hours),
        r_gross=r, risk_usd=risk) for i in range(n)]


def _bars(n=600, seed=7):
    rng = np.random.default_rng(seed)
    close = 4000 + np.cumsum(rng.normal(0, 3, n))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + rng.uniform(0.5, 4, n)
    low = np.minimum(open_, close) - rng.uniform(0.5, 4, n)
    idx = pd.date_range("2026-01-01", periods=n, freq="15min", tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close, "spread_usd": 0.24}, index=idx)


# ------------------------------------------------------------- friction
def test_xauusd_point_is_three_decimal(tmp_path):
    # XAUUSDm is quoted to 3 decimals: 1 MT5 point = $0.001/oz, so
    # the export's 240-point median spread is $0.24/oz, not $2.40
    # (tick ask-bid median in the same export: $0.20).  A 0.01 point
    # charges 10x the real friction.
    assert XAUUSD_POINT_USD == 0.001
    assert GS_EXPORT_MEDIAN_SPREAD_USD == pytest.approx(240 * 0.001)
    assert ExecutionAssumptions.gs_export().spread_usd == \
        pytest.approx(0.24)
    # Real export shape: the tag is the gold symbol (a "test"
    # tag reads as foreign symbol TEST and is refused, data8c).
    (tmp_path / "mt5-M15-XAUUSDm.csv").write_text(
        "time,open,high,low,close,volume,real_volume,spread\n"
        "2026-01-01 00:00:00+00:00,4221.906,4224.274,4219.087,"
        "4223.014,3259,0,240\n")
    bars = load_mt5_export(tmp_path, "M15")
    assert bars["spread_usd"].iloc[0] == pytest.approx(0.24)


def test_friction_charged_in_units_of_trade_risk():
    s = _samples(1, r=2.0, risk=12.0)[0]
    assert s.r_net(ASSUMPTIONS) == pytest.approx(2.0 - 0.24 / 12.0)
    # Per-trade measured spread wins over the bundle.
    s2 = TradeSample("x", "t", 1, T0, T0 + timedelta(hours=1), 2.0, 12.0,
                     spread_usd=0.12)
    assert s2.r_net(ASSUMPTIONS) == pytest.approx(2.0 - 0.12 / 12.0)


def test_zero_friction_refused_everywhere():
    samples = _samples(30)
    with pytest.raises(ZeroFrictionError):
        WalkForwardEngine(ExecutionAssumptions()).validate(samples, "test")
    with pytest.raises(ZeroFrictionError):
        OOSGate(ExecutionAssumptions()).evaluate(samples, "test")
    # Explicit opt-out is the only way through.
    WalkForwardEngine(ExecutionAssumptions()).validate(
        samples, "test", allow_zero_friction=True)


def test_sample_without_risk_refused():
    with pytest.raises(ValueError):
        TradeSample("x", "t", 1, T0, T0, 1.0, 0.0)


# ------------------------------------------------------------ splitting
def test_split_temporal_purges_outcome_crossing_boundary():
    samples = _samples(20)
    # Make the last train sample's outcome cross into validation.
    split0 = split_temporal(samples, purge_seconds=0, embargo_seconds=0)
    boundary = split0.val_start
    bad = next(s for s in samples if s.decision_ts == boundary)
    samples[samples.index(bad)] = TradeSample(
        bad.sample_id, "test", 1, bad.decision_ts,
        boundary + timedelta(days=3), 1.0, 10.0)
    split = split_temporal(samples)
    assert split.purged >= 1
    assert_no_outcome_leakage(split.train, split.val_start)
    assert_no_future_decisions(split.train, split.val_start)


def test_negative_purge_embargo_raise():
    with pytest.raises(ValueError):
        split_temporal(_samples(20), purge_seconds=-1)
    with pytest.raises(ValueError):
        walk_forward_folds(_samples(30), embargo_seconds=-5)


def test_walk_forward_folds_expanding_and_ordered():
    folds = walk_forward_folds(_samples(50), n_splits=3)
    assert len(folds) == 3
    train_ns = [len(f.train) for f in folds]
    assert train_ns == sorted(train_ns) and train_ns[0] > 0
    for f in folds:
        assert f.train[-1].decision_ts < f.validation[0].decision_ts
        assert f.validation[-1].decision_ts < f.oos[0].decision_ts
        assert_no_outcome_leakage(f.train, f.val_start)


def test_embargo_drops_boundary_samples():
    # Hourly samples, 2h embargo: boundary neighbours must drop.
    samples = _samples(60, step_days=0)
    samples = [TradeSample(s.sample_id, "t", 1,
                           T0 + timedelta(hours=i),
                           T0 + timedelta(hours=i, minutes=30), 1.0, 10.0)
               for i, s in enumerate(samples)]
    folds = walk_forward_folds(samples, n_splits=3, purge_seconds=0,
                               embargo_seconds=2 * 3600)
    assert all(f.embargoed > 0 for f in folds)


# ------------------------------------------------------ walk-forward/OOS
def test_walk_forward_pass_and_fail_shapes():
    good = _samples(50, r=1.0)          # net +0.976R every trade
    res = WalkForwardEngine(ASSUMPTIONS).validate(good, "test")
    assert res.passed and all(f.status == "PASS" for f in res.folds)
    bad = _samples(50, r=-0.5)
    res = WalkForwardEngine(ASSUMPTIONS).validate(bad, "test")
    assert not res.passed


def test_walk_forward_insufficient_population_is_explicit():
    res = WalkForwardEngine(ASSUMPTIONS).validate(_samples(5), "test")
    assert not res.passed and "TOO_SMALL" in res.insufficient_reason
    assert res.folds == []


def test_oos_gate_economic_floor():
    # Gross +0.04R, risk 10, spread 0.24 -> net +0.016R: below the
    # 0.02R economic floor even though positive.
    res = OOSGate(ASSUMPTIONS).evaluate(_samples(50, r=0.04), "test")
    assert not res.passed
    assert any("economic floor" in r for r in res.reasons)
    res = OOSGate(ASSUMPTIONS).evaluate(_samples(50, r=1.0), "test")
    assert res.passed, res.summary()


def test_metrics_net_of_friction():
    m = compute_backtest(_samples(10, r=1.0), ASSUMPTIONS)
    assert m.expectancy_r == pytest.approx(1.0 - 0.024)
    assert m.friction_r == pytest.approx(0.24)
    assert m.win_rate == 1.0


# -------------------------------------------------------------- leakage
def test_forward_stats_fit_on_train_only():
    stats = fit_forward_stats([1.0, 2.0, 3.0])
    assert stats.mean == 2.0
    assert stats.apply(2.0) == 0.0


def test_oos_contamination_sentinel():
    validate_no_oos_contamination(False)
    with pytest.raises(ValueError):
        validate_no_oos_contamination(True)


def test_assert_causal_catches_leaking_feature():
    bars = _bars(200)

    def leaking(df):
        # Centered mean reads the future — must be caught.
        return pd.DataFrame(
            {"x": df["close"].rolling(5, center=True).mean()},
            index=df.index)

    with pytest.raises(AssertionError, match="causality leak"):
        assert_causal(leaking, bars, [50, 100])


def test_smc_features_are_causal():
    bars = _bars(800)
    checked = assert_causal(smc_features, bars, [60, 200, 500, 799])
    assert checked == [60, 200, 500, 799]
    feats = smc_features(bars)
    assert len(feats) == len(bars)
    assert feats["sweep_low"].isin([0.0, 1.0, np.nan]).all()


# -------------------------------------------------------- triple barrier
def test_triple_barrier_labels_and_masks():
    bars = _bars(800)
    labeler = TripleBarrierLabeler(TripleBarrierConfig(
        take_profit_atr_mult=1.0, stop_loss_atr_mult=1.0,
        friction_usd=0.10))
    labeled = labeler.label_bars(bars)
    metrics = labeler.compute_metrics(labeled)
    assert metrics.evaluated_samples > 100
    assert metrics.buy_count + metrics.sell_count \
        + metrics.no_trade_count == metrics.evaluated_samples
    assert set(labeled["label"]) <= {"BUY", "SELL", "NO_TRADE"}
    # Embargo: evaluated samples are never adjacent after a
    # directional label (advance = holding + embargo >= 4 bars).
    ev_idx = np.flatnonzero(labeled["is_eval_sample"].to_numpy())
    directional = labeled["label"].to_numpy()[ev_idx] != "NO_TRADE"
    gaps = np.diff(ev_idx)
    assert (gaps[directional[:-1]] >= 4).all()


def test_triple_barrier_friction_feasibility():
    # Friction larger than any TP distance: nothing is evaluated.
    bars = _bars(200)
    labeler = TripleBarrierLabeler(TripleBarrierConfig(
        friction_usd=10_000.0))
    labeled = labeler.label_bars(bars)
    assert not labeled["is_eval_sample"].any()
    assert (labeled["exit_reason"] == "FEASIBILITY_SKIPPED").any()


def test_triple_barrier_dual_hit_neutralized():
    # One huge bar after a quiet stretch hits both barriers.
    n = 60
    close = np.full(n, 4000.0)
    bars = pd.DataFrame({
        "open": close, "close": close,
        "high": close + 1.0, "low": close - 1.0,
        "atr": np.full(n, 2.0), "spread_usd": 0.10},
        index=pd.date_range("2026-01-01", periods=n, freq="15min",
                            tz="UTC"))
    bars.iloc[30, bars.columns.get_loc("high")] = 4100.0
    bars.iloc[30, bars.columns.get_loc("low")] = 3900.0
    labeled = TripleBarrierLabeler(TripleBarrierConfig(
        friction_usd=0.10, no_trade_stride_bars=1)).label_bars(bars)
    assert (labeled["exit_reason"] == "DUAL_HIT_NEUTRALIZED").any()
    dual = labeled[labeled["exit_reason"] == "DUAL_HIT_NEUTRALIZED"]
    assert (dual["label"] == "NO_TRADE").all()
