"""Reader-4 slice A lane audit: magnitude poisoning, object-dtype
junk, object clocks, snapshot aliasing, degenerate config,
warm-up fabrication, duplicate-timestamp erasure.

Probe-confirmed on base: a geometrically valid bar at 1e6 / 0.001 /
1.6e308 inside a 2600 frame minted BOS+FVG and poisoned/killed ATR;
object complex/bytes prices were coerced to real prices; an object
index of ints read as a 1970 clock; pool objects in early snapshots
mutated when later swept; disp thresholds of 0 meant every bar was
displacement; EMA stack / ATR percentile fabricated warm-up reads;
a corrupt duplicate timestamp erased the valid bar.
"""
from __future__ import annotations

import datetime
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import indicators
from goldenswing.reader.reader import MarketReader, ReaderConfig
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
)


def frame(n=120):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h", tz="UTC")
    base = 2600 + np.cumsum(np.sin(np.arange(n) / 3) * 2 + 0.1)
    return pd.DataFrame(
        {"open": base, "high": base + 3, "low": base - 3,
         "close": base + 1}, index=idx)


# -- (1) magnitude / jump poisoning ------------------------------------

@pytest.mark.parametrize("poison", [1e6, 0.001, 1.6e308])
def test_off_scale_bar_absent_mints_nothing(poison):
    clean = MarketReader().read(frame())
    d = frame()
    hi = poison if poison > 1e307 else poison * 1.001
    lo = poison if poison > 1e307 else poison * 0.999
    d.iloc[60] = [poison, hi, lo, poison]
    states = MarketReader().read(d)
    assert len(states) == 120
    # absent bar: close carries the last honest close
    assert states[60].close == states[59].close
    # no BOS/CHoCH minted by the poison bar
    ev = states[60].last_structure_event
    assert ev is None or ev.index != 60
    assert states[-1].trend == clean[-1].trend
    # no off-scale pool / FVG anywhere
    for s in states:
        for p in s.pools_above + s.pools_below:
            assert 1000 < p.price < 10000
        for g in s.active_fvgs:
            assert 1000 < g.bottom < 10000
            assert 1000 < g.top < 10000
    # ATR neither poisoned nor killed
    assert math.isfinite(states[-1].atr)
    assert 0.5 * clean[-1].atr < states[-1].atr < 2.0 * clean[-1].atr


def test_off_scale_wick_absent():
    d = frame()
    d.iloc[60, d.columns.get_loc("high")] = 1e6  # close stays honest
    states = MarketReader().read(d)
    assert states[60].close == states[59].close
    for s in states:
        assert all(p.price < 10000
                   for p in s.pools_above + s.pools_below)


def test_legit_gold_moves_preserved():
    # sustained +30% repricing gap: accepted, structure continues
    d = frame()
    d.iloc[60:] = d.iloc[60:] * 1.3
    states = MarketReader().read(d)
    assert states[60].close == pytest.approx(d["close"].iloc[60])
    assert states[-1].close == pytest.approx(d["close"].iloc[-1])
    # gradual 2x drift over the frame: rolling scale adapts
    n = 300
    idx = pd.date_range("2026-01-05", periods=n, freq="1h", tz="UTC")
    base = np.linspace(2600, 5200, n)
    d = pd.DataFrame({"open": base, "high": base + 3, "low": base - 3,
                      "close": base + 1}, index=idx)
    states = MarketReader().read(d)
    assert states[-1].close == pytest.approx(base[-1] + 1)
    assert all(math.isfinite(s.close) for s in states)


# -- (2) object-dtype junk + string daily ------------------------------

@pytest.mark.parametrize("junk", [True, 2600 + 1j, b"2600"])
def test_object_junk_ohlc_absent_no_crash(junk):
    d = frame()
    for c in ("open", "high", "low", "close"):
        d[c] = pd.Series([junk] * len(d), index=d.index, dtype=object)
    assert MarketReader().read(d) == []


@pytest.mark.parametrize("junk", [2610 + 1j, b"2610"])
def test_object_junk_close_bar_absent(junk):
    d = frame()
    close = d["close"].astype(object)
    close.iloc[60] = junk
    d["close"] = close
    states = MarketReader().read(d)
    assert states[60].close == states[59].close


def test_indicators_object_junk_absent():
    d = frame()
    d["high"] = pd.Series([2610 + 1j] * len(d), index=d.index,
                          dtype=object)
    assert indicators.true_range(d).isna().all()
    d = frame()
    d["close"] = pd.Series([b"2605"] * len(d), index=d.index,
                           dtype=object)
    assert np.isnan(indicators.body_ratio(
        d, indicators.atr(frame()))).all()


def test_string_prices_daily_not_lexicographic():
    # daily closes oscillate across the 999/1000 string boundary:
    # lexicographic max("999..") > max("1000..") must not win
    days, per = 40, 24
    n = days * per
    idx = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    day_close = 1000 + 8 * np.sin(np.arange(days) / 2.5)
    # intraday ramp crosses 999/1000 inside each day, where a
    # lexicographic string max picks "999.." over "1010.."
    base = np.repeat(day_close, per) \
        + np.tile(np.linspace(-12, 12, per), days)
    d = pd.DataFrame({"open": base, "high": base + 2, "low": base - 2,
                      "close": base + 1}, index=idx)
    numeric = MarketReader().read(d)
    strings = MarketReader().read(d.astype(str))
    assert strings[-1].close == pytest.approx(numeric[-1].close)
    assert strings[-1].daily_swing_high == numeric[-1].daily_swing_high
    assert strings[-1].daily_swing_low == numeric[-1].daily_swing_low
    assert strings[-1].daily_bias == numeric[-1].daily_bias
    assert strings[-1].daily_trend == numeric[-1].daily_trend
    assert numeric[-1].daily_swing_high is not None


# -- (3) object index clocks -------------------------------------------

@pytest.mark.parametrize("idx", [
    list(range(120)),
    [float(i) for i in range(120)],
    [True] * 120,
    [datetime.date(2026, 1, 1) + datetime.timedelta(days=i)
     for i in range(120)],
])
def test_object_index_non_clock_rejected(idx):
    d = frame()
    d.index = pd.Index(idx, dtype=object)
    assert MarketReader().read(d) == []


def test_object_index_real_clock_accepted():
    d = frame()
    d.index = pd.Index([str(t) for t in d.index], dtype=object)
    assert len(MarketReader().read(d)) == 120
    d = frame()
    d.index = pd.Index(list(d.index.to_pydatetime()), dtype=object)
    assert len(MarketReader().read(d)) == 120


# -- (4) snapshot aliasing + nearest guards ----------------------------

def test_snapshot_objects_do_not_mutate_later():
    states = MarketReader().read(frame(300))
    for s in states:
        for p in s.pools_above + s.pools_below:
            assert p.swept_at is None and p.cleared_at is None
        for g in s.active_fvgs:
            assert g.mitigated_at is None
        for ob in s.active_obs:
            assert ob.mitigated_at is None
        for fl in s.active_flips:
            assert fl.active


def test_snapshot_copies_running_structures():
    reader = MarketReader()
    pool = LiquidityPool(price=2610.0, side="bsl", strength=1,
                         created_at=0)
    fvg = FairValueGap(top=2605.0, bottom=2602.0, direction=1,
                       created_at=0)
    ob = OrderBlock(top=2598.0, bottom=2595.0, direction=1,
                    created_at=0, candle_index=0)
    flip = FlipLevel(price=2590.0, broken_at=0, direction=1,
                     swing_index=0)
    snap = reader._snapshot(
        t=10, ts=None, close=2600.0, atr=5.0, trend="range",
        swing_highs=[], swing_lows=[], pools=[pool], fvgs=[fvg],
        obs=[ob], last_event=None, last_sweep=None, atr_pct=50.0,
        momentum=0.0, body=0.0, bull_disp=0.0, bear_disp=0.0,
        session="off", killzone=False, sess_hi=2610.0, sess_lo=2590.0,
        high=np.array([2610.0] * 11), low=np.array([2590.0] * 11),
        flips=[flip])
    pool.swept_at = 11
    pool.price = 9999.0
    pool.strength = 9
    fvg.mitigated_at = 11
    ob.mitigated_at = 11
    flip.active = False
    assert snap.pools_above[0].swept_at is None
    assert snap.pools_above[0].price == 2610.0
    assert snap.pools_above[0].strength == 1
    assert snap.active_fvgs[0].mitigated_at is None
    assert snap.active_obs[0].mitigated_at is None
    assert snap.active_flips[0].active


def _state():
    return MarketState(index=0, timestamp=None, close=2600.0, atr=1.0,
                       trend="range", bias=0)


def test_nearest_checks_mitigated_and_junk():
    ms = _state()
    ms.active_fvgs = [FairValueGap(top=2610.0, bottom=2605.0,
                                   direction=1, created_at=0,
                                   mitigated_at=5)]
    assert ms.nearest_fvg(1) is None
    ms.active_obs = [OrderBlock(top=2610.0, bottom=2605.0, direction=1,
                                created_at=0, candle_index=0,
                                mitigated_at=5)]
    assert ms.nearest_ob(1) is None

    class Junk:
        direction = 1  # no top/bottom/mitigated_at at all

    ms.active_fvgs = [Junk(), None, "x"]
    ms.active_obs = [Junk(), None]
    assert ms.nearest_fvg(1) is None
    assert ms.nearest_ob(1) is None
    # bool zone bounds are junk, not 1.0/0.0 prices
    ms.active_fvgs = [FairValueGap(top=True, bottom=False, direction=1,
                                   created_at=0)]
    assert ms.nearest_fvg(1) is None
    # a live zone behind junk is still found
    live = FairValueGap(top=2610.0, bottom=2605.0, direction=1,
                        created_at=0)
    ms.active_fvgs = [Junk(), live]
    assert ms.nearest_fvg(1) is live


def test_fvg_midpoint_overflow_safe():
    # At the honest price scale's ceiling the midpoint is
    # finite and exact (halve-before-add, never inf).
    g = FairValueGap(top=1e12, bottom=9.99e11, direction=1,
                     created_at=0)
    assert math.isfinite(g.midpoint)
    assert g.midpoint == pytest.approx(9.995e11)
    # Off-scale / flat bounds are absent, never a foreign-scale
    # midpoint (reader9b contract, battery52): 1.7e308 is not
    # a price and top == bottom is not a gap.
    huge = FairValueGap(top=1.7e308, bottom=1.7e308, direction=1,
                        created_at=0)
    assert huge.direction == 0
    assert math.isnan(huge.midpoint)


# -- (5) config --------------------------------------------------------

def test_config_zero_thresholds_default_and_tol_capped():
    cfg = ReaderConfig(disp_body_atr=0.0, displacement_min=0.0,
                       pool_merge_tol_atr=1e9).sanitized()
    d = ReaderConfig()
    assert cfg.disp_body_atr == d.disp_body_atr
    assert cfg.displacement_min == d.displacement_min
    assert cfg.pool_merge_tol_atr <= 2.0
    # zero-disp read behaves exactly like the default read
    zero = MarketReader(ReaderConfig(disp_body_atr=0.0)).read(frame())
    clean = MarketReader().read(frame())
    assert [s.bull_disp_age for s in zero] == \
        [s.bull_disp_age for s in clean]


# -- (6) warm-up absence ------------------------------------------------

def test_ema_stack_absent_until_enough_bars():
    states = MarketReader().read(frame())
    assert all(s.ema_stack == 0 for s in states[:49])


def test_atr_percentile_neutral_until_enough_samples():
    states = MarketReader().read(frame())
    # first finite ATR at bar 13; percentile needs 30 samples
    assert all(s.atr_percentile == 50.0 for s in states[:42])
    assert all(s.vol_regime == "normal" for s in states[:42])
    assert any(s.atr_percentile != 50.0 for s in states[42:])


def test_all_corrupt_frame_absent():
    d = frame()
    d[:] = np.nan
    assert MarketReader().read(d) == []
    d = frame()
    d[:] = -2600.0
    assert MarketReader().read(d) == []


# -- (7) duplicate timestamps -------------------------------------------

def test_duplicate_corrupt_last_copy_keeps_valid_bar():
    clean = MarketReader().read(frame())
    d = frame()
    dup = d.iloc[[60]].copy()
    dup.iloc[0] = [np.nan] * 4
    both = pd.concat([d.iloc[:61], dup, d.iloc[61:]])
    states = MarketReader().read(both)
    assert len(states) == 120
    assert states[60].close == clean[60].close
    # off-scale duplicate copy is corrupt too
    dup2 = d.iloc[[60]].copy()
    dup2.iloc[0] = [1e6, 1e6, 1e6, 1e6]
    both = pd.concat([d.iloc[:61], dup2, d.iloc[61:]])
    states = MarketReader().read(both)
    assert states[60].close == clean[60].close
    # valid last copy still wins over an earlier valid copy
    dup3 = d.iloc[[60]].copy()
    dup3.iloc[0] = [2700.0, 2703.0, 2697.0, 2701.0]
    both = pd.concat([d.iloc[:61], dup3, d.iloc[61:]])
    states = MarketReader().read(both)
    assert states[60].close == 2701.0
