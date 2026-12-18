"""Playbooks round9 slice B: SMC/structure/pattern detectors.

Failing-first on base 9e8136a: live/patterns detectors minted
from corrupt/inverted/string bars and junk direction/lookback
params (only OB/premium were sound-gated); amd_phase could
never read manipulation/distribution (the sweep test compared
a bar against a range maximum that included itself) and
crashed on a DatetimeIndex once it could; detect_qm accepted
a neckline break printed before the right shoulder was even
confirmed and stayed present after price closed back through
the head; trend_bias let a future/stale faster frame overturn
the bias; ob_definitions crashed on empty/junk-period ATR,
minted direction-7 / inverted-zone / duplicate setups in
simulate/breaker/evaluate, read the forming HTF bar as bias,
and stats() fabricated from NaN/inf/text; chart_patterns
crashed on a missing H4 frame and scanned corrupt bars;
sweep_reclaim coerced junk params and simulate() booked R
from forged direction/index/spread; qm_checklist raised on
junk touch facts; levels_qm/turtle/inversion helpers raised
or coerced forged facts.  Composed rehearsals: honest AMD
manipulation->distribution, QM, OB/breaker, chart earner and
sweep-reclaim paths still fire, caller frames unmutated under
pandas Copy-on-Write.
"""
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from goldenswing.live import patterns as P
from goldenswing.playbooks import chart_patterns as CP
from goldenswing.playbooks import inversion as INV
from goldenswing.playbooks import levels_qm as LQ
from goldenswing.playbooks import ob_definitions as OB
from goldenswing.playbooks import qm_checklist as QC
from goldenswing.playbooks import sweep_reclaim as SR
from goldenswing.playbooks import turtle_soup as TS


def _frame(n=160, base=4000.0, step=0.05, freq="15min",
           start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + step * np.arange(n) + 2.0 * np.sin(np.arange(n) / 3.0)
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 1.0, "low": c - 1.0,
         "close": c + 0.2, "volume": 100.0}, index=idx)


def _path_frame(closes, freq="15min"):
    c = np.asarray(closes, float)
    idx = pd.date_range("2026-01-05", periods=len(c), freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 0.5,
         "low": c - 0.5, "close": c,
         "volume": 100.0}, index=idx)


# ------------------------------------------------- live/patterns
def test_patterns_corrupt_frames_and_junk_params_absent():
    good = _frame()
    corrupt = []
    d = good.copy()
    d.loc[d.index[-1], "close"] = np.nan
    corrupt.append(d)
    d = good.copy()
    d["high"] = d["low"] - 5.0  # inverted bars fabricated FVGs
    corrupt.append(d)
    d = good.copy()
    d["close"] = d["close"].astype(str)
    corrupt.append(d)
    d = good.copy()
    d["close"] = -d["close"]
    corrupt.append(d)
    d = good.copy()
    d.index = pd.DatetimeIndex([d.index[0]] * len(d))
    d["time"] = d.index
    corrupt.append(d)
    for df in corrupt:
        assert P.fvg_list(df) == []
        assert P.unfilled_fvgs(df) == []
        assert P.detect_qm(df)["present"] is False
        assert P.trend_bias(df)["bias"] == 0
        assert P.structure_event(df)["present"] is False
        assert P.liquidity_pools(df) == []
        assert P.inducement_level(df, direction=1)["present"] is False
        assert P.amd_phase(df)["phase"] == "unknown"
        assert P.detect_sweep(df, 4000.0, direction=1,
                              atr=1.0)["present"] is False
        assert P.volume_confirm(df)["present"] is False
    # Junk vocabulary is absent, never a coerced direction/lookback.
    for direction in (0, 7, True, "1", 1.5, None):
        assert P.detect_sweep(good, 4000.0, direction=direction,
                              atr=1.0)["present"] is False
        assert P.inducement_level(
            good, direction=direction)["present"] is False
        assert P.detect_displacement(
            good, direction=direction)["present"] is False
        assert P.turtle_soup(good, 4000.0,
                             direction=direction)["present"] is False
    for lookback in (0, -5, "x", 10.5, True, None):
        assert P.fvg_list(good, lookback=lookback) == []
        assert P.detect_qm(good, lookback=lookback)["present"] is False
        assert P.amd_phase(good, lookback=lookback)["phase"] == "unknown"
        assert P.liquidity_pools(good, lookback=lookback) == []
    assert P.liquidity_pools(good, tol_atr="x") == []
    assert P.liquidity_pools(good, tol_atr=float("inf")) == []
    assert P.liquidity_pools(good, min_points="x") == []
    assert P.detect_sweep(good, "4000", direction=1,
                          atr=1.0)["present"] is False
    assert P.detect_sweep(good, float("nan"), direction=1,
                          atr=1.0)["present"] is False
    assert P.detect_sweep(good, 4000.0, direction=1,
                          atr=float("inf"))["present"] is False
    assert P.detect_displacement(good, direction=1, window=-1,
                                 min_atr=-1.0)["present"] is False
    assert P.trend_bias(good, swing_n=0)["bias"] == 0
    assert P.trend_bias(good, swing_n="x")["bias"] == 0
    assert P.structure_event(good, trend="x")["present"] is False
    assert P.structure_event(good, config=object())["present"] is False
    d = good.copy()
    d["volume"] = np.inf
    assert P.volume_confirm(d)["present"] is False
    assert P.volume_confirm(good, ratio_min=float("nan"))["present"] \
        is False
    assert P.smt_divergence(good, _frame(base=100.0),
                            name=123)["present"] is False


def _amd_frame(sweep_at, distribute=False):
    n = 90
    c = np.full(n, 4000.0)
    df = _path_frame(c)
    df[["open", "high", "low", "close"]] = [4000.0, 4001.0,
                                            3999.0, 4000.0]
    # Sweep above the prior range, close back inside.
    df.loc[df.index[sweep_at],
           ["open", "high", "low", "close"]] = [4000.0, 4004.0,
                                                3999.0, 4000.0]
    if distribute:
        for k in range(sweep_at + 1, n):
            px = 4000.0 + (k - sweep_at) * 1.5
            df.loc[df.index[k],
                   ["open", "high", "low", "close"]] = \
                [px - 1.0, px + 0.5, px - 1.5, px]
    return df


def test_amd_manipulation_then_distribution_honest():
    manip = _amd_frame(89)
    assert P.amd_phase(manip)["phase"] == "manipulation"
    # Same read on a RangeIndex frame and behind a long prefix
    # (tail offset must not rewind into the prefix).
    assert P.amd_phase(
        manip.reset_index(drop=True))["phase"] == "manipulation"
    long = pd.concat([_frame(200, step=0.0, start="2026-01-01"), manip])
    assert P.amd_phase(long, lookback=90)["phase"] == "manipulation"
    dist = _amd_frame(78, distribute=True)
    assert P.amd_phase(dist)["phase"] == "distribution"


def _qm_closes(trigger_at, invalidate=False):
    pts = [(0, 4005.0), (20, 4020.0), (30, 4000.0), (40, 4030.0),
           (50, 4010.0), (60, 4022.0), (63, 4015.0)]
    closes = np.interp(np.arange(90), [p[0] for p in pts],
                       [p[1] for p in pts])
    closes[64:] = 4015.0
    closes[trigger_at] = 4005.0  # close below neckline 4010.5ish
    if trigger_at < 64:
        closes[trigger_at + 1:] = 4015.0
    else:
        closes[trigger_at:] = 4005.0
    if invalidate:
        closes[-3:] = [4020.0, 4035.0, 4036.0]
    return closes


def test_qm_sequence_and_invalidation():
    honest = _path_frame(_qm_closes(66))
    got = P.detect_qm(honest)
    assert got["present"] is True and got["direction"] == -1, got
    # Neckline break at shoulder+1: the right shoulder swing is
    # not confirmed until +3, so that break is not a QM sequence.
    early = _path_frame(_qm_closes(61))
    assert P.detect_qm(early)["present"] is False
    # Closed back through the head after the trigger: dead.
    dead = _path_frame(_qm_closes(66, invalidate=True))
    assert P.detect_qm(dead)["present"] is False


def test_trend_bias_faster_must_be_contemporaneous():
    fixtures = Path(__file__).resolve().parent / "fixtures"

    def load(name, now, minutes):
        df = pd.read_csv(fixtures / f"{name}.csv")
        df.index = pd.to_datetime(df.pop("timestamp"), utc=True)
        cutoff = pd.Timestamp(now) - pd.Timedelta(minutes=minutes)
        return df.iloc[:int(df.index.searchsorted(cutoff,
                                                  side="right"))]

    now = "2026-11-27T00:50:00Z"
    m15 = load("hot_scalp_26nov_reversal_m15", now, 15)
    m5 = load("hot_scalp_26nov_reversal_m5", now, 5)
    assert P.trend_bias(m15, faster=m5)["bias"] == 1
    for shift in (pd.Timedelta(days=7), pd.Timedelta(days=-7)):
        shifted = m5.copy()
        shifted.index = shifted.index + shift
        got = P.trend_bias(m15, faster=shifted)
        assert got["bias"] == -1 and got["overturn"] == 0, got


# ------------------------------------------------- ob_definitions
def test_ob_atr_swings_stats_degenerate():
    df = _frame(80)
    assert len(OB.wilder_atr(df.iloc[:0])) == 0
    for period in (0, -1, True, "x", 1.5, float("nan")):
        assert np.all(OB.wilder_atr(df, period=period) == 0)
    assert np.all(OB.wilder_atr(df) > 0)
    for n in (0, -1, True, 1.5, "x", None):
        assert OB.confirmed_swings([1.0, 3.0, 2.0],
                                   [1.0, 0.5, 2.0], n=n) == ([], [])
    assert OB.confirmed_swings("junk", [1.0]) == ([], [])
    assert OB.stats([float("nan"), 1.0]) == {"n": 0}
    assert OB.stats([float("inf")]) == {"n": 0}
    assert OB.stats(["x", 1.0]) == {"n": 0}
    assert OB.stats([True, 1.0]) == {"n": 0}
    assert OB.stats([1.0, -0.5])["n"] == 2
    assert OB.find_setups(df.iloc[:0]) == []
    bad = df.copy()
    bad["close"] = bad["close"].astype(str)
    assert OB.find_setups(bad) == []
    # A truthy-string gate must not silently choose a measured
    # variant: it is junk, so no setups at all.
    assert OB.find_setups(df, displacement_gate="yes") == []


def test_ob_simulate_breaker_evaluate_forged():
    df = _frame(160)
    base = {"direction": 1, "top": 4010.0, "bottom": 3990.0,
            "mid": 4000.0, "atr": 1.0, "formed": 10, "ob_bar": 9,
            "pos": 0.5, "evidence": {k: 0 for k in OB.CRITERIA}}
    for forged in (
            {**base, "direction": 7}, {**base, "direction": True},
            {**base, "top": 3990.0, "bottom": 4010.0},
            {**base, "mid": 5000.0}, {**base, "atr": -1.0},
            {**base, "atr": float("nan")}, {**base, "formed": -5},
            {**base, "formed": 9999}, {**base, "formed": "10"},
            {**base, "top": "4010"}):
        assert OB.simulate_setup(df, forged) is None, forged
        assert OB.breaker_setups(df, [forged]) == [], forged
        assert OB.evaluate(df, [forged]) == [], forged
    assert OB.simulate_setup(df, base, entry_mode="junk") is None
    assert OB.simulate_setup(df, base, rr=-2.0) is None
    assert OB.simulate_setup(df, base, rr=float("inf")) is None
    assert OB.simulate_setup(df, base, horizon=-5) is None
    assert OB.simulate_setup(df, base, target_mode="junk") is None
    assert OB.simulate_setup(df, None) is None
    # Duplicates never double-count one zone.
    assert len(OB.evaluate(df, [base, dict(base)])) <= 1
    assert len(OB.breaker_setups(df, [base, dict(base)])) <= 1
    assert OB.evaluate(df, "junk") == []
    assert OB.breaker_setups(df, None) == []


def test_ob_htf_bias_never_forming_or_stale():
    # HTF bias series stamped at bar open: at the open instant
    # that bar has not closed, and a year later it is stale.
    times = pd.date_range("2026-01-01", periods=3, freq="4h",
                          tz="UTC").to_numpy()
    bias = np.array([1, 1, 1])
    assert OB._bias_at(times, bias, times[0]) == 0
    assert OB._bias_at(times, bias,
                       times[0] + np.timedelta64(4, "h")) == 1
    assert OB._bias_at(times, bias,
                       times[-1] + np.timedelta64(365, "D")) == 0


# ------------------------------------------------- chart patterns
def test_chart_patterns_corrupt_and_missing_bias():
    rng = np.random.default_rng(3)
    close = 4000 + np.cumsum(rng.normal(0, 3, 300))
    h1 = _path_frame(close, freq="1h")
    h4 = _path_frame(4000 + np.cumsum(rng.normal(0, 6, 300)),
                     freq="4h")
    assert isinstance(CP.chart_pattern2_trades(h1, h4), dict)
    assert CP.chart_pattern2_trades(h1, None) == {}
    assert CP.chart_pattern2_trades(None, h4) == {}
    bad = h1.copy()
    bad.loc[bad.index[100], "close"] = np.nan
    assert CP.chart_pattern2_trades(bad, h4) == {}
    bad = h1.copy()
    bad["high"] = bad["low"] - 1.0
    assert CP.chart_pattern2_trades(bad, h4) == {}
    assert CP.earner_triggers("rectangle_dn", bad, h4) == []
    assert CP.earner_triggers(123, h1, h4) == []


# ------------------------------------------------- sweep reclaim
def _sweep_series():
    base = list(2000 - np.arange(400) * 0.4)
    c = np.asarray(base, float)
    o = np.roll(c, 1)
    o[0] = c[0]
    idx = pd.date_range("2026-01-01", periods=400, freq="15min",
                        tz="UTC")
    df = pd.DataFrame(
        {"time": idx, "open": o, "high": np.maximum(o, c) + 0.5,
         "low": np.minimum(o, c) - 0.5, "close": c,
         "volume": 100.0}, index=idx)
    i = 390
    df.loc[df.index[i], ["high", "low", "close"]] = \
        [df.close.iloc[i] + 6, df.close.iloc[i] - 1,
         df.close.iloc[i] + 4]
    lvl = df.high.iloc[i]
    df.loc[df.index[i + 6], ["open", "high", "low", "close"]] = \
        [lvl - 2, lvl + 0.6, lvl - 2.5, lvl - 1.5]
    df.loc[df.index[i + 7], ["open", "high", "low", "close"]] = \
        [lvl - 1.6, lvl - 1.2, lvl - 5.0, lvl - 4.8]
    return df


def test_sweep_reclaim_params_and_simulate_forged():
    df = _sweep_series()
    honest = SR.detect(df, None, bias=False)
    assert honest and honest[-1].direction == -1
    for kw in ({"strength": 0}, {"strength": -1},
               {"strength": "x"}, {"strength": True},
               {"depth_min": 2.0, "depth_max": -1.0},
               {"depth_min": float("nan")},
               {"reclaim_bars": -1}, {"cooldown": -1},
               {"stop_atr": 0.0}, {"target_r": -1.0},
               {"min_score": float("nan")}, {"bias": "yes"}):
        assert SR.detect(df, None, **kw) == [], kw
    bad = df.copy()
    bad["volume"] = np.nan
    for sig in SR.detect(bad, None, bias=False):
        assert np.isfinite(sig.score) and 0 <= sig.score <= 100
    sig = honest[-1]
    assert np.isfinite(SR.simulate(df, sig))  # honest path books R
    forged = SR.ReclaimSignal(
        index=-100, direction=7, entry=4000.0, stop=3990.0,
        target=4020.0, level=4000.0, extreme=3990.0, score=999.0,
        grade="A+", components={})
    assert SR.simulate(df, forged) == 0.0
    assert SR.simulate(df, sig, hold=-5) == 0.0
    assert SR.simulate(df, sig, spread=-100.0) == 0.0
    assert SR.simulate(df, None) == 0.0
    future = SR.ReclaimSignal(
        index=9999, direction=1, entry=4000.0, stop=3990.0,
        target=4020.0, level=4000.0, extreme=3990.0, score=1.0,
        grade="B", components={})
    assert SR.simulate(df, future, hold=0) == 0.0


# ------------------------------------------------- QM checklist etc
def test_qm_checklist_and_family_helpers_junk():
    df = _frame(120)
    o, h, l, c = (df[x].to_numpy(float)
                  for x in ("open", "high", "low", "close"))
    abstain = {"conviction": 0.0, "evidence": {}, "wait_bars": 0,
               "session": None, "rejection": False}
    touch = NS(direction=1, touch_index=50, break_index=40,
               p2_index=30, tags=["sweep_head"], qm_level=4000.0,
               target_r="2")
    assert QC.checklist_evidence(touch, o, h, l, c) == abstain
    assert QC.checklist_evidence(None, o, h, l, c) == abstain
    good_touch = NS(direction=1, touch_index=50, break_index=40,
                    p2_index=30, tags=["sweep_head"],
                    qm_level=4000.0, target_r=2.5)
    assert QC.checklist_evidence(good_touch, o[:10], h, l, c) \
        == abstain
    nan_touch = NS(direction=1, touch_index=50, break_index=40,
                   p2_index=30, tags=[], qm_level=float("nan"),
                   target_r=2.5)
    got = QC.checklist_evidence(nan_touch, o, h, l, c)
    assert "rejection_candle" not in got["evidence"]
    assert QC.conviction_score_delta(10 ** 400) == 0.0
    assert QC.conviction_score_delta(2.0) == 4.0

    assert LQ.h4_swing_lows(df.assign(low="x")) == []
    assert LQ.h4_swing_lows(None) == []
    hi, lo = TS.asia_pool_context(df.assign(high=np.nan, low=np.nan))
    assert all(v is None for v in hi + lo)
    assert TS.h4_swing_levels(df.reset_index(drop=True)) == []
    setup = {"fvg_top": "4010", "fvg_bottom": True,
             "confirm_idx": "50"}
    assert TS.level_gate(setup, 4010.0, None, [(40, 4005.0)],
                         atr=float("inf")) is False
    assert TS.level_gate({"fvg_top": 4010.0, "fvg_bottom": 4000.0,
                          "confirm_idx": 50}, float("nan"), None,
                         [(40, float("nan"))], atr=1.0) is False
    assert TS.level_gate({"fvg_top": 4010.0, "fvg_bottom": 4000.0,
                          "confirm_idx": 50}, 4010.0, None,
                         [(40, 4005.0)], mode="junk",
                         atr=1.0) is False
    assert INV.htf_gate({"direction": True, "zone_formed_idx": "0",
                         "inversion_idx": 5}, True, 1) is False
    assert INV.htf_gate({"direction": 1}, "x", 1) is False
    assert INV.htf_gate({"direction": 1, "zone_formed_idx": 0,
                         "inversion_idx": 5}, 1, 1,
                        mode="junk") is False
    meas = INV.family_measurement(df, [
        NS(context={"entry": "4000", "stop": 3990, "direction": True},
           entry_index="1", exit_index=10),
        NS(context={"entry": 4000, "stop": 3990, "direction": 7},
           entry_index=1, exit_index=10),
        NS(context=None, entry_index=1, exit_index=10)])
    assert meas["trades"] == 0


# ------------------------------------------------- composed / CoW
def test_composed_honest_paths_cow_unmutated():
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(600, step=0.02)
        before = df.copy(deep=True)
        setups = OB.find_setups(df, _frame(200, freq="4h"))
        breakers = OB.breaker_setups(df, setups)
        trades = OB.evaluate(df, setups)
        for s in setups + breakers:
            assert s["direction"] in (1, -1)
            assert s["top"] > s["bottom"] > 0
            assert np.isfinite(s["mid"])
        for t in trades:
            assert np.isfinite(t["r"])
        assert P.order_blocks(df) is not None
        assert P.fvg_list(df) is not None
        pd.testing.assert_frame_equal(df, before)
