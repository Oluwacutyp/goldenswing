"""Data round7 slice C: export degenerate shapes fail closed.

Lying subclasses export their stored value or nothing, respelled
duplicate keys/columns/playbooks are one thing, secret-named
material never rides a ZIP/manifest/report/training row, future
or foreign-symbol rows are not gold history, epsilon magnitudes
are not measurements, and manifest counts match the members.
"""
from __future__ import annotations

import json
import os
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts.commands import (
    CommandContext,
    build_zip_bundle,
    format_backtest_report,
)
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import mt5_commands as M
from goldenswing.execution import reporting as R
from goldenswing.execution.learning import export_training_data
from goldenswing.modes import report as modes_report
from goldenswing.research.harness.mt5_export import (
    load_mt5_export,
    samples_from_candidates,
)

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
SECRET = "SECRET123"


class LyingFloat(float):
    def __float__(self):
        return 2.0


class LyingStr(str):
    def __str__(self):
        return "honest_pb"


# ------------------------------------------------------- backtest export
def test_backtest_lying_values_export_stored_truth(tmp_path):
    s = BE.summarize([{"r_net": LyingFloat(-5.0),
                       "pnl": LyingFloat(-50.0)}])
    assert s["total_r"] == -5.0 and s["win_rate_pct"] == 0.0
    path, _ = BE.write_report(
        [{"r_net": -1.0, "pnl": -1.0,
          "playbook": LyingStr("evil_pb")}], tmp_path / "r.md")
    text = path.read_text()
    assert "evil_pb" in text and "honest_pb" not in text


def test_backtest_secret_future_foreign_respelled_refused(tmp_path):
    for row in ({"r_net": 1.0, "api_key": SECRET},
                {"r_net": 1.0, "nested": {"token": SECRET}},
                {"r_net": 1.0, "closed_ts": "2099-01-01T00:00:00Z"},
                {"r_net": 1.0, "symbol": "EURUSD"},
                {"r_net": 1.0, "r_net ": -9.0},
                {"r_net": 5e-324},
                {"r_net": 1.0, "alert_id": [1]}):
        with pytest.raises(ValueError):
            BE.write_report([row], tmp_path / "r.md")
    assert not (tmp_path / "r.md").exists()


def test_backtest_aliasing_and_hardlink_fifo_targets(tmp_path):
    nested = {"x": 1.0}
    path, _ = BE.write_report(
        [{"r_net": LyingFloat(1.0), "pnl": 1.0, "nested": nested}],
        tmp_path / "a.md")
    nested["x"] = 999.0
    assert "999" not in path.read_text()
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM")
    os.link(victim, tmp_path / "hl.md")
    with pytest.raises(ValueError):
        BE.write_report([{"r_net": 1.0}], tmp_path / "hl.md")
    os.mkfifo(tmp_path / "fifo.md")
    with pytest.raises(ValueError):
        BE.write_report([{"r_net": 1.0}], tmp_path / "fifo.md")
    assert victim.read_text() == "VICTIM"


# ------------------------------------------------------------ mt5_export
HDR = "time,open,high,low,close,volume,real_volume,spread\n"
ROW = "2026-12-09 00:00:00+00:00,3780,3781,3779,3780.5,10,0,240\n"


def test_load_mt5_export_foreign_epsilon_respelled(tmp_path):
    (tmp_path / "mt5-M1-EURUSD.csv").write_text(HDR + ROW)
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "M1")
    (tmp_path / "mt5-M1-EURUSD.csv").unlink()
    (tmp_path / "mt5-M1-XAUUSDm.csv").write_text(
        HDR + "2026-12-09 00:00:00+00:00,1e-300,1e-300,1e-300,"
              "1e-300,0.5,0,0.5\n")
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "M1")
    (tmp_path / "mt5-M1-XAUUSDm.csv").write_text(
        HDR.rstrip("\n") + ",open \n" + ROW.rstrip("\n") + ",=cmd\n")
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "M1")


def test_load_mt5_export_ancestor_symlink_hardlink(tmp_path):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    (real / "sub" / "mt5-M1-XAUUSDm.csv").write_text(HDR + ROW)
    os.symlink(real, tmp_path / "link")
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path / "link" / "sub", "M1")
    exp = tmp_path / "exp"
    exp.mkdir()
    os.link(real / "sub" / "mt5-M1-XAUUSDm.csv",
            exp / "mt5-M1-XAUUSDm.csv")
    with pytest.raises(ValueError):
        load_mt5_export(exp, "M1")


def _cand(pb, entry=3780.0, inv=3779.0, reason="tp"):
    sig = NS(direction=1, entry_ref=entry, invalidation=inv, index=0)
    out = NS(signal=sig, entry_index=1, exit_index=2, r_net=1.0,
             exit_reason=reason)
    return NS(outcome=out, playbook=pb)


def _bars(symbol=None):
    idx = pd.date_range("2026-12-09", periods=3, freq="min", tz="UTC")
    bars = pd.DataFrame({"open": [3780.0] * 3,
                         "spread_usd": [0.24] * 3}, index=idx)
    if symbol:
        bars.attrs["symbol"] = symbol
    return bars


def test_samples_foreign_epsilon_respelled_secret():
    samples, skipped = samples_from_candidates(
        [_cand("pb")], _bars("EURUSD"))
    assert samples == [] and skipped == 1
    samples, _ = samples_from_candidates(
        [_cand("pb"), _cand(" pb ")], _bars("XAUUSDm"))
    assert len(samples) == 1
    samples, skipped = samples_from_candidates(
        [_cand("pb", inv=3780.0 - 1e-12)], _bars())
    assert samples == [] and skipped == 1
    samples, _ = samples_from_candidates(
        [_cand("pb", reason=f"token={SECRET}")], _bars())
    assert SECRET not in samples[0].exit_reason


# --------------------------------------------------------- mt5_commands
TFM = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60,
       "H4": 240, "D1": 1440}


def _bars_for(tf, start, end, base=3780.0):
    mins = TFM[tf]
    idx = pd.date_range(start, end - timedelta(minutes=mins),
                        freq=f"{mins}min", tz="UTC")
    p = [base + i * 0.01 for i in range(len(idx))]
    return pd.DataFrame(
        {"open": p, "high": [x + 0.15 for x in p],
         "low": [x - 0.10 for x in p],
         "close": [x + 0.05 for x in p], "volume": 100,
         "real_volume": 0, "spread": 30}, index=idx)


class Feed:
    def __init__(self, symbol="XAUUSD"):
        self.cfg = NS(symbol=symbol)

    def bars_range(self, tf, start, end):
        return _bars_for(tf, start, end)

    def ticks_range(self, start, end):
        times = pd.date_range(start, end, freq="30s", tz="UTC",
                              inclusive="left")
        return pd.DataFrame({
            "time": times.astype("int64") // 10 ** 9,
            "bid": 3780.0, "ask": 3780.3, "volume": 1, "flags": 0})


def test_export_all_foreign_and_lying_symbol_refused(tmp_path):
    frm = datetime(2026, 12, 9, tzinfo=timezone.utc)
    to = datetime(2026, 12, 11, tzinfo=timezone.utc)
    for symbol in ("EURUSD", LyingStr("EURUSD")):
        with pytest.raises(M.ExportAllError):
            M.build_export_all(Feed(symbol), tmp_path / "r",
                               from_dt=frm, to_dt=to, tick_days=1,
                               now=NOW)


def test_validator_epsilon_and_lying_cells():
    idx = pd.date_range("2026-12-09", periods=2, freq="min", tz="UTC")
    frm = datetime(2026, 12, 9, tzinfo=timezone.utc)
    to = datetime(2026, 12, 11, tzinfo=timezone.utc)
    frame = pd.DataFrame(
        {"open": [1e-300] * 2, "high": [1e-300] * 2,
         "low": [1e-300] * 2, "close": [1e-300] * 2,
         "volume": [1] * 2, "real_volume": [0] * 2,
         "spread": [0] * 2}, index=idx)
    with pytest.raises(M.ExportAllError):
        M._export_validate_frame_snapshot(frame, "XAUUSD", "M1",
                                          frm, to, None)
    cols = {c: pd.Series([LyingFloat(3780.0)] * 2, dtype=object,
                         index=idx)
            for c in ("open", "high", "low", "close")}
    cols.update({c: pd.Series([10, 10], dtype=object, index=idx)
                 for c in ("volume", "real_volume", "spread")})
    # Stored 3780 is the truth; claimed __float__ 2.0 must not win
    # either way (snapshot carries 3780, never 2.0).
    _last, snap = M._export_validate_frame_snapshot(
        pd.DataFrame(cols, index=idx), "XAUUSD", "M1", frm, to, None)
    assert snap["open"].tolist() == [3780.0, 3780.0]


def test_export_all_composed_honest_counts_match_members(tmp_path):
    frm = datetime(2026, 12, 9, tzinfo=timezone.utc)
    to = datetime(2026, 12, 11, tzinfo=timezone.utc)
    zip_path, manifest = M.build_export_all(
        Feed("XAUUSDm"), tmp_path / "r", from_dt=frm, to_dt=to,
        tick_days=1, now=NOW)
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert len(names) == len(set(names))
        inside = json.loads(zf.read("manifest.json"))
        assert inside["symbol"] == "XAUUSDm"
        for detail in inside["bar_detail"].values():
            lines = zf.read(detail["file"]).decode().count("\n") - 1
            assert lines == detail["count"]
        tick = inside["tick_detail"]
        lines = zf.read(tick["file"]).decode().count("\n") - 1
        assert lines == tick["count"] == inside["ticks"]
        assert tick["first"] <= tick["last"]
    assert manifest["ticks"] == inside["ticks"]


# -------------------------------------------------------- alerts export
def test_bundle_secret_member_and_manifest_refused(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "journal.jsonl").write_text('{"type":"note"}\n')
    (data / ".env").write_text(f"TOKEN={SECRET}\n")
    with pytest.raises(ValueError):
        build_zip_bundle(
            out_dir=tmp_path / "out", zip_prefix="p",
            files=[data / "journal.jsonl"], data_dir=data,
            manifest_base={"token": SECRET},
            results_md_fn=lambda m: "# hi")
    with pytest.raises(ValueError):
        build_zip_bundle(
            out_dir=tmp_path / "out", zip_prefix="p",
            files=[data / "journal.jsonl"], data_dir=data,
            manifest_base={1: "a", "1": "b"},
            results_md_fn=lambda m: "# hi")
    zip_path, manifest = build_zip_bundle(
        out_dir=tmp_path / "out", zip_prefix="p",
        files=[data / "journal.jsonl", data / ".env"], data_dir=data,
        manifest_base={}, results_md_fn=lambda m: "# hi")
    with zipfile.ZipFile(zip_path) as zf:
        assert ".env" not in zf.namelist()
        assert SECRET not in zf.read("manifest.json").decode()
    assert any(s["arcname"] == ".env" for s in manifest["skipped"])


def test_bundle_member_swap_between_plan_and_write_refused(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    journal = data / "journal.jsonl"
    journal.write_text('{"type":"note"}\n')
    secret = tmp_path / "secret.jsonl"
    secret.write_text(f'{{"token":"{SECRET}"}}\n')

    class Swap:
        def __deepcopy__(self, memo):
            os.replace(secret, journal)
            return "swapped"

    with pytest.raises((ValueError, TypeError)):
        build_zip_bundle(
            out_dir=tmp_path / "out", zip_prefix="p",
            files=[journal], data_dir=data,
            manifest_base={"x": Swap()},
            results_md_fn=lambda m: "# hi")


def test_harvest_feed_secret_never_packed(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "journal.jsonl").write_text('{"type":"note"}\n')
    ctx = CommandContext(
        journal_path=data / "journal.jsonl",
        reports_dir=tmp_path / "out",
        feed_status={"ok": True, "token": SECRET})
    zip_path, _manifest = C.build_harvest_bundle(ctx, "journal")
    with zipfile.ZipFile(zip_path) as zf:
        assert SECRET not in zf.read("manifest.json").decode()
        assert SECRET not in zf.read("RESULTS.md").decode()


def test_slice_gzip_db_symlink_hardlink_future(tmp_path):
    secret = tmp_path / "secret.jsonl"
    secret.write_text(
        '{"ts":"2099-01-01T00:00:00Z","type":"note"}\n'
        '{"ts":"2026-01-01T00:00:00Z","type":"note"}\n')
    os.symlink(secret, tmp_path / "link.jsonl")
    assert C.write_journal_slice(
        tmp_path / "link.jsonl", tmp_path / "s.jsonl", 10000) is None
    os.link(secret, tmp_path / "hl.jsonl")
    assert C.write_journal_slice(
        tmp_path / "hl.jsonl", tmp_path / "s.jsonl", 10000) is None
    assert C.write_journal_slice(
        secret, tmp_path / "s.jsonl", 10000) is None
    with pytest.raises(ValueError):
        C._gzip_journal(tmp_path / "hl.jsonl", tmp_path / "j.gz")
    parent = tmp_path / "parent"
    parent.mkdir()
    (parent / "journal.jsonl").write_text('{"x":1}\n')
    os.symlink(parent, tmp_path / "plink")
    ctx = CommandContext(
        journal_path=tmp_path / "plink" / "journal.jsonl",
        reports_dir=tmp_path / "out")
    res = C.journal_db_result(ctx, not_found_text="nf",
                              caption_prefix="db")
    assert res.document is None and "refused" in res.text


def test_format_backtest_report_secret_future_parts():
    report = {
        "window": {"start": "2026-01-01", "end_open": "2099-01-01",
                   "ticks": 10},
        "trades": {"closed": 4, "open_at_end": 0, "win_rate": 0.5,
                   "total_r": 1.5, "total_dollar": 150.0,
                   "profit_factor": 2.0, "max_drawdown_r": 1.0,
                   "avg_r": 0.375},
        "per_playbook": {"pb": {"trades": 1, "total_r": 1.5}},
        "token": SECRET, "a": 1, "a ": 2}
    summary, md = format_backtest_report(
        report, days=30, playbook=None, d1_stale=False)
    assert SECRET not in md and "2099" not in summary
    assert "do not reconcile" in summary


def test_export_handlers_refuse_junk_args(tmp_path):
    ctx = CommandContext(reports_dir=tmp_path)
    assert "usage" in C._backtest_export(ctx, ["junk"]).text
    assert "usage" in C._harvest(ctx, ["journal", "junk"]).text
    data = tmp_path / "data"
    data.mkdir()
    (data / "journal.jsonl").write_text('{"type":"note"}\n')
    ctx = CommandContext(journal_path=data / "journal.jsonl",
                         reports_dir=tmp_path / "out")
    assert "usage" in C._statebundle(ctx, ["junk"]).text


# -------------------------------------------------------------- reporting
def test_reporting_lying_future_secret():
    text = R.render_recap_markdown(
        [{"r_net": LyingFloat(-5.0), "pnl_money": -50.0,
          "playbook": f"token={SECRET}", "direction": 1,
          "closed_ts": "2026-12-09T00:00:00Z", "reason": "sl"}],
        title="t", window_label="w")
    assert "Losses: 1" in text and SECRET not in text
    future = R.render_recap_markdown(
        [{"r_net": 1.0, "pnl_money": 10.0, "playbook": "pb",
          "direction": 1, "closed_ts": "2099-01-01T00:00:00Z",
          "reason": "tp", "symbol": "EURUSD"}],
        title="t", window_label="w")
    assert "Trades: 1" not in future


def test_measured_oos_respelled_duplicate_and_secret(tmp_path):
    path = tmp_path / "oos.json"
    row = {"playbook": "pb", "oos_trades": 60, "oos_total_r": 5.0,
           "oos_pf": 2.0}
    path.write_text(json.dumps({"rows": [
        row, {**row, "playbook": " pb "},
        {**row, "token": SECRET}]}))
    rows = R.load_measured_oos(path)
    assert len(rows) == 1
    assert SECRET not in json.dumps(rows)


# ------------------------------------------------------------ modes report
def test_modes_strict_secret_respelled_and_argv_abbrev():
    assert modes_report._strict({"token": SECRET}) == {"token": None}
    with pytest.raises(ValueError):
        modes_report._strict({"a": 1, "a ": 2})
    with pytest.raises(SystemExit):
        modes_report.main5(["--refresh"])


# --------------------------------------------------------------- learning
def test_training_secret_foreign_future_fifo(tmp_path):
    recs = [
        {"type": "open", "alert_id": "1",
         "ts": "2026-12-09T00:00:00Z", "instrument": "XAUUSD",
         "features": {"score": 80, "token": SECRET}},
        {"type": "close", "alert_id": "1",
         "ts": "2026-12-09T01:00:00Z", "r_net": 1.0,
         "pnl_money": 10.0}]
    out = tmp_path / "train.jsonl"
    assert export_training_data(recs, out) == 1
    assert SECRET not in out.read_text()
    foreign = [dict(recs[0], instrument="EURUSD"), recs[1]]
    with pytest.raises(ValueError):
        export_training_data(foreign, tmp_path / "f.jsonl")
    future = [recs[0], dict(recs[1], ts="2099-01-01T00:00:00Z")]
    with pytest.raises(ValueError):
        export_training_data(future, tmp_path / "u.jsonl")
    os.mkfifo(tmp_path / "fifo.jsonl")
    with pytest.raises(ValueError):
        export_training_data(recs, tmp_path / "fifo.jsonl")
