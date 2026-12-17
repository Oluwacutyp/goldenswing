"""Data round4 slice A: degenerate inputs must fail closed in the
backtest bars loaders — no fabricated bars from string/bool/epoch/
huge/future values, no cache served outside its window or with
corrupt rows, no path traversal via symbol/granularity, no
unbounded pagination/chunk loops."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as bd
from goldenswing.backtest import fx_ingest as fx
from goldenswing.backtest import mt5_fetch as mf
from goldenswing.backtest import mt5_native_data as nd
from goldenswing.backtest import mtf_data as mtf

IDX = pd.date_range("2026-01-05", periods=4, freq="1h", tz="UTC")
CLEAN = pd.DataFrame(
    {"open": [100.0] * 4, "high": [101.0] * 4, "low": [99.0] * 4,
     "close": [100.5] * 4, "volume": [1.0] * 4}, index=IDX)
HUGE = CLEAN.assign(open=1e308, high=1e308, low=1e308, close=1e308)
FUTURE = pd.date_range("2200-01-01", periods=4, freq="1h", tz="UTC")


# --------------------------------------------------------------- data.py
def test_clean_bars_string_prices_and_epoch_index_fabricate_nothing():
    s = CLEAN.copy()
    s[["open", "high", "low", "close"]] = "100"
    assert len(bd.clean_bars(s)) == 0  # string price is not a measurement
    epoch_ns = [1767571200000000000 + i * 3600000000000 for i in range(4)]
    assert len(bd.clean_bars(CLEAN.set_axis(epoch_ns))) == 0
    assert len(bd.clean_bars(CLEAN.set_axis([True] * 4))) == 0
    # case-variant duplicate OHLC columns are ambiguous, not last-wins
    dup = pd.concat([CLEAN, CLEAN[["open"]].rename(
        columns={"open": "Open"})], axis=1)
    assert len(bd.clean_bars(dup)) == 0
    # clean frame still passes, and output does not alias the input
    out = bd.clean_bars(CLEAN)
    assert len(out) == 4
    out.iloc[0, 0] = -1.0
    assert CLEAN.iloc[0, 0] == 100.0


def test_clean_ohlcv_bool_epoch_huge_rejected():
    b = CLEAN.copy()
    b[["open", "high", "low", "close"]] = True
    assert len(bd._clean_ohlcv(b)) == 0  # True is not a $1 bar
    assert len(bd._clean_ohlcv(CLEAN.set_axis(range(4)))) == 0
    assert len(bd._clean_ohlcv(HUGE)) == 0
    assert len(bd._clean_ohlcv(CLEAN.set_axis(FUTURE))) == 0
    assert bd.load_peer_h1(["silver"]) is None
    assert bd.load_peer_h1(123) is None


# ----------------------------------------------------------- fx_ingest.py
def test_fx_canonical_huge_future_string_absent():
    assert len(fx._canonical(HUGE.assign(spread_price=0.2))) == 0
    assert len(fx._canonical(
        CLEAN.set_axis(FUTURE).assign(spread_price=0.2))) == 0
    assert len(fx._canonical(
        CLEAN.assign(open="100", spread_price=0.2))) == 0
    out = fx._canonical(CLEAN.assign(volume=1e308, spread_price=1e308))
    assert len(out) == 4
    assert (out["volume"] == 0).all()          # impossible vol -> 0
    assert out["spread_price"].isna().all()    # impossible spread -> NaN
    rep = fx.validate_frame(
        HUGE.set_axis(FUTURE).assign(spread_price=0.2), "H1")
    assert rep["ok"] is False


def test_fx_ticks_bucketed_on_utc_not_local_clock():
    # 00:15/00:45 EST = 05:15/05:45 UTC: one UTC H4 bucket (04:00Z),
    # not the NY-midnight bucket (05:00Z) a local resample produces.
    ticks = pd.DataFrame(
        {"bid": [100.0, 100.1], "ask": [100.2, 100.3]},
        index=pd.date_range("2026-01-05 00:15", periods=2, freq="30min",
                            tz="America/New_York"))
    bars = fx.bars_from_ticks(ticks, "H4")
    assert list(bars.index) == [pd.Timestamp("2026-01-05 04:00", tz="UTC")]


def test_fx_replay_and_digits_fail_closed():
    out = fx.to_replay_frame(CLEAN.assign(open=np.inf).iloc[::-1])
    assert len(out) == 0  # corrupt bar never reaches replay
    good = fx.to_replay_frame(CLEAN.assign(spread_price=0.2))
    assert len(good) == 4 and good["time"].is_monotonic_increasing
    assert len(fx.to_replay_frame(None)) == 0
    with pytest.raises(ValueError):
        fx.digits_from_price_strings(["1." + "0" * 5000])


def test_export_fx_count_lie_rejected(tmp_path):
    import io
    import json
    import zipfile
    buf = io.StringIO()
    CLEAN.rename_axis("time").assign(spread=20).to_csv(buf)
    manifest = {"symbols": {"EURUSD": {
        "broker_symbol": "EURUSDm", "point": 0.00001,
        "bars": {"H1": {"count": 999999}}}}}
    zp = tmp_path / "x.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("mt5-EURUSDm-H1-2026.csv", buf.getvalue())
    with pytest.raises(ValueError):
        fx.load_export_fx(zp)


# ------------------------------------------------------ mt5_native_data.py
def test_native_huge_future_and_volume_overflow():
    bad = pd.DataFrame({"time": IDX, "open": 1e308, "high": 1e308,
                        "low": 1e308, "close": 1e308})
    with pytest.raises(ValueError):
        nd._normalize_bars(bad, "x")
    fut = pd.DataFrame({"time": FUTURE, "open": 100.0, "high": 101.0,
                        "low": 99.0, "close": 100.0})
    with pytest.raises(ValueError):
        nd._normalize_bars(fut, "x")
    ticks = pd.DataFrame({"time": IDX, "bid": 100.0, "ask": 100.2,
                          "volume": 1e308})
    bars = nd.build_bars_from_ticks(ticks, "H4")
    assert np.isfinite(bars["volume"]).all()
    assert (bars["volume"] <= 1e15).all()
    huge_ticks = ticks.assign(bid=1e308, ask=1e308, volume=1.0)
    assert len(nd.build_bars_from_ticks(huge_ticks, "H4")) == 0


def test_ticks_from_m1_no_negative_or_unsorted_proxy():
    tiny = CLEAN.assign(open=0.05, high=0.05, low=0.05, close=0.05)
    assert nd.ticks_from_m1(tiny) == []  # bid would be negative
    assert nd.ticks_from_m1(HUGE) == []
    m1 = CLEAN.set_axis(pd.date_range(
        "2026-01-05", periods=len(CLEAN), freq="1min", tz="UTC"))
    ticks = nd.ticks_from_m1(m1.iloc[::-1])
    times = [t["time"] for t in ticks]
    assert times == sorted(times) and len(ticks) == 16


# ------------------------------------------------------------- mtf_data.py
def test_mtf_granularity_traversal_and_junk_ranges():
    with pytest.raises(ValueError):
        mtf._cache_path("../../etc/passwd", "2026-01-01", "2026-02-01")
    with pytest.raises(ValueError):
        mtf.load_oanda("H1", None, "2026-02-01")
    with pytest.raises(ValueError):
        mtf.fetch_oanda_range("../../x", "H1", "2026-01-01", "2026-01-02")
    with pytest.raises(ValueError):
        mtf.fetch_oanda_range("XAU_USD", "H1", 1767571200000000000,
                              "2026-01-06")
    with pytest.raises(ValueError):
        mtf.fetch_ltf_window(IDX[0], "M5", bars_before=1e308)
    with pytest.raises(ValueError):
        mtf.fetch_ltf_window(1767571200000000000, "M5", 1, 1)
    with pytest.raises(ValueError):
        mtf.fetch_ltf_window(IDX[0], "M5", bars_before=1.5)


def test_mtf_cache_outside_window_not_served(tmp_path, monkeypatch):
    monkeypatch.setattr(mtf, "DATA_DIR", tmp_path)
    cp = mtf._cache_path("H1", "2026-01-01", "2026-01-10")
    # Cache file for the Jan window actually holds June bars.
    june = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 1.0},
        index=pd.date_range("2026-06-01", periods=300, freq="1h",
                            tz="UTC"))
    june.to_csv(cp)
    jan = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 1.0},
        index=pd.date_range("2026-01-01", periods=200, freq="1h",
                            tz="UTC"))
    monkeypatch.setattr(mtf, "fetch_oanda_range",
                        lambda *a, **k: jan)
    out = mtf.load_oanda("H1", "2026-01-01", "2026-01-10")
    assert out.index.max() < pd.Timestamp("2026-02-01", tz="UTC")


# ------------------------------------------------------------- mt5_fetch.py
def test_fetch_offset_and_window_degenerates():
    class TI:
        timezone = float("inf")

    class M:
        def terminal_info(self):
            return TI()
    assert mf._server_utc_offset_hours(M()) == 0.0
    TI.timezone = True
    assert mf._server_utc_offset_hours(M()) == 0.0
    TI.timezone = 10 ** 9  # seconds -> absurd offset, unusable
    assert mf._server_utc_offset_hours(M()) == 0.0
    for years in (-1, 0, float("nan"), True, 10 ** 6):
        with pytest.raises(ValueError):
            mf.default_window(years=years)
    with pytest.raises(ValueError):
        mf.default_window(end=pd.NaT)


def _write_cache(tmp_path, *, corrupt=False, junk_time=False):
    idx = pd.date_range("2025-01-01", periods=72, freq="1h", tz="UTC")
    # Honest per-TF density (battery45): the same hourly frame in
    # every TF file is sparse M1/M5 tape, not cover.
    minutes = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60,
               "H4": 240, "D1": 1440, "W1": 10080, "MN1": 43200}
    for tf in mf.REQUIRED_TFS:
        tf_idx = pd.date_range("2025-01-01", "2025-01-03 23:00",
                               freq=f"{minutes[tf]}min", tz="UTC")
        bars = pd.DataFrame(
            {"time": tf_idx, "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.5, "tick_volume": 1,
             "spread": 20, "real_volume": 0})
        if corrupt:
            bars.loc[0, "open"] = np.inf
        if junk_time:
            bars["time"] = "junk"
        bars.to_csv(tmp_path / f"MT5_X_{tf}_native.csv", index=False)
    pd.DataFrame({"time": idx, "bid": 100.0, "ask": 100.2,
                  "volume": 1.0}).to_csv(
        tmp_path / "MT5_X_ticks.csv", index=False)
    return pd.Timestamp("2025-01-01", tz="UTC"), \
        pd.Timestamp("2025-01-03", tz="UTC")


def test_cache_covers_corrupt_or_junk_is_not_cover(tmp_path):
    start, end = _write_cache(tmp_path)
    assert mf._cache_covers(tmp_path, "X", start, end) is True
    _write_cache(tmp_path, corrupt=True)
    assert mf._cache_covers(tmp_path, "X", start, end) is False
    _write_cache(tmp_path, junk_time=True)
    assert mf._cache_covers(tmp_path, "X", start, end) is False
    assert mf._cache_covers_tick_window(tmp_path, "X") is None


def test_fetch_symbol_traversal_and_chunk_degenerates(tmp_path):
    start, end = _write_cache(tmp_path)
    for kwargs in ({"symbol": "../../evil"},
                   {"symbol": "X", "tick_chunk_days": 0},
                   {"symbol": "X", "tick_chunk_days": -3},
                   {"symbol": "X", "tick_chunk_days": True}):
        with pytest.raises(ValueError):
            mf.fetch_mt5_native(start=start, end=end,
                                cache_dir=tmp_path,
                                mt5_module=object(), **kwargs)
    with pytest.raises(ValueError):
        mf.fetch_mt5_native("X", end, start, tmp_path,
                            mt5_module=object())
