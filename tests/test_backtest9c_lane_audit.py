"""Backtest round9 slice C lane audit (back9c).

Walk-forward / holdout / splitting / parameter-search /
measurement-CLI degenerate fail-closed: future-dated samples
minting OOS/WF passes, secret-shaped provenance printed in
verdicts, homoglyph-aliased sample ids, incoherent entry/exit
causality, causality-proof tolerance weakening, sparse
cherry-picked holdout splits, SMC features on reversed/future
tape, GODCE parameter type-dress + fold geometry, held-out
loader window/spacing provenance, trap walk-forward forged
candidates and partial-day window boundaries.  Scratch only
for destructive shapes.
"""
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.governance import validate_split
from goldenswing.godce import backtest as godce_bt
from goldenswing.godce.params import GodceParams
from goldenswing.research.harness.leakage import assert_causal
from goldenswing.research.harness.samples import (
    ExecutionAssumptions,
    TradeSample,
    validate_samples,
)
from goldenswing.research.harness.smc_features import smc_features
from goldenswing.research.harness.walkforward import (
    OOSGate,
    WalkForwardEngine,
)

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
NOW = datetime.now(timezone.utc)


def _load(name):
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _samples(n=100, start=None, playbook="pb"):
    start = start or (NOW - timedelta(days=200))
    return [TradeSample(
        f"s{i}", playbook, 1, start + timedelta(days=i),
        start + timedelta(days=i, hours=2), 1.0, 10.0)
        for i in range(n)]


def test_future_samples_cannot_pass_oos_or_walkforward():
    gate = OOSGate(ExecutionAssumptions.gs_export())
    assert gate.evaluate(_samples(), "pb").passed
    with pytest.raises(ValueError):
        _samples(start=NOW + timedelta(days=30))
    # Mutated after construction: the gate revalidates at use.
    future = _samples()
    for s in future:
        object.__setattr__(
            s, "decision_ts", s.decision_ts + timedelta(days=400))
        object.__setattr__(
            s, "outcome_ts", s.outcome_ts + timedelta(days=400))
    with pytest.raises(ValueError):
        gate.evaluate(future, "pb")
    with pytest.raises(ValueError):
        WalkForwardEngine(
            ExecutionAssumptions.gs_export()).validate(future, "pb")
    # One future sample smuggled into an honest population.
    mixed = _samples()
    object.__setattr__(
        mixed[-1], "decision_ts", NOW + timedelta(days=2))
    object.__setattr__(
        mixed[-1], "outcome_ts", NOW + timedelta(days=2, hours=1))
    with pytest.raises(ValueError):
        validate_samples(mixed)


def test_secret_shaped_identity_and_provenance_refused():
    start = NOW - timedelta(days=10)
    for kwargs in ({"sample_id": "password=hunter2"},
                   {"playbook": "api_key=sk-12345678"},
                   {"exit_reason": "token: abcdefgh12345678"}):
        base = {"sample_id": "s1", "playbook": "pb",
                "direction": 1, "decision_ts": start,
                "outcome_ts": start + timedelta(hours=1),
                "r_gross": 1.0, "risk_usd": 10.0}
        base.update(kwargs)
        with pytest.raises(ValueError):
            TradeSample(**base)
    with pytest.raises(ValueError):
        ExecutionAssumptions(0.24, 0.0, "password=hunter2")
    with pytest.raises(ValueError):
        TradeSample("s1", "pb", 1, start,
                    start + timedelta(hours=1), 1.0, 10.0,
                    exit_reason="x" * 5000 + "\nforged row")


def test_homoglyph_aliased_sample_ids_refused():
    start = NOW - timedelta(days=10)
    rows = [TradeSample(sid, "pb", 1,
                        start + timedelta(days=i),
                        start + timedelta(days=i, hours=1),
                        1.0, 10.0)
            for i, sid in enumerate(("a-1", "а-1"))]
    with pytest.raises(ValueError):
        validate_samples(rows)


def test_entry_exit_causal_coherence():
    start = NOW - timedelta(days=10)
    with pytest.raises(ValueError):      # exit without entry
        TradeSample("s", "pb", 1, start,
                    start + timedelta(hours=1), 1.0, 10.0,
                    entry_index=-1, exit_index=5)
    with pytest.raises(ValueError):      # entry without exit
        TradeSample("s", "pb", 1, start,
                    start + timedelta(hours=1), 1.0, 10.0,
                    entry_index=5, exit_index=-1)
    with pytest.raises(ValueError):      # held bars, zero time
        TradeSample("s", "pb", 1, start, start, 1.0, 10.0,
                    entry_index=1, exit_index=9)


def test_assert_causal_tolerance_cannot_weaken_proof():
    n = 60
    closes = 2000.0 + np.arange(n, dtype=float)
    bars = pd.DataFrame(
        {"close": closes},
        index=pd.date_range("2026-01-01", periods=n, freq="1h",
                            tz="UTC"))
    leak = lambda b: pd.DataFrame(
        {"x": b["close"].shift(-1).fillna(0.0)}, index=b.index)
    with pytest.raises(AssertionError):
        assert_causal(leak, bars, [10])
    with pytest.raises(ValueError):      # tol as a weakening knob
        assert_causal(leak, bars, [10], tol=1e9)
    with pytest.raises(ValueError):      # duplicate checks inflate
        assert_causal(lambda b: pd.DataFrame(
            {"x": b["close"]}, index=b.index), bars, [10, 10])


def test_validate_split_sparse_cherry_pick_refused():
    validate_split([0, 1, 2], [50, 51, 52], horizon=24)
    with pytest.raises(ValueError):      # cherry-picked holdout rows
        validate_split([0, 1, 2], [50, 90], horizon=24)
    with pytest.raises(ValueError):      # cherry-picked train rows
        validate_split([0, 40], [90, 91], horizon=24)


def _smc_frame(index):
    n = len(index)
    closes = 2000.0 + np.arange(n, dtype=float)
    return pd.DataFrame(
        {"open": closes, "high": closes + 1, "low": closes - 1,
         "close": closes}, index=index)


def test_smc_features_chronology_and_provenance():
    n = 60
    honest = _smc_frame(pd.date_range(
        "2026-01-01", periods=n, freq="1h", tz="UTC"))
    assert smc_features(honest).shape == (n, 17)
    assert assert_causal(smc_features, honest, [30, 59]) == [30, 59]
    with pytest.raises(ValueError):      # reversed numeric tape
        smc_features(_smc_frame(pd.RangeIndex(n - 1, -1, -1)))
    with pytest.raises(ValueError):      # lexical tape, no chronology
        smc_features(_smc_frame(
            pd.Index([f"b{i}" for i in range(n)][::-1])))
    with pytest.raises(ValueError):      # future tape is not history
        smc_features(_smc_frame(pd.date_range(
            NOW + timedelta(days=30), periods=n, freq="1h",
            tz="UTC")))
    with pytest.raises(ValueError):      # empty: causality of nothing
        smc_features(honest.iloc[:0])
    with pytest.raises(ValueError):      # respelled duplicate column
        smc_features(honest.assign(Close=1.0))


def test_godce_params_type_dress_and_ranges_refused():
    assert GodceParams().baseThresh == 70.0
    for kwargs in ({"baseThresh": float("nan")},
                   {"baseThresh": float("inf")},
                   {"fastLen": -5}, {"fastLen": True},
                   {"fastLen": 9.5}, {"useASOC": "yes"},
                   {"riskPct": 0.0}, {"riskPct": 101.0},
                   {"slMult": 0.0}, {"minElastic": 99,
                    "maxElastic": 5},
                   {"rsiOBLvl": 20, "rsiOSLvl": 80},
                   {"macdFast": 26, "macdSlow": 12},
                   {"warmupBars": -1}, {"costBps": -1.0}):
        with pytest.raises(ValueError):
            GodceParams(**kwargs)


def test_godce_walk_forward_geometry_and_no_asoc(monkeypatch):
    idx = pd.date_range("2024-01-01", periods=1800, freq="12h",
                        tz="UTC")
    df = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5,
                       "close": 1.5, "volume": 1.0}, index=idx)
    monkeypatch.setattr(godce_bt, "load_ohlc",
                        lambda p, t: df.copy())
    monkeypatch.setattr(godce_bt, "build_features",
                        lambda d, x, P: (d, d, d))
    seen = []

    def engine(d, feat, sig, P):
        seen.append((d.index.min(), d.index.max()))
        return pd.DataFrame({"net_R": [1.0]})

    monkeypatch.setattr(godce_bt, "run_engine", engine)
    trades, _df, _feat = godce_bt.walk_forward(
        "a", "b", train_months=12, test_months=3)
    assert len(trades) == len(seen) >= 2
    # Folds partition time: no overlapping test windows.
    assert all(seen[i][1] < seen[i + 1][0]
               for i in range(len(seen) - 1))
    for kwargs in ({"train_months": 0}, {"train_months": -6},
                   {"test_months": 0}, {"test_months": -3},
                   {"train_months": True},
                   {"test_months": 3.5},
                   {"train_months": 9999}):
        with pytest.raises(ValueError):
            godce_bt.walk_forward("a", "b", **kwargs)
    # Self-optimization inside OOS folds is holdout tuning and
    # is not implemented: it must refuse, never silently run.
    with pytest.raises(ValueError):
        godce_bt.walk_forward("a", "b", GodceParams(useASOC=True))


@pytest.mark.parametrize("name", ["sleeves_heldout",
                                  "variant_heldout"])
def test_heldout_loader_window_spacing_provenance(name, tmp_path):
    mod = _load(name)
    idx = pd.date_range("2022-01-03", periods=48, freq="1h",
                        tz="UTC")
    honest = pd.DataFrame(
        {"open": 1800.0, "high": 1801.0, "low": 1799.0,
         "close": 1800.5, "volume": 1.0}, index=idx)
    path = tmp_path / "x.csv"
    honest.to_csv(path)
    assert len(mod.load_csv(path)) == 48
    assert mod.heldout_window_ok(honest, honest)
    dev = honest.set_axis(pd.date_range(
        "2025-01-01", periods=48, freq="1h", tz="UTC"))
    assert not mod.heldout_window_ok(dev, honest)
    daily = honest.set_axis(pd.date_range(
        "2022-01-03", periods=48, freq="1D", tz="UTC"))
    daily.to_csv(path)
    with pytest.raises(ValueError):      # daily bars are not H1
        mod.load_csv(path)
    future = honest.set_axis(pd.date_range(
        NOW + timedelta(days=30), periods=48, freq="1h", tz="UTC"))
    future.to_csv(path)
    with pytest.raises(ValueError):
        mod.load_csv(path)
    path.write_text(
        ",open,high,low,close,Close,volume\n"
        "2022-01-03T00:00:00Z,1,2,0.5,1.5,999,1\n"
        "2022-01-03T01:00:00Z,1,2,0.5,1.5,999,1\n",
        encoding="utf-8")
    with pytest.raises(ValueError):      # respelled duplicate
        mod.load_csv(path)


def test_trap_walkforward_forged_candidates_and_boundary():
    mod = _load("experiment_trapwalkforward")
    with pytest.raises(ValueError):
        mod.trap_filter([], "junk", pd.DataFrame({"x": [1]}))
    # Exact elapsed months: 12mo boundary is not .days-truncated.
    idx = pd.date_range("2024-01-01", periods=400 * 24, freq="1h",
                        tz="UTC")
    df = pd.DataFrame({"close": 1.0}, index=idx)
    months = mod._months(df)
    assert months[-1] == pytest.approx(
        (idx[-1] - idx[0]).total_seconds() / 86400.0 / 30.44)
    good = SimpleNamespace(
        signal_index=10, entry_index=11, direction=1,
        outcome=SimpleNamespace(signal=SimpleNamespace(index=10),
                                entry_index=11, exit_index=20))
    forged = SimpleNamespace(
        signal_index=-1, entry_index=11, direction=1,
        outcome=SimpleNamespace(signal=SimpleNamespace(index=-1),
                                entry_index=11, exit_index=20))
    mismatch = SimpleNamespace(
        signal_index=10, entry_index=11, direction=1,
        outcome=SimpleNamespace(signal=SimpleNamespace(index=999),
                                entry_index=11, exit_index=20))
    sound = mod._sound_candidates(
        [good, good, forged, mismatch], len(df))
    assert sound == [good]               # dup/forged never book
