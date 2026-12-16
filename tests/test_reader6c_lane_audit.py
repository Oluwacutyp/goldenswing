"""Reader round6 slice C: structure degenerate-input audit.

New shapes beyond rounds 4/5: a state clock ahead of the bar being
updated (future anchors), corrupt bars re-arming trendline touches,
replayed bars, lying float subclasses, misfiled swing kinds,
reversed timestamps, H4 levels leaking future tests / aliasing,
impossible/string H4 bars, forged displacement sweep wick/edge,
junk displacement thresholds, string-price and inf-volume bars,
future M5 confirmation, BOS re-trigger through an intervening
further level, dual-side structure breaks, and zone overflow /
absurd equilibrium thresholds.  Corrupt/forged is absent, never
evidence; honest paths keep parity.
"""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.features.config import FeatureConfig
from goldenswing.features.trendlines import _Builder
from goldenswing.live.displacement import (
    evaluate_displacement,
    evaluate_inducement,
    measure_reaction,
)
from goldenswing.live.levels import PreparedLevels, detect_h4_supports
from goldenswing.smc_reference.structure import detect_structure
from goldenswing.smc_reference.zones import detect_zones


# ------------------------------------------------------------ trendlines
def _tl_df(n=80, rev_idx=False):
    low = np.full(n, 99.)
    low[10] = 90.
    low[30] = 95.
    close = np.full(n, 100.)
    high = np.maximum(low, close) + 1
    idx = pd.date_range("2026-01-01", periods=n, freq="5min", tz="UTC")
    if rev_idx:
        idx = idx[::-1]
    return pd.DataFrame({"open": close.copy(), "high": high,
                         "low": low, "close": close}, index=idx)


def _sp(kind, price, index, conf):
    return NS(kind=kind, price=price, index=index, confirmed_at=conf)


def _run_tl(builder, upto=40):
    state = None
    for t in range(upto):
        lows = [_sp("low", p, i, t)
                for c, p, i in ((12, 90., 10), (32, 95., 30)) if c == t]
        state = builder.update(
            t, NS(index=t, atr=2., recent_swing_highs=[],
                  recent_swing_lows=lows))
    return state


def test_trendline_future_state_clock_mints_nothing():
    # State claims bar 1000 while bar 5 is being updated: anchors
    # confirmed at 12/32 are future knowledge at bar 5.
    b = _Builder(_tl_df(), FeatureConfig())
    state = b.update(5, NS(
        index=1000, atr=2., recent_swing_highs=[],
        recent_swing_lows=[_sp("low", 90., 10, 12),
                           _sp("low", 95., 30, 32)]))
    assert state.active == () and state.events == ()
    assert b.lines == [] and b.stream == []


def test_trendline_corrupt_gap_does_not_rearm_touch():
    df = _tl_df()
    for i, lo, cl in ((40, 97.6, 99.), (45, 98.8, 100.)):
        df.iloc[i, df.columns.get_loc("low")] = lo
        df.iloc[i, df.columns.get_loc("close")] = cl
        df.iloc[i, df.columns.get_loc("open")] = cl
        df.iloc[i, df.columns.get_loc("high")] = cl + 1
    for i in range(41, 45):
        df.iloc[i, df.columns.get_loc("close")] = np.nan
    b = _Builder(df, FeatureConfig())
    _run_tl(b)
    events = []
    for t in range(40, 46):
        st = b.update(t, NS(index=t, atr=2., recent_swing_highs=[],
                            recent_swing_lows=[]))
        events += [(t, e.kind) for e in st.events]
    # One touch at 40; the corrupt gap is unknown, not bars away,
    # so the approach at 45 is the same approach, not a retest.
    assert events == [(40, "bounce")]
    assert st.active[0].touches == 1


def test_trendline_replayed_bars_mint_nothing_twice():
    df = _tl_df()
    df.iloc[40, df.columns.get_loc("low")] = 97.6
    df.iloc[40, df.columns.get_loc("close")] = 99.
    b = _Builder(df, FeatureConfig())
    _run_tl(b)
    st = b.update(40, NS(index=40, atr=2., recent_swing_highs=[],
                         recent_swing_lows=[]))
    assert [e.kind for e in st.events] == ["bounce"]
    for t in (40, 39, 40):
        st = b.update(t, NS(index=t, atr=2., recent_swing_highs=[],
                            recent_swing_lows=[]))
        assert st.events == () and st.active == ()
    assert b.lines[0].touches == 1


def test_trendline_lying_float_and_misfiled_kind():
    class LyingFloat(float):
        def __new__(cls, seq):
            obj = float.__new__(cls, seq[0])
            obj.seq = list(seq)
            return obj

        def __float__(self):
            return self.seq.pop(0) if self.seq else float.__float__(self)

    b = _Builder(_tl_df(), FeatureConfig())
    state = None
    for t in range(34):
        lows = []
        if t == 12:
            lows = [_sp("low", LyingFloat([90., 90., 50.]), 10, 12)]
        if t == 32:
            lows = [_sp("low", 95., 30, 32)]
        state = b.update(t, NS(index=t, atr=2., recent_swing_highs=[],
                               recent_swing_lows=lows))
    # The anchor price is captured once: the printed 90, never 50.
    assert b.stream[0][1] == 90.
    assert len(state.active) == 1
    # A low anchor filed in the highs list is misfiled, absent.
    b2 = _Builder(_tl_df(), FeatureConfig())
    state2 = None
    for t in range(34):
        highs = [_sp("low", p, i, t)
                 for c, p, i in ((12, 90., 10), (32, 95., 30)) if c == t]
        state2 = b2.update(t, NS(index=t, atr=2.,
                                 recent_swing_highs=highs,
                                 recent_swing_lows=[]))
    assert state2.active == () and b2.lines == []


def test_trendline_reversed_timestamps_and_raising_state():
    b = _Builder(_tl_df(rev_idx=True), FeatureConfig())
    assert _run_tl(b).active == ()

    class Evil:
        @property
        def index(self):
            raise RuntimeError("boom")

    b2 = _Builder(_tl_df(), FeatureConfig())
    assert b2.update(0, Evil()).events == ()


# ---------------------------------------------------------------- levels
def _h4(n=40, low_at=None, close_at=None, high_val=None):
    low = np.full(n, 99.)
    close = np.full(n, 100.)
    high = np.full(n, 101.) if high_val is None else np.full(n, high_val)
    for i, v in (low_at or {}).items():
        low[i] = v
    for i, v in (close_at or {}).items():
        close[i] = v
    return pd.DataFrame(
        {"open": close.copy(), "high": high, "low": low,
         "close": close},
        index=pd.date_range("2026-01-01", periods=n, freq="4h",
                            tz="UTC"))


def test_levels_query_is_causal_and_not_aliased():
    # Level at 90 (bar 10, usable 13); a test of it at bar 30 is
    # future knowledge for a query at bar 13.
    df = _h4(low_at={10: 90., 30: 90.})
    prep = PreparedLevels(df)
    lv = prep.support_at_or_below(95., 13)
    assert lv is not None and lv.price == 90.
    assert lv.tests == 0 and lv.last_test_idx == -1
    lv.price = 1.                     # mutating the answer...
    again = prep.support_at_or_below(95., 39)
    assert again.price == 90.         # ...never corrupts the read
    assert again.tests == 1 and again.last_test_idx == 30


def test_levels_impossible_string_and_junk_params():
    assert detect_h4_supports(_h4(low_at={10: 90.}, high_val=-5.)) == []
    assert detect_h4_supports(
        _h4(low_at={10: 90.}, close_at={20: 500.})) == []
    df = _h4(low_at={10: 90.})
    df["low"] = df["low"].astype(str)
    assert detect_h4_supports(df) == []
    dup = pd.concat([_h4(low_at={10: 90.}),
                     _h4(low_at={10: 90.})[["low"]]], axis=1)
    assert detect_h4_supports(dup) == []
    df = _h4(low_at={10: 90.})
    df.index = df.index[::-1]
    assert detect_h4_supports(df) == []
    for junk in (True, 2.5, "3", None):
        assert detect_h4_supports(_h4(low_at={10: 90.}),
                                  swing_n=junk) == []
    huge = detect_h4_supports(_h4(low_at={10: 90., 30: 91.}),
                              touch_tol_atr=1e308)
    zero = detect_h4_supports(_h4(low_at={10: 90., 30: 91.}),
                              touch_tol_atr=0.0)
    assert [lv.tests for lv in huge] == [lv.tests for lv in zero]
    prep = PreparedLevels(_h4(low_at={10: 90.}))
    for price, f_idx in (("95", 13), (True, 13), (-999., 13),
                         (95., True), (95., 13.9), (95., "13")):
        assert prep.nearest_support(price, f_idx) is None


# ----------------------------------------------------------- displacement
def _bars(rows, vols=None, start="2026-01-01"):
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                      dtype=float,
                      index=pd.date_range(start, periods=len(rows),
                                          freq="15min", tz="UTC"))
    if vols is not None:
        df["volume"] = vols
    return df


_STRONG = [(4095, 4098, 4080, 4092), (4085, 4110, 4090, 4093),
           (4115, 4145, 4110, 4140)]
_SWEEP = {"bar_pos": 0, "wick": 4080., "edge": 4090.}


def test_displacement_forged_wick_and_edge_mint_nothing():
    rows = [(4088, 4090, 4085, 4088)] * 5 + [
        (4095, 4098, 4080, 4092), (4101, 4106, 4100, 4105)]
    honest = evaluate_displacement(
        _bars(rows, [100] * 7),
        sweep={"bar_pos": 5, "wick": 4080., "edge": 4090.},
        direction=1, atr=30.)
    assert not honest.valid            # 0.83 ATR: no displacement
    forged = evaluate_displacement(
        _bars(rows, [100] * 7),
        sweep={"bar_pos": 5, "wick": 4050., "edge": 4090.},
        direction=1, atr=30.)
    assert not forged.valid            # wick never printed
    # Edge on the wrong side of the wick: BOS fallback is trivial.
    edge = evaluate_displacement(
        _bars(_STRONG, [100, 160, 170]),
        sweep={"bar_pos": 0, "wick": 4080., "edge": 1.},
        direction=1, atr=10.)
    assert not edge.valid
    ok = evaluate_displacement(_bars(_STRONG, [100, 160, 170]),
                               sweep=dict(_SWEEP), direction=1, atr=10.)
    assert ok.valid and ok.strength == "strong"


def test_displacement_junk_sweep_thresholds_and_types():
    weak = _bars([(4095, 4098, 4080, 4092), (4092, 4100, 4088, 4095),
                  (4095, 4108, 4095, 4105), (4105, 4115, 4105, 4112)],
                 [100, 160, 170, 180])
    base = evaluate_displacement(weak, sweep=dict(_SWEEP),
                                 direction=1, atr=20.)
    assert base.valid and base.strength == "weak"
    for junk in (-5., 0., float("nan"), "1.5", True):
        d = evaluate_displacement(weak, sweep=dict(_SWEEP),
                                  direction=1, atr=20.,
                                  disp_min_atr=junk)
        assert not d.valid, junk
    for sweep in ({"bar_pos": True, "wick": 4080.},
                  {"bar_pos": 0.9, "wick": 4080.},
                  {"bar_pos": "0", "wick": 4080.},
                  {"bar_pos": None}, "x"):
        d = evaluate_displacement(_bars(_STRONG), sweep=sweep,
                                  direction=1, atr=10.)
        assert not d.valid, sweep
    d = evaluate_displacement(_bars(_STRONG), sweep=dict(_SWEEP),
                              direction=1.0, atr=10.)
    assert not d.valid
    d = evaluate_displacement(_bars(_STRONG), sweep=dict(_SWEEP),
                              direction=1, atr=10., idm_level="4070")
    assert d.valid and d.inducement_taken is None


def test_displacement_string_prices_inf_volume_future_m5():
    df = _bars(_STRONG, [100, 160, 170])
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(str)
    assert not evaluate_displacement(
        df, sweep=dict(_SWEEP), direction=1, atr=10.).valid
    rows = [(4095, 4098, 4090, 4092)] * 20 + _STRONG
    vols = [100.] * 20 + [100, np.inf, 170]
    d = evaluate_displacement(_bars(rows, vols),
                              sweep={"bar_pos": 20, "wick": 4080.,
                                     "edge": 4090.},
                              direction=1, atr=10.)
    assert d.valid and d.volume_ok is None
    assert d.volume_ratio is None
    weak = _bars([(4095, 4098, 4080, 4092), (4092, 4100, 4088, 4095),
                  (4095, 4108, 4095, 4105), (4105, 4115, 4105, 4112)])
    m5_future = _bars([(4092, 4200, 4090, 4190)] * 3,
                      start="2027-01-01")
    d = evaluate_displacement(weak, sweep=dict(_SWEEP), direction=1,
                              atr=20., m5_frame=m5_future)
    assert "m5_confirmed" not in d.flags


def test_inducement_and_reaction_junk_fail_closed():
    frame = _bars(_STRONG)
    for args in ((frame, None, {}, 1, 10.),
                 (frame, {}, {}, 1, 0.),
                 (frame, {"wick": "x"},
                  {"move": "x", "extreme": "y", "leg_end_pos": "z"},
                  1, 10.),
                 (None, {}, {}, 1, 10.)):
        out = evaluate_inducement(*args, idm_level=4070.)
        assert out["taken"] is None or out["taken"] is False
    rows = [(4000, 4010, 3990, 4000)] * 30 + [
        (4000, 4030, 3995, 4025), (4025, 4060, 4020, 4055),
        (4055, 4070, 4050, 4065)]
    honest = measure_reaction(_bars(rows), entry=4000., stop=3990.,
                              direction=1)
    assert honest["displacement"] == "strong"
    wrong_stop = measure_reaction(_bars(rows), entry=4000., stop=4100.,
                                  direction=1)
    assert wrong_stop["displacement"] == "absent"
    dup = pd.concat([_bars(rows), _bars(rows)[["close"]]], axis=1)
    assert measure_reaction(dup, entry=4000., stop=3990.,
                            direction=1)["displacement"] == "absent"


# ------------------------------------------------------- structure / zones
def test_structure_no_retrigger_through_further_level():
    # BOS through 110 at 4; a further swing high (120) confirms
    # while price sits at 115 (inside 120, still beyond 110);
    # then a nearer swing high (105) confirms.  Price never
    # dipped back inside 110 or 105: no second cross exists.
    n = 14
    cl = np.array([100, 100, 100, 100, 112, 112, 112, 115,
                   np.nan, 115, 115, 115, 115, 115], float)
    h = cl + 1
    h[2], h[6], h[8] = 110, 120, 105
    lo = np.full(n, 90.)
    sh = np.zeros(n, bool)
    sh[[2, 6, 8]] = True
    sl = np.zeros(n, bool)
    sl[1] = True
    r = detect_structure(h, lo, cl, window_size=2, swing_high=sh,
                         swing_low=sl, confirm_lag=0)
    assert np.where(r.bos_bullish | r.choch_bullish)[0].tolist() == [4]
    # A genuine dip inside the broken level re-arms: re-cross fires.
    cl2 = cl.copy()
    cl2[7] = cl2[9] = 100.
    h2 = h.copy()
    h2[7] = h2[9] = 101.
    r2 = detect_structure(h2, lo, cl2, window_size=2, swing_high=sh,
                          swing_low=sl, confirm_lag=0)
    assert np.where(r2.bos_bullish)[0].tolist() == [4, 10]


def test_structure_dual_side_break_is_unknown_not_bullish():
    # Inverted levels (swing high 100 below swing low 105) both
    # become usable on the same bar and price sits between them:
    # both sides "break" at once — direction is unknown.
    h = np.array([100, 100, 100, 110, 110, 110, 110, 110], float)
    lo = np.array([90, 90, 90, 105, 90, 90, 90, 90], float)
    cl = np.array([95, 95, 95, np.nan, 102, 102, 102, 102], float)
    sh = np.zeros(8, bool)
    sh[2] = True
    sl = np.zeros(8, bool)
    sl[3] = True
    r = detect_structure(h, lo, cl, window_size=2, swing_high=sh,
                         swing_low=sl, confirm_lag=0)
    assert not (r.bos_bullish | r.bos_bearish
                | r.choch_bullish | r.choch_bearish).any()
    assert not r.trend.any()


def test_zones_absurd_threshold_and_overflow():
    sh = np.array([0, 1, 0, 0, 0, 0, 0, 0], bool)
    sl = np.array([0, 0, 1, 0, 0, 0, 0, 0], bool)
    with pytest.raises(ValueError):
        detect_zones([110.] * 8, [90.] * 8, [105.] * 8, window_size=1,
                     eq_threshold=10., swing_high=sh, swing_low=sl,
                     confirm_lag=0)
    z = detect_zones([1.7e308] * 8, [1.6e308] * 8, [1.65e308] * 8,
                     window_size=1, swing_high=sh, swing_low=sl,
                     confirm_lag=0)
    assert np.isfinite(z.equilibrium_level[3:]).all()
    assert z.equilibrium[3:].all()
    assert not z.discount[3:].any() and not z.premium[3:].any()


def test_composed_honest_sequence_and_corrupt_invariance():
    # Realistic swing/BOS sequence fires once; appending corrupt
    # future bars changes no past event (prefix stability).
    h = np.array([100, 101, 110, 101, 102, 113, 112, 111], float)
    lo = np.array([99, 99, 100, 95, 96, 100, 101, 100], float)
    cl = np.array([100, 100, 105, 98, 100, 112, 111, 110], float)
    r = detect_structure(h, lo, cl, window_size=2)
    assert np.where(r.bos_bullish)[0].tolist() == [5]
    h2 = np.r_[h, np.nan, np.inf]
    lo2 = np.r_[lo, np.nan, 1.]
    cl2 = np.r_[cl, np.nan, 1e9]
    r2 = detect_structure(h2, lo2, cl2, window_size=2)
    assert np.where(r2.bos_bullish)[0].tolist() == [5]
    z = detect_zones(h, lo, cl, window_size=2)
    z2 = detect_zones(h2, lo2, cl2, window_size=2)
    assert (z.premium == z2.premium[:8]).all()
    assert (z.discount == z2.discount[:8]).all()
