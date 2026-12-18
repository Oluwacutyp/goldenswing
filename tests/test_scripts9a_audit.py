"""Scripts round9 slice A (CLI entry/measurement wrappers).

Beyond rounds1-8: type-NAME spoofing (a class literally named
``float``/``int``/``float64`` whose __float__/__int__ claims a
value it does not store passed every ``type(x).__name__ in (...)``
check), delegate exit codes 256/-256 wrapping to shell success,
dash-component paths (``--out -/x.md`` minting a ``-`` dir),
ancestor-symlink/hardlink inputs on the loaders that only refused
the leaf, respelled numeric/date argv (+4, 01, +0.30, date-only
as-of), zero/future/huge/duplicate tick spreads, tz-naive fresh
frames crashing instead of refusing, all-NaN/zero ATR training,
duplicate JSON keys + exact-duplicate layer opens in analyze(),
secret echo via URL userinfo / "password is ..." / journal-record
repr / notify error tail, and threshold dressing (PF 1.096
rendered 1.10 beside the 1.10 bar, TP rate inconsistent with its
own hits/denominator rendered 100%).  Scratch only; downstream
measurement is booby-trapped so a RED run never starts a real run.
"""
from __future__ import annotations

import builtins
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))


def _mod(name):
    return importlib.import_module(name)


def _boom(*a, **k):
    raise AssertionError("measurement started")


# ------------------------------------------------------- type-name spoof
class float(builtins.float):  # the spoof is the point
    """Stored -5.0, claims +2.0 through __float__."""

    def __new__(cls, stored=-5.0, claim=2.0):
        obj = builtins.float.__new__(cls, stored)
        obj._claim = claim
        return obj

    def __float__(self):
        return self._claim


class int(builtins.int):
    """Stored -1/999, claims 1/0 through __int__."""

    def __new__(cls, stored=-1, claim=1):
        obj = builtins.int.__new__(cls, stored)
        obj._claim = claim
        return obj

    def __int__(self):
        return self._claim


class float64(builtins.float):
    def __new__(cls, stored=-5.0, claim=2.0):
        obj = builtins.float.__new__(cls, stored)
        obj._claim = claim
        return obj

    def __float__(self):
        return self._claim


class int64(builtins.int):
    def __new__(cls, stored=-1, claim=1):
        obj = builtins.int.__new__(cls, stored)
        obj._claim = claim
        return obj

    def __int__(self):
        return self._claim


@pytest.mark.parametrize("modname", ["playbook_quality_audit",
                                     "playbook_quality_variants"])
def test_type_name_spoof_never_books(modname):
    mod = _mod(modname)
    clean, nonfinite, _ = mod._finite_rs([float(), float64()])
    assert clean == [] and nonfinite == 2
    assert mod._fin(float()) is None
    assert mod._fin(float64()) is None
    assert mod._dir_ok(int(-1, 1)) is False
    assert mod._dir_ok(int64(-1, 1)) is False
    assert mod._idx_ok(int(999, 0), 10) is False
    # Real numpy scalars still measure.
    assert mod._fin(np.float64(2.5)) == 2.5
    assert mod._dir_ok(np.int64(-1)) is True


def test_type_name_spoof_other_copies():
    mc = _mod("measure_context_maps")
    assert mc._overall_avg_r([NS(r_net=float())]) is None
    ge = _mod("gate_evaluation")
    assert ge._ece([0.5, 0.5], [0, 1], n_bins=int(9999, 10)) is None
    assert ge._ece([0.5, 0.5], [0, 1], n_bins=10) == 0.0
    bfe = _mod("backtest_full_engine")
    assert bfe._json_safe(float64()) is None
    assert bfe._json_safe(int64()) is None
    assert bfe._json_safe(np.float64(2.5)) == 2.5
    me = _mod("measure_evidence")
    empty = pd.DataFrame({"open": [], "high": [], "low": [],
                          "close": []})
    with pytest.raises(ValueError):
        me.measure(empty, empty, window=10, step=1,
                   horizon_bars=1, spread=float(5.0, 0.3))


def test_json_safe_key_collision_and_secret_key():
    bfe = _mod("backtest_full_engine")
    out = bfe._json_safe({("a" * 129 + "1"): 1, ("a" * 129 + "2"): 2})
    # Truncation must not silently merge two claims into one key
    # carrying the second value.
    assert list(out.values()) == [1]
    out = bfe._json_safe({"api_key": "SECRETVALUE999", "trades": 3})
    assert "SECRETVALUE999" not in json.dumps(out)


# ------------------------------------------------------- wrapper exit codes
@pytest.mark.parametrize("modname", [
    "backtest", "backtest2", "backtest3", "backtest35",
    "backtest4", "backtest5", "backtest_aoc"])
@pytest.mark.parametrize("rc", [256, -256, 999, -1])
def test_wrapper_exit_code_never_wraps_to_success(
        modname, rc, monkeypatch, tmp_path):
    mod = _mod(modname)
    monkeypatch.setattr(mod, "OUT", tmp_path / "REPORT.md")
    monkeypatch.setattr(mod, "_delegate", lambda argv: rc)
    assert mod._main([]) == 2
    monkeypatch.setattr(mod, "_delegate", lambda argv: 7)
    assert mod._main([]) == 7


def test_wrapper_out_ancestor_symlink_refused(monkeypatch, tmp_path):
    mod = _mod("backtest")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(mod, "OUT", link / "REPORT.md")
    monkeypatch.setattr(mod, "_delegate", _boom)
    assert mod._main([]) == 2


# ------------------------------------------------------- dash-component paths
@pytest.mark.parametrize("modname,traps", [
    ("forecast", ("run",)),
    ("forecast_horizons", ("run_horizons",)),
    ("train_forecast", ("load_gold_h1",)),
    ("forecast_fresh_gate", ("load_frames",)),
])
def test_dash_component_out_refused(modname, traps, monkeypatch,
                                    tmp_path):
    mod = _mod(modname)
    monkeypatch.chdir(tmp_path)
    for trap in traps:
        monkeypatch.setattr(mod, trap, _boom)
    assert mod.main(["--out=-/x.md"]) == 2
    assert not (tmp_path / "-").exists()


def test_composed_cli_dash_component(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "forecast.py"),
         "--out=-/x.md"],
        cwd=tmp_path, capture_output=True, text=True,
        timeout=60, check=False)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert not (tmp_path / "-").exists()


# ------------------------------------------------------- acceptance
def test_acceptance_m1_symlink_and_out_inside_m1(
        monkeypatch, tmp_path):
    mod = _mod("acceptance")
    real = tmp_path / "real"
    real.mkdir()
    (real / "x.csv").write_text("data")
    link = tmp_path / "m1link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(mod, "run_acceptance_cycle", _boom)
    assert mod.main(["--m1-dir", str(link),
                     "--work-dir", str(tmp_path / "work"),
                     "--out", str(tmp_path / "v.json")]) == 2
    assert mod.main(["--m1-dir", str(real),
                     "--work-dir", str(tmp_path / "work2"),
                     "--out", str(real / "x.csv")]) == 2
    assert (real / "x.csv").read_text() == "data"


def test_acceptance_future_as_of_never_passes():
    mod = _mod("acceptance")
    checks = {k: {"ok": True, "detail": "ok"}
              for k in mod.REQUIRED_CHECKS}
    base = {"verdict": "PASS", "run_id": "r1", "commit": "abc",
            "dirty_tree": False, "checks": checks}
    for bad in ("2100-01-01", "2026-13-40"):
        verdict, _ = mod._derive_verdict({**base, "as_of": bad})
        assert verdict == "FAIL", bad
    verdict, _ = mod._derive_verdict(
        {**base, "as_of": "2026-09-09 20:40:00+00:00"})
    assert verdict == "PASS"


def test_acceptance_secret_shapes_redacted():
    mod = _mod("acceptance")
    for text in ("see https://user:SECRET-PASS-999@example.com/x",
                 "password is hunter2secret999",
                 "api_key is SECRETVALUE999"):
        out = mod._one_line(text)
        assert "SECRET" not in out and "hunter2" not in out, text
        out2 = mod._redact({"detail": text})["detail"]
        assert "SECRET" not in out2 and "hunter2" not in out2


# ------------------------------------------------------- gate tick spreads
def test_gate_tick_spreads_degenerate_rows_dropped(tmp_path):
    mod = _mod("gate_evaluation")
    path = tmp_path / "ticks.csv"
    rows = ["time,spread"]
    rows += [f"2025-01-01T00:{i:02d}:00+00:00,0.24"
             for i in range(5)]
    rows += ["2100-01-01T00:00:00+00:00,0.24",       # future
             "2025-01-01T02:00:00+00:00,999999"]     # foreign scale
    path.write_text("\n".join(rows) + "\n")
    spreads = mod._load_tick_spreads([path])
    assert len(spreads) == 1
    assert spreads.iloc[0] == pytest.approx(0.24)


def test_gate_tick_duplicate_rows_counted_once(tmp_path):
    mod = _mod("gate_evaluation")
    path = tmp_path / "ticks.csv"
    rows = ["time,spread"] + ["2025-01-01T00:00:00+00:00,10"] * 9
    rows.append("2025-01-01T00:01:00+00:00,0.2")
    path.write_text("\n".join(rows) + "\n")
    spreads = mod._load_tick_spreads([path])
    # One aliased row repeated 9x must not drag the median to 10.
    assert spreads.iloc[0] == pytest.approx(5.1)


def test_gate_m1_symlink_and_tick_dir_refused(monkeypatch, tmp_path):
    mod = _mod("gate_evaluation")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(mod, "_load_m1", _boom)
    assert mod.main(["--m1-dir", str(link),
                     "--out", str(tmp_path / "v.json"),
                     "--tick-file", str(tmp_path / "t.csv"),
                     "--bar-spread-file",
                     str(tmp_path / "b.csv")]) == 2
    assert mod.main(["--m1-dir", str(real),
                     "--out", str(tmp_path / "v.json"),
                     "--tick-file", str(real),
                     "--bar-spread-file",
                     str(tmp_path / "b.csv")]) == 2


# ------------------------------------------------------- fresh frames
def _frame(n=10, start="2025-01-01", freq="h", tz="UTC"):
    idx = pd.date_range(start, periods=n, freq=freq, tz=tz)
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.5, "volume": 1.0}, index=idx)


@pytest.mark.parametrize("modname", ["forecast_fresh_gate",
                                     "forecast_fresh_pipeline"])
def test_fresh_frame_naive_and_foreign_scale_refused(modname):
    mod = _mod(modname)
    naive = _frame(3)
    naive.index = naive.index.tz_localize(None)
    with pytest.raises(ValueError):
        mod._check_frame(naive, "naive")
    with pytest.raises(ValueError):
        mod._check_frame(_frame(3) * 1e9, "foreign")
    tiny = _frame(3) * 1e-9
    with pytest.raises(ValueError):
        mod._check_frame(tiny, "epsilon")
    # Caller frame byte-identical under Copy-on-Write.
    parent = _frame(4)
    before = parent.copy(deep=True)
    with pd.option_context("mode.copy_on_write", True):
        checked = mod._check_frame(parent.iloc[:4], "slice")
    pd.testing.assert_frame_equal(parent, before)
    assert checked is not parent


@pytest.mark.parametrize("modname", ["forecast_fresh_gate",
                                     "forecast_fresh_pipeline"])
def test_fresh_json_safe_numeric_dressing(modname):
    mod = _mod(modname)
    out = mod._json_safe({"live_allowed": 1, "auc_up": 1.5,
                          "hit_rate": 999, "n": -5,
                          "blocks_evaluated": True})
    assert out["live_allowed"] is None
    assert out["auc_up"] is None
    assert out["hit_rate"] is None
    assert out["n"] is None
    assert out["blocks_evaluated"] is None
    ok = mod._json_safe({"live_allowed": True, "auc_up": 0.6,
                         "n": 5})
    assert ok == {"live_allowed": True, "auc_up": 0.6, "n": 5}


# ------------------------------------------------------- train forecast
def test_train_atr_degenerate_refused():
    mod = _mod("train_forecast")
    x = np.ones((10, 2))
    for atr in (np.full(10, np.nan), np.zeros(10),
                np.array([1.0] * 9 + [np.nan])):
        with pytest.raises(ValueError):
            mod._validate_features(x, atr, columns=["a", "b"])
    mod._validate_features(x, np.ones(10), columns=["a", "b"])


def test_train_fit_entry_row_mismatch_refused():
    mod = _mod("train_forecast")
    with pytest.raises(ValueError, match="align"):
        mod._fit_entry(_frame(600), np.ones((10, 2)),
                       np.ones(600), 72)


# ------------------------------------------------------- respelled argv
def test_validate_judgment_respelled_horizon_and_journal_alias(
        monkeypatch, tmp_path):
    mod = _mod("validate_judgment")
    real = tmp_path / "real"
    real.mkdir()
    journal = real / "j.jsonl"
    journal.write_text("{}\n")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    hard = tmp_path / "hard.jsonl"
    os.link(journal, hard)
    monkeypatch.setattr(mod, "read_journal", _boom)
    assert mod.main(["--journal", str(link / "j.jsonl")]) == 2
    assert mod.main(["--journal", str(hard)]) == 2
    for bad in ("+4", "01", "4.0"):
        with pytest.raises(SystemExit) as exc:
            mod.main(["--journal", str(journal),
                      "--horizon", bad])
        assert exc.value.code == 2


def test_measure_evidence_respelled_numbers_refused(
        monkeypatch, tmp_path):
    mod = _mod("measure_evidence")
    monkeypatch.setattr(mod, "_load", _boom)
    base = ["--m5", "a.csv", "--m15", "b.csv"]
    for extra in (["--window", "+12"], ["--window", "012"],
                  ["--spread", "+0.30"], ["--spread", ".30"],
                  ["--spread", "3e-1"], ["--spread", "00.30"]):
        assert mod.main(base + extra) == 2, extra


def test_vertical_as_of_respellings_refused(monkeypatch, tmp_path):
    mod = _mod("vertical_slice")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mod, "load_frames", _boom)
    for bad in ("2026-09-16", "2026-09-16 08:15:00Z",
                "2026-09-16T08:15Z", "2026-09-16T08:15:00",
                " 2026-09-16T08:15:00Z "):
        assert mod.main(["--as-of", bad]) == 2, bad


def test_vertical_duplicate_frame_refused(monkeypatch, tmp_path):
    mod = _mod("vertical_slice")
    monkeypatch.chdir(tmp_path)
    dup = _frame(10)
    dup.index = pd.DatetimeIndex([dup.index[0]] * 10)
    monkeypatch.setattr(
        mod, "load_frames",
        lambda as_of, m1_dir=None: {"H1": dup})
    import goldenswing.intelligence.timeframe as tf_mod
    monkeypatch.setattr(tf_mod, "get_timeframe_snapshot", _boom)
    assert mod.main(["--as-of", "2026-09-16T08:15:00Z"]) == 1


# ------------------------------------------------------- loader aliases
def _write_csv(path, header="ts", rows=2, dup_col=False):
    cols = f"{header},open,high,low,close,volume"
    if dup_col:
        cols = f"{header},open,open,high,low,close,volume"
    lines = [cols]
    for i in range(rows):
        stamp = f"2025-01-0{i + 1}T00:00:00+00:00"
        vals = "100,999,101,99,100.5,1" if dup_col \
            else "100,101,99,100.5,1"
        lines.append(f"{stamp},{vals}")
    path.write_text("\n".join(lines) + "\n")
    return path


def test_loader_ancestor_hardlink_dupcol_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    cases = []
    qm = _mod("validate_qm_d1")
    p = _write_csv(real / "d1.csv", header="time")
    hard = tmp_path / "hard.csv"
    os.link(p, hard)
    cases += [(qm.load_native_d1, link / "d1.csv"),
              (qm.load_native_d1, hard),
              (qm.load_native_d1,
               _write_csv(tmp_path / "qdup.csv", header="time",
                          dup_col=True))]
    vc = _mod("validate_candle_confirm")
    p2 = _write_csv(real / "h1.csv")
    hard2 = tmp_path / "hard2.csv"
    os.link(p2, hard2)
    cases += [(vc.load, link / "h1.csv"), (vc.load, hard2),
              (vc.load, _write_csv(tmp_path / "cdup.csv",
                                   dup_col=True))]
    bfe = _mod("backtest_full_engine")
    cases += [(bfe._load_csv, link / "h1.csv"),
              (bfe._load_csv, hard2),
              (bfe._load_csv, _write_csv(tmp_path / "bdup.csv",
                                         dup_col=True))]
    me = _mod("measure_evidence")
    cases += [(me._load, link / "h1.csv"), (me._load, hard2)]
    for fn, path in cases:
        with pytest.raises((ValueError, OSError)):
            fn(path)


def test_loader_numeric_epoch_and_slash_dates_refused(tmp_path):
    bfe = _mod("backtest_full_engine")
    epoch = tmp_path / "epoch.csv"
    epoch.write_text(
        "ts,open,high,low,close,volume\n"
        "1735689600,100,101,99,100.5,1\n"
        "1735693200,100,101,99,100.5,1\n")
    with pytest.raises(ValueError):
        bfe._load_csv(epoch)
    me = _mod("measure_evidence")
    slash = tmp_path / "slash.csv"
    slash.write_text(
        "ts,open,high,low,close\n"
        "01/01/2025,100,101,99,100.5\n"
        "01/02/2025,100,101,99,100.5\n")
    with pytest.raises(ValueError):
        me._load(slash)


def test_resample_shuffled_duplicate_naive_refused():
    bfe = _mod("backtest_full_engine")
    frame = _frame(48)
    dup = frame.copy()
    dup.index = pd.DatetimeIndex([dup.index[0]] * 48)
    with pytest.raises(ValueError):
        bfe._resample(dup, "H4")
    with pytest.raises(ValueError):
        bfe._resample(frame.iloc[::-1], "H4")
    naive = frame.copy()
    naive.index = naive.index.tz_localize(None)
    with pytest.raises(ValueError):
        bfe._resample(naive, "H4")
    before = frame.copy(deep=True)
    with pd.option_context("mode.copy_on_write", True):
        h4 = bfe._resample(frame.iloc[:48], "H4")
    assert len(h4) == 12
    pd.testing.assert_frame_equal(frame, before)


# ------------------------------------------------------- evaluation report
def test_evaluation_journal_symlink_and_secret_and_dressing(
        tmp_path):
    mod = _mod("evaluation_report")
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    link = tmp_path / "link.jsonl"
    link.symlink_to(journal)
    assert mod.main([str(link)]) == 1
    assert "SECRETVALUE999" not in mod._one_line(
        "token=SECRETVALUE999")
    assert "SECRET-PASS-999" not in mod._one_line(
        "https://user:SECRET-PASS-999@example.com/x")
    assert mod._pct(0.995) != "100%"
    assert mod._pct(0.995) == "99.5%"
    assert mod._r(0.00001) != "+0.00R"
    assert mod._r(-0.00001) != "-0.00R"


# ------------------------------------------------------- analyze / notify
def test_analyze_duplicate_keys_and_layer_and_secret(tmp_path):
    mod = _mod("backtest_full_engine")
    journal = tmp_path / "j.jsonl"
    open_row = {"type": "open", "ticket": 1, "direction": 1,
                "entry": 100, "stop": 99, "volume": 0.1,
                "playbook": "pb"}
    close_row = {"type": "close", "ticket": 1, "r_net": 1.0,
                 "pnl_money": 10, "reason": "tp"}
    runner = NS(blocked_stats=dict)
    broker = NS(account=dict)
    frames = {"W1": _frame(2), "MN1": _frame(2)}
    journal.write_text(
        '{"type":"close","type":"open","ticket":1,"direction":1,'
        '"entry":100,"stop":99,"volume":0.1,"playbook":"pb"}\n'
        + json.dumps(close_row) + "\n")
    with pytest.raises(ValueError):
        mod.analyze(journal, runner, {}, frames, broker,
                    [{"mid": 101.0}])
    journal.write_text(json.dumps(open_row) + "\n"
                       + json.dumps(open_row) + "\n"
                       + json.dumps(close_row) + "\n")
    with pytest.raises(ValueError):
        mod.analyze(journal, runner, {}, frames, broker,
                    [{"mid": 101.0}])
    bad = dict(open_row, entry=-1, api_key="SECRETVALUE999")
    with pytest.raises(ValueError) as exc:
        mod._validate_journal([bad])
    assert "SECRETVALUE999" not in str(exc.value)


def test_notify_secret_and_threshold_dressing():
    mod = _mod("backtest_full_engine")
    text = mod.format_notify_message(
        None, "out", error=RuntimeError("token=SECRETVALUE999"),
        error_tail="https://user:SECRET-PASS-999@example.com/x")
    assert "SECRETVALUE999" not in text
    assert "SECRET-PASS-999" not in text
    report = {
        "window": {"start": "s", "end_open": "e", "ticks": 5,
                   "days_requested": 1, "only_playbook": None},
        "trades": {"closed": 10, "open_at_end": 0,
                   "open_at_end_unrealized_r": 0.0,
                   "win_rate": 0.9996, "total_r": 1.0,
                   "total_dollar": 10.0, "avg_r": 0.1,
                   "profit_factor": 1.096, "max_drawdown_r": 1.0},
        "per_playbook": {}}
    text = mod.format_notify_message(report, "out")
    assert "PF `1.10`" not in text
    assert "100.0%" not in text


def test_mt5_summary_tp_inconsistent_and_dressing():
    mod = _mod("backtest_mt5_full")
    report = {
        "trades": {"closed": 10, "open_at_end": 0,
                   "win_rate": 0.999, "profit_factor": 1.096,
                   "avg_r": 0.1, "max_drawdown_r": 1.0,
                   "total_r": 1.0, "total_dollar": 10.0},
        "window": {"start": "s", "end_open": "e", "ticks": 5,
                   "elapsed_s": 1},
        "data_provenance": {},
        "tp_hit_rates": {"tp1": {"hits": 0, "denominator": 10,
                                 "rate": 0.999}},
        "regime_breakdown": {}}
    text = mod.build_telegram_summary(report)
    assert "TP1 0/10 (100%)" not in text
    assert "PF: 1.10" not in text


# ------------------------------------------------------- PF rendering / direction
def _cand(idx=10, direction=1, r=1.0):
    return NS(signal_index=idx, direction=direction,
              entry_index=idx, base_score=10.0, r_net=r,
              context={"tags": []},
              outcome=NS(r_net=r, exit_reason="tp",
                         exit_index=idx + 1,
                         signal=NS(index=idx, direction=direction,
                                   entry_ref=4000.0,
                                   entry_zone=None,
                                   broker_stop=3990.0,
                                   invalidation=3990.0,
                                   targets=[4030.0], atr=10.0)))


def test_validate_new_pf_dressing_and_bool_direction(
        monkeypatch, capsys):
    mod = _mod("validate_new_playbooks")
    monkeypatch.setattr(mod, "load", lambda: _frame(600))

    class FakePB:
        name = "fake_pb"

        def candidates(self, ctx):
            cands = [_cand(idx=i, r=(1.096 if i % 2 else -1.0))
                     for i in range(40)]
            cands += [_cand(idx=100 + i, direction=True, r=5.0)
                      for i in range(10)]
            return cands

    monkeypatch.setattr(mod, "PLAYBOOKS", [FakePB])
    mod.main([])
    out = capsys.readouterr().out
    assert "fake_pb: trades=40 " in out
    assert "PF=1.10" not in out
    assert "clears the historical bar: ['fake_pb']" not in out


def test_candle_row_pf_dressing():
    mod = _mod("validate_candle_confirm")
    row = mod._row("WITH", {"total_trades": 40, "win_rate": 99.96,
                            "total_R": 1.0,
                            "profit_factor": 1.096,
                            "avg_R": 0.1, "max_drawdown_R": 1.0})
    assert "PF=1.10" not in row
    assert "win=100.0%" not in row


def test_range_r_stats_dressing_and_zero():
    mod = _mod("backtest_range_zones")
    stats = mod._r_stats([1.096, -1.0])
    assert stats["profit_factor"] == pytest.approx(1.096)
    assert mod._r_stats([-0.001])["total_r"] == pytest.approx(-0.001)
    zero = mod._r_stats([])
    assert zero["win_rate"] is None
    assert zero["avg_r"] is None
    assert zero["profit_factor"] is None


# ------------------------------------------------------- pq / measure duplicates
def test_pq_audit_junk_candidate_not_counted():
    mod = _mod("playbook_quality_audit")

    class FakePB:
        live_threshold = 0.0

        def candidates(self, ctx):
            return [_cand(idx=999999, direction=True)]

        def check_context(self, cand, ctx):
            return "false", ""

    spec = NS(name="fake", native_tf="M15", trigger_tf=None,
              playbook_class=FakePB)
    frames = {tf: _frame(50) for tf in ("M5", "M15", "H1", "H4",
                                        "D1")}
    states = {tf: [] for tf in frames}
    row = mod._audit_one(spec, frames, states, months=1.0)
    assert row["candidates"] == 0
    assert row["gate_passing"]["n"] == 0
    with pytest.raises(ValueError):
        mod._audit_one(spec, frames, states, months=True)


def test_pq_audit_main_future_nan_frame_refused(monkeypatch):
    mod = _mod("playbook_quality_audit")

    def raw(future=False, nan=False):
        idx = pd.date_range(
            "2100-01-01" if future else "2025-01-01",
            periods=24 * 60, freq="h", tz="UTC")
        df = pd.DataFrame({"time": idx, "open": 100.0,
                           "high": 101.0, "low": 99.0,
                           "close": 100.5})
        if nan:
            df.loc[0, "close"] = np.nan
        return df

    monkeypatch.setattr(mod.MarketReader, "read", _boom)
    for kw in ({"future": True}, {"nan": True}):
        monkeypatch.setattr(mod.obd, "load",
                            lambda tf, kw=kw: raw(**kw))
        assert mod.main([]) == 3


def test_measure_context_duplicate_outcomes_once(monkeypatch):
    mod = _mod("measure_context_maps")

    def cand():
        return NS(base_score=10.0,
                  outcome=NS(r_net=2.0, exit_index=5,
                             signal=NS(index=3, direction=1)))

    class FakePB:
        live_threshold = 0.0

        def candidates(self, ctx):
            return [cand() for _ in range(40)]

    monkeypatch.setattr(
        mod.ConfluenceEngine, "_greedy",
        staticmethod(lambda outs, th: list(outs)))
    outs = mod._book_outcomes(NS(), NS(), FakePB())
    assert len(outs) == 1


def test_measure_context_future_frame_refused(monkeypatch):
    mod = _mod("measure_context_maps")
    monkeypatch.setattr(mod, "load_gold_h1",
                        lambda: _frame(100, start="2100-01-01"))
    monkeypatch.setattr(mod, "read_and_featurize", _boom)
    assert mod.main([]) == 3


def test_pq_variants_entry_zone_and_zero_stop(monkeypatch, tmp_path):
    mod = _mod("playbook_quality_variants")
    out = tmp_path / "variants.json"
    monkeypatch.setattr(mod, "OUT", out)

    def frames():
        result = {}
        for tf in ("M15", "H1", "H4", "D1"):
            idx = pd.date_range("2025-01-01", periods=300,
                                freq="h", tz="UTC")
            result[tf] = pd.DataFrame(
                {"time": idx, "open": 100.0, "high": 101.0,
                 "low": 99.0, "close": 100.5})
        return result

    fr = frames()
    monkeypatch.setattr(mod.obd, "load", lambda tf: fr[tf])

    class ZonePB:
        live_threshold = 0.0

        def candidates(self, ctx):
            cand = _cand()
            cand.outcome.signal.entry_ref = None
            cand.outcome.signal.entry_zone = (3990.0, 4000.0,
                                              4010.0)
            return [cand]

        def check_context(self, cand, ctx):
            return True, ""

    monkeypatch.setattr(
        mod, "PLAYBOOK_REGISTRY",
        [NS(name="order_block", playbook_class=ZonePB)])
    assert mod.main([]) == 3
    assert not out.exists()


# ------------------------------------------------------- valid still works
def test_valid_inputs_still_measure(tmp_path):
    mod = _mod("evaluation_report")
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    assert mod.main([str(journal)]) == 3
    import goldenswing.execution.playbook_registry as reg
    assert len(reg.PLAYBOOK_REGISTRY) == 139
