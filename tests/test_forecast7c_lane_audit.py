"""Forecast round7 slice C: dense-tape/thin-tail fresh grading,
unaccounted PASS rows, mid-call gate mutation (TOCTOU),
checkpoint link/ancestor/cache swaps, respelled CSV columns,
secret values under known keys, and report injection must mint
no live forecast, evidence vote, graduation, or alert.

Forecast stays honestly blocked: forged trained/fresh state
cannot promote it to live or to an evidence vote.
"""
import copy
import os

import numpy as np
import pandas as pd
import pytest

SECRET = "SECRET_TOKEN_7c_do_not_leak"


def _honest_gate(blocks=1, graded=168, abstained=0):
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
        "n_scored": 168, "abstained": abstained,
        "fit_failures": 0, "auc_up": 0.70, "auc_dn": 0.68,
        "ece_up": 0.03, "fired": 40, "hit_rate": 0.65,
        "verdict": {"live_allowed": True, "status": "live",
                    "blockers": [], "gates": gates}}
    blocked_entry = {
        "n_scored": 168, "abstained": abstained,
        "fit_failures": 0, "auc_up": 0.50, "auc_dn": 0.50,
        "ece_up": 0.20, "fired": 0, "hit_rate": None,
        "verdict": {"live_allowed": False, "status": "blocked",
                    "blockers": ["out_of_sample"], "gates": {}}}
    return {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "blocks_evaluated": blocks,
            "fresh_rows_graded": graded,
            "variants": {
                "expanding_all": live_entry,
                "trend_matched": blocked_entry,
                "vol_matched": blocked_entry,
                "trend_vol_matched": blocked_entry}}


def _trusted_book():
    return {"horizons": {"24": {"up": {
        "base_rate": 0.28, "n": 100,
        "bands": [{"band": "80-90", "n": 15, "rate": 0.40},
                  {"band": "90+", "n": 10, "rate": 0.50}]}}}}


def _fresh_frame(n=1400, start="2026-11-01", freq="h"):
    times = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    rng = np.random.default_rng(7)
    X = pd.DataFrame({"f": rng.normal(size=n)}, index=times)
    y_up = pd.Series((X["f"] > 0).astype(float), index=times)
    return X, y_up, 1.0 - y_up, np.full(n, 10.0), np.full(n, 0.24)


def _perfect(Xv, y_up, y_dn, train_mask, rows):
    p_up = (Xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
    return p_up, 1.0 - p_up, p_up


# ── fresh: dense tape, label tail, unaccounted PASS ─────────────

def test_dense_tape_is_not_a_fresh_week():
    from goldenswing.forecast.fresh_pipeline import (
        fresh_block_count,
        plan_blocks,
    )
    # 168 one-minute rows span under 3 hours: a dense tape
    # graded as a week of H1 coverage.
    dense = pd.date_range("2026-12-12", periods=600, freq="min",
                          tz="UTC")
    assert plan_blocks(dense, np.ones(600, bool)) == []
    assert fresh_block_count(
        dense, now=pd.Timestamp("2026-12-20", tz="UTC")) == 0
    # A 6-day hole inside the block is missing coverage, not
    # a trading week (weekend+holiday is ~4 days at most).
    head = pd.date_range("2026-12-12", periods=84, freq="h",
                         tz="UTC")
    tail = pd.date_range(head[-1] + pd.Timedelta(days=6),
                         periods=84, freq="h", tz="UTC")
    holed = head.append(tail)
    assert plan_blocks(holed, np.ones(168, bool)) == []
    hourly = pd.date_range("2026-12-12", periods=400, freq="h",
                           tz="UTC")
    assert [len(b) for b in plan_blocks(
        hourly, np.ones(400, bool))] == [168, 168]


def test_fresh_labels_without_forward_bars_grade_nothing():
    from goldenswing.forecast.fresh_pipeline import evaluate_fresh
    # Frame ends exactly when the fresh block ends: the last
    # 24 labels claim outcomes from bars that are not in the
    # data (future bars graded as known).
    X, y_up, y_dn, atr, spread = _fresh_frame(n=1152)
    out = evaluate_fresh(X, y_up, y_dn, atr, spread,
                         fit_predict=_perfect)
    assert out["live_allowed"] is False
    assert out["blocks_evaluated"] == 0
    # Respelled duplicate feature columns are a second claim
    # on the same feature, not two features.
    X2, y2, yd2, atr2, spread2 = _fresh_frame()
    X2[" f"] = X2["f"]
    with pytest.raises(ValueError):
        evaluate_fresh(X2, y2, yd2, atr2, spread2,
                       fit_predict=_perfect)


def test_pass_payload_must_account_for_every_graded_row():
    from goldenswing.forecast.fresh_pipeline import fresh_gate_live
    assert fresh_gate_live(_honest_gate()) is True
    # Two blocks graded, only one block scored/abstained:
    # half the fresh rows vanish from the PASS accounting.
    assert fresh_gate_live(
        _honest_gate(blocks=2, graded=336)) is False
    # fired_up/fired_dn stated beside fired must sum to it.
    forged = _honest_gate()
    entry = forged["variants"]["expanding_all"]
    entry["fired_up"], entry["fired_dn"] = 40, 40
    assert fresh_gate_live(forged) is False
    entry["fired_up"], entry["fired_dn"] = 25, 15
    assert fresh_gate_live(forged) is True


def test_evaluate_frames_future_now_refused():
    from goldenswing.forecast.fresh_pipeline import evaluate_frames
    with pytest.raises(ValueError, match="future"):
        evaluate_frames({}, now=pd.Timestamp("2999-01-01",
                                             tz="UTC"))


# ── evidence TOCTOU: gate/book mutated mid-call ─────────────────

def test_gate_mutated_during_rank_read_mints_no_vote():
    from goldenswing.execution.forecast_evidence import forecast_block
    gate = _honest_gate()
    book = {"horizons": {"24": {"up": {
        "base_rate": 0.28, "n": 100, "bands": []}}}}

    class MutatingRanks:
        bar_time = "2026-12-12 00:00+00:00"

        def rank(self, horizon, word):
            # The gate is revoked and the book is forged
            # trusted while the ranks are being read.
            gate["live_allowed"] = False
            gate["status"] = "blocked"
            book.update(copy.deepcopy(_trusted_book()))
            return 92.0 if word == "up" else 40.0

    block = forecast_block(ranks=MutatingRanks(), direction=1,
                           horizon=24, fresh=True,
                           book_view=book, fresh_gate=gate)
    assert block["weighed"] is False
    assert block["fresh_gate"] == "blocked"


# ── trained artifact: secret, consistency, checkpoint TOCTOU ────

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


def test_artifact_validation_secret_and_consistency():
    from goldenswing.forecast.trained import _validate_artifact
    assert _validate_artifact(_artifact())[0] is True
    ok, reason = _validate_artifact(_artifact(version=SECRET))
    assert ok is False and SECRET not in reason
    ok, reason = _validate_artifact(
        _artifact(feature_set=SECRET))
    assert ok is False and SECRET not in reason
    # Respelled duplicate features / secret train window /
    # impossible base rates / absurd deadband are not an
    # artifact the trainer wrote.
    assert _validate_artifact(
        _artifact(features=["a", " a"]))[0] is False
    assert _validate_artifact(
        _artifact(train_start=SECRET))[0] is False
    assert _validate_artifact(
        _artifact(train_rows=SECRET))[0] is False
    entry = {"dir_model": _Model(), "deadband_pct": 0.1,
             "base_rates": {"dn": 0.9, "neutral": 0.9,
                            "up": 0.9}}
    assert _validate_artifact(
        _artifact(horizons={24: entry}))[0] is False
    entry = {"dir_model": _Model(), "deadband_pct": 1e9}
    assert _validate_artifact(
        _artifact(horizons={24: entry}))[0] is False
    entry = {"dir_model": _Model(), "deadband_pct": 0.1,
             "calibration": {"status": "calibrated",
                             "reason": SECRET}}
    assert _validate_artifact(
        _artifact(horizons={24: entry}))[0] is False


def test_stated_duplicate_horizon_and_render_suffix_secret():
    from goldenswing.forecast.trained import (
        render_prob_book_lines,
        stated_probabilities,
    )
    block = {"method": "x",
             "probabilities": {"state": "calibrated", "up": 0.8,
                               "dn": 0.1, "neutral": 0.1},
             "deadband_pct": 0.1}
    outlook = {"horizons": {24: block, "24": dict(block)}}
    # Two claims on one horizon: ambiguous, registers nothing.
    assert stated_probabilities(outlook) == {}
    lines = render_prob_book_lines(
        {"horizons": {"24": {"trained": {"n": 5, "ece": 0.1}}}},
        {24: "shadow — held by battery " + SECRET})
    assert SECRET not in "\n".join(lines)


def _dump_artifact(path, deadband):
    import joblib
    from sklearn.dummy import DummyClassifier
    model = DummyClassifier(strategy="prior")
    model.fit([[0.0], [1.0], [2.0]], [0, 1, 2])
    joblib.dump(_artifact(horizons={24: {
        "dir_model": model, "deadband_pct": deadband}}), path)


def test_checkpoint_ancestor_link_and_same_mtime_swap(tmp_path):
    from goldenswing.forecast.trained import TrainedOutlook
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    _dump_artifact(real_dir / "art.joblib", 0.1)
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    art, note = TrainedOutlook(link_dir / "art.joblib").artifact()
    assert art is None and "link" in note
    # Same-mtime replacement is a different artifact: the
    # mtime-only cache served the swapped-out model.
    path = tmp_path / "art.joblib"
    _dump_artifact(path, 0.1)
    svc = TrainedOutlook(path)
    art, _ = svc.artifact()
    assert art["horizons"][24]["deadband_pct"] == 0.1
    stamp = path.stat()
    swap = tmp_path / "swap.joblib"
    _dump_artifact(swap, 0.2)
    os.replace(swap, path)
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    art, _ = svc.artifact()
    assert art["horizons"][24]["deadband_pct"] == 0.2


def test_checkpoint_swap_during_load_reads_opened_file(
        tmp_path, monkeypatch):
    import joblib

    from goldenswing.forecast.trained import TrainedOutlook
    path = tmp_path / "art.joblib"
    _dump_artifact(path, 0.1)
    real_load = joblib.load

    def swapping_load(arg, *a, **kw):
        # TOCTOU: the path is swapped for a symlink to a
        # different artifact between check and load.
        evil = tmp_path / "evil.joblib"
        _dump_artifact(evil, 0.9)
        path.unlink()
        path.symlink_to(evil)
        return real_load(arg, *a, **kw)

    monkeypatch.setattr(joblib, "load", swapping_load)
    art, _note = TrainedOutlook(path).artifact()
    assert art is not None
    assert art["horizons"][24]["deadband_pct"] == 0.1


# ── mt5: threshold zero, mutating ranks, forged headline ────────

def test_mt5_threshold_zero_and_mutating_ranks_no_alert():
    from goldenswing.forecast.mt5 import (
        ForecastRanks,
        MT5Forecaster,
        format_forecast_alert,
        notable,
    )
    ranks = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 0.0}}, horizons=(24,))
    assert notable(ranks, threshold=0.0) is None
    text, _note = MT5Forecaster(
        bundle_path="x", threshold=0.0)._decide(
        ForecastRanks(
            bar_time="2026-01-01 00:00+00:00", close=4000.0,
            ranks={24: {"up": 0.0, "dn": 0.0},
                   72: {"up": 0.0, "dn": 0.0}},
            horizons=(24, 72)))
    assert text is None

    class MutatingRanks:
        bar_time = "2026-01-01 00:00+00:00"
        close = 4000.0
        horizons = (24,)

        def __init__(self):
            self.calls = 0

        def rank(self, horizon, direction):
            self.calls += 1
            # First read: up 95 / dn 10. Later reads flip.
            if self.calls <= 2:
                return 95.0 if direction == "up" else 10.0
            return 10.0 if direction == "up" else 95.0

    assert notable(MutatingRanks()) == ("up", 24, 95.0)
    # A headline rank the ranks never stated is not printed.
    honest = ForecastRanks(
        bar_time="2026-01-01 00:00+00:00", close=4000.0,
        ranks={24: {"up": 10.0, "dn": 5.0}}, horizons=(24,))
    text = format_forecast_alert(honest, headline=("up", 24, 99.0))
    assert "99" not in text
    assert "no gating rank" in text


def test_mt5_bundle_ancestor_link_refused(tmp_path):
    import joblib

    from goldenswing.forecast.mt5 import MT5Forecaster
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    joblib.dump({"junk": 1}, real_dir / "bundle.joblib")
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    bundle, note = MT5Forecaster(
        bundle_path=link_dir / "bundle.joblib")._load_bundle()
    assert bundle is None and "link" in note
    # A FIFO checkpoint is absent, never a blocking open.
    from goldenswing.forecast.trained import TrainedOutlook
    fifo = tmp_path / "fifo.joblib"
    os.mkfifo(fifo)
    assert TrainedOutlook(fifo).artifact()[0] is None
    assert MT5Forecaster(bundle_path=fifo)._load_bundle()[0] \
        is None


# ── trading / run report ────────────────────────────────────────

def test_trading_future_bars_and_respelled_probs_no_alert():
    from goldenswing.forecast.trading import standalone_alerts
    idx = pd.date_range("2035-01-01", periods=5, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": [4000.0] * 5, "high": [4004.0] * 5,
         "low": [3996.0] * 5, "close": [4000.0] * 5}, index=idx)
    probs = pd.DataFrame({"ens_up": [0.9] * 5,
                          "ens_dn": [0.1] * 5})
    assert standalone_alerts(df, probs, np.full(5, 10.0),
                             0.5, cooldown=1) == []
    df.index = pd.date_range("2026-01-01", periods=5, freq="h",
                             tz="UTC")
    probs[" ens_up"] = 0.1
    assert standalone_alerts(df, probs, np.full(5, 10.0),
                             0.5, cooldown=1) == []


def test_run_report_secret_injection_never_renders():
    from goldenswing.forecast.run import ForecastRun, build_report
    empty = pd.DataFrame(
        columns=["direction", "model", "auc", "n"])
    auc = pd.DataFrame([{"direction": SECRET, "model": SECRET,
                         "auc": 0.99, "n": 10}])
    book = {"trades": 1, "win_rate": 50.0, "pf": 1.0,
            "return_pct": 1.0, "max_dd_pct": 1.0,
            "sharpe": 1.0, "avg_r": 0.1}
    run = ForecastRun(
        bars=100, start=SECRET, end=SECRET, oof_bars=10,
        oof_start_bar=0, base_rate_up=0.3, base_rate_dn=0.3,
        auc=auc, quality_up=empty, quality_dn=empty,
        calib_up=empty, calib_dn=empty,
        gate={"full_book": book, "oof_signals": 1,
              "plain_oof_book": book, "gated": {}},
        standalone={}, control={})
    report = build_report(run)
    assert SECRET not in report


# ── scripts: CSV respelling, spread, secret values, measure ────

def test_scripts_frame_spread_and_respelled_columns():
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    idx = pd.date_range("2026-01-01", periods=3, freq="h",
                        tz="UTC")
    base = {"open": [4000.0] * 3, "high": [4004.0] * 3,
            "low": [3996.0] * 3, "close": [4000.0] * 3,
            "volume": [1.0] * 3}
    for mod in (gate_script, pipe_script):
        for spread in ([-1.0] * 3, [float("inf")] * 3):
            bad = pd.DataFrame({**base, "spread": spread},
                               index=idx)
            with pytest.raises(ValueError):
                mod._check_frame(bad, "bad.csv")
        for extra in ("Close", " close", "close\u200b", SECRET):
            bad = pd.DataFrame({**base, extra: [1.0] * 3},
                               index=idx)
            with pytest.raises(ValueError):
                mod._check_frame(bad, "bad.csv")
        good = pd.DataFrame({**base, "spread": [24.0] * 3},
                            index=idx)
        # Copy contract (8a CoW): checked frame equals the
        # caller's, never aliases/mutates it.
        checked = mod._check_frame(good, "ok.csv")
        assert checked is not good
        pd.testing.assert_frame_equal(checked, good)


def test_pipe_load_frames_respelled_csv_header(tmp_path):
    import forecast_fresh_pipeline as pipe_script
    (tmp_path / "mt5-M5-20260101.csv").write_text(
        "time,open,high,low,close, Close,volume\n"
        "2026-01-01 00:00,4000,4004,3996,4000,1,1\n")
    with pytest.raises(ValueError, match="(?i)respelled|corrupt"):
        pipe_script.load_frames(tmp_path)


def test_scripts_json_safe_secret_values_under_known_keys():
    import forecast_fresh_gate as gate_script
    import forecast_fresh_pipeline as pipe_script
    for mod in (gate_script, pipe_script):
        forged = {"status": SECRET, "live_variant": SECRET,
                  "detail": SECRET, "label": SECRET,
                  "fresh_start": SECRET, "blockers": [SECRET],
                  "verdict": SECRET, "system": SECRET}
        assert SECRET not in str(mod._json_safe(forged))
        honest = {"status": "live",
                  "live_variant": "expanding_all",
                  "blockers": ["friction"], "label": "B_fresh"}
        assert mod._json_safe(honest) == honest


def test_fresh_gate_measure_purge_and_label_exclusion():
    import forecast_fresh_gate as gate_script
    n = 200
    idx = pd.date_range("2026-01-01", periods=n, freq="h",
                        tz="UTC")
    X = pd.DataFrame({"f": np.linspace(-1, 1, n)}, index=idx)
    y_up = pd.Series((X["f"] > 0).astype(float), index=idx)
    train = np.zeros(n, bool)
    train[:100] = True
    hold = ~train
    # Train rows whose 24-bar label window reaches into the
    # holdout are leakage, however the masks are stated.
    with pytest.raises(ValueError):
        gate_script.measure(
            X, y_up, 1.0 - y_up, np.full(n, 10.0),
            np.full(n, 0.1), train, hold, "adjacent")
    train2 = np.zeros(n, bool)
    train2[:76] = True
    # Both outcomes claimed on every row: every fired signal
    # "hits" by construction.
    both = pd.Series(np.ones(n), index=idx)
    with pytest.raises(ValueError):
        gate_script.measure(
            X, both, both, np.full(n, 10.0), np.full(n, 0.1),
            train2, hold, "both")
    # A secret label never prints / journals as the system.
    out = gate_script.measure(
        X, y_up, 1.0 - y_up, np.full(n, 10.0), np.full(n, 0.1),
        np.zeros(n, bool), hold, SECRET)
    assert SECRET not in str(out)


def test_validate_journal_hardlink_refused(tmp_path):
    import validate_forecast as validate_script
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"x": 1}\n')
    hard = tmp_path / "hard.jsonl"
    os.link(journal, hard)
    assert validate_script.main(["--journal", str(hard)]) == 2


# ── composed rehearsal ──────────────────────────────────────────

def test_composed_forged_state_cannot_promote_to_vote(tmp_path):
    import forecast_fresh_pipeline as pipe_script

    from goldenswing.execution.forecast_evidence import (
        forecast_block,
        merge_into_evidence,
    )
    from goldenswing.forecast.fresh_pipeline import (
        evaluate_fresh,
        fresh_gate_live,
    )
    from goldenswing.forecast.trained import TrainedOutlook
    # Perfect scores on a dense tape + thin label tail.
    X, y_up, y_dn, atr, spread = _fresh_frame(
        n=3000, start="2026-12-01", freq="min")
    out = evaluate_fresh(X, y_up, y_dn, atr, spread,
                         fit_predict=_perfect)
    assert out["live_allowed"] is False
    # Unaccounted PASS payload + secret persistence.
    forged = _honest_gate(blocks=2, graded=336)
    forged["variants"]["expanding_all"]["verdict"]["gates"][
        "friction"]["detail"] = SECRET
    assert fresh_gate_live(forged) is False
    assert SECRET not in str(pipe_script._json_safe(forged))
    # Checkpoint behind a symlinked directory.
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    _dump_artifact(real_dir / "art.joblib", 0.1)
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    assert TrainedOutlook(
        link_dir / "art.joblib").artifact()[0] is None
    # Gate revoked mid-read: no vote, nothing merged.
    gate = _honest_gate()

    class MutatingRanks:
        bar_time = "2026-12-12 00:00+00:00"

        def rank(self, horizon, word):
            gate["status"] = "blocked"
            return 92.0 if word == "up" else 40.0

    block = forecast_block(
        ranks=MutatingRanks(), direction=1, horizon=24,
        fresh=True, book_view=_trusted_book(), fresh_gate=gate)
    assert block["weighed"] is False
    assert merge_into_evidence(
        {"supporting": []}, block) == {"supporting": []}
