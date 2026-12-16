"""Forecast round6 slice B (features/mtf/outlook/api + horizons/
structure/friction): NEW degenerate shapes beyond rounds 1-5.

Lying subclasses (stored != claimed __float__/__eq__), respelled
vocabulary (fullwidth/zero-width/case/leading-zero horizons and
timeframes), masked arrays (mask ignored by np.asarray), both barrier races won, horizon aliasing faking a split/agreement,
foreign-scale (EURUSD) series scored as gold, epsilon ATR/spread
ready-made invalidation, aliasing/mutation after validation
(trained fields, last-row cache, forecast table), and a composed
rehearsal: forged/foreign/future input mints no live-ready outlook
or API verdict. Forecast live gate stays honestly blocked.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import api as A
from goldenswing.forecast import friction as F
from goldenswing.forecast import horizons as H
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S
from goldenswing.forecast.features import build_feature_frame


class EvilFloat(float):
    """Stored value != __float__ claim."""
    def __new__(cls, stored, claim=0.0):
        o = super().__new__(cls, stored)
        o.claim = float(claim)
        return o

    def __float__(self):
        return self.claim


class EvilInt(int):
    def __new__(cls, stored, claim=0):
        o = super().__new__(cls, stored)
        o.claim = int(claim)
        return o

    def __int__(self):
        return self.claim

    def __index__(self):
        return self.claim


class EvilStr(str):
    """Stored junk, selective equality with the target label."""
    def __new__(cls, stored, target=""):
        o = super().__new__(cls, stored)
        o.target = target
        return o

    def __eq__(self, other):
        return other == self.target or super().__eq__(other)

    def __hash__(self):
        return hash(self.target)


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


def _frame(n=200, base=4000.0, start="2026-01-01"):
    idx = pd.date_range(start, periods=n, freq="h")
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


class _MaskedModel:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        return np.ma.array([[0.1, 0.9]] * len(X),
                           mask=[[0, 1]] * len(X))


# ── outlook: lying scalars / respelled vocabulary ───────────

def test_outlook_lying_close_rank_atr_absent():
    assert _ho(close=EvilFloat(1.08, 4000))["direction"] is None
    assert _ho(up_rank=EvilFloat(5, 95))["direction"] is None
    ho = _ho(atr=EvilFloat(0.01, 10))
    assert ho["barriers"] is None and ho["invalidation"] is None


def test_outlook_respelled_horizon_vocabulary_absent():
    for key in ("２４", "024", " 24", "24\u200b", "+24",
                EvilStr("junk", "24"), EvilInt(999, 24)):
        assert O.tag_for(key) == "?b", key
        assert not O._sample_horizon({"horizon": key}, 24), key
    assert O.tag_for(24) == "1d" and O.tag_for("24") == "1d"
    blk = O.build_outlook(
        ranks={"２４": {"up": 95, "dn": 5},
               "024": {"up": 95, "dn": 5}},
        close=4000.0, atr=10.0, samples=_samples(), h1=None)
    assert blk["horizons"] == {}


def test_outlook_ambiguous_alias_horizon_dropped():
    blk = O.build_outlook(
        ranks={24: {"up": 95, "dn": 5}, "24": {"up": 5, "dn": 95}},
        close=4000.0, atr=10.0, samples=_samples(), h1=None)
    assert blk["horizons"] == {}


def test_both_barrier_races_won_never_large_probs():
    ho = _ho(samples=_samples(y_up=1, y_dn=1))
    probs = ho["probabilities"]
    assert probs["large_up"] is None
    assert probs["large_dn"] is None


def test_epsilon_atr_no_ready_invalidation():
    ho = _ho(atr=1e-9)
    assert ho["direction"] == "UP"
    assert ho["barriers"] is None and ho["invalidation"] is None
    assert _ho()["invalidation"] == 3990.0


def test_foreign_scale_frame_no_unconditional_outlook():
    eur = _frame(base=1.08)
    ho = _ho(samples=[], h1=eur)
    assert ho["direction"] is None
    assert ho["method"] == "unavailable"
    gold = _frame()
    assert _ho(samples=[], h1=gold)["direction"] is not None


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


def test_trained_lying_and_inconsistent_fields_refused():
    assert O._trained_fields_ok(_trained_fields())
    for over in (
            {"direction": EvilStr("junk", "UP")},
            {"point_price": EvilFloat(1.08, 4100)},
            {"method": EvilStr("junk", O.TRAINED_METHOD)},
            # DOWN call carrying UP barriers/invalidation above.
            {"direction": "DOWN", "expected_move_pct": -2.5,
             "expected_move_usd": -100.0},
            # Epsilon interval / epsilon invalidation distance.
            {"interval": {"low": 4099.99, "high": 4100.01,
                          "coverage": 0.8}},
            {"barriers": {"fav": 4100.01, "adv": 4099.99,
                          "side": "up"}, "invalidation": 4099.99},
            {"point_price": 1e308,
             "interval": {"low": 1.0, "high": 1e308,
                          "coverage": 0.8}}):
        assert not O._trained_fields_ok(_trained_fields(**over)), over
    f = _trained_fields()
    f["probabilities"]["up"] = EvilFloat(0.01, 0.6)
    assert not O._trained_fields_ok(f)


def test_trained_aliasing_mutation_after_validation():
    entry = {"graduated": True, "fields": _trained_fields(),
             "meta": {"version": "v"}}
    ho = _ho(trained_entry=entry)
    assert ho["method"] == O.TRAINED_METHOD
    entry["fields"]["interval"]["low"] = 1.0
    entry["fields"]["probabilities"]["up"] = 0.99
    assert ho["interval"]["low"] == 3900.0
    assert ho["probabilities"]["up"] == 0.6
    shadow = {"graduated": False,
              "shadow": {"up": 0.6, "dn": 0.3, "neutral": 0.1}}
    ho2 = _ho(trained_entry=shadow)
    shadow["shadow"]["up"] = 0.99
    assert ho2["trained_shadow"]["up"] == 0.6


def test_horizon_line_half_large_pair_and_evil_direction():
    ho = {"direction": "UP", "point_price": 4100.0,
          "expected_move_usd": 100.0, "expected_move_pct": 2.5,
          "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0,
          "interval": {"low": 3900.0, "high": 4200.0,
                       "coverage": 0.8},
          "probabilities": {"state": "calibrated", "n": 100,
                            "up": 0.6, "dn": 0.3, "neutral": 0.1,
                            "large_up": 0.5, "large_dn": None},
          "disagreement": 5.0, "scenario": "x",
          "invalidation": -1.0}
    line = O.horizon_line("1d", ho, close=4000.0)  # no crash
    assert "large-up" not in line
    assert "disagreement 5" not in line
    assert "invalidates" not in line
    ho["direction"] = EvilStr("DOWN junk", "UP")
    assert "unavailable" in O.horizon_line("1d", ho)


def test_alias_horizons_fake_no_split_or_card_lines():
    up = {"direction": "UP", "expected_move_pct": 2.5,
          "point_price": 4100.0, "expected_move_usd": 100.0,
          "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0,
          "interval": {"low": 3900.0, "high": 4200.0,
                       "coverage": 0.8},
          "probabilities": {"state": "uncalibrated",
                            "reason": "x"}}
    dn = dict(up, direction="DOWN", expected_move_pct=-2.5,
              expected_move_usd=-100.0)
    for horizons in ({"24": up, "024": dn},
                     {"24": up, "２４": dn},
                     {24: up, "24": dn}):
        assert O.contradiction_line(horizons) is None
        card = O.render_card(
            close=4000.0, bar_time="2026-01-01",
            outlook={"horizons": horizons,
                     "method": O.OUTLOOK_METHOD}, ranks={})
        assert "horizons split" not in card
        assert card.count("1d UP") + card.count("1d DOWN") <= 1


# ── mtf: masked / lying / respelled / foreign / cache ───────

def _bundle():
    def entry():
        return {"models": {"up": {"m": _Model()},
                           "dn": {"m": _Model(0.1)}},
                "base_rates": {"up": 0.5, "dn": 0.5},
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


def test_bundle_lying_masked_respelled_refused():
    assert M._validate_bundle(_bundle())[0]
    b = _bundle()
    b["features"] = [EvilStr("junk", "x")]
    assert not M._validate_bundle(b)[0]
    b = _bundle()
    b["horizons"][24]["base_rates"]["up"] = EvilFloat(0.99, 0.5)
    assert not M._validate_bundle(b)[0]
    b = _bundle()
    b["ref_quantiles"][24]["up"] = np.ma.array(
        [0.5] * 101, mask=[1] * 101)
    assert not M._validate_bundle(b)[0]
    b = _bundle()
    b["ref_quantiles"][24]["up"] = [EvilFloat(0.01, 0.5)] * 101
    assert not M._validate_bundle(b)[0]


def test_masked_model_and_lying_scalar_absent():
    fitted = {"models": {"up": {"m": _MaskedModel()}}}
    assert np.isnan(M.calibrated_probs(
        fitted, "up", np.zeros((2, 1)))).all()
    assert np.isnan(M.calibrated_probs(
        {"models": {"up": {"m": _Model()}}},
        EvilStr("dn", "up"), np.zeros((2, 1)))).all()
    with pytest.raises(M.ScalarConversionError):
        M._scalar(np.ma.array([0.9], mask=[1]), field="x")
    with pytest.raises(M.ScalarConversionError):
        M._scalar(EvilFloat(0.01, 0.9), field="x")
    assert np.isnan(M._rank_from_quantiles(
        EvilFloat(0.01, 0.99), [0.5] * 101))
    assert np.isnan(M._rank_from_quantiles(
        0.9, np.ma.array([0.5] * 101, mask=[1] * 101)))


def test_close_stamped_respelled_tf_and_evil_stamp_refused():
    gold = _frame(10)
    for frames in ({"H1": gold, "H4 ": gold},
                   {"H1": gold, "h4": gold},
                   {"H1": gold, "Ｈ４": gold},
                   {EvilStr("junk", "H1"): gold}):
        with pytest.raises(ValueError):
            M.close_stamped_frames(frames)
    with pytest.raises(ValueError):
        M.close_stamped_frames({"H1": gold},
                               stamp=EvilStr("close", "open"))
    out = M.close_stamped_frames({"H1": gold, "MN1": gold})
    assert "H1" in out  # unknown TF still skipped, not merged


def test_score_foreign_masked_respelled_no_verdict():
    gold, eur = _frame(), _frame(base=1.08)
    row = pd.DataFrame({"x": [0.1]},
                       index=[gold.index[-1] + pd.Timedelta(hours=1)])
    bundle = {"features": ["x"],
              "horizons": {24: {"models": {
                  "up": {"m": _Model()}, "dn": {"m": _Model()}}}},
              "ref_quantiles": {24: {"up": [0.5] * 101,
                                     "dn": [0.5] * 101}}}
    assert M.score_last_row({"H1": gold}, bundle,
                            X_row=row, stamp="open")[0] is not None
    eur_row = pd.DataFrame(
        {"x": [0.1]},
        index=[eur.index[-1] + pd.Timedelta(hours=1)])
    assert M.score_last_row({"H1": eur}, bundle,
                            X_row=eur_row, stamp="open")[0] is None
    masked = copy.deepcopy(bundle)
    masked["horizons"][24]["models"]["up"] = {"m": _MaskedModel()}
    assert M.score_last_row({"H1": gold}, masked,
                            X_row=row, stamp="open")[0] is None
    respelled = {"features": ["x"],
                 "horizons": {"２４": bundle["horizons"][24]},
                 "ref_quantiles": bundle["ref_quantiles"]}
    assert M.score_last_row({"H1": gold}, respelled,
                            X_row=row, stamp="open")[0] is None
    evil_feat = dict(bundle, features=[EvilStr("junk", "x")])
    assert M.score_last_row({"H1": gold}, evil_feat,
                            X_row=row, stamp="open")[0] is None


def test_last_row_cache_mutation_cannot_poison():
    gold = _frame()
    r1 = M.last_mtf_row({"H1": gold}, stamp="close")
    assert len(r1) == 1
    original = float(r1.iloc[0, 0])
    with pytest.raises((ValueError, TypeError)):
        r1.iloc[0, 0] = 999.0
    r2 = M.last_mtf_row({"H1": gold}, stamp="close")
    assert float(r2.iloc[0, 0]) == original


# ── api / features ──────────────────────────────────────────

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


def test_api_masked_rank_and_model_absent():
    ranks = A.rank_series(np.ma.array([0.1, 0.9, 0.5],
                                      mask=[0, 1, 0]))
    assert np.isnan(ranks[1])
    bundle = {"features": ["bias"], "horizons": {24: {"models": {
        "up": {"m": _MaskedModel()}, "dn": {"m": _Model()}}}}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    assert np.isnan(scorer.table().scores[24].prob_up).all()
    assert scorer.table().line(1, 0) is None


def test_api_table_aliasing_mutation():
    hs = A.HorizonScores(24, "1d", np.array([0.9]),
                         np.array([0.1]), np.array([99.0]),
                         np.array([1.0]))
    table = A.ForecastTable({24: hs})
    assert table.line(1, 0) is not None
    hs.rank_up[0] = 1.0
    assert table.line(1, 0) is not None


def test_features_flipping_close_and_list_snapshot():
    opinions = pd.DataFrame({"det_score": [50.0], "det_dir": [1],
                             "det_sweep": [0.0]})

    class FlipState:
        def __init__(self):
            self.__dict__.update(_state().__dict__)
            self.n = 0
            self.pools_above = [NS(price=4010.0)]

        @property
        def close(self):
            self.n += 1
            return 4000.0 if self.n % 2 else 1.08

    row = build_feature_frame([FlipState()], opinions).iloc[0]
    # One close read per row: pool distance and session position
    # must describe the same price.
    assert row["pool_above_atr"] == pytest.approx(10.0 / 8.0)
    assert row["session_pos"] == pytest.approx(0.5)

    class FlipList(list):
        def __init__(self, first, later):
            super().__init__(first)
            self.later, self.n = later, 0

        def __iter__(self):
            self.n += 1
            return iter(self.later if self.n > 1
                        else list(super().__iter__()))

    X = build_feature_frame(
        FlipList([_state()], [_state(close=1.08,
                                      session_low=1.0,
                                      session_high=1.2)]),
        opinions)
    assert X["session_pos"].iloc[0] == pytest.approx(0.5)


# ── horizons / structure / friction ─────────────────────────

def test_agreement_same_frame_object_fakes_no_agreement():
    f = pd.DataFrame({"ens_up": [0.9], "ens_dn": [0.1]}, index=[0])
    assert H.agreement_directions({24: f, 72: f, 168: f}) == {}
    frames = {h: f.copy() for h in (24, 72, 168)}
    assert H.agreement_directions(frames) == {0: 1}
    assert H.agreement_directions(
        frames, threshold=EvilFloat(0.99, 0.5)) == {}
    assert H.effective_samples(EvilInt(10, 10000), 24) == 0
    assert H.cooldown_for(EvilInt(999, 360)) == \
        H.cooldown_for(0)


def test_ens_auc_duplicate_ensemble_rows_absent():
    r = H.HorizonResult(
        spec=H.spec_for(24), folds=1, oof_bars=100,
        labelled_bars=100, n_eff_labelled=4, n_eff_oof=4,
        base_rate_up=0.3, base_rate_dn=0.3,
        auc=pd.DataFrame({"direction": ["up", "up", "dn"],
                          "model": ["ensemble"] * 3,
                          "auc": [0.99, 0.40, 0.99]}),
        quality_up=pd.DataFrame(), quality_dn=pd.DataFrame(),
        calib_up={}, calib_dn={},
        standalone={0.5: {"book": {"return_pct": 10.0},
                          "shadow": {"avg_r": 1.0}}},
        control={"book_return_mean": 0.0,
                 "shadow_avg_r_mean": 0.0})
    assert np.isnan(r.ens_auc("up"))
    assert H.verdict_for(r).startswith("UNMEASURED")
    assert np.isnan(r.ens_auc(EvilStr("dn", "up")))


def test_structure_evil_direction_names_masked_dup_indices():
    with pytest.raises(ValueError):
        S.StructureScore(EvilStr("up", "dn"), [0])
    with pytest.raises(ValueError):
        S.StructureScore("dn", [0, 0])
    with pytest.raises(ValueError):
        S.StructureScore("dn", [EvilInt(0, 0)])
    names = [EvilStr("junk", "swing_range_pos_120"),
             "swing_range_pos_240", "swing_range_pos_480"]
    assert S.structure_member("dn", names) is None
    assert S.structure_member(
        "dn", list(S.SWING_RANGE_COLS)) is not None
    out = S.StructureScore("dn", [0]).predict_proba(
        np.ma.array([[0.9]], mask=[[1]]))
    assert out[0, 1] == 0.5  # masked read is no read: neutral


def test_friction_dup_times_both_labels_epsilon_masked():
    t = pd.Timestamp("2026-01-01")
    spreads = pd.Series([0.2], index=[t])
    out = F.measure_friction([t, t, t], [0.9] * 3, [0.1] * 3,
                             [1] * 3, [0] * 3, [10.0] * 3,
                             spreads, threshold=0.5)
    assert out["n_signals"] == 1  # one signal, not three
    out = F.measure_friction([t], [0.9], [0.1], [1], [1], [10.0],
                             spreads, threshold=0.5)
    assert out["n_signals"] == 0  # both races won: impossible
    out = F.measure_friction(
        [t], [0.9], [0.1], [1], [0], [10.0],
        pd.Series([1e-12], index=[t]), threshold=0.5)
    assert out["n_signals"] == 0  # epsilon spread: corrupt quote
    out = F.measure_friction(
        [t], np.ma.array([0.9], mask=[1]), [0.1], [1], [0],
        [10.0], spreads, threshold=0.5)
    assert out["n_fired"] == 0
    out = F.measure_friction([t], [0.9], [0.1], [1], [0], [10.0],
                             spreads,
                             threshold=EvilFloat(0.99, 0.5))
    assert out["n_fired"] == 0


def test_load_bar_spreads_respelled_duplicate_and_epsilon(tmp_path):
    p = tmp_path / "bars.csv"
    p.write_text(
        "time,spread\n"
        "2026-01-01T00:00:00+00:00,200\n"
        "2026-01-01 00:00,900\n"
        "2026-01-01 01:00,200\n"
        "2026-01-01 02:00,0.0000001\n")
    s = F.load_bar_spreads(p)
    # Conflicting respelled duplicate hour dropped whole;
    # epsilon spread row absent.
    assert len(s) == 1
    assert float(s.iloc[0]) == pytest.approx(0.2)


# ── composed rehearsal ──────────────────────────────────────

def test_composed_forged_foreign_future_no_live_ready():
    # Forged: one resolution duplicated 30x + lying ranks.
    blk = O.build_outlook(
        ranks={"24": {"up": EvilFloat(5, 95), "dn": 5.0}},
        close=EvilFloat(1.08, 4000), atr=1e-9,
        samples=[dict(_sample()) for _ in range(30)],
        h1=_frame(base=1.08),
        data_cutoff="2026-01-02 00:00:00",
        created="2026-01-02 00:00:00")
    ho = blk["horizons"]["24"]
    assert ho["direction"] is None
    assert ho["probabilities"]["state"] == "uncalibrated"
    assert ho["invalidation"] is None
    # Future: samples resolving after the cutoff never condition.
    future = _samples()
    for s in future:
        s["bar_time"] = "2027-01-01 00:00:00"
    blk2 = O.build_outlook(
        ranks={"24": {"up": 95.0, "dn": 5.0}}, close=4000.0,
        atr=10.0, samples=future, h1=None,
        data_cutoff="2026-06-01 00:00:00",
        created="2026-06-01 00:00:00")
    assert blk2["horizons"]["24"]["direction"] is None
    # Foreign series through the API scorer mints no rank line.
    eur = _frame(base=1.08)
    bundle = {"features": ["x"],
              "horizons": {24: {"models": {
                  "up": {"m": _Model()}, "dn": {"m": _Model()}}}},
              "ref_quantiles": {24: {"up": [0.5] * 101,
                                     "dn": [0.5] * 101}}}
    row = pd.DataFrame(
        {"x": [0.1]},
        index=[eur.index[-1] + pd.Timedelta(hours=1)])
    ranks, _note = M.score_last_row({"H1": eur}, bundle,
                                    X_row=row, stamp="open")
    assert ranks is None
