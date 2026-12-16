"""Forecast round5 slice A lane audit: gate forgery variants.

Evil numeric/str subclasses, huge ints in detail strings,
uneven stability partitions, junk system names, self-
referential chunk extras, corrupt trust-band siblings,
unrecorded NaN abstention, single-direction chunk AUC,
script coercions, and --out hardlink aliasing.  The live
gate stays honestly blocked: every forgery below must read
blocked/unweighed, and the honest control must still pass.
"""
import copy
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "scripts"))

import forecast_fresh_gate as ffg
import forecast_fresh_pipeline as ffp
import gate_evaluation as ge

from goldenswing.execution.forecast_evidence import (
    forecast_block,
    merge_into_evidence,
    render_trust_lines,
    trust_state,
)
from goldenswing.forecast.fresh_pipeline import (
    _verdict,
    evaluate_fresh,
    fresh_block_count,
    fresh_gate_live,
    regime_labels,
)
from goldenswing.forecast.governance import (
    anchored_split,
    chronological_split,
    evaluate_gates,
    live_use_decision,
)


class EvilFloat(float):
    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return False

    def __le__(self, other):
        return False

    def __ge__(self, other):
        return False


class EvilStr(str):
    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = str.__hash__


class EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


def _good(**over):
    kw = {
        "system": "forecast-fresh-expanding_all",
        "oos": {"n_holdout": 168, "auc_up": 0.70, "auc_dn": 0.68,
                "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.68}] * 3,
                      "pooled_auc": 0.68}}
    kw.update(over)
    return evaluate_gates(**kw)


def _honest_payload():
    measured = {
        "out_of_sample": {"n_holdout": 168, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.68}] * 3,
                      "pooled_auc": 0.68}}
    gates = {name: {"verdict": "PASS", "detail": "ok",
                    "measured": copy.deepcopy(measured[name])}
             for name in measured}
    live = {"n_scored": 168, "abstained": 0, "fit_failures": 0,
            "auc_up": 0.70, "auc_dn": 0.68, "ece_up": 0.03,
            "fired": 40, "hit_rate": 0.65,
            "verdict": {"live_allowed": True, "status": "live",
                        "blockers": [], "gates": gates}}
    blocked = {"n_scored": 168, "abstained": 0,
               "fit_failures": 0, "auc_up": 0.50,
               "auc_dn": 0.50, "ece_up": 0.20, "fired": 0,
               "hit_rate": None,
               "verdict": {"live_allowed": False,
                           "status": "blocked",
                           "blockers": ["out_of_sample"],
                           "gates": {}}}
    return {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "blocks_evaluated": 1, "fresh_rows_graded": 168,
            "variants": {
                "expanding_all": live,
                "trend_matched": copy.deepcopy(blocked),
                "vol_matched": copy.deepcopy(blocked),
                "trend_vol_matched": copy.deepcopy(blocked)}}


_TRUSTED_BOOK = {"horizons": {"24": {"up": {
    "n": 100, "base_rate": 0.30,
    "bands": [{"band": "80-90", "n": 15, "rate": 0.40},
              {"band": "90+", "n": 10, "rate": 0.50}]}}}}


class _Ranks:
    bar_time = "2026-12-12 00:00+00:00"

    def rank(self, horizon, word):
        return 92.0 if word == "up" else 40.0


# ------------------------------------------------------- governance

def test_honest_control_still_live():
    verdict = _good()
    assert verdict["live_allowed"] is True
    assert live_use_decision(verdict) == "live"
    assert fresh_gate_live(_honest_payload()) is True


def test_evil_float_subclass_cannot_pass_gates():
    e = EvilFloat
    verdict = _good(
        oos={"n_holdout": 168, "auc_up": e(0.10),
             "auc_dn": e(0.10), "horizon": 24},
        calibration={"n": 168, "ece": e(0.99),
                     "ece_dn": e(0.99)},
        friction={"n_signals": 40, "n_refused": 0,
                  "hit_rate": e(0.10)},
        stability={"chunks": [{"n": 56, "auc": e(0.10)}] * 3,
                   "pooled_auc": e(0.10)})
    assert verdict["live_allowed"] is False
    assert live_use_decision(verdict) == "blocked"
    # Measured values are plain numbers, not the subclass.
    measured = verdict["gates"]["calibration"]["measured"]
    assert type(measured["ece"]) is float


def test_huge_int_counts_blocked_not_crash():
    huge = 10 ** 100000
    for over in (
            {"oos": {"n_holdout": huge, "auc_up": 0.7,
                     "auc_dn": 0.7, "horizon": 24}},
            {"oos": {"n_holdout": 168, "auc_up": 0.7,
                     "auc_dn": 0.7, "horizon": huge}},
            {"calibration": {"n": huge, "ece": 0.03}},
            {"friction": {"n_signals": huge, "n_refused": 0,
                          "hit_rate": 0.65}},
            {"stability": {"chunks": [{"n": huge, "auc": 0.68}]
                           * 3, "pooled_auc": 0.68}}):
        verdict = _good(**over)
        assert verdict["live_allowed"] is False
        json.dumps(verdict)  # verdict stays serializable


def test_uneven_stability_partition_blocked():
    verdict = _good(stability={
        "chunks": [{"n": 20, "auc": 0.68},
                   {"n": 20, "auc": 0.68},
                   {"n": 128, "auc": 0.68}],
        "pooled_auc": 0.68})
    assert verdict["live_allowed"] is False


def test_junk_system_name_blocked():
    for system in ("\u200b", "live\x00", "x" * 1000,
                   "forecast\ud800", "a b", EvilStr("junk")):
        verdict = _good(system=system)
        assert verdict["live_allowed"] is False, repr(system)
        assert live_use_decision(verdict) == "blocked"


def test_self_referential_chunk_extra_sanitized():
    chunk = {"n": 56, "auc": 0.68, "auc_up": 0.70}
    chunk["self"] = chunk
    verdict = _good(stability={
        "chunks": [chunk, {"n": 56, "auc": 0.68},
                   {"n": 56, "auc": 0.68}],
        "pooled_auc": 0.68})
    json.dumps(verdict)  # no cycle reaches the journal
    kept = verdict["gates"]["stability"]["measured"]["chunks"][0]
    assert kept["auc_up"] == 0.70  # honest extras survive
    assert "self" not in kept


def test_split_row_count_capped():
    with pytest.raises(ValueError):
        chronological_split(10_000_001)
    with pytest.raises(ValueError):
        anchored_split(10_000_001, 5_000_000)


def test_live_use_decision_evil_labels_blocked():
    verdict = _good()
    verdict["status"] = EvilStr("blocked")
    assert live_use_decision(verdict) == "blocked"
    verdict = _good()
    verdict["blockers"] = EvilStr("friction")
    assert live_use_decision(verdict) == "blocked"
    verdict = _good()
    verdict["gates"]["friction"]["verdict"] = EvilStr("FAIL")
    assert live_use_decision(verdict) == "blocked"


# ---------------------------------------------------- fresh pipeline

def test_regime_labels_duplicate_atr_index_unknown():
    idx = pd.date_range("2026-01-01", periods=300, freq="h",
                        tz="UTC")
    close = pd.Series(np.linspace(4000, 4100, 300), index=idx)
    atr = pd.Series(np.ones(300), index=[idx[0]] * 300)
    out = regime_labels(close, atr)
    assert (out["vol"] == -1).all()


def test_fresh_block_count_junk_now_counts_nothing():
    idx = pd.date_range("2026-12-12", periods=300, freq="h",
                        tz="UTC")
    for now in ("banana", ["x"], object(), True, 10 ** 30):
        assert fresh_block_count(idx, now=now) == 0


def test_verdict_chunk_needs_both_directions():
    n = 168
    yu = np.array([0, 1] * 84, dtype=float)
    yd = np.zeros(n)
    yd[100:] = 1  # first chunk: down labels single-class
    p_up = np.where(yu == 1, 0.9, 0.1)
    p_dn = np.where(yd == 1, 0.9, 0.1)
    out = _verdict("expanding_all", np.arange(n), yu, yd,
                   p_up, p_dn, p_up, np.full(n, 10.0),
                   np.full(n, 0.24), 0)
    chunks = out["verdict"]["gates"]["stability"]["measured"][
        "chunks"]
    assert chunks[0]["auc"] is None
    assert out["verdict"]["live_allowed"] is False


def test_evaluate_fresh_nan_subset_abstention_recorded():
    times = pd.date_range("2026-11-01", periods=2000, freq="h",
                          tz="UTC")
    rng = np.random.default_rng(7)
    x = pd.DataFrame({"f": rng.normal(size=2000)}, index=times)
    y_up = pd.Series((x["f"] > 0).astype(float), index=times)

    def subset_fit(xv, _yu, _yd, _train, rows):
        p = (xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
        p[60:] = np.nan  # states only 60 of each block
        return p, 1.0 - p, p

    out = evaluate_fresh(x, y_up, 1.0 - y_up, np.full(2000, 10.0),
                         np.full(2000, 0.24),
                         fit_predict=subset_fit)
    entry = out["variants"]["expanding_all"]
    assert entry["n_scored"] + entry["abstained"] == \
        out["fresh_rows_graded"]
    assert entry["abstained"] > 0


def test_fresh_gate_live_evil_labels_blocked():
    payload = _honest_payload()
    payload["status"] = EvilStr("blocked")
    assert fresh_gate_live(payload) is False
    payload = _honest_payload()
    payload["live_variant"] = EvilStr("junk")
    assert fresh_gate_live(payload) is False
    payload = _honest_payload()
    gate = payload["variants"]["expanding_all"]["verdict"][
        "gates"]["friction"]
    gate["verdict"] = EvilStr("FAIL")
    assert fresh_gate_live(payload) is False


# ---------------------------------------------------------- evidence

def test_trust_corrupt_sibling_band_unproven():
    book = {"horizons": {"24": {"up": {
        "n": 100, "base_rate": 0.20,
        "bands": [{"band": "80-90", "n": 20, "rate": 0.40},
                  # 0.135 * 20 = 2.7 hits: impossible count
                  {"band": "90+", "n": 20, "rate": 0.135}]}}}}
    assert trust_state(book, 24, "up")["state"] == "unproven"
    book["horizons"]["24"]["up"]["bands"][1] = {
        "band": "90+", "n": 20, "rate": 0.50, "mean_rank": 10.0}
    assert trust_state(book, 24, "up")["state"] == "unproven"
    # All-band accounting: bands together exceed the base.
    book = {"horizons": {"24": {"up": {
        "n": 30, "base_rate": 0.30,
        "bands": [{"band": "0-50", "n": 20, "rate": 0.30},
                  {"band": "80-90", "n": 15, "rate": 0.40},
                  {"band": "90+", "n": 10, "rate": 0.50}]}}}}
    assert trust_state(book, 24, "up")["state"] == "unproven"
    assert trust_state(_TRUSTED_BOOK, 24, "up")["state"] == \
        "trusted"


def test_render_trust_lines_canonical_keys_only():
    book = {"horizons": {
        "\uff12\uff14": {"up": {"n": 100, "bands": []}},
        "0024": {"up": {"n": 5, "bands": []}}}}
    assert render_trust_lines(book) == []


def test_forecast_block_evil_int_direction_horizon_absent():
    block = forecast_block(ranks=_Ranks(), direction=EvilInt(999),
                           horizon=EvilInt(999), fresh=True,
                           book_view=_TRUSTED_BOOK,
                           fresh_gate=_honest_payload())
    assert block["weighed"] is False
    assert block["stance"] == "absent"
    assert type(block["horizon"]) is int


def test_merge_evil_label_strings_refused():
    block = forecast_block(ranks=_Ranks(), direction=1, horizon=24,
                           fresh=True, book_view=_TRUSTED_BOOK,
                           fresh_gate=_honest_payload())
    assert block["weighed"] is True  # honest control weighs
    assert merge_into_evidence({}, block)["supporting"]
    for key, junk in (("group", "junk"), ("trust", "anti"),
                      ("fresh_gate", "blocked")):
        forged = dict(block)
        forged[key] = EvilStr(junk)
        assert merge_into_evidence({}, forged) == {}


def test_composed_forged_state_never_votes():
    # Forged gate payload (evil-float ECE/hit inside the gates)
    # + corrupt-sibling trust book, through the runner-facing
    # reader: no vote, nothing merged.
    payload = _honest_payload()
    gates = payload["variants"]["expanding_all"]["verdict"][
        "gates"]
    gates["calibration"]["measured"]["ece"] = EvilFloat(0.99)
    payload["variants"]["expanding_all"]["ece_up"] = \
        EvilFloat(0.99)
    book = {"horizons": {"24": {"up": {
        "n": 100, "base_rate": 0.20,
        "bands": [{"band": "80-90", "n": 20, "rate": 0.40},
                  {"band": "90+", "n": 20, "rate": 0.135}]}}}}
    block = forecast_block(ranks=_Ranks(), direction=1, horizon=24,
                           fresh=True, book_view=book,
                           fresh_gate=payload)
    assert block["weighed"] is False
    assert merge_into_evidence({}, block) == {}


# ------------------------------------------------------------ scripts

def test_ffg_prob_label_arrays_strict():
    assert ffg.ece([True, False], [True, False]) is None
    assert ffg.ece(["0.9", "0.1"], ["1", "0"]) is None
    assert ffg.ece([[0.9, 0.1]], [[1, 0]]) is None
    assert ffg.ece([10 ** 400], [1]) is None
    assert ffg.ece([0.5], [1], n_bins=1001) is None
    assert ffg.auc(["0", "1"], ["0.1", "0.9"]) is None
    assert ffg.ece([0.0, 1.0], [0.0, 1.0]) == 0.0


def test_ffg_friction_refused_strict():
    with pytest.raises(ValueError):
        ffg._friction_refused(["False"], [0.0], [10.0])
    with pytest.raises(ValueError):
        ffg._friction_refused([True, True], [0.0], [10.0, 10.0])
    with pytest.raises(ValueError):
        ffg._friction_refused([True], [10 ** 400], [10.0])
    refused = ffg._friction_refused(
        np.array([True, False]), np.array([np.nan, 0.0]),
        np.array([1.0, 1.0]))
    assert list(refused) == [True, False]


def test_ffg_measure_junk_masks_refused():
    x = pd.DataFrame({"f": [0.1] * 10})
    with pytest.raises(ValueError):
        ffg.measure(x, np.zeros(10), np.zeros(10), np.ones(10),
                    np.ones(10), "junk", [True] * 10, "x")


def test_script_json_safe_cycle_and_numpy():
    cyclic = {}
    cyclic["self"] = cyclic
    safe = ffg._json_safe({"a": cyclic, "n": np.int64(3),
                           "f": np.float64(0.5)})
    json.dumps(safe, allow_nan=False)
    safe = ffp._json_safe({"a": cyclic})
    json.dumps(safe, allow_nan=False)


def test_out_hardlink_to_input_refused(tmp_path, monkeypatch):
    export = tmp_path / "export"
    export.mkdir()
    victim = export / "mt5-H1-20251201-20261211.csv"
    victim.write_text("time,close\n")
    out = tmp_path / "out.json"
    os.link(victim, out)
    monkeypatch.setattr(ffg, "EXPORT", export)
    assert ffg._out_overwrites_input(out) is True
    assert ffp._out_refused(out, export) is True
    assert ge._out_refused(out, [victim]) is True
    assert victim.read_text() == "time,close\n"


def test_load_frames_numeric_time_refused(tmp_path, monkeypatch):
    export = tmp_path / "export"
    export.mkdir()
    for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1"):
        (export / f"mt5-{tf}-20251201-20261211.csv").write_text(
            "time,open,high,low,close,spread\n"
            "1700000000,1,1,1,1,1\n1700003600,1,1,1,1,1\n")
    monkeypatch.setattr(ffg, "EXPORT", export)
    with pytest.raises(ValueError):
        ffg.load_frames()
    with pytest.raises(ValueError):
        ffp.load_frames(export)


def test_gate_evaluation_helpers_strict():
    assert ge._fin(10 ** 400) is None
    assert ge._finite_rs([10 ** 400, 1.0])[0] == [1.0]
    assert ge._ece([10 ** 400], [1]) is None
    assert ge._ece([0.5], [1], n_bins=1001) is None
    assert ge._auc([0, 1], [2.0, 3.0]) is None  # not probs
    assert ge._auc([0, 1], [0.1, 0.9]) == 1.0


def test_load_tick_spreads_hardlink_and_numeric_time(tmp_path):
    ticks = tmp_path / "ticks.csv"
    ticks.write_text("time,spread\n"
                     "2026-10-14T00:00:00Z,0.24\n"
                     "2026-10-14T00:30:00Z,0.26\n")
    alias = tmp_path / "alias.csv"
    os.link(ticks, alias)
    series = ge._load_tick_spreads([ticks, alias])
    assert len(series) == 1
    assert float(series.iloc[0]) == pytest.approx(0.25)
    numeric = tmp_path / "numeric.csv"
    numeric.write_text("time,spread\n1700000000,0.24\n")
    assert len(ge._load_tick_spreads([numeric])) == 0
