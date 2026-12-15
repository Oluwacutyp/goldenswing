"""Forecast4 slice A lane audit: cross-field impossible
fresh-gate payloads, select_live blockers, validation
backfill/dedupe-by-instant, shallow live_use_decision.

Honest shapes (real evaluate_fresh payload and the hand-built
honest payload the evidence tests carry) must stay live.
"""
import copy

from goldenswing.forecast.fresh_pipeline import (
    fresh_gate_live,
    select_live,
)
from goldenswing.forecast.governance import (
    evaluate_gates,
    live_use_decision,
)
from goldenswing.forecast.validation import build_scored_rows


def _honest():
    measured = {
        "out_of_sample": {"n_holdout": 168, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.68}] * 3,
                      "pooled_auc": 0.69}}
    gates = {name: {"verdict": "PASS", "detail": "ok",
                    "measured": copy.deepcopy(measured[name])}
             for name in measured}
    live = {
        "n_scored": 168, "abstained": 0, "fit_failures": 0,
        "auc_up": 0.70, "auc_dn": 0.68, "ece_up": 0.03,
        "fired": 40, "hit_rate": 0.65,
        "verdict": {"live_allowed": True, "status": "live",
                    "blockers": [], "gates": gates}}
    blocked = {
        "n_scored": 168, "abstained": 0, "fit_failures": 0,
        "auc_up": 0.50, "auc_dn": 0.50, "ece_up": 0.20,
        "fired": 0, "hit_rate": None,
        "verdict": {"live_allowed": False, "status": "blocked",
                    "blockers": ["out_of_sample"], "gates": {}}}
    return {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "fresh_start": "2026-12-12 00:00:00+00:00",
            "block_bars": 168,
            "blocks_evaluated": 1, "fresh_rows_graded": 168,
            "variants": {
                "expanding_all": live,
                "trend_matched": copy.deepcopy(blocked),
                "vol_matched": copy.deepcopy(blocked),
                "trend_vol_matched": copy.deepcopy(blocked)}}


def _live(p):
    return p["variants"]["expanding_all"]


def _meas(p, gate):
    return _live(p)["verdict"]["gates"][gate]["measured"]


def test_honest_payload_stays_live():
    assert fresh_gate_live(_honest()) is True
    bare = _honest()
    del bare["fresh_start"], bare["block_bars"]
    assert fresh_gate_live(bare) is True


def test_fresh_gate_cross_field_impossible_blocked():
    def refused_over(p):
        _meas(p, "friction").update(n_refused=41,
                                    refused_ratio=0.0)

    def ratio_mismatch(p):
        _meas(p, "friction").update(n_refused=4,
                                    refused_ratio=0.0)

    def ratio_mismatch2(p):
        _meas(p, "friction").update(refused_ratio=0.05)

    mutations = [
        refused_over, ratio_mismatch, ratio_mismatch2,
        # counts beyond graded / scored
        lambda p: _meas(p, "out_of_sample").update(n_holdout=999),
        lambda p: _meas(p, "calibration").update(n=999),
        lambda p: _meas(p, "friction").update(n_signals=999),
        lambda p: _live(p).update(n_scored=999),
        lambda p: _live(p).update(abstained=999),
        lambda p: _live(p).update(abstained=1),
        lambda p: _live(p).update(fired=999),
        lambda p: _live(p).update(fit_failures=1),
        lambda p: p["variants"]["trend_matched"].update(
            n_scored=999),
        # entry vs measured mismatch
        lambda p: _live(p).update(auc_up=0.71),
        lambda p: _live(p).update(auc_dn=0.69),
        lambda p: _live(p).update(ece_up=0.04),
        lambda p: _live(p).update(hit_rate=0.66),
        lambda p: _live(p).update(fired=39),
        lambda p: _meas(p, "out_of_sample").update(auc_up=0.71),
        lambda p: _meas(p, "calibration").update(ece=0.04),
        # ece_dn, wherever it is stated
        lambda p: _live(p).update(ece_dn=0.99),
        lambda p: _meas(p, "calibration").update(ece_dn=0.99),
        # pooled auc inconsistent with the direction AUCs
        lambda p: _meas(p, "stability").update(pooled_auc=0.99),
        lambda p: _meas(p, "stability").update(pooled_auc=0.10),
        lambda p: _meas(p, "stability").pop("pooled_auc"),
        # identity fields of the predeclared design
        lambda p: p.update(fresh_start="2026-01-01 00:00:00+00:00"),
        lambda p: p.update(block_bars=100),
        lambda p: _live(p)["verdict"].update(
            gate_set_version="p5-gates-v999"),
        lambda p: _live(p)["verdict"].update(
            system="forecast-fresh-trend_matched"),
        # chunks: exactly 3, summing to n_scored, array_split
        # sizes (differ by at most one)
        lambda p: _meas(p, "stability").update(
            chunks=[{"n": 42, "auc": 0.68}] * 4),
        lambda p: _meas(p, "stability").update(
            chunks=[{"n": 84, "auc": 0.68}] * 2),
        lambda p: _meas(p, "stability").update(chunks=[
            {"n": 50, "auc": 0.68}, {"n": 56, "auc": 0.68},
            {"n": 62, "auc": 0.68}]),
        lambda p: _meas(p, "stability").update(chunks=[
            {"n": 40, "auc": 0.68}, {"n": 64, "auc": 0.68},
            {"n": 64, "auc": 0.68}]),
        # hit rate no integer hit count can produce
        lambda p: (_live(p).update(hit_rate=0.66),
                   _meas(p, "friction").update(hit_rate=0.66)),
        # float counts are not counts
        lambda p: p.update(blocks_evaluated=1.0),
        lambda p: p.update(fresh_rows_graded=168.0),
        lambda p: p.update(block_bars=168.0),
        lambda p: _live(p).update(n_scored=168.0),
        lambda p: _live(p).update(fired=40.0),
        lambda p: _meas(p, "out_of_sample").update(
            n_holdout=168.0),
        lambda p: _meas(p, "out_of_sample").update(horizon=24.0),
        lambda p: _meas(p, "calibration").update(n=168.0),
        lambda p: _meas(p, "friction").update(n_signals=40.0),
        lambda p: _meas(p, "friction").update(n_refused=0.0),
        lambda p: _meas(p, "stability").update(chunks=[
            {"n": 56.0, "auc": 0.68}] * 3),
    ]
    for mutate in mutations:
        forged = _honest()
        mutate(forged)
        assert fresh_gate_live(forged) is False, mutate


def test_select_live_blockers_skip_variant():
    variants = {
        "expanding_all": {"verdict": {
            "live_allowed": True, "status": "live",
            "blockers": ["friction"]}},
        "trend_matched": {"verdict": {
            "live_allowed": True, "status": "live",
            "blockers": []}}}
    assert select_live(variants) == "trend_matched"
    variants["trend_matched"]["verdict"]["blockers"] = "friction"
    assert select_live(variants) is None
    variants["expanding_all"]["verdict"]["blockers"] = []
    assert select_live(variants) == "expanding_all"


def _good_verdict():
    return evaluate_gates(
        system="forecast-fresh-expanding_all",
        oos={"n_holdout": 168, "auc_up": 0.70, "auc_dn": 0.68,
             "horizon": 24},
        calibration={"n": 168, "ece": 0.03},
        friction={"n_signals": 40, "n_refused": 0,
                  "hit_rate": 0.65},
        stability={"chunks": [{"n": 56, "auc": 0.68}] * 3,
                   "pooled_auc": 0.68})


def test_live_use_decision_not_shallow():
    assert live_use_decision(_good_verdict()) == "live"
    shallow = {"live_allowed": True, "status": "live"}
    assert live_use_decision(shallow) == "blocked"
    for mutate in (
            lambda v: v.update(blockers=["friction"]),
            lambda v: v.update(gate_set_version="p5-gates-v999"),
            lambda v: v.pop("gate_set_version"),
            lambda v: v["gates"].pop("friction"),
            lambda v: v["gates"]["friction"].update(
                verdict="FAIL"),
            lambda v: v["gates"]["out_of_sample"]["measured"]
            .update(auc_up=0.10),
            lambda v: v["gates"]["friction"]["measured"].update(
                n_refused=41),
            lambda v: v["gates"]["stability"]["measured"].update(
                chunks=[{"n": 42, "auc": 0.68}] * 4),
            lambda v: v["gates"]["calibration"]["measured"]
            .update(n=168.0),
    ):
        forged = _good_verdict()
        mutate(forged)
        assert live_use_decision(forged) == "blocked", mutate


def _forecast(bar, generated, point=4010.0):
    ho = {"direction": "UP", "point_price": point,
          "interval": None, "fav_excursion_usd": 40.0,
          "adv_excursion_usd": 10.0, "disagreement": 0.1,
          "probabilities": {"state": "uncalibrated"},
          "method": "band_conditional", "deadband_pct": 0.5,
          "barriers": None}
    return {"type": "forecast", "cadence": "H1",
            "generated_at": generated, "bar_time": bar,
            "close": 4000.0,
            "horizons": {"24": {"up": 80.0, "dn": 20.0}},
            "outlook": {"horizons": {"24": ho}}}


def _recon(bar):
    return {"type": "forecast_reconciliation", "bar_time": bar,
            "horizons": {"24": {"y_up": 1, "y_dn": 0,
                                "ret_pct": 1.0, "run_up": 40.0,
                                "run_dn": 10.0}}}


def test_validation_generated_after_bar_is_backfill():
    bar = "2026-01-01 00:00:00"
    rows, _ = build_scored_rows(
        [_forecast(bar, bar), _recon(bar)])
    assert len(rows) == 1
    # One hour after the decision bar is inside the horizon
    # but the statement was not made at the bar: backfill.
    rows, cov = build_scored_rows(
        [_forecast(bar, "2026-01-01 01:00:00"), _recon(bar)])
    assert rows == []
    assert cov["horizons_unresolved"] == 1


def test_validation_dedupe_by_instant_not_string():
    recs = [
        _forecast("2026-01-01 00:00:00", "2026-01-01 00:00:00",
                  point=4010.0),
        # Same instant, different string: a duplicate, not a
        # second bar.
        _forecast("2026-01-01T01:00:00+01:00",
                  "2026-01-01T01:00:00+01:00", point=4999.0),
        # Reconciliation for the same instant in yet another
        # representation must join the first forecast.
        _recon("2026-01-01T00:00:00+00:00"),
    ]
    rows, cov = build_scored_rows(recs)
    assert cov["forecast_bars"] == 1
    assert cov["bars_reconciled"] == 1
    assert len(rows) == 1
    assert rows[0]["point_price"] == 4010.0
