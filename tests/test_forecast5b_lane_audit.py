"""Forecast round5 slice B: validation/calibration/evaluate/
walkforward/lookahead degenerate + forgery audit.

Core rehearsal: corrupt or selectively-omitted validation /
calibration input cannot produce a passing verdict / crowned
winner / fabricated calibration evidence.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import calibration as C
from goldenswing.forecast import evaluate as E
from goldenswing.forecast import lookahead as L
from goldenswing.forecast import validation as V
from goldenswing.forecast.walkforward import run_walk_forward

BASE = datetime(2026, 1, 1)
TS = "%Y-%m-%d %H:%M:%S"
CAL = {"state": "calibrated", "n": 500, "up": 1.0, "dn": 0.0,
       "neutral": 0.0, "large_up": 0.9, "large_dn": 0.9}


def _ts(i):
    return (BASE + timedelta(hours=i)).strftime(TS)


def _pair(i, *, ret=1.0, probs=None, deadband=0.5,
          direction="UP", point=4040.0, interval=None,
          shadow=None, y_up=None, y_dn=None):
    ho = {"direction": direction, "point_price": point,
          "interval": interval if interval is not None else
          {"low": 3900.0, "high": 4100.0, "coverage": 0.80},
          "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0,
          "disagreement": 0.1,
          "probabilities": probs if probs is not None else dict(CAL),
          "method": "band_conditional", "n": 100,
          "deadband_pct": deadband}
    if shadow is not None:
        ho["trained_shadow"] = shadow
    fc = {"type": "forecast", "generated_at": _ts(i),
          "bar_time": _ts(i), "close": 4000.0,
          "horizons": {"24": {"up": 80.0, "dn": 20.0}},
          "outlook": {"horizons": {"24": ho}}}
    rc = {"type": "forecast_reconciliation", "bar_time": _ts(i),
          "horizons": {"24": {
              "y_up": (1 if ret > 0 else 0) if y_up is None else y_up,
              "y_dn": (1 if ret < 0 else 0) if y_dn is None else y_dn,
              "ret_pct": ret, "run_up": 40.0, "run_dn": 10.0}}}
    return [fc, rc]


def _cell(records):
    result = V.validate(records)
    assert result["cells"], result["coverage"]
    return next(iter(result["cells"].values()))


def _good(i):
    # interval covers 17/20 = 85% (inside 80% +- 10% band)
    interval = ({"low": 3900.0, "high": 4100.0, "coverage": 0.80}
                if i % 20 < 17 else
                {"low": 4200.0, "high": 4300.0, "coverage": 0.80})
    return _pair(i, interval=interval)


# ── subset omission cannot flip / pass the verdict ──────────

def test_omitted_holdout_points_cannot_flip_to_pooled_pass():
    records = []
    for i in range(140):
        records += _good(i)
    for i in range(140, 160):  # holdout good subset
        records += _good(i)
    for i in range(160, 200):  # holdout failures, point/probs omitted
        records += _pair(
            i, ret=-1.0, direction="UP", point=None,
            probs={"state": "uncalibrated", "reason": "x"},
            interval={"low": 4200.0, "high": 4300.0,
                      "coverage": 0.80})
    cell = _cell(records)
    verdict = cell["verdict"]
    # holdout carries 60 scored rows: it is verdict-grade and
    # its direction/coverage fail — pooled must not rescue it.
    assert verdict["segment"] == "holdout"
    assert verdict["firm"] is True
    assert verdict["state"] == "outside_band"


def test_passing_subset_of_holdout_is_not_within_band():
    records = []
    for i in range(140):
        records += _good(i)
    for i in range(140, 160):
        records += _good(i)
    for i in range(160, 200):
        # failures omit every verdict component
        records += _pair(
            i, ret=-1.0, direction=None, point=None,
            probs={"state": "uncalibrated", "reason": "x"},
            interval={})
    verdict = _cell(records)["verdict"]
    assert verdict["state"] != "within_band"
    assert verdict["firm"] is True


# ── calibration self-certification / impossible outcomes ────

@pytest.mark.parametrize("probs", [
    {"state": "calibrated", "n": 0, "up": 1.0, "dn": 0.0,
     "neutral": 0.0},
    {"state": "calibrated", "n": 19, "up": 1.0, "dn": 0.0,
     "neutral": 0.0},
    {"state": "calibrated", "n": True, "up": 1.0, "dn": 0.0,
     "neutral": 0.0},
])
def test_calibrated_without_evidence_n_is_unmeasured(probs):
    records = []
    for i in range(30):
        records += _pair(i, probs=probs)
    pooled = _cell(records)["segments"]["pooled"]
    assert pooled["probabilities"]["n"] == 0
    assert pooled["large_move"]["up"]["n"] == 0


def test_both_barrier_races_won_is_impossible():
    records = []
    for i in range(30):
        records += _pair(i, y_up=1, y_dn=1)
    pooled = _cell(records)["segments"]["pooled"]
    assert pooled["large_move"]["up"]["n"] == 0
    assert pooled["large_move"]["dn"]["n"] == 0


def test_negative_deadband_and_forged_shadow_state():
    records = []
    shadow = {"state": "calibrated", "up": 1.0, "dn": 0.0,
              "neutral": 0.0, "deadband_pct": -99.0}
    for i in range(30):
        records += _pair(i, deadband=-0.5, shadow=shadow)
    pooled = _cell(records)["segments"]["pooled"]
    # negative deadband is corrupt, never abs()-repaired into hits
    assert pooled["direction"]["hits"] == 0
    assert pooled["probabilities"]["n"] == 0
    # a shadow block claiming calibrated state is not the shadow
    # series the producer journals
    assert pooled["shadow_probabilities"]["n"] == 0


def test_huge_magnitudes_never_mint_inf_metrics():
    records = []
    for i in range(30):
        records += _pair(i, ret=1e308, point=1e308)
    result = V.validate(records)
    json.dumps(result, allow_nan=False)  # strict JSON or it lies
    if result["cells"]:
        point = next(iter(result["cells"].values()))[
            "segments"]["pooled"]["point"]
        assert point["skill"] is None or np.isfinite(point["skill"])


def test_validate_materializes_records_and_honest_counts():
    # Round10 superseded materialization: only a stored
    # list/tuple scores — a generator/set that truncates or
    # reorders hid the failing records behind the scored
    # prefix (pinned in forecast10c), so an iterator now
    # scores nothing instead of being consumed.  The honest
    # count half stands: a caller underclaiming the journal
    # size cannot shrink it below the records handed over.
    result = V.validate(_pair(0), journal_records=0)
    assert result["coverage"]["scored_rows"] == 1
    assert result["journal_records"] >= 2
    streamed = V.validate(iter(_pair(0)), journal_records=0)
    assert streamed["coverage"]["scored_rows"] == 0
    assert streamed["overall"] == "insufficient_data"


# ── calibration resolution chronology / aliasing ────────────

def _frame(n=100):
    idx = pd.date_range("2026-01-01", periods=n, freq="h")
    return pd.DataFrame(
        {"open": 4000.0, "high": 4010.0, "low": 3990.0,
         "close": 4000.0}, index=idx)


def test_resolve_record_canonical_horizons_only():
    h1 = _frame()
    record = {"bar_time": str(h1.index[0]),
              "horizons": {24.9: {}, "024": {}, " 24 ": {},
                           True: {}, 999: {}}}
    out = C.resolve_record(record, h1, np.full(len(h1), 10.0))
    assert out in ({}, {"void": []}) or "24" not in out


def test_unsorted_frame_mints_no_outcome():
    h1 = _frame().iloc[::-1]
    record = {"bar_time": str(h1.index[50]),
              "horizons": {"24": {}}}
    assert C.realized_outcomes(record, h1) == {}
    out = C.resolve_record(record, h1, np.full(len(h1), 10.0))
    assert not out or "24" not in out


def test_magnitude_block_registered_canonical_only():
    out = C.magnitude_block({
        "999": {"up": 90.0, "dn": 10.0},
        "024": {"up": 90.0, "dn": 10.0},
        24: {"up": 90.0, "dn": 10.0},
        "24": {"up": 10.0, "dn": 90.0}})
    assert set(out) == {"24"}
    # Round9: the horizon stated twice with contradictory
    # ranks is unscored — first-wins by dict order let the
    # forger choose the statement (pinned both orders in
    # forecast9a).  Alias keys alone mint nothing, and one
    # honest canonical statement still reads its side.
    assert out["24"]["side"] is None
    assert out["24"]["move_pressure"] is None
    assert C.magnitude_block(
        {"024": {"up": 90.0, "dn": 10.0},
         "999": {"up": 90.0, "dn": 10.0}}) == {}
    honest = C.magnitude_block({24: {"up": 90.0, "dn": 10.0}})
    assert honest["24"]["side"] == "up"


def test_book_view_shows_base_only_evidence():
    book = C.CalibrationBook()
    assert book.add({"horizons": {"24": {}}},
                    {"24": {"y_up": 1, "y_dn": 0}}) == 1
    view = book.view()
    assert view["horizons"]["24"]["up"]["n"] == 1
    assert view["horizons"]["24"]["magnitude"]["n"] == 1


def test_platt_rejects_2d_shapes_cleanly():
    with pytest.raises(ValueError):
        C.fit_platt_calibrator(np.random.rand(30, 2),
                               np.array([0, 1] * 15))
    with pytest.raises(ValueError):
        C.fit_platt_calibrator([0.1, 0.9] * 15, [[0], [1]] * 15)


def test_load_state_caps_samples_and_dedupes_pending(tmp_path):
    path = tmp_path / "state.json"
    entry = {"bar_time": "2026-01-01 00:00:00",
             "horizons": {"24": {}}, "resolved": []}
    path.write_text(json.dumps({
        "pending": [entry, dict(entry),
                    {"bar_time": "2026-01-02 00:00:00"}],
        # Distinct samples: exact duplicates are ONE sample
        # since round7 (forged copies flooded the pool), so
        # the cap is exercised with distinct statements.
        "samples": [{"ret_pct": i / 1000.0}
                    for i in range(C.SAMPLE_RING_CAP + 5)],
    }), encoding="utf-8")
    state, quarantined = C.load_state(path)
    assert quarantined is False
    assert len(state["pending"]) == 1
    assert len(state["samples"]) == C.SAMPLE_RING_CAP
    # …and the duplicate collapse itself is pinned: the same
    # sample stated CAP+5 times loads as the one sample it is.
    path.write_text(json.dumps({
        "samples": [{"ret_pct": 1.0}] * (C.SAMPLE_RING_CAP + 5),
    }), encoding="utf-8")
    state, quarantined = C.load_state(path)
    assert quarantined is False
    assert len(state["samples"]) == 1


# ── evaluate aliasing / junk ────────────────────────────────

def test_evaluate_duplicate_index_never_double_counts():
    probs = pd.DataFrame({"ens_up": [0.9, 0.9]}, index=[0, 0])
    labels = pd.DataFrame({"y_up": [1.0, 1.0],
                           "y_dn": [0.0, 0.0]}, index=[0, 1])
    assert E.auc_table(probs, labels,
                       pd.Series([1.0, 1.0])).empty
    assert E.alert_quality(probs, labels, "ens_up", "y_up").empty
    assert E.calibration(probs, labels, "ens_up", "y_up").empty


def test_evaluate_junk_thresholds_and_column():
    probs = pd.DataFrame({"ens_up": [0.9, 0.1]})
    labels = pd.DataFrame({"y_up": [1.0, 0.0]})
    assert E.alert_quality(probs, labels, "ens_up", "y_up",
                           thresholds=None).empty
    assert E.alert_quality(probs, labels, ["ens_up"],
                           "y_up").empty
    out = E.alert_quality(probs, labels, "ens_up", "y_up",
                          thresholds=(0.5, 0.5, "x", 2.0))
    assert list(out["threshold"]) == [0.5]


# ── lookahead junk ──────────────────────────────────────────

def test_lookahead_empty_or_junk_frame_still_validates_clock():
    with pytest.raises(ValueError):
        L.frame_cutoff(pd.DataFrame(), pd.NaT, what="x")
    with pytest.raises(ValueError):
        L.frame_cutoff([1, 2], pd.Timestamp("2026-01-01"),
                       what="x")
    with pytest.raises(ValueError):
        L.states_cutoff(42, pd.Timestamp("2026-01-01"))


# ── walk-forward impossible labels ──────────────────────────

def test_walk_forward_both_races_won_rows_are_unknown():
    n = 160
    rng = np.random.default_rng(0)
    x = pd.DataFrame({"a": rng.normal(size=n)})
    y = pd.DataFrame({"y_up": np.ones(n), "y_dn": np.ones(n)})
    result = run_walk_forward(x, y, horizon=5,
                              initial_train=60, step=50)
    assert result.probs.empty
    assert result.folds == []


def test_validate_script_refuses_symlinked_ancestor_out(tmp_path):
    import validate_forecast as script

    journal = tmp_path / "journal.jsonl"
    journal.write_text(
        "\n".join(json.dumps(r) for r in _pair(0)) + "\n",
        encoding="utf-8")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    out = link / "sub" / "report.md"
    assert script.main(["--journal", str(journal),
                        "--out", str(out)]) == 2
    assert not (real / "sub" / "report.md").exists()
