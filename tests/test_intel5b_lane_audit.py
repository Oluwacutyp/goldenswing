"""Intel5b lane audit: regime/forecast degenerate fail-closed."""
import copy
import json
import math

import numpy as np
import pandas as pd
import pytest

# ------------------------------------------------------------ atr regime
from goldenswing.live.atr_regime import (
    apply_in_trade_atr,
    atr_regime,
    baseline_atr,
    remaining_time_stop,
    scaled_thresholds,
    scaled_time_stop,
    wilder_atr_series,
)


@pytest.mark.parametrize("a,b", [(float("nan"), 10), (float("inf"), 10),
                                 (10, float("nan")), ("25", 10),
                                 (True, 10), (-5, 10), (0, 0),
                                 (10, 0), (0, 10), (None, 10)])
def test_atr_corrupt_is_high_not_normal(a, b):
    r = atr_regime(a, b)
    assert r["regime"] == "HIGH"
    assert r["ratio"] is None
    th = scaled_thresholds(r["regime"])
    assert th["disp_min_atr"] == 1.75 and th["fast_path"] is True


def test_atr_honest_unchanged():
    assert atr_regime(10, 10)["regime"] == "NORMAL"
    assert atr_regime(16, 10)["regime"] == "HIGH"
    assert atr_regime(10, 10)["ratio"] == 1.0


@pytest.mark.parametrize("ratio", [float("nan"), float("inf"), "2",
                                   -2, True, None, 0])
def test_scaled_time_stop_corrupt_ratio_shortest(ratio):
    assert scaled_time_stop(8, ratio) == 3
    assert scaled_time_stop(2, ratio) == 2


def test_scaled_time_stop_honest_and_junk_baseline():
    assert scaled_time_stop(8, 1.67) == 5
    assert scaled_time_stop(8, 1.0) == 8
    assert scaled_time_stop("8", 2) == 0
    assert scaled_time_stop(8.5, 2) == 0


def test_remaining_time_stop_corrupt():
    assert remaining_time_stop(float("nan"), 8) == 0
    assert remaining_time_stop(2, float("nan")) == 0
    assert remaining_time_stop(2, 8) == 6


@pytest.mark.parametrize("ratio", [float("inf"), float("nan"), "3",
                                   None, True])
def test_in_trade_corrupt_ratio_tightens(ratio):
    out = apply_in_trade_atr({"time_stop_h1": 8}, ratio=ratio,
                             current_r=1.0, elapsed_h1=7,
                             entry_sl=3900.0)
    assert out["sl_locked"] is True and out["sl"] == 3900.0
    assert out["time_stop_h1"] == 3
    assert out["exit_now"] is True
    assert out["trail_step_atr"] == 0.25
    assert out["breakeven_now"] is True
    assert "unmeasured" in out["in_trade_atr_log"]


def test_in_trade_elapsed_corrupt_exits():
    out = apply_in_trade_atr({"time_stop_h1": 8}, ratio=2.0,
                             current_r=0, elapsed_h1=float("nan"),
                             entry_sl=3900.0)
    assert out["time_stop_remaining_h1"] == 0
    assert out["exit_now"] is True


def test_in_trade_no_aliasing():
    plan = {"time_stop_h1": 8, "nested": {"x": 1}}
    out = apply_in_trade_atr(plan, ratio=2, current_r=0,
                             elapsed_h1=0, entry_sl=3900.0)
    out["nested"]["x"] = 9
    assert plan["nested"]["x"] == 1
    assert plan["time_stop_h1"] == 8


def test_in_trade_junk_plan_no_fabrication():
    out = apply_in_trade_atr(None, ratio=2, current_r=0,
                             elapsed_h1=0, entry_sl="x")
    assert out["sl_locked"] is False
    assert out["exit_now"] is True
    assert "time_stop_h1" not in out


def test_in_trade_junk_time_stop_shortest():
    out = apply_in_trade_atr({"time_stop_h1": "banana"}, ratio=2,
                             current_r=0, elapsed_h1=0,
                             entry_sl=3900.0)
    assert out["time_stop_h1"] == 3


def test_in_trade_no_jump_log_honest():
    out = apply_in_trade_atr({"time_stop_h1": 8}, ratio=0.9,
                             current_r=0, elapsed_h1=0,
                             entry_sl=3900.0)
    assert "jumped" not in out["in_trade_atr_log"]
    assert out["time_stop_h1"] == 8


def test_wilder_baseline_junk_frames():
    assert baseline_atr(None) == 0.0
    assert baseline_atr({"high": [1] * 20, "low": [1] * 20,
                         "close": [1] * 20}) == 0.0
    assert len(wilder_atr_series({"high": [1] * 20})) == 0
    assert len(wilder_atr_series("banana")) == 0


# ------------------------------------------------------------ governance
from goldenswing.forecast.governance import evaluate_gates, live_use_decision

GOOD = {"oos": {"n_holdout": 60, "auc_up": 0.9, "auc_dn": 0.9,
                 "horizon": 24},
            "calibration": {"n": 60, "ece": 0.05},
            "friction": {"n_signals": 20, "n_refused": 1,
                      "hit_rate": 0.8},
            "stability": {"chunks": [{"n": 20, "auc": 0.9}] * 3,
                       "pooled_auc": 0.9}}


def _gov(mut):
    g = copy.deepcopy(GOOD)
    mut(g)
    v = evaluate_gates(system="x", **g)
    return v["live_allowed"], live_use_decision(v)


def test_gov_honest_live():
    assert _gov(lambda g: None) == (True, "live")


@pytest.mark.parametrize("mut", [
    lambda g: g["friction"].update(hit_rate=0.51),
    lambda g: g["friction"].update(n_signals=10, n_refused=0,
                                   hit_rate=0.99),
    lambda g: g["oos"].update(n_holdout=50),
    lambda g: g["friction"].update(n_signals=999, n_refused=0),
    lambda g: g["stability"].pop("pooled_auc"),
    lambda g: (g["stability"].update(pooled_auc=0.55),
               [c.update(auc=0.99)
                for c in g["stability"]["chunks"]]),
    lambda g: g["calibration"].update(n=61),
    lambda g: g["stability"].update(
        chunks=[{"n": 21, "auc": 0.9}] * 3),
])
def test_gov_cross_field_blocked(mut):
    assert _gov(mut) == (False, "blocked")


def test_gov_verdict_not_aliased_to_inputs():
    g = copy.deepcopy(GOOD)
    v = evaluate_gates(system="x", **g)
    g["stability"]["chunks"][0]["auc"] = 0.1
    g["oos"]["auc_up"] = 0.1
    assert live_use_decision(v) == "live"


# ------------------------------------------------------------ fresh pipeline
from goldenswing.forecast.fresh_pipeline import (
    _ece,
    evaluate_fresh,
    fresh_block_count,
    fresh_gate_live,
    plan_blocks,
    regime_labels,
)


def _frame(n=1400):
    t = pd.date_range("2026-11-01", periods=n, freq="h", tz="UTC")
    rng = np.random.default_rng(7)
    X = pd.DataFrame({"f": rng.normal(size=n)}, index=t)
    yu = pd.Series((X["f"] > 0).astype(float), index=t)
    return X, yu, 1 - yu, np.full(n, 10.0), np.full(n, 0.24)


def _perfect(Xv, yu, yd, m, rows):
    p = (Xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
    return p, 1 - p, p


X, YU, YD, ATR, SPREAD = _frame()
HONEST = evaluate_fresh(X, YU, YD, ATR, SPREAD, fit_predict=_perfect)


def test_fresh_honest_live_and_ece_dn_measured():
    assert HONEST["live_allowed"] is True
    assert fresh_gate_live(copy.deepcopy(HONEST)) is True
    entry = HONEST["variants"]["expanding_all"]
    assert entry["ece_dn"] is not None and entry["ece_dn"] <= 0.10
    cal = entry["verdict"]["gates"]["calibration"]["measured"]
    assert cal["ece_dn"] == entry["ece_dn"]


def _mut_gate(fn):
    p = copy.deepcopy(HONEST)
    fn(p)
    return fresh_gate_live(p)


def test_fresh_gate_base_sum():
    def bases(p):
        e = p["variants"]["expanding_all"]
        n = e["n_scored"]
        e["base_up"] = round(0.9 * n) / n
        e["base_dn"] = round(0.9 * n) / n
    assert _mut_gate(bases) is False
    assert _mut_gate(lambda p: p["variants"]["expanding_all"]
                     .pop("base_dn")) is False


def test_fresh_gate_ece_dn_tie():
    def mismatch(p):
        e = p["variants"]["expanding_all"]
        e["ece_dn"] = 0.0
        e["verdict"]["gates"]["calibration"]["measured"][
            "ece_dn"] = 0.10
    assert _mut_gate(mismatch) is False
    assert _mut_gate(lambda p: p["variants"]["expanding_all"]
                     .pop("ece_dn")) is False


def test_fresh_gate_earlier_pass_shaped_no_blockers():
    def claim_later(p):
        p["live_variant"] = "trend_matched"
        p["variants"]["trend_matched"] = copy.deepcopy(
            p["variants"]["expanding_all"])
        p["variants"]["trend_matched"]["verdict"]["system"] = \
            "forecast-fresh-trend_matched"
        p["variants"]["expanding_all"]["verdict"] = {
            "live_allowed": True, "status": "live"}
    assert _mut_gate(claim_later) is False


def test_fresh_gate_trigger_huge():
    assert _mut_gate(lambda p: p.update(trigger_blocks=10 ** 9)) \
        is False


def test_eval_label_index_alignment():
    # Values in X order but stamps reversed: aligning by stamp
    # scrambles labels, so the perfect scorer must NOT go live.
    yu_mis = pd.Series(YU.to_numpy(), index=X.index[::-1])
    yd_mis = pd.Series(YD.to_numpy(), index=X.index[::-1])
    out = evaluate_fresh(X, yu_mis, yd_mis, ATR, SPREAD,
                         fit_predict=_perfect)
    assert out["live_allowed"] is False
    # Stamps carry the values: reversed construction aligns back.
    yu_rev = pd.Series(YU.to_numpy()[::-1], index=X.index[::-1])
    yd_rev = pd.Series(YD.to_numpy()[::-1], index=X.index[::-1])
    out = evaluate_fresh(X, yu_rev, yd_rev, ATR, SPREAD,
                         fit_predict=_perfect)
    assert out["live_allowed"] is True


def test_eval_atr_index_alignment():
    # ATR stamps reversed with tiny values on fresh rows after
    # alignment -> friction refuses everything.
    atr_vals = np.full(len(X), 10.0)
    atr_vals[:700] = 0.01
    atr_s = pd.Series(atr_vals, index=X.index[::-1])
    out = evaluate_fresh(X, YU, YD, atr_s, SPREAD,
                         fit_predict=_perfect)
    assert out["live_allowed"] is False


def test_eval_zero_columns_refused():
    with pytest.raises(ValueError):
        evaluate_fresh(X[[]], YU, YD, ATR, SPREAD,
                       fit_predict=_perfect)


def test_eval_inf_features_refused():
    bad = pd.DataFrame({"f": [np.inf, 1.0] * (len(X) // 2)},
                       index=X.index)
    with pytest.raises(ValueError):
        evaluate_fresh(bad, YU, YD, ATR, SPREAD,
                       fit_predict=_perfect)


def test_eval_2d_scorer_abstains_not_crashes():
    out = evaluate_fresh(
        X, YU, YD, ATR, SPREAD,
        fit_predict=lambda Xv, a, b, m, r: (np.full((len(r), 2), .9),) * 3)
    assert out["live_allowed"] is False


def test_eval_both_labels_one_not_known():
    ones = pd.Series(np.ones(len(X)), index=X.index)
    out = evaluate_fresh(
        X, ones, ones, ATR, SPREAD,
        fit_predict=lambda Xv, a, b, m, r: (np.full(len(r), .95),) * 3)
    assert out["live_allowed"] is False
    assert out["blocks_evaluated"] == 0


def test_plan_blocks_junk_clean_valueerror():
    with pytest.raises(ValueError):
        plan_blocks(X.index, np.ones(len(X), bool), fresh_start=True)
    with pytest.raises(ValueError):
        plan_blocks([0, 1, 2], [True] * 3)
    with pytest.raises(ValueError):
        plan_blocks(None, [])


def test_ece_bins_capped():
    assert _ece([.5, .5], [0, 1], n_bins=5_000_000) is None
    assert _ece([.5, .5], [0, 1], n_bins=10) == 0.0


def test_fresh_block_count_junk_and_future():
    assert fresh_block_count(["banana"] * 3) == 0
    assert fresh_block_count(None) == 0
    future = pd.date_range("2200-01-01", periods=500, freq="h",
                           tz="UTC")
    assert fresh_block_count(future) == 0


def test_regime_labels_flat_is_unknown_trend():
    out = regime_labels(pd.Series([4000.0] * 600),
                        pd.Series([10.0] * 600))
    assert out.iloc[-1]["trend"] == 0


def test_regime_labels_bad_index_unknown():
    dup = regime_labels(pd.Series([100.0] * 300, index=[0] * 300),
                        pd.Series([1.0] * 300, index=[0] * 300))
    assert (dup["trend"] == 0).all() and (dup["vol"] == -1).all()
    rev = regime_labels(
        pd.Series(np.linspace(100, 200, 600),
                  index=pd.RangeIndex(599, -1, -1)),
        pd.Series(np.ones(600), index=pd.RangeIndex(599, -1, -1)))
    assert (rev["trend"] == 0).all()


# ------------------------------------------------------------ features
from types import SimpleNamespace as NS

from goldenswing.forecast.features import build_feature_frame, detector_opinions
from goldenswing.reader.state import FairValueGap, MarketState


def _state(**kw):
    s = MarketState(index=0,
                    timestamp=pd.Timestamp("2026-12-01", tz="UTC"),
                    close=4000.0, atr=10.0, trend="up", bias=1)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


OPIN = pd.DataFrame({"det_score": [50.0], "det_dir": [1],
                     "det_sweep": [1.0]})


@pytest.mark.parametrize("vr", ["banana", None, 123, "EXPANDED", ""])
def test_feat_vol_regime_unknown_is_nan(vr):
    row = build_feature_frame([_state(vol_regime=vr)], OPIN).iloc[0]
    assert math.isnan(row["vol_regime_ord"])


def test_feat_vol_regime_honest():
    row = build_feature_frame([_state(vol_regime="expanded")],
                              OPIN).iloc[0]
    assert row["vol_regime_ord"] == 2.0


def test_feat_range_inverted_nan():
    row = build_feature_frame(
        [_state(range_high=3900.0, range_low=4100.0)], OPIN).iloc[0]
    assert math.isnan(row["range_atr"])


def test_feat_bool_direction_fvg_ignored():
    s = _state(active_fvgs=[FairValueGap(
        top=4010.0, bottom=3990.0, direction=True, created_at=0)])
    row = build_feature_frame([s], OPIN).iloc[0]
    assert row["fvg_up_dist"] == 5.0  # cap: none active


def test_feat_future_fvg_ignored():
    s = _state(active_fvgs=[FairValueGap(
        top=4010.0, bottom=3990.0, direction=1, created_at=99)])
    row = build_feature_frame([s], OPIN).iloc[0]
    assert row["fvg_up_dist"] == 5.0


def test_feat_opinions_index_aligned():
    opin = pd.DataFrame(
        {"det_score": [10.0, 90.0], "det_dir": [1, -1],
         "det_sweep": [0.0, 1.0]}, index=[1, 0])
    # intel6b stale pin: both states carried the helper's
    # identical timestamp — a duplicate clock, now refused.
    # Distinct stamps keep the opinions-alignment assertion.
    out = build_feature_frame(
        [_state(), _state(
            index=1,
            timestamp=pd.Timestamp("2026-12-01 01:00",
                                   tz="UTC"))], opin)
    assert out[["det_score", "det_dir"]].values.tolist() == [
        [90.0, -1.0], [10.0, 1.0]]


def test_feat_opinions_bad_index_refused():
    opin = pd.DataFrame(
        {"det_score": [10.0], "det_dir": [1], "det_sweep": [0.0]},
        index=[7])
    with pytest.raises(ValueError):
        build_feature_frame([_state()], opin)


def test_feat_nested_none_and_none_state():
    out = build_feature_frame([_state(features=NS(phase=None))],
                              OPIN)
    assert out.shape[0] == 1
    with pytest.raises(ValueError):
        build_feature_frame([None], OPIN)


def test_detector_sig_missing_kind():
    det = NS(evaluate=lambda s: NS(direction=1, score=80.0))
    out = detector_opinions([_state()], detector=det)
    assert out.iloc[0]["det_score"] == 80.0
    assert out.iloc[0]["det_sweep"] == 0.0


def test_detector_raising_is_no_opinion():
    def boom(s):
        raise RuntimeError("x")
    out = detector_opinions([_state()], detector=NS(evaluate=boom))
    assert out.iloc[0]["det_score"] == 0.0


# ------------------------------------------------------------ lookahead
from goldenswing.forecast.lookahead import check_cutoff


def test_lookahead_junk_clean_valueerror():
    with pytest.raises(ValueError):
        check_cutoff([pd.Timestamp("2026-01-01", tz="UTC")],
                     np.int64(0), what="x")
    with pytest.raises(ValueError):
        check_cutoff(None, pd.Timestamp("2026-01-01", tz="UTC"),
                     what="x")


# ------------------------------------------------------------ live regime
from goldenswing.live.regime import Regime, classify_regime, describe


def _zig(end, n=100):
    idx = pd.date_range(end=end, periods=n, freq="h", tz="UTC")
    c = 4000 + np.arange(n) * 1.5 + np.where(
        np.arange(n) % 10 < 5, np.arange(n) % 10,
        -(np.arange(n) % 10)) * 4.0
    return pd.DataFrame({"open": c - 3.5, "high": c + 0.5,
                         "low": c - 4, "close": c}, index=idx)


def test_classify_historical_default_unchanged():
    r = classify_regime(_zig("2020-06-01 12:00"))
    assert r.tradeable is True  # backtest slicing still works


def test_classify_freshness_param():
    now = pd.Timestamp("2026-12-14 13:00", tz="UTC")
    assert classify_regime(_zig("2026-12-14 12:00"),
                           now=now).tradeable is True
    stale = classify_regime(_zig("2020-06-01 12:00"), now=now)
    assert stale.tradeable is False and stale.structure == "unclear"
    future = classify_regime(_zig("2026-12-15 12:00"), now=now)
    assert future.tradeable is False


def test_regime_constructor_validation():
    with pytest.raises(ValueError):
        Regime(direction="banana", structure="x", volatility="x",
               phase="x", session="x", confidence=99.0, reason="r",
               route="TREND_PULLBACK", tradeable=True)
    with pytest.raises(ValueError):
        # incoherent: unclear structure cannot be tradeable
        Regime(direction="flat", structure="unclear",
               volatility="normal", phase="transition",
               session="london", confidence=0.5, reason="r",
               route="TREND_PULLBACK", tradeable=True)
    ok = Regime(direction="flat", structure="unclear",
                volatility="unclear", phase="unclear",
                session="unknown", confidence=0.0, reason="r",
                route="SIT_OUT", tradeable=False)
    assert "SIT_OUT" in describe(ok)
    assert "SIT_OUT" in describe(None)


# ------------------------------------------------------------ regime state
from goldenswing.live.regime_state import (
    RegimeState,
    checksum_of,
    load_regime_state,
    validate_payload,
)

BASE = RegimeState(
    regime="range", lock_remaining_h1=2, breakout_confirm_count=2,
    breakout_direction=-1, breakout_edge="high",
    breakout_first_close_time=None,
    sweep_pending=[{"edge": "high", "wick_price": 4100.0}],
    last_range_high=4050.0, last_range_low=3950.0,
    last_range_mid=4000.0, last_range_atr=10.0,
    last_processed_bar_close="2026-12-01T00:00:00+00:00",
    last_processed_m15_close="2026-12-14T00:00:00+00:00",
    regime_since_ts="2026-12-14T00:00:00+00:00")


def test_rstate_coherence_rejected():
    assert validate_payload(BASE.payload()) is not None


def test_rstate_huge_int_no_crash(tmp_path):
    p = RegimeState().payload()
    p["last_range_high"] = 10 ** 400
    p["last_range_low"] = 1.0
    p["last_range_mid"] = 2.0
    p["last_range_atr"] = 1.0
    assert validate_payload(p) is not None
    q = RegimeState().payload()
    q["sweep_pending"] = [{"edge": "high", "wick_price": 10 ** 400,
                           "wick_ts": None, "wick_age_m15": 0,
                           "reclaim_bars_confirmed": 0,
                           "confirmed": False}]
    q["checksum"] = checksum_of(q)
    f = tmp_path / "regime.json"
    f.write_text(json.dumps(q))
    state, status, _ = load_regime_state(f)
    assert state is None and status == "corrupt"


def test_rstate_no_aliasing():
    s = RegimeState(sweep_pending=[{
        "edge": "high", "wick_price": 4100.0, "wick_ts": None,
        "wick_age_m15": 0, "reclaim_bars_confirmed": 0,
        "confirmed": False}])
    s.payload()["sweep_pending"].append({"edge": "low"})
    s.payload()["sweep_pending"][0]["wick_price"] = 1.0
    assert len(s.sweep_pending) == 1
    assert s.sweep_pending[0]["wick_price"] == 4100.0
    d = s.payload()
    restored = RegimeState.from_payload(d)
    restored.sweep_pending[0]["wick_price"] = 1.0
    assert d["sweep_pending"][0]["wick_price"] == 4100.0


def test_rstate_honest_roundtrip():
    s = RegimeState(regime="range")
    assert validate_payload(s.payload()) is None


# ------------------------------------------------------------ evidence
from goldenswing.execution.forecast_evidence import (
    forecast_block,
    merge_into_evidence,
    trust_state,
)


class _Ranks:
    def __init__(self, bt):
        self.bar_time = bt

    def rank(self, h, w):
        return 92.0 if w == "up" else 40.0


BOOK = {"horizons": {"24": {"up": {
    "base_rate": 0.28, "n": 100,
    "bands": [{"band": "80-90", "n": 15, "rate": 0.40},
              {"band": "90+", "n": 10, "rate": 0.50}]}}}}


@pytest.mark.parametrize("bt", ["banana",
                                "2999-01-01T00:00:00+00:00",
                                "1999-01-01", None, ""])
def test_evidence_bad_bar_time_not_weighed(bt):
    blk = forecast_block(ranks=_Ranks(bt), direction=1, horizon=24,
                         fresh=True, book_view=BOOK,
                         fresh_gate=copy.deepcopy(HONEST))
    assert blk["weighed"] is False
    assert merge_into_evidence({}, blk) == {}


def test_evidence_honest_weighed_and_text_tie():
    blk = forecast_block(ranks=_Ranks("2026-12-12T00:00:00+00:00"),
                         direction=1, horizon=24, fresh=True,
                         book_view=BOOK,
                         fresh_gate=copy.deepcopy(HONEST))
    assert blk["weighed"] is True
    assert merge_into_evidence({}, blk)["supporting"]
    forged = dict(blk)
    forged["text"] = ("forecast dn@24h rank 92 vs up 40 "
                      "(pressure 92, trust trusted)")
    assert merge_into_evidence({}, forged) == {}
    forged2 = dict(blk)
    forged2["bar_time"] = "banana"
    assert merge_into_evidence({}, forged2) == {}


def test_trust_float_counts_and_dup_band():
    book = {"horizons": {"24": {"up": {
        "base_rate": 0.28, "n": 100.0,
        "bands": [{"band": "90+", "n": 25.0, "rate": 0.48},
                  {"band": "90+", "n": 25, "rate": 0.0}]}}}}
    assert trust_state(book, 24, "up")["state"] == "unproven"
    book2 = {"horizons": {"24": {"up": {
        "base_rate": 0.28, "n": 100,
        "bands": [{"band": "90+", "n": 25, "rate": 0.48},
                  {"band": "90+", "n": 25, "rate": 0.0}]}}}}
    assert trust_state(book2, 24, "up")["state"] == "unproven"
