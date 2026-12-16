"""Data round5 slice C: export/report/mt5_export/fx-export,
backtest input validation and journal export fail closed.

Corrupt/huge/forged rows never export as valid, empty export is
never success, symlinks never redirect a write/read, and a
corrupt journal never composes into a clean report.
"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.alerts.commands import (
    CommandContext,
    build_backtest_export_result,
)
from goldenswing.engine.backtest_export import (
    format_summary,
    summarize,
    write_report,
)
from goldenswing.execution import reporting as R
from goldenswing.execution.learning import (
    TradeJournal,
    export_training_data,
    pnl_or_none,
    r_or_none,
)
from goldenswing.execution.mt5_commands import (
    ExportAllError,
    _export_all_parse_args,
    _export_fx_parse_args,
    build_export_all,
    build_export_fx,
)
from goldenswing.feed.tick_log import export_tick_history
from goldenswing.research.harness.mt5_export import (
    load_mt5_export,
    samples_from_candidates,
)
from goldenswing.research.harness.samples import (
    ExecutionAssumptions,
    TradeSample,
)

GOOD = {"playbook": "p", "direction": 1, "r_net": 2.0,
        "pnl": 20.0, "reason": "tp"}
NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


# ------------------------------------------------------- backtest export
def test_summarize_huge_r_pnl_not_valid_trades():
    for row in ({"r_net": 1e308, "pnl": 1.0},
                {"r_net": 1.0, "pnl": -1e308},
                {"r_net": 1e16, "pnl": 1.0}):
        with pytest.raises(ValueError):
            summarize([row])
    # PF division overflow is not the no-losses infinity.
    with pytest.raises(ValueError):
        summarize([{"r_net": 1e15, "pnl": 1.0},
                   {"r_net": -1e-300, "pnl": 1.0}])


@pytest.mark.parametrize("patch", [
    # all-win but negative total / finite PF / drawdown
    {"win_rate_pct": 100.0, "total_r": -2.0, "avg_r": -1.0,
     "profit_factor": 0.5, "max_drawdown_r": 2.0},
    # no-win but positive total
    {"win_rate_pct": 0.0, "total_r": 2.0, "avg_r": 1.0,
     "profit_factor": 2.0, "max_drawdown_r": 0.0},
    # PF inf with a drawdown (a losing trade existed)
    {"profit_factor": float("inf"), "max_drawdown_r": 100.0},
    # drawdown larger than gross loss PF+total determine
    {"max_drawdown_r": 100.0},
    {"profit_factor": 1e308},
    {"trades": 10 ** 20},
])
def test_format_summary_impossible_geometry_refused(patch):
    s = summarize([GOOD, {"r_net": -1.0, "pnl": None}])
    s.update(patch)
    with pytest.raises(ValueError):
        format_summary(s)


def test_write_report_junk_columns_and_injection(tmp_path):
    for row in ({"r_net": 1.0, "pnl": 1.0, "junk": float("inf")},
                {"r_net": 1.0, "pnl": 1.0,
                 "junk": {"x": float("nan")}},
                {"r_net": 1.0, "pnl": 1.0, (1, 2): 3},
                {"r_net": 1.0, "pnl": 1.0, "junk": 1e308}):
        with pytest.raises(ValueError):
            write_report([row], tmp_path / "r.md")
    row = dict(GOOD, playbook="p```\n## Summary\ntrades: 999",
               reason="x\x1b[31mRED\x07\n# forged")
    path, _ = write_report(
        [row], tmp_path / "ok.md",
        period="2026\x1b[31m\n## Forged")
    text = path.read_text()
    assert "\x1b" not in text and "\n## Forged" not in text
    assert [ln for ln in text.splitlines() if ln.startswith("## Summary")] == ["## Summary"]
    raw = text.split("```json")[1].rsplit("```", 1)[0]
    json.loads(raw, parse_constant=lambda t: (_ for _ in ()).throw(
        AssertionError(t)))


# ------------------------------------------------------------ mt5_export
def _mt5_dir(tmp_path, rows, name="mt5-H1-a.csv"):
    d = tmp_path / "exp"
    d.mkdir(exist_ok=True)
    (d / name).write_text(
        "time,open,high,low,close,volume,real_volume,spread\n"
        + "\n".join(rows) + "\n")
    return d


def test_mt5_export_future_huge_spread_symlink_dir(tmp_path):
    good = "2026-01-05 00:00:00,100,101,99,100.5,10,0,240"
    d = _mt5_dir(tmp_path, [good])
    assert len(load_mt5_export(d, "H1")) == 1
    link = tmp_path / "link"
    link.symlink_to(d, target_is_directory=True)
    with pytest.raises(ValueError):
        load_mt5_export(link, "H1")
    future = _mt5_dir(
        tmp_path, ["2099-01-05 00:00:00,100,101,99,100.5,10,0,240"],
        name="mt5-H1-b.csv")
    with pytest.raises(ValueError):
        load_mt5_export(future, "H1")  # newest file is future tape
    (d / "mt5-H1-b.csv").write_text(
        "time,open,high,low,close,volume,real_volume,spread\n"
        "2026-01-05 00:00:00,100,101,99,100.5,10,0,1000000000000000\n")
    with pytest.raises(ValueError):
        load_mt5_export(d, "H1")


def test_samples_epoch_huge_and_label_injection_skipped():
    bars = pd.DataFrame(
        {"spread_usd": [0.2, 0.2]},
        index=pd.date_range("2026-01-05", periods=2, freq="1h",
                            tz="UTC"))
    def cand(**kw):
        base = {"playbook": "p", "outcome": NS(
            entry_index=0, exit_index=1, exit_reason="tp",
            r_net=1.0, signal=NS(direction=1, entry_ref=100.0,
                                 invalidation=99.0))}
        base.update(kw)
        return NS(**base)
    samples, skipped = samples_from_candidates([cand()], bars)
    assert len(samples) == 1 and skipped == 0
    bad = [
        cand(playbook="p\n## forged"),
        cand(outcome=NS(entry_index=0, exit_index=1,
                        exit_reason="tp", r_net=1e308,
                        signal=NS(direction=1, entry_ref=100.0,
                                  invalidation=99.0))),
        cand(outcome=NS(entry_index=0, exit_index=1,
                        exit_reason="tp", r_net=1.0,
                        signal=NS(direction=1, entry_ref=1e308,
                                  invalidation=1.0))),
    ]
    samples, skipped = samples_from_candidates(bad, bars)
    assert samples == [] and skipped == 3
    epoch = bars.set_axis(pd.date_range(
        "1970-01-01", periods=2, freq="1h", tz="UTC"))
    with pytest.raises(ValueError):
        samples_from_candidates([cand()], epoch)


def test_trade_sample_and_assumptions_bounds():
    ts = datetime(2026, 1, 5, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        TradeSample("s", "p", 1, datetime(1970, 1, 1,
                                          tzinfo=timezone.utc),
                    ts, 1.0, 1.0)
    with pytest.raises(ValueError):
        TradeSample("s\n## x", "p", 1, ts, ts, 1.0, 1.0)
    with pytest.raises(ValueError):
        TradeSample("s", "p", 1, ts, ts, 1e308, 1.0)
    with pytest.raises(ValueError):
        ExecutionAssumptions(spread_usd=1e308)
    with pytest.raises(ValueError):
        ExecutionAssumptions(spread_usd=0.2,
                             provenance="x\n## forged")


# ------------------------------------------------------- export_all / fx
TFM = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60,
       "H4": 240, "D1": 1440}


def _bars(tf, start, end, mode="good"):
    mins = TFM[tf]
    idx = pd.date_range(start, end - timedelta(minutes=mins),
                        freq=f"{mins}min", tz="UTC")
    p = np.full(len(idx), 100.0)
    df = pd.DataFrame(
        {"open": p, "high": p + 1, "low": p - 1, "close": p + .5,
         "volume": 10, "real_volume": 0, "spread": 20}, index=idx)
    if mode == "nan":
        df.iloc[0, 0] = np.nan
    elif mode == "huge":
        df[["open", "high", "low", "close"]] = 1e308
    elif mode == "string":
        df["open"] = "=cmd|calc"
    elif mode == "bool":
        df["open"] = True
    elif mode == "geom":
        df["high"] = 50.0
    elif mode == "negspread":
        df["spread"] = -5
    elif mode == "junkcol":
        df["evil"] = "x"
    return df


class _Feed:
    def __init__(self, mode="good", bad_tf="D1"):
        self.mode, self.bad_tf = mode, bad_tf
        self.cfg = NS(symbol="XAUUSD")

    def bars_range(self, tf, s, e):
        return _bars(tf, s, e,
                     self.mode if tf == self.bad_tf else "good")

    def bars_range_for(self, broker, tf, s, e):
        if self.mode == "empty":
            return _bars(tf, s, e).iloc[0:0]
        return _bars(tf, s, e, self.mode)

    def ticks_range(self, s, e):
        idx = pd.date_range(s, periods=3, freq="1min", tz="UTC")
        return pd.DataFrame(
            {"time": idx.astype("int64") // 10 ** 9,
             "bid": 100.0, "ask": 100.2, "volume": 1, "flags": 0})

    def symbol_point_digits(self, sym):
        return (1e308, 5) if self.mode == "point" else (0.00001, 5)


def _build_all(feed, out):
    return build_export_all(
        feed, out, from_dt=datetime(2026, 12, 9,
                                    tzinfo=timezone.utc),
        to_dt=datetime(2026, 12, 11, tzinfo=timezone.utc),
        tick_days=1, now=NOW)


@pytest.mark.parametrize("mode", ["nan", "huge", "string", "bool",
                                  "geom", "negspread", "junkcol"])
def test_export_all_corrupt_bars_refuse_named(tmp_path, mode):
    with pytest.raises(ExportAllError):
        _build_all(_Feed(mode), tmp_path / "out")
    assert not list((tmp_path / "out").glob("*.zip"))


def test_export_all_symlinks_and_junk_args(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (out / "mt5-export-20261209-20261210-20261210-120000.zip"
     ).symlink_to(victim)
    with pytest.raises(ExportAllError):
        _build_all(_Feed(), out)
    assert victim.read_text() == "keep"
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "linkout"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ExportAllError):
        _build_all(_Feed(), link)
    assert list(real.iterdir()) == []
    for kw in ({"from_dt": "2026"}, {"tick_days": True},
               {"tick_days": 99},
               {"now": datetime(1970, 1, 1, tzinfo=timezone.utc)}):
        args = {"from_dt": datetime(2026, 12, 9,
                                     tzinfo=timezone.utc),
                "to_dt": datetime(2026, 12, 11,
                                   tzinfo=timezone.utc),
                "tick_days": 1, "now": NOW}
        args.update(kw)
        with pytest.raises(ExportAllError):
            build_export_all(_Feed(), tmp_path / "x", **args)


def test_export_all_honest_still_exports(tmp_path):
    zip_path, manifest = _build_all(_Feed(), tmp_path / "out")
    assert zip_path.exists() and manifest["ticks"] > 0
    with zipfile.ZipFile(zip_path) as zf:
        assert len(zf.namelist()) == 11  # 9 TF + ticks + manifest
        assert "manifest.json" in zf.namelist()


def test_export_parse_args_strict():
    for bad in ([123], ["1970-01-01", "2026-01-01"],
                ["2026-1-5"], ["2026-01-01", "2099-01-01"]):
        with pytest.raises(ValueError):
            _export_all_parse_args(bad)
    for bad in ([123], ["EURUSD123"], ["EUR-USD!"]):
        with pytest.raises(ValueError):
            _export_fx_parse_args(bad)
    assert _export_fx_parse_args(["EUR/USD"])[1] == ("EURUSD",)


def test_export_fx_empty_huge_point_refuse(tmp_path):
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed("empty"), tmp_path / "a", months=1,
                        symbols=("EURUSD",), now=NOW)
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed("huge"), tmp_path / "b", months=1,
                        symbols=("EURUSD",), now=NOW)
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed("point"), tmp_path / "c", months=1,
                        symbols=("EURUSD",), now=NOW)
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(), tmp_path / "d", months=1,
                        symbols=("EURUSD",),
                        now=datetime(1970, 1, 2,
                                     tzinfo=timezone.utc))
    assert not list(tmp_path.rglob("*.zip"))


# ------------------------------------------- journal export / reporting
def test_journal_corrupt_composed_never_clean(tmp_path):
    jp = tmp_path / "j.jsonl"
    rows = [
        {"type": "open", "alert_id": 1,
         "playbook": "p\n## Summary", "direction": 1},
        {"type": "close", "alert_id": 1, "r_net": 2.0,
         "pnl_money": "lots", "reason": "tp\n## Raw"},
        {"type": "open", "alert_id": 2, "playbook": "q",
         "direction": -1},
        {"type": "close", "alert_id": 2, "r_net": 1e308,
         "pnl_money": 1e308},
    ]
    jp.write_text("\n".join(json.dumps(r) for r in rows)
                  + "\n{bad json\n"
                  + '{"type":"close","alert_id":3,'
                    '"r_net":Infinity}\n')
    ctx = CommandContext(journal=TradeJournal(jp),
                         reports_dir=tmp_path / "reports")
    res = build_backtest_export_result(ctx)
    assert res.document is not None
    assert "unknown" in (res.caption or "")  # 1e308 R excluded
    assert "unreadable journal" in (res.caption or "")
    text = res.document.read_text()
    assert "100000000000000001" not in text  # no 1e308 rendering
    assert [ln for ln in text.splitlines() if ln.startswith("## Summary")] == ["## Summary"]


def test_r_pnl_or_none_magnitude():
    assert r_or_none(1e308) is None
    assert pnl_or_none("5") is None
    assert r_or_none(2.0) == 2.0


def test_training_export_empty_junk_symlink(tmp_path):
    out = tmp_path / "train.jsonl"
    out.write_text("previous\n")
    with pytest.raises(ValueError):
        export_training_data([], out)
    assert out.read_text() == "previous\n"
    with pytest.raises(ValueError):
        export_training_data("abc", out)
    recs = [{"type": "open", "alert_id": 1,
             "features": {"big": 1e308, "score": 3}},
            {"type": "close", "alert_id": 1, "r_net": 1.0,
             "pnl_money": 5.0}]
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "lnk"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        export_training_data(recs, link / "t.jsonl")
    assert list(real.iterdir()) == []
    assert export_training_data(recs, out) == 1
    row = json.loads(out.read_text())
    assert row["features"]["big"] is None


def test_report_file_symlink_and_oos_strict(tmp_path):
    journal = NS(iter_records=lambda: iter([]), path="j")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "lnk"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        R.build_report_file(journal, out_dir=link, name="r.md")
    assert list(real.iterdir()) == []
    oos = tmp_path / "oos.json"
    oos.write_text('{"rows":[{"playbook":"p",'
                   '"oos_total_r":Infinity}]}')
    assert R.load_measured_oos(oos) == []
    olink = tmp_path / "ooslink.json"
    olink.symlink_to(oos)
    assert R.load_measured_oos(olink) == []


def test_tick_export_empty_and_symlink(tmp_path):
    start = NOW - timedelta(days=1)
    empty = NS(cfg=NS(symbol="XAUUSD"),
               ticks_range=lambda s, e: pd.DataFrame(
                   columns=["time", "bid", "ask", "volume"]))
    with pytest.raises(ValueError):
        export_tick_history(empty, start, NOW,
                            tmp_path / "ticks.csv")
    assert not (tmp_path / "ticks.csv").exists()
    idx = pd.date_range(start, periods=3, freq="1min", tz="UTC")
    df = pd.DataFrame(
        {"time": idx.astype("int64") // 10 ** 9, "bid": 100.0,
         "ask": 100.2, "volume": 1})
    feed = NS(cfg=NS(symbol="XAUUSD"),
              ticks_range=lambda s, e: df)
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "lnk"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        export_tick_history(feed, start, NOW, link / "t.csv")
    assert list(real.iterdir()) == []
    path, rows = export_tick_history(feed, start, NOW,
                                     tmp_path / "t.csv")
    assert rows == 3 and path.exists()
