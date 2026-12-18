"""Slice C audit: backtest/validate/forecast script degenerate guards.

Zero-sample runs must say INCONCLUSIVE (rc3), bad argv/windows/paths
rc2, destructive overwrites refused before any work starts, and no
report may carry NaN/Infinity into JSON.
"""
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import backtest_full_engine as bfe
import backtest_mt5_full as m5
import backtest_range_zones as rz
import breadth_replay
import forecast as fc
import forecast_fresh_gate as ffg
import forecast_fresh_pipeline as ffp
import forecast_horizons as fch
import research_harness_proof as rhp
import run_confluence_book as rcb
import test_fvg_confluence as fvg_conf
import test_fvg_entry_ab as fvg_ab
import test_fvg_limit_parity as fvg_par
import train_forecast as tf
import validate_candle_confirm as vcc
import validate_forecast as vf
import validate_judgment as vj
import validate_new_playbooks as vnp
import validate_qm_d1 as qm
import vertical_slice as vs
import walkforward as wf


def _df(n=50):
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5,
         "volume": 1.0}, index=idx)


def _boom(*a, **k):
    raise AssertionError("work started before validation")


# ---------------------------------------------------------- range zones
@pytest.mark.parametrize("mb", ["-1", "0"])
def test_range_max_bars_nonpositive_rc2_no_mkdir(mb, tmp_path,
                                                 monkeypatch):
    monkeypatch.setattr(rz.bt_full, "missing_backtest_data", _boom)
    out = tmp_path / "rz"
    assert rz.main(["--max-bars", mb, "--out", str(out)]) == 2
    assert not out.exists()


def test_range_r_stats_nonfinite_never_pf_inf():
    s = rz._r_stats([float("nan"), float("inf"), -1.0])
    assert all(v is None or not isinstance(v, float)
               or math.isfinite(v) for v in s.values())
    assert s["profit_factor"] != float("inf")
    assert rz._r_stats([1.0, 2.0])["profit_factor"] is None
    json.dumps(s, allow_nan=False)


def _stub_range(monkeypatch, load_state):
    df = _df()
    monkeypatch.setattr(rz.bt_full, "missing_backtest_data", list)
    monkeypatch.setattr(rz.bt_full, "_load_csv", lambda p: df)
    monkeypatch.setattr(rz.bt_full, "_with_feed_cols", lambda d: d)
    monkeypatch.setattr(rz.bt_full, "_resample", lambda d, tf_: d)

    class FakeStore:
        def __init__(self, p):
            pass

        def seed(self, frames):
            pass

        def active_zones(self):
            return []

        def close(self):
            pass

    monkeypatch.setattr(rz, "ZoneStore", FakeStore)
    for name in ("RangeSweepReclaimPlaybook", "RangeQMPlaybook",
                 "RangeMeanReversionPlaybook",
                 "RangeCompressionBreakoutPlaybook"):
        monkeypatch.setattr(
            rz, name,
            type("PB", (), {"name": name,
                            "candidates": lambda s, ctx: []}))
    saved = {}
    monkeypatch.setattr(
        rz, "save_regime_state",
        lambda path, st: saved.update(edge=st.breakout_edge))
    monkeypatch.setattr(rz, "load_regime_state", load_state)
    return saved


def test_range_roundtrip_edge_is_high_low_word(tmp_path, monkeypatch):
    saved = _stub_range(
        monkeypatch,
        lambda path: (NS(regime="range", lock_remaining_h1=2,
                         breakout_confirm_count=1,
                         breakout_edge="high"), "ok", ""))
    out = tmp_path / "rz"
    assert rz.main(["--max-bars", "5", "--out", str(out)]) == 0
    assert saved["edge"] == "high"
    rep = json.loads((out / "results.json").read_text())
    assert rep["regime_state_roundtrip_ok"] is True


def test_range_roundtrip_failure_reported_not_fatal(tmp_path,
                                                    monkeypatch):
    def bad_load(path):
        raise RuntimeError("corrupt state")

    _stub_range(monkeypatch, bad_load)
    out = tmp_path / "rz"
    assert rz.main(["--max-bars", "5", "--out", str(out)]) == 0
    rep = json.loads((out / "results.json").read_text())
    assert rep["regime_state_roundtrip_ok"] is False


# ------------------------------------------------------------------ mt5
def _m5_args(**kw):
    base = {"start": None, "end": None, "years": None, "cache_dir": None,
                "no_fetch": True, "force_fetch": False, "symbol": "XAUUSDm",
                "terminal_path": None}
    base.update(kw)
    return NS(**base)


@pytest.mark.parametrize("kw", [
    {"start": "2020-01-01", "end": "2019-01-01"},          # reversed
    {"start": "2999-01-01", "end": "2999-12-31"},          # future
    {"start": "2020-01-01", "end": "2020-01-01"},          # empty
    {"start": "junk", "end": "2020-01-01"},                # unparseable
    {"no_fetch": True, "force_fetch": True},               # conflict
    {"years": 0}, {"years": -1}, {"years": 999},
])
def test_mt5_window_and_conflicts_rc2(kw, tmp_path):
    with pytest.raises(SystemExit) as exc:
        m5._ensure_data(_m5_args(cache_dir=str(tmp_path), **kw))
    assert exc.value.code == 2


def test_mt5_no_fetch_uncovered_cache_rc3(tmp_path):
    with pytest.raises(SystemExit) as exc:
        m5._ensure_data(_m5_args(cache_dir=str(tmp_path),
                                 start="2020-01-01", end="2021-01-01"))
    assert exc.value.code == 3


def test_mt5_flag_conflicts_rc2_before_work(monkeypatch):
    monkeypatch.setattr(m5, "_print_coverage", _boom)
    monkeypatch.setattr(m5, "_ensure_data", _boom)
    assert m5.main(["--coverage", "--fetch-only"]) == 2
    assert m5.main(["--fetch-only", "--no-fetch"]) == 2
    assert m5.main(["--no-fetch", "--force-fetch"]) == 2


def test_mt5_reused_out_refused_before_fetch(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    (out / "mt5_journal.jsonl").write_text("stale\n")
    monkeypatch.setattr(m5, "_ensure_data", _boom)
    assert m5.main(["--out", str(out), "--no-fetch"]) == 2


def test_mt5_write_data_report_valid_json(tmp_path, monkeypatch):
    monkeypatch.setattr(m5, "REPO_ROOT", tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    report = {"trades": {"closed": 1, "open_at_end": 0,
                         "win_rate": 1.0, "profit_factor": None,
                         "avg_r": float("nan"),
                         "max_drawdown_r": 0.0, "total_r": 1.0,
                         "total_dollar": float("inf")},
              "window": {"start": "a", "end_open": "b", "ticks": 1},
              "data_provenance": {}}
    paths = m5.write_data_report(report, out)
    for p in (paths["json"], str(out / "results.json")):
        json.loads(Path(p).read_text(),
                   parse_constant=lambda x: (_ for _ in ()).throw(
                       ValueError(x)))


# ----------------------------------------------------------- full engine
def test_full_engine_reused_out_refused(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    (out / "mt5_KILL").write_text("kill")
    monkeypatch.setattr(bfe, "missing_backtest_data", _boom)
    assert bfe.main(["--out", str(out)]) == 2


def _analyze(tmp_path, records):
    j = tmp_path / "j.jsonl"
    j.write_text("\n".join(
        r if isinstance(r, str) else json.dumps(r) for r in records))
    runner = NS(blocked_stats=dict)
    broker = NS(account=lambda: {"balance": 10000})
    frames = {"W1": _df(3), "MN1": _df(3)}
    return bfe.analyze(j, runner, {}, frames, broker, [{"mid": 101.0}])


@pytest.mark.parametrize("records", [
    # NaN r_net / inf pnl / negative volume (probe shape)
    [('{"type":"open","ticket":1,"playbook":"x","direction":1,'
     '"entry":100,"stop":99,"volume":-2}'),
     ('{"type":"close","ticket":1,"r_net":NaN,"pnl_money":Infinity,'
     '"reason":"tp"}')],
    [{"type": "open", "ticket": 1, "playbook": "x", "direction": 3,
      "entry": 100, "stop": 99, "volume": 1}],
    [{"type": "open", "ticket": True, "playbook": "x", "direction": 1,
      "entry": 100, "stop": 100, "volume": 1}],
    [{"type": "open", "ticket": 1, "playbook": "x", "direction": 1,
      "entry": 100, "stop": 99, "volume": 1},
     {"type": "close", "ticket": 1, "r_net": 1.0, "reason": "tp"},
     {"type": "close", "ticket": 1, "r_net": 2.0, "reason": "tp"}],
    ["not json"],
    ['[1,2]'],
])
def test_analyze_forged_rows_raise(records, tmp_path):
    with pytest.raises(ValueError):
        _analyze(tmp_path, records)


def test_analyze_all_wins_pf_none_not_inf(tmp_path):
    rep = _analyze(tmp_path, [
        {"type": "open", "ticket": 1, "playbook": "x", "direction": 1,
         "entry": 100, "stop": 99, "volume": 1},
        {"type": "close", "ticket": 1, "r_net": 2.0,
         "pnl_money": 200.0, "reason": "tp"}])
    assert rep["trades"]["profit_factor"] is None
    json.dumps(rep, allow_nan=False)


# ------------------------------------------------------------ confluence
def test_confluence_journal_outside_data_refused(tmp_path, monkeypatch):
    victim = tmp_path / "victim.jsonl"
    victim.write_text("PRECIOUS\n")
    monkeypatch.setattr(rcb, "load_gold_h1", _boom)
    assert rcb.main(["--journal", str(victim)]) == 2
    assert victim.read_text() == "PRECIOUS\n"


def test_confluence_existing_nonempty_journal_refused(tmp_path,
                                                      monkeypatch):
    monkeypatch.setattr(rcb, "REPO_ROOT", tmp_path)
    j = tmp_path / "data" / "confluence_journal.jsonl"
    j.parent.mkdir()
    j.write_text("old run\n")
    monkeypatch.setattr(rcb, "load_gold_h1", _boom)
    assert rcb.main(["--journal", str(j)]) == 2
    assert j.read_text() == "old run\n"


def test_confluence_canary_mismatch_rc1_not_assert(tmp_path,
                                                   monkeypatch):
    monkeypatch.setattr(rcb, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(rcb, "load_gold_h1", lambda: _df())
    monkeypatch.setattr(rcb, "load_peers", dict)
    monkeypatch.setattr(rcb, "read_and_featurize", lambda d, p: [])

    def fake_pb(n):
        return type("PB", (), {
            "candidates": lambda s, ctx, n=n: [0] * n})

    monkeypatch.setattr(rcb, "SweepReversalPlaybook",
                        fake_pb(rcb.MACHINERY_COUNTS["sweep_reversal"]))
    monkeypatch.setattr(rcb, "FVGMidlinePlaybook",
                        fake_pb(rcb.MACHINERY_COUNTS["fvg_midline"]))
    monkeypatch.setattr(
        rcb, "TrendlineRetestPlaybook",
        fake_pb(rcb.MACHINERY_COUNTS["trendline_retest"]))
    monkeypatch.setattr(rcb, "TradeJournal",
                        lambda p: NS(path=p))
    monkeypatch.setattr(rcb, "RiskGuards", lambda p: object())
    rep = NS(live_metrics={"trades": 1, "win_rate": 0.0, "pf": 0.0,
                           "return_pct": 0.0, "max_dd_pct": 0.0,
                           "sharpe": 0.0, "avg_r": 0.0},
             shadow={name: {"book": {"trades": tgt["trades"],
                                     "win_rate": 0.0, "pf": 1.0,
                                     "return_pct": tgt["return_pct"],
                                     "max_dd_pct": 0.0,
                                     "sharpe": 0.0},
                            "n_candidates": tgt["trades"]}
                     for name, tgt in rcb.SHADOW_TARGETS.items()},
             risk_log=[], skips={}, journal_path="x")
    monkeypatch.setattr(
        rcb, "ConfluenceEngine",
        lambda *a, **k: NS(run=lambda ctx: rep))
    j = tmp_path / "data" / "j.jsonl"
    j.parent.mkdir()  # missing parent is a usage refusal (rc2)
    assert rcb.main(["--journal", str(j)]) == 1


# ------------------------------------------------- out == source refusal
@pytest.mark.parametrize("mod", [vf, vj])
def test_validate_out_equals_journal_refused(mod, tmp_path):
    j = tmp_path / "journal.jsonl"
    j.write_text('{"x": 1}\n')
    assert mod.main(["--journal", str(j), "--out", str(j)]) == 2
    link = tmp_path / "link.md"
    link.symlink_to(j)
    assert mod.main(["--journal", str(j), "--out", str(link)]) == 2
    assert j.read_text() == '{"x": 1}\n'


def test_fresh_gate_out_over_input_csv_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(ffg, "load_frames", _boom)
    target = ffg.EXPORT / "mt5-H1-20251201-20261211.csv"
    assert ffg.main(["--out", str(target)]) == 2
    link = tmp_path / "r.json"
    link.symlink_to(target)
    assert ffg.main(["--out", str(link)]) == 2


def test_fresh_pipeline_out_over_input_csv_refused(tmp_path,
                                                   monkeypatch):
    export = tmp_path / "export"
    export.mkdir()
    src = export / "mt5-H1-20251201-20261211.csv"
    src.write_text("time,open\n")
    monkeypatch.setattr(ffp, "load_frames", _boom)
    assert ffp.main(["--export", str(export),
                     "--out", str(src)]) == 2
    assert src.read_text() == "time,open\n"


# ------------------------------------------------------- zero-sample PASS
def _flat_csv(tmp_path, n=300):
    p = tmp_path / "flat.csv"
    rows = ["ts,open,high,low,close,volume"]
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    rows += [f"{t},100,100,100,100,1" for t in idx]
    p.write_text("\n".join(rows))
    return p


def test_fvg_parity_zero_signals_inconclusive(tmp_path, capsys):
    assert fvg_par.main(["--csv", str(_flat_csv(tmp_path))]) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


def test_fvg_confluence_zero_evaluated_inconclusive(tmp_path, capsys):
    assert fvg_conf.main(["--csv", str(_flat_csv(tmp_path))]) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


def test_fvg_entry_ab_zero_trades_inconclusive(tmp_path, capsys):
    assert fvg_ab.main(["--csv", str(_flat_csv(tmp_path))]) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


@pytest.mark.parametrize("mod", [fvg_par, fvg_conf, fvg_ab])
def test_fvg_tiny_and_nan_csv_refused(mod, tmp_path):
    tiny = _flat_csv(tmp_path, n=5)
    assert mod.main(["--csv", str(tiny)]) == 3
    nan = tmp_path / "nan.csv"
    nan.write_text("ts,open,high,low,close,volume\n"
                   + "2026-01-01,nan,nan,nan,nan,1\n" * 300)
    assert mod.main(["--csv", str(nan)]) == 2


def _qm_csv(tmp_path, rows):
    p = tmp_path / "d1.csv"
    p.write_text("time,open,high,low,close,volume\n" + "\n".join(rows))
    return p


def test_qm_replay_without_csv_rc2(monkeypatch):
    monkeypatch.setattr(qm, "load_h1", _boom)
    assert qm.main(["--replay-oct14"]) == 2


def test_qm_tiny_csv_inconclusive(tmp_path, capsys):
    p = _qm_csv(tmp_path, ["2026-01-01,100,101,99,100,1",
                           "2026-01-02,100,101,99,100,1"])
    assert qm.main(["--csv", str(p)]) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


@pytest.mark.parametrize("rows", [
    ["2026-01-01,nan,nan,nan,nan,1"] * 200,
    [f"2026-01-{(i % 28) + 1:02d},100,101,99,100,1"
     for i in range(200)],  # duplicate timestamps
])
def test_qm_nan_dup_csv_rc2(rows, tmp_path):
    assert qm.main(["--csv", str(_qm_csv(tmp_path, rows))]) == 2


def test_walkforward_zero_windows_inconclusive(monkeypatch, capsys):
    monkeypatch.setattr(wf, "load_gold_h1", lambda: _df(50))
    monkeypatch.setattr(wf, "read_and_featurize", _boom)
    # 12mo train on a 50-bar frame: zero OOS windows.
    # (999mo is now argv-range rc2, asserted below — the
    # zero-window INCONCLUSIVE contract is unchanged.)
    assert wf.main(["--playbook", "sweep_reversal",
                    "--train-months", "12"]) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out
    assert wf.main(["--playbook", "sweep_reversal",
                    "--train-months", "999"]) == 2


def test_walkforward_bad_months_rc2_before_load(monkeypatch):
    monkeypatch.setattr(wf, "load_gold_h1", _boom)
    assert wf.main(["--train-months", "0"]) == 2
    assert wf.main(["--step-months", "-1"]) == 2


# ------------------------------------------------------------ argv ignored
@pytest.mark.parametrize("mod,loader", [
    (tf, "load_gold_h1"), (vnp, "load"), (vcc, "load"),
    (breadth_replay, "load"),
])
def test_argv_help_and_unknown(mod, loader, monkeypatch):
    monkeypatch.setattr(mod, loader, _boom)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        mod.main(["--bogus-flag"])
    assert exc.value.code == 2


def test_research_harness_help_not_a_dir(monkeypatch):
    monkeypatch.setattr(rhp, "load_mt5_export", _boom)
    with pytest.raises(SystemExit) as exc:
        rhp.main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        rhp.main(["--bogus"])
    assert exc.value.code == 2
    assert rhp.main(["/nonexistent-export-dir-xyz"]) == 2


def test_breadth_no_cwd_syspath_and_symlink_out_refused(tmp_path,
                                                        monkeypatch):
    src = Path(breadth_replay.__file__).read_text()
    assert 'sys.path.insert(0, ".")' not in src
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "breadth_results.json"
    link.symlink_to(victim)
    monkeypatch.setattr(breadth_replay, "load", _boom)
    assert breadth_replay.main(["--out", str(link)]) == 2
    assert victim.read_text() == "keep"


# ---------------------------------------------------------- train forecast
def test_train_fit_entry_labelled_and_class_floors(monkeypatch):
    import numpy as np

    def labels(df, atr, horizon):
        return pd.DataFrame({"y_up": [1.0, 0.0] * 5,
                             "y_dn": [0.0, 1.0] * 5})

    monkeypatch.setattr(tf, "build_labels_for_horizon", labels)
    with pytest.raises(ValueError):
        tf._fit_entry(_df(10), np.zeros((10, 2)),
                      np.ones(10), 72)

    def one_class(df, atr, horizon):
        return pd.DataFrame({"y_up": [1.0] * 1000,
                             "y_dn": [0.0] * 1000})

    monkeypatch.setattr(tf, "build_labels_for_horizon", one_class)
    with pytest.raises(ValueError):
        tf._fit_entry(_df(10), np.zeros((1000, 2)),
                      np.ones(1000), 72)


def test_train_save_bundle_atomic_on_failure(tmp_path, monkeypatch):
    out = tmp_path / "models.joblib"
    out.write_text("old-model")

    def bad_dump(bundle, path):
        Path(path).write_text("partial")
        raise RuntimeError("disk full")

    monkeypatch.setattr(tf.joblib, "dump", bad_dump)
    with pytest.raises(RuntimeError):
        # A bundle in the producer's shape: unknown fields
        # are refused before the dump (round9), so the
        # atomicity probe states a known field.
        tf._save_bundle({"models": {}}, out)
    assert out.read_text() == "old-model"
    assert [p.name for p in tmp_path.iterdir()] == ["models.joblib"]


# ------------------------------------------- forecast out / vertical slice
@pytest.mark.parametrize("mod,runner,builder", [
    (fc, "run", "build_report"),
    (fch, "run_horizons", "build_horizons_report"),
])
def test_forecast_out_arg_and_symlink_refused(mod, runner, builder,
                                              tmp_path, monkeypatch):
    monkeypatch.setattr(mod, runner, lambda: NS(reproduction={}))
    monkeypatch.setattr(mod, builder, lambda r: "REPORT")
    out = tmp_path / "F.md"
    assert mod.main(["--out", str(out)]) == 0
    assert out.read_text() == "REPORT"
    victim = tmp_path / "victim.md"
    victim.write_text("keep")
    link = tmp_path / "link.md"
    link.symlink_to(victim)
    monkeypatch.setattr(mod, runner, _boom)
    assert mod.main(["--out", str(link)]) == 2
    assert victim.read_text() == "keep"


def test_vertical_slice_future_as_of_refused(monkeypatch):
    monkeypatch.setattr(vs, "load_frames", _boom)
    assert vs.main(["--as-of", "2999-01-01T00:00:00Z"]) == 2
    assert vs.main(["--as-of", "not-a-date"]) == 2
