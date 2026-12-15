"""Reversion lane audit: degenerate inputs must read absent,
never fabricate a signal, poison state, or crash the scan.
Lookahead: a non-datetime clock must not fall back to the
last formation bar."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.live.mean_reversion import PreparedReversion, reversion_episode_at
from goldenswing.live.range import (
    BoundaryTracker,
    RangeDef,
    RangeDetector,
    detect_range,
    range_setup,
    resolve_range_touch,
)
from goldenswing.live.trend_momentum import (
    first_bar_after,
    last_formation_bar,
    last_visible_bar,
)
from goldenswing.playbooks.mean_reversion import (
    MeanReversionExtensionFadePlaybook as Fade,
)
from goldenswing.playbooks.range_regime import (
    RangeCompressionBreakoutPlaybook,
    RangeMeanReversionPlaybook,
    RangeSweepReclaimPlaybook,
    _wick_ratio,
    attainable_r_to_target,
    compression_score,
    simulate_range_exit,
)

NAN = float("nan")
INF = float("inf")
RD = RangeDef(high=102.0, low=98.0, mid=100.0, width=4.0, atr=1.0,
              touches_high=2, touches_low=2, compressed=True,
              high_index=1, low_index=2)


def _frame(n=60, freq="h"):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.0, "volume": 1.0}, index=idx)


# --- clock lookahead -------------------------------------------------

def test_non_datetime_clock_is_absent_not_last_bar():
    f = _frame(40)
    f.index = range(len(f))
    t = _frame(40, "15min")
    assert last_formation_bar(
        t, 5, f, formation_tf="H1", trigger_tf="M15") == -1
    assert first_bar_after(
        f, 5, t, formation_tf="H1", trigger_tf="M15") == len(t)
    assert last_visible_bar(
        f, 5, t, formation_tf="H1", trigger_tf="M15") == -1


# --- live mean-reversion episode core --------------------------------

def test_prepared_reversion_degenerate_frame_absent():
    assert PreparedReversion(None).n == 0
    assert PreparedReversion([1, 2]).n == 0
    prep = PreparedReversion(_frame())
    assert prep.prior_value_at(30.5) is None
    assert prep.prior_value_at(True) is None
    assert reversion_episode_at(prep, NAN) is None
    assert reversion_episode_at(prep, True) is None
    assert reversion_episode_at(None, 3) is None


# --- playbook mean-reversion evidence shapes --------------------------

def test_divergence_classify_exact_shapes():
    pb = Fade()
    base = {"active": True, "direction": -1, "family": "rsi"}
    assert pb._classify_divergence(base, -1)["verdict"] == "for"
    for bad in ({"active": "false", "direction": 1},
                {"active": 1, "direction": 1}):
        assert pb._classify_divergence(
            bad, -1)["verdict"] == "none"
    for bad_dir in (1.9, True, "1", NAN, 0, 2):
        out = pb._classify_divergence(
            {"active": True, "direction": bad_dir}, -1)
        assert out["verdict"] == "absent"
    assert pb._classify_divergence(base, 0)["verdict"] == "absent"


def test_situation_shape_junk_never_crashes():
    pb = Fade()
    pb._situation = {"per_tf": "x"}
    assert pb._divergence_evidence() is None
    pb._situation = {"per_tf": {"H1": "x"}}
    assert pb._divergence_evidence() is None
    assert pb._pair_kinds({"relationships": "x"}) == {}
    assert pb._pair_kinds({"relationships": ["junk"]}) == {}
    for bias in ("x", NAN, INF, 1.5, True):
        pb._situation = {"per_tf": {"H4": {
            "structure": {"phase": "clean_trend",
                          "bias": bias}}}}
        out = pb._htf_regime(-1, m=10, df=_frame())
        assert out["agrees_with_extension"] is not True


def test_targets_and_anchor_finite_only():
    pb = Fade()
    ep = {"direction": 1,
          "ref": {"poc": 100.0, "vah": 102.0, "val": 98.0}}
    assert pb._targets(ep, 103.0) == [100.0, 98.0]
    for entry in (INF, -INF, NAN, -5.0, 0.0):
        assert pb._targets(ep, entry) == []
    assert pb._targets(None, 103.0) == []
    bad = {"status": "ok", "poc": 100.0, "vah": NAN,
           "val": 98.0, "session_date": "2026-01-05"}
    assert pb._value_anchor(bad) is None


def test_import_state_and_live_signal_total():
    pb = Fade()
    for state in ({"processed": NAN}, {"processed": "x"},
                  "junk", None, {"processed": True}):
        pb.import_state(state)
        assert pb._processed == -1
    pb.import_state({"processed": 7})
    assert pb._processed == 7
    assert pb.live_signal([], 1.5, df=_frame()) == []
    assert pb.live_signal([], True, df=_frame()) == []
    assert pb.candidates(None) == []


# --- range helpers ----------------------------------------------------

def test_range_helpers_degenerate():
    assert attainable_r_to_target(
        entry_fill=NAN, stop=99.0, target=102.0,
        direction=1) == 0.0
    assert attainable_r_to_target(
        entry_fill=100.0, stop=99.0, target=INF,
        direction=1) == 0.0
    assert attainable_r_to_target(
        entry_fill=100.0, stop=99.0, target=102.0,
        direction=0) == 0.0
    assert _wick_ratio(100.0, INF, 99.0, 100.0, -1) == 0.0
    assert _wick_ratio(100.0, 102.0, 99.0, 100.0, 0) == 0.0
    assert compression_score(
        width_atr=INF, displacement_atr=INF,
        confirm_body_atr=INF) == 60.0
    # NaN inputs are unmeasured: 0, not the base 60.0 that
    # equals the runner's min_score floor (intel4b).
    assert compression_score(
        width_atr=NAN, displacement_atr=NAN,
        confirm_body_atr=NAN) == 0.0


def test_range_def_from_dict_degenerate_raises():
    good = RD.to_dict()
    assert RangeDef.from_dict(good) == RD
    for key, val in (("high", NAN), ("low", INF),
                     ("atr", 0.0), ("compressed", "false"),
                     ("touches_high", -1), ("mid", 200.0)):
        bad = dict(good, **{key: val})
        with pytest.raises(ValueError):
            RangeDef.from_dict(bad)
    with pytest.raises(ValueError):
        RangeDef.from_dict("junk")
    degenerate = RangeDef(
        high=102.0, low=98.0, mid=100.0, width=4.0, atr=0.0,
        touches_high=2, touches_low=2, compressed=False,
        high_index=1, low_index=2)
    assert "nanx ATR" in degenerate.describe()
    assert resolve_range_touch(RD, NAN) is None
    assert range_setup(RD, bias_h4=NAN)["bias_h4"] == 0


def test_range_detectors_corrupt_bar_absent():
    h1 = _frame()
    bad = h1.copy()
    bad.iloc[30, bad.columns.get_loc("close")] = INF
    det = RangeDetector()
    det.update(None, bad)
    assert np.isfinite(det._atr)
    det2 = RangeDetector(swing_n=-1, min_touches=0,
                         min_width_atr=NAN)
    assert det2.swing_n == 3 and det2.min_touches >= 1
    det2.update(h1.drop(columns=["high"]), None)
    assert detect_range(None, h1.drop(columns=["high"]),
                        h1) is None
    assert detect_range(None, h1, h1, swing_n=0,
                        min_touches=-1,
                        min_width_atr=NAN) is None


def test_boundary_corrupt_bars_fabricate_nothing():
    m15 = pd.DataFrame(
        {"open": [100.0, 100.0], "high": [101.0, INF],
         "low": [99.0, 99.0], "close": [100.0, 101.0]},
        index=pd.date_range("2026-01-05", periods=2,
                            freq="15min", tz="UTC"))
    assert BoundaryTracker(RD).update(None, m15) == []
    h1 = pd.DataFrame(
        {"open": [100.0, 100.0], "high": [101.0, 101.0],
         "low": [99.0, 99.0], "close": [INF, INF]},
        index=pd.date_range("2026-01-05", periods=2,
                            freq="h", tz="UTC"))
    assert BoundaryTracker(RD).update(h1, None) == []


def test_boundary_apply_regime_state_total():
    class State:
        lock_remaining_h1 = NAN
        breakout_direction = 5
        breakout_edge = "high"
        regime = "junk"
        breakout_confirm_count = NAN
        cooldown_remaining_h1 = {"high": -3}  # noqa: RUF012
        sweep_pending = ["junk",  # noqa: RUF012
                         {"edge": "high", "wick_price": INF}]
        last_processed_bar_close = None
        last_processed_m15_close = None
        breakout_first_close_time = None
        regime_since_ts = None

    bt = BoundaryTracker(RD)
    bt.apply_regime_state(State())
    assert bt.lock_remaining == 0
    assert bt.breakout_direction == 0
    assert bt.regime == "range"
    assert bt.cooldown_remaining["high"] == 0
    assert bt.sweep_confirmed == set()


# --- range playbooks --------------------------------------------------

def test_range_detect_corrupt_arrays_no_signal():
    o = np.array([100.0] * 12)
    h = np.array([101.0] * 12)
    low = np.array([99.0] * 12)
    c = np.array([100.0] * 12)
    h2 = h.copy(); h2[3] = INF
    c2 = c.copy(); c2[3] = 101.0; c2[4] = 100.5
    assert RangeSweepReclaimPlaybook()._detect_at(
        o, h2, low, c2, 4, RD, None) is None
    c3 = c.copy(); c3[4] = -50.0
    h3 = h.copy(); h3[3] = 103.0; c3[3] = 101.0
    assert RangeSweepReclaimPlaybook()._detect_at(
        o, h3, low, c3, 4, RD, None) is None
    low4 = low.copy(); low4[4] = -INF
    o4 = o.copy(); o4[4] = 101.9
    h4 = h.copy(); h4[4] = 102.0
    c4 = c.copy(); c4[4] = 101.9
    assert RangeMeanReversionPlaybook()._detect_at(
        o4, h4, low4, c4, 4, RD, None) is None
    c5 = c.copy(); c5[11] = INF
    assert RangeCompressionBreakoutPlaybook()._detect_at(
        o, h, low, c5, 11, RD, None) is None


def test_simulate_range_exit_degenerate():
    df = _frame(90)
    sig = type("S", (), {"index": 0, "direction": 0,
                         "invalidation": 99.0, "atr": 1.0,
                         "targets": [102.0]})()
    assert simulate_range_exit(df, sig, tp2_price=103.0) is None
    sig.direction = 1
    sig.invalidation = INF
    assert simulate_range_exit(df, sig, tp2_price=103.0) is None
    sig.invalidation = 99.0
    assert simulate_range_exit(
        df, sig, tp2_price=103.0, frac1=NAN) is None
    bad = df.copy()
    bad.iloc[1, bad.columns.get_loc("open")] = INF
    assert simulate_range_exit(
        bad, sig, tp2_price=103.0) is None
