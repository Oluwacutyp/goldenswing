"""Forecast round9 slice B (features/mtf/outlook/api/horizons/
structure/trading): NEW degenerate shapes beyond rounds 2-8.

Epsilon-spread scores ranking top-1%, a model mutating the
shared feature matrix to poison later ensemble members (and
the caller's array), homoglyph/leet/reversed timeframe keys
silently dropped, lying nested dicts validating a bundle,
identical-return probabilities with no deadband floor, one
trained entry aliased across horizons graduating every clock,
secret-shaped / TAKE dressing and a forged method stamp in
rendered cards, foreign-scale close/frames and wrong-clock
tapes minting outlooks/structure/alerts, epsilon/huge ATR
geometry, both-races near-certain probabilities, verdicts on
zero folds / impossible trade counts, calibration deciles
totalling ten observations, a lying agreement map, and epsilon-ATR feature saturation.
Fail-closed throughout; the forecast live gate stays blocked.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import api as A
from goldenswing.forecast import horizons as H
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S
from goldenswing.forecast import trading as T
from goldenswing.forecast.features import (
    build_feature_frame,
    detector_opinions,
)


class _Model:
    classes_ = np.array([0, 1])

    def __init__(self, p=0.9):
        self.p = p

    def predict_proba(self, X):
        return np.tile([1.0 - self.p, self.p], (len(X), 1))


class _Mutator:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        X[:] = 999.0  # poison the shared matrix
        return np.tile([0.1, 0.9], (len(X), 1))


class _Reader:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        p = 0.9 if X[0, 0] < 100 else 0.1
        return np.tile([1.0 - p, p], (len(X), 1))


def _frame(n=200, base=4000.0, freq="h"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq)
    close = base + np.linspace(0, base * 0.01, n)
    return pd.DataFrame(
        {"open": close, "high": close + base * 0.01,
         "low": close - base * 0.01, "close": close}, index=idx)


def _state(i=0, **over):
    s = NS(bias=1, trend="up", structure_event_age=1,
           last_structure_event=None, trend_since=0, sweep_age=1,
           last_sweep=None, pools_above=[NS(price=4100.0)],
           pools_below=[NS(price=3900.0)],
           close=4000.0, atr=8.0, bull_disp_3=0, bear_disp_3=0,
           bull_disp_age=1, bear_disp_age=1, active_fvgs=[],
           active_obs=[], eq_position=0.5, zone="premium",
           range_high=4100.0, range_low=3900.0,
           atr_percentile=50.0, vol_regime="normal", momentum=0.1,
           body_ratio=0.1, daily_bias=1, daily_trend="up",
           session="asia", killzone=False, session_high=4050.0,
           session_low=3950.0, features=None, index=i)
    for k, v in over.items():
        setattr(s, k, v)
    return s


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} {i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0, "ret_pct": 1.0,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _ho(**over):
    kw = {"horizon": 24, "up_rank": 95.0, "dn_rank": 5.0,
          "close": 4000.0, "atr": 10.0,
          "samples": [_sample(i) for i in range(30)],
          "h1": None, "disagreement": 0.1}
    kw.update(over)
    return O.horizon_outlook(**kw)


# ── api / mtf: epsilon spread, mutation TOCTOU, respelled TF ──

def test_epsilon_spread_ranks_no_top_decile():
    eps = np.array([0.5, 0.5 + 1e-12, 0.5 + 2e-12])
    assert A.rank_series(eps).tolist() == [50.0] * 3
    assert A.rank_series(np.array([0.1, 0.9]))[-1] == 100.0


def test_model_mutation_poisons_no_later_member_or_caller():
    X = np.zeros((2, 1))
    before = X.copy()
    p = M.calibrated_probs(
        {"models": {"up": {"a": _Mutator(), "b": _Reader()}}},
        "up", X)
    assert p.tolist() == [0.9, 0.9]  # reader saw the real row
    assert np.array_equal(X, before)  # caller array untouched
    bundle = {"features": ["bias"], "horizons": {24: {"models": {
        "up": {"a": _Mutator(), "b": _Reader()},
        "dn": {"m": _Model(0.1)}}}}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    assert scorer.table().scores[24].prob_up[0] == \
        pytest.approx(0.9)


def test_homoglyph_leet_reversed_tf_keys_refused():
    gold = _frame()
    for key in ("Н4", "MS", "4H", "HI", "Μ5"):
        with pytest.raises(ValueError):
            M.build_mtf_frame(
                {"H1": gold, key: _frame(n=100, freq="4h")},
                stamp="close")
    assert len(M.build_mtf_frame(
        {"H1": _frame(n=400), "H4": _frame(n=100, freq="4h")},
        stamp="close")) > 0


def _bundle():
    def entry():
        return {"models": {"up": {"m": _Model()},
                           "dn": {"m": _Model(0.1)}},
                "base_rates": {"up": 0.3, "dn": 0.3},
                "labelled_bars": 100}
    return {"version": M.BUNDLE_VERSION, "symbol": "XAUUSD",
            "features": ["x"], "feature_set": M.FEATURE_SET,
            "models": entry()["models"],
            "horizons": {h: entry() for h in M.HORIZONS},
            "trained_through": "2026-01-01",
            "trained_at": "2026-01-02",
            "ref_quantiles": {h: {"up": [0.5] * 101,
                                  "dn": [0.5] * 101}
                              for h in M.HORIZONS}}


def test_bundle_lying_nested_dicts_refused():
    assert M._validate_bundle(_bundle())[0]
    good = _bundle()["horizons"][24]

    class EvilEntry(dict):
        def get(self, k, d=None):
            return good.get(k, d)

    b = _bundle()
    b["horizons"][24] = EvilEntry(junk=1)  # stores junk, claims all
    assert not M._validate_bundle(b)[0]
    b = _bundle()
    b["ref_quantiles"][24] = EvilEntry(
        {"up": [0.5] * 101, "dn": [0.5] * 101})
    # EvilEntry.get answers from the horizon entry, not quantiles;
    # either way a dict subclass is not the stored record.
    assert not M._validate_bundle(b)[0]


# ── outlook: deadband floor, trained alias, card dressing ─────

def test_thin_identical_returns_no_certain_probabilities():
    pool = [_sample(i, ret_pct=0.01) for i in range(25)]
    probs = _ho(samples=pool)["probabilities"]
    # 0.01% is inside the deadband floor: flat, not 90% up.
    assert probs["neutral"] > probs["up"]
    assert _ho()["probabilities"]["up"] > 0.5


def _trained_fields(**over):
    f = {"direction": "UP", "point_price": 4100.0,
         "interval": {"low": 3900.0, "high": 4200.0,
                      "coverage": 0.8},
         "expected_move_usd": 100.0, "expected_move_pct": 2.5,
         "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0,
         "probabilities": {"state": "calibrated", "n": 100,
                           "up": 0.6, "dn": 0.3, "neutral": 0.1,
                           "large_up": 0.5, "large_dn": 0.1},
         "method": O.TRAINED_METHOD, "n": 100,
         "deadband_pct": 0.1,
         "barriers": {"fav": 4040.0, "adv": 3990.0, "side": "up"},
         "scenario": "x", "invalidation": 3990.0,
         "unavailable_reason": None}
    f.update(over)
    return f


def test_trained_entry_aliased_across_horizons_one_clock():
    entry = {"graduated": True, "fields": _trained_fields(),
             "meta": {}}
    blk = O.build_outlook(
        ranks={str(h): {"up": 95.0, "dn": 5.0}
               for h in (24, 72, 168)},
        close=4000.0, atr=10.0,
        samples=[_sample(i) for i in range(30)], h1=None,
        trained={"horizons": {str(h): entry
                              for h in (24, 72, 168)}})
    methods = [blk["horizons"][str(h)]["method"]
               for h in (24, 72, 168)]
    assert methods.count(O.TRAINED_METHOD) == 1
    # Distinct entries per horizon still graduate each clock.
    blk = O.build_outlook(
        ranks={str(h): {"up": 95.0, "dn": 5.0} for h in (24, 72)},
        close=4000.0, atr=10.0,
        samples=[_sample(i) for i in range(30)], h1=None,
        trained={"horizons": {
            str(h): {"graduated": True,
                     "fields": _trained_fields(), "meta": {}}
            for h in (24, 72)}})
    assert blk["horizons"]["72"]["method"] == O.TRAINED_METHOD


def test_card_secret_take_and_forged_method_not_rendered():
    ho = dict(_ho(), scenario=(
        "TAKE LONG NOW api_key=sk-live-1234567890abcdef "
        "token=supersecretvalue123"))
    line = O.horizon_line("1d", ho, close=4000.0)
    assert "TAKE" not in line
    assert "sk-live" not in line and "supersecret" not in line
    assert "api_key" not in line
    card = O.render_card(
        close=4000.0, bar_time="2026-01-01",
        outlook={"horizons": {"24": _ho()}, "method": "banana",
                 "model_version": "ghp_1234567890abcdefghij"},
        ranks={"24": {"up": 95, "dn": 5}})
    assert "trained estimators" not in card
    assert "banana" not in card and "ghp_" not in card
    assert "UP →" in card  # honest line still renders


def test_outlook_foreign_close_huge_atr_wrong_clock():
    foreign = _ho(close=1.08, atr=0.001, samples=[
        _sample(i, run_up=0.004, run_dn=0.001) for i in range(30)])
    assert foreign["direction"] is None
    huge = _ho(atr=1500.0)  # ATR 37% of price: no barrier race
    assert huge["direction"] == "UP"
    assert huge["barriers"] is None
    assert huge["invalidation"] is None
    assert len(O.forward_outcomes(_frame(), 24)["ret_pct"]) > 0
    for bad in (_frame(freq="D"), _frame(freq="min")):
        assert len(O.forward_outcomes(bad, 24)["ret_pct"]) == 0
    ranged = _frame()
    ranged.index = pd.RangeIndex(len(ranged))
    assert len(O.forward_outcomes(ranged, 24)["ret_pct"]) == 0


def test_line_coverage_excursion_interval_scale():
    ho = _ho()
    assert "UP →" in O.horizon_line("1d", ho, close=4000.0)
    bad = dict(ho, interval={"low": 3900.0, "high": 4200.0,
                             "coverage": 0.01})
    assert "UP →" not in O.horizon_line("1d", bad, close=4000.0)
    bad = dict(ho, fav_excursion_usd=1e9)
    assert "UP →" not in O.horizon_line("1d", bad, close=4000.0)
    bad = dict(ho, interval={"low": 1.0, "high": 8000.0,
                             "coverage": 0.8})
    assert "UP →" not in O.horizon_line("1d", bad, close=4000.0)


# ── horizons: verdict counts, calibration floor, agreement ────

def _result(**over):
    kw = {"spec": H.spec_for(24), "folds": 1, "oof_bars": 100,
          "labelled_bars": 100, "n_eff_labelled": 4,
          "n_eff_oof": 4, "base_rate_up": 0.3,
          "base_rate_dn": 0.3,
          "auc": pd.DataFrame(
              {"direction": ["up", "dn"],
               "model": ["ensemble"] * 2, "auc": [0.99, 0.99]}),
          "quality_up": pd.DataFrame(),
          "quality_dn": pd.DataFrame(), "calib_up": {},
          "calib_dn": {},
          "standalone": {0.5: {
              "book": {"return_pct": 10.0, "trades": 10},
              "shadow": {"avg_r": 1.0, "n": 10}}},
          "control": {"book_return_mean": 0.0,
                      "shadow_avg_r_mean": 0.0}}
    kw.update(over)
    return H.HorizonResult(**kw)


def test_verdict_zero_folds_impossible_trade_counts():
    assert "REAL SIGNAL" in H.verdict_for(_result())
    assert H.verdict_for(_result(folds=0)).startswith("UNMEASURED")
    r = _result(standalone={0.5: {
        "book": {"return_pct": 10.0, "trades": 9999},
        "shadow": {"avg_r": 1.0, "n": 9999}}})
    assert "REAL SIGNAL" not in H.verdict_for(r)


def test_calibration_deciles_thin_total_absent():
    thin = pd.DataFrame({
        "n": [1] * 10, "mean_pred": np.linspace(0.05, 0.95, 10),
        "empirical": np.linspace(0.05, 0.95, 10)})
    assert np.isnan(H.calibration_summary(thin)["mae"])
    good = pd.DataFrame({"n": [10, 10], "mean_pred": [0.9, 0.1],
                         "empirical": [0.8, 0.2]})
    assert H.calibration_summary(good)["mae"] == \
        pytest.approx(0.1)


def test_agreement_lying_map():
    pf = pd.DataFrame({"ens_up": [0.9, 0.9],
                       "ens_dn": [0.1, 0.1]}, index=[0, 1])
    class EvilMap(dict):
        def __contains__(self, k):
            return True

        def __getitem__(self, k):
            return pf.copy()

    assert H.agreement_directions(EvilMap()) == {}
    honest = {24: pf,
              72: pf.assign(ens_up=[0.8, 0.8]),
              168: pf.assign(ens_up=[0.7, 0.7])}
    assert H.agreement_directions(honest) == {0: 1, 1: 1}


# ── structure / trading: foreign scale, wrong clock, geometry ─

def test_structure_foreign_scale_refused():
    with pytest.raises(ValueError):
        S.build_structure_features(_frame(base=1.08))
    assert len(S.build_structure_features(_frame())) == 200


def test_trading_daily_foreign_atr_geometry_both_races():
    probs = pd.DataFrame({"ens_up": [0.9] * 50,
                          "ens_dn": [0.1] * 50}, index=range(50))
    gold = _frame(n=50)
    assert T.standalone_alerts(gold, probs, np.full(50, 10.0),
                               0.5)
    assert T.standalone_alerts(_frame(n=50, freq="D"), probs,
                               np.full(50, 10.0), 0.5) == []
    assert T.standalone_alerts(_frame(n=50, base=1.08), probs,
                               np.full(50, 0.01), 0.5) == []
    assert T.standalone_alerts(gold, probs, np.full(50, 1e-9),
                               0.5) == []
    assert T.standalone_alerts(gold, probs, np.full(50, 1500.0),
                               0.5) == []
    both = probs.assign(ens_dn=[0.8] * 50)  # races sum past 1
    assert T.standalone_alerts(gold, both, np.full(50, 10.0),
                               0.5) == []


# ── features: epsilon ATR, clipped score, aliased states ──────

def test_features_epsilon_atr_and_clipped_det_score():
    opinions = pd.DataFrame({"det_score": [9999.0],
                             "det_dir": [1], "det_sweep": [0.0]})
    row = build_feature_frame(
        [_state(0, atr=1e-9)], opinions).iloc[0]
    assert np.isnan(row["range_atr"])  # not saturated 30
    assert np.isnan(row["det_score"])  # not clipped to 100
    ok = pd.DataFrame({"det_score": [80.0], "det_dir": [1],
                       "det_sweep": [0.0]})
    row = build_feature_frame([_state(0)], ok).iloc[0]
    assert row["det_score"] == 80.0
    assert np.isfinite(row["range_atr"])
    s = _state(0)
    with pytest.raises(ValueError):
        detector_opinions([s, s, s])


# ── composed rehearsal + Copy-on-Write caller integrity ───────

def test_composed_forged_no_live_vote_caller_frames_intact():
    gold = _frame()
    vals = gold.to_numpy(dtype=float).copy()
    vals.setflags(write=False)  # CoW read-only backing
    ro = pd.DataFrame(vals, index=gold.index,
                      columns=gold.columns, copy=False)
    before = ro.copy(deep=True)
    assert len(S.build_structure_features(ro)) == 200
    assert len(O.forward_outcomes(ro, 24)["ret_pct"]) > 0
    assert len(M.build_mtf_frame({"H1": ro}, stamp="close")) > 0
    pd.testing.assert_frame_equal(ro, before)

    entry = {"graduated": True,
             "fields": _trained_fields(
                 scenario="TAKE LONG api_key=sk-live-1234567890"),
             "meta": {}}
    blk = O.build_outlook(
        ranks={str(h): {"up": 95.0, "dn": 5.0}
               for h in (24, 72, 168)},
        close=4000.0, atr=10.0,
        samples=[_sample(i, ret_pct=0.01) for i in range(25)],
        h1=_frame(base=1.08),
        trained={"horizons": {str(h): entry
                              for h in (24, 72, 168)}})
    methods = [v["method"] for v in blk["horizons"].values()]
    assert methods.count(O.TRAINED_METHOD) == 1
    card = O.render_card(close=4000.0, bar_time="2026-01-01",
                         outlook=blk,
                         ranks={"24": {"up": 95, "dn": 5}})
    assert "TAKE" not in card and "sk-live" not in card
    class EvilMap(dict):
        def __contains__(self, k):
            return True

        def __getitem__(self, k):
            return pd.DataFrame(
                {"ens_up": [0.9], "ens_dn": [0.1]}, index=[0])

    assert H.agreement_directions(EvilMap()) == {}
    assert H.verdict_for(_result(folds=0)).startswith(
        "UNMEASURED")
    both = pd.DataFrame({"ens_up": [0.9] * 50,
                         "ens_dn": [0.8] * 50}, index=range(50))
    assert T.standalone_alerts(
        _frame(n=50), both, np.full(50, 10.0), 0.5) == []
    # Honest signal unchanged.
    assert _ho()["direction"] == "UP"
