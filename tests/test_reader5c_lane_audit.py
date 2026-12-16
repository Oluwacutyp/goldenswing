"""Reader round5 slice C: structure/trendline/swing degenerate
fail-closed + composed live-shape rehearsals.

Corrupt/forged input is absent, never evidence: a masked price, a
swing anchor priced where price never printed, a nearer structure
level price never re-crossed, a dual sweep wearing the wrong level,
a cross-check fed duplicate/corrupt bars, and a trendline builder
whose frame shifted under it must mint nothing.
"""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.features.config import FeatureConfig
from goldenswing.features.trendlines import _Builder
from goldenswing.features.trendlines import compute as tl_compute
from goldenswing.smc_reference.crosscheck import (
    compare_swings,
    crosscheck,
    load_bars,
)
from goldenswing.smc_reference.fvg import detect_fvg
from goldenswing.smc_reference.liquidity import detect_liquidity
from goldenswing.smc_reference.structure import detect_structure
from goldenswing.smc_reference.swings import clean_mask, detect_swings


# --------------------------------------------------------------- masked
def test_masked_prices_and_masks_are_absent():
    high = np.ma.masked_array([100., 101., 999., 101., 100.],
                              mask=[0, 0, 1, 0, 0])
    res = detect_swings(high, [99.] * 5, window_size=1)
    assert not res.swing_high.any()
    mask = np.ma.masked_array([True, True], mask=[0, 1])
    assert clean_mask(mask, "m", 2).tolist() == [True, False]


def test_bool_param_accepts_numpy_bool():
    res = detect_fvg([100., 105., 110.], [99., 104., 108.],
                     compute_mitigation=np.bool_(True))
    assert res.bullish[2]


# ------------------------------------------------------------- structure
def test_structure_nearer_level_no_retrigger_same_excursion():
    # BOS through 110, then a LOWER swing high (105) is injected
    # while price is still beyond both: price never dipped inside
    # 105, so there is no second cross to claim.
    h = np.array([100, 100, 110, 100, 113, 113, 113, 113,
                  105, 113, 113, 113], float)
    lo = np.full(12, 90.)
    cl = np.array([100, 100, 100, 100] + [112] * 8, float)
    sh = np.zeros(12, bool)
    sh[2] = sh[8] = True
    sl = np.zeros(12, bool)
    sl[1] = True
    r = detect_structure(h, lo, cl, window_size=2, swing_high=sh,
                         swing_low=sl, confirm_lag=0)
    assert np.where(r.bos_bullish)[0].tolist() == [4]
    # A genuine dip inside then re-cross still fires.
    cl2 = cl.copy()
    cl2[9] = 100.
    h2 = h.copy()
    h2[9] = 101.
    r2 = detect_structure(h2, lo, cl2, window_size=2, swing_high=sh,
                          swing_low=sl, confirm_lag=0)
    assert np.where(r2.bos_bullish)[0].tolist() == [4, 10]


# ------------------------------------------------------------- liquidity
def test_liquidity_dual_sweep_level_is_unknown_not_high_side():
    r = detect_liquidity([10., 10., 10., 10., 20.],
                         [9., 9., 9., 9., 1.],
                         [9.5] * 5, sweep_lookback=4)
    assert r.sweep_high[4] and r.sweep_low[4]
    assert np.isnan(r.sweep_level[4])


# ------------------------------------------------------------ crosscheck
def _bars(n=30):
    c = 100. + np.arange(n) * 0.1
    return {"ts": [f"2026-01-01T00:{i:02d}:00+00:00"
                   for i in range(n)],
            "open": c, "high": c + 1, "low": c - 1, "close": c,
            "path": "synth"}


def test_crosscheck_rejects_corrupt_bar_sets():
    dup = _bars()
    dup["ts"][5] = dup["ts"][4]
    with pytest.raises(ValueError):
        crosscheck(dup)
    bad = _bars()
    bad["high"] = bad["high"].copy()
    bad["high"][3] = np.inf
    with pytest.raises(ValueError):
        crosscheck(bad)
    short = _bars()
    short["ts"] = short["ts"][:-1]
    with pytest.raises(ValueError):
        crosscheck(short)
    with pytest.raises(ValueError):
        compare_swings(_bars(), window=100)
    with pytest.raises(ValueError):
        compare_swings(_bars(), window="2")


def test_load_bars_named_refusals_and_bom(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("time,open,high,low,close\n")
    with pytest.raises(ValueError):
        load_bars(str(p))
    p.write_text("\ufefftime,open,high,low,close\n"
                 "2026.01.01 00:00,100,101,99,100\n"
                 "2026.01.01 00:05,100,102,99,101\n",
                 encoding="utf-8")
    bars = load_bars(str(p))
    assert len(bars["close"]) == 2
    p.write_text("time,open,high,low,close\n"
                 "2026-01-01,100,abc,99,100\n")
    with pytest.raises(ValueError, match="row 2"):
        load_bars(str(p))
    p.write_text("time,open,high,low\n2026-01-01,100,101,99\n")
    with pytest.raises(ValueError, match="close"):
        load_bars(str(p))


# ------------------------------------------------------------- trendlines
def _sp(kind, price, index, conf):
    return NS(kind=kind, price=price, index=index, confirmed_at=conf)


def _tl_df(n=80, close_at=None):
    low = np.full(n, 99.)
    low[10] = 90.
    low[30] = 95.
    close = np.full(n, 100.)
    if close_at:
        for i, v in close_at.items():
            close[i] = v
            low[i] = min(low[i], v - 1)
    high = np.maximum(low, close) + 1
    return pd.DataFrame(
        {"open": close.copy(), "high": high, "low": low,
         "close": close},
        index=pd.date_range("2026-01-01", periods=n, freq="5min",
                            tz="UTC"))


def _run(builder, upto=40, atr=2.0, anchors=((12, 90., 10),
                                            (32, 95., 30))):
    state = None
    for t in range(upto):
        lows = [_sp("low", p, i, t) for c, p, i in anchors if c == t]
        state = builder.update(
            t, NS(index=t, atr=atr, recent_swing_highs=[],
                  recent_swing_lows=lows))
    return state


def test_trendline_forged_anchor_price_mints_nothing():
    # Anchor bars printed lows 90/95; anchors priced at 88/93
    # never printed on those bars.
    b = _Builder(_tl_df(), FeatureConfig())
    state = _run(b, upto=34, anchors=((12, 88., 10), (32, 93., 30)))
    assert state.active == () and state.events == ()
    assert b.lines == []


def test_trendline_junk_state_and_frame_fail_closed():
    df = _tl_df()
    b = _Builder(df, FeatureConfig())
    for s in (None,
              NS(index="0", atr=2., recent_swing_highs=[],
                 recent_swing_lows=[]),
              NS(index=0, atr=2., recent_swing_highs=None,
                 recent_swing_lows="x"),
              NS(index=0, atr=2.,
                 recent_swing_highs=[NS(price=1.)],
                 recent_swing_lows=[object()])):
        assert b.update(0, s).events == ()
    assert _Builder(None, FeatureConfig()).update(
        0, NS(index=0, atr=2., recent_swing_highs=[],
              recent_swing_lows=[])).active == ()
    assert tl_compute(df, None, FeatureConfig()) == []
    assert tl_compute(None, [], FeatureConfig()) == []


def test_trendline_mutated_cfg_and_absurd_atr():
    df = _tl_df()
    cfg = FeatureConfig()
    b = _Builder(df, cfg)
    _run(b)
    cfg.tl_max_age = "x"
    cfg.tl_tol_atr = None
    cfg.tl_max_drift_atr = "x"
    cfg.tl_rearm_bars = "x"
    state = b.update(40, NS(index=40, atr=2., recent_swing_highs=[],
                            recent_swing_lows=[]))
    assert len(state.active) == 1
    # ATR larger than price itself: every bar would be "near".
    b2 = _Builder(df, FeatureConfig())
    _run(b2)
    state = b2.update(40, NS(index=40, atr=1e308,
                             recent_swing_highs=[],
                             recent_swing_lows=[]))
    assert state.events == ()
    assert state.active[0].touches == 0


def test_trendline_cut_through_before_confirmation_never_forms():
    # Close cuts the line on bar 31, before the second anchor is
    # confirmed at 32: the line was already dead when first known.
    b = _Builder(_tl_df(close_at={31: 90.}), FeatureConfig())
    state = _run(b)
    assert state.active == () and state.events == ()
    # Same for a close through on the confirmation bar itself:
    # no break event for a line that never lived.
    b2 = _Builder(_tl_df(close_at={32: 90.}), FeatureConfig())
    state2 = _run(b2)
    assert state2.active == () and state2.events == ()


def test_trendline_extend_shifted_frame_resets():
    df = _tl_df()
    b = _Builder(df, FeatureConfig())
    _run(b)
    assert len(b.lines) == 1
    # Rolling window: same bars, indices shifted by 20.  Carried
    # anchors would point at bars that never held them.
    b.extend(df.iloc[20:60])
    state = b.update(20, NS(index=20, atr=2., recent_swing_highs=[],
                            recent_swing_lows=[]))
    assert state.active == () and b.lines == []
    # Growing frame with identical prefix keeps the line.
    b2 = _Builder(df.iloc[:60], FeatureConfig())
    _run(b2)
    b2.extend(df)
    state2 = b2.update(40, NS(index=40, atr=2.,
                              recent_swing_highs=[],
                              recent_swing_lows=[]))
    assert len(state2.active) == 1
    # Junk extend is absent data, not stale bars minting touches.
    b2.extend(None)
    assert b2.update(40, NS(index=40, atr=2., recent_swing_highs=[],
                            recent_swing_lows=[])).active == ()
