"""Scripts round8 slice A (CLI entry scripts) degenerate audit.

Beyond rounds1-7: dash/blank Path-typed args (``--out -`` minting a
literal ``-`` file/dir, ``--export ""`` meaning the cwd), wrapper
delegates' exit codes discarded, mt5 ignored-flag conflicts and
ambiguous date respellings (slash/compact/PM/offset windows),
duplicate candidate objects (distinct ids, same signal) inflating
trade counts toward verdict bars, pq_variants measuring shuffled
frames, risk_calibration printing its historical recommendation
over any book, risk_sizing exports with no/mixed-offset/future
time, fresh _check_frame accepting empty frames and mutating the
caller's frame, telegram token partial-echo via truncate-then-
redact.  Scratch only; downstream measurement is booby-trapped so
a RED run never starts a real run.
"""
from __future__ import annotations

import csv
import importlib
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))


def _mod(name):
    return importlib.import_module(name)


def _boom(*a, **k):
    raise AssertionError("measurement started")


def _trap(mod, monkeypatch, *attrs):
    for attr in attrs:
        if hasattr(mod, attr):
            monkeypatch.setattr(mod, attr, _boom)


# ---------------------------------------------------------------- dash/blank
@pytest.mark.parametrize("modname,argv,traps", [
    ("forecast", ["--out", " "], ("run",)),
    ("forecast", ["--out", "-"], ("run",)),
    ("forecast_horizons", ["--out", " "], ("run_horizons",)),
    ("forecast_horizons", ["--out=-"], ("run_horizons",)),
    ("train_forecast", ["--out", " "], ("load_gold_h1",)),
    ("train_forecast", ["--out", "-"], ("load_gold_h1",)),
    ("forecast_fresh_gate", ["--out", " "], ("load_frames",)),
    ("forecast_fresh_gate", ["--out", "-"], ("load_frames",)),
    ("forecast_fresh_pipeline", ["--export", ""], ("load_frames",)),
    ("forecast_fresh_pipeline", ["--export", "-"], ("load_frames",)),
    ("measure_evidence", ["--m5", "-", "--m15", "x.csv"], ("_load",)),
    ("measure_evidence", ["--m5", " ", "--m15", "x.csv"], ("_load",)),
    ("measure_evidence",
     ["--m5", "a.csv", "--m15", "b.csv", "--out", "-"], ("_load",)),
    ("playbook_quality_audit", ["--out", "-"], ()),
    ("measure_context_maps", ["--out", "-"], ("load_gold_h1",)),
    ("backtest_range_zones", ["--out", "-"], ()),
    ("backtest_full_engine", ["--out", "-"], ()),
    ("vertical_slice", ["--out-dir", "-"], ("load_frames",)),
    ("vertical_slice", ["--m1-dir", "-"], ("load_frames",)),
    ("validate_qm_d1", ["--csv", "-"], ("load_native_d1",)),
    ("risk_sizing_sim", ["--export", "-"], ("r_stream",)),
])
def test_dash_blank_path_never_mints_literal(
        modname, argv, traps, monkeypatch, tmp_path):
    mod = _mod(modname)
    monkeypatch.chdir(tmp_path)
    _trap(mod, monkeypatch, *traps)
    obd = getattr(mod, "obd", None)
    if obd is not None:
        monkeypatch.setattr(obd, "load", _boom)
    if hasattr(mod, "missing_backtest_data"):
        monkeypatch.setattr(mod, "missing_backtest_data",
                            lambda *a, **k: ["x"])
    bt = getattr(mod, "bt_full", None)
    if bt is not None:
        monkeypatch.setattr(bt, "missing_backtest_data",
                            lambda *a, **k: ["x"])
        monkeypatch.setattr(bt, "_load_csv", _boom)
    rc = mod.main(argv)
    assert rc == 2, (modname, argv, rc)
    assert not (tmp_path / "-").exists()
    assert not (tmp_path / " ").exists()


def test_fresh_pipeline_blank_dash_out_refused(
        monkeypatch, tmp_path):
    mod = _mod("forecast_fresh_pipeline")
    monkeypatch.chdir(tmp_path)
    _trap(mod, monkeypatch, "load_frames")
    for bad in (" ", "-", ""):
        rc = mod.main(["--export", str(tmp_path), "--out", bad])
        assert rc == 2, bad
    assert not (tmp_path / "-").exists()


def test_evaluation_json_dash_not_written(monkeypatch, tmp_path):
    mod = _mod("evaluation_report")
    monkeypatch.chdir(tmp_path)
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    rc = mod.main([str(journal), "--json", "-"])
    assert rc != 0
    assert not (tmp_path / "-").exists()


@pytest.mark.parametrize("modname", ["gate_evaluation", "acceptance"])
def test_path_arg_dash_refused(modname, monkeypatch, tmp_path):
    mod = _mod(modname)
    monkeypatch.chdir(tmp_path)
    if hasattr(mod, "_load_m1"):
        monkeypatch.setattr(mod, "_load_m1", lambda *a, **k: None)
    _trap(mod, monkeypatch, "run_acceptance_cycle")
    with pytest.raises(SystemExit) as exc:
        mod.main(["--out", "-"])
    assert exc.value.code == 2
    assert not (tmp_path / "-").exists()


@pytest.mark.parametrize("modname", ["validate_forecast",
                                     "validate_judgment"])
def test_validate_dash_journal_and_out_refused(
        modname, monkeypatch, tmp_path):
    mod = _mod(modname)
    monkeypatch.chdir(tmp_path)
    _trap(mod, monkeypatch, "read_journal")
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    assert mod.main(["--journal", str(journal),
                     "--out", "-"]) == 2
    assert mod.main(["--journal", "-"]) == 2
    assert not (tmp_path / "-").exists()


def test_composed_cli_forecast_dash_out(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "forecast.py"),
         "--out", "-"],
        cwd=tmp_path, capture_output=True, text=True,
        timeout=60, check=False)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert not (tmp_path / "-").exists()


# ---------------------------------------------------------------- wrappers
@pytest.mark.parametrize("modname", [
    "backtest", "backtest2", "backtest3", "backtest35",
    "backtest4", "backtest5", "backtest_aoc"])
def test_wrapper_propagates_delegate_exit_code(
        modname, monkeypatch, tmp_path):
    mod = _mod(modname)
    monkeypatch.setattr(mod, "OUT", tmp_path / "REPORT.md")
    monkeypatch.setattr(mod, "_delegate", lambda argv: 7)
    assert mod._main([]) == 7
    monkeypatch.setattr(mod, "_delegate", lambda argv: "junk")
    assert mod._main([]) == 2
    monkeypatch.setattr(mod, "_delegate", lambda argv: None)
    assert mod._main([]) == 0


# ---------------------------------------------------------------- mt5 flags/dates
@pytest.mark.parametrize("argv", [
    ["--coverage", "--no-telegram"],
    ["--fetch-only", "--no-telegram"],
    ["--no-telegram", "--telegram-chat", "12345"],
    ["--out", "-", "--fetch-only"],
    ["--cache-dir", "-", "--fetch-only"],
    ["--terminal-path", "-", "--fetch-only"],
    ["--start", "01/02/2026", "--end", "2026-03-01", "--fetch-only"],
    ["--start", "20260101", "--end", "20260301", "--fetch-only"],
    ["--start", "2026-01-01 12:00 PM", "--end", "2026-03-01",
     "--fetch-only"],
    ["--start", "2026-01-01T00:00:00+14:00",
     "--end", "2026-03-01", "--fetch-only"],
])
def test_mt5_ignored_flags_and_respelled_dates_refused(
        argv, monkeypatch, tmp_path):
    mod = _mod("backtest_mt5_full")
    monkeypatch.chdir(tmp_path)
    _trap(mod, monkeypatch, "_ensure_data", "_print_coverage")
    assert mod.main(argv) == 2
    assert not (tmp_path / "-").exists()


@pytest.mark.parametrize("bad", [
    "2026-09-16 08:15 PM", "2026-09-16T08:15:00+14:00",
    "09/16/2026", "20260916", "2026-09-16T08:15:00.999999999"])
def test_vertical_as_of_respellings_refused(
        bad, monkeypatch, tmp_path):
    mod = _mod("vertical_slice")
    monkeypatch.chdir(tmp_path)
    _trap(mod, monkeypatch, "load_frames")
    assert mod.main(["--as-of", bad]) == 2


# ---------------------------------------------------------------- duplicates
def _cand(idx=10, direction=1, r=1.0):
    return NS(signal_index=idx, direction=direction,
              entry_index=idx, base_score=10.0, r_net=r,
              context={"tags": []},
              outcome=NS(r_net=r, exit_reason="tp", exit_index=idx + 1,
                         signal=NS(index=idx, direction=direction,
                                   entry_ref=4000.0, entry_zone=None,
                                   broker_stop=3990.0,
                                   invalidation=3990.0,
                                   targets=[4030.0], atr=10.0)))


def _frame(n=600, start="2025-01-01", freq="h"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.5, "volume": 1.0}, index=idx)


def test_validate_new_duplicate_candidates_counted_once(
        monkeypatch, capsys):
    mod = _mod("validate_new_playbooks")
    monkeypatch.setattr(mod, "load", lambda: _frame(600))

    class FakePB:
        name = "fake_pb"

        def candidates(self, ctx):
            return [_cand() for _ in range(40)]

    monkeypatch.setattr(mod, "PLAYBOOKS", [FakePB])
    mod.main([])
    out = capsys.readouterr().out
    assert "fake_pb: trades=1 " in out
    assert "clears the historical bar: ['fake_pb']" not in out


def test_validate_qm_duplicate_candidates_counted_once(monkeypatch):
    mod = _mod("validate_qm_d1")

    class FakeQM:
        def candidates(self, ctx):
            return [_cand() for _ in range(40)]

    monkeypatch.setattr(mod, "QMD1Playbook", FakeQM)
    s = mod.report("TEST", _frame(100, freq="D"))
    assert s["trades"] == 1


def test_pq_audit_duplicate_candidates_counted_once():
    mod = _mod("playbook_quality_audit")

    class FakePB:
        live_threshold = 0.0

        def candidates(self, ctx):
            return [_cand() for _ in range(40)]

        def check_context(self, cand, ctx):
            return True, ""

    spec = NS(name="fake", native_tf="M15", trigger_tf=None,
              playbook_class=FakePB)
    frames = {tf: _frame(50) for tf in ("M5", "M15", "H1", "H4", "D1")}
    states = {tf: [] for tf in frames}
    row = mod._audit_one(spec, frames, states, months=1.0)
    assert row["candidates"] == 1
    assert row["gate_passing"]["n"] == 1


def _pqv_frames(shuffled=False):
    frames = {}
    for tf in ("M15", "H1", "H4", "D1"):
        idx = pd.date_range("2025-01-01", periods=300, freq="h",
                            tz="UTC")
        df = pd.DataFrame(
            {"time": idx, "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.5})
        if shuffled and tf == "H1":
            df = df.iloc[::-1].reset_index(drop=True)
        frames[tf] = df
    return frames


def test_pq_variants_shuffled_and_duplicate_refused(
        monkeypatch, tmp_path):
    mod = _mod("playbook_quality_variants")
    out = tmp_path / "variants.json"
    monkeypatch.setattr(mod, "OUT", out)

    class FakePB:
        live_threshold = 0.0

        def candidates(self, ctx):
            return [_cand() for _ in range(40)]

        def check_context(self, cand, ctx):
            return True, ""

    monkeypatch.setattr(
        mod, "PLAYBOOK_REGISTRY",
        [NS(name="order_block", playbook_class=FakePB)])
    frames = _pqv_frames(shuffled=True)
    monkeypatch.setattr(mod.obd, "load", lambda tf: frames[tf])
    assert mod.main([]) == 3
    assert not out.exists()
    frames = _pqv_frames()
    monkeypatch.setattr(mod.obd, "load", lambda tf: frames[tf])
    assert mod.main([]) == 0
    import json
    data = json.loads(out.read_text())
    assert data["order_block"]["base"]["n"] == 1


# ---------------------------------------------------------------- risk calibration
def test_risk_calibration_duplicate_future_index_refused(
        monkeypatch):
    mod = _mod("risk_calibration")
    _trap(mod, monkeypatch, "load_peers")
    dup = _frame(10)
    dup.index = pd.DatetimeIndex([dup.index[0]] * 10)
    monkeypatch.setattr(mod, "load_gold_h1", lambda: dup)
    assert mod.main([]) == 3
    future = _frame(10, start="2100-01-01")
    monkeypatch.setattr(mod, "load_gold_h1", lambda: future)
    assert mod.main([]) == 3


def test_risk_calibration_no_recommendation_outside_envelope(
        monkeypatch, capsys):
    mod = _mod("risk_calibration")
    monkeypatch.setattr(mod, "load_gold_h1", lambda: _frame(200))
    monkeypatch.setattr(mod, "load_peers", list)
    monkeypatch.setattr(mod, "read_and_featurize",
                        lambda df, peers: [])
    outcomes = [NS(r_net=(-5.0 if i % 2 else 1.0), exit_index=i)
                for i in range(40)]

    class FakePB:
        live_threshold = 0.0

        def candidates(self, ctx):
            return [NS(base_score=10.0, outcome=o) for o in outcomes]

    monkeypatch.setattr(mod, "SweepReversalPlaybook", FakePB)
    def greedy(outs, th):
        return list(outs)

    monkeypatch.setattr(mod.ConfluenceEngine, "_greedy",
                        staticmethod(greedy))
    monkeypatch.setattr(mod, "book_metrics",
                        lambda book, years: {"max_dd_pct": 90.0})
    rc = mod.main([])
    out = capsys.readouterr().out
    assert rc == 3
    assert "max_drawdown_pct" not in out


# ---------------------------------------------------------------- risk sizing export
def _write_export(path, *, time_col=True, times=None, dup_close=False,
                  bad_ohlc=False):
    rows = []
    base = pd.date_range("2025-01-01", periods=300, freq="15min",
                         tz="UTC")
    for i in range(300):
        stamp = times[i] if times else base[i].isoformat()
        row = {"open": 100.0 + i * 0.01, "high": 101.0 + i * 0.01,
               "low": 99.0 + i * 0.01, "close": 100.5 + i * 0.01}
        if bad_ohlc and i == 250:
            row["close"] = 500.0
        if time_col:
            row = {"time": stamp, **row}
        rows.append(row)
    fields = list(rows[0])
    if dup_close:
        fields = fields + ["close"]
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields,
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def test_risk_sizing_export_degenerates_refused(tmp_path):
    mod = _mod("risk_sizing_sim")
    valid = _write_export(tmp_path / "valid.csv")
    assert len(mod.r_stream(valid)) > 0
    cases = [
        _write_export(tmp_path / "notime.csv", time_col=False),
        _write_export(tmp_path / "dup.csv", dup_close=True),
        _write_export(tmp_path / "bad.csv", bad_ohlc=True),
        _write_export(tmp_path / "future.csv", times=[
            pd.Timestamp("2100-01-01", tz="UTC")
            .isoformat()] * 300),
    ]
    # Mixed offsets: lexicographically increasing, instant decreasing.
    # Wall clock keeps rising; the +14:00 suffix on the second
    # half puts its instants 14h behind the first half.
    mixed = [f"2025-01-01T{i // 60:02d}:{i % 60:02d}:00+00:00"
             if i < 150 else
             f"2025-01-01T{i // 60:02d}:{i % 60:02d}:00+14:00"
             for i in range(300)]
    cases.append(_write_export(tmp_path / "mixed.csv", times=mixed))
    link = tmp_path / "link.csv"
    link.symlink_to(valid)
    cases.append(link)
    for path in cases:
        with pytest.raises(ValueError):
            mod.r_stream(path)


# ---------------------------------------------------------------- fresh frames / CoW
@pytest.mark.parametrize("modname", ["forecast_fresh_gate",
                                     "forecast_fresh_pipeline"])
def test_fresh_check_frame_empty_and_no_caller_mutation(modname):
    mod = _mod(modname)
    empty = pd.DataFrame(
        {"open": [], "high": [], "low": [], "close": [],
         "volume": []},
        index=pd.DatetimeIndex([], tz="UTC"))
    with pytest.raises(ValueError):
        mod._check_frame(empty, "empty")
    parent = pd.DataFrame(
        {"open": [100, 101], "high": [102, 103], "low": [99, 100],
         "close": [101, 102], "volume": [1, 1]},
        index=pd.date_range("2025-01-01", periods=2, freq="h",
                            tz="UTC"))
    with pd.option_context("mode.copy_on_write", True):
        child = parent.iloc[:2]
        checked = mod._check_frame(child, "slice")
    assert checked is not child
    assert parent["open"].dtype.kind == "i"
    assert checked["open"].dtype.kind == "f"


def test_measure_evidence_load_empty_refused(tmp_path):
    mod = _mod("measure_evidence")
    path = tmp_path / "empty.csv"
    path.write_text("ts,open,high,low,close\n")
    with pytest.raises(ValueError):
        mod._load(path)


def test_resample_under_copy_on_write():
    mod = _mod("backtest_full_engine")
    frame = _frame(48)
    with pd.option_context("mode.copy_on_write", True):
        h4 = mod._resample(frame.iloc[:48], "H4")
    assert len(h4) == 12
    assert "real_volume" not in frame.columns


# ---------------------------------------------------------------- secret echo
def test_telegram_token_never_partially_echoed(monkeypatch):
    mod = _mod("backtest_full_engine")
    token = "123456:SECRET-TOKEN-VALUE-abcdefghij"

    class BadOpener:
        def open(self, req, timeout=None):
            raise RuntimeError("x" * 190 + token)

    ok, detail = mod._telegram_post(
        token, "sendMessage", json_payload={}, opener=BadOpener())
    assert not ok
    assert token[:16] not in detail
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", "999")

    def boom(*a, **k):
        raise RuntimeError(f"failed for {token}")

    monkeypatch.setattr(mod, "send_telegram_text", boom)
    result = mod.notify_telegram({"window": {}}, "/tmp")
    assert token not in result
    assert token[:16] not in result


def test_mt5_telegram_summary_error_withholds_payload(monkeypatch):
    mod = _mod("backtest_mt5_full")
    import subprocess as sp

    def boom(*a, **k):
        raise RuntimeError("chat=424242 text=SECRET-REPORT-BODY")

    monkeypatch.setattr(sp, "run", boom)
    result = mod.send_telegram_summary(
        "SECRET-REPORT-BODY", chat_id="424242", tg_call="/bin/true")
    assert result["sent"] is False
    assert "SECRET-REPORT-BODY" not in result["error"]
    assert "424242" not in result["error"]


# ---------------------------------------------------------------- valid still works
def test_valid_inputs_still_measure(tmp_path):
    mod = _mod("evaluation_report")
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    out = tmp_path / "snap.json"
    rc = mod.main([str(journal), "--json", str(out)])
    assert rc == 3  # zero evaluated: inconclusive, snapshot written
    assert out.is_file()
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    assert len(PLAYBOOK_REGISTRY) == 139
    assert os.path.isdir(REPO / "scripts")
