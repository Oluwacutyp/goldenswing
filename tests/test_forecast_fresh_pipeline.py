"""Post-Dec-11 fresh-data pipeline: prequential blocks, predeclared
regime variants, honest PASS or blocked. No holdout tuning."""
import numpy as np
import pandas as pd

from goldenswing.execution.forecast_evidence import forecast_block
from goldenswing.forecast.fresh_pipeline import (
    BLOCK_BARS,
    FRESH_START,
    VARIANTS,
    due_blocks,
    evaluate_fresh,
    plan_blocks,
    regime_labels,
    select_live,
)


def _frame(n=1400):
    times = pd.date_range("2026-11-01", periods=n, freq="h",
                          tz="UTC")
    rng = np.random.default_rng(7)
    X = pd.DataFrame({"f": rng.normal(size=n)}, index=times)
    y_up = pd.Series((X["f"] > 0).astype(float), index=times)
    y_dn = 1.0 - y_up
    return X, y_up, y_dn, np.full(n, 10.0), np.full(n, 0.24)


def _perfect_fit(Xv, y_up, y_dn, train_mask, rows):
    p_up = (Xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
    return p_up, 1.0 - p_up, p_up


def test_blocks_are_post_dec11_labelled_and_complete_only():
    X, *_rest = _frame()
    blocks = plan_blocks(X.index, known=np.ones(len(X), bool))
    assert blocks
    for block in blocks:
        assert len(block) == BLOCK_BARS
        assert X.index[block[0]] >= FRESH_START
    # partial tail never evaluated
    total = sum(len(b) for b in blocks)
    fresh = int((X.index >= FRESH_START).sum())
    assert total <= fresh < total + BLOCK_BARS


def test_prequential_train_never_sees_block_or_its_labels():
    X, y_up, y_dn, atr, spread = _frame()
    seen = []

    def spy(Xv, yu, yd, train_mask, rows):
        seen.append((int(np.flatnonzero(train_mask).max()),
                     int(rows.min())))
        return _perfect_fit(Xv, yu, yd, train_mask, rows)

    evaluate_fresh(X, y_up, y_dn, atr, spread,
                   fit_predict=spy)
    assert seen
    for train_max, block_min in seen:
        assert train_max + 24 < block_min  # horizon purge


def _verified_token():
    import hashlib, json, os
    os.environ["GS_TERMINAL_IDENTITY_KEY"] = "t" * 40
    from goldenswing.forecast.provenance import (
        attest_export_report, bind_export_identity,
        frame_sources, identity_key_id,
        mint_export_provenance)
    _block, _b = bind_export_identity({
        "terminal_build": 4755, "server": "FixtureServer-Demo",
        "login": 12345678, "environment": "demo",
        "currency": "USD", "symbol": "XAUUSDm",
        "digits": 3, "point": 0.001}, "t" * 40)
    assert not _b
    import pandas as _pd
    _idx = _pd.date_range("2026-12-01", periods=10,
                          freq="h", tz="UTC")
    _frame = _pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "spread": 20.0}, index=_idx)
    _frames = {tf: _frame.copy()
               for tf in ("M5", "M15", "H1", "H4", "D1")}
    report = {
        "fit_for_remeasure": True, "live_allowed": False,
        "promotion_authorized": False, "blockers": [],
        "export_files": [
            {"timeframe": tf, "sha256": c * 64}
            for tf, c in zip(
                ("M5", "M15", "H1", "H4", "D1"), "abcde")],
        "manifest_claims": {
            "manifest_hash": "f" * 64,
            "manifest_hash_valid": True},
        "export_identity": _block, "identity_bound": True,
        "frame_sources": frame_sources(_frames)}
    report["verification_hash"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    report["key_id"] = identity_key_id("t" * 40)
    report["report_attestation_hmac"] = attest_export_report(
        report, "t" * 40)
    token = mint_export_provenance(report, _frames)
    assert token is not None
    return token


VERIFIED_PROVENANCE = _verified_token()


def test_honest_pass_selects_first_predeclared_variant():
    X, y_up, y_dn, atr, spread = _frame()
    # Public evaluate_fresh is measurement only: a token
    # beside caller-supplied X/y never goes live.
    public = evaluate_fresh(
        X, y_up, y_dn, atr, spread,
        fit_predict=_perfect_fit,
        provenance=VERIFIED_PROVENANCE)
    assert public["live_allowed"] is False
    assert public["provenance"]["label"] == \
        "fixture_or_unverified"
    # Gate arithmetic via the producer core evaluate_frames
    # uses after rechecking the frame binding.
    from goldenswing.forecast.fresh_pipeline import (
        _evaluate_fresh_core)
    import datetime as _dt
    _now = _dt.datetime.now(_dt.timezone.utc).isoformat()
    out = _evaluate_fresh_core(
        X, y_up, y_dn, atr, spread,
        fit_predict=_perfect_fit,
        provenance=VERIFIED_PROVENANCE,
        evaluated={
            "cap_timestamp": _now,
            "evaluated_frame_sources_sha256":
                VERIFIED_PROVENANCE.frame_source_hashes,
            "evaluated_rows": [10000, 5000, 1000, 300, 100],
            "evaluated_last_bar_close": [_now] * 5,
            "evaluated_first_bar_open":
                ["2020-01-01T00:00:00+00:00"] * 5})
    assert out["live_allowed"] is True
    assert out["live_variant"] == VARIANTS[0]["name"]
    assert out["fresh_start"] == str(FRESH_START)
    # No regimes supplied: matched variants abstain on unknown
    # regimes instead of re-grading expanding_all as a pass.
    assert out["variants"]["expanding_all"]["verdict"][
        "live_allowed"] is True
    for name in ("trend_matched", "vol_matched",
                 "trend_vol_matched"):
        assert out["variants"][name]["n_scored"] == 0
        assert out["variants"][name]["verdict"][
            "live_allowed"] is False


def test_anti_predictive_stays_blocked_no_flip():
    X, y_up, y_dn, atr, spread = _frame()

    def anti(Xv, yu, yd, train_mask, rows):
        p_up, p_dn, p_cal = _perfect_fit(
            Xv, yu, yd, train_mask, rows)
        return 1.0 - p_up, 1.0 - p_dn, 1.0 - p_cal

    out = evaluate_fresh(X, y_up, y_dn, atr, spread,
                         fit_predict=anti)
    assert out["live_allowed"] is False
    assert out["live_variant"] is None
    assert select_live(out["variants"]) is None


def test_regime_labels_are_causal():
    close = pd.Series(np.linspace(100, 200, 600))
    atr = pd.Series(np.ones(600))
    a = regime_labels(close, atr)
    close2 = close.copy()
    close2.iloc[400:] *= 0.5  # future crash must not move past
    b = regime_labels(close2, atr)
    pd.testing.assert_series_equal(
        a["trend"].iloc[:400], b["trend"].iloc[:400])
    # Unknown is its own label (trend 0 before EMA200 warms,
    # vol -1 before the ATR median warms) — never up/calm.
    assert set(a["trend"].dropna().unique()) <= {-1, 0, 1}
    assert set(a["vol"].dropna().unique()) <= {-1, 0, 1}
    assert a["trend"].iloc[-1] == 1 and a["vol"].iloc[-1] in (0, 1)


def test_due_only_when_a_new_complete_block_accumulates():
    assert due_blocks(state={}, n_blocks=0) is False
    assert due_blocks(state={}, n_blocks=1) is True
    assert due_blocks(state={"blocks_evaluated": 1},
                      n_blocks=1) is False
    assert due_blocks(state={"blocks_evaluated": 1},
                      n_blocks=2) is True


class _Ranks:
    bar_time = "2026-12-12 00:00+00:00"

    def rank(self, horizon, word):
        return 92.0 if word == "up" else 40.0


def _trusted_book():
    bands = [{"band": "80-90", "n": 15, "rate": 0.40},
             {"band": "90+", "n": 10, "rate": 0.50}]
    return {"horizons": {"24": {"up": {
        "base_rate": 0.28, "n": 100, "bands": bands}}}}


def test_vote_blocked_until_fresh_gate_passes():
    hot = _Ranks()
    for gate in (None, {"live_allowed": False}):
        b = forecast_block(ranks=hot, direction=1, horizon=24,
                           fresh=True, book_view=_trusted_book(),
                           fresh_gate=gate)
        assert b["weighed"] is False
        assert b["fresh_gate"] == "blocked"
    # A shallow forged payload is not a PASS: the vote reads
    # only a deep-consistent evaluate_fresh payload.
    b = forecast_block(ranks=hot, direction=1, horizon=24,
                       fresh=True, book_view=_trusted_book(),
                       fresh_gate={"live_allowed": True,
                                   "status": "live",
                                   "live_variant": "expanding_all"})
    assert b["weighed"] is False
    assert b["fresh_gate"] == "blocked"
    X, y_up, y_dn, atr, spread = _frame()
    from goldenswing.forecast.fresh_pipeline import (
        _evaluate_fresh_core)
    import datetime as _dt
    honest = _evaluate_fresh_core(
        X, y_up, y_dn, atr, spread,
        fit_predict=_perfect_fit,
        provenance=VERIFIED_PROVENANCE,
        evaluated={
            "cap_timestamp": _dt.datetime.now(
                _dt.timezone.utc).isoformat(),
            "evaluated_frame_sources_sha256":
                VERIFIED_PROVENANCE.frame_source_hashes,
            "evaluated_rows": [10000, 5000, 1000, 300, 100],
            "evaluated_last_bar_close": [
                _dt.datetime.now(
                    _dt.timezone.utc).isoformat()] * 5,
            "evaluated_first_bar_open":
                ["2020-01-01T00:00:00+00:00"] * 5})
    assert honest["live_allowed"] is True
    b = forecast_block(ranks=hot, direction=1, horizon=24,
                       fresh=True, book_view=_trusted_book(),
                       fresh_gate=honest)
    assert b["weighed"] is True
    assert b["fresh_gate"] == "live"


def test_synthetic_passing_tape_without_provenance_stays_blocked():
    # Regression: a synthetic tape clearing every gate is a
    # measurement, never live, without verified provenance.
    from goldenswing.forecast.fresh_pipeline import (
        fresh_gate_live)
    X, y_up, y_dn, atr, spread = _frame()
    for provenance in (None, {}, {"verified": True,
                                  "kind": "mt5_live",
                                  "sources": []},
                       {"verified": False,
                        "kind": "mt5_export_verified",
                        "sources": [{"sha256": "a" * 64}]},
                       {"verified": True,
                        "kind": "mt5_export_verified",
                        "sources": [{"sha256": "a" * 64}]}):
        out = evaluate_fresh(X, y_up, y_dn, atr, spread,
                             fit_predict=_perfect_fit,
                             provenance=provenance)
        assert out["variants"]["expanding_all"]["verdict"][
            "live_allowed"] is True  # gate arithmetic passes
        assert out["live_allowed"] is False
        assert out["live_variant"] is None
        assert out["status"] == "blocked"
        assert out["provenance"]["label"] == \
            "fixture_or_unverified"
        assert "fixture_or_unverified" in out["evidence_level"]
        assert fresh_gate_live(out) is False
