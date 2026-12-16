"""Data lane audit: corrupt bar/tick = absent, no downward resample,
no forming-bar lookahead, caches never served corrupt."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as bd
from goldenswing.backtest import fx_ingest as fx
from goldenswing.backtest import mt5_native_data as nd
from goldenswing.backtest.mtf12 import resample_bars as mtf12_resample
from goldenswing.feed.oanda import OandaFeedConfig, normalize_oanda_candles, sanity_gate
from goldenswing.intelligence.data import _aggregate
from goldenswing.live.derived_frames import derive_h2, derive_owned_new
from goldenswing.modes import data as md

IDX = pd.date_range("2026-01-05", periods=6, freq="1h", tz="UTC")
CLEAN = pd.DataFrame(
    {"open": [100.0] * 6, "high": [101.0] * 6, "low": [99.0] * 6,
     "close": [100.5] * 6, "volume": [1.0] * 6}, index=IDX)


def _corrupt():
    df = CLEAN.copy()
    df.iloc[2] = [np.inf, np.inf, -5.0, np.nan, -3.0]
    df.iloc[3] = [-100.0, -99.0, -101.0, -100.0, np.inf]
    return df


def test_clean_bars_corrupt_absent_sorted_deduped():
    out = bd.clean_bars(_corrupt().iloc[::-1])
    assert len(out) == 4  # 2 corrupt absent, unsorted sorted
    assert out.index.is_monotonic_increasing
    assert np.isfinite(out.to_numpy()).all()
    assert (out["volume"] >= 0).all()
    assert len(bd.clean_bars(pd.DataFrame({"a": [1]}))) == 0
    assert len(bd.clean_bars(None)) == 0


def test_corrupt_cache_never_served(tmp_path):
    p = tmp_path / "c.csv"
    pd.concat([_corrupt()] * 300).iloc[::-1].to_csv(p)
    # Cleaned cache is too thin -> vendored fallback, feed named.
    df = bd.load_gold_h1(p)
    assert df.attrs["feed"] == "oanda_vendored"
    assert np.isfinite(df[["open", "high", "low", "close"]]
                       .to_numpy()).all()
    assert md._load_cached(p) is None
    pd.DataFrame({"a": range(2000)},
                 index=pd.date_range("2026-01-01", periods=2000,
                                     freq="1h", tz="UTC")).to_csv(p)
    assert list(bd.load_gold_h1(p).columns) == [
        "open", "high", "low", "close", "volume"]


def test_fx_downward_resample_refused_and_corrupt_absent():
    with pytest.raises(ValueError):
        fx.resample_bars(CLEAN.assign(spread_price=0.2), "M5")
    cf = _corrupt().assign(spread_price=[0.2, np.inf, -1, np.nan,
                                         0.2, 0.2])
    out = fx.resample_bars(cf, "H4")
    assert np.isfinite(out[["open", "high", "low", "close", "volume"]]
                       .to_numpy()).all()
    assert (out["spread_price"].dropna() > 0).all()
    rep = fx.validate_frame(cf.assign(spread_price=np.inf), "H1")
    assert rep["ok"] is False and rep["ohlc_violations"] == 2
    assert rep["median_spread_price"] is None


def test_fx_ticks_and_point_discipline(tmp_path):
    ticks = pd.DataFrame(
        {"bid": [100.0, np.inf, -50.0, 100.0],
         "ask": [100.2, np.inf, -49.0, 99.0]},
        index=pd.date_range("2026-01-05", periods=4, freq="1min",
                            tz="UTC"))
    bars = fx.bars_from_ticks(ticks, "M5")
    assert bars[["open", "high", "low", "close"]].iloc[0].tolist() == \
        [100.0] * 4
    with pytest.raises(ValueError):
        fx.bars_from_ticks(pd.DataFrame({"bid": [1.0], "ask": [1.1]}),
                           "M5")
    p = tmp_path / "x.csv"
    CLEAN.assign(spread=24).rename_axis("time").to_csv(p)
    for point in (-0.001, np.inf, np.nan, "x", True):
        with pytest.raises(ValueError):
            fx.load_mt5_export_csv(p, point=point)
    with pytest.raises(ValueError):
        fx.digits_from_price_strings([None, 1.5, "junk"])


def test_oanda_normalize_exact_complete_and_sound():
    payload = {"candles": [
        {"time": "2026-01-05T00:00:00Z", "complete": True,
         "volume": -5,
         "mid": {"o": "100", "h": "inf", "l": "99", "c": "100"}},
        {"time": "2026-01-05T01:00:00Z", "complete": "false",
         "volume": 1,
         "mid": {"o": "100", "h": "101", "l": "99", "c": "100"}},
        {"time": "2026-01-05T02:00:00Z", "complete": True, "volume": 1,
         "mid": {"o": "-100", "h": "-99", "l": "-101", "c": "-100"}},
        {"time": "2026-01-05T03:00:00Z", "complete": True, "volume": 2,
         "mid": {"o": "100", "h": "101", "l": "99", "c": "100.5"}},
    ]}
    out = normalize_oanda_candles(payload)
    assert len(out) == 1 and out["close"].iloc[0] == 100.5
    assert len(normalize_oanda_candles([])) == 0
    assert len(normalize_oanda_candles({"candles": "junk"})) == 0


def test_sanity_gate_nan_inf_rejected():
    df = CLEAN.copy()
    df.iloc[0] = [np.nan] * 5
    df.iloc[1] = [100.0, np.inf, 99.0, 100.0, 1.0]
    clean, rej, _ = sanity_gate(df, None, OandaFeedConfig())
    assert len(clean) == 4 and rej == 2
    ref = pd.concat([CLEAN.assign(high=np.inf)] * 4)
    clean, rej, _ = sanity_gate(CLEAN, ref, OandaFeedConfig(
        max_range_atr_mult=np.nan, max_gap_atr_mult=np.inf))
    assert len(clean) == 6  # corrupt ref = no statistical context


def test_aggregate_derived_degenerate():
    assert len(_aggregate(CLEAN.drop(columns=["volume"]), "2h", 120)) == 3
    assert len(_aggregate(CLEAN, "2h", 120,
                          pd.Timestamp("2026-01-06"))) == 3
    with pytest.raises(ValueError):
        _aggregate(CLEAN, "2h", -60, IDX[0])
    assert len(derive_h2(CLEAN, as_of=pd.Timestamp("2026-01-06"))) == 3
    out = derive_owned_new({"H1": CLEAN},
                           {"H2": pd.Timestamp("2026-01-05")})
    assert len(out["H2"]) == 2
    assert derive_owned_new(None, None) == {}


def test_native_corrupt_absent_or_loud():
    bad = pd.DataFrame(
        {"time": IDX, "open": [100, np.nan, -100, 100, 100, 100],
         "high": [101, np.inf, -99, 101, 101, 101],
         "low": [99, 99, -101, 99, 99, 99],
         "close": [100, 100, -100, 100, 100, 100],
         "volume": [1, -1, np.inf, 1, 1, 1],
         "spread": [-1, 1, 1, 1, 1, 1]})
    with pytest.raises(ValueError, match="OHLC-violating"):
        nd._normalize_bars(bad, "x")
    ticks = pd.DataFrame(
        {"time": pd.date_range("2026-01-05", periods=4, freq="1min",
                               tz="UTC"),
         "bid": [100.0, np.inf, -50.0, np.nan],
         "ask": [100.2, 101.0, -49.0, 100.0],
         "volume": [1.0, np.inf, -2.0, 1.0]})
    bars = nd.build_bars_from_ticks(ticks, "M5")
    assert bars[["open", "high", "low", "close"]].iloc[0].tolist() == \
        [100.0] * 4
    assert np.isfinite(bars.to_numpy()).all()
    with pytest.raises(ValueError):
        nd.build_bars_from_ticks(ticks, "H1",
                                 server_utc_offset_hours=np.inf)
    m1 = _corrupt().set_axis(pd.date_range(
        "2026-01-05", periods=6, freq="1min", tz="UTC"))
    assert len(nd.ticks_from_m1(m1)) == 16  # 4 sound bars x4


def test_mtf12_resample_unsorted_corrupt_downward():
    shuffled = _corrupt().sample(frac=1.0, random_state=1)
    out = mtf12_resample(shuffled, "H4")
    # bt6: buckets left partial by corrupt bars are absent, never
    # dressed as full H4 bars; whatever survives is finite.
    assert np.isfinite(out[["open", "high", "low", "close"]]
                       .to_numpy()).all()
    with pytest.raises(ValueError):
        mtf12_resample(CLEAN, "M5")
