"""Data round4 slice C: export paths fail closed on degenerate input.

Corrupt rows never export as valid, empty export is never success,
symlinks never redirect a write/read, counts are never fabricated.
"""
from __future__ import annotations

import json
import math
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.engine.backtest_export import format_summary, summarize, write_report
from goldenswing.intelligence import data as idata
from goldenswing.modes import data as mdata
from goldenswing.research.harness.mt5_export import (
    load_mt5_export,
    samples_from_candidates,
)

GOOD = {"playbook": "p", "direction": 1, "r_net": 2.0, "pnl": 20.0,
        "reason": "tp"}


# ------------------------------------------------------- backtest export
@pytest.mark.parametrize("row", [
    {"r_net": float("nan"), "pnl": 1.0},
    {"r_net": float("inf"), "pnl": 1.0},
    {"r_net": True, "pnl": 1.0},
    {"r_net": "2", "pnl": 1.0},
    {"pnl": 1.0},                       # missing r fabricated as 0R
    {"r_net": None, "pnl": 1.0},
    {"r_net": 1.0, "pnl": float("nan")},
    {"r_net": 1.0, "pnl": "5"},
    {"r_net": 1.0, "pnl": False},
    "not-a-dict",
])
def test_summarize_rejects_corrupt_rows(row):
    with pytest.raises(ValueError):
        summarize([row])


def test_summarize_rejects_junk_container_and_d1():
    for bad in (None, "x", {"r_net": 1.0}, 42):
        with pytest.raises(ValueError):
            summarize(bad)
    for bad_d1 in ("5", True, -1, 2.5, float("nan")):
        with pytest.raises(ValueError):
            summarize([GOOD], d1_bars=bad_d1)
    with pytest.raises(ValueError):
        summarize([GOOD], d1_stale="false")
    with pytest.raises(ValueError):
        summarize([GOOD], period=123)


def test_summarize_overflow_never_inf_totals():
    big = {"r_net": 1e308, "pnl": 1e308}
    with pytest.raises(ValueError):
        summarize([big, dict(big)])


def test_summarize_honest_counts_still_work():
    s = summarize([GOOD, {"r_net": -1.0, "pnl": None}], d1_bars=100)
    assert s["trades"] == 2 and s["total_r"] == 1.0
    assert s["pnl_unknown"] == 1 and s["d1_coverage_ok"] is True
    assert summarize([])["trades"] == 0


def test_format_summary_rejects_nan_summary():
    s = summarize([GOOD])
    s["total_r"] = float("nan")
    with pytest.raises(ValueError):
        format_summary(s)


def test_write_report_empty_is_not_success(tmp_path):
    p = tmp_path / "r.md"
    with pytest.raises(ValueError):
        write_report([], p)
    assert not p.exists()


def test_write_report_refuses_symlink_and_dir(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    link = tmp_path / "link.md"
    link.symlink_to(victim)
    with pytest.raises(ValueError):
        write_report([GOOD], link)
    assert victim.read_text() == "keep"
    with pytest.raises(ValueError):
        write_report([GOOD], tmp_path)


def test_write_report_valid_json_and_no_line_injection(tmp_path):
    p = tmp_path / "r.md"
    row = dict(GOOD, playbook="evil\n## Forged", reason="x\r\ny")
    path, summary = write_report([row], p)  # PF inf (no losses)
    assert summary["profit_factor"] == float("inf")
    text = path.read_text()
    assert "\n## Forged" not in text
    raw = text.split("```json")[1].split("```")[0]
    parsed = json.loads(raw)  # strict JSON, no Infinity literal
    assert parsed["summary"]["trades"] == 1
    assert not list(tmp_path.glob("*.tmp*"))


def test_write_report_partial_failure_leaves_no_claim(tmp_path,
                                                        monkeypatch):
    p = tmp_path / "r.md"
    p.write_text("previous complete report")
    import goldenswing.engine.backtest_export as be
    real = be.json.dumps

    def boom(*a, **k):
        raise RuntimeError("disk died mid-build")
    monkeypatch.setattr(be.json, "dumps", boom)
    with pytest.raises(RuntimeError):
        write_report([GOOD], p)
    monkeypatch.setattr(be.json, "dumps", real)
    assert p.read_text() == "previous complete report"


# ------------------------------------------------------------ mt5 export
HDR = "time,open,high,low,close,volume,real_volume,spread"
ROW = "2026-01-01 00:00:00,4000,4100,3900,4050,1,1,10"


def _export(tmp_path, rows, header=HDR, name="mt5-H1-x.csv"):
    (tmp_path / name).write_text(header + "\n" + "\n".join(rows) + "\n")
    return tmp_path


def test_mt5_export_geometry_and_magnitude(tmp_path):
    _export(tmp_path, ["2026-01-01 00:00:00,5000,4100,3900,4000,1,1,10"])
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "H1")
    _export(tmp_path, ["2026-01-01 00:00:00,1e308,1e308,1e308,1e308,1,1,10"])
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "H1")
    _export(tmp_path, ["2026-01-01 00:00:00,4000,4100,3900,4050,1e308,1,10"])
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "H1")


def test_mt5_export_clock_band_and_shape(tmp_path):
    _export(tmp_path, ["1970-01-01 00:00:00,4000,4100,3900,4050,1,1,10"])
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "H1")
    _export(tmp_path, ["2026-01-01,4000,4100,3900,4050,1,1,10"])
    with pytest.raises(ValueError):  # date-only guesses midnight
        load_mt5_export(tmp_path, "H1")


def test_mt5_export_extra_columns_dropped(tmp_path):
    _export(tmp_path, [ROW + ",inf,junk"],
            header=HDR + ",spread_usd,evil")
    df = load_mt5_export(tmp_path, "H1")
    assert "evil" not in df.columns
    assert math.isfinite(df["spread_usd"].iloc[0])


def test_mt5_export_symlink_file_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "s.csv"
    secret.write_text(HDR + "\n" + ROW + "\n")
    d = tmp_path / "exp"
    d.mkdir()
    (d / "mt5-H1-x.csv").symlink_to(secret)
    with pytest.raises((ValueError, FileNotFoundError)):
        load_mt5_export(d, "H1")


def test_samples_reject_naive_or_duplicate_clock():
    cand = NS(playbook="p", outcome=NS(
        entry_index=0, exit_index=1, exit_reason="tp", r_net=1.0,
        signal=NS(direction=1, entry_ref=4000.0, invalidation=3990.0)))
    for idx in (pd.DatetimeIndex(["2026-01-01", "2026-01-02"]),
                pd.DatetimeIndex(["2026-01-01", "2026-01-01"], tz="UTC"),
                pd.DatetimeIndex(["2026-01-02", "2026-01-01"], tz="UTC")):
        bars = pd.DataFrame({"spread_usd": [0.1, 0.1]}, index=idx)
        with pytest.raises(ValueError):
            samples_from_candidates([cand], bars)


# -------------------------------------------------------------- modes data
def _cache_frame():
    idx = pd.date_range("2026-01-01", periods=150, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": 4000.0, "high": 4010.0, "low": 3990.0,
         "close": 4005.0, "volume": 1.0}, index=idx)


def test_modes_cached_bool_and_symlink_refused(tmp_path):
    p = tmp_path / "c.csv"
    _cache_frame().to_csv(p)
    assert mdata._load_cached(p) is not None
    lines = p.read_text().splitlines()
    boolish = [lines[0]] + [
        ",".join([r.split(",")[0], "True", "True", "True", "True",
                  "True"])
        for r in lines[1:]]
    p.write_text("\n".join(boolish))
    assert mdata._load_cached(p) is None  # bools are not prices
    victim = tmp_path / "v.csv"
    _cache_frame().to_csv(victim)
    link = tmp_path / "l.csv"
    link.symlink_to(victim)
    assert mdata._load_cached(link) is None


def test_modes_tag_collision_refused():
    # "a/b" and "a_b" sanitize to the same cache file: the second
    # symbol would silently read the first symbol's bars.
    with pytest.raises(ValueError):
        mdata.load_intraday("GC=F", "15m", "60d", "a/b")


def test_modes_fetch_refuses_symlink_cache(tmp_path, monkeypatch):
    import sys
    fake = NS(download=lambda *a, **k: _cache_frame().rename(
        columns=str.capitalize))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    victim = tmp_path / "victim.csv"
    victim.write_text("keep")
    link = tmp_path / "cache.csv"
    link.symlink_to(victim)
    assert mdata.fetch_intraday("GC=F", "15m", "60d", link) is None
    assert victim.read_text() == "keep"
    # predictable tmp symlink must not be written through either
    cache = tmp_path / "c2.csv"
    (tmp_path / "c2.csv.tmp").symlink_to(victim)
    out = mdata.fetch_intraday("GC=F", "15m", "60d", cache)
    assert victim.read_text() == "keep"
    assert out is None or cache.is_file()


def test_modes_no_future_naive_clock_absent():
    idx = pd.DatetimeIndex(["2026-01-01", "2026-01-02"])
    df = pd.DataFrame({"close": [1.0, 2.0]}, index=idx)
    assert len(mdata._no_future(df)) == 0


# -------------------------------------------------------- intelligence data
def test_sound_bars_empty_return_is_canonical():
    f = pd.DataFrame(
        {"open": [4000.0], "high": [4010.0], "low": [3990.0],
         "close": [4005.0], "evil": [float("inf")]},
        index=pd.DatetimeIndex(["2026-01-01"]))  # naive clock
    out = idata.sound_bars(f)
    assert len(out) == 0
    assert list(out.columns) == ["open", "high", "low", "close",
                                 "volume"]


def test_grid_defects_unsound_clock_never_clean():
    naive = pd.DataFrame({"close": [1.0, 2.0]},
                         index=pd.DatetimeIndex(
                             ["2026-01-01 00:00", "2026-01-01 00:05"]))
    assert idata.grid_defects(naive, "M5") > 0
    nat = pd.DataFrame({"close": [1.0]},
                       index=pd.DatetimeIndex([pd.NaT], tz="UTC"))
    assert idata.grid_defects(nat, "M5") > 0
    good = pd.DataFrame({"close": [1.0, 2.0]},
                        index=pd.date_range("2026-01-01", periods=2,
                                            freq="5min", tz="UTC"))
    assert idata.grid_defects(good, "M5") == 0
    assert idata.grid_defects(good, "bogus") > 0


def test_intelligence_symlink_csv_refused(tmp_path):
    victim = tmp_path / "v.csv"
    victim.write_text("ts,open,high,low,close,volume\n"
                      "2026-01-01 00:00:00,4000,4010,3990,4005,1\n")
    link = tmp_path / "o.csv"
    link.symlink_to(victim)
    with pytest.raises(ValueError):
        idata._load_oanda(link)
    m1 = tmp_path / "m1"
    m1.mkdir()
    mv = tmp_path / "mv.csv"
    mv.write_text("timestamp,open,high,low,close\n"
                  "1767225600000,4000,4010,3990,4005\n")
    (m1 / "xauusd_bid_m1_2026_01.csv").symlink_to(mv)
    with pytest.raises(ValueError):
        idata._load_m1(m1, pd.Timestamp("2026-01-01", tz="UTC"),
                       pd.Timestamp("2026-01-02", tz="UTC"))


def test_m1_timestamp_must_be_numeric(tmp_path):
    (tmp_path / "xauusd_bid_m1_2026_01.csv").write_text(
        "timestamp,open,high,low,close\n"
        "True,4000,4010,3990,4005\n")
    with pytest.raises(ValueError):
        idata._load_m1(tmp_path, pd.Timestamp("2026-01-01", tz="UTC"),
                       pd.Timestamp("2026-01-02", tz="UTC"))
