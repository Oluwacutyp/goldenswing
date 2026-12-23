"""Data round13 slice A: loader degenerate-input audit.

Fresh shapes beyond rounds 1-12: datetime-resolution dress
(s/ms/us asi8 assumed ns), D1+ offset/subsecond grid dress,
MT5 stamp-label dress (EST/ambiguous/+00:60), conflicting
time/symbol claim columns, foreign-scale native files/ticks,
MultiIndex foreign-ticker fetch dress, CSV dialect crashes
escaping as csv.Error, hardlink/TOCTOU loader paths, and
index-name metadata claims.  Honest shapes pinned surviving.
"""
import datetime as dt
import os

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as bd
from goldenswing.backtest import mt5_native_data as nd
from goldenswing.backtest import mtf_data as mtf
from goldenswing.intelligence import data as idata
from goldenswing.modes import data as modes


def _frame(n=12, price=2600.0, start="2026-01-05", freq="h"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": [price] * n, "high": [price + 1] * n,
         "low": [price - 1] * n, "close": [price] * n,
         "volume": [10.0] * n}, index=idx)


# ------------------------------------------------ resolution dress
@pytest.mark.parametrize("unit", ["s", "ms", "us"])
def test_resolution_dress_honest_frame_survives_gates(unit):
    f = _frame(24)
    f.index = f.index.as_unit(unit)
    cleaned = bd.clean_bars(f)
    assert len(cleaned) == 24
    assert cleaned.index.unit == "ns"
    sounded = idata.sound_bars(f)
    assert len(sounded) == 24 and sounded.index.unit == "ns"
    assert idata.grid_defects(f, "H1") == 0
    assert modes._spacing_proves_interval(f, "1h")
    assert mtf._spacing_proves(f, "H1")
    assert nd._spacing_proves_tf(f.index, "H1")
    assert idata._filename_granularity_ok(
        f, "OANDA_XAU_USD_H1.csv")
    agg = idata._aggregate(f, "4h", 240, lower_minutes=60)
    assert len(agg) == 6


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
def test_resolution_dress_offgrid_still_refused(unit):
    f = _frame(12, start="2026-01-05 00:30")
    f.index = f.index.as_unit(unit)
    assert idata.grid_defects(f, "H1") > 0
    assert not modes._spacing_proves_interval(f, "1h")
    assert not mtf._spacing_proves(f, "H1")
    assert not nd._spacing_proves_tf(f.index, "H1")


def test_index_name_claim_stripped():
    f = _frame()
    f.index.name = "EURUSD"
    assert bd.clean_bars(f).index.name is None
    assert idata.sound_bars(f).index.name is None


# ------------------------------------------------ D1+ grid dress
@pytest.mark.parametrize("start", ["2026-01-05 00:30",
                                   "2026-01-05 00:00:00.500"])
def test_daily_offset_subsecond_dress_refused(start):
    f = _frame(12, start=start, freq="D")
    assert not nd._spacing_proves_tf(f.index, "D1")
    assert not mtf._spacing_proves(f, "D1")
    assert not modes._spacing_proves_interval(f, "1d")
    assert not idata._filename_granularity_ok(
        f, "OANDA_XAU_USD_D1.csv")


def test_h4_offset_dress_refused_intel_filename():
    f = _frame(12, start="2026-01-05 00:30", freq="4h")
    assert not idata._filename_granularity_ok(
        f, "OANDA_XAU_USD_H4.csv")


def test_daily_honest_on_hour_survives():
    # OANDA D1 opens 21/22Z (17:00 NY): on the hour, not
    # midnight UTC — honest daily tape must survive.
    f = _frame(12, start="2026-01-05 21:00", freq="D")
    assert nd._spacing_proves_tf(f.index, "D1")
    assert mtf._spacing_proves(f, "D1")
    assert modes._spacing_proves_interval(f, "1d")
    assert idata._filename_granularity_ok(
        f, "OANDA_XAU_USD_D1.csv")


# ------------------------------------------------ MT5 stamp dress
@pytest.mark.parametrize("stamp", [
    "2026-01-05 00:00:00 EST", "2026-01-05 00:00:00 PST",
    "Jan 5 2026 00:00", "2026/01/05 00:00",
    "05-01-2026 00:00", "2026-01-05T00:00:00+00:60",
    "2026-01-05 00:00:00 UTC", "2026-02-30 00:00",
])
def test_mt5_stamp_label_dress_absent(stamp):
    assert nd._parse_times(pd.Series([stamp])).isna().all()


@pytest.mark.parametrize("stamp,expected", [
    ("2026-01-05 00:00:00", "2026-01-05 00:00+00:00"),
    ("2026.01.05 00:00:00", "2026-01-05 00:00+00:00"),
    ("2026-01-05T00:00:00Z", "2026-01-05 00:00+00:00"),
    ("2026-01-05T02:00:00+02:00", "2026-01-05 00:00+00:00"),
    ("2026-01-05", "2026-01-05 00:00+00:00"),
])
def test_mt5_stamp_honest_shapes_survive(stamp, expected):
    out = nd._parse_times(pd.Series([stamp]))
    assert out.iloc[0] == pd.Timestamp(expected)


class _LyingTZ(dt.tzinfo):
    def utcoffset(self, d):
        return dt.timedelta(hours=14)

    def tzname(self, d):
        return "UTC"

    def dst(self, d):
        return dt.timedelta(0)


def test_mt5_lying_tz_series_absent():
    idx = pd.DatetimeIndex(["2026-01-05 00:00"]).tz_localize(
        _LyingTZ())
    assert nd._parse_times(pd.Series(idx)).isna().all()


def test_ticks_from_m1_nanosecond_and_lying_tz_mint_nothing():
    idx = pd.date_range("2026-01-05", periods=12, freq="min",
                        tz="UTC") + pd.Timedelta(nanoseconds=500)
    m1 = _frame(12).drop(columns=["volume"])
    m1.index = idx
    assert nd.ticks_from_m1(m1) == []
    m1.index = pd.date_range(
        "2026-01-05", periods=12, freq="min").tz_localize(
            _LyingTZ())
    assert nd.ticks_from_m1(m1) == []
    m1.index = pd.date_range("2026-01-05", periods=12,
                             freq="min", tz="UTC")
    assert len(nd.ticks_from_m1(m1)) == 48


# --------------------------------------- conflicting claim columns
def _native_bars(price=2600.0, n=12):
    return pd.DataFrame(
        {"time": pd.date_range("2026-01-05", periods=n,
                               freq="h", tz="UTC"),
         "open": [price] * n, "high": [price + 1] * n,
         "low": [price - 1] * n, "close": [price] * n,
         "volume": [10.0] * n})


def test_normalize_conflicting_time_columns_refused():
    f = _native_bars()
    f["ts"] = f["time"] + pd.Timedelta(days=30)
    with pytest.raises(ValueError):
        nd._normalize_bars(f, "x")
    f = _native_bars()
    f["timestamp"] = f["time"] + pd.Timedelta(days=30)
    with pytest.raises(ValueError):  # was IndexError crash
        nd._normalize_bars(f, "x")
    assert len(nd._normalize_bars(_native_bars(), "x")) == 12


def test_normalize_conflicting_symbol_values_refused():
    f = _native_bars()
    f["symbol"] = ["XAUUSDm"] * 6 + ["EURUSD"] * 6
    with pytest.raises(ValueError):
        nd._normalize_bars(f, "x")
    f["symbol"] = "XAUUSDm"
    assert len(nd._normalize_bars(f, "x")) == 12


def test_coverage_foreign_scale_and_symbol_column(tmp_path):
    idx = pd.date_range("2026-01-05", periods=48, freq="h",
                        tz="UTC")
    eur = pd.DataFrame(
        {"ts": idx, "open": 1.08, "high": 1.081, "low": 1.079,
         "close": 1.08, "volume": 10.0})
    eur.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
               index=False)
    cov = nd.coverage_report(tmp_path)
    assert cov["H1"].missing and "scale" in cov["H1"].error
    gold = eur.copy()
    for c in ("open", "high", "low", "close"):
        gold[c] = 2600.0
    gold["high"], gold["low"] = 2601.0, 2599.0
    gold["symbol"] = "EURUSD"
    gold.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
                index=False)
    cov = nd.coverage_report(tmp_path)
    assert cov["H1"].missing
    gold["symbol"] = "XAUUSDm"
    gold.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
                index=False)
    cov = nd.coverage_report(tmp_path)
    assert not cov["H1"].missing


def test_native_ticks_foreign_scale_and_symbol(tmp_path):
    base = {"time": pd.date_range("2026-01-05", periods=5,
                                  freq="s", tz="UTC"),
            "bid": [1.08] * 5, "ask": [1.0802] * 5,
            "volume": [1.0] * 5}
    pd.DataFrame(base).to_csv(
        tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    with pytest.raises(ValueError):
        nd.load_native_ticks(tmp_path)
    base["bid"], base["ask"] = [2600.0] * 5, [2600.2] * 5
    base["symbol"] = ["EURUSD"] * 5
    pd.DataFrame(base).to_csv(
        tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    with pytest.raises(ValueError):
        nd.load_native_ticks(tmp_path)
    base["symbol"] = ["XAUUSDm"] * 5
    pd.DataFrame(base).to_csv(
        tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    assert len(nd.load_native_ticks(tmp_path)) == 5


def _cache_csv(tmp_path, name, extra_header, extra_value,
               n=12):
    rows = "".join(
        f"2026-01-05 {h:02d}:00:00+00:00,2600,2601,2599,"
        f"2600,10,{extra_value}\n" for h in range(n))
    p = tmp_path / name
    p.write_text(
        f",open,high,low,close,volume,{extra_header}\n" + rows)
    return p


def test_cache_claim_columns_refused_at_identity(tmp_path):
    for header, value in [("symbol", "EURUSD"),
                          ("currency", "EUR"),
                          ("units", "cents"),
                          ("timezone", "EST")]:
        p = _cache_csv(tmp_path, f"c_{header}.csv",
                       header, value)
        raw = bd._read_cache_csv(p)
        assert not bd._claim_columns_ok(raw, "GC=F"), header
    p = _cache_csv(tmp_path, "c_ok.csv", "symbol", "GC=F")
    assert bd._claim_columns_ok(bd._read_cache_csv(p), "GC=F")
    p = _cache_csv(tmp_path, "c_note.csv", "note1", "1")
    assert bd._claim_columns_ok(bd._read_cache_csv(p), "GC=F")


def test_oanda_claim_columns_refused(tmp_path):
    def body(header, value):
        rows = "".join(
            f"2026-01-05 {h:02d}:00:00+00:00,2600,2601,2599,"
            f"2600,10,{value}\n" for h in range(12))
        return f"ts,open,high,low,close,volume,{header}\n" + rows

    for header, value in [("symbol", "EURUSD"),
                          ("currency", "EUR"),
                          ("units", "cents")]:
        p = tmp_path / f"OANDA_XAU_USD_H1_{header}.csv"
        p.write_text(body(header, value))
        with pytest.raises(ValueError):
            idata._load_oanda(p)
    p = tmp_path / "OANDA_XAU_USD_H1_ok.csv"
    p.write_text(body("symbol", "XAU_USD"))
    assert len(idata._load_oanda(p)) == 12


# ------------------------------------------- fetch ticker dress
def test_fetch_multiindex_foreign_ticker_refused():
    f = _frame(12).rename(columns=str.title)
    f.columns = pd.MultiIndex.from_tuples(
        [(c, "SI=F") for c in f.columns])
    assert len(bd._clean_fetch(f, "GC=F")) == 0
    f.columns = pd.MultiIndex.from_tuples(
        [(c, "GC=F") for c in
         ("Open", "High", "Low", "Close", "Volume")])
    assert len(bd._clean_fetch(f, "GC=F")) == 12
    flat = _frame(12).rename(columns=str.title)
    assert len(bd._clean_fetch(flat, "GC=F")) == 12


# ---------------------------------------------- csv dialect dress
def test_cache_csv_dialect_cr_and_huge_header(tmp_path):
    hdr = ",open,high,low,close,volume"
    rows = [f"2026-01-05 {h:02d}:00:00+00:00,2600,2601,"
            f"2599,2600,10" for h in range(12)]
    p = tmp_path / "cr.csv"
    p.write_bytes(("\r".join([hdr] + rows) + "\r").encode())
    assert len(bd.clean_bars(bd._read_cache_csv(p))) == 12
    p = tmp_path / "huge.csv"
    p.write_text('"' + ("a\n" * 70000)
                 + 'x",open,high,low,close,volume\n'
                 + rows[0] + "\n")
    with pytest.raises(ValueError):  # was csv.Error crash
        bd._read_cache_csv(p)
    p = tmp_path / "decimal.csv"
    p.write_text(hdr + "\n" + "\n".join(
        r.replace("2600", "2600,5") for r in rows) + "\n")
    with pytest.raises(ValueError):
        bd._read_cache_csv(p)


def test_intel_hardlink_refused(tmp_path):
    hdr = "ts,open,high,low,close,volume\n"
    rows = "".join(
        f"2026-01-05 {h:02d}:00:00+00:00,2600,2601,2599,"
        f"2600,10\n" for h in range(12))
    src = tmp_path / "OANDA_XAU_USD_H1_src.csv"
    src.write_text(hdr + rows)
    dst = tmp_path / "OANDA_XAU_USD_H1_hard.csv"
    os.link(src, dst)
    with pytest.raises(ValueError):
        idata._load_oanda(dst)
    dst.unlink()  # src is single-link again: honest load
    assert len(idata._load_oanda(src)) == 12


def test_mt5_read_csv_bytes_link_and_fifo_refused(tmp_path):
    src = tmp_path / "real.csv"
    src.write_text("a,b\n1,2\n")
    link = tmp_path / "link.csv"
    link.symlink_to(src)
    with pytest.raises(ValueError):
        nd._read_csv_bytes(link, "link.csv", 1000)
    hard = tmp_path / "hard.csv"
    os.link(src, hard)
    with pytest.raises(ValueError):
        nd._read_csv_bytes(hard, "hard.csv", 1000)
    fifo = tmp_path / "fifo.csv"
    os.mkfifo(fifo)
    with pytest.raises(ValueError):  # never a blocking read
        nd._read_csv_bytes(fifo, "fifo.csv", 1000)
    solo = tmp_path / "solo.csv"
    solo.write_text("a,b\n1,2\n")
    assert nd._read_csv_bytes(solo, "solo.csv", 1000)


def test_path_dress_named_refusal():
    with pytest.raises(ValueError):
        bd.load_gold_h1(123)
    with pytest.raises(ValueError):
        nd.coverage_report(123)


# ------------------------------------------------- honest pins
def test_honest_vocab_extras_and_readonly_survive():
    f = _frame(24)
    for c in ("session_id", "pin_bar", "token_count",
              "fencing_token", "sweep_index", "planned_targets",
              "margin_used", "currency_pair", "stop_loss",
              "sweep_reversal", "fvg_midline"):
        f[c] = 1.0
    assert len(bd.clean_bars(f)) == 24
    assert bd._claim_columns_ok(f, "GC=F")
    ro = _frame(24)
    for c in ro.columns:
        ro[c].to_numpy().setflags(write=False)
    assert len(bd.clean_bars(ro)) == 24
    assert len(idata.sound_bars(ro)) == 24
    assert len(idata._aggregate(ro, "4h", 240,
                                lower_minutes=60)) == 6
    with pd.option_context("mode.copy_on_write", True):
        assert len(bd.clean_bars(_frame(24))) == 24


def test_honest_dtype_dress_survives_or_absent():
    f = _frame(12)
    f["close"] = pd.array([2600.0] * 12, dtype="Float64")
    assert len(bd.clean_bars(f)) == 12
    for dtype in ("category", "string", "boolean"):
        g = _frame(12)
        g["close"] = pd.array(
            [True] * 12 if dtype == "boolean"
            else [2600.0] * 12, dtype=dtype)
        assert len(bd.clean_bars(g)) == 0, dtype
    g = _frame(12)
    g["close"] = np.array([True] * 12)
    assert len(bd.clean_bars(g)) == 0
