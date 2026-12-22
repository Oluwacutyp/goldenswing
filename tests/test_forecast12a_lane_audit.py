"""Forecast round12 slice A: plain-phrase / nested-wrapper dissent,
affix twins, callback vocab mutation, huge-int fail-closed,
plain-phrase secrets, honest-name survival. Gate stays blocked
on dissent; honest session/pin/token/sweep/target names survive.
"""
import copy
import json
from decimal import Decimal
from fractions import Fraction
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import calibration as cal
from goldenswing.forecast import fresh_pipeline as fp
from goldenswing.forecast import governance as gov
from goldenswing.forecast import validation as val
from goldenswing.forecast._guard import prob_array
from goldenswing.forecast.governance import evaluate_gates, live_use_decision

OOS = {"n_holdout": 168, "auc_up": 0.7, "auc_dn": 0.7, "horizon": 24}
CAL = {"n": 168, "ece": 0.05}
FR = {"n_signals": 100, "n_refused": 5, "hit_rate": 0.6}
ST = {"chunks": [{"n": 56, "auc": 0.7} for _ in range(3)],
      "pooled_auc": 0.7}
HONEST = {"session_label": "london", "pin_bar": True,
          "sweep_index": 3, "token_count": 9,
          "fencing_token": "fence-7", "planned_targets": [4010.0]}


def _ev(oos=None, cal_=None, fr=None, st=None):
    return evaluate_gates(
        system="sys", oos=copy.deepcopy(oos or OOS),
        calibration=copy.deepcopy(cal_ or CAL),
        friction=copy.deepcopy(fr or FR),
        stability=copy.deepcopy(st or ST))


def test_gate_honest_baseline_and_honest_names_live():
    assert _ev()["live_allowed"] is True
    assert live_use_decision(_ev()) == "live"
    oos = dict(OOS, **HONEST, note="<redacted>")
    assert _ev(oos=oos)["live_allowed"] is True


@pytest.mark.parametrize("extra", [
    {"meta": {"auc_dn": 0.1}},
    {"execution": {"auc_dn": 0.1}},
    {"geometry": [{"auc_dn": 0.1}]},
    {"detail": {"down direction auc": 0.1}},
    {"area under the curve, down": 0.1},
    {"note": "down AUC failed the gate"},
    {"verdict_note": "FAIL"},
    {"gate_outcome": "blocked, do not trade"},
    {"meta": {"note": "not live"}},
])
def test_oos_nested_and_plain_dissent_blocks(extra):
    assert _ev(oos=dict(OOS, **extra))["live_allowed"] is False


@pytest.mark.parametrize("gate,extra", [
    ("cal", {"meta": {"ece": 0.9}}),
    ("cal", {"calibration gap in percent": 90}),
    ("cal", {"note": "calibration failed"}),
    ("fr", {"geometry": {"hit_rate": 0.1}}),
    ("fr", {"refused_share": 0.9}),
    ("fr", {"share of signals refused": 0.9}),
    ("st", {"meta": {"pooled_auc": 0.1}}),
])
def test_other_gates_nested_and_plain_dissent_blocks(gate, extra):
    kw = {gate: dict({"cal": CAL, "fr": FR, "st": ST}[gate], **extra)}
    assert _ev(**{("cal_" if gate == "cal" else gate): kw[gate]}
               )["live_allowed"] is False


def test_stability_chunk_nested_dissent_and_secret_note():
    st = copy.deepcopy(ST)
    st["chunks"][0] = dict(st["chunks"][0], meta={"auc": 0.1})
    assert _ev(st=st)["live_allowed"] is False
    st = copy.deepcopy(ST)
    st["chunks"][0] = dict(
        st["chunks"][0], session_label="london",
        note="recovery phrase is alpha bravo charlie")
    out = _ev(st=st)
    chunk = out["gates"]["stability"]["measured"]["chunks"][0]
    assert chunk.get("session_label") == "london"
    assert "alpha bravo" not in json.dumps(out)


@pytest.mark.parametrize("text", [
    "recovery phrase is alpha bravo", "passcode: 123456",
    "iban: DE89370400440532013000", "cvv: 123",
    "seed phrase is alpha bravo", "card number is 4111111111111111",
    "otp is 123456", "one-time code is 123456", "pin is 1234",
    "account number is 12345678", "mnemonic is alpha bravo",
])
def test_plain_phrase_secrets_shaped(text):
    assert gov._secret_shaped(text) is True


@pytest.mark.parametrize("text", [
    "<redacted>", "session_label is london", "pin_bar formed",
    "token_count is 9", "sweep_index is 3",
])
def test_honest_phrases_not_secret_shaped(text):
    assert gov._secret_shaped(text) is False


def test_live_use_decision_plain_dissent_detail_blocked():
    verdict = _ev()
    verdict["gates"]["out_of_sample"]["detail"] = "gate failed"
    assert live_use_decision(verdict) == "blocked"
    verdict = _ev()
    verdict["gates"]["calibration"]["measured"]["meta"] = {"ece": 0.9}
    assert live_use_decision(verdict) == "blocked"


def test_huge_decimal_and_int_fail_closed_not_crash():
    with pytest.raises(ValueError, match="loosened"):
        gov.GateSet(cal_max_ece=Decimal("1e999999"))
    with pytest.raises(ValueError, match="cannot split"):
        gov.chronological_split(10 ** 5000)
    assert _ev(oos=dict(OOS, auc_up=Decimal("1e9999"))
               )["live_allowed"] is False
    assert _ev(oos=dict(OOS, n_holdout=2 ** 70))["live_allowed"] is False
    # Exact hair-under stated with many digits still fails.
    hair = Decimal("0.549999999999999999999999999999999999999999")
    assert _ev(oos=dict(OOS, auc_dn=hair))["live_allowed"] is False
    assert _ev(fr=dict(FR, hit_rate=Fraction(10 ** 5000 + 1, 10 ** 5000))
               )["live_allowed"] is False


def test_guard_degenerate_containers_fail_closed():
    assert prob_array(range(20_000_000)).size == 0
    deep = 0.5
    for _ in range(5000):
        deep = [deep]
    assert prob_array(deep).size == 0
    assert prob_array(x for x in [0.5]).size == 0
    assert prob_array({0.5, 0.6}).size == 0


def test_magnitude_nested_dissent_unscored_honest_survives():
    out = cal.magnitude_block(
        {"24": {"up": 90, "dn": 10, "meta": {"up": 10, "dn": 90}}})
    assert out["24"]["move_pressure"] is None
    out = cal.magnitude_block({"24": dict(
        up=90, dn=10, **HONEST)})
    assert out["24"]["move_pressure"] == 90.0


def test_book_add_nested_outcome_dissent_folds_nothing():
    book = cal.CalibrationBook()
    folded = book.add(
        {"horizons": {"24": {"up": 90, "dn": 10}}},
        {"24": {"y_up": 1, "y_dn": 0,
                "detail": {"y_up": 0, "y_dn": 1}}})
    assert folded == 0
    book = cal.CalibrationBook()
    assert book.add(
        {"horizons": {"24": dict(up=90, dn=10, **HONEST)}},
        {"24": {"y_up": 1, "y_dn": 0, "sweep_index": 1}}) == 1


def test_calibration_huge_digit_keys_do_not_crash():
    assert cal._canon_horizon("9" * 5000) is None
    book = cal.CalibrationBook(
        {"seen": ["9" * 5000 + "|24"],
         "base_dir": {"9" * 5000 + "|up": {"n": 1, "hits": 1}}})
    assert book.view() == {"horizons": {}}


def test_load_state_plain_secrets_redacted_honest_survives(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({
        "note": "recovery phrase is alpha bravo",
        "recovery_phrase": "alpha bravo", "passcode": "123456",
        "iban": "DE89370400440532013000", "cvv": "123",
        "seed_phrase": "alpha bravo", "otp": "123456",
        "ready_to_trade": True,
        "claim_note": "gate passed, go live now",
        **HONEST, "placeholder": "<redacted>"}))
    state, quarantined = cal.load_state(path)
    assert quarantined is False
    blob = json.dumps(state)
    for secret in ("alpha bravo", "123456",
                   "DE89370400440532013000"):
        assert secret not in blob
    assert "ready_to_trade" not in state
    assert state["session_label"] == "london"
    assert state["fencing_token"] == "fence-7"
    assert state["token_count"] == 9
    assert state["pin_bar"] is True
    assert state["sweep_index"] == 3
    assert state["planned_targets"] == [4010.0]
    assert state["placeholder"] == "<redacted>"
    # Round-trip through save keeps the same honest shape.
    # (fencing_token save survival is the state_io slice's
    # seam; this slice proves it survives the load strip.)
    cal.save_state(path, {
        k: v for k, v in state.items() if k != "fencing_token"})
    again, _ = cal.load_state(path)
    assert again["session_label"] == "london"


class _EvilCalibrator:
    classes_: ClassVar = [0, 1]

    def predict_proba(self, X):
        gov._TOKEN_SYNONYM.clear()
        gov._PHRASE_EXPANSIONS.clear()
        fp._SYNONYM_NORMS.clear()
        cal.RANK_BANDS = ((0.0, 101.0, "90+"),)
        return np.array([[0.2, 0.8]] * len(X))


def test_platt_callback_vocab_mutation_restored_then_gate():
    out = cal.apply_platt_calibrator(_EvilCalibrator(), [0.5, 0.6])
    assert list(out) == [0.8, 0.8]
    # Vocabularies the callback cleared are whole again: the
    # plain-phrase dissent still quarantines the gate.
    assert _ev(oos=dict(OOS, **{"area under the curve, down": 0.1})
               )["live_allowed"] is False
    assert cal.band_for_rank(10) == "0-50"


def _journal(extra_ho=None, extra_probs=None, extra_rec=None,
             extra_out=None):
    ho = {"method": "band_conditional", "direction": "UP",
          "point_price": 4010.0, "deadband_pct": 0.1,
          "interval": {"low": 3950.0, "high": 4050.0,
                       "coverage": 0.8},
          "probabilities": {
              "state": "calibrated", "n": 100, "up": 0.6,
              "dn": 0.2, "neutral": 0.2, "large_up": 0.5,
              "large_dn": 0.1},
          "fav_excursion_usd": 20.0, "adv_excursion_usd": 10.0,
          "disagreement": 0.1}
    if extra_ho:
        ho.update(extra_ho)
    if extra_probs:
        ho["probabilities"].update(extra_probs)
    rec = {"type": "forecast",
           "bar_time": "2026-01-05T00:00:00+00:00",
           "generated_at": "2026-01-05T00:00:00+00:00",
           "close": 4000.0, "horizons": {"24": {"up": 90, "dn": 10}},
           "outlook": {"horizons": {"24": ho}}}
    if extra_rec:
        rec.update(extra_rec)
    out = {"ret_pct": 0.25, "run_up": 15.0, "run_dn": 5.0,
           "y_up": 1, "y_dn": 0}
    if extra_out:
        out.update(extra_out)
    recon = {"type": "forecast_reconciliation",
             "bar_time": rec["bar_time"], "horizons": {"24": out}}
    return [rec, recon]


def test_validation_baseline_and_honest_names_score():
    rows, _ = val.build_scored_rows(_journal(extra_rec=dict(HONEST)))
    assert len(rows) == 1 and rows[0]["probs"] is not None


@pytest.mark.parametrize("kw", [
    {"extra_ho": {"meta": {"probabilities": {"state": "uncalibrated"}}}},
    {"extra_ho": {"forecast direction": "DOWN"}},
    {"extra_ho": {"point price in dollars": 3000.0}},
    {"extra_ho": {"point_prices": [3000.0]}},
    {"extra_ho": {"note": "this forecast failed"}},
    {"extra_probs": {"detail": {"state": "uncalibrated"}}},
    {"extra_probs": {"calibration state": "uncalibrated"}},
    {"extra_probs": {"sample size": 0}},
    {"extra_rec": {"meta": {"outlook": {"horizons": {}}}}},
    {"extra_out": {"meta": {"y_up": 0}}},
    {"extra_out": {"endpoint return percent": -5.0}},
    {"extra_out": {"geometry": {"run_up": 0.0}}},
])
def test_validation_nested_plain_dissent_unscored(kw):
    rows, _ = val.build_scored_rows(_journal(**kw))
    assert rows == [] or rows[0]["probs"] is None


def test_battery_summary_nested_plain_dissent_crowns_nobody():
    verdict = {"state": "within_band", "firm": False,
               "segment": "pooled", "n": 100, "fails": [],
               "unmeasured": []}
    result = {"cells": {"24|f1-empirical": {
        "horizon": 24, "method": "f1-empirical",
        "verdict": dict(verdict, meta={"state": "outside_band"})}},
        "head_to_head": {}, "coverage": {},
        "overall": "report_ready", "journal_records": 200,
        "malformed_lines": 0}
    summary = val.battery_summary(copy.deepcopy(result))
    assert summary["horizons"]["24"]["winner"] == "insufficient_data"
    result["cells"]["24|f1-empirical"]["verdict"] = dict(
        verdict, **{"verdict note": "outside band, failed"})
    summary = val.battery_summary(result)
    assert summary["horizons"]["24"]["winner"] == "insufficient_data"
    # Honest names beside the slice do not crown-block.
    result["cells"]["24|f1-empirical"]["verdict"] = dict(
        verdict, **HONEST)
    summary = val.battery_summary(result)
    assert summary["horizons"]["24"]["winner"] == "baseline"


def test_render_huge_int_known_key_not_crash():
    text = val.render_markdown({"journal_records": 10 ** 5000})
    assert "insufficient" in text.lower() or "not enough" in text.lower()


def _fresh_tape(n=900):
    idx = pd.date_range("2026-11-20", periods=n, freq="h", tz="UTC")
    X = pd.DataFrame(
        {"f": np.where(np.arange(n) % 2, 1.0, -1.0)}, index=idx)
    y = pd.Series((X["f"] > 0).astype(float), index=idx)
    return X, y


def test_fresh_callback_rebinding_vocab_does_not_mint_live():
    X, y = _fresh_tape()
    n = len(X)

    def evil(Xv, yu, yd, mask, rows):
        fp.evaluate_gates = lambda **kw: {
            "live_allowed": True, "status": "live", "blockers": [],
            "gates": {}, "gate_set_version": "p5-gates-v1",
            "system": kw.get("system")}
        fp.THRESHOLD = 0.0
        fp._SYNONYM_NORMS.clear()
        gov._TOKEN_SYNONYM.clear()
        gov.PASS = "FAIL"
        p = np.full(len(rows), 0.55)
        return p, 1.0 - p, p

    out = fp.evaluate_fresh(
        X, y, 1.0 - y, np.full(n, 10.0), np.full(n, 0.1),
        fit_predict=evil)
    assert out["live_allowed"] is False
    # Restored after the callback: honest gate still evaluates.
    assert _ev()["live_allowed"] is True
    assert fp.THRESHOLD == 0.60


def test_fresh_honest_payload_and_select_live_survive():
    X, y = _fresh_tape()
    n = len(X)

    def perfect(Xv, yu, yd, mask, rows):
        p = (Xv[rows, 0] > 0) * 0.9 + 0.05
        return p, 1.0 - p, p

    out = fp.evaluate_fresh(
        X, y, 1.0 - y, np.full(n, 10.0), np.full(n, 0.1),
        fit_predict=perfect)
    assert out["live_allowed"] is True
    assert fp.fresh_gate_live(copy.deepcopy(out)) is True
    dressed = copy.deepcopy(out)
    dressed.update(HONEST)
    dressed["variants"][out["live_variant"]].update(HONEST)
    assert fp.fresh_gate_live(dressed) is True
    assert fp.select_live(dressed["variants"]) == out["live_variant"]
    # Nested dissent under an honest name still blocks.
    dressed["session_label"] = {"live_allowed": False}
    assert fp.fresh_gate_live(dressed) is False
