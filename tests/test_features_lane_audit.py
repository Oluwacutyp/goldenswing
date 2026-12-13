"""Features lane audit: degenerate inputs are absent, never evidence.

Every test here failed on main 2c86785: config values that crashed
rolling windows or indexed FUTURE bars (negative displacement / ROC /
pivot lag), corrupt bars minting signals (inf high -> rejection wick,
inf ATR -> at_fib, one NaN close poisoning Wilder RSI forever, VWAP
cum poisoned for the session), a daily peer's close visible from
01:00 on its own day, direction-0 gates voting, and traps crashing
on an empty frame.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from conftest import closes_df

from goldenswing.features import (
    FeatureConfig,
    aoc,
    bollinger,
    divergence,
    fibonacci,
    gating,
    ichimoku,
    mtf,
    relstrength,
    supply_demand,
    traps,
    volume,
)
from goldenswing.features.common import align_peer_close, ohlcv_arrays
from goldenswing.features.state import FibState
from goldenswing.reader import MarketReader


def _series(n=300, seed=11):
    rng = np.random.default_rng(seed)
    closes = 2000 + np.cumsum(rng.normal(0, 3, n))
    return closes_df(list(closes))


# ---------------------------------------------------------------- config
@pytest.mark.parametrize("kw", [
    {"bb_period": 0}, {"bb_period": -1}, {"tenkan_period": 0},
    {"amd_range_bars": 0}, {"vol_window": 0}, {"bb_mult": np.nan},
    {"bb_mult": -2.0}, {"aoc_recency_half_life": 0},
    {"aoc_recency_half_life": -5}, {"sd_max_zones": -1},
    {"tl_max_lines": -1}, {"aoc_max_zones": -1},
    {"bb_pct_window": 0}, {"rs_pct_window": -5},
    {"displacement": -26}, {"rs_roc_bars": -24}, {"sd_pre_bars": -5},
    {"div_pivot_right": -2}, {"div_pivot_left": -3},
])
def test_degenerate_config_never_crashes_engine(kw):
    from goldenswing.features import FeatureEngine
    df = _series()
    states = MarketReader().read(df)
    out = FeatureEngine(FeatureConfig(**kw)).compute(df, states)
    assert len(out) == len(df)


def test_negative_displacement_cannot_see_future():
    df = _series()
    states = MarketReader().read(df)
    cfg = FeatureConfig(displacement=-26)
    assert cfg.displacement == 0
    full = ichimoku.compute(df, states, cfg)
    trunc = ichimoku.compute(df.iloc[:200], states[:200], cfg)
    assert full[199].d1_position == trunc[199].d1_position
    assert full[199].position == trunc[199].position


def test_switch_string_false_disables():
    assert FeatureConfig(bollinger="false").bollinger is False
    assert FeatureConfig(bollinger="true").bollinger is True


# ------------------------------------------------------------ corrupt bars
def test_corrupt_bar_is_absent_everywhere():
    df = _series()
    df.iloc[200, df.columns.get_loc("high")] = np.inf
    df.iloc[201, df.columns.get_loc("close")] = -5.0
    states = MarketReader().read(_series())
    bb = bollinger.compute(df, states, FeatureConfig())
    assert bb[200].rejection == 0 and math.isnan(bb[200].mid)
    assert bb[201].rejection == 0
    ichi = ichimoku.compute(df, states, FeatureConfig())
    assert ichi[201].position == "unknown"
    vol = volume.compute(df, states, FeatureConfig())
    assert math.isnan(vol[200].rvol) or vol[200].rvol >= 0
    assert all(math.isfinite(v.vwap) for v in vol[202:210])


def test_vwap_recovers_after_corrupt_bar_same_session():
    df = _series(60)
    df.iloc[30, df.columns.get_loc("high")] = np.inf
    states = MarketReader().read(_series(60))
    vol = volume.compute(df, states, FeatureConfig())
    assert all(math.isfinite(v.vwap) for v in vol[31:40])


def test_rsi_not_poisoned_by_one_corrupt_close():
    close = np.linspace(2000, 2100, 60)
    close[30] = np.nan
    rsi = divergence.rsi_wilder(close, 14)
    assert np.all(np.isfinite(rsi[20:]))
    close[30] = np.inf
    rsi = divergence.rsi_wilder(close, 14)
    assert np.all(np.isfinite(rsi[20:]))


def test_fractal_pivots_corrupt_window_and_negative_lag():
    high = np.array([1, 2, 3, 2, 1, 2, 3, 2, 1], dtype=float) + 2000
    low = high - 1
    high[6] = np.inf
    highs, _ = divergence.fractal_pivots(high, low, 2, 2)
    assert all(i != 6 for i, _ in highs)
    highs, _ = divergence.fractal_pivots(high, low, 2, -2)
    assert all(conf >= i for i, conf in highs)   # never known early


def test_fib_inf_atr_no_fabricated_proximity():
    class S:
        range_high, range_low, close, atr = 2100.0, 1900.0, 2000.0, np.inf
        recent_swing_highs, recent_swing_lows = [], []
    out = fibonacci.compute(_series(3), [S()] * 3, FeatureConfig())
    assert out[0].at_fib is False
    assert math.isnan(out[0].nearest_dist_atr)
    assert out[0].levels                      # levels themselves kept


def test_sd_max_zones_zero_keeps_none():
    cfg = FeatureConfig(sd_max_zones=0)
    df = _series()
    states = MarketReader().read(df)
    out = supply_demand.compute(df, states, cfg)
    assert all(not o.active for o in out)


def test_ohlcv_arrays_missing_and_string_columns_absent():
    df = _series(10).drop(columns=["high"])
    a = ohlcv_arrays(df)
    assert np.all(np.isnan(a["high"]))
    df2 = _series(10)
    df2["close"] = "oops"
    a2 = ohlcv_arrays(df2)
    assert np.all(np.isnan(a2["close"]))


# --------------------------------------------------------------- lookahead
def test_daily_peer_not_visible_intraday():
    idx = pd.date_range("2024-01-01", periods=72, freq="1h", tz="UTC")
    peer = pd.DataFrame(
        {"close": [100.0, 200.0, 300.0]},
        index=pd.date_range("2024-01-01", periods=3, freq="1D", tz="UTC"))
    aligned = align_peer_close(idx, peer)
    assert math.isnan(aligned[1])             # day 0 not complete
    assert aligned[24] == 100.0               # day 0 close, on day 1
    assert aligned[48] == 200.0


def test_hourly_peer_alignment_unchanged():
    idx = pd.date_range("2024-01-01", periods=5, freq="1h", tz="UTC")
    peer = pd.DataFrame({"close": [10.0, 11.0, 12.0, 13.0, 14.0]},
                        index=idx)
    assert list(align_peer_close(idx, peer)) == [10.0, 11.0, 12.0, 13.0, 14.0]


def test_mtf_m5_truncation_no_lookahead():
    rng = np.random.default_rng(7)
    closes = 2000 + np.cumsum(rng.normal(0, 1, 1500))
    idx = pd.date_range("2024-01-01", periods=1500, freq="5min", tz="UTC")
    df = pd.DataFrame({"open": closes, "high": closes + 0.5,
                       "low": closes - 0.5, "close": closes,
                       "volume": 1000.0}, index=idx)
    states = MarketReader().read(df)
    full = mtf.compute(df, states, FeatureConfig())
    cut = 1200
    trunc = mtf.compute(df.iloc[:cut], states[:cut], FeatureConfig())
    for t in (600, 900, cut - 1):
        assert full[t].h4_bias == trunc[t].h4_bias
        assert full[t].d1_bias == trunc[t].d1_bias
        assert full[t].h4_swing_high == trunc[t].h4_swing_high


def test_relstrength_negative_gold_absent():
    df = _series(60)
    df.iloc[59, df.columns.get_loc("close")] = -100.0
    peer = _series(60)
    out = relstrength.compute(df, {"silver": peer}, FeatureConfig())
    assert out[59].silver.available is False


# ------------------------------------------------------------------- traps
def test_traps_empty_and_degenerate_params():
    df = _series(10).iloc[:0]
    out = traps.compute_trap_features(df)
    assert out.shape == (0, len(traps.COLUMNS))
    df = _series()
    clean = traps.compute_trap_features(df)
    for kw in ({"swing_len": 0}, {"swing_len": -1}, {"atr_len": 0},
               {"vol_len": 0}, {"trap_vol_mult": np.nan},
               {"fvg_min_pct": -50}):
        out = traps.compute_trap_features(df, traps.TrapParams(**kw))
        assert out.shape == clean.shape
    with pytest.raises(TypeError):
        traps.compute_trap_features(df.reset_index(drop=True))


def test_traps_corrupt_bar_mints_nothing():
    df = _series()
    bad = df.copy()
    bad.iloc[200, bad.columns.get_loc("high")] = np.inf
    out = traps.compute_trap_features(bad)
    new_signal = [c for c in out.columns
                  if c.startswith(("trap_long", "trap_short", "bait",
                                   "lure"))]
    assert not out.iloc[200][new_signal].any()


# ------------------------------------------------------------------ gating
def test_gates_direction_zero_and_missing_fs_silent():
    df = _series()
    states = MarketReader().read(df)
    from goldenswing.features import FeatureEngine
    fs = FeatureEngine(FeatureConfig()).compute(df, states)[-1]
    s = states[-1]
    for fn in (gating.fib_gate, gating.zones_gate, gating.ichimoku_gate,
               gating.patterns_gate, gating.footprints_gate,
               gating.mtf_gate, gating.trendlines_score, gating.aoc_gate,
               gating.divergence_gate):
        assert fn(s, fs, 0, "trend") == []
        assert fn(s, None, 1, "trend") == []
    assert gating.mtf_cap(s, fs, 0) is None
    assert gating.mtf_cap(s, None, 1) is None


def test_aoc_inf_member_and_recency_guards():
    assert aoc._recency(10, 0) == 0.5
    assert aoc._recency(10, -5) == 0.5
    from goldenswing.features.state import AOCMember
    members = [AOCMember("fib", np.inf, 1.0, 1.0),
               AOCMember("fib", 2000.0, 1.0, 1.0),
               AOCMember("daily", 2000.1, 1.0, 1.0)]
    clusters = aoc.cluster(members, tol=1.0, max_span=2.0)
    assert all(math.isfinite(m.price)
               for c in clusters for m in c)


def test_fibstate_default_is_absent():
    assert FibState().at_fib is False
