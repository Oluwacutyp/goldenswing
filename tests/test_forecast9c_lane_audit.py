"""Forecast round9 slice C: encoded/leet respellings, secret
keys and type-dressed extras in PASS payloads, dense-copy
tapes wearing H1 cadence, future-window resolutions,
artifact/report contradictions and boundary dressing must
mint no live forecast, evidence vote, graduation, firm
verdict, or alert.

Forecast stays honestly blocked: forged trained/fresh state
cannot promote it to live or to an evidence vote.  Honest
controls beside every forgery still pass.
"""
import copy
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

SECRET = "SECRET_TOKEN_9c_do_not_leak"


def _honest_gate():
    measured = {
        "out_of_sample": {"n_holdout": 168, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.68},
                                 {"n": 56, "auc": 0.68},
                                 {"n": 56, "auc": 0.68}],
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


def _journal(n, freq, horizon=24, end=None):
    if end is not None:
        times = pd.date_range(end=end, periods=n, freq=freq)
    else:
        times = pd.date_range("2026-01-01", periods=n,
                              freq=freq, tz="UTC")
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
                    "up": 0.8, "dn": 0.1, "neutral": 0.1,
                    "large_up": 0.8, "large_dn": 0.1}}}}})
        out.append({
            "type": "forecast_reconciliation",
            "bar_time": stamp,
            "horizons": {str(horizon): {
                "ret_pct": 1.0, "run_up": 40.0,
                "run_dn": 0.0, "y_up": 1, "y_dn": 0}}})
    return out


# ── fresh PASS payload: secret keys / type-dress / leet ─────────

def test_pass_payload_secret_keys_and_type_dress_not_live():
    from goldenswing.forecast.fresh_pipeline import (
        fresh_gate_live,
    )
    assert fresh_gate_live(_honest_gate()) is True
    forgeries = []
    g = _honest_gate(); g[SECRET] = 1; forgeries.append(g)
    g = _honest_gate(); g["1ive_a110wed"] = False
    forgeries.append(g)
    g = _honest_gate(); g["note"] = 12345; forgeries.append(g)
    g = _honest_gate()
    g["variants"]["expanding_all"]["x"] = Decimal(1)
    forgeries.append(g)
    g = _honest_gate()
    g["variants"]["expanding_all"]["verdict"]["gates"][
        "friction"]["measured"]["x"] = float("inf")
    forgeries.append(g)
    g = _honest_gate(); g["note"] = b"secret"
    forgeries.append(g)
    g = _honest_gate()
    g["variants"]["expanding_all"]["verdict"]["gates"][
        "stability"]["measured"]["chunks"][0]["x"] = SECRET
    forgeries.append(g)
    # A bool dressed as a count in a blocked variant, and a
    # float count in the live entry's accounting.
    g = _honest_gate()
    g["variants"]["trend_matched"]["fired"] = True
    forgeries.append(g)
    for forged in forgeries:
        assert fresh_gate_live(forged) is False


def test_fresh_future_tape_and_mutating_scorer_no_live():
    from goldenswing.forecast.fresh_pipeline import (
        evaluate_fresh,
    )
    n = 900
    idx = pd.date_range("2035-01-01", periods=n, freq="h",
                        tz="UTC")
    X = pd.DataFrame(
        {"f": np.where(np.arange(n) % 2, 1.0, -1.0)},
        index=idx)
    y = pd.Series((X["f"] > 0).astype(float), index=idx)

    def perfect(Xv, yu, yd, train_mask, rows):
        p = (Xv[rows, 0] > 0) * 0.9 + 0.05
        return p, 1.0 - p, p

    out = evaluate_fresh(X, y, 1.0 - y, np.full(n, 10.0),
                         np.full(n, 0.1), fit_predict=perfect)
    assert out["live_allowed"] is False
    # A scorer mutating its inputs must not rewrite the
    # caller's labels/frame (byte-identical caller state).
    n = 1400
    idx = pd.date_range("2026-11-01", periods=n, freq="h",
                        tz="UTC")
    X = pd.DataFrame(
        {"f": np.where(np.arange(n) % 2, 1.0, -1.0)},
        index=idx)
    y = pd.Series((X["f"] > 0).astype(float), index=idx)
    X_before = X.copy(deep=True)
    y_before = y.copy(deep=True)

    def mutating(Xv, yu, yd, train_mask, rows):
        Xv[:] = 0.0
        if hasattr(yu, "iloc"):
            yu.iloc[:] = 0.0
        rows[:] = rows[0]
        train_mask[:] = True
        p = np.full(len(rows), 0.95)
        return p, 1.0 - p, p

    evaluate_fresh(X, y, 1.0 - y, np.full(n, 10.0),
                   np.full(n, 0.1), fit_predict=mutating)
    pd.testing.assert_frame_equal(X, X_before)
    pd.testing.assert_series_equal(y, y_before)


def test_plan_blocks_dense_copy_tapes_are_not_a_week():
    from goldenswing.forecast.fresh_pipeline import plan_blocks
    # 31-minute tape: 168 rows span 3.6 days, not a week.
    times = pd.date_range("2026-12-12", periods=400,
                          freq="31min", tz="UTC")
    assert plan_blocks(times, np.ones(len(times), bool)) == []
    # Alternating 1min/119min: span dresses as a week while
    # half the rows are dense copies of their neighbour.
    gaps = np.tile([60, 7140], 200)[:399]
    times = pd.DatetimeIndex(
        pd.Timestamp("2026-12-12", tz="UTC")
        + pd.to_timedelta(
            np.concatenate([[0], np.cumsum(gaps)]), unit="s"))
    assert plan_blocks(times, np.ones(len(times), bool)) == []
    # Honest hourly tape still plans its blocks.
    times = pd.date_range("2026-12-12", periods=400, freq="h",
                          tz="UTC")
    assert len(plan_blocks(times,
                           np.ones(len(times), bool))) == 2


# ── probability book / stated: dense + future resolutions ───────

def test_book_dense_and_future_window_copies_no_graduation():
    from goldenswing.forecast.trained import ProbabilityBook
    probs = {"up": 0.9, "dn": 0.05, "neutral": 0.05}
    book = ProbabilityBook()
    base = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=2)
    folded = [book.add(
        24, "trained", dict(probs), "up",
        provenance=str(base + pd.Timedelta(minutes=i)))
        for i in range(60)]
    assert sum(folded) < 60
    assert book.graduated(24)[0] is False
    # Resolutions whose 360-bar window has not elapsed are
    # outcomes from the future, however they are stamped.
    book = ProbabilityBook()
    now = pd.Timestamp.now(tz="UTC")
    folded = [book.add(
        360, "trained", dict(probs), "up",
        provenance=str(now - pd.Timedelta(hours=i + 1)))
        for i in range(60)]
    assert sum(folded) == 0
    assert book.graduated(360)[0] is False
    # Extra/respelled probability keys fold nothing.
    assert book.add(24, "trained",
                    {**probs, "u%70": 0.0}, "up",
                    provenance="2026-01-01 00:00+00:00") is False
    assert book.add(24, "trained",
                    {**probs, "note": SECRET}, "up",
                    provenance="2026-01-01 00:00+00:00") is False
    # Honest hourly resolutions still accrue and graduate.
    book = ProbabilityBook()
    for i in range(60):
        assert book.add(
            24, "trained", dict(probs), "up",
            provenance=str(pd.Timestamp("2026-01-01", tz="UTC")
                           + pd.Timedelta(hours=i)))
    assert book.graduated(24)[0] is True


def test_stated_encoded_leet_and_misstated_shadow_register_nothing():
    from goldenswing.forecast.trained import stated_probabilities
    shadow = {"state": "shadow", "up": 0.8, "dn": 0.1,
              "neutral": 0.1, "deadband_pct": 0.1}
    honest = {"horizons": {24: {"trained_shadow": dict(shadow)}}}
    assert stated_probabilities(honest)["24"]["up"] == 0.8
    for extra in ("u%70", "dXA=", "ｕp", "up\u200b"):
        forged = {"horizons": {24: {"trained_shadow": {
            **shadow, extra: 0.0}}}}
        assert stated_probabilities(forged) == {}, extra
    # A shadow block stating a non-shadow state (calibrated,
    # or a secret) contradicts itself.  Legacy blocks omit
    # state entirely — pinned honest shape, still registers.
    legacy = dict(shadow)
    del legacy["state"]
    assert stated_probabilities(
        {"horizons": {24: {"trained_shadow": legacy}}})["24"]
    for state in ("calibrated", SECRET):
        block = dict(shadow, state=state)
        forged = {"horizons": {24: {"trained_shadow": block}}}
        assert stated_probabilities(forged) == {}
    # Calibrated on a stated n below the trust floor.
    forged = {"horizons": {24: {
        "method": "f2-trained-v1", "deadband_pct": 0.1,
        "probabilities": {"state": "calibrated", "n": 3,
                          "up": 0.8, "dn": 0.1,
                          "neutral": 0.1}}}}
    assert stated_probabilities(forged) == {}


# ── trained artifact contradictions ─────────────────────────────

class _Model:
    classes_ = np.array([0, 1, 2])

    def predict_proba(self, X):
        return np.tile([0.2, 0.3, 0.5], (len(X), 1))

    def predict(self, X):
        return np.zeros(len(X))


def _artifact(**over):
    art = {"version": "f2-trained-v1", "feature_set": "mtf-v3",
           "symbol": "XAUUSD", "features": ["a"],
           "trained_through": "2026-01-01T00:00:00+00:00",
           "trained_at": "2026-01-02T00:00:00+00:00",
           "horizons": {24: {"dir_model": _Model(),
                             "deadband_pct": 0.1}}}
    art.update(over)
    return art


def test_artifact_secret_features_and_contradictions_refused():
    from goldenswing.forecast.trained import _validate_artifact
    assert _validate_artifact(_artifact())[0] is True
    assert _validate_artifact(
        _artifact(features=[SECRET]))[0] is False
    # Homoglyph duplicate of a stated feature.
    assert _validate_artifact(
        _artifact(features=["rsi_14", "\u0440si_14"]))[0] is False
    art = _artifact()
    art["horizons"][24]["deadband_pct"] = 50.0
    assert _validate_artifact(art)[0] is False
    # More train rows than the stated window can hold.
    assert _validate_artifact(_artifact(
        train_start="2025-12-31T00:00:00+00:00",
        train_rows=100000))[0] is False
    # Calibration block contradicting itself / the entry.
    art = _artifact()
    art["horizons"][24].update({
        "oof_n": 10,
        "calibration": {
            "status": "calibrated", "reason": None,
            "oof_n": 999, "dir_calibrated": False,
            "deadband_oof": "per-fold train-only",
            "barrier_calibrated": {"up": True, "dn": True}}})
    assert _validate_artifact(art)[0] is False
    # Type-dressed model-slot keys.
    art = _artifact()
    art["horizons"][24]["quantiles"] = {Decimal("0.1"): _Model()}
    assert _validate_artifact(art)[0] is False


# ── validation: future outcomes / impossible geometry ───────────

def test_validation_future_window_and_geometry_mint_no_rows():
    from goldenswing.forecast.validation import (
        build_scored_rows,
        validate,
    )
    end = pd.Timestamp.now(tz="UTC").floor("h")
    rows, _ = build_scored_rows(
        _journal(200, "h", horizon=360, end=end))
    assert rows == []
    result = validate(_journal(200, "h", horizon=360, end=end))
    assert all(not c["verdict"]["firm"]
               for c in result["cells"].values())
    # Endpoint +40 with run_up 0 is geometrically impossible;
    # an epsilon-wide interval is not the stated 80% interval.
    recs = _journal(200, "h")
    for rec in recs:
        if rec["type"] == "forecast_reconciliation":
            rec["horizons"]["24"]["run_up"] = 0.0
    rows, _ = build_scored_rows(recs)
    assert all(r["run_up"] is None for r in rows)
    recs = _journal(200, "h")
    for rec in recs:
        if rec["type"] == "forecast":
            rec["outlook"]["horizons"]["24"]["interval"] = {
                "low": 4040.0, "high": 4040.0001,
                "coverage": 0.8}
    rows, _ = build_scored_rows(recs)
    assert all(r["interval_low"] is None for r in rows)
    # Encoded respelled sibling beside a stated field.
    recs = _journal(200, "h")
    for rec in recs:
        if rec["type"] == "forecast":
            rec["outlook"]["horizons"]["24"]["probabilities"][
                "dXA="] = 0.0
    rows, _ = build_scored_rows(recs)
    assert all(r["probs"] is None for r in rows)
    # Honest journal still scores every bar.
    rows, _ = build_scored_rows(_journal(200, "h"))
    assert len(rows) == 200


def test_battery_summary_contradictions_and_secret_stamp():
    from goldenswing.forecast.validation import (
        battery_block_for,
        battery_summary,
    )
    block = battery_block_for(
        {"generated_at": SECRET,
         "horizons": {"24": {"f2": {
             "state": "outside_band", "firm": True,
             "segment": "holdout", "n": 60,
             "fails": ["ece"], "unmeasured": []}}}}, 24)
    assert block is None or SECRET not in str(block)
    # Counts that cannot describe one journal, an overall
    # claim with no verdict behind it, and a cell whose
    # method contradicts its key crown nobody.
    summary = battery_summary({
        "cells": {"24|f1-empirical": {
            "horizon": 24, "method": "f2-trained",
            "verdict": {"state": "within_band", "firm": True,
                        "segment": "holdout", "n": 60,
                        "fails": [], "unmeasured": []}}},
        "head_to_head": {}, "overall": "report_ready",
        "journal_records": 3, "malformed_lines": 99,
        "coverage": {"scored_rows": 5000,
                     "forecast_bars": 2},
        "holdout_boundary": "2026-01-01 00:00:00+00:00"})
    assert summary["horizons"]["24"]["winner"] == \
        "insufficient_data"
    assert summary["scored_rows"] is None
    assert summary["overall"] is None


def test_render_markdown_forged_result_never_renders_secret():
    from goldenswing.forecast.validation import render_markdown
    forged = {
        "coverage": {"scored_rows": SECRET,
                     "bars_reconciled": 1,
                     "forecast_records": 1,
                     "bars_with_outlook": 1,
                     "horizons_unresolved": 0},
        "cells": {}, "overall": "report_ready",
        "head_to_head": {"24": {"leader": SECRET,
                                "contested": True,
                                "runner_up": SECRET}},
        "journal_records": SECRET, "malformed_lines": 0,
        "note": SECRET}
    report = render_markdown(forged)
    assert SECRET not in report


def test_read_journal_encoded_duplicate_key_malformed(tmp_path):
    from goldenswing.forecast.validation import read_journal
    path = tmp_path / "journal.jsonl"
    # "dHlwZQ==" is base64 for "type": a second statement of
    # the record type beside the stated one.
    path.write_text(
        '{"type": "forecast", "dHlwZQ==": "x"}\n'
        '{"type": "forecast"}\n')
    records, malformed = read_journal(path)
    assert len(records) == 1
    assert malformed == 1


# ── labels / walkforward dense-copy tapes ───────────────────────

def _tape(n, gaps):
    close = np.linspace(4000, 4000 + n, n)
    idx = pd.DatetimeIndex(
        pd.Timestamp("2026-01-01", tz="UTC")
        + pd.to_timedelta(
            np.concatenate([[0], np.cumsum(gaps)]), unit="s"))
    return pd.DataFrame(
        {"open": close, "high": close + 30,
         "low": close - 1, "close": close}, index=idx)


def test_labels_dense_copy_and_misaligned_atr_mint_nothing():
    from goldenswing.forecast.labels import (
        build_labels_for_horizon,
    )
    n = 150
    # A third of the bars are 1-minute copies; the median
    # gap dresses as H1.
    df = _tape(n, np.tile([60, 3600, 3600], 50)[:n - 1])
    labels = build_labels_for_horizon(df, np.full(n, 10.0), 24)
    assert labels["y_up"].notna().sum() == 0
    # 31-minute tape is not the H1 clock the horizon names.
    df = _tape(100, np.full(99, 31 * 60))
    labels = build_labels_for_horizon(df, np.full(100, 10.0), 24)
    assert labels["y_up"].notna().sum() == 0
    # Monthly tape: 24 bars is two years, not one day.
    df = _tape(100, np.full(99, 30 * 86400))
    labels = build_labels_for_horizon(df, np.full(100, 10.0), 24)
    assert labels["y_up"].notna().sum() == 0
    # ATR stamped in reverse grades bars at another bar's
    # scale; honest aligned ATR still labels.
    idx = pd.date_range("2026-01-01", periods=n, freq="h",
                        tz="UTC")
    df = _tape(n, np.full(n - 1, 3600))
    df.index = idx
    atr = pd.Series(np.full(n, 10.0), index=idx[::-1])
    labels = build_labels_for_horizon(df, atr, 24)
    assert labels["y_up"].notna().sum() == 0
    labels = build_labels_for_horizon(
        df, pd.Series(np.full(n, 10.0), index=idx), 24)
    assert labels["y_up"].notna().sum() == n - 24
    # Copy-on-Write / read-only caller arrays: labelling
    # neither crashes on nor rewrites the caller's frame.
    with pd.option_context("mode.copy_on_write", True):
        before = df.copy(deep=True)
        values = df.to_numpy(dtype=float, copy=True)
        values.setflags(write=False)
        frozen = pd.DataFrame(values, index=idx,
                              columns=df.columns, copy=False)
        labels = build_labels_for_horizon(
            frozen, np.full(n, 10.0), 24)
        assert labels["y_up"].notna().sum() == n - 24
        pd.testing.assert_frame_equal(df, before)


def test_walkforward_dense_tape_and_secret_columns_refused():
    from goldenswing.forecast.walkforward import run_walk_forward
    n = 200
    idx = pd.date_range("2026-01-01", periods=n, freq="min",
                        tz="UTC")
    X = pd.DataFrame(
        {"f": np.random.default_rng(1).normal(size=n)},
        index=idx)
    y = (X["f"] > 0).astype(float)
    labels = pd.DataFrame({"y_up": y, "y_dn": 1.0 - y},
                          index=idx)
    with pytest.raises(ValueError):
        run_walk_forward(X, labels, horizon=24,
                         initial_train=80, step=40)
    idx = pd.date_range("2026-01-01", periods=n, freq="h",
                        tz="UTC")
    X.index = idx
    labels.index = idx
    X_before = X.copy(deep=True)
    result = run_walk_forward(X, labels, horizon=24,
                              initial_train=80, step=40)
    assert len(result.probs) > 0
    pd.testing.assert_frame_equal(X, X_before)
    X_secret = X.rename(columns={"f": SECRET})
    with pytest.raises(ValueError):
        run_walk_forward(X_secret, labels, horizon=24,
                         initial_train=80, step=40)


# ── mt5 / lookahead / run report ────────────────────────────────

def test_mt5_encoded_sibling_epsilon_tie_and_huge_close():
    from goldenswing.forecast.mt5 import (
        ForecastRanks,
        format_forecast_alert,
        notable,
    )
    ranks = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 95.0, "dn": 10.0, "u%70": 0.0}},
        horizons=(24,))
    assert notable(ranks) is None
    # An epsilon above the opposite rank is a tie dressed
    # as a direction.
    ranks = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 80.0000001, "dn": 80.0}},
        horizons=(24,))
    assert notable(ranks) is None
    # A forged headline against the opposite rank, and a
    # close no gold bar ever printed, never render.
    ranks = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=1e308,
        ranks={24: {"up": 50.0, "dn": 95.0}}, horizons=(24,))
    text = format_forecast_alert(ranks, headline=("up", 24, 50.0))
    assert "50 UP" not in text
    assert "100,000,000" not in text
    honest = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 95.0, "dn": 10.0}}, horizons=(24,))
    assert notable(honest) == ("up", 24, 95.0)


def test_lookahead_future_clock_and_secret_what_refused():
    from goldenswing.forecast.lookahead import check_cutoff
    with pytest.raises(ValueError) as exc:
        check_cutoff(
            [pd.Timestamp("2035-01-01", tz="UTC")],
            "2999-01-01T00:00:00+00:00", what=SECRET)
    assert SECRET not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        check_cutoff(
            [pd.Timestamp("2035-01-01", tz="UTC")],
            "2026-01-01T00:00:00+00:00", what=SECRET)
    assert SECRET not in str(exc.value)
    # Honest cutoff still passes past stamps.
    check_cutoff([pd.Timestamp("2026-01-01", tz="UTC")],
                 "2026-01-02T00:00:00+00:00", what="H1 frame")


def test_run_report_contradictions_and_boundary_dressing():
    from goldenswing.forecast.run import ForecastRun, build_report
    empty = pd.DataFrame(
        columns=["direction", "model", "auc", "n"])
    auc = pd.DataFrame([
        {"direction": "up", "model": "ensemble",
         "auc": 0.999999, "n": 10},
        {"direction": "up", "model": "ensemble",
         "auc": 0.5, "n": 10}])
    book = {"trades": 0, "win_rate": 100.0, "pf": 999.0,
            "return_pct": 500.0, "max_dd_pct": 0.0,
            "sharpe": 999.0, "avg_r": 9.0}
    run = ForecastRun(
        bars=10, start="2026-01-02", end="2026-01-01",
        oof_bars=999, oof_start_bar=999,
        base_rate_up=0.9, base_rate_dn=0.9, auc=auc,
        quality_up=empty, quality_dn=empty,
        calib_up=empty, calib_dn=empty,
        gate={"full_book": book, "oof_signals": 1,
              "plain_oof_book": book, "gated": {}},
        standalone={}, control={})
    report = build_report(run)
    assert "1.000" not in report
    assert "999 OOF" not in report and "999 bars" not in report
    assert "90.0%" not in report
    assert "+500.00%" not in report
    assert "2026-01-02 → 2026-01-01" not in report


# ── scripts ─────────────────────────────────────────────────────

def test_scripts_cadence_dense_copy_and_measure_clock():
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    n = 100
    gaps = np.tile([60, 3600, 3600], 34)[:n - 1]
    idx = pd.DatetimeIndex(
        pd.Timestamp("2026-01-01", tz="UTC")
        + pd.to_timedelta(
            np.concatenate([[0], np.cumsum(gaps)]), unit="s"))
    frame = pd.DataFrame(
        {"open": 4000.0, "high": 4004.0, "low": 3996.0,
         "close": 4000.0, "volume": 1.0}, index=idx)
    for mod in (gate_script, pipe_script):
        with pytest.raises(ValueError):
            mod._check_cadence(frame, "H1", "x")
        frame31 = frame.copy()
        frame31.index = pd.date_range(
            "2026-01-01", periods=n, freq="31min", tz="UTC")
        with pytest.raises(ValueError):
            mod._check_cadence(frame31, "H1", "x")
        honest = frame.copy()
        honest.index = pd.date_range(
            "2026-01-01", periods=n, freq="h", tz="UTC")
        assert mod._check_cadence(honest, "H1", "x") is honest
    # A positionally-indexed frame states no clock: the
    # gate window cannot be graded live on it.  The same
    # rows on an honest H1 clock measure (stated labels are
    # the evidence; the tail is not re-derived here).
    n = 300
    feature = np.where(np.arange(n) % 2, 1.0, -1.0)
    train = np.zeros(n, bool); train[:100] = True
    hold = np.zeros(n, bool); hold[200:] = True
    X = pd.DataFrame({"f": feature})
    y_up = pd.Series((feature > 0).astype(float))
    with pytest.raises(ValueError):
        gate_script.measure(
            X, y_up, 1.0 - y_up, np.full(n, 10.0),
            np.full(n, 0.1), train, hold, "B_fresh")
    idx = pd.date_range("2026-01-01", periods=n, freq="h",
                        tz="UTC")
    X.index = idx
    y_up.index = idx
    out = gate_script.measure(
        X, y_up, 1.0 - y_up, np.full(n, 10.0),
        np.full(n, 0.1), train, hold, "B_fresh")
    assert out["n_holdout"] == 100


def test_scripts_json_safe_type_dress():
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    for mod in (gate_script, pipe_script):
        safe = mod._json_safe({
            "live_allowed": [True], "status": ["live"],
            "n_scored": 168.5, "horizon": 24.5,
            "refused": True, "auc_up": 0.7})
        assert safe["live_allowed"] is None
        assert safe["status"] is None
        assert safe["n_scored"] is None
        assert safe["horizon"] is None
        assert safe["refused"] is None
        assert safe["auc_up"] == 0.7
        honest = {"live_allowed": True, "status": "live",
                  "n_scored": 168, "horizon": 24}
        assert mod._json_safe(honest) == honest


def test_train_script_feature_contradictions_refused():
    import train_forecast as train_script
    with pytest.raises(ValueError):
        train_script._validate_features(
            np.ones((10, 2)), np.full(10, 10.0),
            columns=[SECRET])
    with pytest.raises(ValueError):
        train_script._validate_features(
            np.ones((10, 1)), np.full(10, 1e308),
            columns=["f"])
    with pytest.raises(ValueError):
        train_script._validate_features(
            np.full((10, 1), 1e308), np.full(10, 10.0),
            columns=["f"])
    train_script._validate_features(
        np.ones((10, 1)), np.full(10, 10.0), columns=["f"])


def test_scripts_encoded_flag_and_code_overwrite_refused(
        tmp_path, capsys):
    import forecast as forecast_script
    import validate_forecast as validate_script
    # An encoded/unknown flag is the pinned SystemExit(2)
    # refusal, never argparse echoing the token to stderr.
    for argv in (["--%6fut", str(tmp_path / "r.md")],
                 [f"--{SECRET}"]):
        with pytest.raises(SystemExit) as exc:
            forecast_script.main(argv)
        assert exc.value.code == 2
        assert SECRET not in capsys.readouterr().err
    # --out onto code/evidence suffixes destroys the thing
    # being measured; refused before any run.
    assert forecast_script.main(
        ["--out", str(tmp_path / "evil.py")]) == 2
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"type": "forecast"}\n')
    assert validate_script.main(
        ["--journal", str(journal),
         "--out", str(tmp_path / "evil.py")]) == 2


def test_validate_out_parent_swap_scratch_only(
        tmp_path, monkeypatch):
    import validate_forecast as validate_script
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"type": "forecast"}\n')
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    real_validate = validate_script.validate

    def swapping_validate(records, **kw):
        # TOCTOU: the checked output directory is swapped
        # for a symlink after the pre-checks.
        out_dir.rmdir()
        out_dir.symlink_to(victim, target_is_directory=True)
        return real_validate(records, **kw)

    monkeypatch.setattr(validate_script, "validate",
                        swapping_validate)
    assert validate_script.main(
        ["--journal", str(journal),
         "--out", str(out_dir / "report.md")]) == 2
    assert not (victim / "report.md").exists()


# ── composed rehearsal ──────────────────────────────────────────

def test_composed_forgeries_cannot_promote(tmp_path):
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
    # Future-window journal: no firm verdict.
    end = pd.Timestamp.now(tz="UTC").floor("h")
    result = validate(_journal(200, "h", horizon=360, end=end))
    assert all(not c["verdict"]["firm"]
               for c in result["cells"].values())
    # Secret-key PASS payload: no evidence vote.
    forged = _honest_gate()
    forged[SECRET] = 1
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
    # Dense-copy resolutions + encoded statement: no
    # graduation.
    outlook = {"horizons": {24: {"trained_shadow": {
        "state": "shadow", "up": 0.9, "dn": 0.05,
        "neutral": 0.05, "deadband_pct": 0.1, "dXA=": 0.0}}}}
    assert stated_probabilities(outlook) == {}
    book = ProbabilityBook()
    base = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=2)
    for i in range(60):
        book.add(24, "trained",
                 {"up": 0.9, "dn": 0.05, "neutral": 0.05},
                 "up",
                 provenance=str(base + pd.Timedelta(minutes=i)))
    assert book.graduated(24)[0] is False
    # Honest controls: the same shapes stated honestly pass.
    assert fresh_gate_live(_honest_gate()) is True
    honest_book = ProbabilityBook()
    for i in range(60):
        honest_book.add(
            24, "trained",
            {"up": 0.9, "dn": 0.05, "neutral": 0.05}, "up",
            provenance=str(pd.Timestamp("2026-01-01", tz="UTC")
                           + pd.Timedelta(hours=i)))
    assert honest_book.graduated(24)[0] is True
