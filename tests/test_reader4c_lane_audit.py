"""Reader4 slice C audit: smc_reference OHLC/param validation,
intelligence swing perf + gap quality, trendline swing ingest,
FeatureConfig junk, chart equal-swing labels.

Corrupt bar = absent, never evidence (the GS-wide contract):
inf/negative/string/bool/impossible bars mint no swings, BOS,
FVGs, sweeps, zones or order blocks; junk params are a named
ValueError, never a TypeError/OverflowError crash or a silent
coercion ("false" is not True, True is not 1, "5" is not a price).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts.structure import SwingPoint as ChartSwing
from goldenswing.charts.structure import label_swings
from goldenswing.features.common import finite_positive, ohlcv_arrays
from goldenswing.features.config import FeatureConfig
from goldenswing.features.trendlines import compute as tl_compute
from goldenswing.intelligence import data as intel_data
from goldenswing.intelligence import timeframe as intel_tf
from goldenswing.intelligence.data import sound_bars
from goldenswing.intelligence.timeframe import _swings, get_timeframe_snapshot
from goldenswing.reader.state import MarketState, SwingPoint
from goldenswing.smc_reference import (
    detect_fvg,
    detect_liquidity,
    detect_order_blocks,
    detect_structure,
    detect_swings,
    detect_zones,
)

INF = float("inf")
NAN = float("nan")


# ------------------------------------------------------------- smc swings
def test_smc_swings_corrupt_bars_mint_nothing():
    low = np.array([8., 8., 8., 8., 8.])
    # inf high was a swing high at the inf bar.
    r = detect_swings([9., 9., INF, 9., 9.], low, window_size=1)
    assert not r.swing_high.any()
    # negative / zero lows were swing lows.
    r = detect_swings([9.] * 5, [8., 8., -3., 8., 8.], window_size=1)
    assert not r.swing_low.any()
    r = detect_swings([9.] * 5, [8., 8., 0., 8., 8.], window_size=1)
    assert not r.swing_low.any()
    # string / bool prices coerced into bars that never traded.
    r = detect_swings(["9", "9", "99", "9", "9"], low, window_size=1)
    assert not r.swing_high.any()
    r = detect_swings([True] * 5, [False] * 5, window_size=1)
    assert not r.swing_high.any() and not r.swing_low.any()
    # impossible bar (high < low) at the centre.
    r = detect_swings([9., 9., 7., 9., 9.], [8., 8., 8.5, 8., 8.],
                      window_size=1)
    assert not r.swing_high[2] and not r.swing_low[2]
    # a corrupt neighbour invalidates the window, like NaN always did.
    r = detect_swings([9., INF, 10., 9., 9.], low, window_size=1)
    assert not r.swing_high.any()


def test_smc_swings_flat_tie_all_fabricates_nothing():
    flat = detect_swings(np.full(7, 10.), np.full(7, 10.),
                         window_size=2, tie="all")
    assert not flat.swing_high.any() and not flat.swing_low.any()
    # tie="all" still means every plateau bar whose own window
    # has prominence (bar 2's window is flat [5,5,5]: no swing).
    r = detect_swings([1., 5., 5., 5., 1.], [0.5, 1., 1., 1., 0.5],
                      window_size=1, tie="all")
    assert list(np.where(r.swing_high)[0]) == [1, 3]
    # Default is the recommended first-of-plateau, not legacy all.
    r = detect_swings([1., 5., 5., 5., 1.], [0.5, 1., 1., 1., 0.5],
                      window_size=1)
    assert list(np.where(r.swing_high)[0]) == [1]


def test_smc_junk_params_named_value_error():
    h, lo, c = [9., 10., 9.], [8., 8., 8.], [8.5, 9.5, 8.5]
    for junk in (True, "2", 2.5, None, 0, -1, 10 ** 30):
        with pytest.raises(ValueError):
            detect_swings(h, lo, window_size=junk)
    for junk in (True, "1", 1.5, -1):
        with pytest.raises(ValueError):
            detect_structure(h, lo, c, confirm_lag=junk)
    # break_mode validated even when the frame is too short to use it.
    with pytest.raises(ValueError):
        detect_structure(h, lo, c, break_mode="bogus")
    with pytest.raises(ValueError):
        detect_structure(h, lo, c, swing_high=np.array([0, 1, 0]),
                         swing_low=np.array([0, 0, 1]))
    with pytest.raises(ValueError):
        detect_structure(h, lo, c,
                         swing_high=np.array(["x", "", ""]),
                         swing_low=np.array(["", "", ""]))
    for junk in (NAN, INF, -0.1, "0.1", True):
        with pytest.raises(ValueError):
            detect_liquidity(h, lo, c, equal_threshold=junk)
        with pytest.raises(ValueError):
            detect_zones(h, lo, c, eq_threshold=junk)
        with pytest.raises(ValueError):
            detect_fvg(h, lo, min_gap_size=junk)
    for junk in (0, -1, True, "20", 2.5):
        with pytest.raises(ValueError):
            detect_liquidity(h, lo, c, sweep_lookback=junk)
        with pytest.raises(ValueError):
            detect_order_blocks(c, h, lo, c, lookback=junk)
    with pytest.raises(ValueError):
        detect_fvg(h, lo, compute_mitigation="false")
    with pytest.raises(ValueError):
        detect_order_blocks(c, h, lo, c, use_fvg="false")
    with pytest.raises(ValueError):
        detect_order_blocks(c, h, lo, c, use_bos=False,
                            window_size="2")


# ---------------------------------------------------------- smc structure
_H = [9.5, 9.5, 10., 9.6, 9.7, 10.6, 10.4, 10.5]
_L = [8.5, 9., 9.4, 9.2, 9.3, 10.0, 9.8, 9.9]
_C = [9.2, 9.4, 9.8, 9.5, 9.6, 10.5, 10.2, 10.3]


def test_smc_structure_corrupt_close_mints_no_bos():
    for bad in (INF, -5., "99", True):
        close = list(_C)
        close[5] = bad
        r = detect_structure(_H, _L, close, window_size=2)
        # No BOS minted BY the corrupt bar; the next sound close
        # beyond the level is a real break and still fires.
        assert not r.bos_bullish[5], bad
    # impossible close (above the bar's own high) is absent.
    close = list(_C)
    close[5] = 99.
    r = detect_structure(_H, _L, close, window_size=2)
    assert not r.bos_bullish[5]
    # inf swing high never becomes a BOS level.
    high = list(_H)
    high[2] = INF
    r = detect_structure(high, _L, _C, window_size=2)
    assert not r.bos_bullish.any()
    assert np.isfinite(r.bos_level[~np.isnan(r.bos_level)]).all()


def test_smc_structure_no_retrigger_after_nan():
    # Break above 10, a NaN bar, still above: ONE event.  The NaN
    # bar is unknown, not a dip back inside that re-arms the level.
    close = list(_C)
    close[6] = NAN
    high = list(_H)
    high[6] = NAN
    low = list(_L)
    low[6] = NAN
    r = detect_structure(high, low, close, window_size=2)
    assert list(np.where(r.bos_bullish)[0]) == [5]
    # A real dip back inside DOES re-arm: second break fires.
    close = list(_C)
    close[6] = 9.9
    close[7] = 10.65
    high = list(_H)
    high[6] = 10.0
    high[7] = 10.7
    low = list(_L)
    low[6] = 9.8
    r = detect_structure(high, low, close, window_size=2)
    assert list(np.where(r.bos_bullish)[0]) == [5, 7]


def test_smc_fvg_liquidity_zones_ob_corrupt():
    # Bullish FVG shape, but the middle bar is impossible / inf.
    r = detect_fvg([10., 12., 13.], [9., 13., 11.])
    assert not r.bullish.any()
    r = detect_fvg([10., INF, 13.], [9., 10., 11.])
    assert not r.bullish.any()
    r = detect_fvg(["10", "12", "13"], ["9", "10", "11"])
    assert not r.bullish.any()
    # Mitigation after a NaN future bar still counts (the reverse
    # cummin used to poison itself on the NaN and miss it).
    r = detect_fvg([10., 12., 13., NAN, 10.4],
                   [9., 10., 11., NAN, 9.9],
                   compute_mitigation=True,
                   close=[9.5, 11.5, 12.5, NAN, 10.1])
    assert r.bullish[2] and r.mitigated[2]
    assert r.mitigated_index[2] == 4
    # inf sweep / equal highs from string prices.
    h = [10., 10., 10., INF, 10.]
    lo = [9., 9., 9., 9., 9.]
    c = [9.5, 9.5, 9.5, 9.5, 9.5]
    r = detect_liquidity(h, lo, c, sweep_lookback=3)
    assert not r.sweep_high.any()
    r = detect_liquidity(["10"] * 5, lo, c)
    assert not r.equal_high.any()
    # Zones: inf swing never becomes the dealing range.
    r = detect_zones([9., INF, 9., 9., 9., 9.],
                     [8., 8., 7., 8., 8., 8.],
                     [8.5] * 6, window_size=1)
    assert not np.isinf(r.range_high).any()
    assert not r.premium.any() and not r.discount.any()
    # Order blocks: inf impulse bar anchors nothing.
    o = [10., 10.5, 10.2, 10.8, 12.]
    r = detect_order_blocks(o, [10.5, 11., 10.6, 12.5, INF],
                            [9.5, 10., 9.8, 10.7, INF],
                            [10.2, 10.3, 10., 12.2, 12.8])
    assert not r.bullish_ob.any() and not r.bearish_ob.any()


# ------------------------------------------------------------- intelligence
def _frame(n=120, freq="15min", seed=3):
    rng = np.random.default_rng(seed)
    close = 2000 + np.cumsum(rng.normal(0, 1, n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0.1, 1, n)
    low = np.minimum(open_, close) - rng.uniform(0.1, 1, n)
    idx = pd.date_range("2026-12-01", periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close, "volume": 1.0}, index=idx)


def test_intelligence_swings_vectorized_parity():
    # Brute-force strict pivot, the pre-vectorization semantics,
    # on data with ties and a flat stretch.
    frame = _frame(400, "1min")
    frame.iloc[100:110, 1] = frame["high"].iloc[100]
    frame.iloc[100:110, 2] = frame["low"].iloc[100]
    got = _swings(frame, window=3, limit=1000)
    highs, lows = frame["high"].to_numpy(), frame["low"].to_numpy()
    want = []
    for i in range(3, len(frame) - 3):
        if highs[i] > max(highs[i - 3:i].max(), highs[i + 1:i + 4].max()):
            want.append((frame.index[i], float(highs[i]), "high"))
        if lows[i] < min(lows[i - 3:i].min(), lows[i + 1:i + 4].min()):
            want.append((frame.index[i], float(lows[i]), "low"))
    want.sort(key=lambda s: s[0], reverse=True)
    assert [(s["ts"], s["price"], s["kind"]) for s in got] == want


def test_intelligence_snapshot_sound_bars_once(monkeypatch):
    calls = []
    real = intel_data.sound_bars

    def counting(frame):
        calls.append(1)
        return real(frame)

    monkeypatch.setattr(intel_data, "sound_bars", counting)
    monkeypatch.setattr(intel_tf, "sound_bars", counting)
    frame = _frame()
    as_of = frame.index[-1] + pd.Timedelta(minutes=15)
    state = get_timeframe_snapshot("XAUUSD", "M15", as_of,
                                   frames={"M15": frame})
    assert state.data_quality == "ok"
    assert len(calls) == 1


def test_intelligence_corrupt_drop_is_gap_quality():
    frame = _frame()
    as_of = frame.index[-1] + pd.Timedelta(minutes=15)
    clean = get_timeframe_snapshot("XAUUSD", "M15", as_of,
                                   frames={"M15": frame})
    assert clean.data_quality == "ok"
    # One corrupt bar among the recent closed bars: dropped, time
    # compressed — that is a gap read, never dressed as ok.
    bad = frame.copy()
    bad.iloc[-5, bad.columns.get_loc("high")] = INF
    state = get_timeframe_snapshot("XAUUSD", "M15", as_of,
                                   frames={"M15": bad})
    assert state.data_quality == "gap"
    assert "corrupt" in state.provenance
    assert state.n_bars == len(frame) - 1
    # A corrupt bar far behind the analysis window does not poison
    # a clean recent read.
    old = frame.copy()
    old.iloc[2, old.columns.get_loc("high")] = INF
    state = get_timeframe_snapshot("XAUUSD", "M15", as_of,
                                   frames={"M15": old})
    assert state.data_quality == "ok"


def test_intelligence_swing_never_spans_corrupt_drop():
    # Peak at bar 60 beaten only by bar 61, which is corrupt
    # (high < low).  Dropping 61 must not compress 60 into a
    # swing it never was.
    frame = _frame(120)
    frame.iloc[:, 1] = frame["close"] + 1.0
    frame.iloc[:, 2] = frame["close"] - 1.0
    frame.iloc[60, 1] = frame["close"].iloc[60] + 5.0
    frame.iloc[61, 1] = frame["close"].iloc[61] - 2.0   # high < low
    frame.iloc[61, 2] = frame["close"].iloc[61] + 6.0
    as_of = frame.index[-1] + pd.Timedelta(minutes=15)
    state = get_timeframe_snapshot("XAUUSD", "M15", as_of,
                                   frames={"M15": frame})
    assert frame.index[60] not in [s["ts"] for s in state.swings]


def test_sound_bars_parity_mixed_corrupt():
    frame = _frame(50)
    frame.iloc[5, 1] = INF
    frame.iloc[6, 3] = -1.0
    frame.iloc[7, 1] = frame["low"].iloc[7] - 1.0
    frame.iloc[8, 4] = NAN
    out = sound_bars(frame)
    assert len(out) == 46
    assert np.isfinite(out.to_numpy()).all()


# --------------------------------------------------------------- trendlines
def _tl_states(closes, swings):
    out = []
    for t, c in enumerate(closes):
        recent = [sp for sp in swings
                  if isinstance(sp.confirmed_at, int)
                  and sp.confirmed_at <= t][-8:]
        out.append(MarketState(
            index=t, timestamp=t, close=float(c), atr=10.0,
            trend="range", bias=0,
            recent_swing_lows=[s for s in recent if s.kind == "low"],
            recent_swing_highs=[s for s in recent if s.kind == "high"]))
    return out


def _tl_df(closes):
    rows = [(c - 0.5, c + 1.0, c - 1.0, c) for c in closes]
    idx = pd.date_range("2024-01-01", periods=len(rows), freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": 1000.0}, index=idx)


def _tl_closes():
    closes = [106.0] * 61
    closes[10] = 101.0
    closes[30] = 105.0
    for t in range(31, 61):
        closes[t] = 112.0
    return closes


def test_trendlines_string_bool_swing_ingest_refused():
    closes = _tl_closes()
    good_a = SwingPoint(price=100.0, index=10, confirmed_at=12,
                        kind="low")
    for junk_b in (
            SwingPoint(price="104", index=30, confirmed_at=32,
                       kind="low"),
            SwingPoint(price=True, index=30, confirmed_at=32,
                       kind="low"),
            SwingPoint(price=104.0, index="30", confirmed_at=32,
                       kind="low"),
            SwingPoint(price=104.0, index=True, confirmed_at=32,
                       kind="low"),
            SwingPoint(price=104.0, index=30.9, confirmed_at=32,
                       kind="low"),
            SwingPoint(price=104.0, index=30, confirmed_at="32",
                       kind="low")):
        states = _tl_states(closes, [good_a])
        # Present the junk swing from bar 32 on, whatever its stamps.
        for t in range(32, 61):
            states[t].recent_swing_lows = [good_a, junk_b]
        out = tl_compute(_tl_df(closes), states, FeatureConfig())
        assert all(not s.active for s in out), junk_b
    # The honest pair still forms the line.
    good_b = SwingPoint(price=104.0, index=30, confirmed_at=32,
                        kind="low")
    out = tl_compute(_tl_df(closes), _tl_states(closes,
                                                [good_a, good_b]),
                     FeatureConfig())
    assert len([ln for ln in out[32].active
                if ln.direction == 1]) == 1


def test_trendlines_future_anchor_refused():
    closes = _tl_closes()
    a = SwingPoint(price=100.0, index=10, confirmed_at=12, kind="low")
    # Anchor beyond the frame (idx >= len(df)) with a confirmation
    # stamp the state claims is past: lookahead, absent.
    future = SwingPoint(price=104.0, index=61, confirmed_at=62,
                        kind="low")
    states = _tl_states(closes, [a])
    for t in range(32, 61):
        states[t].index = 999          # forged clock
        states[t].recent_swing_lows = [a, future]
    out = tl_compute(_tl_df(closes), states, FeatureConfig())
    assert all(not s.active for s in out)


def test_common_finite_positive_and_columns_strict():
    assert finite_positive(5.0) and finite_positive(5)
    for junk in (True, "5", NAN, INF, 0, -1, 10 ** 400, None):
        assert not finite_positive(junk), junk
    df = _tl_df([100.0] * 5)
    df["close"] = ["100"] * 5
    assert np.isnan(ohlcv_arrays(df)["close"]).all()
    df = _tl_df([100.0] * 5)
    df["high"] = [True] * 5
    assert np.isnan(ohlcv_arrays(df)["high"]).all()


# ------------------------------------------------------------------- config
def test_feature_config_huge_and_bool_junk_sanitized():
    cfg = FeatureConfig(bb_mult=10 ** 400)      # was OverflowError
    assert cfg.bb_mult == 2.0
    cfg = FeatureConfig(bb_period=1e308)        # huge float -> int
    assert cfg.bb_period == 20
    cfg = FeatureConfig(bb_period=True, bb_mult=True,
                        tl_max_age=False)
    assert cfg.bb_period == 20 and cfg.bb_mult == 2.0
    assert cfg.tl_max_age == 300
    cfg = FeatureConfig(bb_period="20", bb_mult="2")
    assert cfg.bb_period == 20 and cfg.bb_mult == 2.0
    cfg = FeatureConfig(bb_period=20.9)
    assert cfg.bb_period == 20
    cfg = FeatureConfig(bollinger=2, fib=None, zones="junk")
    assert cfg.bollinger is True and cfg.fib is True
    assert cfg.zones is True
    # Established spellings keep working.
    cfg = FeatureConfig(bollinger="false", pat_max_age=-1,
                        bb_period=30, bb_mult=3)
    assert cfg.bollinger is False and cfg.pat_max_age == -1
    assert cfg.bb_period == 30 and cfg.bb_mult == 3.0


# ------------------------------------------------------------------- charts
def test_charts_equal_swings_not_lower():
    ts = pd.date_range("2026-12-01", periods=8, freq="1h", tz="UTC")
    pts = [ChartSwing(0, ts[0], 110.0, "high"),
           ChartSwing(1, ts[1], 90.0, "low"),
           ChartSwing(2, ts[2], 110.0, "high"),   # equal, not lower
           ChartSwing(3, ts[3], 90.0, "low"),     # equal, not lower
           ChartSwing(4, ts[4], 111.0, "high"),
           ChartSwing(5, ts[5], 89.0, "low"),
           ChartSwing(6, ts[6], 109.0, "high"),
           ChartSwing(7, ts[7], 91.0, "low")]
    labs = [s["label"] for s in label_swings(pts)]
    assert labs == ["H", "L", "EH", "EL", "HH", "LL", "LH", "HL"]
