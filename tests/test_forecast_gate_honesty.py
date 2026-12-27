"""Forecast gate honesty (forecast lane 2026-12-12): NaN or
impossible measurements must never PASS, the fresh verdict
payload must persist as JSON, friction counts fired signals,
and a forged/inconsistent fresh_gate state never weighs."""
import json
import math

import numpy as np
import pandas as pd

from goldenswing.execution.forecast_evidence import forecast_block
from goldenswing.forecast.fresh_pipeline import due_blocks, evaluate_fresh, select_live
from goldenswing.forecast.governance import evaluate_gates

NAN = float("nan")
GOOD = {
    "oos":{"n_holdout": 100, "auc_up": 0.60, "auc_dn": 0.60,
         "horizon": 24},
    "calibration": {"n": 100, "ece": 0.05},
    "friction": {"n_signals": 50, "n_refused": 2, "hit_rate": 0.60},
    "stability": {"chunks": [{"n": 34, "auc": 0.60},
                             {"n": 33, "auc": 0.60},
                             {"n": 33, "auc": 0.60}],
                  "pooled_auc": 0.60}}


def _verdict(**over):
    kw = {k: (dict(v) if isinstance(v, dict) else v)
          for k, v in GOOD.items()}
    kw.update(over)
    return evaluate_gates(system="probe", **kw)


def test_good_measurements_pass():
    assert _verdict()["live_allowed"] is True


def test_nan_measurements_never_pass():
    for over in (
            {"oos": {**GOOD["oos"], "auc_up": NAN}},
            {"oos": {**GOOD["oos"], "auc_dn": NAN}},
            {"calibration": {"n": 100, "ece": NAN}},
            {"friction": {**GOOD["friction"], "hit_rate": NAN}},
            {"stability": {"chunks": [{"n": 34, "auc": NAN},
                                          {"n": 33, "auc": NAN},
                                          {"n": 33, "auc": NAN}],
                           "pooled_auc": NAN}}):
        v = _verdict(**over)
        assert v["live_allowed"] is False, over
        assert v["status"] == "blocked"


def test_impossible_measurements_never_pass():
    for over in (
            {"oos": {**GOOD["oos"], "auc_up": 1.5}},
            {"calibration": {"n": 100, "ece": -0.5}},
            {"friction": {**GOOD["friction"], "hit_rate": 1.5}},
            {"friction": {"n_signals": 10, "n_refused": 50,
                          "hit_rate": 0.9}},
            {"stability": {"chunks": [{"n": 34, "auc": 9.0},
                                          {"n": 33, "auc": 9.0},
                                          {"n": 33, "auc": 9.0}],
                           "pooled_auc": 9.0}}):
        assert _verdict(**over)["live_allowed"] is False, over


class _Ranks:
    bar_time = "2026-12-12T00:00:00+00:00"

    def rank(self, horizon, word):
        return 90.0 if word == "up" else 10.0


_BOOK = {"horizons": {"24": {"up": {"base_rate": 0.3, "n": 100, "bands": [
    {"band": "80-90", "n": 30, "rate": 0.6, "lift": 2.0}]}}}}


def _block(fresh_gate):
    return forecast_block(ranks=_Ranks(), direction=1, horizon=24,
                          fresh=True, book_view=_BOOK,
                          fresh_gate=fresh_gate)


def test_forged_fresh_gate_never_weighs():
    for forged in ({"live_allowed": True},
                   {"live_allowed": True, "status": "blocked",
                    "live_variant": "expanding_all"},
                   {"live_allowed": True, "status": "live"},
                   {"live_allowed": True, "status": "live",
                    "live_variant": "not_a_variant"}):
        block = _block(forged)
        assert block["weighed"] is False, forged
        assert block["fresh_gate"] == "blocked"



def _honest_gate():
    """Full evaluate_fresh PASS payload shape — the only
    shape fresh_gate_live trusts (deep validation)."""
    # Measured values a real evaluate_gates PASS carries —
    # fresh_gate_live cross-checks them against thresholds.
    measured = {
        "out_of_sample": {"n_holdout": 168, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65,
                     "spread_source":
                         "h1_bar_spread_points_x_bound_"
                         "symbol_point",
                     "n_tick_median": 0, "n_bar_spread": 40},
        "stability": {"chunks": [{"n": 56, "auc": 0.68}] * 3,
                      "pooled_auc": 0.69}}
    gates = {name: {"verdict": "PASS", "detail": "ok",
                    "measured": measured[name]}
             for name in measured}
    live_entry = {
        "n_scored": 168, "abstained": 0, "fit_failures": 0,
        "auc_up": 0.70, "auc_dn": 0.68, "ece_up": 0.03,
        "fired": 40, "hit_rate": 0.65,
        "verdict": {"live_allowed": True, "status": "live",
                    "blockers": [], "gates": gates}}
    blocked_entry = {
        "n_scored": 168, "abstained": 0, "fit_failures": 0,
        "auc_up": 0.50, "auc_dn": 0.50, "ece_up": 0.20,
        "fired": 0, "hit_rate": None,
        "verdict": {"live_allowed": False,
                    "status": "blocked",
                    "blockers": ["out_of_sample"],
                    "gates": {}}}
    payload = {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "provenance": {
                "verified": True,
                "kind": "mt5_export_verified",
                "label": "verified", "source_count": 5,
                "sources_sha256": [c * 64 for c in "abcde"],
                "frame_sources_sha256":
                    [c * 64 for c in "12345"],
                "cap_timestamp": __import__(
                    "datetime").datetime.now(
                    __import__("datetime").timezone.utc
                    ).isoformat(),
                "evaluated_frame_sources_sha256":
                    [c * 64 for c in "6789a"],
                "evaluated_rows": [10000, 5000, 1000, 300, 100],
                "evaluated_last_bar_close": [
                    __import__("datetime").datetime.now(
                        __import__("datetime").timezone.utc
                    ).isoformat()] * 5,
        "evaluated_first_bar_open": [
            "2020-01-01T00:00:00+00:00"] * 5,
                "key_id": __import__(
                    "goldenswing.forecast.provenance",
                    fromlist=["identity_key_id"]
                ).identity_key_id("t" * 40),
                "manifest_hash": "f" * 64,
                "verification_hash": "0" * 64,
                "bundle_hash": None,
                "captured_at": None, "demo_scope": None,
                "demo_bundle_hash": None,
                "demo_captured_at": None, "demo_key_id": None,
                "demo_gap_seconds": None,
                "demo_max_gap_seconds": None,
                "demo_identity_change_declared": [],
                "account_environment": "demo",
                "symbol_name": "XAUUSDm",
                "symbol_digits": 3, "symbol_point": 0.001,
                "terminal_build": 4755,
                "identity_binding_version": None,
                "demo_identity_binding_version": None,
                "capture_authenticity_proven": False,
                "claim_scope":
                    "consistency_only_not_capture_authenticity",
                "attestation_hmac": None},
            "evidence_level": "verified_provenance",
            "friction_spread_source":
                "h1_bar_spread_points_x_bound_symbol_point",
            "blocks_evaluated": 1, "fresh_rows_graded": 168,
            "variants": {
                "expanding_all": live_entry,
                "trend_matched": blocked_entry,
                "vol_matched": blocked_entry,
                "trend_vol_matched": blocked_entry}}
    import os
    os.environ.setdefault(
        "GS_TERMINAL_IDENTITY_KEY", "t" * 40)
    from goldenswing.forecast.provenance import sign_payload
    payload["provenance"]["attestation_hmac"] = \
        sign_payload(payload)
    return payload

def test_honest_fresh_gate_weighs():
    block = _block(_honest_gate())
    assert block["weighed"] is True
    assert block["fresh_gate"] == "live"


def test_select_live_requires_consistent_verdict():
    variants = {"expanding_all": {"verdict": {
        "live_allowed": True, "status": "blocked"}}}
    assert select_live(variants) is None
    variants["expanding_all"]["verdict"]["status"] = "live"
    assert select_live(variants) == "expanding_all"


def test_fresh_payload_json_persistable_and_friction_counts():
    rng = np.random.default_rng(0)
    n = 600
    idx = pd.date_range("2026-11-01", periods=n, freq="h",
                        tz="UTC")
    X = pd.DataFrame({"a": rng.normal(size=n)}, index=idx)
    yu = (rng.random(n) > 0.5).astype(float)
    yd = 1.0 - yu

    def fit_predict(Xv, yu_, yd_, mask, rows):
        return (np.full(len(rows), 0.7), np.full(len(rows), 0.2),
                np.full(len(rows), 0.7))

    out = evaluate_fresh(
        X, yu, yd, np.ones(n), np.full(n, 0.2),
        fit_predict=fit_predict,
        fresh_start=pd.Timestamp("2026-11-10", tz="UTC"),
        block_bars=100)
    json.dumps(out)  # calibration state save must not die
    entry = out["variants"]["expanding_all"]
    assert isinstance(entry["fired"], int)
    # spread/atr = 0.2 > 0.10: every fired signal refused, so
    # n_signals (fired total) == n_refused, ratio exactly 1.
    fric = entry["verdict"]["gates"]["friction"]["measured"]
    assert fric["n_signals"] == entry["fired"]
    assert fric["n_refused"] == entry["fired"]
    assert math.isclose(fric["refused_ratio"], 1.0)


def test_due_blocks_uses_attempted_trigger():
    # Evaluation graded fewer blocks than the H1 trigger count
    # (MTF frame dropped rows): do not re-run every cycle.
    state = {"blocks_evaluated": 1, "trigger_blocks": 2}
    assert due_blocks(state, 2) is False
    assert due_blocks(state, 3) is True
    assert due_blocks({"blocks_evaluated": 1}, 2) is True
