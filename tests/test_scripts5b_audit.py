"""Scripts5 slice B audit: backtest/validate/forecast CLIs.

Degenerate/fail-closed: argparse junk, empty/corrupt data
fabricating PASS/edge, zero-sample verdicts, holdout leakage in
CLI wiring, symlink write-through outputs (scratch only), exit
codes lying, stale/fabricated numbers printed as measured.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name):
    if name in sys.modules and hasattr(sys.modules[name], "__file__") \
            and str(ROOT / "scripts") in str(sys.modules[name].__file__):
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _ohlc_csv(path, rows, header="ts,open,high,low,close,volume"):
    path.write_text(header + "\n" + "\n".join(rows) + "\n")
    return path


GOOD = [f"2024-01-0{i+1}T00:00:00Z,100,101,99,100.5,10"
        for i in range(3)]


# ---------------------------------------------------------- heldout pair
@pytest.mark.parametrize("name", ["sleeves_heldout", "variant_heldout"])
def test_heldout_help_and_unknown_never_run(name):
    mod = _load(name)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        mod.main(["--bogus-flag"])
    assert exc.value.code == 2


@pytest.mark.parametrize("name", ["sleeves_heldout", "variant_heldout"])
def test_heldout_out_symlink_refused_victim_intact(name, tmp_path):
    mod = _load(name)
    victim = tmp_path / "victim.md"
    victim.write_text("keep")
    link = tmp_path / "out.md"
    link.symlink_to(victim)
    assert mod.main(["--out", str(link)]) == 2
    assert victim.read_text() == "keep"


@pytest.mark.parametrize("name", ["sleeves_heldout", "variant_heldout"])
@pytest.mark.parametrize("rows", [
    [],  # header only: empty held-out sample
    ["2024-01-01T00:00:00Z,100,101,99,,10"],          # NaN close
    ["2024-01-01T00:00:00Z,100,98,99,100,10"],        # high < low
    ["2024-01-01T00:00:00Z,-100,101,99,100,10"],      # negative price
    ["2024-01-01T00:00:00Z,100,101,99,100,-1"],       # negative volume
    ["2024-01-01T00:00:00Z,100,101,99,100,10",
     "2024-01-01T00:00:00Z,100,101,99,100,10"],       # duplicate stamp
    ["not-a-date,100,101,99,100,10"],                 # junk timestamp
])
def test_heldout_load_csv_corrupt_refused(name, rows, tmp_path):
    mod = _load(name)
    # heldout loaders index on the first column
    p = _ohlc_csv(tmp_path / "x.csv", rows,
                  header=",open,high,low,close,volume")
    with pytest.raises(ValueError):
        mod.load_csv(p)


def test_sleeves_gated_candidates_forged_never_crash_or_book():
    mod = _load("sleeves_heldout")

    def cand(idx, direction=1):
        return SimpleNamespace(signal_index=idx, direction=direction,
                               outcome=SimpleNamespace(r_net=1.0))

    pb = SimpleNamespace(
        session_scope="any",
        hunting_ground=SimpleNamespace(excluded=[("regime", "x")]),
        candidates=lambda ctx: [cand(-1), cand(999), cand(0, 0),
                                cand(0, True), cand(1)],
        check_context=lambda c, ctx: (_ for _ in ()).throw(
            RuntimeError("gate cannot read candidate")))
    ctx = SimpleNamespace(states=[SimpleNamespace(session="any")] * 3)
    _raw, scoped = mod.gated_candidates(pb, ctx)
    assert scoped == []  # gate that cannot read fails closed


# ------------------------------------------------------- forecast fresh
def test_fresh_gate_ece_auc_degenerate_is_unmeasured():
    mod = _load("forecast_fresh_gate")
    assert mod.ece(np.array([]), np.array([])) is None
    assert mod.ece(np.array([np.nan]), np.array([1.0])) is None
    assert mod.ece(np.array([1.5]), np.array([1.0])) is None
    assert mod.ece(np.array([0.5]), np.array([2.0])) is None
    assert mod.ece(np.array([0.5]), np.array([1.0]), n_bins=0) is None
    assert mod.auc(np.array([]), np.array([])) is None
    assert mod.auc(np.array([0.0, 1.0]),
                   np.array([np.nan, 0.5])) is None
    assert mod.auc(np.array([0.0, 2.0]),
                   np.array([0.1, 0.5])) is None
    # honest values still measure
    assert mod.ece(np.array([0.0, 1.0]), np.array([0.0, 1.0])) == 0.0
    assert mod.auc(np.array([0.0, 1.0]),
                   np.array([0.1, 0.9])) == 1.0


def test_fresh_gate_friction_unknown_spread_or_atr_refuses():
    mod = _load("forecast_fresh_gate")
    fired = np.array([True, True, True, True, False])
    spread = np.array([np.nan, -1.0, 0.01, 0.01, 99.0])
    atr = np.array([1.0, 1.0, np.nan, 0.0, 1.0])
    refused = mod._friction_refused(fired, spread, atr)
    assert list(refused) == [True, True, True, True, False]


def test_fresh_gate_measure_zero_holdout_unmeasured_not_crash():
    mod = _load("forecast_fresh_gate")
    rng = np.random.default_rng(0)
    n = 400
    # An honest H1 clock: a positional index states no
    # clock and measure refuses it (round9).
    idx = pd.date_range("2025-01-01", periods=n, freq="h",
                        tz="UTC")
    X = pd.DataFrame(rng.normal(size=(n, 4)),
                     columns=list("abcd"), index=idx)
    y_up = pd.Series((np.arange(n) % 2).astype(float),
                     index=idx)
    y_dn = 1.0 - y_up
    train = np.zeros(n, bool)
    train[:300] = True
    hold = np.zeros(n, bool)  # zero-sample holdout
    out = mod.measure(X, y_up, y_dn, np.ones(n), np.full(n, 0.01),
                      train, hold, "B_fresh")
    assert out["n_holdout"] == 0
    assert out["auc_up"] is None and out["ece_up"] is None
    assert out["hit_rate"] is None
    assert out["verdict"]["live_allowed"] is False


def test_fresh_gate_out_symlink_refused(tmp_path, monkeypatch):
    mod = _load("forecast_fresh_gate")
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    monkeypatch.setattr(mod, "load_frames",
                        lambda: (_ for _ in ()).throw(
                            AssertionError("must refuse first")))
    assert mod.main(["--out", str(link)]) == 2
    assert victim.read_text() == "keep"


# --------------------------------------------------------- gate evaluation
def test_gate_out_symlink_refused_before_data(tmp_path, monkeypatch):
    mod = _load("gate_evaluation")
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    monkeypatch.setattr(mod, "_load_m1",
                        lambda *a: (_ for _ in ()).throw(
                            AssertionError("must refuse first")))
    assert mod.main(["--out", str(link)]) == 2
    assert victim.read_text() == "keep"


def test_gate_tick_file_replaces_defaults_not_appends():
    mod = _load("gate_evaluation")
    parser = mod._build_parser()
    args = parser.parse_args(["--tick-file", "only.csv"])
    assert args.tick_file == [Path("only.csv")]
    assert parser.parse_args([]).tick_file is None  # main fills defaults


def test_gate_tick_spreads_corrupt_and_duplicate_files(tmp_path):
    mod = _load("gate_evaluation")
    bad = tmp_path / "bad.csv"
    bad.write_text("nope,nada\n1,2\n")
    assert len(mod._load_tick_spreads([bad])) == 0
    a = tmp_path / "a.csv"
    a.write_text("time,spread\n2026-01-01T00:01:00Z,100\n")
    b = tmp_path / "b.csv"
    b.write_text("time,spread\n2026-01-01T00:02:00Z,0\n"
                 "2026-01-01T00:03:00Z,0\n")
    # same file twice must not double-weight the median
    s = mod._load_tick_spreads([a, a, b])
    assert float(s.iloc[0]) == 0.0


def test_gate_chunk_auc_weaker_direction_governs():
    mod = _load("gate_evaluation")
    assert mod._chunk_auc(0.9, None) is None
    assert mod._chunk_auc(None, 0.9) is None
    assert mod._chunk_auc(0.9, 0.6) == 0.6


# ------------------------------------------------------------ backtest core
def test_bfe_out_refusal_symlink_dir_and_dangling(tmp_path):
    mod = _load("backtest_full_engine")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert mod._out_refusal(link) is not None
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "nowhere")
    assert mod._out_refusal(dangling) is not None
    assert mod._out_refusal(tmp_path / "fresh") is None


@pytest.mark.parametrize("rows", [
    [],
    ["2024-01-01T00:00:00Z,100,101,99,,10"],
    ["2024-01-01T00:00:00Z,100,98,99,100,10"],
    ["2024-01-01T00:00:00Z,100,101,99,100,-5"],
    ["2024-01-01T00:00:00Z,100,101,99,100,10",
     "2024-01-01T00:00:00Z,100,101,99,100,10"],
    ["junk,100,101,99,100,10"],
])
def test_bfe_load_csv_corrupt_refused(rows, tmp_path):
    mod = _load("backtest_full_engine")
    with pytest.raises(ValueError):
        mod._load_csv(_ohlc_csv(tmp_path / "x.csv", rows))


def test_bfe_load_csv_missing_column_refused(tmp_path):
    mod = _load("backtest_full_engine")
    p = _ohlc_csv(tmp_path / "x.csv",
                  ["2024-01-01T00:00:00Z,100,101,99,10"],
                  header="ts,open,high,low,volume")
    with pytest.raises(ValueError):
        mod._load_csv(p)


def test_bfe_cli_junk_days_and_empty_out_rc2_no_mkdir(
        tmp_path, monkeypatch):
    mod = _load("backtest_full_engine")
    # bound the pre-fix path: never start a real full-engine run
    monkeypatch.setattr(mod, "missing_backtest_data",
                        lambda *a: ["x.csv"])
    out = tmp_path / "out"
    assert mod.main(["--days", "1000000000000",
                     "--out", str(out)]) == 2
    assert not out.exists()
    assert mod.main(["--out", ""]) == 2
    assert mod.main(["--max-ticks", "100000000000000000000",
                     "--out", str(out)]) == 2
    assert not out.exists()


def test_range_zones_out_symlink_stale_and_file_refused(
        tmp_path, capsys, monkeypatch):
    mod = _load("backtest_range_zones")
    monkeypatch.setattr(mod.bt_full, "missing_backtest_data",
                        lambda *a: ["x.csv"])
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert mod.main(["--out", str(link)]) == 2
    assert list(real.iterdir()) == []
    stale = tmp_path / "stale"
    stale.mkdir()
    (stale / "zones.db").write_text("previous run")
    assert mod.main(["--out", str(stale)]) == 2
    assert "refus" in capsys.readouterr().err.lower()
    f = tmp_path / "file"
    f.write_text("x")
    assert mod.main(["--out", str(f)]) == 2
    assert mod.main(["--out", ""]) == 2


# ---------------------------------------------------------------- mt5 full
def test_mt5_symbol_and_chat_junk_refused(monkeypatch):
    mod = _load("backtest_mt5_full")
    monkeypatch.setattr(mod, "_print_coverage", lambda args: 0)
    monkeypatch.setattr(mod, "_ensure_data",
                        lambda args: (_ for _ in ()).throw(
                            AssertionError("must refuse first")))
    for junk in ("", "  ", "../evil", "XAU/USD", "XAUUSD\nINJECT"):
        assert mod._symbol_refusal(junk) is not None, junk
    assert mod._symbol_refusal("XAUUSDm") is None
    assert mod._chat_refusal("not-a-chat") is not None
    assert mod._chat_refusal("-100123456") is None
    assert mod.main(["--symbol", "../evil", "--coverage"]) == 2
    assert mod.main(["--out", ""]) == 2


def test_mt5_telegram_summary_nonfinite_never_printed_as_measured():
    mod = _load("backtest_mt5_full")
    report = {
        "trades": {"closed": 3, "open_at_end": 0,
                   "win_rate": float("nan"), "profit_factor": 1.5,
                   "avg_r": 0.1, "max_drawdown_r": 1.0,
                   "total_r": 0.3, "total_dollar": 30.0},
        "window": {"start": "a", "end_open": "b", "ticks": 10},
        "data_provenance": {}, "tp_hit_rates": {},
        "regime_breakdown": {}}
    text = mod.build_telegram_summary(report)
    assert "nan" not in text.lower() and "n/a" in text
    report["trades"]["win_rate"] = 1.5  # >100% is corrupt, not a rate
    text = mod.build_telegram_summary(report)
    assert "150" not in text and "n/a" in text


def test_mt5_write_data_report_symlinked_data_dir_refused(
        tmp_path, monkeypatch):
    mod = _load("backtest_mt5_full")
    victim = tmp_path / "victim"
    victim.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "data").symlink_to(victim, target_is_directory=True)
    monkeypatch.setattr(mod, "REPO_ROOT", repo)
    report = {
        "trades": {"closed": 0, "open_at_end": 0, "win_rate": 0.0,
                   "profit_factor": 0.0, "avg_r": 0.0,
                   "max_drawdown_r": 0.0, "total_r": 0.0,
                   "total_dollar": 0.0},
        "window": {"start": "a", "end_open": "b", "ticks": 1},
        "data_provenance": {}, "tp_hit_rates": {},
        "regime_breakdown": {}}
    with pytest.raises(ValueError):
        mod.write_data_report(report, tmp_path / "out")
    assert list(victim.iterdir()) == []


# --------------------------------------------------------------- validators
def test_validate_loaders_corrupt_refused(tmp_path, monkeypatch):
    candle = _load("validate_candle_confirm")
    p = _ohlc_csv(tmp_path / "c.csv",
                  ["2024-01-01T00:00:00Z,100,101,99,,10"])
    with pytest.raises(ValueError):
        candle.load(p)
    new = _load("validate_new_playbooks")
    monkeypatch.setattr(new, "DATA", p)
    with pytest.raises(ValueError):
        new.load()


def test_validate_qm_degenerate_frame_and_gap():
    mod = _load("validate_qm_d1")
    empty = pd.DataFrame(
        columns=["open", "high", "low", "close", "volume"],
        index=pd.DatetimeIndex([], tz="UTC"))
    with pytest.raises(ValueError):
        mod.report("EMPTY", empty)
    idx = pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC")
    df = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0,
                       "close": 1.0, "volume": 1.0}, index=idx)
    for junk in (float("nan"), -1, 0, True, "3"):
        with pytest.raises(ValueError):
            mod.contiguous_segments(df, max_gap_days=junk)


def test_validate_out_symlink_refused_before_read(tmp_path, capsys):
    for name in ("validate_forecast", "validate_judgment"):
        mod = _load(name)
        victim = tmp_path / f"{name}-victim.md"
        victim.write_text("keep")
        link = tmp_path / f"{name}-out.md"
        link.symlink_to(victim)
        rc = mod.main(["--journal", str(tmp_path / "missing.jsonl"),
                       "--out", str(link)])
        assert rc == 2
        assert "symlink" in capsys.readouterr().err.lower()
        assert victim.read_text() == "keep"


# ------------------------------------------------------------- train/forecast
def test_train_forecast_out_symlink_refused_before_training(
        tmp_path, monkeypatch):
    mod = _load("train_forecast")
    victim = tmp_path / "victim.joblib"
    victim.write_text("keep")
    link = tmp_path / "out.joblib"
    link.symlink_to(victim)
    monkeypatch.setattr(mod, "load_gold_h1",
                        lambda: (_ for _ in ()).throw(
                            AssertionError("must refuse first")))
    assert mod.main(["--out", str(link)]) == 2
    assert victim.read_text() == "keep"
    with pytest.raises(ValueError):
        mod._save_bundle({}, link)
    with pytest.raises(ValueError):
        mod._save_bundle({}, tmp_path)  # directory is not a bundle


def test_train_forecast_nonfinite_features_refused():
    mod = _load("train_forecast")
    with pytest.raises(ValueError):
        mod._validate_features(np.array([[1.0, np.inf]]),
                               np.array([1.0]))
    with pytest.raises(ValueError):
        # all-NaN column: imputer drops it, bundle desyncs
        mod._validate_features(
            np.array([[1.0, np.nan], [2.0, np.nan]]),
            np.array([1.0, 1.0]))
    # single NaN is the designed absent marker: allowed
    mod._validate_features(np.array([[1.0, np.nan], [2.0, 3.0]]),
                           np.array([1.0, 1.0]))
    with pytest.raises(ValueError):
        mod._validate_features(np.array([[1.0]]),
                               np.array([np.inf]))
    with pytest.raises(ValueError):
        mod._validate_features(np.empty((0, 2)), np.empty(0))
    mod._validate_features(np.array([[1.0, 2.0]]), np.array([0.5]))


@pytest.mark.parametrize("name,fn", [("forecast", "run"),
                                     ("forecast_horizons",
                                      "run_horizons")])
def test_forecast_out_parent_symlink_refused(name, fn, tmp_path,
                                             monkeypatch):
    mod = _load(name)
    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "linkdir"
    link.symlink_to(victim, target_is_directory=True)
    monkeypatch.setattr(mod, fn, lambda: (_ for _ in ()).throw(
        AssertionError("must refuse first")))
    assert mod.main(["--out", str(link / "report.md")]) == 2
    assert list(victim.iterdir()) == []


def test_fresh_pipeline_ambiguous_export_and_out_symlink(tmp_path):
    mod = _load("forecast_fresh_pipeline")
    export = tmp_path / "export"
    export.mkdir()
    for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1"):
        (export / f"mt5-{tf}-20260101-20260201.csv").write_text(
            "time,open,high,low,close,volume\n"
            "2026-01-01T00:00:00Z,100,101,99,100,10\n")
    (export / "mt5-H1-backup.csv").write_text(
        "time,open,high,low,close,volume\n"
        "2026-01-01T00:00:00Z,100,101,99,100,10\n")
    with pytest.raises(ValueError, match="ambiguous"):
        mod.load_frames(export)
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    assert mod.main(["--export", str(export),
                     "--out", str(link)]) == 2
    assert victim.read_text() == "keep"


# ---------------------------------------------------------------- walkforward
def test_walkforward_unfitted_threshold_labelled_fallback():
    mod = _load("walkforward")
    idx = pd.date_range("2024-01-01", periods=800, freq="D", tz="UTC")
    df = pd.DataFrame({"close": 100.0}, index=idx)
    pb = SimpleNamespace(
        live_threshold=60.0, session_scope="any",
        hunting_ground=SimpleNamespace(excluded=[]),
        candidates=lambda ctx: [],
        check_context=lambda c, ctx: (True, ""))
    ctx = SimpleNamespace(df=df, states=[object()] * len(df))
    rows = mod.walkforward(pb, ctx, train_months=12, step_months=3)
    assert rows
    # no IS trades: nothing was fit — the row must say so, never
    # dress the live threshold up as an IS-fit threshold
    assert all(r["fit_fallback"] for r in rows)
    with pytest.raises(ValueError):
        mod._window_book([], -5.0, 1.0)


# ------------------------------------------------------------- stub wrappers
@pytest.mark.parametrize("name", ["backtest", "backtest2", "backtest3",
                                  "backtest35", "backtest4",
                                  "backtest5", "backtest_aoc"])
def test_stub_wrapper_symlinked_report_refused(name, tmp_path,
                                               monkeypatch):
    mod = _load(name)
    victim = tmp_path / "victim.md"
    victim.write_text("keep")
    link = tmp_path / "report.md"
    link.symlink_to(victim)
    monkeypatch.setattr(mod, "OUT", link)
    called = []
    monkeypatch.setattr(mod, "_delegate",
                        lambda argv: called.append(argv))
    assert mod._main([]) == 2
    assert called == []
    assert victim.read_text() == "keep"


# ------------------------------------------------------- composed rehearsal
def test_composed_valid_inputs_still_measure(tmp_path):
    bfe = _load("backtest_full_engine")
    df = bfe._load_csv(_ohlc_csv(tmp_path / "ok.csv", GOOD))
    assert len(df) == 3
    ticks = bfe._build_ticks(
        df, df.index[0], df.index[-1])
    assert len(ticks) == 3 * 4 + 1
    assert all(np.isfinite(t["mid"]) for t in ticks)

    qm = _load("validate_qm_d1")
    idx = pd.date_range("2024-01-01", periods=200, freq="D", tz="UTC")
    d1 = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0, "volume": 1.0}, index=idx)
    assert len(qm.contiguous_segments(d1)) == 1
    s = qm.report("REHEARSAL", d1)
    assert s["trades"] >= 0
