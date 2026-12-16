"""Forecast round5 slice C: degenerate/forged/junk, fail-closed.

Future/duplicate resolved samples, bool/string coercion at every
seam, tie-fabricated direction, proba rows that are not
distributions, duplicate bundle keys, thin quantiles, corrupt
bars in the composed path, and symlink/FIFO write-through
(scratch only) must mint no forecast, rank, label, or alert.
"""
import os
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

CLOSE = 4000.0


def _frame(n=60, start="2026-01-01", base=CLOSE):
    idx = pd.date_range(start, periods=n, freq="h", tz="UTC")
    close = base + np.sin(np.arange(n) / 7.0) * 5
    return pd.DataFrame(
        {"open": close, "high": close + 4.0, "low": close - 4.0,
         "close": close}, index=idx)


def _samples(n=40, bar_time=None):
    out = []
    for i in range(n):
        s = {"horizon": 24, "up": 85.0, "dn": 10.0,
             "ret_pct": 0.8 + (0.1 if i % 2 else -0.1),
             "run_up": 60.0, "run_dn": 25.0, "y_up": 1, "y_dn": 0}
        if bar_time is not None:
            s["bar_time"] = bar_time
        out.append(s)
    return out


class _Model:
    classes_ = np.array([0, 1])

    def __init__(self, p=0.9, row=None):
        self.p, self.row = p, row

    def predict_proba(self, X):
        if self.row is not None:
            return np.tile(self.row, (len(X), 1))
        return np.tile([1.0 - self.p, self.p], (len(X), 1))


def _bundle(**over):
    b = {"version": "forecast-bundle-v3", "symbol": "XAUUSD",
         "features": ["a"], "feature_set": "mtf-v3",
         "models": {"up": {"m": _Model()}, "dn": {"m": _Model(0.1)}},
         "horizons": {h: {"models": {"up": {"m": _Model()},
                                     "dn": {"m": _Model(0.1)}}}
                      for h in (12, 24, 72, 168, 360)},
         "trained_through": "2026-01-01T00:00:00+00:00",
         "trained_at": "2026-01-02T00:00:00+00:00",
         "ref_quantiles": {
             h: {"up": list(np.linspace(0, 1, 101)),
                 "dn": list(np.linspace(0, 1, 101))}
             for h in (12, 24, 72, 168, 360)}}
    b.update(over)
    return b


# ── scalar / label / friction coercion ──────────────────────────

def test_fin_zero_d_bool_string_array_absent():
    from goldenswing.forecast._guard import fin
    assert fin(np.array(True)) is None
    assert fin(np.array("0.9")) is None
    assert fin(np.array(0.9)) == 0.9


def test_labels_bool_string_atr_mints_no_label():
    from goldenswing.forecast.labels import build_labels
    df = _frame(10)
    for atr in ([True] * 10, ["5"] * 10, np.array([True] * 10)):
        out = build_labels(df, atr, horizon=2)
        assert out["y_up"].isna().all() and out["y_dn"].isna().all()
    assert build_labels(df, np.full(10, 5.0), horizon=2)[
        "y_up"].notna().any()


def test_friction_tie_and_coerced_inputs_dropped():
    from goldenswing.forecast.friction import measure_friction
    idx = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    spreads = pd.Series([0.2, 0.2, 0.2], index=idx)
    # Tie at/above threshold: no dominant direction was stated.
    out = measure_friction(list(idx[:1]), [0.9], [0.9], [1], [0],
                           [10.0], spreads, threshold=0.5)
    assert out["n_signals"] == 0 and out["hit_rate"] is None
    # Bool ATR / string spread / zero spread are absent coverage.
    out = measure_friction(
        list(idx), [0.9] * 3, [0.1] * 3, [1] * 3, [0] * 3,
        [True, 10.0, 10.0],
        pd.Series(["0.001", 0.0, 0.2], index=idx), threshold=0.5)
    assert out["n_signals"] == 1 and out["n_dropped_no_coverage"] == 2


def test_load_bar_spreads_conflicting_duplicate_and_fifo(tmp_path):
    from goldenswing.forecast.friction import load_bar_spreads
    p = tmp_path / "bars.csv"
    p.write_text("time,spread\n2026-01-01 00:00,200\n"
                 "2026-01-01 00:00,900\n2026-01-01 01:00,200\n"
                 "2026-01-01 02:00,0\n")
    s = load_bar_spreads(p)
    assert len(s) == 1 and float(s.iloc[0]) == pytest.approx(0.2)
    fifo = tmp_path / "fifo.csv"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        load_bar_spreads(fifo)


# ── structure / features ────────────────────────────────────────

def test_structure_bool_string_matrix_is_neutral():
    from goldenswing.forecast.structure import (
        ChopScore,
        StructureScore,
        structure_member,
    )
    out = StructureScore("dn", [0]).predict_proba([[True], ["0.9"]])
    assert out[:, 1].tolist() == [0.5, 0.5]
    out = ChopScore("dn", [0, 1]).predict_proba(
        np.array([[True, 0.1]], dtype=object))
    assert out[0, 1] == 0.5
    assert structure_member(
        "dn", "swing_range_pos_120 swing_range_pos_240") is None


def test_structure_duplicate_or_nat_index_refused():
    from goldenswing.forecast.structure import build_structure_features
    df = _frame(10)
    with pytest.raises(ValueError):
        build_structure_features(pd.concat([df, df.iloc[[0]]]))
    bad = df.copy()
    bad.index = pd.DatetimeIndex([pd.NaT] + list(df.index[1:]))
    with pytest.raises(ValueError):
        build_structure_features(bad)


def test_features_junk_pools_and_events_no_crash():
    from goldenswing.forecast.features import build_feature_frame
    state = NS(
        bias=1, trend="up", structure_event_age=1,
        last_structure_event=["junk"], trend_since=0, sweep_age=1,
        last_sweep=42, pools_above=42, pools_below="junk",
        close=CLOSE, atr=8.0, bull_disp_3=0, bear_disp_3=0,
        bull_disp_age=1, bear_disp_age=1, active_fvgs=[], active_obs=[],
        eq_position=0.5, zone="premium", range_high=4100.0,
        range_low=3900.0, atr_percentile=50.0, vol_regime="normal",
        momentum=0.1, body_ratio=0.1, daily_bias=1, daily_trend="up",
        session="asia", killzone=False, session_high=4050.0,
        session_low=3950.0, features=None)
    opinions = pd.DataFrame({"det_score": [50.0], "det_dir": [1],
                             "det_sweep": [0.0]})
    X = build_feature_frame([state], opinions)
    assert X["pool_above_atr"].iloc[0] == 6.0
    assert X["last_event_dir"].iloc[0] == 0.0
    assert X["sweep_dir"].iloc[0] == 0.0


# ── horizons ────────────────────────────────────────────────────

def test_calibration_summary_coerced_or_impossible_absent():
    from goldenswing.forecast.horizons import calibration_summary
    for cal in (
            pd.DataFrame({"n": [True, 10], "mean_pred": [0.1, 0.9],
                          "empirical": [0.1, 0.8]}),
            pd.DataFrame({"n": [10, 10], "mean_pred": ["0.1", "0.9"],
                          "empirical": [0.1, 0.8]}),
            pd.DataFrame({"n": [10, 10], "mean_pred": [0.1, 5.0],
                          "empirical": [0.1, -2.0]}),
            "junk", None):
        out = calibration_summary(cal)
        assert np.isnan(out["mae"]) and np.isnan(out["bottom_emp"])
    good = pd.DataFrame({"n": [10, 10], "mean_pred": [0.9, 0.1],
                         "empirical": [0.8, 0.2]})
    out = calibration_summary(good)  # bottom = lowest pred decile
    assert out["bottom_emp"] == 0.2 and out["top_emp"] == 0.8
    assert out["pred_spread"] == pytest.approx(0.8)


def test_agreement_threshold_zero_and_junk_index_no_direction():
    from goldenswing.forecast.horizons import agreement_directions
    def frames(index, up=0.9, dn=0.1):
        return {h: pd.DataFrame({"ens_up": [up], "ens_dn": [dn]},
                                index=index)
                for h in (24, 72, 168)}
    assert agreement_directions(frames([5])) == {5: 1}
    assert agreement_directions(frames([5], 0.1, 0.0),
                                threshold=0.0) == {}
    for idx in ([True], [1.9], ["5"], [-1]):
        assert agreement_directions(frames(idx)) == {}
    assert agreement_directions({}, horizons=()) == {}
    assert agreement_directions(frames([5]), horizons=(24, 24, 72)) == {}


# ── api / trading ───────────────────────────────────────────────

def _junk_state():
    return NS(
        bias=1, trend="up", structure_event_age=1,
        last_structure_event=None, trend_since=0, sweep_age=1,
        last_sweep=None, pools_above=[], pools_below=[],
        close=CLOSE, atr=8.0, bull_disp_3=0, bear_disp_3=0,
        bull_disp_age=1, bear_disp_age=1, active_fvgs=[], active_obs=[],
        eq_position=0.5, zone="premium", range_high=4100.0,
        range_low=3900.0, atr_percentile=50.0, vol_regime="normal",
        momentum=0.1, body_ratio=0.1, daily_bias=1, daily_trend="up",
        session="asia", killzone=False, session_high=4050.0,
        session_low=3950.0, features=None)


def test_api_unregistered_horizon_and_non_distribution_refused():
    from goldenswing.forecast.api import MultiHorizonScorer
    states = [_junk_state() for _ in range(4)]
    bundle = {"features": ["bias"],
              "horizons": {999999: {"models": {
                  "up": {"m": _Model()}, "dn": {"m": _Model()}}}}}
    with pytest.raises(ValueError):
        MultiHorizonScorer(bundle, states)
    # Rows summing to 1.98 are not probabilities; a crashing model
    # is absent, not a crash of the whole scorer.
    class Boom:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            raise RuntimeError("boom")
    bundle = {"features": ["bias"], "horizons": {24: {"models": {
        "up": {"bad": _Model(row=[0.99, 0.99]), "boom": Boom()},
        "dn": {"m": _Model(0.1)}}}}}
    scorer = MultiHorizonScorer(bundle, states)
    assert np.isnan(scorer.table().scores[24].prob_up).all()


def test_standalone_corrupt_bar_no_alert():
    from goldenswing.forecast.trading import standalone_alerts
    df = _frame(5)
    df.loc[df.index[2], ["high", "low"]] = [3900.0, 4100.0]
    probs = pd.DataFrame({"ens_up": [0.9] * 5, "ens_dn": [0.1] * 5})
    sigs = standalone_alerts(df, probs, np.full(5, 10.0), 0.5,
                             cooldown=1)
    assert [s.index for s in sigs] == [0, 1, 3, 4]
    dup = pd.concat([df, df.iloc[[0]]])
    assert standalone_alerts(
        dup, pd.DataFrame({"ens_up": [0.9] * 6,
                           "ens_dn": [0.1] * 6}),
        np.full(6, 10.0), 0.5, cooldown=1) == []


# ── mtf bundle / scoring ────────────────────────────────────────

def test_validate_bundle_thin_quantiles_and_dup_keys_refused():
    from goldenswing.forecast.mtf import _validate_bundle
    assert _validate_bundle(_bundle())[0] is True
    thin = _bundle()
    thin["ref_quantiles"][24]["up"] = [0.0, 1.0]
    assert _validate_bundle(thin)[0] is False
    dup = _bundle()
    dup["horizons"]["24"] = dup["horizons"][24]
    assert _validate_bundle(dup)[0] is False
    extra = _bundle()
    extra["horizons"][999] = extra["horizons"][24]
    assert _validate_bundle(extra)[0] is False


def test_calibrated_probs_non_distribution_and_junk_calibrator():
    from goldenswing.forecast.mtf import calibrated_probs
    fitted = {"models": {"up": {"m": _Model(row=[0.99, 0.99])}}}
    assert np.isnan(calibrated_probs(fitted, "up", np.zeros((2, 1)))).all()
    fitted = {"models": {"up": {"m": _Model()}},
              "calibrators": {"up": object()}}
    # Junk calibrator: absent, never the raw prob dressed calibrated.
    assert np.isnan(calibrated_probs(fitted, "up", np.zeros((2, 1)))).all()


def test_score_last_row_corrupt_last_bar_supplied_row_refused():
    from goldenswing.forecast.mtf import score_last_row
    df = _frame(80)
    df.loc[df.index[-1], ["high", "low"]] = [3900.0, 4100.0]
    row = pd.DataFrame({"a": [1.0]}, index=[df.index[-1]])
    ranks, note = score_last_row({"H1": df}, _bundle(), X_row=row,
                                 stamp="close")
    assert ranks is None and "corrupt" in note


# ── mt5 surface ─────────────────────────────────────────────────

def test_mt5_notable_threshold_zero_tie_and_headline_junk():
    from goldenswing.forecast.mt5 import ForecastRanks, format_forecast_alert, notable
    r = ForecastRanks(bar_time="2026-01-01", close=CLOSE,
                      ranks={24: {"up": 90.0, "dn": 90.0},
                             72: {"up": 10.0, "dn": 10.0}},
                      horizons=(24, 72))
    assert notable(r, threshold=0) is None
    assert notable(r) is None  # exact tie states no direction
    text = format_forecast_alert(r, headline=("sideways", "x", "y"))
    assert "sideways" not in text and "no gating rank" in text
    bad = ForecastRanks(bar_time="t\nINJECTED", close=-5.0,
                        ranks={24: {"up": 95.0, "dn": 1.0}},
                        horizons=(24, "junk", 999))
    text = format_forecast_alert(bad)
    assert "INJECTED" not in text and "-5" not in text
    assert "999b" not in text


def test_mt5_status_junk_meta_no_crash(tmp_path):
    from goldenswing.forecast.mt5 import ForecastRanks, MT5Forecaster
    fc = MT5Forecaster(bundle_path=tmp_path / "missing.joblib")
    fc._bundle = {"horizons": "junk", "version": "v"}
    fc._bundle_mtime = None
    fc._last_evaluation = ("t", ForecastRanks(
        bar_time="t", close=CLOSE, ranks={}, horizons=(24,)))
    # _load_bundle will report missing; status must still render.
    st = fc.status_dict(h1_bars=True)
    assert st["ready"] is False and st["h1_bars"] is None


# ── outlook: future/duplicate samples, tie, rendering ──────────

def test_outlook_future_samples_never_condition():
    from goldenswing.forecast.outlook import build_outlook
    out = build_outlook(
        ranks={"24": {"up": 85.0, "dn": 10.0}}, close=CLOSE, atr=10.0,
        samples=_samples(bar_time="2027-01-01T00:00:00+00:00"),
        h1=None, created="2026-06-01T00:00:00+00:00",
        data_cutoff="2026-06-01T00:00:00+00:00")
    ho = out["horizons"]["24"]
    assert ho["direction"] is None
    assert ho["probabilities"]["state"] == "uncalibrated"


def test_outlook_tie_ranks_and_unregistered_horizon():
    from goldenswing.forecast.outlook import build_outlook
    out = build_outlook(
        ranks={"24": {"up": 50.0, "dn": 50.0},
               "999999": {"up": 99.0, "dn": 1.0}},
        close=CLOSE, atr=10.0, samples=_samples(), h1=None)
    assert set(out["horizons"]) == {"24"}
    assert out["horizons"]["24"]["direction"] is None


def test_outlook_cutoff_non_datetime_h1_and_unproven_trained():
    from goldenswing.forecast.outlook import build_outlook
    h1 = _frame(300)
    h1.index = pd.RangeIndex(len(h1))  # cutoff cannot be enforced
    trained = {"version": "v", "trained_through": "not-a-date",
               "horizons": {"24": {"graduated": True, "fields": {}}}}
    out = build_outlook(
        ranks={"24": {"up": 85.0, "dn": 10.0}}, close=CLOSE, atr=10.0,
        samples=[], h1=h1, trained=trained,
        created="2026-06-01T00:00:00+00:00",
        data_cutoff="2026-06-01T00:00:00+00:00")
    assert out["horizons"]["24"]["direction"] is None
    assert out["horizons"]["24"].get("trained") is None


def test_forward_outcomes_shuffled_or_duplicate_index_absent():
    from goldenswing.forecast.outlook import forward_outcomes
    df = _frame(20)
    assert len(forward_outcomes(df, 2)["ret_pct"]) > 0
    assert len(forward_outcomes(df.iloc[::-1], 2)["ret_pct"]) == 0
    dup = pd.concat([df, df.iloc[[0]]])
    assert len(forward_outcomes(dup, 2)["ret_pct"]) == 0


def test_outlook_rendering_junk_no_crash_no_fabrication():
    from goldenswing.forecast.outlook import _ranks_aux_line, horizon_line, render_card
    line = horizon_line("1d", {
        "direction": "UP", "point_price": "4040",
        "interval": {"low": None, "high": 4100, "coverage": "0.8"},
        "expected_move_usd": 40, "expected_move_pct": 1,
        "fav_excursion_usd": 60, "adv_excursion_usd": 25,
        "probabilities": {"state": "calibrated", "up": 0.6,
                          "dn": 0.25, "neutral": 0.15,
                          "large_up": 0.3, "large_dn": None, "n": 80}})
    assert "unavailable" in line
    assert "999" not in _ranks_aux_line(
        {"24": {"up": 999, "dn": -5}, "x": {"up": 1, "dn": 2}})
    card = render_card(close="4000", bar_time="t\nINJECTED",
                       outlook={"horizons": {"x": {"direction": "UP"}},
                                "method": "m\nINJECTED"},
                       ranks={"24": {"up": 90, "dn": 10}},
                       headline=("up", 24, "95"))
    assert "INJECTED" not in card


# ── trained ─────────────────────────────────────────────────────

def test_trained_bool_proba_and_junk_calibrator_absent():
    from goldenswing.forecast.trained import TrainedOutlook

    class BoolM:
        classes_ = np.array([0, 1, 2])

        def predict_proba(self, X):
            return np.array([[True, False, False]])

    class Iso:
        def predict(self, x):
            return np.array([x[0]])

    svc = TrainedOutlook.__new__(TrainedOutlook)
    entry = {"dir_model": BoolM(),
             "dir_calibrators": {c: Iso() for c in
                                 ("dn", "neutral", "up")}}
    assert svc._calibrated_probs(entry, np.zeros((1, 1)))[0] is None
    entry["dir_model"] = _Model(row=[0.2, 0.3, 0.5])
    entry["dir_model"].classes_ = np.array([0, 1, 2])
    entry["dir_calibrators"] = {c: "junk" for c in
                                ("dn", "neutral", "up")}
    assert svc._calibrated_probs(entry, np.zeros((1, 1)))[0] is None


def test_trained_validate_junk_slots_and_dup_horizon():
    from goldenswing.forecast.trained import _validate_artifact
    art = {"version": "f2-trained-v1", "feature_set": "mtf-v3",
           "symbol": "XAUUSD", "features": ["a"],
           "trained_through": "2026-01-01T00:00:00+00:00",
           "trained_at": "2026-01-02T00:00:00+00:00",
           "horizons": {24: {"dir_model": _Model(),
                             "dir_calibrators": {"up": "junk"},
                             "deadband_pct": "x", "n_train": True}}}
    assert _validate_artifact(art)[0] is False
    art["horizons"][24] = {"dir_model": _Model()}
    art["horizons"]["24"] = {"dir_model": _Model()}
    assert _validate_artifact(art)[0] is False


def test_direction_class_impossible_return_and_negative_deadband():
    from goldenswing.forecast.trained import direction_class
    assert direction_class(-150.0, 0.1) is None
    assert direction_class(1.0, -0.5) is None
    assert direction_class(1.0, 0.5) == "up"


def test_isotonic_non_binary_outcomes_refused():
    from goldenswing.forecast.trained import _fit_isotonic
    scores = np.linspace(0, 1, 200)
    assert _fit_isotonic(scores, np.full(200, 2.0)) is None
    assert _fit_isotonic(np.full(200, True),
                         np.tile([0.0, 1.0], 100)) is None


# ── write-through (scratch only) ────────────────────────────────

def test_atomic_write_tmp_symlink_and_fifo_refused(tmp_path):
    from goldenswing.forecast._guard import atomic_write_text
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    out = tmp_path / "report.md"
    (tmp_path / "report.md.tmp").symlink_to(victim)
    atomic_write_text(out, "new report")
    assert victim.read_text() == "keep"
    assert out.read_text() == "new report"
    fifo = tmp_path / "fifo.md"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        atomic_write_text(fifo, "x")
    link = tmp_path / "link.md"
    link.symlink_to(victim)
    with pytest.raises((ValueError, OSError)):
        atomic_write_text(link, "x")
    assert victim.read_text() == "keep"


def test_scripts_fifo_out_refused_without_blocking(tmp_path):
    import forecast as forecast_script
    import forecast_horizons as horizons_script
    fifo = tmp_path / "out.md"
    os.mkfifo(fifo)
    assert forecast_script.main(["--out", str(fifo)]) == 2
    assert horizons_script.main(["--out", str(fifo)]) == 2


def test_train_forecast_validate_and_save_fifo(tmp_path):
    import train_forecast as tf
    with pytest.raises(ValueError):
        tf._validate_features(np.array([[True, False]]),
                              np.array([1.0]))
    with pytest.raises(ValueError):
        tf._validate_features(np.array([["1", "2"]]),
                              np.array([True]))
    fifo = tmp_path / "bundle.joblib"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        tf._save_bundle({"x": 1}, fifo)


def test_bundle_load_fifo_is_absent_not_blocking(tmp_path):
    from goldenswing.forecast.api import MultiHorizonScorer
    from goldenswing.forecast.trained import TrainedOutlook
    fifo = tmp_path / "bundle.joblib"
    os.mkfifo(fifo)
    scorer, _reason = MultiHorizonScorer.try_load(fifo, [])
    assert scorer is None
    assert TrainedOutlook(fifo).artifact()[0] is None


# ── composed rehearsal: corrupt bars mint no forecast ──────────

def test_composed_corrupt_bars_no_fabricated_forecast():
    from goldenswing.forecast.mtf import score_last_row
    from goldenswing.forecast.outlook import build_outlook
    from goldenswing.forecast.trading import standalone_alerts
    df = _frame(120)
    # Corrupt the tail: inverted bars, inf close, future stamp dup.
    df.loc[df.index[-3:], ["high", "low"]] = [3900.0, 4100.0]
    df.loc[df.index[-1], "close"] = np.inf
    ranks, _note = score_last_row({"H1": df}, _bundle(), stamp="close")
    assert ranks is None
    out = build_outlook(
        ranks={"24": {"up": 99.0, "dn": 1.0}}, close=float("inf"),
        atr=float("nan"), samples=_samples(
            bar_time="2027-01-01T00:00:00+00:00"),
        h1=df, created="2026-06-01T00:00:00+00:00",
        data_cutoff="2026-06-01T00:00:00+00:00")
    assert out["horizons"]["24"]["direction"] is None
    probs = pd.DataFrame({"ens_up": [0.99] * len(df),
                          "ens_dn": [0.01] * len(df)})
    sigs = standalone_alerts(df, probs, np.full(len(df), 10.0), 0.5,
                             cooldown=1)
    assert all(s.index < len(df) - 3 for s in sigs)
