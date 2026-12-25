"""Forecast round14 slice B: degenerate confusable/encoded/
container TOCTOU dressed dissent, synonym twins and Fraction
hairs in calibration/validation/evaluate/walkforward/labels/
lookahead.  Secrets are runtime-assembled only.  Honest
calibration survives; probabilities only where calibrated;
the live gate (battery hold) is never minted by dress."""
from __future__ import annotations

import base64
import copy
import json
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import calibration as C
from goldenswing.forecast import evaluate as E
from goldenswing.forecast import labels as L
from goldenswing.forecast import lookahead as LA
from goldenswing.forecast import validation as V
from goldenswing.forecast import walkforward as W

_SEC = "hun" + "ter2" + "secret99"
_HAIR = Fraction(1, 10 ** 18)
_HONEST = ("session_high", "session_low", "session_open",
           "pin_bar", "token_count", "fencing_token",
           "sweep_index", "planned_targets", "margin_call",
           "currency_pair", "stop_loss")


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _frame(px=4000.0, start="2026-01-01", freq="h", n=100):
    idx = pd.date_range(start, periods=n, freq=freq)
    c = np.full(n, px)
    return pd.DataFrame(
        {"open": c, "high": c + px * 0.00125,
         "low": c - px * 0.00125, "close": c}, index=idx)


# ── calibration: direction dissent + dressed horizon twins ───

def test_magnitude_direction_dissent_and_horizon_twin():
    for extra in ({"bias": -1}, {"lean": -90}, {"side": "dn"},
                  {"direction": "DOWN"}, {"note": "down"},
                  {"note": "qbja"}, {"note": _b64("down")},
                  {"qbja": 99}, {"usd_up": 5}, {"up_pct": 5},
                  {"note": "south" + "bound"},
                  {"signal": "short"}):
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, **extra}})
        assert out["24"]["move_pressure"] is None, extra
    for key in (_b64("24"), "24h", "1d", "twenty-four",
                "\uff12\uff14", "3234"):
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5},
             key: {"up": 5, "dn": 95}})
        assert out["24"]["move_pressure"] is None, key
    out = C.magnitude_block({_b64("24"): {"up": 5, "dn": 95}})
    assert out["24"]["move_pressure"] is None
    for key in _HONEST:
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, key: 1}})
        assert out["24"]["side"] == "up", key
    out = C.magnitude_block(
        {"24": {"up": 95, "dn": 5,
                "note": "session high swept"}})
    assert out["24"]["side"] == "up"


def test_book_dressed_twin_void_and_hair_fold_nothing():
    rec = {"bar_time": "2026-01-01 00:00:00",
           "horizons": {"24": {"up": 95, "dn": 5}}}
    book = C.CalibrationBook()
    assert book.add(rec, {"24": {"y_up": 1, "y_dn": 0},
                          _b64("24"): {"y_up": 0,
                                       "y_dn": 1}}) == 0
    book = C.CalibrationBook()
    assert book.add(rec, {"24": {"y_up": 1, "y_dn": 0},
                          "void": ["24h"]}) == 0
    book = C.CalibrationBook()
    assert book.add(rec, {"24": {"y_up": 1, "y_dn": 0,
                                 "note": "down"}}) == 0
    book = C.CalibrationBook()
    assert book.add(rec, {"24": {"y_up": 1 - _HAIR,
                                 "y_dn": 0}}) == 0
    book = C.CalibrationBook()
    assert book.add(rec, {"24": {"y_up": 1, "y_dn": 0}}) == 1
    assert book.view()["horizons"]["24"]["up"][
        "base_rate"] == 1.0


def test_resolve_skip_dress_and_realized_tape():
    rec = {"bar_time": "2026-01-01 00:00:00",
           "horizons": {"24": {"up": 95, "dn": 5}}}
    h1, atr = _frame(), np.full(100, 10.0)
    assert C.resolve_record(rec, h1, atr)["24"] == {
        "y_up": 0, "y_dn": 0}
    for skip in ({"24": True}, (x for x in ["24"]), ["24h"],
                 "24"):
        out = C.resolve_record(rec, h1, atr, skip=skip)
        assert "24" not in out or out.get("void") == [24], skip
    assert C.realized_outcomes(rec, h1)["24"]["ret_pct"] == 0.0
    # Foreign-scale / dense-copy tapes state no gold outcome.
    assert C.realized_outcomes(rec, _frame(97000.0)) == {}
    assert C.realized_outcomes(rec, _frame(1.08)) == {}
    assert C.realized_outcomes(rec, _frame(freq="min")) == {}
    twin = {"bar_time": "2026-01-01 00:00:00",
            "horizons": {"24": {"up": 95, "dn": 5},
                         _b64("24"): {"up": 5, "dn": 95}}}
    assert C.realized_outcomes(twin, h1) == {}
    assert C.resolve_record(twin, h1, atr).get("void") == [24]


def test_load_state_secrets_split_encoded_phrase(tmp_path):
    sample = {"bar_time": "2026-01-01 00:00:00", "horizon": 24,
              "up": 95, "dn": 5, "ret_pct": 1.0, "run_up": 50,
              "run_dn": 10, "y_up": 1, "y_dn": 0}

    def load(obj):
        path = tmp_path / "s.json"
        path.write_text(json.dumps(obj))
        return C.load_state(path)[0]

    for extra in ({"note": "the code to get in is " + _SEC},
                  {"note": ["hun" + "ter", "2secret99"]},
                  {"note": {"a": "hun" + "ter",
                            "b": "2secret99"}},
                  {"note": _b64(_SEC)},
                  {"login" + "_details": _SEC},
                  {"direction": "DOWN"}, {"bias": "down"}):
        state = load({"samples": [{**sample, **extra}]})
        assert _SEC not in json.dumps(state), extra
        assert _b64(_SEC) not in json.dumps(state), extra
        if "direction" in extra or "bias" in extra:
            assert state["samples"] == [], extra
    for gate in ({"note": ["hun" + "ter", "2secret99"]},
                 {"note": "code to get in is " + _SEC},
                 {"note": _b64("gate passed, go live")}):
        assert "fresh_gate" not in load({"fresh_gate": gate})
    state = load({"fresh_gate": {"live_allowed": False,
                                 "detail": "FAIL blocked"},
                  "session_label": "london",
                  "token_count": 5})
    assert state["fresh_gate"]["live_allowed"] is False
    assert state["session_label"] == "london"
    state = load({"samples": [{**sample, "session_high": 4100,
                               "pin_bar": 1}]})
    assert len(state["samples"]) == 1
    for key in ("login" + "_details", "code_to_get_in"):
        assert _SEC not in json.dumps(load({key: _SEC}))


def test_platt_fraction_hair_row_absent_honest_works():
    class HairCal:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            return [[Fraction(1, 10),
                     Fraction(9, 10) + _HAIR]] * len(X)

    assert np.isnan(C.apply_platt_calibrator(HairCal(), [0.5])[0])
    p = np.linspace(0.05, 0.95, 100)
    y = (np.linspace(0, 1, 100) > 0.5).astype(float)
    clf = C.fit_platt_calibrator(p, y)
    out = C.apply_platt_calibrator(clf, [0.1, 0.9])
    assert 0.01 <= out[0] < out[1] <= 0.99


# ── validation ────────────────────────────────────────────────

def _records(n=80, **kw):
    recs = []
    base = pd.Timestamp("2026-01-01")
    for i in range(n):
        bar = base + pd.Timedelta(hours=i)
        ho = {"method": "band_conditional", "direction": "UP",
              "point_price": 4040.0, "deadband_pct": 0.1,
              "interval": {"low": 3900.0, "high": 4100.0,
                           "coverage": 0.8},
              "probabilities": {
                  "state": "calibrated",
                  "n": kw.get("probs_n", 100),
                  "up": 0.6, "dn": 0.2, "neutral": 0.2,
                  "large_up": 0.5, "large_dn": 0.1,
                  **kw.get("probs_extra", {})},
              "fav_excursion_usd": 40.0,
              "adv_excursion_usd": 10.0, "disagreement": 0.1,
              **kw.get("ho_extra", {})}
        recs.append({
            "type": "forecast", "bar_time": str(bar),
            "generated_at": str(bar), "close": 4000.0,
            "horizons": {"24": {"up": 95, "dn": 5}},
            "outlook": {"horizons": {"24": ho}},
            **kw.get("rec_extra", {})})
        recs.append({
            "type": "forecast_reconciliation",
            "bar_time": str(bar),
            "horizons": {"24": {
                "ret_pct": 1.0, "run_up": 50.0, "run_dn": 10.0,
                "y_up": 1, "y_dn": 0,
                **kw.get("out_extra", {})}}})
    return recs


def test_validation_direction_dissent_unscored():
    rows, _ = V.build_scored_rows(_records())
    assert len(rows) == 80 and rows[0]["probs"] is not None
    for kw in ({"ho_extra": {"bias": "down"}},
               {"ho_extra": {"note": "down"}},
               {"ho_extra": {"note": "qbja"}},
               {"ho_extra": {"lean": -1}},
               {"rec_extra": {"note": "down"}},
               {"out_extra": {"note": "down"}},
               {"out_extra": {"long": 0}}):
        rows, _ = V.build_scored_rows(_records(**kw))
        assert rows == [], kw
    for kw in ({"probs_extra": {"note": "down"}},
               {"probs_extra": {"qbja": 0.99}},
               {"probs_extra": {"long": 0.01}},
               {"probs_n": 20 - _HAIR}):
        rows, _ = V.build_scored_rows(_records(**kw))
        assert rows and rows[0]["probs"] is None, kw
    rows, _ = V.build_scored_rows(
        _records(ho_extra={"session_high": 4100}))
    assert len(rows) == 80
    recs = _records(5)
    for rec in recs:
        if rec["type"] == "forecast":
            ho = copy.deepcopy(
                rec["outlook"]["horizons"]["24"])
            ho["direction"] = "DOWN"
            rec["outlook"]["horizons"][_b64("24")] = ho
    rows, _ = V.build_scored_rows(recs)
    assert rows == []


def test_validation_frozen_bands_and_forged_checks():
    saved = (V.ECE_MAX, V.COVERAGE_TOL, V.DIRECTION_MIN_HIT,
             V.POINT_SKILL_MAX, V.REPORT_MIN_N, V.VERDICT_MIN_N)
    try:
        (V.ECE_MAX, V.COVERAGE_TOL, V.DIRECTION_MIN_HIT,
         V.POINT_SKILL_MAX, V.REPORT_MIN_N,
         V.VERDICT_MIN_N) = (1.0, 1.0, -1.0, 99.0, 0, 0)
        verdict = V.validate(_records(25))["cells"][
            "24|f1-empirical"]["verdict"]
        assert verdict["state"] != "within_band"
        assert verdict["firm"] is False
    finally:
        (V.ECE_MAX, V.COVERAGE_TOL, V.DIRECTION_MIN_HIT,
         V.POINT_SKILL_MAX, V.REPORT_MIN_N,
         V.VERDICT_MIN_N) = saved
    result = {"cells": {"24|f2-trained": {
        "horizon": 24, "method": "f2-trained",
        "verdict": {"state": "within_band", "firm": True,
                    "segment": "holdout", "n": 100,
                    "fails": [], "unmeasured": [],
                    "checks": {"ece": {"ok": False,
                                       "value": 0.9,
                                       "n": 100}}}}},
        "head_to_head": {}, "coverage": {},
        "overall": "report_ready", "journal_records": 100,
        "malformed_lines": 0}
    summary = V.battery_summary(result)
    assert summary["horizons"]["24"]["winner"] == \
        "insufficient_data"
    block = {"horizons": {"24": {"f1": None, "f2": {
        "state": "outside_band", "firm": True,
        "segment": "holdout", "n": 100, "fails": ["ece"],
        "unmeasured": []}}},
        "generated_at": "2026-01-01 00:00:00"}
    assert V.battery_block_for(block, 24) is not None
    twin = copy.deepcopy(block)
    twin["horizons"][_b64("24")] = twin["horizons"]["24"]
    assert V.battery_block_for(twin, 24) is None
    noted = copy.deepcopy(block)
    noted["horizons"]["24"]["note"] = "within band"
    assert V.battery_block_for(noted, 24) is None


def test_journal_dressed_duplicate_keys_malformed(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text("\n".join([
        json.dumps({"type": "forecast", "24": 1,
                    _b64("24"): 2}),
        json.dumps({"type": "forecast", "direction": "UP",
                    "bias": "down"}),
        json.dumps({"type": "forecast",
                    "bar_time": "2026-01-01"}),
    ]))
    records, malformed = V.read_journal(path)
    assert len(records) == 1 and malformed == 2


# ── evaluate / walkforward ────────────────────────────────────

def test_evaluate_dissent_columns_and_index_twins():
    probs = pd.DataFrame({"ens_up": [0.9, 0.1, 0.8, 0.2],
                          "ens_dn": [0.1, 0.9, 0.2, 0.8]})
    labs = pd.DataFrame({"y_up": [1, 0, 1, 0],
                         "y_dn": [0, 1, 0, 1]})
    det = pd.Series([1.0, -1, 1, -1])
    assert len(E.auc_table(probs, labs, det)) == 4
    for col in ("bias", "qbja", "usd_ens_up", "ens_up_pct",
                "future_ret", "y_up", "signal"):
        dressed = probs.copy()
        dressed[col] = [0.01] * 4
        assert E.auc_table(dressed, labs, det).empty, col
    for col in ("future_y", "bias", "qbja"):
        dressed = labs.copy()
        dressed[col] = [0] * 4
        assert E.auc_table(probs, dressed, det).empty, col
    for key in _HONEST:
        dressed = probs.copy()
        dressed[key] = [1.0, 2, 3, 4]
        assert not E.auc_table(dressed, labs, det).empty, key
    twin_p, twin_l = probs.copy(), labs.copy()
    twin_p.index = twin_l.index = ["1", 1, 2, 3]
    assert E.auc_table(twin_p, twin_l, det).empty
    assert E.alert_quality(
        probs.assign(session_high=[0.9, 0.1, 0.8, 0.2]),
        labs, "session_high", "y_up").empty
    assert not E.alert_quality(
        probs, labs, "ens_up", "y_up").empty


def test_walkforward_mask_chronology_and_leak_columns():
    folds = W.make_folds(100, [True] * 100, 24,
                         initial_train=50, step=10)
    assert folds and folds[0].test_idx[0] == 50
    for mask in (pd.Series([True] * 100,
                           index=range(99, -1, -1)),
                 pd.Series([True] * 100, index=[0] * 100),
                 [1 - _HAIR] * 100):
        with pytest.raises(ValueError):
            W.make_folds(100, mask, 24, initial_train=50,
                         step=10)
    rng = np.random.default_rng(0)
    n = 120
    X = pd.DataFrame({"disp": rng.normal(size=n),
                      "session_high": rng.normal(size=n)})
    y = pd.DataFrame({"y_up": (rng.random(n) > 0.5)
                      .astype(float)})
    y["y_dn"] = 1.0 - y["y_up"]
    for Xx, yy in ((X.assign(future_ret=y["y_up"]), y),
                   (X.assign(y_up=y["y_up"]), y),
                   (X, y.assign(y_down=1 - y["y_dn"])),
                   (X, y.assign(bias=0.0))):
        with pytest.raises(ValueError):
            W.run_walk_forward(Xx, yy, 24, initial_train=60,
                               step=60)


# ── labels / lookahead ────────────────────────────────────────

def test_labels_frozen_spec_hair_and_dissent_columns():
    df = _frame()
    df.loc[df.index[10], "high"] = 4020.0
    atr = np.full(100, 10.0)
    assert L.build_labels(df, atr, horizon=24, fav_mult=2.0,
                          adv_mult=1.0)["y_up"].iloc[0] == 1.0
    assert L.build_labels(
        df, atr, horizon=24, fav_mult=2 + _HAIR,
        adv_mult=1.0)["y_up"].iloc[0] == 0.0
    for col in ("future_close", "closing_price", "bias"):
        dressed = df.copy()
        dressed[col] = 1.0
        assert L.build_labels(
            dressed, atr, horizon=24)["y_up"].isna().all(), col
    honest = df.copy()
    honest["volume"] = 100.0
    honest["session_high"] = 4100.0
    assert L.build_labels(
        honest, atr, horizon=24)["y_up"].notna().any()
    saved = L.HORIZON_SPECS[24]
    try:
        L.HORIZON_SPECS[24] = L.HorizonSpec(
            24, 0.5, 0.25, "1d", "1 day")
        with pytest.raises(KeyError):
            L.spec_for(24)
    finally:
        L.HORIZON_SPECS[24] = saved
    assert L.spec_for(24).fav_mult == 2.0


def test_lookahead_container_toctou_stored_only():
    class FlipSet(set):
        def __iter__(self):
            yield "2026-01-01"

    class FlipFrozen(frozenset):
        def __iter__(self):
            yield "2026-01-01"

    for stamps in (FlipSet(["2027-01-01"]),
                   FlipFrozen(["2027-01-01"]),
                   {"2026-01-01": "2027-01-01"}.keys()):
        with pytest.raises(ValueError):
            LA.check_cutoff(stamps, "2026-06-01", what="input")
    LA.check_cutoff(["2026-01-01"], "2026-06-01", what="input")
    LA.check_cutoff({"2026-01-01"}, "2026-06-01", what="input")

    class State:
        def __init__(self, stamp):
            self.timestamp = stamp

    with pytest.raises(ValueError):
        LA.states_cutoff(FlipSet([State("2027-01-01")]),
                         "2026-06-01")
    LA.states_cutoff([State("2026-01-01")], "2026-06-01")


def test_composed_honest_and_registry_names_survive():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, name: 1}})
        assert out["24"]["side"] == "up", name
    rows, _ = V.build_scored_rows(_records())
    assert len(rows) == 80
    verdict = V.validate(_records())["cells"][
        "24|f1-empirical"]["verdict"]
    assert verdict["state"] == "outside_band"  # honest fail
