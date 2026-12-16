"""Playbooks round6 slice B audit: hierarchy / families /
composition degenerate, dead-live, lookahead, fail-open.

Failing-first on base edfd58a: respelled trigger_kind fell
through to the M1-BOS branch (a different measured shape);
setup_close entered at the first M5 close after an arbitrarily
long gap on bias read at setup time; junk setup timestamps
crashed the scan; retest candidates were minted at the
placement bar using a fill that had not happened yet (future
threaded M1 voting); check_live_signal accepted lying
evidence and NaN target_r; HA variant flipped on a truthy
string; Paul fresh levels ignored touches before swing
confirmation and duplicated across H4/D1; owner fib ignored
an opposite BOS after the direction BOS in the same bucket;
simulate fabricated R from an entry price the bar never
traded; owner_shape evidence relabelled its own direction /
confirmation gates; sequence ignored opposite BOS after
structure completed; respelled-kind duplicates voted twice;
conviction counted bias flips repeatedly; TK-cross entered
at the M15 close simultaneous with the H1 cross, not the
next close; candle marginal confirmed on the trigger bar
itself.  Composed rehearsal: forming HTF bar never votes.
"""
import numpy as np
import pandas as pd
import pytest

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


def _flat(n, freq, start="2026-01-01", base=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.full(n, base)
    return pd.DataFrame({"time": idx, "open": c, "high": c + 0.1,
                         "low": c - 0.1, "close": c})


def _ctx(df):
    return EngineContext(
        df=df.set_index(pd.DatetimeIndex(df["time"])),
        states=[], years=0.1, instrument="XAUUSD")


_M5 = _frame(600, "5min", "2026-03-01")
_M5_END = _M5["time"].iloc[-1] + pd.Timedelta(minutes=5)
_SETUP_T = _M5_END - pd.Timedelta(hours=1)


def _hier(setup, *, trigger="m1_bos", bias="ema", shape=None,
          target_r=None, h4=None):
    pb = H.MacdHierM1Playbook()
    pb.trigger_kind = trigger
    pb.bias_kind = bias
    if shape is not None:
        pb.shape = shape
    if target_r is not None:
        pb.target_r = target_r
    pb.set_frames(
        m5_df=_M5, h1_df=_frame(400, "1h", "2026-02-20"),
        h4_df=_frame(300, "4h", "2026-01-15") if h4 is None else h4,
        d1_df=_frame(300, "1D", "2025-06-01"),
        m15_df=_frame(400, "15min", "2026-02-20"),
        m1_df=_frame(3000, "1min", "2026-03-01"))
    pb._setups = lambda fr: setup
    return pb


# ---------------------------------------------------------- hierarchy
@pytest.mark.parametrize("kw", [
    {"trigger": "m5bos"}, {"trigger": "M1_BOS"},
    {"trigger": "ha"}, {"bias": "EMA"}, {"shape": "macd2"},
    {"target_r": float("nan")}, {"target_r": -1.5},
    {"target_r": "1.5"},
])
def test_hierarchy_lying_vocabulary_mints_nothing(kw):
    pb = _hier([(_SETUP_T, 1, 3900.0, 4000.0)], **kw)
    assert pb.candidates(_ctx(_M5)) == []


@pytest.mark.parametrize("t", [
    "2026-03-03", 12345, None,
    pd.Timestamp("2026-03-03"),  # naive vs aware scan clock
    pd.NaT,
])
def test_hierarchy_junk_setup_time_no_crash_no_candidate(t):
    pb = _hier([(t, 1, 3900.0, 4000.0)])
    assert pb.candidates(_ctx(_M5)) == []


def test_hierarchy_setup_price_wrong_side_of_stop_refused():
    # Setup price already beyond its stop: the setup died
    # before the trigger, whatever entry later does.
    pb = _hier([(_SETUP_T, 1, 4010.0, 4000.0)])
    assert pb.candidates(_ctx(_M5)) == []


def test_hierarchy_setup_close_long_gap_refused():
    m5 = pd.concat([_frame(400, "5min", "2026-03-01"),
                    _frame(400, "5min", "2026-03-20",
                           base=4020.0)], ignore_index=True)
    pb = PS.FreshLevelH4Playbook()
    pb.set_frames(
        m5_df=m5, h1_df=_frame(400, "1h", "2026-02-20"),
        h4_df=_frame(900, "4h", "2025-11-01"),
        d1_df=_frame(600, "1D", "2024-06-01"),
        m15_df=_frame(400, "15min", "2026-02-20"),
        m1_df=_frame(3000, "1min", "2026-03-01"))
    setup_t = m5["time"].iloc[399] + pd.Timedelta(minutes=10)
    pb._setups = lambda fr: [(setup_t, 1, 3900.0, 4000.0)]
    assert pb.candidates(_ctx(m5)) == []


def _retest_pb():
    class Probe(H.MacdHierM1Playbook):
        trigger_kind = "m1_bos_retest"
    pb = Probe()
    pb._bias_ok = lambda fr, t, d: True
    closes = [100.0] * 380 + [100.2, 100.4, 100.6, 100.8, 101.0,
                              100.6, 100.4, 100.4, 100.6, 100.9,
                              101.2, 101.8, 102.4, 102.6, 102.2,
                              101.4, 101.02, 101.6, 102.6, 103.6,
                              104.4, 105.4, 105.6]
    m1 = pd.DataFrame({
        "time": pd.date_range("2026-03-02", periods=len(closes),
                              freq="1min", tz="UTC"),
        "open": closes, "high": np.array(closes) + 0.05,
        "low": np.array(closes) - 0.05, "close": closes})
    m5 = _flat(400, "5min", "2026-03-01", base=101.5)
    pb.set_frames(
        m5_df=m5, h1_df=_flat(400, "1h", base=100.0),
        h4_df=_flat(300, "4h", "2026-01-15", base=100.0),
        d1_df=_flat(300, "1D", "2025-06-01", base=100.0),
        m15_df=_flat(500, "15min", base=100.0), m1_df=m1)
    setup_t = m1["time"].iloc[382] + pd.Timedelta(minutes=1)
    pb._setups = lambda fr: [(setup_t, 1, 98.4, 100.6)]
    return pb, m5


def test_hierarchy_retest_entry_index_is_fill_bar():
    pb, m5 = _retest_pb()
    cands = pb.candidates(_ctx(m5))
    assert len(cands) == 1
    # Fill M1 bar ends 2026-03-02 06:37; first M5 close at or
    # after the fill is the 06:35-06:40 bar (index 367), not
    # the placement bar 366 where the fill was still future.
    assert cands[0].entry_index == 367


def test_hierarchy_retest_fill_after_scan_end_not_minted():
    pb, m5 = _retest_pb()
    # Scan ends at the placement bar; threaded M1 extends
    # past it.  The fill is future knowledge: no candidate.
    assert pb.candidates(_ctx(m5.iloc[:367].copy())) == []


def test_hierarchy_check_live_lying_evidence_refused():
    pb = H.MacdHierM1Playbook()
    facts = {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
             "direction": 1,
             pb.name: {"trigger": "bogus", "bias": "bogus",
                       "ltf_trigger": "bogus"}}
    ok, _ = pb.check_live_signal(None, None, facts)
    assert ok is False
    pb.target_r = float("nan")
    facts[pb.name] = {"trigger": pb.shape, "bias": pb.bias_kind,
                      "ltf_trigger": pb.trigger_kind}
    facts["target"] = 9000.0
    ok, _ = pb.check_live_signal(None, None, facts)
    assert ok is False


def test_hierarchy_candle_ha_flag_must_be_bool():
    rng = np.random.default_rng(7)
    c = 4000 + np.cumsum(rng.normal(0, 3, 600))
    o = np.roll(c, 1)
    o[0] = c[0]
    df = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=600,
                              freq="15min", tz="UTC"),
        "open": o, "high": np.maximum(o, c) + 1,
        "low": np.minimum(o, c) - 1, "close": c})
    f = H._prep_frame("M15", df)
    assert H.candle_setups(f, "bearish_harami",
                           ha_candles=True)
    assert H.candle_setups(f, "bearish_harami",
                           ha_candles="false") == []


def test_hierarchy_forming_htf_bar_never_votes():
    # H4 last CLOSED bar before the setup is bearish (close
    # below EMA200); the forming bar closing after the setup
    # is bullish.  Only the closed bar may vote.
    h4 = _frame(300, "4h", "2026-01-15", step=-0.05)
    pb = _hier([(_SETUP_T, 1, 3900.0, 4000.0)], h4=h4)
    assert pb.candidates(_ctx(_M5)) == []


def test_hierarchy_sweep_collector_corrupt_frame():
    bad = _frame(400, "1h")
    bad.loc[200, "close"] = np.nan
    assert H.sweep_reversal_setups(H._prep_frame("H1", bad)) == []


# ---------------------------------------------------------- paul
def test_paul_setup_ok_rejects_nat_end():
    assert PS._setup_ok(pd.NaT, 1, 3990.0, 4000.0) is False
    assert PS._setup_ok("tomorrow", 1, 3990.0, 4000.0) is False


def test_paul_bool_flags_must_be_bool():
    m15 = H._prep_frame("M15", _frame(400, "15min"))
    assert PS.left_shoulder_setups(m15, retest="false") == []
    fr = {"M15": m15}
    assert PS.fresh_level_setups(fr, poc_confluence="false") == []


def test_paul_fresh_touch_before_confirmation_not_fresh():
    h4 = _flat(100, "4h", "2026-01-01")
    h4.loc[50, "high"] = 4100.0
    m15 = _flat(3000, "15min", "2026-01-01")
    # Touch during the swing's confirmation window (Jan 9
    # 12:00, confirmation ends Jan 9 20:00), then again after.
    for i in (816, 912):
        m15.loc[i, ["open", "high", "low", "close"]] = [
            4095.0, 4105.0, 4085.0, 4090.0]
    fr = {"M15": H._prep_frame("M15", m15),
          "H4": H._prep_frame("H4", h4)}
    setups = PS.fresh_level_setups(fr)
    assert not [s for s in setups if s[2] > 4100.0]


# ---------------------------------------------------------- owner method
def test_owner_method_simulate_fabricated_entry_none():
    df = _frame(50, "15min")
    assert OM.simulate(df, OM.Trigger(
        "x", 10, 1, 3000.0, 2990.0, 3015.0)) is None
    # numpy index from searchsorted is a real index, not junk
    out = OM.simulate(df, OM.Trigger(
        "x", np.int64(10), 1, float(df["close"][10]),
        float(df["close"][10] - 5), float(df["close"][10] + 7.5)))
    assert out is not None


def test_owner_method_direction_and_asof_junk():
    assert (OM.direction_series(
        pd.DataFrame({"x": [1, 2]})) == 0).all()
    times = pd.Series(pd.date_range("2025-10-01", periods=2,
                                    freq="15min", tz="UTC"))
    got = OM.asof_dir(_frame(300, "1D", "2025-01-01", step=1.0),
                      np.ones(300, int), "D1", times)
    assert (got == 1).all()  # D1 is a real clock, not dead
    assert not OM.key_level(
        pd.DataFrame({"x": [1]}), times,
        np.array([4000.0, 4000.0])).any()


def test_owner_method_fib_opposite_bos_after_kills(monkeypatch):
    n = 300
    c = np.full(n, 4000.0)
    c[210:231] = np.linspace(3950, 4200, 21)
    c[231:245] = np.linspace(4190, 4120, 14)
    c[245:] = 4120.0
    m15 = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n,
                              freq="15min", tz="UTC"),
        "open": c, "high": c + 1, "low": c - 1, "close": c})
    m15.loc[210, "low"] = 3900.0
    m15.loc[230, "high"] = 4200.0
    m5 = _frame(900, "5min", "2026-01-01")
    k = 243  # retracement bar bucket
    monkeypatch.setattr(
        OM, "bos_events",
        lambda df: [(3 * k + 1, 1), (3 * k + 2, -1)])
    trig, _bos = OM.gen_triggers(m15, m5)
    assert not [t for t in trig if t.kind == "fib"]


# ---------------------------------------------------------- owner shape
def test_owner_check_live_evidence_cannot_relabel_gates():
    facts = {"entry": 4000.0, "stop": 3990.0, "target": 4015.0,
             "direction": 1,
             "owner_shape": {
                 "trigger": "breaker",
                 "direction_mode": "ema200_h1_m15",
                 "confirmation_mode": "M5_or_M15",
                 "direction_alignment": {
                     "H1": {"direction": True},
                     "M15": {"direction": 1}},
                 "confirmation": {"pattern": "pin",
                                  "tf": "H4"},
                 "structure_shift": {"direction": 1,
                                     "bars_ago_m15": 99,
                                     "m5_index": -3}}}
    ok, _ = OS.OwnerShapePlaybook().check_live_signal(
        None, None, facts)
    assert ok is False


def test_owner_lying_modes_and_tf_vocabulary():
    pb = OS.OwnerShapePlaybook()
    pb.direction_mode = "ema200"  # respelled: not a mode
    pb.set_frames(_frame(400, "5min"), _frame(400, "1h"),
                  _frame(400, "4h"))
    assert pb.candidates(_ctx(_frame(400, "15min"))) == []
    assert OS._frame_ok(_frame(100, "15min"), "m15") is False
    df = pd.DataFrame({
        "high": [10, 10, 12, 10, 10, 10, 10, 10],
        "low": [9, 9, 11, 9, 9, 9, 9, 9],
        "close": [9.5, 9.5, 11.5, 9.5, 9.5, np.inf, 9.5, 9.5]})
    assert OS._bos_events_fast(df) == OM.bos_events(df) == []


# ---------------------------------------------------------- sequence
def _seq_fixture(bos):
    m15 = _frame(400, "15min", "2026-01-01", step=0.1)
    base = float(m15["close"][104])
    m15.loc[105, ["open", "high", "low", "close"]] = [
        base + 1, base + 1.1, base - 1.1, base - 1]
    m15.loc[106, ["open", "high", "low", "close"]] = [
        base - 1.5, base + 2.1, base - 1.6, base + 2]
    ctx = Context(bias=np.ones(400, int),
                  keylevel=np.ones(400, bool), struct={},
                  bos_by_bar=bos,
                  dealing_mid=np.full(400, 4000.0),
                  bias_htf=np.ones(400, int))
    trig = OM.Trigger("x", 100, 1, float(m15["close"][100]),
                      float(m15["close"][100] - 5),
                      float(m15["close"][100] + 7.5))
    return m15, ctx, trig


def test_sequence_opposite_bos_after_structure_kills():
    m15, ctx, trig = _seq_fixture({104: [1], 105: [-1]})
    out, funnel = SC.sequence_triggers(m15, ctx, [trig])
    assert out == []
    assert funnel["expired_opposite_bos"] == 1


def test_sequence_respelled_kind_duplicate_one_vote():
    m15, ctx, trig = _seq_fixture({105: [1]})
    twin = OM.Trigger("x2", trig.index, trig.direction,
                      trig.entry, trig.stop, trig.target)
    out, funnel = SC.sequence_triggers(m15, ctx, [trig, twin])
    assert len(out) == 1 and funnel["entered"] == 1


def test_sequence_context_alone_unknown_window():
    m15, ctx, _trig = _seq_fixture({})
    assert SC.context_alone_sequenced(m15, ctx,
                                      window="bogus") == []


def test_sequence_conviction_bias_flip_counted_once():
    m15, ctx, trig = _seq_fixture({})
    bias = np.ones(400, int)
    bias[101:400:2] = -1
    bias[102:400:2] = 0
    ctx.bias_htf = bias
    _out, _funnel, journal = SC.conviction_sequence_triggers(
        m15, ctx, [trig])
    flips = [e for e in journal[0]["evidence"]
             if e[1] == "bias_flip_against"]
    assert len(flips) == 1


def test_sequence_sweep_reclaim_junk_frame():
    assert SC.sweep_reclaim_triggers(
        pd.DataFrame({"x": [1]}), _frame(100, "1h")) == []


# ---------------------------------------------------------- breadth
def test_breadth_ichimoku_displacement_vocabulary():
    with pytest.raises(ValueError, match="displacement"):
        SB.ichimoku(_frame(100, "1h"), disp=0)
    with pytest.raises(ValueError, match="displacement"):
        SB.ichimoku(_frame(100, "1h"), disp=100)


def test_breadth_tk_cross_enters_next_m15_close():
    h1c = np.concatenate([np.full(100, 4000.0),
                          np.linspace(4000, 4200, 50),
                          np.full(50, 4200.0)])
    h1 = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=200,
                              freq="1h", tz="UTC"),
        "open": h1c, "high": h1c + 1, "low": h1c - 1,
        "close": h1c})
    m15c = np.repeat(h1c, 4)
    m15 = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=800,
                              freq="15min", tz="UTC"),
        "open": m15c, "high": m15c + 1, "low": m15c - 1,
        "close": m15c})
    out = SB.ichimoku_trades(m15, h1, _frame(300, "4h",
                                             "2025-12-01"))
    tk = out["tk_cross_nobias"]
    assert tk
    # Entry bar ends strictly after the H1 cross bar ends:
    # M15 index % 4 == 0 starts a new hour.
    assert all(i % 4 == 0 for i, _d, _s, _t in tk)


def test_breadth_candle_marginal_not_trigger_bar():
    m15 = _frame(200, "15min", step=0.0)
    base = float(m15["close"][99])
    m15.loc[100, ["open", "high", "low", "close"]] = [
        base - 1.5, base + 2.1, base - 1.6, base + 2]
    m15.loc[99, ["open", "high", "low", "close"]] = [
        base + 1, base + 1.1, base - 1.1, base - 1]
    trig = OM.Trigger("x", 100, 1, float(m15["close"][100]),
                      float(m15["close"][100] - 5),
                      float(m15["close"][100] + 7.5))
    _by, any_conf, _same, _all = SB.candle_marginal(m15, [trig])
    assert any_conf == []


def test_registry_stays_139_and_paul_additive():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in ("rbs_ha_hier", "left_shoulder_h4_m1",
                 "fresh_level_h4",
                 "left_shoulder_retest_counter_m1"):
        assert name in PLAYBOOK_NAMES
