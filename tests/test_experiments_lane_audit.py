"""Experiments lane audit: degenerate inputs read absent, never as
evidence; no negative-index wrap (lookahead); honesty fixes pinned
(bollinger entry bar, imbalance CE stop side, opening-range daily
bias SMA slice, opening same-bar stop at the stop)."""
import math

import numpy as np
import pandas as pd

from goldenswing.experiments import body_stop as BS
from goldenswing.experiments import bodybreak_confirm as BB
from goldenswing.experiments import bollinger_trends as BT
from goldenswing.experiments import candles as C
from goldenswing.experiments import choch_fvg as CF
from goldenswing.experiments import divergence as DV
from goldenswing.experiments import engulf_trigger as ET
from goldenswing.experiments import failure_modes as FM
from goldenswing.experiments import imbalance as IM
from goldenswing.experiments import marco_sweep as MS
from goldenswing.experiments import min_rr as MR
from goldenswing.experiments import opening_range as OR
from goldenswing.experiments import ote_entry as OE
from goldenswing.experiments import placement as PL
from goldenswing.experiments import retest_entry as RE
from goldenswing.experiments import trendline_claims as TC
from goldenswing.golden.detector import GoldenSignal

NAN, INF = float("nan"), float("inf")


def _df(n=80, price=100.0):
    return pd.DataFrame({"open": [price] * n, "high": [price + 1] * n,
                         "low": [price - 1] * n, "close": [price] * n})


def test_body_organs_refuse_garbage_direction_and_wrap():
    o = np.array([100.0, 101, 102])
    c = np.array([101.0, 100, 103])
    for d in (0, 2, -2):
        assert math.isnan(BS.body_anchor(o, c, 0, d))
        assert BB.body_break_trigger(o, c, 0, 2, d) is False
    assert math.isnan(BS.body_anchor(o, c, -1, 1))     # no wrap
    assert BB.body_break_trigger(o, c, 0, -1, 1) is False
    assert math.isnan(BS.body_anchor(np.array([NAN]),
                                     np.array([100.0]), 0, 1))
    # clean parity
    assert BS.body_anchor(o, c, 0, 1) == 100.0
    assert BB.body_break_trigger(o, c, 0, 2, 1) is True


def test_candles_geometry_no_wrap_and_atr_not_poisoned():
    o = np.array([100.0, 100])
    h = np.array([101.0, 101])
    low = np.array([90.0, 99])
    c = np.array([100.5, 100.5])
    assert C.pin_bar(o, h, low, c, -1) == 0
    assert C.pin_bar(o, h, low, c, 5) == 0
    df = _df()
    df.loc[20, "high"] = INF
    atr = C._atr(df)
    assert np.all(np.isfinite(atr[13:]))
    assert len(C._atr(df.iloc[:0])) == 0
    bad = C.CandleSetup(index=10, signal="pin", direction=2, stop=99,
                        risk=1, atr=1)
    assert C.simulate(_df(), bad) is None
    bad2 = C.CandleSetup(index=10, signal="pin", direction=1, stop=NAN,
                         risk=1, atr=1)
    assert C.simulate(_df(), bad2) is None
    stats = C._cell_stats([])
    assert stats["n"] == 0 and math.isnan(stats["pf"])


def test_bollinger_entry_bar_walked_and_nan_squeeze_absent():
    assert BT.squeeze_episodes(np.array([NAN] * 6)) == []
    df = _df(10)
    df.loc[1, "low"] = 90.0          # entry bar trades through stop
    df.loc[1, "open"] = 100.0
    out = BT._simulate_breakout(df, 0, 1, 95.0)
    assert out is not None and out.exit_reason == "stop"
    assert out.exit_index == 1 and out.r_net < -1.0
    assert BT._simulate_breakout(df, 0, 2, 95.0) is None
    assert BT._simulate_breakout(df, 0, 1, NAN) is None
    assert BT._pf([1.0, NAN, -0.5]) == 2.0
    assert math.isnan(BT._pf([]))


def test_choch_refuses_degenerate():
    assert CF._fvg_alive(np.array([1.0]), np.array([2.0]),
                         10, 5, 0, 0, 0) is False
    assert math.isnan(CF._fill_price(0, 100, NAN))
    st = CF.SleeveSetup(index=0, direction=1, mid=100, stop=99, risk=0,
                        atr=1, fvg_top=101, fvg_bottom=99,
                        fvg_created_at=0, choch_index=0, choch_level=99)
    assert CF.simulate_trade(_df(10), CF.SleeveFill(st, 1, 100, True),
                             102) is None
    st2 = CF.SleeveSetup(index=-1, direction=1, mid=100, stop=99, risk=1,
                         atr=1, fvg_top=101, fvg_bottom=99,
                         fvg_created_at=0, choch_index=0, choch_level=99)
    assert CF.find_fill(_df(10), st2) is None


def test_divergence_and_engulf_degenerate():
    assert DV._bucket_stats([1.0, NAN])["n"] == 1

    class _Dv:
        kind = "bogus"
        confirmed_at = 0

    class _Fs:
        def __init__(self):
            self.divergences = [_Dv()]

    class _S:
        features = type("F", (), {"divergence": _Fs()})()

    assert sum(DV.divergence_census([_S()]).values()) == 0

    class _Sw:
        extreme = NAN
        index = 0
        direction = 1

    assert math.isnan(ET._invalidation(_Sw(), NAN, 1))
    assert math.isnan(ET._invalidation(_Sw(), 1.0, 0))
    assert ET.scan_variant(_df(10), [], None, "bogus") == []


def test_failure_modes_degenerate():
    assert FM.classify(NAN) is FM.FailureKind.INSUFFICIENT
    assert FM.classify(INF) is FM.FailureKind.INSUFFICIENT
    assert FM.classify(2.0) is FM.FailureKind.TIMING
    assert FM._drift(np.full(30, 100.0), np.full(30, 101.0),
                     np.full(30, 99.0), 0, 0, 100, 1, 24, 30) is None
    assert FM._drift(np.full(30, 100.0), np.full(30, 101.0),
                     np.full(30, 99.0), -1, 1, 100, 1, 24, 30) is None
    assert FM.verdict({"direction": NAN}) == "no-data"
    assert FM.verdict({}) == "no-data"
    assert FM.diagnose_trades(_df(30), [{"exit_reason": "stop"}]) == []
    assert FM.run_random_control(_df(30), n=-5) == []


def test_imbalance_stop_side_and_degenerate():
    gap = IM.Gap(direction=1, top=105, bottom=100, created_at=0, size=5,
                 atr_at=1, disp_body_ratio=1, disp_vol_pct=0.5,
                 daily_bias=1)
    life = IM.GapLife(gap=gap, end_index=5, end_kind="wick",
                      first_touch_index=5)
    df = pd.DataFrame({"open": [106.0] * 80, "high": [107.0] * 80,
                       "low": [100.0] * 80, "close": [106.0] * 80})
    res = IM.ce_vs_edge(df, [life], np.ones(80))
    # stop beyond far edge BELOW entry: the bounce is a win, not -1R
    assert res and all(r.r_mult > 0 for r in res)
    assert math.isnan(IM._walk_trade(np.full(80, 100.0),
                                     np.full(80, 101.0),
                                     np.full(80, 99.0), 0, 100, 99,
                                     102, 1, NAN)[0])
    assert IM.detect_gaps(df.iloc[:3].assign(low=[99.0, 100, INF])) == []
    assert np.all(np.isnan(IM._atr(np.array([2.0]), np.array([1.0]),
                                   np.array([1.5]))))
    assert IM.placebo_stats(df.iloc[:10], [gap])[
        "placebo_fill_within_24"][1] == 0
    assert IM._daily_bias(np.array([-100.0] * 48), 48 - 1) == 0


def test_marco_and_min_rr_degenerate():
    assert MS._count_touches(np.full(10, 100.0), np.full(10, 99.0),
                             np.full(10, 99.5), 101, INF, 5, "bsl") == 0
    assert MS._count_touches(np.full(10, 100.0), np.full(10, 99.0),
                             np.full(10, 99.5), 101, 1.0, 5, "xyz") == 0
    assert MS._level_side(0) == ""
    sig = GoldenSignal(index=0, timestamp=None, direction=1, score=100,
                       kind="x", entry_ref=100, invalidation=99,
                       targets=[INF], atr=1)
    assert MR.qualification(sig, 2.0) == (False, None)
    sig2 = GoldenSignal(index=0, timestamp=None, direction=2, score=100,
                        kind="x", entry_ref=100, invalidation=99,
                        targets=[110], atr=1)
    assert MR.qualification(sig2, 2.0) == (False, None)
    assert MR.verdict_for({}, MR.FilterResult(2, 0, 0, {}, {}, {})) \
        == "NO-DATA"


def test_opening_range_lookahead_and_same_bar_stop():
    idx = pd.date_range("2026-01-01 15:00", periods=30, freq="D",
                        tz="UTC")
    daily = pd.DataFrame(
        {"close": [100.0] * 21 + [101.0] + [1000.0] * 8,
         "high": [101.0] * 30, "low": [99.0] * 30}, index=idx)
    # future 1000 closes must not enter the SMA: prev 101 > sma 100
    assert OR._daily_bias(daily, idx[22].date()) == 1
    assert OR.opening_range(_df(0), "5m")[2] == 0
    assert OR.has_fvg(np.array([100.0] * 3), np.array([99.0, 99, INF]),
                      2, 1) is False
    assert OR.has_fvg(np.array([100.0] * 3), np.array([99.0] * 3),
                      99, 1) is False
    setup = OR.ORSetup(day=None, direction=1, or_hi=101, or_lo=99,
                       or_width=2, break_pos=0, expiry=10)
    fill = OR.ORFill(setup, 1, 101, True)
    out = OR.simulate_trade(_df(10), 9, fill, 105)
    assert out is not None and out.r_net < -1.0   # exit at stop
    assert OR._level_target(setup, 101, NAN, None) is None


def test_ote_placement_retest_trendline_degenerate():
    assert all(math.isnan(x) for x in OE._ote_zone(1, 110, 100))
    assert all(math.isnan(x) for x in OE._ote_zone(0, 100, 110))
    assert PL._simulate(_df(10), 0, 1, NAN, "x") is None
    assert PL._simulate(_df(10), -1, 1, 99, "x") is None
    stats = PL._stats([PL.PlacementOutcome("x", 0, 1, 100, 99, NAN,
                                           "stop", 1)], "x")
    assert stats.n_trades == 0 and math.isnan(stats.avg_r)
    assert math.isnan(RE._fill_price(0, 100, 101))
    assert RE.scan_setups(_df(10), [], entry="bogus") == []
    assert TC._rs([1.0, NAN, -0.5])["n"] == 2
    assert math.isnan(TC._rs([])["pf"])
    assert TC.build_lines(_df(10), [], None, "bogus") == []
