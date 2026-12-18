"""bt6b lane audit: walkforward/holdout/OOS/splitting/leakage.

Round-6 degenerate/lookahead hunt on top of bt5b: subset omission
in the ECE component, an uncontested head-to-head leader crowning
a winner, respelled duplicate samples, lying subclasses, boundary
equality in the outcome-leakage assertion, vacuous/misaligned
causality proofs, non-chronological triple-barrier indexes and
forged label frames, gate thresholds loosened below their stated
floors, degenerate forward stats, suite JSON omitting configs, a
losing in-sample threshold fit dressed as FIT, and forecast folds
whose first test blocks are silently skipped.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import validation as bt_validation
from goldenswing.backtest.validation import SuiteResult, ValResult
from goldenswing.forecast.validation import battery_summary, validate
from goldenswing.forecast.walkforward import make_folds
from goldenswing.research.harness.leakage import (
    ForwardStats,
    assert_causal,
    assert_no_outcome_leakage,
    fit_forward_stats,
)
from goldenswing.research.harness.samples import (
    ExecutionAssumptions,
    TradeSample,
)
from goldenswing.research.harness.splitting import (
    split_temporal,
    walk_forward_folds,
)
from goldenswing.research.harness.triple_barrier import (
    TripleBarrierConfig,
    TripleBarrierLabeler,
)
from goldenswing.research.harness.walkforward import (
    OOSGate,
    WalkForwardEngine,
)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
A = ExecutionAssumptions.gs_export()
BASE = datetime(2026, 1, 1)
TS = "%Y-%m-%d %H:%M:%S"


def _s(i, r=1.0, sid=None):
    return TradeSample(sid or f"s{i}", "t", 1,
                       T0 + timedelta(days=i),
                       T0 + timedelta(days=i, hours=1), r, 10.0)


def _journal(calibrated_holdout: int):
    """200 bars, 80% up: coverage/direction/point all pass on the
    60-bar holdout; only the first ``calibrated_holdout`` holdout
    rows state calibrated probabilities."""
    recs = []
    for i in range(200):
        up = i % 5 != 4
        probs = ({"state": "calibrated", "n": 500, "up": 0.8,
                  "dn": 0.1, "neutral": 0.1}
                 if 140 <= i < 140 + calibrated_holdout
                 else {"state": "uncalibrated", "reason": "test"})
        stamp = (BASE + timedelta(hours=i)).strftime(TS)
        ho = {"direction": "UP", "point_price": 4020.0,
              "interval": {"low": 3990.0, "high": 4050.0,
                           "coverage": 0.80},
              "probabilities": probs, "method": "band_conditional",
              "deadband_pct": 0.5, "disagreement": 0.1,
              "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0}
        recs.append({
            "type": "forecast", "generated_at": stamp,
            "bar_time": stamp, "close": 4000.0,
            "horizons": {"24": {"up": 80.0, "dn": 20.0}},
            "outlook": {"horizons": {"24": ho}}})
        recs.append({
            "type": "forecast_reconciliation", "bar_time": stamp,
            "horizons": {"24": {
                "y_up": 1 if up else 0, "y_dn": 0 if up else 1,
                "ret_pct": 1.0 if up else -1.0,
                "run_up": 40.0, "run_dn": 10.0}}})
    return recs


def test_ece_subset_omission_never_within_band():
    # Calibrated probabilities stated on only 20 of 60 holdout
    # rows (the easy subset): ECE passes there, but the other 40
    # rows stated nothing calibrated — a selectively-omitted
    # component is unmeasured, exactly like point/coverage/
    # direction already are.  A measured ECE FAIL on a subset
    # still fails (fail-closed both ways is covered by _record).
    cell = validate(_journal(20))["cells"]["24|f1-empirical"]
    v = cell["verdict"]
    assert cell["segments"]["holdout"]["probabilities"]["n"] == 20
    assert v["state"] == "insufficient_data"
    assert "ece" in v["unmeasured"]


def test_battery_uncontested_leader_crowns_nobody():
    def cell(method):
        # The cell's stated method must match its key (the
        # producer stamps it so); a mismatched cell is a
        # forged slice and wins nothing.
        return {"horizon": 24, "method": method, "verdict": {
            "state": "within_band", "firm": True,
            "segment": "holdout", "n": 60, "fails": [],
            "unmeasured": []}}
    result = {
        "cells": {"24|f1-empirical": cell("f1-empirical"),
                  "24|f2-trained": cell("f2-trained")},
        # Both within band but the head-to-head says NOT
        # contested: a leader that never contested the cell
        # cannot crown a winner.
        "head_to_head": {"24": {"leader": "f1-empirical",
                                "contested": False}},
        "coverage": {}}
    entry = battery_summary(result)["horizons"]["24"]
    assert entry["winner"] == "insufficient_data"
    result["head_to_head"]["24"]["contested"] = True
    entry = battery_summary(result)["horizons"]["24"]
    assert entry["winner"] == "baseline"


def test_respelled_duplicate_sample_refused():
    # Same trade, respelled id: exact-string dedupe let it
    # land twice in OOS (double-counted evidence, inflated
    # n), and a copy at a boundary can straddle train/OOS.
    samples = [_s(i) for i in range(20)] + [_s(19, sid=" S19 ")]
    with pytest.raises(ValueError, match="duplicate"):
        split_temporal(samples, purge_seconds=0, embargo_seconds=0)
    with pytest.raises(ValueError, match="duplicate"):
        OOSGate(A).evaluate(samples, "t")
    # A genuinely distinct trade (different entry bar) is fine.
    distinct = [_s(i) for i in range(20)] + [
        TradeSample("other", "t", 1, T0 + timedelta(days=19),
                    T0 + timedelta(days=19, hours=1), 1.0, 10.0,
                    entry_index=7, exit_index=8)]
    split_temporal(distinct, purge_seconds=0, embargo_seconds=0)


def test_lying_subclasses_refused():
    class LyingSample(TradeSample):
        def r_net(self, assumptions):
            return 0.0205  # real net is negative after friction

        def friction_usd(self, assumptions):
            return 1.0

    with pytest.raises(ValueError):
        samples = [LyingSample(
            f"s{i}", "t", 1, T0 + timedelta(days=i),
            T0 + timedelta(days=i, hours=1), 0.021, 10.0)
            for i in range(50)]
        OOSGate(A).evaluate(samples, "t")

    class LyingConfig(TripleBarrierConfig):
        def validate(self):
            pass

    with pytest.raises(ValueError):
        TripleBarrierLabeler(LyingConfig(
            take_profit_atr_mult=float("nan"), friction_usd=-5.0))

    class LyingStats(ForwardStats):
        def apply(self, value):
            return 0.0

    with pytest.raises(ValueError):
        LyingStats(0.0, 1.0).apply(123.0)


def test_outcome_leakage_boundary_equality():
    # Decided ON the boundary bar, or outcome stamped ON it:
    # that bar's information is the validation segment's first
    # bar — the splitter purges both shapes, so the assertion
    # a caller runs on its own split must refuse them too.
    on_boundary = TradeSample("x", "t", 1, T0, T0, 1.0, 10.0)
    with pytest.raises(ValueError):
        assert_no_outcome_leakage([on_boundary], T0)
    outcome_on = TradeSample(
        "y", "t", 1, T0 - timedelta(hours=1), T0, 1.0, 10.0)
    with pytest.raises(ValueError):
        assert_no_outcome_leakage([outcome_on], T0)
    clean = TradeSample("z", "t", 1, T0 - timedelta(hours=2),
                        T0 - timedelta(hours=1), 1.0, 10.0)
    assert_no_outcome_leakage([clean], T0)


def test_assert_causal_vacuous_or_misaligned_refused():
    bars = pd.DataFrame({"close": [1.0, 2.0, 3.0]},
                        index=[10, 20, 30])
    # Zero feature columns prove causality of nothing.
    with pytest.raises(ValueError):
        assert_causal(lambda d: pd.DataFrame(index=d.index),
                      bars, [1])
    # Values positionally right but index labels reversed: a
    # downstream join on index attaches them to the wrong bars.
    with pytest.raises(ValueError):
        assert_causal(
            lambda d: pd.DataFrame(
                {"x": d["close"].to_numpy()},
                index=list(reversed(d.index))), bars, [1, 2])
    # A feature function that mutates its input frame must not
    # poison the truncated recomputation (or the caller's bars).
    def mutating(d):
        d.iloc[-1, 0] = 999.0
        return pd.DataFrame({"x": d["close"].to_numpy()},
                            index=d.index)
    with pytest.raises((ValueError, AssertionError)):
        assert_causal(mutating, bars, [1])
    assert bars["close"].tolist() == [1.0, 2.0, 3.0]


def _tb_bars(index):
    n = len(index)
    close = np.full(n, 4000.0)
    return pd.DataFrame(
        {"open": close, "close": close, "high": close + 1.0,
         "low": close - 1.0, "atr": np.full(n, 2.0),
         "spread_usd": np.full(n, 0.10)}, index=index)


def test_triple_barrier_nonchronological_index_refused():
    # Row order IS time order: a reversed numeric index or a
    # lexical string index labels the future as the past (the
    # forecast walk-forward already refuses both shapes).
    with pytest.raises(ValueError):
        TripleBarrierLabeler().label_bars(
            _tb_bars(list(range(59, -1, -1))))
    with pytest.raises(ValueError):
        TripleBarrierLabeler().label_bars(
            _tb_bars([f"bar-{i:02d}" for i in range(60)]))
    with pytest.raises(ValueError):
        TripleBarrierLabeler().label_bars(
            _tb_bars([0, 1, 1] + list(range(3, 60))))


def test_triple_barrier_forged_frame_pathology():
    # BUY stopped out, SELL with an invented reason, NO_TRADE
    # carrying +5R hindsight profit, and a row neither evaluated
    # nor purged: expectancy read +2R with no pathology.
    lab = pd.DataFrame({
        "label": ["BUY", "SELL", "NO_TRADE", "NO_TRADE"],
        "is_eval_sample": [True, True, True, False],
        "is_purged": [False, False, False, False],
        "exit_reason": ["SL_HIT", "WHATEVER",
                        "TIME_EXPIRY_NO_TRADE", "NOT_EVALUATED"],
        "holding_bars": [1, 1, 16, 0],
        "realized_r": [-1.0, 2.0, 5.0, 0.0]})
    m = TripleBarrierLabeler().compute_metrics(lab)
    assert m.pathology_detected
    assert m.r_expectancy == 0.0


def test_gate_thresholds_cannot_loosen_below_stated_floors():
    # The economic floor / degradation cap / pass fraction are
    # stated invariants: a caller (or a mutated attribute) may
    # tighten them, never loosen them into a pass for losers.
    with pytest.raises(ValueError):
        OOSGate(A, min_oos_expectancy_r=-1.0)
    with pytest.raises(ValueError):
        OOSGate(A, min_oos_expectancy_r=0.0)
    with pytest.raises(ValueError):
        OOSGate(A, max_degradation=99.0)
    with pytest.raises(ValueError):
        WalkForwardEngine(A, min_pass_fraction=0.01)
    gate = OOSGate(A)
    gate.min_oos_expectancy_r = -1.0
    samples = [_s(i, r=1.0 if i < 40 else -0.1) for i in range(50)]
    with pytest.raises(ValueError):
        gate.evaluate(samples, "t")
    engine = WalkForwardEngine(A)
    engine.min_pass_fraction = 0.01
    with pytest.raises(ValueError):
        engine.validate([_s(i) for i in range(60)], "t")
    # Tightening stays legal.
    OOSGate(A, min_oos_expectancy_r=0.10, max_degradation=0.5)
    WalkForwardEngine(A, min_pass_fraction=0.75)


def test_forward_stats_degenerate_refused():
    # One value / constant values: std was fabricated as 1.0, so
    # apply() invented a scale the train partition never had.
    with pytest.raises(ValueError):
        fit_forward_stats([5.0])
    with pytest.raises(ValueError):
        fit_forward_stats([5.0, 5.0, 5.0])
    stats = fit_forward_stats([1.0, 2.0, 3.0])
    assert stats.apply(2.0) == pytest.approx(0.0)


def test_suite_json_never_omits_configs():
    book = {"trades": 20, "win_rate": 50.0, "pf": 1.5,
            "return_pct": 10.0, "max_dd_pct": 5.0, "sharpe": 1.0,
            "avg_r": 0.5}
    vr = ValResult(name="x", n_signals=20, book60=dict(book),
                   book50={"return_pct": 1.0},
                   shadow60={"avg_r": 0.1, "n": 20}, bands=[],
                   window=(0, 100))
    names = [n for n, _ in bt_validation.CONFIGS]
    subset = SuiteResult(
        label="l", instrument="i", bars=10, start="a", end="b",
        years=1.0, peers_note="",
        results={names[0]: vr}, peers_available={})
    with pytest.raises(ValueError):
        bt_validation.suite_to_json(subset)
    extra = SuiteResult(
        label="l", instrument="i", bars=10, start="a", end="b",
        years=1.0, peers_note="",
        results={**{n: vr for n in names}, "combo C secret": vr},
        peers_available={})
    with pytest.raises(ValueError):
        bt_validation.suite_to_json(extra)
    with pytest.raises(ValueError):
        bt_validation._suite_tables(extra)


def test_walkforward_losing_is_fit_is_fallback_not_fit():
    import walkforward as wf

    n = int(20 * 30.44 * 24)
    idx = pd.date_range("2024-01-01", periods=n, freq="h", tz="UTC")
    df = pd.DataFrame({"close": 100.0}, index=idx)
    ctx = NS(states=[NS(session="x")] * n, df=df)

    def cand(si, r):
        sig = NS(index=si, score=90.0, direction=1)
        oc = NS(signal=sig, r_net=r, entry_index=si + 1,
                exit_index=si + 10, hold_bars=10,
                exit_reason="stop")
        return NS(signal_index=si, direction=1, outcome=oc)

    class PB:
        session_scope = "any"
        hunting_ground = NS(excluded=[])
        live_threshold = 60.0

        def __init__(self, cands):
            self._c = cands

        def candidates(self, ctx):
            return self._c

        def check_context(self, c, ctx):
            return True, ""

    # 20 in-sample trades, every one a loser: no threshold in
    # the grid earns a fit, so the row must read fallback at
    # the live threshold — never FIT at a losing threshold.
    cands = [cand(100 + 200 * i, -1.0 if i % 2 else -2.0)
             for i in range(20)]
    rows = wf.walkforward(PB(cands), ctx, 12, 3)
    assert rows[0]["fit_fallback"] is True
    assert rows[0]["fit_th"] == 60.0


def test_forecast_folds_initial_train_must_cover_purge():
    # initial_train <= horizon: the first test blocks have no
    # purged training rows and were silently skipped (then
    # absorbed into later training), renumbering the folds as
    # if coverage started where the caller asked.
    with pytest.raises(ValueError):
        make_folds(1000, np.ones(1000, dtype=bool), horizon=100,
                   initial_train=50, step=100)
    with pytest.raises(ValueError):
        make_folds(1000, np.ones(1000, dtype=bool), horizon=10,
                   initial_train=0, step=100)
    folds = make_folds(1000, np.ones(1000, dtype=bool), horizon=10,
                       initial_train=100, step=100)
    assert folds and folds[0].test_idx[0] == 100


def test_composed_rehearsal_clean_populations_still_pass():
    samples = [_s(i) for i in range(60)]
    assert OOSGate(A).evaluate(samples, "t").passed
    assert WalkForwardEngine(A).validate(samples, "t").passed
    split = split_temporal(samples)
    assert_no_outcome_leakage(split.train, split.val_start)
    assert_no_outcome_leakage(split.validation, split.oos_start)
    assert len(walk_forward_folds(samples, n_splits=3)) == 3

    cell = validate(_journal(60))["cells"]["24|f1-empirical"]
    assert cell["verdict"]["state"] == "within_band"
    assert cell["verdict"]["firm"] is True

    bars = _tb_bars(pd.date_range("2026-01-01", periods=200,
                                  freq="15min", tz="UTC"))
    # A causal feature (trailing mean) proves clean; the
    # labeler evaluates and its own metrics read no pathology
    # on a frame with both directions present.
    checked = assert_causal(
        lambda d: pd.DataFrame(
            {"x": d["close"].rolling(3).mean()}, index=d.index),
        bars, [50, 100])
    assert checked == [50, 100]
    rng = np.random.default_rng(3)
    close = 4000.0 + np.cumsum(rng.normal(0, 3, 800))
    frame = pd.DataFrame(
        {"open": close, "close": close,
         "high": close + rng.uniform(0.5, 4, 800),
         "low": close - rng.uniform(0.5, 4, 800),
         "spread_usd": 0.24},
        index=pd.date_range("2026-01-01", periods=800,
                            freq="15min", tz="UTC"))
    labeler = TripleBarrierLabeler(TripleBarrierConfig(
        take_profit_atr_mult=1.0, stop_loss_atr_mult=1.0,
        friction_usd=0.10))
    metrics = labeler.compute_metrics(labeler.label_bars(frame))
    assert metrics.evaluated_samples > 100
    assert not metrics.pathology_detected
