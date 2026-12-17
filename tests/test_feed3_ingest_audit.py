"""Feed degenerate round 3, slice B: fx_ingest + mt5_native_data.

Corrupt input = absent or loud, never fabricated (1970 bars, bool
prices, invented spread) and never a bare crash.
"""
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.fx_ingest import (
    _canonical,
    bars_from_ticks,
    compose_method_frames,
    load_export_fx,
    load_histdata_m1,
    load_mt5_export_csv,
    resample_bars,
    validate_frame,
)
from goldenswing.backtest.mt5_native_data import (
    _normalize_bars,
    build_bars_from_ticks,
    coverage_report,
    dedupe_ticks,
    load_native_ticks,
    ticks_from_m1,
)

IDX = pd.date_range("2026-01-05", periods=3, freq="5min", tz="UTC")


def _bars(idx=IDX, **over):
    df = pd.DataFrame({"open": 1.085, "high": 1.086, "low": 1.084,
                       "close": 1.0855, "volume": 10.0,
                       "spread_price": 0.0001}, index=idx)
    for k, v in over.items():
        df[k] = v
    return df


# ---------------------------------------------------------- fx 9/10
def test_canonical_integer_index_no_1970_bars():
    df = _bars(idx=pd.RangeIndex(3))
    assert len(_canonical(df)) == 0
    df2 = _bars(idx=pd.Index([1700000000, 1700000300, 1700000600]))
    assert len(_canonical(df2)) == 0


def test_mt5_csv_epoch_int_time_no_1970_bars(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("time,open,high,low,close,volume,spread\n"
                 "1700000000,1.085,1.086,1.084,1.0855,10,12\n")
    assert len(load_mt5_export_csv(p)) == 0


def test_canonical_bool_complex_huge_absent_not_crash():
    for bad in (True, 1 + 2j, 10 ** 400):
        df = _bars()
        df["open"] = pd.Series([bad, 1.085, 1.085], index=IDX,
                               dtype=object)
        out = _canonical(df)
        assert len(out) == 2, bad
    # Bool volume/spread are unknown, not 1.0.
    out = _canonical(_bars(volume=[True, 10.0, 10.0],
                           spread_price=[True, 0.0001, 0.0001]))
    assert out["volume"].iloc[0] == 0.0
    assert np.isnan(out["spread_price"].iloc[0])


def test_canonical_duplicate_columns_no_crash():
    df = _bars()
    df = pd.concat([df, df[["high"]].rename(columns={"high": "high"})],
                   axis=1)
    assert list(df.columns).count("high") == 2
    out = _canonical(df)
    assert len(out) == 3


# ------------------------------------------------------------- fx 11
def test_bars_from_ticks_bool_empty_duplicate():
    ticks = pd.DataFrame({"bid": [True, 1.085, 1.086],
                          "ask": [1.086, 1.086, 1.087]}, index=IDX)
    bars = bars_from_ticks(ticks, "M15")
    assert len(bars) == 1 and bars["open"].iloc[0] == pytest.approx(1.085)
    empty = pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC"))
    assert len(bars_from_ticks(empty, "M5")) == 0
    dup = pd.DataFrame({"bid": [1.085, 1.086, 1.087],
                        "ask": [1.086, 1.087, 1.088]}, index=IDX)
    dup = pd.concat([dup, dup[["bid"]]], axis=1)
    assert len(bars_from_ticks(dup, "M15")) == 1


# ------------------------------------------------------------- fx 12
def test_validate_frame_junk_never_raises_and_fails():
    naive = _bars(idx=pd.date_range("2026-01-05", periods=3, freq="5min"))
    assert validate_frame(naive, "M5")["ok"] is False
    neg = _bars(volume=-5.0, spread_price=-0.1)
    assert validate_frame(neg, "M5")["ok"] is False
    epoch = _bars(idx=pd.date_range("1970-01-01", periods=3,
                                    freq="5min", tz="UTC"))
    assert validate_frame(epoch, "M5")["ok"] is False
    assert validate_frame(None, "M5")["ok"] is False
    assert validate_frame(_bars(), ["M5"])["ok"] is False
    dup = pd.concat([_bars(), _bars()[["high"]]], axis=1)
    assert validate_frame(dup, "M5")["ok"] is False
    assert validate_frame(_bars(), "M5")["ok"] is True


# ------------------------------------------------------------- fx 13
def test_single_bar_resample_refused():
    one_d1 = _bars(idx=pd.DatetimeIndex(["2026-01-05"], tz="UTC"))
    with pytest.raises(ValueError):
        resample_bars(one_d1, "M5")
    with pytest.raises(ValueError):
        compose_method_frames(one_d1, "M1")


# ------------------------------------------------------------- fx 14
def _export_zip(tmp_path, manifest, members):
    p = tmp_path / "fx.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        for name, body in members:
            zf.writestr(name, body)
    return p


_CSV = ("time,open,high,low,close,volume,real_volume,spread\n"
        "2026-01-05 00:00:00+00:00,1.085,1.086,1.084,1.0855,10,0,12\n")


def _manifest(tf="M5", count=1):
    return {"symbols": {"EURUSD": {
        "broker_symbol": "EURUSDm", "point": 0.00001,
        "bars": {tf: {"count": count}}}}}


def test_load_export_fx_clean_errors(tmp_path):
    # Missing member.
    with pytest.raises(ValueError, match="EURUSD"):
        load_export_fx(_export_zip(tmp_path, _manifest(), []))
    # Forged tf / negative count.
    with pytest.raises(ValueError):
        load_export_fx(_export_zip(tmp_path, _manifest(tf="../../x"),
                                   [("mt5-EURUSDm-../../x-a.csv", _CSV)]))
    with pytest.raises(ValueError):
        load_export_fx(_export_zip(tmp_path, _manifest(count=-1),
                                   [("mt5-EURUSDm-M5-a.csv", _CSV)]))
    # Manifest shape drift.
    for bad in ([], {}, {"symbols": []},
                {"symbols": {"EURUSD": {"bars": {}}}}):
        with pytest.raises(ValueError):
            load_export_fx(_export_zip(tmp_path, bad, []))
    # Duplicate zip members: loud, not silent first-wins.
    with pytest.raises(ValueError, match="duplicate"):
        load_export_fx(_export_zip(
            tmp_path, _manifest(),
            [("mt5-EURUSDm-M5-a.csv", _CSV),
             ("mt5-EURUSDm-M5-a.csv", _CSV)]))
    # Sound archive still loads.
    frames, _ = load_export_fx(_export_zip(
        tmp_path, _manifest(), [("mt5-EURUSDm-M5-a.csv", _CSV)]))
    assert len(frames["EURUSD"]["M5"]) == 1


# ------------------------------------------------------------- fx 15
def test_histdata_shape_drift_loud(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("20260105 000000;1,08500;1,08600;1,08400;1,08550;0\n"
                 "20260105 000100;1,08510;1,08610;1,08410;1,08560;0\n")
    with pytest.raises(ValueError):
        load_histdata_m1(p)
    p.write_text("20260105 000000;1.085;1.086;1.084;1.0855;0;EXTRA\n")
    with pytest.raises(ValueError):
        load_histdata_m1(p)


# --------------------------------------------------------- native 16
def test_coverage_symbol_glob_and_traversal_rejected(tmp_path):
    (tmp_path / "MT5_EURUSD_M5_native.csv").write_text(
        "time,open,high,low,close,volume\n"
        "2026-01-05,1.085,1.086,1.084,1.0855,10\n")
    for sym in ("*", "x/../../SECRET", "../EURUSD", "EUR/USD",
                "EUR?SD", ""):
        with pytest.raises(ValueError):
            coverage_report(tmp_path, sym)


# --------------------------------------------------------- native 17
def test_coverage_empty_and_junk_file_missing_not_crash(tmp_path):
    (tmp_path / "MT5_XAUUSDm_M5_native.csv").write_text(
        "time,open,high,low,close,volume\n")
    cov = coverage_report(tmp_path, "XAUUSDm")
    assert cov["M5"].missing is True
    (tmp_path / "MT5_XAUUSDm_M5_native.csv").write_text(
        "time,open,high,low,close,volume\n"
        "not-a-time,1,2,0.5,1.5,10\n")
    cov = coverage_report(tmp_path, "XAUUSDm")
    assert cov["M5"].missing is True
    (tmp_path / "MT5_XAUUSDm_M5_native.csv").write_text(
        "time,open,high,low,close,volume\n"
        ",1,2,0.5,1.5,10\n")
    assert coverage_report(tmp_path, "XAUUSDm")["M5"].missing is True


# --------------------------------------------------------- native 18
def test_normalize_spread_unknown_not_fabricated():
    raw = pd.DataFrame({"time": ["2026-01-05", "2026-01-05 00:05"],
                        "open": 100.0, "high": 101.0, "low": 99.0,
                        "close": 100.5})
    out = _normalize_bars(raw, "x.csv")
    assert out["spread"].isna().all()
    assert out["volume"].isna().all()
    raw["spread"] = [np.nan, -1.0]
    raw["volume"] = [True, 10.0]
    out = _normalize_bars(raw, "x.csv")
    assert out["spread"].isna().all()
    assert np.isnan(out["volume"].iloc[0])


# --------------------------------------------------------- native 19
def _tick_file(tmp_path, body, name="MT5_XAUUSDm_ticks.csv"):
    (tmp_path / name).write_text(body)
    return tmp_path


def test_load_native_ticks_real_volume_and_corrupt_absent(tmp_path):
    _tick_file(tmp_path,
               "time,bid,ask,volume,real_volume\n"
               "2026-01-05 00:00:00+00:00,100.0,100.2,5,42\n"
               "2026-01-05 00:00:01+00:00,True,100.2,5,42\n"
               "1700000000,100.0,100.2,5,42\n")
    ticks = load_native_ticks(tmp_path, "XAUUSDm")
    assert len(ticks) == 1
    assert ticks[0]["tick_volume"] == 5.0
    assert ticks[0]["real_volume"] == 42.0


def test_load_native_ticks_missing_or_duplicate_columns_loud(tmp_path):
    _tick_file(tmp_path, "time,volume\n2026-01-05,5\n")
    with pytest.raises(ValueError):
        load_native_ticks(tmp_path, "XAUUSDm")
    _tick_file(tmp_path, "bid,ask\n100,100.2\n")
    with pytest.raises(ValueError):
        load_native_ticks(tmp_path, "XAUUSDm")
    _tick_file(tmp_path,
               "time,time,bid,ask\n"
               "2026-01-05,2026-01-06,100,100.2\n")
    with pytest.raises(ValueError):
        load_native_ticks(tmp_path, "XAUUSDm")


# --------------------------------------------------------- native 20
def test_normalize_bool_epoch_complex_huge_duplicate():
    base = {"time": ["2026-01-05"], "open": [100.0], "high": [101.0],
            "low": [99.0], "close": [100.5], "volume": [10.0]}
    for bad in (True, 1 + 2j, 10 ** 400):
        raw = pd.DataFrame(base)
        raw["open"] = pd.Series([bad], dtype=object)
        with pytest.raises(ValueError):
            _normalize_bars(raw, "x.csv")
    raw = pd.DataFrame({**base, "time": [1700000000]})
    with pytest.raises(ValueError):
        _normalize_bars(raw, "x.csv")
    raw = pd.DataFrame(base)
    raw = pd.concat([raw, raw[["high"]]], axis=1)
    assert len(_normalize_bars(raw, "x.csv")) == 1


def test_build_bars_bool_duplicate_and_dedupe_list():
    ticks = pd.DataFrame({"time": IDX, "bid": [True, 100.0, 100.1],
                          "ask": [100.2, 100.2, 100.3],
                          "volume": [1.0, 1.0, 1.0]})
    bars = build_bars_from_ticks(ticks, "M15")
    assert bars["open"].iloc[0] == pytest.approx(100.0)
    dup = pd.concat([ticks.assign(bid=[100.0, 100.0, 100.1]),
                     ticks[["bid"]]], axis=1)
    assert len(build_bars_from_ticks(dup, "M15")) == 1
    with pytest.raises((TypeError, ValueError)):
        dedupe_ticks([{"time": IDX[0]}])


def test_ticks_from_m1_bool_bar_mints_nothing():
    # Multi-bar M1-spaced frame: a single bar cannot prove M1
    # granularity and mints nothing regardless (bt7c guard), so
    # the bool/dup contract needs a provable M1 tape (battery45).
    idx = pd.date_range("2026-01-05", periods=3, freq="1min",
                        tz="UTC")
    m1 = pd.DataFrame({"open": [True] * 3, "high": [2.0] * 3,
                       "low": [0.5] * 3, "close": [1.5] * 3},
                      index=idx)
    assert ticks_from_m1(m1) == []
    dup = pd.concat([m1.assign(open=[1.0] * 3), m1[["open"]]],
                    axis=1)
    assert len(ticks_from_m1(dup)) == 12
