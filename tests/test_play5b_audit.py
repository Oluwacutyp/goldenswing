"""Playbooks round5 slice B audit: hierarchy / families /
composition degenerate, dead-live, lookahead, fail-open.

Failing-first on base 3d8aba8: NaN/bool/direction-2 facts
passed check_live_signal in hierarchy + owner_shape; NaN HTF
close passed EMA bias; future setup + future M1 BOS minted a
live candidate on the last M5 bar; stale and mislabelled HTF
frames voted; NaN-stop setups/triggers minted candidates in
hierarchy and sequence composition; duplicate triggers
entered twice; opposite BOS after a direction BOS in the
same M15 bucket was ignored; ancient M5 BOS bucketed onto
M15 bar 0; simulate() fabricated R from NaN/wrong-side/
negative-index/negative-spread geometry; stale asof/bias
reads voted forever; Paul _sound passed inverted/NaN-open
bars.  Composed rehearsal: multi-TF hierarchy sane entry is
causal (entry bar ends after the setup), corrupt HTF refused.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks import chart_patterns_mtf as CM
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import owner_method as OM
from goldenswing.playbooks import owner_shape as OS
from goldenswing.playbooks import paul_setups as PS
from goldenswing.playbooks import sequence_composition as SC
from goldenswing.playbooks import strategy_breadth as SB
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.market_maker import Context


def _frame(n, freq, start="2026-01-01", base=4000.0, step=0.05):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + step * np.arange(n) + 2.0 * np.sin(np.arange(n) / 3.0)
    return pd.DataFrame({"time": idx, "open": c, "high": c + 0.1,
                         "low": c - 0.1, "close": c})


def _ctx(df):
    return EngineContext(
        df=df.set_index(pd.DatetimeIndex(df["time"])),
        states=[], years=0.1, instrument="XAUUSD")


def _hier(setup, *, h4=None, d1=None, m1=None):
    m5 = _frame(600, "5min", "2026-03-01")
    pb = H.MacdHierM1Playbook()
    pb.set_frames(
        m5_df=m5, h1_df=_frame(400, "1h", "2026-02-20"),
        h4_df=_frame(300, "4h", "2026-01-15") if h4 is None else h4,
        d1_df=_frame(300, "1D", "2025-06-01") if d1 is None else d1,
        m15_df=_frame(400, "15min", "2026-02-20"),
        m1_df=_frame(3000, "1min", "2026-03-01") if m1 is None else m1)
    pb._setups = lambda fr: setup
    return pb, m5


_M5 = _frame(600, "5min", "2026-03-01")
_M5_END = _M5["time"].iloc[-1] + pd.Timedelta(minutes=5)
_SETUP_T = _M5_END - pd.Timedelta(hours=1)


# ---------------------------------------------------------- hierarchy
def test_hierarchy_composed_sane_causal_entry():
    pb, m5 = _hier([(_SETUP_T, 1, 3900.0, 4000.0)])
    out = pb.candidates(_ctx(m5))
    assert len(out) == 1
    cand = out[0]
    entry_end = m5["time"].iloc[cand.entry_index] \
        + pd.Timedelta(minutes=5)
    # Entry bar closes after the setup close (the M1 BOS inside
    # it is known by then); the old mapping entered at the bar
    # that closed before the BOS existed.
    assert entry_end > _SETUP_T
    assert cand.context["direction"] == 1
    assert (cand.context["entry"] - cand.context["stop"]) > 0
    ok, _ = pb.check_live_signal(None, None, cand.context)
    assert ok


@pytest.mark.parametrize("setup", [
    [(_M5_END + pd.Timedelta(minutes=30), 1, 3900.0, 4000.0)],
    [(_SETUP_T, 1, float("nan"), 4000.0)],
    [(_SETUP_T, True, 3900.0, 4000.0)],
    [(_SETUP_T, 2, 3900.0, 4000.0)],
    [(_SETUP_T, 1, float("inf"), 4000.0)],
])
def test_hierarchy_junk_or_future_setup_mints_nothing(setup):
    pb, m5 = _hier(setup, m1=_frame(4000, "1min", "2026-03-01"))
    assert pb.candidates(_ctx(m5)) == []


def test_hierarchy_duplicate_setup_one_candidate():
    setup = [(_SETUP_T, 1, 3900.0, 4000.0)] * 3
    pb, m5 = _hier(setup)
    assert len(pb.candidates(_ctx(m5))) == 1


def test_hierarchy_stale_htf_bias_refused():
    pb, m5 = _hier([(_SETUP_T, 1, 3900.0, 4000.0)],
                   h4=_frame(300, "4h", "2025-11-01"),
                   d1=_frame(300, "1D", "2025-01-01"))
    assert pb.candidates(_ctx(m5)) == []


def test_hierarchy_mislabelled_htf_refused():
    pb, m5 = _hier([(_SETUP_T, 1, 3900.0, 4000.0)],
                   h4=_frame(300, "5min", "2026-03-01"),
                   d1=_frame(300, "5min", "2026-03-01"))
    assert pb.candidates(_ctx(m5)) == []
    assert "mislabelled" in pb.last_error


def test_hierarchy_nan_htf_bias_refused():
    pb = H.MacdHierM1Playbook()
    fr = {}
    for tf, f in [("H4", _frame(300, "4h", "2026-01-15")),
                  ("D1", _frame(300, "1D", "2025-06-01"))]:
        f = f.copy()
        f.loc[f.index[-1], ["high", "close"]] = np.nan
        fr[tf] = H._prep_frame(tf, f)
    assert pb._bias_ok(fr, fr["H4"].end[-1], 1) is False


@pytest.mark.parametrize("facts", [
    {"entry": float("nan"), "stop": 3990.0, "target": 4015.0,
     "direction": 1},
    {"entry": float("inf"), "stop": 3990.0,
     "target": float("inf"), "direction": 1},
    {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
     "direction": True},
    {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
     "direction": 2},
    {"entry": 4000.0, "stop": 4010.0, "target": 4015.0,
     "direction": 1},
])
def test_hierarchy_check_live_junk_refused(facts):
    pb = H.MacdHierM1Playbook()
    ok, _ = pb.check_live_signal(None, None,
                                 {**facts, pb.name: {}})
    assert ok is False


def test_hierarchy_collectors_refuse_corrupt_frame():
    bad = _frame(400, "15min")
    bad.loc[200, "close"] = np.nan
    f = H._prep_frame("M15", bad)
    assert H.fib_setups(f) == []
    assert H.indicator_setups(f, "rsi_cross") == []
    assert H.candle_setups(f, "engulfing") == []


# ---------------------------------------------------------- owner shape
def _owner_evidence():
    return {"trigger": "breaker",
            "direction_alignment": {
                tf: {"direction": 1} for tf in ("H4", "H1", "M15")},
            "confirmation": {"pattern": "pin", "tf": "M15"},
            "structure_shift": {"direction": 1}}


@pytest.mark.parametrize("facts", [
    {"entry": float("nan"), "stop": 3990.0, "target": 4015.0,
     "direction": 1, "owner_shape": _owner_evidence()},
    {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
     "direction": True, "owner_shape": _owner_evidence()},
    {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
     "direction": 1,
     "owner_shape": {**_owner_evidence(),
                     "direction_alignment": {}}},
    {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
     "direction": 1,
     "owner_shape": {**_owner_evidence(),
                     "confirmation": {"pattern": "doji",
                                      "tf": "M15"}}},
])
def test_owner_check_live_junk_refused(facts):
    ok, _ = OS.OwnerShapePlaybook().check_live_signal(
        None, None, facts)
    assert ok is False


def test_owner_structure_shift_opposite_after_kills():
    bos = {10: [{"m5_index": 1, "direction": 1, "m15_index": 10},
                {"m5_index": 2, "direction": -1, "m15_index": 10}]}
    assert OS._structure_shift(bos, 10, 1) is None
    bos[10] = bos[10][::-1]
    assert OS._structure_shift(bos, 10, 1) is not None


def test_owner_ancient_m5_bos_not_bucketed_to_bar0():
    m15t = pd.date_range("2026-03-01", periods=50, freq="15min",
                         tz="UTC")
    assert OS._bos_by_m15(_frame(300, "5min", "2026-01-01"),
                          m15t) == {}


def test_owner_floor_legs_junk_direction():
    legs = OS.floor_legs(4000.0, 3996.0, 4006.0, 2, 10.0)
    assert legs["floor_passed"] is False
    assert legs["floor_inv_x"] is None


def test_owner_mislabelled_frames_not_threaded():
    pb = OS.OwnerShapePlaybook()
    f = _frame(400, "15min", "2026-02-01")
    pb.set_frames(f, f, f)  # one clock aliased into three votes
    assert pb.frames_threaded is False
    assert pb.candidates(_ctx(_frame(400, "15min",
                                     "2026-02-01"))) == []


# ---------------------------------------------------------- owner method
@pytest.mark.parametrize("trig,kw", [
    (OM.Trigger("x", 10, 1, 4000.0, float("nan"), 4015.0), {}),
    (OM.Trigger("x", 10, 1, 4000.0, 4010.0, 4015.0), {}),
    (OM.Trigger("x", 10, 2, 4000.0, 3990.0, 4015.0), {}),
    (OM.Trigger("x", 10, True, 4000.0, 3990.0, 4015.0), {}),
    (OM.Trigger("x", -5, 1, 4000.0, 3990.0, 4015.0), {}),
    (OM.Trigger("x", 10, 1, 4000.0, 3990.0, 4015.0),
     {"spread": -5.0}),
    (OM.Trigger("x", 10, 1, 4000.0, 3990.0, 3985.0), {}),
])
def test_owner_method_simulate_junk_none(trig, kw):
    assert OM.simulate(_frame(50, "15min"), trig, **kw) is None


def test_owner_method_simulate_sane():
    df = _frame(50, "15min", step=0.5)
    out = OM.simulate(df, OM.Trigger(
        "x", 10, 1, float(df["close"][10]),
        float(df["close"][10] - 5), float(df["close"][10] + 7.5)))
    assert out is not None and np.isfinite(out["r"])


def test_owner_method_asof_and_key_level_stale():
    h4 = _frame(300, "4h", "2025-01-01")
    times = pd.Series(pd.date_range("2026-06-01", periods=3,
                                    freq="15min", tz="UTC"))
    assert (OM.asof_dir(h4, OM.direction_series(h4), "H4",
                        times) == 0).all()
    assert not OM.key_level(
        h4, times, np.array([h4["close"].iloc[-1]] * 3)).any()


def test_owner_method_confirmation_junk():
    df = _frame(50, "15min")
    assert OM.confirmation_candle(df, 10, 0) is None
    assert OM.confirmation_candle(df, -1, 1) is None
    assert OM.confirmation_candle(df, 999, 1) is None


# ---------------------------------------------------------- sequence
def _seq_fixture():
    n = 400
    m15 = _frame(n, "15min", "2026-01-01", step=0.1)
    # sound bearish 105 -> bullish engulfing 106
    base = float(m15["close"][104])
    m15.loc[105, ["open", "high", "low", "close"]] = [
        base + 1, base + 1.1, base - 1.1, base - 1]
    m15.loc[106, ["open", "high", "low", "close"]] = [
        base - 1.5, base + 2.1, base - 1.6, base + 2]
    ctx = Context(bias=np.ones(n, int),
                  keylevel=np.ones(n, bool), struct={},
                  bos_by_bar={105: [1]},
                  dealing_mid=np.full(n, 4000.0),
                  bias_htf=np.ones(n, int))
    trig = OM.Trigger("x", 100, 1, float(m15["close"][100]),
                      float(m15["close"][100] - 5),
                      float(m15["close"][100] + 7.5))
    return m15, ctx, trig


def test_sequence_sane_and_duplicate_one_entry():
    m15, ctx, trig = _seq_fixture()
    out, funnel = SC.sequence_triggers(m15, ctx, [trig, trig])
    assert len(out) == 1 and funnel["entered"] == 1
    assert np.isfinite(out[0].stop)


@pytest.mark.parametrize("trig", [
    OM.Trigger("x", 100, 1, 4010.0, float("nan"), float("nan")),
    OM.Trigger("x", -300, 1, 4010.0, 4005.0, 4017.5),
    OM.Trigger("x", 100, 2, 4010.0, 4005.0, 4017.5),
    OM.Trigger("x", 100, 1, 4010.0, 4015.0, 4017.5),
])
def test_sequence_junk_trigger_mints_nothing(trig):
    m15, ctx, _ = _seq_fixture()
    assert SC.sequence_triggers(m15, ctx, [trig])[0] == []
    assert SC.validity_sequence_triggers(m15, ctx, [trig])[0] == []
    assert SC.conviction_sequence_triggers(m15, ctx, [trig])[0] == []


def test_sequence_unknown_vocabulary_refused():
    m15, ctx, trig = _seq_fixture()
    assert SC.sequence_triggers(m15, ctx, [trig],
                                window="bogus")[0] == []
    assert SC.conviction_sequence_triggers(
        m15, ctx, [trig], threshold=float("nan"))[0] == []


def test_sequence_opposite_bos_after_direction_kills():
    m15, ctx, trig = _seq_fixture()
    ctx.bos_by_bar = {105: [1, -1]}
    assert SC.sequence_triggers(m15, ctx, [trig])[0] == []


# ---------------------------------------------------------- breadth
@pytest.mark.parametrize("args,kw", [
    ((10, 1, float("nan")), {}),
    ((10, 1, 4010.0), {}),
    ((10, 0, 3990.0), {}),
    ((10, 2, 3990.0), {}),
    ((-5, 1, 3990.0), {}),
    ((10, 1, 3990.0), {"rr": -1.5}),
    ((10, 1, 3990.0), {"spread": -1.0}),
])
def test_breadth_simulate_junk_none(args, kw):
    assert SB.simulate(_frame(50, "15min"), *args, **kw) is None


def test_breadth_candle_pattern_bounds():
    df = _frame(50, "15min")
    assert SB.candle_pattern(df, 999, 1) is None
    assert SB.candle_pattern(df, 10, 0) is None


def test_breadth_structure_states_stale_ext_zero():
    m15 = _frame(400, "15min", "2026-03-01", step=0.1)
    ext, _internal, align = SB.structure_states(
        m15, _frame(400, "5min", "2026-03-01", step=0.1),
        _frame(400, "1h", "2026-02-01", step=0.1),
        _frame(300, "4h", "2025-01-01"))
    assert (ext == 0).all()
    assert (np.abs(align) <= 3).all()


def test_breadth_ichimoku_mislabelled_frames_empty():
    f = _frame(400, "15min", "2026-02-01")
    out = SB.ichimoku_trades(f, f, f)
    assert all(v == [] for v in out.values())


# ---------------------------------------------------------- chart mtf
def test_chart_mtf_bias_stale_and_mislabelled_nan():
    df = _frame(100, "15min", "2026-03-01")
    stale = CM.bias_series(df, "M15",
                           _frame(300, "1h", "2025-01-01", step=1.0))
    assert np.isnan(stale[-3:]).all()
    mis = CM.bias_series(df, "M15",
                         _frame(300, "1D", "2025-06-01", step=1.0))
    assert np.isnan(mis).all()
    assert np.isnan(CM.bias_series(df, "bogus", df)).all()


def test_chart_mtf_unknown_earner_refused_not_crash():
    df = _frame(200, "15min", "2026-02-01")
    assert CM.earner_triggers_mtf("nope", "M15", df, df) == []
    assert CM.pattern_trades_mtf(df, "M15", df) == {}


# ---------------------------------------------------------- paul (additive)
def test_paul_sound_rejects_inverted_and_nan_open():
    assert PS._sound(H._prep_frame("M15", _frame(100, "15min")))
    inv = _frame(100, "15min")
    inv["high"] = inv["close"] - 5
    assert not PS._sound(H._prep_frame("M15", inv))
    nan_open = _frame(100, "15min")
    nan_open["open"] = np.nan
    assert not PS._sound(H._prep_frame("M15", nan_open))
    mis = _frame(100, "5min")
    assert not PS._sound(H._prep_frame("M15", mis))


def test_paul_setup_types_additive_and_registered():
    """Paul setup types are additive only: all four shapes
    still exist, uniquely named, registered live."""
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    classes = [PS.RbsHaHierPlaybook, PS.LeftShoulderH4M1Playbook,
               PS.FreshLevelH4Playbook,
               PS.LeftShoulderRetestCounterM1Playbook]
    names = [c.name for c in classes]
    assert names == ["rbs_ha_hier", "left_shoulder_h4_m1",
                     "fresh_level_h4",
                     "left_shoulder_retest_counter_m1"]
    assert len(set(names)) == 4
    assert all(n in PLAYBOOK_NAMES for n in names)
    assert [c.paul_shape for c in classes] == [
        "rbs", "left_shoulder", "fresh",
        "left_shoulder_retest"]
    for cls in classes:  # no frames: fail closed, never crash
        assert cls().candidates(_ctx(_M5)) == []
