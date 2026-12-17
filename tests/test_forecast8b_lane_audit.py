"""Forecast round8 slice B (features/mtf/outlook/api/horizons/
structure): NEW degenerate shapes beyond rounds 5-7.

A constant score series ranking 100/top-1%, one model object
aliased across HORIZONS (not just directions/slots) citing many
clocks, bundle base rates summing past 1, lying nested dicts in
calibrated_probs, duplicate-column / spliced-foreign TF frames
crashing or minting MTF context, both-races-won training labels,
an unparseable ``created`` admitting future samples, partial
both-won race labels, identical-return zero-width certainty,
excursions larger than the instrument, aliased disagreement
lists, point/close-incoherent lines and headlines, trained
barriers not straddling the close, aliased states and flipping
session/zone reads, a partial structure row scoring confidently,
mutated ``classes_`` inverting a member, and verdicts minted on
incoherent counts / zero trades / evil AUC labels. Fail-closed
throughout; the forecast live gate stays blocked.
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
from goldenswing.forecast.features import build_feature_frame


class _Model:
    classes_ = np.array([0, 1])

    def __init__(self, p=0.9):
        self.p = p

    def predict_proba(self, X):
        return np.tile([1.0 - self.p, self.p], (len(X), 1))


def _frame(n=200, base=4000.0, freq="h"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq)
    close = base + np.linspace(0, base * 0.01, n)
    return pd.DataFrame(
        {"open": close, "high": close + base * 0.01,
         "low": close - base * 0.01, "close": close}, index=idx)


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


def _sample(i=0, yr=2026, **over):
    s = {"bar_time": f"{yr}-01-{(i % 28) + 1:02d} {i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0, "ret_pct": 1.0,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _samples(n=30, **over):
    return [_sample(i, **over) for i in range(n)]


def _ho(**over):
    kw = {"horizon": 24, "up_rank": 95.0, "dn_rank": 5.0,
          "close": 4000.0, "atr": 10.0, "samples": _samples(),
          "h1": None, "disagreement": 0.1}
    kw.update(over)
    return O.horizon_outlook(**kw)


# ── api / mtf ranks: no spread, no top decile ───────────────

def test_constant_series_ranks_no_top_decile():
    # Every bar scored identically: share-<= called it rank 100
    # (top 1%) on every bar. No spread is a midrank, not a call.
    assert A.rank_series(np.array([0.5] * 10)).tolist() == [50.0] * 10
    assert A.rank_series(np.array([0.1, 0.9]))[-1] == 100.0
    # Same shape against reference quantiles: equal to a constant
    # reference is the middle; above it is genuinely above all.
    assert M._rank_from_quantiles(0.5, [0.5] * 101) == 50.0
    assert M._rank_from_quantiles(0.9, [0.5] * 101) == 100.0
    bundle = {"features": ["bias"], "horizons": {24: {"models": {
        "up": {"m": _Model(0.9)}, "dn": {"m": _Model(0.1)}}}}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    assert scorer.table().line(1, 0) is None
    # Junk prob/rank magnitudes are not a scored table.
    with pytest.raises(ValueError):
        A.HorizonScores(24, "1d", np.array([999.0]),
                        np.array([0.1]), np.array([99.0]),
                        np.array([1.0]))


def test_model_aliased_across_horizons_cites_one_clock():
    m, mdn = _Model(0.9), _Model(0.1)
    bundle = {"features": ["bias"], "horizons": {
        h: {"models": {"up": {"m": m}, "dn": {"m": mdn}}}
        for h in (24, 72, 168)}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    hs = scorer.table().scores
    assert np.isfinite(hs[24].prob_up).all()
    assert np.isnan(hs[72].prob_up).all()
    assert np.isnan(hs[168].prob_dn).all()
    # Distinct honest models per horizon still score every clock.
    bundle = {"features": ["bias"], "horizons": {
        h: {"models": {"up": {"m": _Model(0.9)},
                       "dn": {"m": _Model(0.1)}}}
        for h in (24, 72)}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    assert np.isfinite(
        scorer.table().scores[72].prob_up).all()
    # mtf scoring refuses the cross-horizon alias whole.
    gold = _frame()
    row = pd.DataFrame({"x": [0.1]}, index=[gold.index[-1]])
    q = [i / 100 for i in range(101)]
    mb = {"features": ["x"],
          "horizons": {h: {"models": {"up": {"m": m},
                                      "dn": {"m": _Model(0.1)}}}
                       for h in (24, 72)},
          "ref_quantiles": {h: {"up": q, "dn": q}
                            for h in (24, 72)}}
    assert M.score_last_row({"H1": gold}, mb, X_row=row,
                            stamp="close")[0] is None
    mb["horizons"][72]["models"]["up"] = {"m": _Model(0.9)}
    assert M.score_last_row({"H1": gold}, mb, X_row=row,
                            stamp="close")[0] is not None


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


def test_bundle_alias_base_rates_and_lying_nested_dicts():
    assert M._validate_bundle(_bundle())[0]
    b = _bundle()  # one up model for every horizon
    shared = _Model()
    for h in M.HORIZONS:
        b["horizons"][h]["models"]["up"] = {"m": shared}
    assert not M._validate_bundle(b)[0]
    b = _bundle()  # mutually exclusive races summing past 1
    b["horizons"][24]["base_rates"] = {"up": 0.9, "dn": 0.9}
    assert not M._validate_bundle(b)[0]

    class EvilDict(dict):
        def values(self):
            return [_Model(0.99)]

    fitted = {"models": {"up": EvilDict(a=_Model(0.1))}}
    assert np.isnan(M.calibrated_probs(
        fitted, "up", np.zeros((1, 1)))).all()
    fitted = {"models": EvilDict(up={"a": _Model(0.99)})}
    assert np.isnan(M.calibrated_probs(
        fitted, "up", np.zeros((1, 1)))).all()
    ok = {"models": {"up": {"a": _Model(0.1)}}}
    assert M.calibrated_probs(ok, "up", np.zeros((1, 1)))[0] \
        == pytest.approx(0.1)


def test_mtf_dup_columns_and_spliced_foreign_tf_refused():
    gold = _frame()
    dup = gold.copy()
    dup.columns = ["open", "high", "close", "close"]
    with pytest.raises(ValueError):
        M.build_mtf_frame({"H1": dup}, stamp="close")
    # H4 median is gold, but its recent bars are EURUSD-scale:
    # the median alone waved a spliced foreign tail through.
    h4 = _frame(n=100, freq="4h")
    h4.iloc[60:] = h4.iloc[60:] / 3700.0
    with pytest.raises(ValueError):
        M.build_mtf_frame({"H1": gold, "H4": h4}, stamp="close")
    assert len(M.build_mtf_frame({"H1": gold}, stamp="close")) > 0


def test_fit_both_races_won_labels_refused():
    n = 100
    Xv = np.random.default_rng(0).normal(size=(n, 2))
    y = pd.Series([1.0, 0.0] * (n // 2))
    rows = np.ones(n, dtype=bool)
    with pytest.raises(ValueError):
        M._fit_on_rows(Xv, y, y, 24, rows)  # every win is both


# ── outlook: forged clock, impossible labels, degenerate ────

def test_invalid_created_admits_no_future_samples():
    future = [_sample(i, yr=2027) for i in range(30)]
    for created in ("junk-not-a-date", "2026-13-45 99:99:99"):
        blk = O.build_outlook(
            ranks={"24": {"up": 95.0, "dn": 5.0}}, close=4000.0,
            atr=10.0, samples=future, h1=None, created=created)
        ho = blk["horizons"]["24"]
        assert ho["direction"] is None
        assert ho["probabilities"]["state"] == "uncalibrated"
    blk = O.build_outlook(
        ranks={"24": {"up": 95.0, "dn": 5.0}}, close=4000.0,
        atr=10.0, samples=_samples(), h1=None,
        created="2026-06-01 00:00:00")
    assert blk["horizons"]["24"]["direction"] == "UP"


def test_partial_both_won_races_state_no_large_probs():
    pool = [_sample(i, y_up=1, y_dn=1) if i < 12
            else _sample(i, y_up=0, y_dn=0) for i in range(30)]
    probs = _ho(samples=pool)["probabilities"]
    # 12 impossible rows are absent from the race counts; the
    # remaining 18 are below the trust floor for large-move.
    assert probs["large_up"] is None
    assert probs["large_dn"] is None
    assert _ho()["probabilities"]["large_up"] is not None


def test_degenerate_sample_and_excursion_scale_absent():
    identical = _samples(ret_pct=0.01)
    ho = _ho(samples=identical)
    assert ho["direction"] == "NEUTRAL"  # no zero-deadband call
    assert ho["deadband_pct"] >= 0.02
    huge = _samples(run_up=1e6, run_dn=9e5)
    ho = _ho(samples=huge)
    assert ho["direction"] is None  # excursion >> instrument
    assert _ho()["direction"] == "UP"
    # Aliased up/dn lists fake zero disagreement; both-races
    # per-model probs are not a lean either.
    same = [0.9, 0.1]
    assert O._disagreement(
        {24: {"up": same, "dn": same}}, 24) is None
    assert O._disagreement(
        {24: {"up": [0.9, 0.1], "dn": [0.1, 0.9]}}, 24) \
        == pytest.approx(0.8)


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


def test_line_point_close_headline_and_trained_barriers():
    ho = {"direction": "UP", "point_price": 8000.0,
          "expected_move_usd": 100.0, "expected_move_pct": 2.5,
          "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0,
          "interval": {"low": 7900.0, "high": 8200.0,
                       "coverage": 0.8},
          "probabilities": {"state": "uncalibrated", "reason": "x"},
          "disagreement": 0.1, "scenario": "x",
          "invalidation": 3990.0}
    assert "UP →" not in O.horizon_line("1d", ho, close=4000.0)
    assert "UP →" not in O.horizon_line("1d", ho)  # implied close
    good = dict(ho, point_price=4100.0,
                interval={"low": 3900.0, "high": 4200.0,
                          "coverage": 0.8})
    assert "UP →" in O.horizon_line("1d", good, close=4000.0)
    # An incoherent UP must not lead the card as a crossing.
    bad = dict(good, expected_move_pct=-25.0,
               expected_move_usd=-1000.0, point_price=3000.0,
               interval={"low": 2900.0, "high": 3200.0,
                         "coverage": 0.8})
    card = O.render_card(
        close=4000.0, bar_time="2026-01-01",
        outlook={"horizons": {"24": bad}, "method": O.OUTLOOK_METHOD},
        ranks={"24": {"up": 95, "dn": 5}}, headline=("up", 24, 95.0))
    assert "new crossing" not in card
    # Trained barriers must straddle the scored close, on a
    # sample that can carry a graduated claim.
    foreign = _trained_fields(
        barriers={"fav": 3950.0, "adv": 3900.0, "side": "up"},
        invalidation=3900.0)
    ho = _ho(trained_entry={"graduated": True, "fields": foreign,
                            "meta": {}})
    assert ho["method"] != O.TRAINED_METHOD
    assert not O._trained_fields_ok(_trained_fields(n=1))
    assert not O._trained_fields_ok(
        _trained_fields(trained_at=object()))
    ho = _ho(trained_entry={"graduated": True,
                            "fields": _trained_fields(),
                            "meta": {}})
    assert ho["method"] == O.TRAINED_METHOD


# ── features / structure ────────────────────────────────────

def test_features_aliased_state_and_flipping_session_zone():
    opinions = pd.DataFrame({"det_score": [50.0] * 3,
                             "det_dir": [1] * 3,
                             "det_sweep": [0.0] * 3})
    s = _state(None)
    with pytest.raises(ValueError):
        build_feature_frame([s, s, s], opinions)

    class Flip:
        def __init__(self):
            self.__dict__.update(_state().__dict__)
            self.__dict__.pop("session")
            self.__dict__.pop("zone")
            self.n = self.z = 0

        @property
        def session(self):
            self.n += 1
            return ["asia", "london", "overlap",
                    "newyork", "off"][min(self.n - 1, 4)]

        @property
        def zone(self):
            self.z += 1
            return "premium" if self.z == 1 else "discount"

    one = opinions.iloc[:1]
    row = build_feature_frame([Flip()], one).iloc[0]
    sess = [row[f"sess_{x}"] for x in
            ("asia", "london", "overlap", "newyork", "off")]
    assert sum(sess) == 1.0 and sess[0] == 1.0
    assert row["zone_premium"] + row["zone_discount"] == 1.0
    # A negative fib distance is corrupt, not "at the fib".
    fs = NS(index=0, phase=None, relstr=None, volume=None,
            bollinger=None,
            fib=NS(in_ote_long=False, in_ote_short=False,
                   at_fib=False, nearest_dist_atr=-2.0),
            ichimoku=None, mtf=None)
    row = build_feature_frame(
        [_state(0, features=fs)], one).iloc[0]
    assert row["fib_dist_atr"] == 3.0


def test_structure_partial_row_and_mutated_classes():
    m = S.StructureScore("dn", [0, 1, 2])
    out = m.predict_proba(np.array([[0.99, np.nan, np.nan]]))
    assert out[0].tolist() == [0.5, 0.5]  # 1 of 3 cols: no read
    out = m.predict_proba(np.array([[0.9, 0.9, 0.9]]))
    assert out[0, 1] == pytest.approx(0.9)
    m.classes_ = np.array([1, 0])  # consumer would invert p
    with pytest.raises(ValueError):
        m.predict_proba(np.array([[0.9, 0.9, 0.9]]))
    c = S.ChopScore("dn", [0, 1])
    c.classes_ = [1, 0]
    with pytest.raises(ValueError):
        c.predict_proba(np.array([[1.0, 0.0]]))


# ── horizons verdict / calibration ──────────────────────────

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


def test_verdict_incoherent_counts_zero_trades_evil_auc():
    assert "REAL SIGNAL" in H.verdict_for(_result())
    r = _result(n_eff_oof=100000)  # more eff. windows than bars
    assert H.verdict_for(r).startswith("UNMEASURED")
    r = _result(standalone={0.5: {
        "book": {"return_pct": 10.0, "trades": 0},
        "shadow": {"avg_r": 1.0, "n": 0}}})
    assert "REAL SIGNAL" not in H.verdict_for(r)

    class EvilStr(str):
        def __new__(cls, stored, target=""):
            o = super().__new__(cls, stored)
            o.target = target
            return o

        def __eq__(self, other):
            return other == self.target or super().__eq__(other)

        def __hash__(self):
            return hash(self.target)

    r = _result(auc=pd.DataFrame(
        {"direction": [EvilStr("junk", "up"),
                       EvilStr("junk", "dn")],
         "model": ["ensemble"] * 2, "auc": [0.99, 0.99]}))
    assert np.isnan(r.ens_auc("up"))
    assert H.verdict_for(r).startswith("UNMEASURED")
    frac = pd.DataFrame({"n": [0.5, 0.5],
                         "mean_pred": [0.1, 0.9],
                         "empirical": [0.1, 0.9]})
    assert np.isnan(H.calibration_summary(frac)["mae"])


# ── composed rehearsal ──────────────────────────────────────

def test_composed_degenerate_no_live_vote():
    blk = O.build_outlook(
        ranks={"24": {"up": 95.0, "dn": 5.0}}, close=4000.0,
        atr=10.0, samples=[_sample(i, yr=2027) for i in range(30)],
        h1=_frame(base=1.08), created="junk")
    ho = blk["horizons"]["24"]
    assert ho["direction"] is None
    assert ho["probabilities"]["state"] == "uncalibrated"
    assert ho["invalidation"] is None
    m = _Model()
    bundle = {"features": ["bias"], "horizons": {
        h: {"models": {"up": {"m": m}, "dn": {"m": _Model(0.1)}}}
        for h in (24, 72, 168)}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    assert scorer.table().line(1, 0) is None
    assert S.StructureScore("dn", [0, 1, 2]).predict_proba(
        np.array([[0.99, np.nan, np.nan]]))[0, 1] == 0.5
    assert H.verdict_for(_result(n_eff_oof=99999)).startswith(
        "UNMEASURED")
