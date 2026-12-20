"""Forecast round10 slice A: degenerate-input audit.

New shapes beyond rounds 1-9: compound/synonym/plural/
reversed/small-caps metric & gate vocabulary beside passing
measurements, container dress hiding dissent, callback/
property TOCTOU on the frozen gate set, duplicate identity
in rotating encodings minting calibration n, boundary
dressing (hair-under-gate printed as passing, Decimal/
Fraction/longdouble rounding across a threshold), secret
dress journaled in gate detail/notes, restore shapes the
writer cannot produce, and BaseException behaviour of
forged callbacks.  The live gate stays honestly blocked:
no threshold weakening, honest passing still passes,
honest blocked stays blocked with exact reasons.
"""
from __future__ import annotations

import base64
import copy
import json
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import governance as gov
from goldenswing.forecast.calibration import (
    CalibrationBook,
    apply_platt_calibrator,
    load_state,
    magnitude_block,
)
from goldenswing.forecast.evaluate import alert_quality, auc_table
from goldenswing.forecast.friction import measure_friction
from goldenswing.forecast.governance import (
    GateSet,
    evaluate_gates,
    live_use_decision,
)

# Runtime-assembled secret fixture: no literal token shape.
SECRET = "".join(  # noqa: FLY002 — assembled fixture
    ["hunter", "2", "plain", "value"])


def _honest():
    return {
        "system": "sys-1",
        "oos": {"n_holdout": 168, "auc_up": 0.62,
                "auc_dn": 0.60, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.05},
        "friction": {"n_signals": 42, "n_refused": 2,
                     "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.60}] * 3,
                      "pooled_auc": 0.60}}


def test_honest_passing_still_passes_and_blocked_stays():
    verdict = evaluate_gates(**_honest())
    assert verdict["live_allowed"] is True
    assert verdict["blockers"] == []
    assert live_use_decision(verdict) == "live"
    kw = _honest()
    kw["oos"]["auc_dn"] = 0.50
    kw["stability"]["pooled_auc"] = 0.50
    blocked = evaluate_gates(**kw)
    assert blocked["live_allowed"] is False
    assert "out_of_sample" in blocked["blockers"]
    assert live_use_decision(blocked) == "blocked"


# ------------------------------------------------ synonym vocabulary

@pytest.mark.parametrize("gate,key", [
    ("oos", "auc_down"), ("oos", "down_auc"),
    ("oos", "aucs_dn"), ("oos", "auc_dn_value"),
    ("oos", "value_auc_dn"), ("oos", "nd_cua"),
    ("oos", "ᴀᴜᴄ_ᴅɴ"), ("oos", "dn_auc"),
    ("oos", "holdout_n"), ("oos", "n_holdouts"),
    ("oos", "aucDn2"),
    ("calibration", "ece_down"), ("calibration", "down_ece"),
    ("calibration", "eces"), ("calibration", "ece_value"),
    ("calibration", "calibration_ece"),
    ("calibration", "expected_calibration_error"),
    ("friction", "hit_rates"), ("friction", "hits_rate"),
    ("friction", "hit_rate_value"),
    ("friction", "refused_ratios"),
    ("friction", "refusal_ratio"), ("friction", "n_signal"),
    ("friction", "signals_n"),
    ("stability", "pooled_aucs"),
    ("stability", "pooled_auc_value"),
    ("stability", "chunk_auc"), ("stability", "aucs"),
    ("stability", "stability_auc"),
])
def test_synonym_metric_sibling_cannot_mint_live(gate, key):
    kw = _honest()
    kw[gate][key] = 0.10
    verdict = evaluate_gates(**kw)
    assert verdict["live_allowed"] is False, (gate, key)
    assert live_use_decision(verdict) == "blocked"


@pytest.mark.parametrize("key", ["aucs", "auc_down", "down_auc"])
def test_synonym_chunk_sibling_cannot_mint_live(key):
    kw = _honest()
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.60, key: 0.10},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    assert evaluate_gates(**kw)["live_allowed"] is False


@pytest.mark.parametrize("pair", [
    {"up": 50, "dn": 40, "down": 99},
    {"up": 50, "dn": 40, "rank_up": 99},
    {"up": 50, "dn": 40, "upward": 99},
    {"up": 50, "dn": 40, "long": 99},
    {"up": 50, "dn": 40, "ups": 99},
    {"up": 50, "dn": 40, "pu": 99},
])
def test_magnitude_synonym_sibling_unscored(pair):
    out = magnitude_block({"24": pair})
    assert out["24"]["move_pressure"] is None


def test_calibration_synonym_outcome_and_void_fold_nothing():
    book = CalibrationBook()
    folded = book.add(
        {"horizons": {"24": {"up": 90, "dn": 10}}},
        {"24": {"y_up": 0, "y_dn": 0, "y_down": 1}})
    assert folded == 0
    book = CalibrationBook()
    folded = book.add(
        {"horizons": {"24": {"up": 90, "dn": 10}}},
        {"24": {"y_up": 1, "y_dn": 0}, "voided": [24]})
    assert folded == 0


def test_evaluate_synonym_columns_refused():
    idx = pd.date_range("2026-01-01", periods=4, freq="h",
                        tz="UTC")
    probs = pd.DataFrame(
        {"ens_up": [.9, .8, .2, .1],
         "ens_down": [.1, .2, .8, .9]}, index=idx)
    labels = pd.DataFrame(
        {"y_up": [1, 1, 0, 0], "y_down": [0, 0, 1, 1]},
        index=idx)
    out = auc_table(probs, labels,
                    pd.Series([1., 1, -1, -1], index=idx))
    assert out.empty


# ------------------------------------------------ containers

def test_container_dress_cannot_mint_live():
    for chunks in ((c for c in [{"n": 56, "auc": 0.60}] * 3),
                   {1, 2, 3}):
        kw = _honest()
        kw["stability"]["chunks"] = chunks
        assert evaluate_gates(**kw)["live_allowed"] is False
    kw = _honest()
    kw["oos"]["auc_up"] = (x for x in [0.99])
    assert evaluate_gates(**kw)["live_allowed"] is False
    # Tuple chunks are a stored container: honest shape.
    kw = _honest()
    kw["stability"]["chunks"] = tuple(kw["stability"]["chunks"])
    assert evaluate_gates(**kw)["live_allowed"] is True


def _frames():
    idx = pd.date_range("2026-01-01", periods=4, freq="h",
                        tz="UTC")
    probs = pd.DataFrame({"ens_up": [.9, .8, .2, .1]},
                         index=idx)
    labels = pd.DataFrame({"y_up": [1, 1, 0, 0]}, index=idx)
    return probs, labels


def test_alert_threshold_container_dress():
    probs, labels = _frames()
    # A dict's keys are not a threshold statement.
    assert alert_quality(probs, labels, "ens_up", "y_up",
                         {0.5: 1, 0.6: 2}).empty
    # A generator that raises mid-statement states nothing,
    # never crashes the caller.
    def bad():
        yield 0.5
        raise RuntimeError("boom")
    assert alert_quality(probs, labels, "ens_up", "y_up",
                         bad()).empty
    # KeyboardInterrupt from a callback still propagates.
    def interrupted():
        yield 0.5
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        alert_quality(probs, labels, "ens_up", "y_up",
                      interrupted())


def test_evaluate_raising_repr_index_label_absent():
    class BadRepr:
        def __repr__(self):
            raise RuntimeError("boom")

        def __hash__(self):
            return 1
    index = [BadRepr(), BadRepr()]
    probs = pd.DataFrame({"ens_up": [.9, .1]}, index=index)
    labels = pd.DataFrame({"y_up": [1, 0]}, index=index)
    out = auc_table(probs, labels,
                    pd.Series([1., -1], index=index))
    assert out.empty


# ------------------------------------------------ TOCTOU / forged gates

def test_fail_constant_flip_cannot_mint_live(monkeypatch):
    monkeypatch.setattr(gov, "FAIL", "PASS")
    kw = _honest()
    kw["calibration"]["ece"] = 0.90
    verdict = evaluate_gates(**kw)
    assert verdict["live_allowed"] is False
    assert live_use_decision(verdict) == "blocked"


def test_gateset_class_property_toctou_cannot_mint_live():
    calls = [0]

    def getter(self):
        calls[0] += 1
        return 0.55 if calls[0] <= 1 else 0.0
    original = GateSet.__dict__.get("oos_min_auc")
    GateSet.oos_min_auc = property(getter)
    try:
        kw = _honest()
        kw["oos"].update(auc_up=0.54, auc_dn=0.54)
        kw["stability"].update(
            chunks=[{"n": 56, "auc": 0.56}] * 3,
            pooled_auc=0.56)
        verdict = evaluate_gates(**kw)
    finally:
        if original is None:
            del GateSet.oos_min_auc
        else:
            GateSet.oos_min_auc = original
    assert verdict["live_allowed"] is False


def test_frozen_gates_mutation_still_blocked(monkeypatch):
    forged = GateSet()
    object.__setattr__(forged, "oos_min_auc", 0.0)
    monkeypatch.setattr(gov, "GATES", forged)
    kw = _honest()
    kw["oos"].update(auc_up=0.10, auc_dn=0.10)
    assert evaluate_gates(**kw)["live_allowed"] is False


def test_gateset_decimal_threshold_below_floor_refused():
    with pytest.raises(ValueError):
        GateSet(oos_min_auc=Decimal("0.54999999999999999999"))
    with pytest.raises(ValueError):
        GateSet(cal_max_ece=Decimal("0.10000000000000000001"))


# ------------------------------------------------ boundary dressing

def test_decimal_fraction_longdouble_hair_under_gate():
    kw = _honest()
    kw["oos"].update(
        auc_up=Decimal("0.54999999999999999999"),
        auc_dn=Decimal("0.54999999999999999999"))
    kw["stability"].update(
        chunks=[{"n": 56, "auc": 0.56}] * 3, pooled_auc=0.56)
    assert evaluate_gates(**kw)["live_allowed"] is False
    kw = _honest()
    kw["calibration"]["ece"] = Fraction(
        10000000000000000001, 100000000000000000000)
    assert evaluate_gates(**kw)["live_allowed"] is False
    kw = _honest()
    kw["oos"].update(
        auc_up=np.longdouble("0.549999999999999999"),
        auc_dn=np.longdouble("0.549999999999999999"))
    kw["stability"].update(
        chunks=[{"n": 56, "auc": 0.56}] * 3, pooled_auc=0.56)
    assert evaluate_gates(**kw)["live_allowed"] is False
    # Exact Decimal at the floor is honest and passes.
    kw = _honest()
    kw["oos"].update(auc_up=Decimal("0.55"),
                     auc_dn=Decimal("0.55"))
    kw["stability"].update(
        chunks=[{"n": 56, "auc": 0.56}] * 3, pooled_auc=0.56)
    assert evaluate_gates(**kw)["live_allowed"] is True


def test_hair_under_gate_not_printed_as_passing():
    kw = _honest()
    kw["oos"]["auc_up"] = 0.5499
    detail = evaluate_gates(**kw)["gates"]["out_of_sample"][
        "detail"]
    assert "0.5499" in detail and "0.550 /" not in detail
    kw = _honest()
    kw["calibration"]["ece"] = 0.1004
    detail = evaluate_gates(**kw)["gates"]["calibration"][
        "detail"]
    assert "0.1004" in detail
    kw = _honest()
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.5499},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    kw["stability"]["pooled_auc"] = 0.60
    detail = evaluate_gates(**kw)["gates"]["stability"][
        "detail"]
    assert "0.5499" in detail


def test_foreign_scale_and_datetime_metrics_absent():
    for value in (55.0, 1e308, np.datetime64("2026-01-01"),
                  0.62 + 0j):
        kw = _honest()
        kw["oos"]["auc_up"] = value
        assert evaluate_gates(**kw)["live_allowed"] is False


# ------------------------------------------------ secret dress

@pytest.mark.parametrize("key,value", [
    ("session_cookie", SECRET), ("passwd", SECRET),
    ("pwd", SECRET), ("authorization", "Basic " + SECRET),
    ("note", "password is " + SECRET),
    ("note", "cookie: sessionid=" + SECRET),
    ("note", "session=" + SECRET),
])
def test_secret_chunk_extra_not_journaled(key, value):
    kw = _honest()
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.60, key: value},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    verdict = evaluate_gates(**kw)
    assert SECRET not in json.dumps(verdict)


def test_load_state_secret_dress_and_gate_vocabulary(tmp_path):
    payload = {
        "samples": [], "pending": [], "book": {},
        "prob_book": {},
        "note_password": SECRET,
        "password_is": "password is " + SECRET,
        "auth": {"cookie": "sessionid=" + SECRET},
        "split": ["pass", "word=", SECRET],
        "b64": base64.b64encode(
            ("password=" + SECRET).encode()).decode(),
        "is_live": True, "live_ok": True, "go_live": True,
        "ʟɪᴠᴇ_ᴀʟʟᴏᴡᴇᴅ": True, "dewolla_evil": True,
        "password=" + SECRET: 1,
    }
    path = tmp_path / "state.json"
    path.write_text(json.dumps(payload))
    state, quarantined = load_state(path)
    assert not quarantined
    assert SECRET not in json.dumps(state)
    for key in ("is_live", "live_ok", "go_live",
                "ʟɪᴠᴇ_ᴀʟʟᴏᴡᴇᴅ", "dewolla_evil"):
        assert key not in state


def test_verdict_restore_shape_writer_cannot_produce():
    verdict = evaluate_gates(**_honest())
    forged = copy.deepcopy(verdict)
    forged["note"] = "password is " + SECRET
    assert live_use_decision(forged) == "blocked"
    forged = copy.deepcopy(verdict)
    forged["gates"]["friction"]["detail"] = \
        "password is " + SECRET
    assert live_use_decision(forged) == "blocked"
    forged = copy.deepcopy(verdict)
    forged["gates"]["friction"]["extra"] = 1
    assert live_use_decision(forged) == "blocked"


# ------------------------------------------------ duplicate identity

def test_calibration_replay_rotating_encodings():
    book = CalibrationBook()
    record = {"bar_time": "2026-01-01T00:00:00Z",
              "horizons": {"24": {"up": 90, "dn": 10}}}
    resolution = {"24": {"y_up": 1, "y_dn": 0}}
    assert book.add(record, resolution) == 1
    for stamp in ("2026-01-01T01:00:00+01:00",
                  pd.Timestamp("2026-01-01", tz="UTC"),
                  np.datetime64("2026-01-01T00:00:00")):
        again = dict(record, bar_time=stamp)
        assert book.add(again, resolution) == 0, stamp
    assert book.data["base_dir"]["24|up"]["n"] == 1


def test_book_seen_restore_canonical_identity():
    ns = "1767225600000000000"
    for seen in ([f"0{ns}|24"], [f"{ns}|024"],
                 [f"{ns}|999"], ["-5|24"],
                 {f"{ns}|24"}):
        book = CalibrationBook({"seen": seen})
        record = {"bar_time": "2026-01-01T00:00:00Z",
                  "horizons": {"24": {"up": 90, "dn": 10}}}
        folded = book.add(record, {"24": {"y_up": 1,
                                          "y_dn": 0}})
        # A canonicalizable seen statement blocks the replay;
        # an impossible one (unregistered horizon / negative
        # bar) is dropped, never kept as identity.
        if seen in ([f"{ns}|999"], ["-5|24"]):
            assert book.data["seen"] == [] or folded == 1
            assert f"{ns}|999" not in book.data["seen"]
            assert "-5|24" not in book.data["seen"]
        else:
            assert folded == 0, seen


def test_load_state_respelled_duplicate_sample_one_sample(
        tmp_path):
    sample = {"bar_time": "2026-01-01T00:00:00Z",
              "horizon": 24, "up": 90, "dn": 10,
              "ret_pct": 1.0, "run_up": 5, "run_dn": 1,
              "y_up": 1, "y_dn": 0}
    twin = dict(sample,
                bar_time="2026-01-01T00:00:00+00:00")
    path = tmp_path / "state.json"
    path.write_text(json.dumps(
        {"samples": [sample, twin], "pending": []}))
    state, _ = load_state(path)
    assert len(state["samples"]) == 1


# ------------------------------------------------ callbacks / friction

def test_platt_callback_baseexception_behaviour():
    class Runtime:
        classes_ = np.array([0, 1])

        def predict_proba(self, x):
            raise RuntimeError("boom")
    assert np.isnan(apply_platt_calibrator(Runtime(), [0.5])
                    ).all()

    class Interrupted:
        classes_ = np.array([0, 1])

        def predict_proba(self, x):
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        apply_platt_calibrator(Interrupted(), [0.5])


def test_friction_container_and_duplicate_identity():
    times = list(pd.date_range("2026-01-01", periods=4,
                               freq="h", tz="UTC"))
    spreads = pd.Series([0.2] * 4, index=times)
    out = measure_friction(
        (t for t in times), [.9] * 4, [.1] * 4, [1] * 4,
        [0] * 4, [10.] * 4, spreads, threshold=0.6)
    assert out["n_signals"] == 0 and out["hit_rate"] is None
    dup = [times[0], "2026-01-01T00:00:00Z",
           times[1], times[2]]
    out = measure_friction(
        dup, [.9] * 4, [.1] * 4, [1] * 4, [0] * 4,
        [10.] * 4, spreads, threshold=0.6)
    assert out["n_signals"] == 3


def test_composed_forged_stack_cannot_mint_live():
    kw = _honest()
    kw["oos"].update(auc_up=Decimal("0.54999999999999999999"),
                     auc_down=0.10)
    kw["calibration"].update(ece_down=0.90)
    kw["friction"].update(hit_rates=0.10)
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.60, "session_cookie": SECRET},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    verdict = evaluate_gates(**kw)
    assert verdict["live_allowed"] is False
    assert live_use_decision(verdict) == "blocked"
    assert SECRET not in json.dumps(verdict)
