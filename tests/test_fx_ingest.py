"""FX ingest: canonical shape, spread discipline, timezone honesty."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.fx_ingest import (
    bars_from_ticks,
    compose_method_frames,
    digits_from_price_strings,
    load_histdata_m1,
    load_mt5_export_csv,
    merge_bid_ask_bars,
    normalize_symbol,
    resample_bars,
    validate_frame,
)


def _m1_frame(n=60 * 24, start="2026-01-05", spread=0.0001):
    idx = pd.date_range(start, periods=n, freq="1min", tz="UTC")
    base = 1.085 + np.arange(n) * 0.00001
    return pd.DataFrame({
        "open": base, "high": base + 0.0002, "low": base - 0.0002,
        "close": base + 0.00005, "volume": 10.0,
        "spread_price": spread}, index=idx)


def test_normalize_symbol():
    assert normalize_symbol("EUR/USD") == ("EURUSD", "EUR/USD")
    assert normalize_symbol("EUR_USD")[0] == "EURUSD"
    assert normalize_symbol("EURUSDm") == ("EURUSD", "EURUSDm")
    assert normalize_symbol("usdjpy")[0] == "USDJPY"
    with pytest.raises(ValueError):
        normalize_symbol("XAUUSDx1")


def test_mt5_export_spread_needs_measured_point(tmp_path):
    p = tmp_path / "mt5-M5.csv"
    p.write_text(
        "time,open,high,low,close,volume,real_volume,spread\n"
        "2026-01-05 00:00:00+00:00,1.08500,1.08520,1.08490,"
        "1.08510,100,0,12\n"
        "2026-01-05 00:05:00+00:00,1.08510,1.08530,1.08500,"
        "1.08520,90,0,0\n")
    no_point = load_mt5_export_csv(p)
    # Points preserved, price spread honestly unknown — never faked.
    assert no_point["spread_points"].tolist() == [12.0, 0.0]
    assert no_point["spread_price"].isna().all()
    with_point = load_mt5_export_csv(p, point=0.00001)
    assert with_point["spread_price"].iloc[0] == pytest.approx(0.00012)
    # 0 points = not reported, stays NaN even with a point.
    assert np.isnan(with_point["spread_price"].iloc[1])


def test_histdata_m1_est_to_utc_no_spread(tmp_path):
    p = tmp_path / "DAT_ASCII_EURUSD_M1_202601.csv"
    p.write_text("20260105 000000;1.08500;1.08520;1.08490;1.08510;0\n"
                 "20260105 000100;1.08510;1.08530;1.08500;1.08520;0\n")
    df = load_histdata_m1(p)
    # Fixed EST (UTC-5): 00:00 EST is 05:00 UTC, all year.
    assert df.index[0] == pd.Timestamp("2026-01-05 05:00", tz="UTC")
    assert df["spread_price"].isna().all()


def test_ticks_to_bars_real_spread():
    idx = pd.date_range("2026-01-05", periods=10, freq="30s", tz="UTC")
    ticks = pd.DataFrame({"bid": 1.085 + np.arange(10) * 0.00001,
                          "ask": 1.0851 + np.arange(10) * 0.00001},
                         index=idx)
    bars = bars_from_ticks(ticks, "M5")
    assert len(bars) == 1
    assert bars["spread_price"].iloc[0] == pytest.approx(0.0001)
    assert bars["open"].iloc[0] == pytest.approx(1.085)


def test_merge_bid_ask_bars():
    idx = pd.date_range("2026-01-05", periods=3, freq="5min", tz="UTC")
    bid = pd.DataFrame({"open": 1.085, "high": 1.086, "low": 1.084,
                        "close": [1.0851, 1.0852, 1.0853],
                        "volume": 5.0}, index=idx)
    ask = bid.copy()
    ask["close"] = bid["close"] + 0.00012
    out = merge_bid_ask_bars(bid, ask)
    assert out["spread_price"].tolist() == pytest.approx([0.00012] * 3)
    assert out["close"].tolist() == bid["close"].tolist()


def test_compose_method_frames_and_validate():
    # Three whole trading days from the Sunday 18:00 ET open
    # (23:00Z winter): the old single UTC day split 276+12
    # across trading days and its median read 144, not a day
    # (battery3 lane 2026-12-13).
    frames = compose_method_frames(
        _m1_frame(60 * 24 * 3, start="2026-01-04 23:00"), "M1")
    # H4 buckets floor to the UTC epoch grid, so the 23:00Z
    # start adds one partial bucket: 19, not 18.
    assert {tf: len(f) for tf, f in frames.items()} == {
        "M5": 864, "M15": 288, "H1": 72, "H4": 19}
    assert frames["H4"]["source_bars"].iloc[0] == 60
    assert frames["H4"]["source_bars"].iloc[1] == 240
    rep = validate_frame(frames["M5"], "M5")
    assert rep["ok"] and rep["ohlc_violations"] == 0
    assert rep["median_bars_per_trading_day"] == 288
    assert rep["spread_coverage_pct"] == 100.0
    assert rep["median_spread_price"] == pytest.approx(0.0001)


def test_resample_rejects_unknown_tf_and_validate_flags_bad_ohlc():
    with pytest.raises(ValueError):
        resample_bars(_m1_frame(10), "M3")
    bad = _m1_frame(10)
    bad.iloc[3, bad.columns.get_loc("high")] = 0.5
    rep = validate_frame(bad, "M1")
    assert rep["ok"] is False and rep["ohlc_violations"] == 1


def test_digits_measured_from_artifact():
    assert digits_from_price_strings(["1.08505", "1.08510"]) == 5
    assert digits_from_price_strings(["151.234"]) == 3
    assert digits_from_price_strings(["3721.496"]) == 3
