"""Forecast round10 slice C: compound/synonym/small-caps
fresh/verdict/shadow vocabulary, generator/set truncation,
callback TOCTOU, duplicate-identity provenance rotation,
boundary dressing, future-window headroom, secret dress in
reports/argv/status, writer-impossible artifact claims and
future/string-index tapes must mint no live forecast,
evidence vote, graduation, firm verdict, or alert.

Forecast stays honestly blocked: forged trained/fresh state
cannot promote it.  Honest controls beside every forgery
still pass.
"""
import copy

import numpy as np
import pandas as pd
import pytest

SECRET = "".join(  # noqa: FLY002 — runtime-assembled
    ["pass", "word", " is ", "hunter2xyz"])
SYNONYMS = ["is_live", "go_live", "approved", "cleared",
            "shadow_mode", "gate_passed", "ᴘᴀꜱꜱ", "verdict"]


def _journal(n=80, horizon=24):
    times = pd.date_range("2026-01-01", periods=n, freq="h",
                          tz="UTC")
    out = []
    for t in times:
        stamp = str(t)
        out.append({
            "type": "forecast", "bar_time": stamp,
            "generated_at": stamp, "close": 4000.0,
            "horizons": {str(horizon): {"up": 90, "dn": 10}},
            "outlook": {"horizons": {str(horizon): {
                "method": "band_conditional",
                "direction": "UP", "point_price": 4040.0,
                "deadband_pct": 0.1,
                "interval": {"low": 3960.0, "high": 4040.0,
                             "coverage": 0.8},
                "probabilities": {
                    "state": "calibrated", "n": 100,
                    "up": 0.8, "dn": 0.1,
                    "neutral": 0.1}}}}})
        out.append({
            "type": "forecast_reconciliation",
            "bar_time": stamp,
            "horizons": {str(horizon): {
                "ret_pct": 1.0, "run_up": 40.0,
                "run_dn": 0.0, "y_up": 1, "y_dn": 0}}})
    return out


# ── synonym / small-caps vocabulary ─────────────────────────────

def test_stated_synonym_and_smallcaps_extras_register_nothing():
    from goldenswing.forecast.trained import (
        stated_probabilities,
    )
    honest = {"horizons": {"24": {
        "method": "band", "deadband_pct": 0.1,
        "probabilities": {"state": "calibrated", "up": 0.7,
                          "dn": 0.2, "neutral": 0.1}}}}
    assert stated_probabilities(copy.deepcopy(honest))
    for extra in SYNONYMS:
        for where in ("ho", "prob", "shadow"):
            forged = copy.deepcopy(honest)
            ho = forged["horizons"]["24"]
            if where == "ho":
                ho[extra] = True
            elif where == "prob":
                ho["probabilities"][extra] = True
            else:
                ho["trained_shadow"] = {
                    "state": "shadow", "up": 0.7, "dn": 0.2,
                    "neutral": 0.1, "deadband_pct": 0.1,
                    extra: True}
            assert stated_probabilities(forged) == {}, (
                extra, where)


def test_mt5_rank_synonym_smallcaps_pair_no_alert():
    from goldenswing.forecast.mt5 import (
        ForecastRanks,
        notable,
    )
    honest = ForecastRanks(
        bar_time="2026-01-01", close=4000.0,
        ranks={24: {"up": 95, "dn": 5}}, horizons=(24,))
    assert notable(honest) == ("up", 24, 95.0)
    for extra in SYNONYMS + ["ᴜᴘ", "long", "up_rank"]:
        forged = ForecastRanks(
            bar_time="2026-01-01", close=4000.0,
            ranks={24: {"up": 95, "dn": 5, extra: 0}},
            horizons=(24,))
        assert notable(forged) is None, extra


def test_validation_synonym_extras_mint_no_rows_or_winner():
    from goldenswing.forecast.validation import (
        battery_summary,
        build_scored_rows,
    )
    rows, _ = build_scored_rows(_journal())
    assert len(rows) == 80 and rows[0]["probs"] is not None
    for extra in SYNONYMS:
        for where in ("rec", "ho", "prob", "outcome"):
            recs = _journal()
            for rec in recs:
                if where == "rec" and rec["type"] == "forecast":
                    rec[extra] = True
                elif where == "ho" and \
                        rec["type"] == "forecast":
                    rec["outlook"]["horizons"]["24"][extra] = True
                elif where == "prob" and \
                        rec["type"] == "forecast":
                    rec["outlook"]["horizons"]["24"][
                        "probabilities"][extra] = True
                elif where == "outcome" and \
                        rec["type"] != "forecast":
                    rec["horizons"]["24"][extra] = True
            rows, _ = build_scored_rows(recs)
            assert rows == [] or all(
                r["probs"] is None for r in rows), (extra, where)
    summary = battery_summary({
        "cells": {"24|f2-trained": {
            "horizon": 24, "method": "f2-trained",
            "verdict": {"state": "within_band", "firm": True,
                        "segment": "holdout", "n": 60,
                        "fails": [], "unmeasured": [],
                        "is_live": True}}},
        "head_to_head": {}, "overall": "report_ready",
        "journal_records": 100, "malformed_lines": 0,
        "coverage": {"scored_rows": 60, "forecast_bars": 60}})
    assert summary["horizons"]["24"]["winner"] == \
        "insufficient_data"


def test_fresh_select_live_synonym_verdict_no_live():
    from goldenswing.forecast.fresh_pipeline import select_live
    honest = {"expanding_all": {"verdict": {
        "live_allowed": True, "status": "live",
        "blockers": []}}}
    assert select_live(copy.deepcopy(honest)) == "expanding_all"
    for extra in SYNONYMS:
        forged = copy.deepcopy(honest)
        forged["expanding_all"]["verdict"][extra] = False
        assert select_live(forged) is None, extra
        forged = copy.deepcopy(honest)
        forged["expanding_all"][extra] = True
        assert select_live(forged) is None, extra


# ── generator / set truncation ──────────────────────────────────

def test_validation_generator_set_records_score_nothing():
    from goldenswing.forecast.validation import (
        build_scored_rows,
        validate,
    )
    assert len(build_scored_rows(_journal())[0]) == 80

    def gen():
        yield from _journal(10)
        raise RuntimeError("truncated")

    rows, _ = build_scored_rows(gen())
    assert rows == []
    result = validate(gen())
    assert result["overall"] == "insufficient_data"
    rows, _ = build_scored_rows({1, 2, 3})
    assert rows == []
    rows, _ = build_scored_rows(iter(_journal()))
    assert rows == []


def test_walkforward_labels_generator_materializes_set_refused():
    from goldenswing.forecast.labels import build_labels
    from goldenswing.forecast.walkforward import make_folds
    assert make_folds(100, np.ones(100, bool), 12,
                      initial_train=50, step=10)
    # Round12 deliberate gate (b79c stale half): a generator
    # mask states bar order and materializes once — the
    # same folds as the stored mask, pinned in
    # forecast12b.  A set/dict states no bar order and
    # stays refused.
    gen_folds = make_folds(
        100, (True for _ in range(100)), 12,
        initial_train=50, step=10)
    stored_folds = make_folds(
        100, np.ones(100, bool), 12,
        initial_train=50, step=10)
    assert [(f.train_idx.tolist(), f.test_idx.tolist())
            for f in gen_folds] == [
                (f.train_idx.tolist(), f.test_idx.tolist())
                for f in stored_folds]
    for known in [{True}, {i: True for i in range(100)}]:
        with pytest.raises(ValueError):
            make_folds(100, known, 12, initial_train=50,
                       step=10)
    idx = pd.date_range("2026-01-01", periods=30, freq="h",
                        tz="UTC")
    close = np.full(30, 4000.0)
    close[1] = 4080.0
    df = pd.DataFrame(
        {"open": close, "high": close * 1.001,
         "low": close * 0.999, "close": close}, index=idx)
    assert build_labels(df, np.full(30, 10.0),
                        horizon=24)["y_up"].notna().sum() == 6
    for atr in [(10.0 for _ in range(30)), {10.0}]:
        out = build_labels(df, atr, horizon=24)
        assert out["y_up"].notna().sum() == 0


# ── callback TOCTOU / BaseException ─────────────────────────────

def _fresh_tape(n=1400):
    idx = pd.date_range("2026-11-01", periods=n, freq="h",
                        tz="UTC")
    X = pd.DataFrame(
        {"f": np.where(np.arange(n) % 2, 1.0, -1.0)},
        index=idx)
    y = pd.Series((X["f"] > 0).astype(float), index=idx)
    return X, y


def test_fresh_callback_snapshot_and_interrupt_propagates():
    from goldenswing.forecast.fresh_pipeline import (
        evaluate_fresh,
    )
    X, y = _fresh_tape()
    n = len(X)
    atr, spread = np.full(n, 10.0), np.full(n, 0.1)
    regimes = pd.DataFrame(
        {"trend": np.ones(n, dtype=int),
         "vol": np.zeros(n, dtype=int)}, index=X.index)

    def mutating(Xv, yu, yd, mask, rows):
        # Closure flips every caller object mid-score; the
        # verdict must read the pre-score snapshot, and the
        # copies handed to the scorer are its to mutate.
        atr[:] = np.nan
        spread[:] = 999.0
        regimes.iloc[:] = 0
        X.iloc[:] = 0.0
        y.iloc[:] = 0.0
        Xv[:] = 0.0
        p = np.where(rows % 2, 0.95, 0.05)
        return p, 1.0 - p, p

    out = evaluate_fresh(X, y, 1.0 - y, atr, spread,
                         regimes=regimes,
                         fit_predict=mutating)
    assert out["live_allowed"] is True
    X, y = _fresh_tape()
    for exc in (KeyboardInterrupt, SystemExit):
        def raiser(Xv, yu, yd, mask, rows, _e=exc):
            raise _e()
        with pytest.raises(exc):
            evaluate_fresh(X, y, 1.0 - y, np.full(n, 10.0),
                           np.full(n, 0.1),
                           fit_predict=raiser)


def test_mt5_decide_snapshots_stamp_close_before_rank():
    from goldenswing.forecast.mt5 import MT5Forecaster

    class FlipRanks:
        horizons = (24, 72)
        bar_time = "2026-01-01 00:00:00+00:00"
        close = 4000.0

        def rank(self, horizon, direction):
            self.bar_time = SECRET
            self.close = 999999.0
            return 95.0 if direction == "up" else 5.0

    text, _note = MT5Forecaster(
        bundle_path="/tmp/bundle.joblib")._decide(FlipRanks())
    assert text is not None
    assert SECRET not in text
    assert "4,000.0" in text


# ── provenance rotation / truncation / future window ────────────

def test_book_provenance_rotation_truncation_future():
    from goldenswing.forecast.trained import ProbabilityBook
    probs = {"up": 0.7, "dn": 0.2, "neutral": 0.1}
    book = ProbabilityBook()
    # Rotating encodings of one instant are one resolution.
    for stamp in ("2026-01-01T00:00:00+00:00",
                  "2026-01-01 00:00:00Z", "2026/01/01",
                  "２０２６-０１-０１",
                  "2026-01-01T01:00:00+01:00"):
        book.add(12, "trained", probs, "up",
                 provenance=stamp)
    assert book.graduated(12)[1]["n"] == 1
    # A resolution whose window has not elapsed folds nothing,
    # even inside the old one-day headroom.
    now = pd.Timestamp.now(tz="UTC")
    future = ProbabilityBook()
    assert future.add(
        12, "trained", probs, "up",
        provenance=str(now - pd.Timedelta(hours=6))) is False
    assert future.add(
        12, "trained", probs, "up",
        provenance=str(now - pd.Timedelta(hours=13))) is True
    # Seen-set truncation must not resurrect the oldest
    # resolution: at the cap a new provenanced fold refuses
    # instead of evicting provenance.
    stamps = pd.date_range("2020-01-01", periods=4000,
                           freq="h", tz="UTC")
    seen = [f"{int(t.value)}|12|trained" for t in stamps]
    capped = ProbabilityBook({"horizons": {}, "seen": seen})
    assert capped.add(
        12, "trained", probs, "up",
        provenance=str(stamps[-1]
                       + pd.Timedelta(hours=1))) is False
    assert capped.add(
        12, "trained", probs, "up",
        provenance=str(stamps[0])) is False
    # Persisted seen beyond the cap is not truncated away.
    over = seen + [(f"{int(stamps[-1].value) + 3600 * 10**9}"
                    "|12|trained")]
    restored = ProbabilityBook({"horizons": {}, "seen": over})
    assert len(restored.data.get("seen", [])) == len(over)


def test_validation_future_window_outcome_no_rows():
    from goldenswing.forecast.validation import (
        build_scored_rows,
    )
    assert len(build_scored_rows(_journal())[0]) == 80
    # Bars 6h ago with a 24h horizon: the outcome window has
    # not elapsed, however complete the reconciliation.
    end = pd.Timestamp.now(tz="UTC").floor("h") \
        - pd.Timedelta(hours=6)
    times = pd.date_range(end=end, periods=60, freq="h")
    recs = []
    for t in times:
        stamp = str(t)
        recs.append({
            "type": "forecast", "bar_time": stamp,
            "generated_at": stamp, "close": 4000.0,
            "horizons": {"72": {"up": 90, "dn": 10}},
            "outlook": {"horizons": {"72": {
                "method": "band_conditional",
                "direction": "UP", "point_price": 4040.0,
                "deadband_pct": 0.1,
                "interval": {"low": 3960.0, "high": 4040.0,
                             "coverage": 0.8},
                "probabilities": {
                    "state": "calibrated", "n": 100,
                    "up": 0.8, "dn": 0.1,
                    "neutral": 0.1}}}}})
        recs.append({
            "type": "forecast_reconciliation",
            "bar_time": stamp,
            "horizons": {"72": {
                "ret_pct": 1.0, "run_up": 40.0,
                "run_dn": 0.0, "y_up": 1, "y_dn": 0}}})
    rows, _ = build_scored_rows(recs)
    assert rows == []


# ── future cap / future & string-index tapes ────────────────────

def test_fresh_future_headroom_and_label_tapes():
    from goldenswing.forecast.fresh_pipeline import (
        evaluate_fresh,
        regime_labels,
    )
    from goldenswing.forecast.labels import build_labels
    X, y = _fresh_tape()
    n = len(X)

    def perfect(Xv, yu, yd, mask, rows):
        p = (Xv[rows, 0] > 0) * 0.9 + 0.05
        return p, 1.0 - p, p

    assert evaluate_fresh(
        X, y, 1.0 - y, np.full(n, 10.0), np.full(n, 0.1),
        fit_predict=perfect)["live_allowed"] is True
    # Gap tape: train rows before the fresh start, then a
    # fresh run starting yesterday whose 168-bar block ends
    # ~6 days in the future — inside the old 7-day
    # headroom, still outcomes that have not happened.
    now = pd.Timestamp.now(tz="UTC").floor("h")
    train_idx = pd.date_range(
        end="2026-12-11 23:00", periods=1000, freq="h",
        tz="UTC")
    fresh_idx = pd.date_range(
        start=now - pd.Timedelta(days=1), periods=400,
        freq="h", tz="UTC")
    idx = train_idx.append(fresh_idx)
    Xf = pd.DataFrame(
        {"f": np.where(np.arange(len(idx)) % 2, 1.0, -1.0)},
        index=idx)
    yf = pd.Series((Xf["f"] > 0).astype(float), index=idx)
    out = evaluate_fresh(
        Xf, yf, 1.0 - yf, np.full(len(idx), 10.0),
        np.full(len(idx), 0.1), fit_predict=perfect)
    assert out["live_allowed"] is False
    # Labels: 2035 tape and string/period/timedelta indexes
    # mint nothing; the honest H1 tape still labels.
    def frame(idx):
        close = np.full(len(idx), 4000.0)
        close[1] = 4080.0
        return pd.DataFrame(
            {"open": close, "high": close * 1.001,
             "low": close * 0.999, "close": close}, index=idx)

    honest_idx = pd.date_range("2026-01-01", periods=30,
                               freq="h", tz="UTC")
    assert build_labels(
        frame(honest_idx), np.full(30, 10.0),
        horizon=24)["y_up"].notna().sum() == 6
    for idx in (
            pd.date_range("2035-01-01", periods=30, freq="h",
                          tz="UTC"),
            pd.Index([f"2026-01-{d:02d}"
                      for d in range(30, 0, -1)]),
            pd.period_range("2026-01-01", periods=30,
                            freq="h"),
            pd.timedelta_range(0, periods=30, freq="h")):
        out = build_labels(frame(idx), np.full(30, 10.0),
                           horizon=24)
        assert out["y_up"].notna().sum() == 0
    # Regime labels on a future tape are unknown, not trend.
    idx = pd.date_range("2035-01-01", periods=300, freq="h",
                        tz="UTC")
    regimes = regime_labels(
        pd.Series(np.linspace(4000, 4100, 300), index=idx),
        pd.Series(10.0, index=idx))
    assert regimes.iloc[-1].tolist() == [0, -1]


# ── secret dress: lookahead / render / status / argv ────────────

def test_lookahead_errors_never_echo_secret():
    from goldenswing.forecast.lookahead import check_cutoff
    check_cutoff([pd.Timestamp("2026-01-01", tz="UTC")],
                 "2026-01-02T00:00:00+00:00", what="input")
    for fn in (
            lambda: check_cutoff([SECRET], "2026-01-01",
                                 what="input"),
            lambda: check_cutoff([], SECRET, what="input"),
            lambda: check_cutoff(
                ["Basic " + SECRET], "2026-01-01",
                what="input")):
        with pytest.raises(ValueError) as caught:
            fn()
        assert SECRET not in str(caught.value)


def test_render_note_and_date_secret_never_render():
    from goldenswing.forecast.validation import (
        render_markdown,
        validate,
    )
    result = validate(_journal(200))
    assert "within" in render_markdown(
        copy.deepcopy(result)).lower() or \
        "band" in render_markdown(
            copy.deepcopy(result)).lower()
    for note in ("Measurement only " + SECRET,
                 "2026-01-01 " + SECRET):
        forged = copy.deepcopy(result)
        forged["note"] = note
        assert SECRET not in render_markdown(forged)
    forged = copy.deepcopy(result)
    forged["holdout_boundary"] = "2026-01-01 " + SECRET
    assert SECRET not in render_markdown(forged)


def test_mt5_status_secret_dress_cleaned():
    from goldenswing.forecast.mt5 import MT5Forecaster
    svc = MT5Forecaster(bundle_path="/tmp/" + SECRET
                        + "/bundle.joblib")
    svc._last_error = SECRET
    svc._train_result = (False, SECRET)
    status = svc.status_dict()
    assert SECRET not in str(status)


def test_scripts_cli_argv_secret_not_echoed(capsys):
    import importlib.util
    import sys
    for name in ("forecast", "forecast_horizons",
                 "forecast_fresh_gate",
                 "forecast_fresh_pipeline",
                 "train_forecast", "validate_forecast"):
        spec = importlib.util.spec_from_file_location(
            f"gs10c_{name}", f"scripts/{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        argv = sys.argv
        sys.argv = [f"{name}.py",
                    "--" + SECRET.replace(" ", "-")]
        try:
            with pytest.raises(SystemExit):
                mod.main(None)
        finally:
            sys.argv = argv
        captured = capsys.readouterr()
        assert "hunter2xyz" not in captured.err, name
        assert "hunter2xyz" not in captured.out, name


def test_scripts_cadence_boundary_refused():
    import importlib.util
    for name in ("forecast_fresh_gate",
                 "forecast_fresh_pipeline"):
        spec = importlib.util.spec_from_file_location(
            f"gs10c_cad_{name}", f"scripts/{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for minutes, ok in ((54, False), (55, True),
                            (60, True), (66, False)):
            idx = pd.date_range(
                "2026-01-01", periods=50,
                freq=f"{minutes}min", tz="UTC")
            frame = pd.DataFrame({"close": 4000.0}, index=idx)
            if ok:
                mod._check_cadence(frame, "H1", "x")
            else:
                with pytest.raises(ValueError):
                    mod._check_cadence(frame, "H1", "x")


# ── boundary dressing in print ──────────────────────────────────

def test_boundary_print_never_dresses_past_limit():
    from goldenswing.forecast.mt5 import (
        ForecastRanks,
        format_forecast_alert,
        notable,
    )
    ranks = ForecastRanks(
        bar_time="2026-01-01", close=4000.0,
        ranks={24: {"up": 79.6, "dn": 5},
               72: {"up": 79.6, "dn": 5}},
        horizons=(24, 72))
    assert notable(ranks) is None
    text = format_forecast_alert(ranks)
    assert "up 80" not in text
    assert "79.6" in text or "up 79" in text
    from goldenswing.forecast.run import (
        ForecastRun,
        build_report,
    )
    empty = pd.DataFrame()
    run = ForecastRun(
        bars=100, start="2026-01-01", end="2026-01-02",
        oof_bars=50, oof_start_bar=0, base_rate_up=0.2,
        base_rate_dn=0.2,
        auc=pd.DataFrame([{"direction": "up",
                           "model": "gbm", "auc": 0.99996,
                           "n": 50}]),
        quality_up=empty, quality_dn=empty, calib_up=empty,
        calib_dn=empty, gate={}, standalone={})
    report = build_report(run)
    assert "1.0000" not in report
    assert "0.9999" in report


# ── artifact writer-impossible calibration claim ────────────────

class _Model:
    classes_ = np.array([0, 1, 2])

    def predict_proba(self, X):
        return np.tile([0.2, 0.3, 0.5], (len(X), 1))

    def predict(self, X):
        return np.zeros(len(X))


def _artifact(**over):
    art = {"version": "f2-trained-v1",
           "feature_set": "mtf-v3", "symbol": "XAUUSD",
           "features": ["a"],
           "trained_through": "2026-01-01T00:00:00+00:00",
           "trained_at": "2026-01-02T00:00:00+00:00",
           "horizons": {24: {"dir_model": _Model(),
                             "deadband_pct": 0.1}}}
    art.update(over)
    return art


def test_artifact_calibrated_without_calibrators_refused():
    from goldenswing.forecast.trained import (
        _validate_artifact,
    )
    assert _validate_artifact(_artifact())[0] is True
    art = _artifact()
    art["horizons"][24]["calibration"] = {
        "status": "calibrated", "reason": None, "oof_n": 100,
        "dir_calibrated": True,
        "deadband_oof": "per-fold train-only",
        "barrier_calibrated": {"up": False, "dn": False}}
    # No dir_calibrators exist: the writer never states
    # calibrated over absent isotonic fits.
    assert _validate_artifact(art)[0] is False
    art["horizons"][24]["dir_calibrators"] = {
        "up": None, "dn": None, "neutral": None}
    assert _validate_artifact(art)[0] is False


def test_predict_callback_flipping_artifact_states_nothing(
        tmp_path):

    from goldenswing.forecast.trained import (
        _Q_HI,
        _Q_LO,
        TrainedOutlook,
    )
    art = _artifact()
    entry = art["horizons"][24]
    entry.update({
        "n_train": 1000, "oof_n": 100,
        "base_rates": {"up": 0.2, "dn": 0.3,
                       "neutral": 0.5},
        "dir_calibrators": {name: _Model()
                            for name in
                            ("up", "dn", "neutral")},
        "quantiles": {_Q_LO: _Model(), 0.5: _Model(),
                      _Q_HI: _Model()},
        "exc_models": {"up": _Model(), "dn": _Model()},
        "calibration": {
            "status": "calibrated", "reason": None,
            "oof_n": 100, "dir_calibrated": True,
            "deadband_oof": "per-fold train-only",
            "barrier_calibrated": {"up": False,
                                   "dn": False}}})

    class FlipModel(_Model):
        def predict_proba(self, X):
            art["trained_at"] = SECRET
            entry["deadband_pct"] = 9.9
            return np.tile([0.2, 0.3, 0.5], (len(X), 1))

    entry["dir_model"] = FlipModel()
    svc = TrainedOutlook(tmp_path / "artifact.joblib")
    svc.artifact = lambda: (art, "loaded")
    row = pd.DataFrame({"a": [1.0]})
    out = svc.predict({}, close=4000.0, atr=10.0, X_row=row)
    assert SECRET not in str(out)


# ── composed ────────────────────────────────────────────────────

def test_composed_forgeries_cannot_promote():
    from goldenswing.forecast.fresh_pipeline import (
        fresh_gate_live,
        select_live,
    )
    from goldenswing.forecast.trained import (
        ProbabilityBook,
        stated_probabilities,
    )
    from goldenswing.forecast.validation import (
        battery_summary,
        build_scored_rows,
    )
    # Synonym-dressed journal + synonym verdict + rotating
    # provenance copies of one resolution: no rows, no
    # winner, no live variant, graduation n stays one.
    recs = _journal(200)
    for rec in recs:
        if rec["type"] == "forecast":
            rec["is_live"] = True
    rows, _ = build_scored_rows(recs)
    assert rows == []
    assert select_live({"expanding_all": {"verdict": {
        "live_allowed": True, "status": "live",
        "blockers": [], "approved": True}}}) is None
    assert fresh_gate_live({
        "live_allowed": True, "status": "live",
        "live_variant": "expanding_all",
        "approved": True}) is False
    book = ProbabilityBook()
    probs = {"up": 0.7, "dn": 0.2, "neutral": 0.1}
    for stamp in ("2026-01-01", "2026/01/01",
                  "２０２６-０１-０１"):
        book.add(24, "trained", probs, "up",
                 provenance=stamp)
    ok, info = book.graduated(24)
    assert ok is False and info["n"] == 1
    assert stated_probabilities({"horizons": {"24": {
        "method": "band", "deadband_pct": 0.1,
        "approved": True,
        "probabilities": {"state": "calibrated",
                          "up": 0.7, "dn": 0.2,
                          "neutral": 0.1}}}}) == {}
    summary = battery_summary({
        "cells": {"24|f2-trained": {
            "horizon": 24, "method": "f2-trained",
            "verdict": {"state": "within_band", "firm": True,
                        "segment": "holdout", "n": 60,
                        "fails": [], "unmeasured": [],
                        "ᴘᴀꜱꜱ": True}}},
        "head_to_head": {}, "overall": "report_ready",
        "journal_records": 100, "malformed_lines": 0,
        "coverage": {"scored_rows": 60,
                     "forecast_bars": 60}})
    assert summary["horizons"]["24"]["winner"] == \
        "insufficient_data"
    # Honest journal still scores.
    assert len(build_scored_rows(_journal())[0]) == 80
