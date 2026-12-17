"""intel4 slice B: regime/forecast input fail-open defects.

Confirmed by gs-intel4-verify/probe_b.py at 134b961: junk vocab
routed tradeable, forged regime-state counters restored, junk
models scored "forecast scored", fabricated fresh regimes,
np.bool_ coerced everywhere, unknown ATR loosest, NaN SL locked,
range seam minted impossible signals, feature bias/pools
fabricated. Corrupt is absent / sit-out, never fabricated.
"""
import json
import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest


def _uptrend(n_legs=16, start="2026-01-01"):
    seq, price, idx = [], 4000.0, 0
    for k in range(n_legs):
        if k % 2 == 0:
            seq.append((idx, price + 10.0))
        else:
            seq.append((idx, price))
            price += 10.0
        idx += 6
    pts = sorted(seq)
    n = pts[-1][0] + 1
    close = np.zeros(n)
    for j in range(len(pts) - 1):
        (i0, p0), (i1, p1) = pts[j], pts[j + 1]
        for k in range(i1 - i0):
            close[i0 + k] = p0 + (p1 - p0) * k / (i1 - i0)
    close[pts[-1][0]] = pts[-1][1]
    return pd.DataFrame(
        {"open": np.concatenate([[close[0]], close[:-1]]),
         "high": close + 0.3, "low": close - 0.3, "close": close},
        index=pd.date_range(start, periods=n, freq="h", tz="UTC"))


# --- 1 regime_state payload validation -------------------------------

def _state_file(tmp_path, **over):
    from goldenswing.live.regime_state import checksum_of
    p = {"version": 1, "regime": "breakout_trend",
         "regime_since_ts": "2026-01-01T00:00:00Z",
         "regime_since_bar": "2026-01-01T00:00:00Z",
         "lock_remaining_h1": 2, "breakout_confirm_count": 1,
         "breakout_direction": 1, "breakout_edge": "high",
         "breakout_first_close_time": "2026-01-01T00:00:00Z",
         "sweep_pending": [{"edge": "low", "wick_price": 3900.0,
                            "wick_ts": "2026-01-01T00:00:00Z",
                            "wick_age_m15": 3,
                            "reclaim_bars_confirmed": 1,
                            "confirmed": True}],
         "cooldown_remaining_h1": {"high": 1, "low": 0},
         "last_range_high": 4200.0, "last_range_low": 4100.0,
         "last_range_mid": 4150.0, "last_range_atr": 10.0,
         "last_processed_bar_close": "2026-01-01T05:00:00Z",
         "last_processed_m15_close": "2026-01-01T05:00:00Z",
         "saved_at": "2026-01-01T05:00:00Z"}
    p.update(over)
    p["checksum"] = checksum_of(
        {k: v for k, v in p.items() if k != "checksum"})
    f = tmp_path / "s.json"
    f.write_text(json.dumps(p))
    return f


def test_regime_state_honest_payload_ok(tmp_path):
    from goldenswing.live.regime_state import load_regime_state
    st, status, _ = load_regime_state(_state_file(tmp_path))
    assert status == "ok" and st.lock_remaining_h1 == 2


@pytest.mark.parametrize("over", [
    {"lock_remaining_h1": 10 ** 18},
    {"breakout_confirm_count": 10 ** 18},
    {"breakout_direction": True},
    {"breakout_direction": 5},
    {"regime": "banana"},
    {"breakout_edge": "mars"},
    {"cooldown_remaining_h1": {"high": 10 ** 18}},
    {"cooldown_remaining_h1": {"mars": 1}},
    {"last_processed_bar_close": "2999-01-01T00:00:00Z"},
    {"last_processed_bar_close": "1970-01-01T00:00:00Z"},
    {"last_range_high": "banana"},
    {"last_range_high": 4000.0},          # high < low geometry
    {"last_range_mid": 9999.0},           # mid outside range
    {"sweep_pending": [{"edge": "low", "wick_price": 3900,
                        "confirmed": True,
                        "reclaim_bars_confirmed": 10 ** 18}]},
    {"sweep_pending": [{"edge": "mars", "wick_price": 3900,
                        "confirmed": True}]},
    {"sweep_pending": [{"edge": "low", "wick_price": "3900",
                        "confirmed": True}]},
    {"lock_remaining_h1": "2"},
    {"lock_remaining_h1": 2.5},
    {"version": True},
    {"unknown_key": 1},
])
def test_regime_state_forged_payload_corrupt(tmp_path, over):
    from goldenswing.live.regime_state import load_regime_state
    st, status, _ = load_regime_state(_state_file(tmp_path, **over))
    assert status == "corrupt" and st is None


def test_apply_regime_state_caps_direct_junk():
    from goldenswing.live.range import BoundaryTracker, RangeDef
    tr = BoundaryTracker(
        RangeDef(4200, 4100, 4150, 100, 5, 2, 2, False, 0, 0))
    tr.apply_regime_state(SimpleNamespace(
        lock_remaining_h1=10 ** 18, breakout_direction=True,
        breakout_edge="high", regime="breakout_trend",
        breakout_confirm_count=10 ** 18,
        cooldown_remaining_h1={"high": 10 ** 18},
        sweep_pending=[{"edge": "low", "wick_price": 3900,
                        "confirmed": True,
                        "reclaim_bars_confirmed": 10 ** 18,
                        "wick_age_m15": 10 ** 18}],
        last_processed_bar_close="2999-01-01T00:00:00Z",
        last_processed_m15_close=None,
        breakout_first_close_time=None, regime_since_ts=None))
    assert tr.lock_remaining == 0
    assert tr.cooldown_remaining["high"] == 0
    assert tr.edge["high"]["beyond_closes"] == 0
    assert tr.edge["low"]["reclaim_bars"] == 0
    assert tr.last_h1_ts is None


# --- 2 classify_regime / route_for_regime ----------------------------

def test_route_unknown_vocab_sits_out():
    from goldenswing.live.regime import route_for_regime
    for args in [("sideways", "clean_trend", "banana", "junk", "mars"),
                 ("banana", "range", "banana", "junk", "mars"),
                 ("up", "clean_trend", "unclear", "transition", "ny"),
                 ("flat", "range", "unclear", "transition", "ny"),
                 ("flat", "breakout", "normal", "transition", "ny"),
                 ("up", "range", "normal", "transition", "ny"),
                 ("up", "clean_trend", "normal", "unclear", "ny"),
                 (None, "clean_trend", "normal", "transition", "ny")]:
        route, tradeable, _ = route_for_regime(*args)
        assert route == "SIT_OUT" and tradeable is False, args
    # Honest combos still route.
    assert route_for_regime(
        "up", "clean_trend", "normal", "transition", "ny")[1] is True
    assert route_for_regime(
        "flat", "range", "normal", "transition", "ny")[1] is True


def test_classify_index_dtype_geometry():
    from goldenswing.live.regime import classify_regime
    up = _uptrend()
    assert classify_regime(up).tradeable is True
    bad = [
        up.iloc[::-1],
        up.set_axis([up.index[0]] * len(up)),
        up.reset_index(drop=True),
        up.set_axis(pd.date_range("2200-01-01", periods=len(up),
                                  freq="h", tz="UTC")),
        up.assign(open=True),
        up.assign(open=up["high"] + 500),
        up.assign(close=up["high"] + 500),
        pd.concat([up, up[["close"]]], axis=1),
        up.assign(open=up["open"].astype(str)),
    ]
    for frame in bad:
        reg = classify_regime(frame)
        assert reg.tradeable is False and reg.route == "SIT_OUT", reg
        assert reg.confidence == 0.0


# --- 3 fresh_pipeline -------------------------------------------------

def _fresh(regimes="default", atr=None, spread=None):
    from goldenswing.forecast.fresh_pipeline import evaluate_fresh
    n = 1600
    idx = pd.date_range("2026-11-01", periods=n, freq="h", tz="UTC")
    X = pd.DataFrame({"a": np.random.default_rng(1).normal(size=n)},
                     index=idx)
    y = np.random.default_rng(2).integers(0, 2, n).astype(float)
    kw = {} if isinstance(regimes, str) else {"regimes": regimes}
    # Real label/prob shape (battery43): up/down labels are
    # mutually exclusive and probs state a direction. The old
    # fixture passed y as BOTH labels (half the rows corrupt,
    # fresh-known first block spanning 14.33d — the sparse-tape
    # rule rightly graded nothing) and tied .7/.7 probs (a tie
    # fires nothing, so friction had nothing to refuse).
    return evaluate_fresh(
        X, y, 1.0 - y, atr if atr is not None else np.full(n, 5.0),
        spread if spread is not None else np.full(n, 0.1),
        fit_predict=lambda Xv, yu, yd, t, r: (
            np.full(len(r), .7), np.full(len(r), .2),
            np.full(len(r), .7)),
        **kw)


def test_fresh_default_and_junk_regimes_not_fabricated():
    for out in (_fresh(), _fresh(pd.DataFrame(
            {"trend": ["banana"] * 1600, "vol": [99] * 1600},
            index=pd.date_range("2026-11-01", periods=1600,
                                freq="h", tz="UTC")))):
        v = out["variants"]
        assert v["expanding_all"]["n_scored"] > 0
        for name in ("trend_matched", "vol_matched",
                     "trend_vol_matched"):
            assert v[name]["n_scored"] == 0, name
            assert v[name]["abstained"] > 0, name


def test_fresh_bool_friction_refused():
    out = _fresh(atr=np.array([True] * 1600),
                 spread=np.array([False] * 1600))
    gate = out["variants"]["expanding_all"]["verdict"]["gates"]
    assert gate["friction"]["measured"]["n_refused"] > 0


def test_regime_labels_unknown_is_not_calm_or_up():
    from goldenswing.forecast.fresh_pipeline import regime_labels
    idx = pd.date_range("2026-01-01", periods=600, freq="h", tz="UTC")
    out = regime_labels(pd.Series(["4000"] * 600, index=idx),
                        pd.Series([True] * 600, index=idx))
    assert out.iloc[-1]["trend"] == 0 and out.iloc[-1]["vol"] == -1
    out = regime_labels(
        pd.Series(4000 + np.arange(600) * .1, index=idx),
        pd.Series(np.nan, index=idx))
    assert out.iloc[-1]["vol"] == -1  # unknown, never calm (0)


# --- 4 mtf ------------------------------------------------------------

def _mtf_frames(n=900):
    idx = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    base = 4000 + np.cumsum(np.random.default_rng(2).normal(0, 2, n))
    return {"H1": pd.DataFrame(
        {"open": base, "high": base + 3, "low": base - 3,
         "close": base + 1}, index=idx)}


def test_mtf_junk_models_not_scored_success():
    from goldenswing.forecast.mtf import score_last_row

    class Junk:
        classes_ = (0, 1)

        def predict_proba(self, X):
            return np.array([[True, True]])

    ranks, note = score_last_row(_mtf_frames(), {
        "features": ["h1_ret1"],
        "horizons": {999999: {"models": {"up": {"m": Junk()},
                                         "dn": {"m": Junk()}}}},
        "ref_quantiles": {999999: {"up": [0, .5, 1],
                                   "dn": [0, .5, 1]}}})
    assert ranks is None and note != "forecast scored"
    # Registered horizon, junk (bool) proba: still not success.
    ranks, note = score_last_row(_mtf_frames(), {
        "features": ["h1_ret1"],
        "horizons": {24: {"models": {"up": {"m": Junk()},
                                     "dn": {"m": Junk()}}}},
        "ref_quantiles": {24: {"up": [0, .5, 1], "dn": [0, .5, 1]}}})
    assert ranks is None


def test_mtf_cache_dtype_swap_refused():
    from goldenswing.forecast.mtf import last_mtf_row
    assert last_mtf_row(_mtf_frames()).shape[0] == 1
    f2 = _mtf_frames()
    for c in f2["H1"].columns:
        f2["H1"][c] = f2["H1"][c].astype(str)
    with pytest.raises(ValueError):
        last_mtf_row(f2)


def test_mtf_calibrated_junk_model_absent_not_crash():
    from goldenswing.forecast.mtf import calibrated_probs
    out = calibrated_probs({"models": {"up": {"m": object()}}},
                           "up", np.zeros((2, 3)))
    assert len(out) == 2 and np.isnan(out).all()


def test_mtf_stale_m5_does_not_fill_days():
    from goldenswing.forecast.mtf import build_mtf_frame
    f = _mtf_frames()
    idx = pd.date_range("2025-01-01", periods=2000, freq="5min",
                        tz="UTC")
    base = 4000 + np.cumsum(np.random.default_rng(3).normal(0, .5, 2000))
    f["M5"] = pd.DataFrame(
        {"open": base, "high": base + 1, "low": base - 1,
         "close": base + .3}, index=idx)
    X = build_mtf_frame(f)
    assert X.index.max() <= f["M5"].index.max() \
        + pd.Timedelta(hours=3)


# --- 5 _guard ----------------------------------------------------------

def test_guard_npbool_and_coercion():
    from goldenswing.forecast._guard import (
        count,
        fin,
        label01,
        prob_array,
        sound_bar_mask,
        stamps_sane,
        unit,
    )
    assert fin(np.True_) is None and unit(np.True_) is None
    assert label01(np.True_) is None and count(np.True_) is None
    assert not sound_bar_mask([True], [True], [True], [True]).any()
    assert not sound_bar_mask(
        ["4000"], ["4010"], ["3990"], ["4005"]).any()
    assert sound_bar_mask([4000.], [4010.], [3990.], [4005.]).all()
    assert np.isnan(prob_array(np.array([True, False]))).all()
    assert stamps_sane("1970-01-01", "1970-01-02") is not None


# --- 6 atr_regime ------------------------------------------------------

def test_atr_unknown_not_loosest_nan_sl():
    from goldenswing.live.atr_regime import (
        apply_in_trade_atr,
        atr_regime,
        baseline_atr,
        scaled_thresholds,
    )
    assert scaled_thresholds("banana") == scaled_thresholds("HIGH")
    assert scaled_thresholds(None) == scaled_thresholds("EXTREME")
    out = apply_in_trade_atr({"time_stop_h1": 8}, ratio=1.8,
                             current_r=1.0, elapsed_h1=2,
                             entry_sl=float("nan"))
    assert not (isinstance(out.get("sl"), float)
                and math.isnan(out["sl"]))
    # Bool/string is no ATR read: absent (None) + HIGH, never
    # a fabricated 0.0 measurement (intel5b).
    assert atr_regime(np.True_, 10)["current"] is None
    assert atr_regime(np.True_, 10)["regime"] == "HIGH"
    assert atr_regime("5", 10)["current"] is None
    idx = pd.date_range("2026-01-01", periods=120, freq="4h", tz="UTC")
    base = 4000 + np.arange(120.)
    d = pd.DataFrame({"open": base, "high": base + 3, "low": base - 3,
                      "close": base + 1}, index=idx)
    assert baseline_atr(d) > 0
    s = d.copy()
    for c in ("high", "low", "close"):
        s[c] = s[c].astype(str)
    assert baseline_atr(s) == 0.0
    assert baseline_atr(pd.concat([d, d[["high"]]], axis=1)) == 0.0


# --- 7 range_regime seam ----------------------------------------------

def test_range_compression_junk_not_base_score():
    import goldenswing.playbooks.range_regime as rr
    assert rr.compression_score(
        width_atr=float("nan"), displacement_atr=float("nan"),
        confirm_body_atr=float("nan")) == 0.0
    assert rr.compression_score(
        width_atr="6", displacement_atr=True,
        confirm_body_atr="1") == 0.0
    assert rr.compression_score(
        width_atr=6, displacement_atr=1, confirm_body_atr=1) > 60


def test_range_to_signal_geometry_and_types():
    import goldenswing.playbooks.range_regime as rr

    kw = {"index": 0, "timestamp": None, "direction": 1,
          "score": 70, "kind": "x", "factors": [],
          "entry_ref": 4000, "invalidation": 3990,
          "targets": [4050], "atr": 5, "context": {}}
    assert rr._to_signal(**kw) is not None
    for over in ({"score": 999}, {"invalidation": 4100},
                 {"targets": [3900]}, {"direction": np.True_},
                 {"score": "70"}, {"entry_ref": "4000"},
                 {"atr": True}, {"index": True},
                 {"direction": -1}):
        assert rr._to_signal(**{**kw, **over}) is None, over


def test_range_arrays_and_simulate_types():
    import goldenswing.playbooks.range_regime as rr
    idx = pd.date_range("2026-01-01", periods=1, freq="h", tz="UTC")
    _o, _h, _lo, c = rr._arrays(pd.DataFrame(
        {"open": ["4000"], "high": ["4010"], "low": ["3990"],
         "close": ["4050"]}, index=idx))
    assert np.isnan(c).all()
    _o, _h, _lo, c = rr._arrays(pd.DataFrame(
        {"open": [4000.], "high": [4010.], "low": [3990.],
         "close": [4050.]}, index=idx))
    assert np.isnan(c).all()  # close above high: impossible bar
    df = pd.DataFrame(
        {"open": [4000.] * 10, "high": [4010.] * 10,
         "low": [3990.] * 10, "close": [4005.] * 10},
        index=pd.date_range("2026-01-01", periods=10, freq="h",
                            tz="UTC"))
    sig = SimpleNamespace(index=0, direction=1, invalidation=3990,
                          atr="5", targets=[4050])
    assert rr.simulate_range_exit(df, sig, tp2_price=4060) is None


# --- 8 features --------------------------------------------------------

def test_features_bias_clip_pool_side_bool_dir():
    from goldenswing.forecast.features import build_feature_frame, detector_opinions
    from goldenswing.reader.state import MarketState
    s = MarketState(
        index=0, timestamp=pd.Timestamp("2026-01-01", tz="UTC"),
        close=4000, atr=5, trend="up", bias=10 ** 9,
        daily_bias=-10 ** 9,
        pools_above=[SimpleNamespace(price=3000)],
        pools_below=[SimpleNamespace(price=5000)])
    op = pd.DataFrame({"det_score": [50], "det_dir": [1],
                       "det_sweep": [0]}, index=[0])
    # Opinions align by index, never positionally: a stamp
    # outside the states is refused, not silently read.
    with pytest.raises(ValueError):
        build_feature_frame(
            [s], opinions=op.set_axis([999]))
    X = build_feature_frame([s], opinions=op)
    assert X.iloc[0]["bias"] == 0.0
    assert X.iloc[0]["daily_bias"] == 0.0
    assert X.iloc[0]["pool_above_atr"] == 6.0   # absent cap
    assert X.iloc[0]["pool_below_atr"] == 6.0

    class FakeDet:
        def evaluate(self, s):
            return SimpleNamespace(score=80, direction=True,
                                   kind="sweep_reversal")

    out = detector_opinions([object()], detector=FakeDet())
    assert out.iloc[0]["det_dir"] == 0
    assert out.iloc[0]["det_sweep"] == 0.0
