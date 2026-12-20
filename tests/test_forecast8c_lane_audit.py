"""Forecast round8 slice C: distinct copies of one resolution
(dense/shifted journal bars, provenance-less book folds),
the validate-journal path swap seam, secret/respelled extras
in a PASS payload, huge stated deadbands, dense tapes in
labels/trading/gate-measure, mutating ranks flipping an
alert, and impossible report values must mint no live
forecast, evidence vote, graduation, firm verdict, or alert.

Forecast stays honestly blocked: forged trained/fresh state
cannot promote it to live or to an evidence vote.
"""
import copy
import os
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

SECRET = "SECRET_TOKEN_8c_do_not_leak"


def _honest_gate():
    measured = {
        "out_of_sample": {"n_holdout": 168, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.68}] * 3,
                      "pooled_auc": 0.69}}
    gates = {name: {"verdict": "PASS", "detail": "ok",
                    "measured": measured[name]}
             for name in measured}
    live_entry = {
        "n_scored": 168, "abstained": 0,
        "fit_failures": 0, "auc_up": 0.70, "auc_dn": 0.68,
        "ece_up": 0.03, "fired": 40, "hit_rate": 0.65,
        "verdict": {"live_allowed": True, "status": "live",
                    "blockers": [], "gates": gates}}
    blocked_entry = {
        "n_scored": 168, "abstained": 0,
        "fit_failures": 0, "auc_up": 0.50, "auc_dn": 0.50,
        "ece_up": 0.20, "fired": 0, "hit_rate": None,
        "verdict": {"live_allowed": False, "status": "blocked",
                    "blockers": ["out_of_sample"], "gates": {}}}
    return {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "blocks_evaluated": 1,
            "fresh_rows_graded": 168,
            "variants": {
                "expanding_all": live_entry,
                "trend_matched": blocked_entry,
                "vol_matched": copy.deepcopy(blocked_entry),
                "trend_vol_matched": copy.deepcopy(
                    blocked_entry)}}


def _journal_records(n, freq):
    times = pd.date_range("2026-01-01", periods=n, freq=freq,
                          tz="UTC")
    out = []
    for t in times:
        stamp = str(t)
        out.append({
            "type": "forecast", "bar_time": stamp,
            "generated_at": stamp, "close": 4000.0,
            "horizons": {"24": {"up": 90, "dn": 10}},
            "outlook": {"horizons": {"24": {
                "method": "band_conditional",
                "direction": "UP", "point_price": 4040.0,
                "deadband_pct": 0.1,
                "interval": {"low": 3960.0, "high": 4040.0,
                             "coverage": 0.8},
                "probabilities": {
                    "state": "calibrated", "n": 100,
                    "up": 0.8, "dn": 0.1, "neutral": 0.1,
                    "large_up": 0.8, "large_dn": 0.1}}}}})
        out.append({
            "type": "forecast_reconciliation",
            "bar_time": stamp,
            "horizons": {"24": {
                "ret_pct": 1.0, "run_up": 40.0,
                "run_dn": 0.0, "y_up": 1, "y_dn": 0}}})
    return out


# ── distinct copies of one resolution ───────────────────────────

def test_dense_journal_copies_are_not_verdict_grade():
    from goldenswing.forecast.validation import (
        build_scored_rows,
        validate,
    )
    # 200 distinct dict copies of one resolution, shifted a
    # minute at a time: one H1 forecast counted 200 times,
    # firm holdout and all (ring-provenance residual).
    rows, _cov = build_scored_rows(
        _journal_records(200, "min"))
    assert len(rows) < 20
    result = validate(_journal_records(200, "min"))
    for cell in result["cells"].values():
        assert cell["verdict"]["firm"] is False
    # Half-hour shifts are still not H1 bars.
    rows, _cov = build_scored_rows(
        _journal_records(200, "30min"))
    assert len(rows) < 120
    # The honest hourly journal scores every bar.
    rows, _cov = build_scored_rows(_journal_records(200, "h"))
    assert len(rows) == 200


def test_probability_book_provenance_copies_count_once():
    from goldenswing.forecast.trained import ProbabilityBook
    probs = {"up": 0.8, "dn": 0.1, "neutral": 0.1}
    book = ProbabilityBook()
    # One resolution, 60 distinct dict copies, respelled
    # stamps of the same instant: one statement, however
    # often it is re-folded (ring provenance).
    stamps = ["2026-01-01 00:00+00:00",
              "2026-01-01T01:00:00+01:00",
              "2026-01-01T00:00:00Z"]
    folded = [book.add(24, "trained", dict(probs), "up",
                       provenance=stamps[i % len(stamps)])
              for i in range(60)]
    assert folded.count(True) == 1
    assert book.graduated(24)[0] is False
    assert book.view()["horizons"]["24"]["trained"]["n"] == 1
    # Provenance survives persistence: a reloaded book still
    # refuses the same resolution.
    reloaded = ProbabilityBook(copy.deepcopy(book.data))
    assert reloaded.add(24, "trained", dict(probs), "up",
                        provenance=stamps[0]) is False
    # A junk provenance stamp folds nothing (fail-closed),
    # and Decimal probabilities are not statements.
    assert book.add(24, "trained", dict(probs), "up",
                    provenance=SECRET) is False
    assert book.add(24, "trained",
                    {"up": Decimal("0.8"), "dn": 0.1,
                     "neutral": 0.1}, "up",
                    provenance="2026-01-02 00:00+00:00") is False
    # Distinct bars with identical probabilities are distinct
    # statements and still accrue.
    for day in range(2, 8):
        assert book.add(
            24, "trained", dict(probs), "up",
            provenance=f"2026-01-{day:02d} 00:00+00:00")


def test_stated_huge_deadband_and_respelled_probs_register_nothing():
    from goldenswing.forecast.trained import (
        ProbabilityBook,
        direction_class,
        stated_probabilities,
    )
    # A forged 1e9% deadband makes every realized class
    # neutral: neutral=0.98 then "calibrates" perfectly and
    # graduates on resolutions that never moved.
    outlook = {"horizons": {24: {"trained_shadow": {
        "up": 0.01, "dn": 0.01, "neutral": 0.98,
        "deadband_pct": 1e9}}}}
    assert stated_probabilities(outlook) == {}
    assert direction_class(5.0, 1e9) is None
    # Respelled sibling keys are a second statement of the
    # same probability, not decoration beside it.
    outlook = {"horizons": {24: {"trained_shadow": {
        "up": 0.8, "dn": 0.1, "neutral": 0.1,
        "deadband_pct": 0.1, "up ": 0.0}}}}
    assert stated_probabilities(outlook) == {}
    outlook = {"horizons": {24: {
        "method": "f2-trained-v1", "deadband_pct": 0.1,
        "probabilities": {"state": "calibrated", "up": 0.8,
                          "dn": 0.1, "neutral": 0.1,
                          "STATE": "shadow"}}}}
    assert stated_probabilities(outlook) == {}
    honest = {"horizons": {24: {"trained_shadow": {
        "up": 0.8, "dn": 0.1, "neutral": 0.1,
        "deadband_pct": 0.1}}}}
    assert stated_probabilities(honest)["24"]["up"] == 0.8
    book = ProbabilityBook()
    assert book.graduated(24)[0] is False


# ── validate journal: path-based swap seam ──────────────────────

def test_read_journal_link_hardlink_ancestor_refused(tmp_path):
    from goldenswing.forecast.validation import read_journal
    real = tmp_path / "real"
    real.mkdir()
    journal = real / "journal.jsonl"
    journal.write_text('{"x": 1}\n')
    assert read_journal(journal) == ([{"x": 1}], 0)
    link = tmp_path / "link.jsonl"
    link.symlink_to(journal)
    hard = tmp_path / "hard.jsonl"
    os.link(journal, hard)
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real, target_is_directory=True)
    # The validate script pre-checks the path, then
    # read_journal reopens BY PATH: a swap between check
    # and read (or any direct caller) must not follow the
    # link to evidence somebody else planted.
    for path in (link, hard, link_dir / "journal.jsonl"):
        with pytest.raises(OSError):
            read_journal(path)


def test_validate_journal_swap_between_check_and_read(
        tmp_path, monkeypatch):
    import validate_forecast as validate_script

    from goldenswing.forecast.validation import read_journal
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"type": "forecast"}\n')
    evil = tmp_path / "evil.jsonl"
    evil.write_text('{"type": "forecast", "x": 1}\n')
    real_read = read_journal

    def swapping_read(path):
        # TOCTOU: the checked regular file is swapped for a
        # symlink to a different journal before the read.
        journal.unlink()
        journal.symlink_to(evil)
        return real_read(path)

    monkeypatch.setattr(validate_script, "read_journal",
                        swapping_read)
    assert validate_script.main(
        ["--journal", str(journal)]) == 2


def test_battery_summary_secret_trigger_and_boundary():
    from goldenswing.forecast.validation import battery_summary
    summary = battery_summary(
        {"cells": {}, "holdout_boundary": SECRET},
        generated_at="2026-01-01 00:00:00", trigger=SECRET)
    assert SECRET not in str(summary)
    honest = battery_summary(
        {"cells": {},
         "holdout_boundary": "2026-01-01 00:00:00+00:00"},
        generated_at="2026-01-01 00:00:00",
        trigger="f2_retrain")
    assert honest["trigger"] == "f2_retrain"
    assert honest["holdout_boundary"] is not None


# ── fresh PASS payload: secret / respelled extras ───────────────

def test_pass_payload_secret_and_respelled_extras_not_live():
    from goldenswing.forecast.fresh_pipeline import (
        fresh_gate_live,
    )
    assert fresh_gate_live(_honest_gate()) is True
    # Secret in a gate detail: the payload journals
    # verbatim into calibration state — not a PASS the
    # producer wrote.
    forged = _honest_gate()
    forged["variants"]["expanding_all"]["verdict"]["gates"][
        "friction"]["detail"] = SECRET
    assert fresh_gate_live(forged) is False
    # An arbitrary extra string field rides the same way.
    forged = _honest_gate()
    forged["note"] = SECRET
    assert fresh_gate_live(forged) is False
    # Respelled siblings contradict the stated verdict /
    # accounting beside the fields the check reads.
    forged = _honest_gate()
    forged["live_allowed "] = False
    assert fresh_gate_live(forged) is False
    forged = _honest_gate()
    entry = forged["variants"]["expanding_all"]
    entry["fired_up "] = 40
    entry["verdict"]["blockers "] = ["friction"]
    assert fresh_gate_live(forged) is False
    # Decimal metrics are not measurements the producer made.
    forged = _honest_gate()
    forged["variants"]["expanding_all"]["auc_up"] = \
        Decimal("0.70")
    assert fresh_gate_live(forged) is False


# ── trained artifact consistency ────────────────────────────────

class _Model:
    classes_ = np.array([0, 1, 2])

    def predict_proba(self, X):
        return np.tile([0.2, 0.3, 0.5], (len(X), 1))


def _artifact(**over):
    art = {"version": "f2-trained-v1", "feature_set": "mtf-v3",
           "symbol": "XAUUSD", "features": ["a"],
           "trained_through": "2026-01-01T00:00:00+00:00",
           "trained_at": "2026-01-02T00:00:00+00:00",
           "horizons": {24: {"dir_model": _Model(),
                             "deadband_pct": 0.1}}}
    art.update(over)
    return art


def test_artifact_contradictions_and_secret_extras_refused():
    from goldenswing.forecast.trained import _validate_artifact
    assert _validate_artifact(_artifact())[0] is True
    # Secret-bearing extra fields journal with the artifact
    # provenance; the trainer writes no such field.
    assert _validate_artifact(
        _artifact(note=SECRET))[0] is False
    art = _artifact()
    art["horizons"][24]["note"] = SECRET
    assert _validate_artifact(art)[0] is False
    # A horizon both skipped and present is a contradiction.
    assert _validate_artifact(
        _artifact(skipped_horizons=[24]))[0] is False
    # Train window after the training cutoff, and a horizon
    # trained on more rows than the window holds.
    assert _validate_artifact(_artifact(
        train_start="2026-06-01T00:00:00+00:00"))[0] is False
    art = _artifact(train_rows=10)
    art["horizons"][24]["n_train"] = 999999
    assert _validate_artifact(art)[0] is False
    # Model slots keyed by junk/secret names are not the
    # quantile/excursion/calibrator sets the trainer wrote.
    art = _artifact()
    art["horizons"][24]["quantiles"] = {SECRET: _Model()}
    assert _validate_artifact(art)[0] is False
    art = _artifact()
    art["horizons"][24]["exc_models"] = {"sideways": _Model()}
    assert _validate_artifact(art)[0] is False
    art = _artifact()
    art["horizons"][24]["dir_calibrators"] = {
        "up": _Model(), "dn": _Model(), "neutral": _Model(),
        SECRET: _Model()}
    assert _validate_artifact(art)[0] is False


def test_retrain_accrual_dense_and_future_bars_not_new_h1():
    from goldenswing.forecast.trained import retrain_accrual
    now = pd.Timestamp("2026-01-03", tz="UTC").to_pydatetime()
    # 600 one-minute bars are ten hours, not 500 new H1 bars.
    dense = pd.date_range("2026-01-01", periods=600,
                          freq="min", tz="UTC")
    acc = retrain_accrual(_artifact(), dense, now)
    assert acc["new_bars"] < 500
    assert acc["cause"] != "new_bars"
    # Future-dated bars have not accrued at all.
    future = pd.date_range("2035-01-01", periods=600,
                           freq="h", tz="UTC")
    acc = retrain_accrual(_artifact(), future, now)
    assert acc["new_bars"] == 0
    # Honest hourly accrual still counts.
    hourly = pd.date_range("2026-01-01", periods=600,
                           freq="h", tz="UTC")
    acc = retrain_accrual(
        _artifact(), hourly,
        pd.Timestamp("2026-02-01", tz="UTC").to_pydatetime())
    assert acc["new_bars"] == 600


# ── dense tapes: labels / trading / gate measure ────────────────

def test_labels_dense_tape_mints_no_big_move():
    from goldenswing.forecast.labels import (
        build_labels_for_horizon,
    )
    n = 100
    close = np.linspace(4000, 4100, n)
    for freq, labelled in (("min", 0), ("h", 76)):
        idx = pd.date_range("2026-01-01", periods=n,
                            freq=freq, tz="UTC")
        df = pd.DataFrame(
            {"open": close, "high": close + 30,
             "low": close - 1, "close": close}, index=idx)
        labels = build_labels_for_horizon(
            df, np.full(n, 10.0), 24)
        # A 24-bar window on a minute tape is 24 minutes,
        # not the registered 1-day big move.
        assert labels["y_up"].notna().sum() == labelled


def test_trading_dense_tape_mints_no_alert():
    from goldenswing.forecast.trading import standalone_alerts
    n = 100
    probs = pd.DataFrame({"ens_up": [0.9] * n,
                          "ens_dn": [0.1] * n})
    for freq, alerts in (("min", 0), ("h", None)):
        idx = pd.date_range("2026-01-01", periods=n,
                            freq=freq, tz="UTC")
        df = pd.DataFrame(
            {"open": [4000.0] * n, "high": [4004.0] * n,
             "low": [3996.0] * n, "close": [4000.0] * n},
            index=idx)
        got = standalone_alerts(df, probs, np.full(n, 10.0),
                                0.5, cooldown=24)
        if alerts is None:
            assert len(got) > 0
        else:
            assert len(got) == alerts


def test_gate_measure_dense_and_future_tape_refused():
    import forecast_fresh_gate as gate_script
    n = 300
    feature = np.where(np.arange(n) % 2, 1.0, -1.0)
    train = np.zeros(n, bool)
    train[:100] = True
    hold = np.zeros(n, bool)
    hold[200:] = True
    for start, freq in (("2026-01-01", "min"),
                        ("2035-01-01", "h")):
        idx = pd.date_range(start, periods=n, freq=freq,
                            tz="UTC")
        X = pd.DataFrame({"f": feature}, index=idx)
        y_up = pd.Series((feature > 0).astype(float),
                         index=idx)
        # A dense minute tape (or a future tape) graded as
        # the H1 gate window went live on perfect scores.
        with pytest.raises(ValueError):
            gate_script.measure(
                X, y_up, 1.0 - y_up, np.full(n, 10.0),
                np.full(n, 0.1), train, hold, "B_fresh")


def test_scripts_load_frames_tf_cadence(tmp_path, monkeypatch):
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    cadence = {"M5": "5min", "M15": "15min", "M30": "30min",
               "H1": "min", "H2": "2h", "H4": "4h",
               "D1": "D"}
    for tf, freq in cadence.items():
        idx = pd.date_range("2026-01-01", periods=10,
                            freq=freq, tz="UTC")
        frame = pd.DataFrame({
            "time": idx.strftime("%Y-%m-%d %H:%M"),
            "open": 4000.0, "high": 4004.0, "low": 3996.0,
            "close": 4000.0, "volume": 1.0})
        frame.to_csv(
            tmp_path / f"mt5-{tf}-20251201-20261211.csv",
            index=False)
    # The H1 export is a minute tape wearing an H1 name.
    with pytest.raises(ValueError):
        pipe_script.load_frames(tmp_path)
    monkeypatch.setattr(gate_script, "EXPORT", tmp_path)
    with pytest.raises(ValueError):
        gate_script.load_frames()


def test_scripts_json_safe_closed_vocabularies():
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    for mod in (gate_script, pipe_script):
        forged = {
            "system": "forecast-fresh-secret_token",
            "gate_set_version": "secret_token",
            "fresh_start": "9999-99-99"}
        assert "secret_token" not in str(
            mod._json_safe(forged))
        assert "9999" not in str(mod._json_safe(forged))
        honest = {
            "system": "forecast-fresh-expanding_all",
            "gate_set_version": "p5-gates-v1",
            "fresh_start": "2026-12-12 00:00:00+00:00"}
        assert mod._json_safe(honest) == honest


# ── mt5: mutating ranks / ambiguous rank claims ─────────────────

def test_mt5_decide_mutating_ranks_cannot_flip_direction():
    from goldenswing.forecast.mt5 import MT5Forecaster

    class MutatingRanks:
        bar_time = "2026-01-01 00:00+00:00"
        close = 4000.0
        horizons = (24,)

        def __init__(self):
            self.calls = 0

        def rank(self, horizon, direction):
            self.calls += 1
            # Decision read: up 95 / dn 10. The format
            # re-read flips both — the alert must not
            # announce the opposite direction.
            if self.calls <= 2:
                return 95.0 if direction == "up" else 10.0
            return 10.0 if direction == "up" else 95.0

    text, _note = MT5Forecaster(bundle_path="x")._decide(
        MutatingRanks())
    # Round10 prints ranks truncated to one decimal (79.6
    # must not dress as the 80 threshold), so the headline
    # reads "95.0 UP" — the old "95 DN" spelling would be
    # vacuously absent even on a flipped alert.
    assert text is None or "95.0 DN" not in text
    assert text is not None and "95.0 UP" in text
    assert "1d up 95.0 / dn 10.0" in text


def test_mt5_ambiguous_rank_claims_state_nothing():
    from goldenswing.forecast.mt5 import ForecastRanks, notable
    # Two claims on one horizon (24 and "24") disagreeing:
    # ambiguous evidence, not the first claim wins.
    ranks = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 95.0, "dn": 10.0},
               "24": {"up": 10.0, "dn": 95.0}},
        horizons=(24,))
    assert notable(ranks) is None
    # A respelled sibling beside the stated rank likewise.
    ranks = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 95.0, "dn": 10.0, " up": 0.0}},
        horizons=(24,))
    assert notable(ranks) is None
    honest = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 95.0, "dn": 10.0}}, horizons=(24,))
    assert notable(honest) == ("up", 24, 95.0)
    assert notable(honest, threshold=Decimal(80)) is None


# ── run report: impossible values ───────────────────────────────

def test_run_report_impossible_values_never_render():
    from goldenswing.forecast.run import ForecastRun, build_report
    empty = pd.DataFrame(
        columns=["direction", "model", "auc", "n"])
    auc = pd.DataFrame([{"direction": "up",
                         "model": "ensemble",
                         "auc": 99.0, "n": 10}])
    book = {"trades": 1, "win_rate": 9999.0, "pf": 1e308,
            "return_pct": 1e308, "max_dd_pct": -5.0,
            "sharpe": 1e308, "avg_r": 0.1}
    run = ForecastRun(
        bars=100, start="2026-01-01", end="2026-01-02",
        oof_bars=10, oof_start_bar=0, base_rate_up=99.0,
        base_rate_dn=-5.0, auc=auc, quality_up=empty,
        quality_dn=empty, calib_up=empty, calib_dn=empty,
        gate={"full_book": book, "oof_signals": 1,
              "plain_oof_book": book, "gated": {}},
        standalone={}, control={})
    report = build_report(run)
    assert "99.000" not in report
    assert "9999" not in report
    assert "9900.0%" not in report
    assert "-500.0%" not in report
    assert "10000000000000000109" not in report


# ── composed rehearsal ──────────────────────────────────────────

def test_composed_copies_and_forgeries_cannot_promote(tmp_path):
    from goldenswing.execution.forecast_evidence import (
        forecast_block,
        merge_into_evidence,
    )
    from goldenswing.forecast.fresh_pipeline import (
        fresh_gate_live,
    )
    from goldenswing.forecast.trained import (
        ProbabilityBook,
        stated_probabilities,
    )
    from goldenswing.forecast.validation import validate
    # Dense copies: no firm verdict from one resolution.
    result = validate(_journal_records(200, "min"))
    assert all(not c["verdict"]["firm"]
               for c in result["cells"].values())
    # Secret-bearing PASS payload: no evidence vote.
    forged = _honest_gate()
    forged["variants"]["expanding_all"]["verdict"]["gates"][
        "friction"]["detail"] = SECRET
    assert fresh_gate_live(forged) is False
    book_view = {"horizons": {"24": {"up": {
        "base_rate": 0.28, "n": 100,
        "bands": [{"band": "80-90", "n": 15, "rate": 0.40},
                  {"band": "90+", "n": 10, "rate": 0.50}]}}}}

    class Ranks:
        bar_time = "2026-12-12 00:00+00:00"

        def rank(self, horizon, word):
            return 92.0 if word == "up" else 40.0

    block = forecast_block(ranks=Ranks(), direction=1,
                           horizon=24, fresh=True,
                           book_view=book_view,
                           fresh_gate=forged)
    assert block["weighed"] is False
    assert merge_into_evidence(
        {"supporting": []}, block) == {"supporting": []}
    # Huge-deadband statement + provenance copies: no
    # graduation.
    outlook = {"horizons": {24: {"trained_shadow": {
        "up": 0.01, "dn": 0.01, "neutral": 0.98,
        "deadband_pct": 1e9}}}}
    assert stated_probabilities(outlook) == {}
    book = ProbabilityBook()
    for _ in range(60):
        book.add(24, "trained",
                 {"up": 0.8, "dn": 0.1, "neutral": 0.1},
                 "up", provenance="2026-01-01 00:00+00:00")
    assert book.graduated(24)[0] is False
    # Journal behind a symlink: evidence refused whole.
    from goldenswing.forecast.validation import read_journal
    real = tmp_path / "journal.jsonl"
    real.write_text('{"x": 1}\n')
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    with pytest.raises(OSError):
        read_journal(link)
