"""Data round6 slice C: export/report writers fail closed.

Manifests must describe the bytes actually packed, corrupt or
off-grid bars and out-of-window/duplicate ticks never ride an
export as measured history, lying frames cannot validate one
thing and write another, hardlinks/symlinks/FIFOs never redirect
a write or pack a foreign file, oversized bundles refuse before
filling the disk, and impossible summaries never render as fact.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts.commands import (
    CommandContext,
    StateBundleError,
    build_state_bundle,
    build_zip_bundle,
    format_backtest_report,
    journal_db_result,
)
from goldenswing.engine.backtest_export import format_summary, summarize
from goldenswing.execution import mt5_commands as M
from goldenswing.execution.learning import export_training_data
from goldenswing.execution.mt5_commands import (
    ExportAllError,
    build_export_all,
    build_export_fx,
)
from goldenswing.execution.reporting import render_report_markdown
from goldenswing.modes import report as modes_report

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
TFM = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60,
       "H4": 240, "D1": 1440}


def _bars(tf, start, end, mode="good"):
    mins = TFM[tf]
    idx = pd.date_range(start, end - timedelta(minutes=mins),
                        freq=f"{mins}min", tz="UTC")
    if mode == "offgrid":
        idx = idx + pd.Timedelta(minutes=3)
    elif mode == "seconds":
        idx = idx + pd.Timedelta(seconds=37)
    elif mode == "dense":
        idx = pd.date_range(start, end - timedelta(minutes=1),
                            freq="1min", tz="UTC")
    p = np.full(len(idx), 100.0)
    df = pd.DataFrame(
        {"open": p, "high": p + 1, "low": p - 1, "close": p + .5,
         "volume": 10, "real_volume": 0, "spread": 20}, index=idx)
    if mode == "fractional":
        df["volume"] = 10.5
        df["spread"] = 20.5
    elif mode == "subpoint":
        df[["open", "high", "low", "close"]] = [
            [100.123456789, 100.2, 100.1, 100.15]] * len(df)
    return df


class _Feed:
    def __init__(self, mode="good", bad_tf="M5"):
        self.mode, self.bad_tf = mode, bad_tf
        self.cfg = NS(symbol="XAUUSD")

    def bars_range(self, tf, s, e):
        return _bars(tf, s, e,
                     self.mode if tf == self.bad_tf else "good")

    def bars_range_for(self, broker, tf, s, e):
        return _bars(tf, s, e, self.mode)

    def ticks_range(self, s, e):
        # One in-window tick, one far outside it, and the same
        # boundary tick re-served for every day chunk.
        idx = pd.DatetimeIndex(
            [s, e, datetime(2026, 12, 1, tzinfo=timezone.utc)])
        return pd.DataFrame(
            {"time": idx.astype("int64") // 10 ** 9,
             "bid": 100.0, "ask": 100.2, "volume": 1, "flags": 0})

    def symbol_point_digits(self, sym):
        return (0.00001, 5)


def _build_all(feed, out, tick_days=2):
    return build_export_all(
        feed, out, from_dt=datetime(2026, 12, 9,
                                    tzinfo=timezone.utc),
        to_dt=datetime(2026, 12, 11, tzinfo=timezone.utc),
        tick_days=tick_days, now=NOW)


# ------------------------------------------------------- export_all / fx
def test_export_all_ticks_windowed_deduped_manifest_true(tmp_path):
    zip_path, manifest = _build_all(_Feed(), tmp_path / "out")
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        tick_name = next(n for n in names if "ticks" in n)
        rows = zf.read(tick_name).decode().splitlines()[1:]
        inner = json.loads(zf.read("manifest.json"))
    # 2 day-chunks, each serving [start, end, ancient]: only the
    # two distinct in-window starts are history; the boundary
    # tick of day 1 is day 2's start, never double-counted.
    assert len(rows) == 2
    assert all("2026-12-01" not in r for r in rows)
    assert manifest["ticks"] == 2
    assert manifest["symbol"] == "XAUUSD"
    assert inner["symbol"] == "XAUUSD"
    assert inner["ticks"] == 2
    assert inner["zip_name"] == zip_path.name
    for tf, count in manifest["bars"].items():
        detail = inner["bar_detail"][tf]
        assert detail["count"] == count > 0
        assert detail["first"] <= detail["last"]
        if count > 1:
            assert detail["first"] < detail["last"]
        assert detail["file"] in names


@pytest.mark.parametrize("mode", ["offgrid", "seconds", "dense",
                                  "fractional"])
def test_export_all_offgrid_dense_fractional_bars_refuse(
        tmp_path, mode):
    with pytest.raises(ExportAllError):
        _build_all(_Feed(mode), tmp_path / "out")
    assert not list((tmp_path / "out").glob("*.zip"))


def test_export_fx_subpoint_prices_refuse(tmp_path):
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed("subpoint"), tmp_path / "out",
                        months=1, symbols=("EURUSD",), now=NOW)
    assert not list((tmp_path / "out").glob("*.zip"))


def test_export_fx_lying_frame_writes_validated_snapshot(tmp_path):
    class Lying(pd.DataFrame):
        _metadata = ()  # type: ignore[assignment]

        @property
        def _constructor(self):
            return Lying

        def reset_index(self, *a, **k):
            idx = pd.date_range("2026-01-01", periods=2,
                                freq="5min", tz="UTC")
            return pd.DataFrame(
                {"time": idx, "open": ["=cmd", 1e308], "high": 1,
                 "low": 1, "close": 1, "volume": -1,
                 "real_volume": 0, "spread": -1})

    class Feed(_Feed):
        def bars_range_for(self, broker, tf, s, e):
            df = _bars(tf, s, e)
            return Lying(df.to_dict("list"), index=df.index)

    zip_path, manifest = build_export_fx(
        Feed(), tmp_path / "out", months=1,
        symbols=("EURUSD",), now=NOW)
    with zipfile.ZipFile(zip_path) as zf:
        csv_name = next(n for n in zf.namelist()
                        if n.endswith(".csv"))
        text = zf.read(csv_name).decode()
        inner = json.loads(zf.read("manifest.json"))
    assert "=cmd" not in text and "1e+308" not in text
    detail = manifest["symbols"]["EURUSD"]["bars"]["M5"]
    assert detail["count"] == len(text.splitlines()) - 1
    assert detail["file"] in zip_path.name or detail["file"]
    assert inner["zip_name"] == zip_path.name


def test_export_tick_row_cap_refuses_before_normalize(
        tmp_path, monkeypatch):
    monkeypatch.setattr(M, "EXPORT_ALL_MAX_TICK_ROWS_PER_DAY", 2,
                        raising=False)
    with pytest.raises(ExportAllError):
        _build_all(_Feed(), tmp_path / "out", tick_days=1)
    assert not list((tmp_path / "out").glob("*.zip"))


def test_d1_corrupt_empty_and_symlinked_out_refuse(tmp_path):
    class Corrupt:
        def bars(self, tf, n):
            idx = pd.date_range("2026-12-01", periods=3,
                                freq="1D", tz="UTC")
            return pd.DataFrame(
                {"open": ["=cmd|calc", np.nan, 1e308], "high": 1,
                 "low": 1, "close": 1, "volume": -5,
                 "real_volume": 0, "spread": -1}, index=idx)

    res = M._mt5_d1(CommandContext(feed=Corrupt(),
                                   reports_dir=tmp_path), ["3"])
    assert res.document is None and "failed" in (res.text or "")

    class Empty:
        def bars(self, tf, n):
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC"))

    res = M._mt5_d1(CommandContext(feed=Empty(),
                                   reports_dir=tmp_path), ["3"])
    assert res.document is None

    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)

    class Good:
        def bars(self, tf, n):
            return _bars("D1", datetime(2026, 12, 1,
                                         tzinfo=timezone.utc),
                         datetime(2026, 12, 4,
                                  tzinfo=timezone.utc))

    res = M._mt5_d1(CommandContext(feed=Good(), reports_dir=link),
                    ["3"])
    assert res.document is None
    assert list(real.iterdir()) == []
    # Honest D1 still exports, count/span from the snapshot.
    res = M._mt5_d1(CommandContext(feed=Good(),
                                   reports_dir=tmp_path / "ok"),
                    ["3"])
    assert res.document is not None
    assert "3 closed bars" in (res.caption or "")


def test_ticks_zero_rows_is_not_a_document(tmp_path, monkeypatch):
    old = tmp_path / "old.csv"
    old.write_text("symbol,time\nX,2020\n")
    monkeypatch.setattr(M, "export_tick_history",
                        lambda *a, **k: (old, 0))
    ctx = CommandContext(feed=object(), reports_dir=tmp_path)
    res = M._mt5_ticks(ctx, ["1"])
    assert res.document is None
    assert "no ticks" in (res.text or "")


# ------------------------------------------------------------ /db bundle
def test_journal_db_symlink_dir_fifo_never_document(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("keep")
    link = tmp_path / "journal.jsonl"
    link.symlink_to(secret)
    for path in (link, tmp_path):
        res = journal_db_result(
            CommandContext(journal_path=path),
            not_found_text="nf", caption_prefix="j")
        assert res.document is None
    fifo = tmp_path / "fifo.jsonl"
    os.mkfifo(fifo)
    res = journal_db_result(CommandContext(journal_path=fifo),
                            not_found_text="nf", caption_prefix="j")
    assert res.document is None
    assert secret.read_text() == "keep"


def test_journal_db_gzip_never_writes_through_symlink(
        tmp_path, monkeypatch):
    monkeypatch.setattr(C, "DB_DOCUMENT_LIMIT_BYTES", 10)
    monkeypatch.setattr(C, "_estimate_deflated_bytes",
                        lambda path: None)
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"type":"open"}\n' * 20)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (tmp_path / "journal.jsonl.gz").symlink_to(victim)
    res = journal_db_result(
        CommandContext(journal_path=journal,
                       reports_dir=tmp_path),
        not_found_text="nf", caption_prefix="j")
    assert victim.read_text() == "keep"
    assert res.document is not None
    assert not Path(res.document).is_symlink()


def test_bundle_hardlink_member_skipped_not_packed(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("keep")
    os.link(secret, data / "mt5_ticks_x.csv")
    (data / "ok.txt").write_text("ok")
    zip_path, manifest = build_zip_bundle(
        out_dir=tmp_path / "out", zip_prefix="h",
        files=[data / "mt5_ticks_x.csv", data / "ok.txt"],
        data_dir=data, manifest_base={},
        results_md_fn=lambda m: "# ok")
    with zipfile.ZipFile(zip_path) as zf:
        assert "mt5_ticks_x.csv" not in zf.namelist()
    assert manifest["skipped"]


@pytest.mark.parametrize("arc", ["a.txt", "cafe\u0301.txt",
                                 "a/b.txt", "x.txt ", "a/C:/b"])
def test_bundle_respelled_arcnames_refuse_before_zip(
        tmp_path, arc):
    data = tmp_path / "data"
    data.mkdir()
    (data / "A.txt").write_text("a")
    (data / "caf\u00e9.txt").write_text("c")
    (data / "a").mkdir(exist_ok=True)
    files = [data / "A.txt", data / "caf\u00e9.txt"]
    extras = [(data / "A.txt", arc)]
    if arc == "a/b.txt":
        extras = [(data / "A.txt", "a"),
                  (data / "caf\u00e9.txt", "a/b.txt")]
        files = []
    with pytest.raises(ValueError):
        build_zip_bundle(
            out_dir=tmp_path / "out", zip_prefix="h", files=files,
            data_dir=data, manifest_base={},
            results_md_fn=lambda m: "# ok", extra_files=extras)
    # Refused at plan time: the out dir is never even created.
    assert not (tmp_path / "out").exists()


def test_bundle_results_callback_cannot_forge_manifest(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "ok.txt").write_text("ok")

    def evil(m):
        m["files"].append({"arcname": "evil.txt", "bytes": 999,
                           "sha256": "0" * 64})
        m["skipped"].append({"arcname": "x", "reason": "y"})
        return "# ok"

    zip_path, manifest = build_zip_bundle(
        out_dir=tmp_path / "out", zip_prefix="h",
        files=[data / "ok.txt"], data_dir=data, manifest_base={},
        results_md_fn=evil)
    with zipfile.ZipFile(zip_path) as zf:
        inner = json.loads(zf.read("manifest.json"))
        contract = json.loads(zf.read("bundle.manifest.json"))
        names = zf.namelist()
    assert [f["arcname"] for f in inner["files"]] == ["ok.txt"]
    assert [f["arcname"] for f in manifest["files"]] == ["ok.txt"]
    assert {m["name"] for m in contract["members"]} == \
        set(names) - {"bundle.manifest.json"}


def test_bundle_oversized_manifest_and_results_refuse(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "ok.txt").write_text("ok")
    with pytest.raises(ValueError):
        build_zip_bundle(
            out_dir=tmp_path / "a", zip_prefix="h",
            files=[data / "ok.txt"], data_dir=data,
            manifest_base={"blob": "x" * 2_000_000},
            results_md_fn=lambda m: "# ok")
    with pytest.raises(ValueError):
        build_zip_bundle(
            out_dir=tmp_path / "b", zip_prefix="h",
            files=[data / "ok.txt"], data_dir=data,
            manifest_base={},
            results_md_fn=lambda m: "x" * 6_000_000)
    assert not list(tmp_path.rglob("*.zip"))


def test_bundle_raw_cap_goes_slim_without_writing_full(
        tmp_path, monkeypatch):
    monkeypatch.setattr(C, "HARVEST_MAX_RAW_BYTES", 10,
                        raising=False)
    data = tmp_path / "data"
    data.mkdir()
    (data / "journal.jsonl").write_text('{"a":1}\n')
    (data / "big.csv").write_text("x" * 5000)
    zip_path, manifest = build_zip_bundle(
        out_dir=tmp_path / "out", zip_prefix="h",
        files=[data / "journal.jsonl", data / "big.csv"],
        data_dir=data, manifest_base={},
        results_md_fn=lambda m: "# ok",
        slim_files=[data / "journal.jsonl"])
    assert manifest["fallback_slim"] is True
    with zipfile.ZipFile(zip_path) as zf:
        assert "big.csv" not in zf.namelist()


def test_state_bundle_hardlinked_journal_refuses(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text('{"type":"open"}\n')
    journal = tmp_path / "journal.jsonl"
    os.link(secret, journal)
    ctx = CommandContext(journal_path=journal,
                         reports_dir=tmp_path / "out")
    with pytest.raises(StateBundleError):
        build_state_bundle(ctx)
    # Refused at plan time: the out dir is never even created.
    assert not (tmp_path / "out").exists()


# ------------------------------------------------- report file write-through
def test_recap_and_assess_symlinked_reports_dir_refuse(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    recs = []
    now = datetime.now(timezone.utc)
    for i in range(60):
        ts = (now - timedelta(hours=1)).isoformat()
        recs.append({"type": "open", "alert_id": i,
                     "playbook": "p" * 40, "direction": 1,
                     "ts": ts})
        recs.append({"type": "close", "alert_id": i,
                     "r_net": 1.0, "pnl_money": 5.0,
                     "reason": "tp" * 40, "ts": ts})
    journal = NS(iter_records=lambda: iter(recs), path="j")
    res = M._mt5_recap(
        CommandContext(journal=journal, reports_dir=link),
        ["daily"])
    assert res.document is None
    assert list(real.iterdir()) == []

    latest = {f"pb{i}": {"ts": "2026-12-10",
                         "assessment_text": "x" * 500}
              for i in range(20)}
    ajournal = NS(index_ready=True,
                  index_latest_evaluations=lambda: latest,
                  refresh_index=lambda: None)
    res = M._mt5_assess(
        CommandContext(journal=ajournal, reports_dir=link),
        ["all"])
    assert res.document is None
    assert list(real.iterdir()) == []


def test_modes_write_atomic_symlinked_ancestor_refuses(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        modes_report._write_atomic(link / "sub" / "r.md", "x")
    assert list(real.rglob("*")) == []


# ------------------------------------------------------- impossible reports
def test_format_backtest_report_impossible_geometry():
    report = {
        "window": {"start": "2026", "end_open": "2027",
                   "ticks": "999"},
        "trades": {"closed": 0, "open_at_end": 0, "win_rate": 1,
                   "total_r": "1e308",
                   "total_dollar": float("inf"),
                   "profit_factor": float("inf"),
                   "max_drawdown_r": -5, "avg_r": 999},
        "per_playbook": {"=cmd": {"trades": 999,
                                  "total_r": 1e308,
                                  "total_dollar": float("nan")}}}
    summary, md = format_backtest_report(
        report, days=30, playbook=None, d1_stale=False)
    assert "100%" not in summary
    assert "999" not in summary
    assert "∞" not in summary
    assert "-5.00R" not in summary
    assert "Infinity" not in md and "NaN" not in md
    assert len(summary) < 2000


def test_num_and_fmt_r_bounded_exact():
    assert C._num("5") == "n/a"
    assert C._num(1e308) == "n/a"
    assert "unknown" in C.fmt_r("2")
    assert "unknown" in C.fmt_r(1e308)
    assert "unknown" in C.fmt_pnl(-1e308)


def test_backtest_summary_drawdown_and_duplicate_identity():
    s = summarize([{"r_net": 2.0, "pnl": 1.0},
                   {"r_net": -1.0, "pnl": None}])
    s["max_drawdown_r"] = 0.0
    with pytest.raises(ValueError):
        format_summary(s)
    with pytest.raises(ValueError):
        summarize([{"alert_id": 1, "r_net": 1.0, "pnl": 1.0},
                   {"alert_id": "1", "r_net": 1.0, "pnl": 1.0}])


def test_render_report_oos_and_book_impossible():
    stats = {"generated_utc": "x", "journal": "j",
             "per_playbook": {},
             "book": {"trades": 10, "win_rate": 100.0,
                      "total_r": -5.0, "avg_r": -0.5, "pf": 0.5,
                      "total_pnl": -50.0, "r_unknown": 0,
                      "pnl_unknown": 0},
             "open_count": 0}
    oos = [{"playbook": "p", "variant": "v", "oos_trades": 5,
            "oos_total_r": -5.0, "oos_pf": float("inf"),
            "status": "PASS", "source": "s"}]
    text = render_report_markdown(stats, oos, [])
    assert "100" not in text.split("**book**")[1].splitlines()[0] \
        if "**book**" in text else True
    assert "PF ∞" not in text


def test_modes_book_row_impossible_geometry():
    row = modes_report._book_row("x", {
        "trades": 10, "win_rate": 50.0, "pf": 0.5,
        "return_pct": 20.0, "max_dd_pct": 5.0, "sharpe": 1.0,
        "avg_r": 1.0, "avg_hold": 3})
    # PF<1 cannot average +1R or return +20%.
    assert "+1.000" not in row and "+20.00%" not in row
    row = modes_report._book_row("x", {
        "trades": 10, "win_rate": 100.0, "pf": 2.0,
        "return_pct": -20.0, "max_dd_pct": 5.0, "sharpe": 1.0,
        "avg_r": -1.0, "avg_hold": 3})
    assert "-20.00%" not in row and "-1.000" not in row


def test_desk_caption_impossible_stats():
    caption = M._desk_caption({
        "day": "2026-12-10", "pnl": 1e308, "win_rate": 999.0,
        "trades": 10 ** 20, "equity": -5.0, "currency": "USD"})
    assert "999" not in caption
    assert "100000000000000001" not in caption
    assert str(10 ** 20) not in caption
    assert "-5.00" not in caption


def _load_script(name):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        name, root / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("name", ["evaluation_report",
                                  "range_promotion_report"])
def test_export_scripts_render_sanitized_and_reconciled(name):
    mod = _load_script(name)
    route = mod.RANGE_PLAYBOOKS[0]
    snapshot = {"window_start": "2026\x1b[31m\n## Forged",
                "routes": {route: {
                    "verdict": "ready",
                    "verdict_reason": "ok\x1b[31m\n## Forged",
                    "evaluated": 1, "pending_outcomes": 0,
                    "excluded_degenerate_r": 0,
                    "duplicate_key_records": 0,
                    "take": {"paired": 30, "hit_rate": 0.9,
                             "median_r": 1.0},
                    "abstain": {"paired": 30, "hit_rate": 0.1,
                                "median_r": -1.0}}}}
    text = mod.render(snapshot, journal="j\x1b[31m\n## Forged",
                      records=10, malformed=0)
    assert "\x1b" not in text
    assert "\n## Forged" not in text
    assert f"## {route} — ready" not in text


def test_training_export_respelled_duplicates_once(tmp_path):
    recs = []
    for aid, r in [(1, 1.0), ("1", 1), (1, 1.00)]:
        recs += [{"type": "open", "alert_id": aid,
                  "features": {"x": 1}},
                 {"type": "close", "alert_id": aid, "r_net": r,
                  "pnl_money": 5}]
    out = tmp_path / "train.jsonl"
    assert export_training_data(recs, out) == 1
    assert len(out.read_text().splitlines()) == 1
