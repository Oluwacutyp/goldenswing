"""BT4 slice B audit: degenerate/lookahead/holdout fail-closed.

Each test pins a leak or fabricated-pass shape found in the
splitting/walkforward/leakage/triple-barrier/metrics/samples/
smc-features harness and forecast walk-forward.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.walkforward import make_folds, run_walk_forward
from goldenswing.research.harness.leakage import assert_no_outcome_leakage
from goldenswing.research.harness.metrics import BacktestMetrics
from goldenswing.research.harness.samples import (
    ExecutionAssumptions,
    TradeSample,
    finite_number,
)
from goldenswing.research.harness.smc_features import smc_features
from goldenswing.research.harness.splitting import (
    split_temporal,
    walk_forward_folds,
)
from goldenswing.research.harness.triple_barrier import TripleBarrierLabeler
from goldenswing.research.harness.walkforward import OOSGate, WalkForwardEngine

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
A = ExecutionAssumptions(spread_usd=0.24)


def _s(i, r=1.0, hold_h=2, sid=None, spread=None, dt=None):
    d = dt or T0 + timedelta(days=i)
    return TradeSample(sid or f"s{i}", "t", 1, d,
                       d + timedelta(hours=hold_h), r, 10.0,
                       spread_usd=spread)


def _bars(n=40, index=None):
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.0] * n},
        index=index)


# ---------------------------------------------------------- empty = pass
def test_oos_gate_empty_validation_never_passes():
    # Train/val outcomes cross boundaries (purged/embargoed away);
    # only OOS winners remain.  That is no validation evidence.
    samples = [_s(i, hold_h=24 * 30 if i < 40 else 2) for i in range(50)]
    res = OOSGate(A).evaluate(samples, "t")
    assert res.validation.n == 0
    assert not res.passed and res.reasons


def test_oos_gate_tiny_population_never_passes():
    res = OOSGate(A).evaluate([_s(0), _s(1)], "t",
                              purge_seconds=0, embargo_seconds=0)
    assert not res.passed


def test_oos_gate_zero_val_frac_never_passes():
    res = OOSGate(A).evaluate([_s(i) for i in range(50)], "t",
                              val_frac=0.0)
    assert res.validation.n == 0
    assert not res.passed


def test_walkforward_fold_with_empty_train_never_passes():
    samples = [_s(i, hold_h=24 * 30 if i < 10 else 2) for i in range(50)]
    res = WalkForwardEngine(A).validate(samples, "t")
    assert res.folds[0].train_n == 0
    assert res.folds[0].status == "FAIL"
    assert not res.passed


def test_split_temporal_tiny_n_keeps_train():
    sp = split_temporal([_s(0), _s(1)], purge_seconds=0,
                        embargo_seconds=0)
    assert len(sp.train) >= 1
    assert len(sp.train) + len(sp.validation) + len(sp.oos) == 2


# ------------------------------------------------------- boundary sharing
def test_same_timestamp_not_shared_across_split_boundary():
    # Groups of 5 decided on the same bar; explicit zero purge/
    # embargo must still not put the same decision bar on both
    # sides of a temporal boundary.
    samples = [_s(i, dt=T0 + timedelta(days=i // 5), hold_h=0)
               for i in range(50)]
    sp = split_temporal(samples, purge_seconds=0, embargo_seconds=0)
    train_ts = {s.decision_ts for s in sp.train}
    val_ts = {s.decision_ts for s in sp.validation}
    oos_ts = {s.decision_ts for s in sp.oos}
    assert not (train_ts & val_ts)
    assert not (val_ts & oos_ts)
    assert not (train_ts & oos_ts)


def test_same_timestamp_not_shared_across_fold_boundary():
    samples = [_s(i, dt=T0 + timedelta(days=i // 5), hold_h=0)
               for i in range(60)]
    for fold in walk_forward_folds(samples, n_splits=3,
                                   purge_seconds=0, embargo_seconds=0):
        assert not ({s.decision_ts for s in fold.train}
                    & {s.decision_ts for s in fold.validation})
        assert not ({s.decision_ts for s in fold.validation}
                    & {s.decision_ts for s in fold.oos})


# ------------------------------------------------------------ sample pool
def test_duplicate_sample_id_refused():
    samples = [_s(i, sid="dup") for i in range(20)]
    with pytest.raises(ValueError):
        split_temporal(samples, purge_seconds=0, embargo_seconds=0)


def test_mixed_tz_awareness_refused_cleanly():
    samples = [_s(i) for i in range(10)] + [
        TradeSample("x", "t", 1, datetime(2026, 2, 1),
                    datetime(2026, 2, 1, 2), 1.0, 10.0)]
    with pytest.raises(ValueError):
        split_temporal(samples)


def test_per_trade_zero_spread_does_not_bypass_friction_gate():
    samples = [_s(i, spread=0.0) for i in range(50)]
    with pytest.raises(ValueError):
        OOSGate(A).evaluate(samples, "t")
    with pytest.raises(ValueError):
        WalkForwardEngine(A).validate(samples, "t")


def test_finite_number_huge_fraction_is_none_not_crash():
    assert finite_number(Fraction(10 ** 400)) is None


# ---------------------------------------------------------------- leakage
def test_outcome_leakage_assert_catches_future_decided_train():
    with pytest.raises(ValueError):
        assert_no_outcome_leakage([_s(10)], T0)


# ---------------------------------------------------------------- metrics
def test_forged_metrics_inconsistent_refused():
    with pytest.raises(ValueError):
        BacktestMetrics(n=10, wins=10, win_rate=0.0, total_r=-5.0,
                        expectancy_r=99.0, profit_factor=0.1,
                        max_drawdown_r=0.0, gross_total_r=100.0,
                        friction_r=0.0)


def test_forged_metrics_pf_with_no_wins_refused():
    with pytest.raises(ValueError):
        BacktestMetrics(n=2, wins=0, win_rate=0.0, total_r=-2.0,
                        expectancy_r=-1.0, profit_factor=5.0,
                        max_drawdown_r=2.0, gross_total_r=-2.0,
                        friction_r=0.0)


# ------------------------------------------------------- forecast folds
def test_make_folds_nan_label_known_refused():
    with pytest.raises(ValueError):
        make_folds(100, np.full(100, np.nan), horizon=5,
                   initial_train=50, step=25)


def test_make_folds_nonbinary_label_known_refused():
    with pytest.raises(ValueError):
        make_folds(100, np.full(100, 2), horizon=5,
                   initial_train=50, step=25)
    with pytest.raises(ValueError):
        make_folds(100, np.array(["yes"] * 100), horizon=5,
                   initial_train=50, step=25)


def _xy(n=120, x_index=None, y_index=None):
    rng = np.random.default_rng(0)
    x = pd.DataFrame({"a": rng.normal(size=n), "b": rng.normal(size=n)},
                     index=x_index)
    y = pd.DataFrame(
        {"y_up": (rng.random(n) > 0.5).astype(float),
         "y_dn": (rng.random(n) > 0.5).astype(float)}, index=y_index)
    return x, y


def test_run_walk_forward_index_mismatch_refused():
    idx = pd.date_range("2026-01-01", periods=120, freq="h", tz="UTC")
    x, y = _xy(x_index=idx[::-1])          # unsorted time + labels Range
    with pytest.raises(ValueError):
        run_walk_forward(x, y, horizon=5, initial_train=60, step=60)


def test_run_walk_forward_bool_and_complex_features_refused():
    x, y = _xy()
    x["a"] = [True, False] * 60
    with pytest.raises(ValueError):
        run_walk_forward(x, y, horizon=5, initial_train=60, step=60)
    x, y = _xy()
    x["a"] = x["a"].astype(complex) + 1j
    with pytest.raises(ValueError):
        run_walk_forward(x, y, horizon=5, initial_train=60, step=60)


def test_run_walk_forward_duplicate_columns_and_bad_seed_refused():
    x, y = _xy()
    y2 = pd.concat([y, y[["y_up"]]], axis=1)
    with pytest.raises(ValueError):
        run_walk_forward(x, y2, horizon=5, initial_train=60, step=60)
    with pytest.raises(ValueError):
        run_walk_forward(x, y, horizon=5, initial_train=60, step=60,
                         seed=True)


# ------------------------------------------------------------- bar frames
def test_smc_unsorted_or_duplicate_time_index_refused():
    idx = pd.date_range("2026-01-01", periods=40, freq="15min",
                        tz="UTC")
    with pytest.raises(ValueError):
        smc_features(_bars(index=idx[::-1]))
    dup = idx.to_list()
    dup[5] = dup[4]
    with pytest.raises(ValueError):
        smc_features(_bars(index=pd.DatetimeIndex(dup)))


def test_triple_barrier_unsorted_time_index_refused():
    idx = pd.date_range("2026-01-01", periods=40, freq="15min",
                        tz="UTC")
    with pytest.raises(ValueError):
        TripleBarrierLabeler().label_bars(_bars(index=idx[::-1]))


def test_close_outside_bar_range_refused():
    bars = _bars()
    bars.loc[10, "close"] = 1000.0
    with pytest.raises(ValueError):
        smc_features(bars)
    with pytest.raises(ValueError):
        TripleBarrierLabeler().label_bars(bars)


def test_complex_bars_refused():
    bars = _bars().astype(complex)
    bars["high"] = 101.0 + 5j
    with pytest.raises(ValueError):
        smc_features(bars)
    with pytest.raises(ValueError):
        TripleBarrierLabeler().label_bars(bars)


def test_smc_features_never_inf():
    n = 12000
    close = np.full(n, 100.0)
    high = close.copy()
    high[10] = 10000.0        # confirmed swing, then exact-flat decay
    bars = pd.DataFrame({"open": close, "high": high,
                         "low": close.copy(), "close": close})
    feats = smc_features(bars)
    assert not np.isinf(feats.to_numpy(dtype=float)).any()


def test_triple_barrier_metrics_forged_eval_purged_pathology():
    lab = pd.DataFrame({
        "label": ["BUY", "SELL"], "is_eval_sample": [True, True],
        "is_purged": [True, True],
        "exit_reason": ["NOT_EVALUATED", "NOT_EVALUATED"],
        "holding_bars": [0, 0], "realized_r": [5.0, -1.0]})
    m = TripleBarrierLabeler().compute_metrics(lab)
    assert m.pathology_detected
