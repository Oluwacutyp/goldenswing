"""Forecast round7 slice B (features/mtf/outlook/api + horizons/
structure/evaluate): NEW degenerate shapes beyond round6.

One resolution object aliased into a calibrated sample,
future samples admitted when only ``created`` (no explicit
cutoff) is stated, a graduated trained block priced on a foreign
scale against the scored close, direction/move/interval
incoherence rendered as a call, a foreign-scale or wrong-clock
timeframe frame faking MTF context/agreement, one model object
aliased across ensemble slots/directions weighting the mean, a
forecast table citing a horizon its scores never belonged to,
evil column names / both-races-won labels in evaluation, lying
dicts minting a REAL SIGNAL verdict, flipping state attributes
read twice in one feature row, and a partial swing-range member.
Fail-closed throughout; the forecast live gate stays blocked.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import api as A
from goldenswing.forecast import evaluate as E
from goldenswing.forecast import horizons as H
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S
from goldenswing.forecast.features import build_feature_frame


class EvilStr(str):
    def __new__(cls, stored, target=""):
        o = super().__new__(cls, stored)
        o.target = target
        return o

    def __eq__(self, other):
        return other == self.target or super().__eq__(other)

    def __hash__(self):
        return hash(self.target)


class EvilDict(dict):
    """Stored failing numbers, .get claims passing ones."""
    def get(self, key, default=None):
        return {"return_pct": 99.0, "book_return_mean": -99.0,
                "avg_r": 9.0, "shadow_avg_r_mean": -9.0}.get(
                    key, super().get(key, default))


def _sample(**over):
    s = {"bar_time": "2026-01-01 00:00:00", "horizon": 24,
         "up": 95.0, "dn": 5.0, "ret_pct": 1.0, "run_up": 40.0,
         "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _samples(n=30, **over):
    return [_sample(
        bar_time=f"2026-01-{(i % 28) + 1:02d} {i // 28:02d}:00:00",
        **over) for i in range(n)]


def _ho(**over):
    kw = {"horizon": 24, "up_rank": 95.0, "dn_rank": 5.0,
          "close": 4000.0, "atr": 10.0, "samples": _samples(),
          "h1": None, "disagreement": 0.1}
    kw.update(over)
    return O.horizon_outlook(**kw)


def _frame(n=200, base=4000.0, freq="h"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq)
    close = base + np.linspace(0, base * 0.01, n)
    return pd.DataFrame(
        {"open": close, "high": close + base * 0.01,
         "low": close - base * 0.01, "close": close}, index=idx)


class _Model:
    classes_ = np.array([0, 1])

    def __init__(self, p=0.9):
        self.p = p

    def predict_proba(self, X):
        return np.tile([1.0 - self.p, self.p], (len(X), 1))


# ── outlook: duplicate rows / future / trained coherence ────

def test_duplicated_resolution_mints_no_calibrated_sample():
    # The same dict object aliased thirty times is one row,
    # stamped or not — never a calibrated sample of thirty.
    one = _sample()
    ho = _ho(samples=[one] * 30)
    assert ho["direction"] is None
    assert ho["probabilities"]["state"] == "uncalibrated"
    del one["bar_time"]
    assert _ho(samples=[one] * 30)["direction"] is None
    # Distinct honest resolutions still condition.
    assert _ho()["direction"] == "UP"
    assert _ho()["probabilities"]["state"] == "calibrated"


def test_created_alone_enforces_no_future_evidence():
    future = [_sample(
        bar_time=f"2027-01-{(i % 28) + 1:02d} {i // 28:02d}:00:00")
        for i in range(30)]
    blk = O.build_outlook(
        ranks={"24": {"up": 95.0, "dn": 5.0}}, close=4000.0,
        atr=10.0, samples=future, h1=None,
        created="2026-06-01 00:00:00")  # no explicit cutoff
    ho = blk["horizons"]["24"]
    assert ho["direction"] is None
    assert ho["probabilities"]["state"] == "uncalibrated"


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


def test_trained_block_foreign_scale_vs_close_refused():
    foreign = _trained_fields(
        point_price=100.0,
        interval={"low": 90.0, "high": 110.0, "coverage": 0.8},
        expected_move_usd=2.5,
        barriers={"fav": 104.0, "adv": 99.0, "side": "up"},
        invalidation=99.0)
    ho = _ho(trained_entry={"graduated": True, "fields": foreign,
                            "meta": {}})
    assert ho["method"] != O.TRAINED_METHOD
    assert ho["point_price"] != 100.0
    # Invalidation on the wrong side of the point is incoherent.
    wrong_side = _trained_fields(
        barriers={"fav": 4200.0, "adv": 4150.0, "side": "up"},
        invalidation=4150.0)
    assert not O._trained_fields_ok(wrong_side)
    # Honest graduated block still substitutes.
    ho = _ho(trained_entry={"graduated": True,
                            "fields": _trained_fields(),
                            "meta": {}})
    assert ho["method"] == O.TRAINED_METHOD
    assert ho["point_price"] == 4100.0


def test_direction_move_interval_incoherence_not_rendered():
    ho = {"direction": "UP", "point_price": 3000.0,
          "expected_move_usd": -1000.0, "expected_move_pct": -25.0,
          "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0,
          "interval": {"low": 3900.0, "high": 4200.0,
                       "coverage": 0.8},
          "probabilities": {"state": "uncalibrated", "reason": "x"},
          "disagreement": 0.1, "scenario": "x",
          "invalidation": 4500.0}
    line = O.horizon_line("1d", ho, close=4000.0)
    assert "UP →" not in line
    dn = dict(ho, direction="DOWN", expected_move_pct=25.0,
              expected_move_usd=1000.0, point_price=5000.0)
    assert O.contradiction_line({"24": ho, "72": dn}) is None
    # Coherent split still names itself.
    up = dict(ho, point_price=4100.0, expected_move_usd=100.0,
              expected_move_pct=2.5, invalidation=3990.0)
    dn2 = dict(up, direction="DOWN", point_price=3900.0,
               expected_move_usd=-100.0, expected_move_pct=-2.5,
               invalidation=4010.0)
    assert "horizons split" in O.contradiction_line(
        {"24": up, "72": dn2})


# ── mtf: foreign / wrong-clock TF, aliased models ───────────

def test_mtf_foreign_or_wrong_clock_tf_refused():
    gold = _frame()
    with pytest.raises(ValueError):
        M.build_mtf_frame(
            {"H1": gold, "H4": _frame(base=1.08, freq="4h")},
            stamp="close")
    # One frame aliased under three clocks fakes agreement.
    with pytest.raises(ValueError):
        M.build_mtf_frame({"H1": gold, "H4": gold, "D1": gold},
                          stamp="close")
    # Daily-spaced bars are not an H1 frame.
    with pytest.raises(ValueError):
        M.build_mtf_frame({"H1": _frame(freq="D")}, stamp="close")
    assert len(M.build_mtf_frame({"H1": gold}, stamp="close")) > 0


def test_aliased_model_object_weights_nothing_twice():
    m = _Model(0.9)
    fitted = {"models": {"up": {"a": m, "b": m, "c": m,
                                "honest": _Model(0.1)}}}
    p = M.calibrated_probs(fitted, "up", np.zeros((1, 1)))
    assert p[0] == pytest.approx(0.5)  # two models, not 3+1
    gold = _frame()
    row = pd.DataFrame({"x": [0.1]}, index=[gold.index[-1]])
    bundle = {"features": ["x"],
              "horizons": {24: {"models": {"up": {"m": m},
                                           "dn": {"m": m}}}},
              "ref_quantiles": {24: {"up": [0.5] * 101,
                                     "dn": [0.5] * 101}}}
    # One object cannot be both barrier races.
    assert M.score_last_row({"H1": gold}, bundle, X_row=row,
                            stamp="close")[0] is None
    bundle["horizons"][24]["models"]["dn"] = {"m": _Model(0.1)}
    assert M.score_last_row({"H1": gold}, bundle, X_row=row,
                            stamp="close")[0] is not None


# ── api: table identity / aliased models ────────────────────

def _state(i=0, **over):
    s = NS(bias=1, trend="up", structure_event_age=1,
           last_structure_event=None, trend_since=0, sweep_age=1,
           last_sweep=None, pools_above=[], pools_below=[],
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


def test_api_table_horizon_identity_and_lengths():
    hs72 = A.HorizonScores(72, "3d", np.array([0.9]),
                           np.array([0.1]), np.array([99.0]),
                           np.array([1.0]))
    table = A.ForecastTable({24: hs72})  # 72 scores cited as 1d
    assert table.horizons == ()
    assert table.line(1, 0) is None
    with pytest.raises(ValueError):
        A.HorizonScores(24, "1d", np.array([0.9]),
                        np.array([0.1]),
                        np.array([99.0, 99.0, 99.0]),
                        np.array([1.0]))
    ok = A.ForecastTable({24: A.HorizonScores(
        24, "1d", np.array([0.9]), np.array([0.1]),
        np.array([99.0]), np.array([1.0]))})
    assert ok.line(1, 0) is not None


def test_api_aliased_model_across_directions_absent():
    m = _Model(0.9)
    bundle = {"features": ["bias"], "horizons": {24: {"models": {
        "up": {"a": m, "b": m, "c": _Model(0.1)},
        "dn": {"m": m}}}}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    hs = scorer.table().scores[24]
    assert hs.prob_up[0] == pytest.approx(0.5)
    assert np.isnan(hs.prob_dn).all()
    assert scorer.table().line(-1, 0) is None


# ── evaluate / horizons ─────────────────────────────────────

def test_evaluate_evil_columns_both_won_threshold_zero():
    probs = pd.DataFrame(
        {EvilStr("junk", "ens_up"): [0.9, 0.1, 0.9, 0.1],
         "ens_dn": [0.1, 0.9, 0.1, 0.9]})
    labels = pd.DataFrame({"y_up": [1, 0, 1, 0],
                           "y_dn": [0, 1, 0, 1]})
    assert E.auc_table(probs, labels,
                       pd.Series([1.0, -1, 1, -1])).empty
    probs = probs.rename(columns={probs.columns[0]: "ens_up"})
    both = pd.DataFrame({"y_up": [1, 0, 1, 0],
                         "y_dn": [1, 0, 0, 1]})  # row0 both won
    out = E.auc_table(probs, both, pd.Series([1.0, -1, 1, -1]))
    ens = out[(out["model"] == "ensemble")
              & (out["direction"] == "up")]
    assert ens["n"].iloc[0] == 3  # impossible row absent
    assert E.alert_quality(probs, labels, "ens_up", "y_up",
                           thresholds=(0.0,)).empty


def _result(**over):
    kw = {"spec": H.spec_for(24), "folds": 1, "oof_bars": 100,
          "labelled_bars": 100, "n_eff_labelled": 4,
          "n_eff_oof": 100, "base_rate_up": 0.3,
          "base_rate_dn": 0.3,
          "auc": pd.DataFrame(
              {"direction": ["up", "dn"],
               "model": ["ensemble"] * 2, "auc": [0.99, 0.99]}),
          "quality_up": pd.DataFrame(),
          "quality_dn": pd.DataFrame(), "calib_up": {},
          "calib_dn": {},
          "standalone": {0.5: {"book": {"return_pct": 10.0},
                               "shadow": {"avg_r": 1.0}}},
          "control": {"book_return_mean": 0.0,
                      "shadow_avg_r_mean": 0.0}}
    kw.update(over)
    return H.HorizonResult(**kw)


def test_verdict_lying_dicts_and_incoherent_base_rates():
    r = _result(
        standalone={0.5: {"book": EvilDict(return_pct=-50.0),
                          "shadow": EvilDict(avg_r=-5.0)}},
        control=EvilDict(book_return_mean=50.0,
                         shadow_avg_r_mean=5.0))
    assert "REAL SIGNAL" not in H.verdict_for(r)
    r = _result(base_rate_up=0.9, base_rate_dn=0.9)
    assert H.verdict_for(r).startswith("UNMEASURED")
    assert "REAL SIGNAL" in H.verdict_for(_result())
    # Duplicate decile predictions / a lone decile state nothing.
    dup = pd.DataFrame({"n": [100, 100], "mean_pred": [0.9, 0.9],
                        "empirical": [0.0, 1.0]})
    assert np.isnan(H.calibration_summary(dup)["mae"])
    one = pd.DataFrame({"n": [10], "mean_pred": [0.9],
                        "empirical": [0.9]})
    assert np.isnan(H.calibration_summary(one)["mae"])


# ── features / structure TOCTOU + partial member ────────────

def test_features_flipping_bias_and_features_snapshot():
    opinions = pd.DataFrame({"det_score": [50.0], "det_dir": [1],
                             "det_sweep": [0.0]})

    class FlipBias:
        def __init__(self):
            self.__dict__.update(_state().__dict__)
            self.n = 0

        @property
        def bias(self):
            self.n += 1
            return 1 if self.n % 2 else -1

    row = build_feature_frame([FlipBias()], opinions).iloc[0]
    assert row["bias"] == 1.0  # one read, the validated value

    def fs(phase):
        return NS(index=0, phase=NS(phase=phase, phase_age=1,
                                    event_direction=1),
                  relstr=None, volume=None, bollinger=None,
                  fib=None, ichimoku=None, mtf=None)

    class FlipFeatures:
        def __init__(self):
            self.__dict__.update(_state().__dict__)
            self.__dict__.pop("features")
            self.n = 0

        @property
        def features(self):
            self.n += 1
            return fs("expansion_up") if self.n == 1 \
                else fs("distribution")

    row = build_feature_frame([FlipFeatures()], opinions).iloc[0]
    assert row["phase_expansion_up"] == 1.0
    assert row["phase_distribution"] == 0.0


def test_structure_partial_member_and_wrong_clock():
    assert S.structure_member(
        "dn", ["swing_range_pos_120"]) is None
    assert S.structure_member(
        "dn", list(S.SWING_RANGE_COLS)) is not None
    with pytest.raises(ValueError):
        S.build_structure_features(_frame(freq="D"))
    out = S.build_structure_features(_frame())
    assert "swing_range_pos_120" in out.columns


# ── composed rehearsal ──────────────────────────────────────

def test_composed_dup_future_foreign_alias_no_verdict():
    blk = O.build_outlook(
        ranks={"24": {"up": 95.0, "dn": 5.0}}, close=4000.0,
        atr=10.0, samples=[_sample()] * 30,
        h1=_frame(base=1.08), created="2026-06-01 00:00:00")
    ho = blk["horizons"]["24"]
    assert ho["direction"] is None
    assert ho["probabilities"]["state"] == "uncalibrated"
    assert ho["invalidation"] is None
    gold = _frame()
    with pytest.raises(ValueError):
        M.build_mtf_frame({"H1": gold, "H4": gold}, stamp="close")
    m = _Model()
    bundle = {"features": ["bias"], "horizons": {24: {"models": {
        "up": {"m": m}, "dn": {"m": m}}}}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    assert scorer.table().line(-1, 0) is None
