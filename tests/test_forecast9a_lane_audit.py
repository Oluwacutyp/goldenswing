"""Forecast round9 slice A lane audit: encoded/homoglyph/leet
respellings, forged gate-set provenance, secret-shaped strings
in rendered verdicts/state, contradictory duplicate statements,
replayed calibration evidence, callback mutation, and respelled
spread/index duplicates.

Rounds 6-8 proved stored-vs-claimed scalars, NFKC respellings,
foreign keys, and flipping protocols.  Round9 is the dress
beyond NFKC: Cyrillic/Greek homoglyphs, leet digits, percent /
HTML-entity / unicode-escape / base64 / hex / rot13 encoded
keys, a replaced or mutated GATES object wearing the
predeclared version, secret-shaped strings journaled verbatim
in chunk extras / system / detail / state, one horizon stated
twice with contradictory ranks/outcomes (first-wins by dict
order), the same resolved bar folded repeatedly to mint
calibration counts, a calibrator whose predict callback swaps
classes_ mid-call, and spread/index hours respelled so one
instant carries two statements.  The live gate stays honestly
blocked; honest controls pass exactly as before.
"""
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd

import goldenswing.forecast.governance as GOV
from goldenswing.forecast.calibration import (
    CalibrationBook,
    apply_platt_calibrator,
    load_state,
    magnitude_block,
)
from goldenswing.forecast.evaluate import alert_quality, auc_table
from goldenswing.forecast.friction import measure_friction
from goldenswing.forecast.governance import (
    evaluate_gates,
    live_use_decision,
)

SECRET = "sk-" + "live-" + "A" * 24


def _good(**over):
    kw = {
        "system": "forecast-test",
        "oos": {"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
                "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03, "ece_dn": 0.04},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "hit_rate": 0.65},
        "stability": {
            "chunks": [{"n": 56, "auc": 0.99} for _ in range(3)],
            "pooled_auc": 0.99}}
    kw.update(over)
    return evaluate_gates(**kw)


# ------------------------------------------- encoded respellings

def test_homoglyph_leet_encoded_keys_quarantine_gate():
    # A failing second statement of auc_dn in a dress NFKC
    # does not fold: Cyrillic/Greek homoglyphs, leet digits,
    # percent/entity/unicode-escape/base64/hex/rot13 encodings.
    for key in ("аuc_dn", "auс_dn", "aυc_dn", "4uc_dn",
                "auc%5fdn", "auc&#95;dn", "\\u0061uc_dn",
                "YXVjX2Ru", "6175635f646e", "nhp_qa"):
        oos = {"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
               "horizon": 24, key: 0.10}
        assert _good(oos=oos)["live_allowed"] is False, key
    for key in ("еce", "3c3"):
        cal = {"n": 168, "ece": 0.03, key: 0.99}
        assert _good(calibration=cal)["live_allowed"] is False, key
    assert _good(stability={
        "chunks": [{"n": 56, "auc": 0.99} for _ in range(3)],
        "pooled_auc": 0.99,
        "p00led_auc": 0.10})["live_allowed"] is False
    assert _good(oos={
        "n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
        "horizon": 24,
        "n_h0ldout": 3})["live_allowed"] is False
    # Honest unknown extras still ride (full accounting).
    assert _good(friction={
        "n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
        "note": "tick+bar", "window": "oct"})["live_allowed"] is True
    assert _good()["live_allowed"] is True
    assert live_use_decision(_good()) == "live"


def test_homoglyph_rank_sibling_unscored_and_unfolded():
    # Cyrillic er in "uр" is a second statement of the up rank.
    out = magnitude_block({"24": {"up": 95, "uр": 5, "dn": 5}})
    assert out["24"]["move_pressure"] is None
    book = CalibrationBook()
    book.add({"horizons": {"24": {"up": 95, "uр": 5, "dn": 5}}},
             {"24": {"y_up": 1, "y_dn": 0}})
    assert book.view()["horizons"]["24"]["up"]["bands"] == []
    honest = magnitude_block({"24": {"up": 95, "dn": 5}})
    assert honest["24"]["move_pressure"] == 95.0


# ------------------------------------------- forged gate provenance

def test_replaced_or_mutated_gate_set_cannot_mint_live():
    weak = {
        "oos": {"n_holdout": 3, "auc_up": 0.2, "auc_dn": 0.2,
                "horizon": 24},
        "calibration": {"n": 3, "ece": 0.9},
        "friction": {"n_signals": 3, "n_refused": 0,
                     "hit_rate": 0.6667},
        "stability": {"chunks": [{"n": 1, "auc": 0.2}
                                 for _ in range(3)],
                      "pooled_auc": 0.2}}
    orig = GOV.GATES
    try:
        GOV.GATES = SimpleNamespace(
            oos_min_auc=0.1, oos_min_holdout_n=1, oos_horizon=24,
            cal_max_ece=1.0, cal_min_n=1, friction_max_ratio=1.0,
            friction_min_n=1, stability_chunks=3,
            stability_min_auc=0.1, stability_min_chunk_n=1)
        assert _good(**weak)["live_allowed"] is False
        # Mutating the frozen instance past its floors is the
        # same forged provenance.
        GOV.GATES = orig
        loosened = {"oos_min_auc": 0.1, "cal_max_ece": 1.0,
                    "friction_max_ratio": 1.0,
                    "stability_min_auc": 0.1,
                    "oos_min_holdout_n": 1, "cal_min_n": 1,
                    "friction_min_n": 1, "stability_min_chunk_n": 1}
        saved = {f: getattr(orig, f) for f in loosened}
        for f, v in loosened.items():
            object.__setattr__(orig, f, v)
        try:
            assert _good(**weak)["live_allowed"] is False
        finally:
            for f, v in saved.items():
                object.__setattr__(orig, f, v)
        # A mutated version string does not re-badge a verdict.
        verdict = _good()
        verdict["gate_set_version"] = "evil-v9"
        orig_version = GOV.GATE_SET_VERSION
        GOV.GATE_SET_VERSION = "evil-v9"
        try:
            assert live_use_decision(verdict) == "blocked"
            assert _good()["gate_set_version"] == "p5-gates-v1"
        finally:
            GOV.GATE_SET_VERSION = orig_version
    finally:
        GOV.GATES = orig
    assert _good()["live_allowed"] is True
    assert _good(**weak)["live_allowed"] is False


# ------------------------------------------- secret-shaped strings

def test_secret_shaped_strings_never_render_in_verdict():
    verdict = _good(stability={
        "chunks": [{"n": 56, "auc": 0.99, "note": SECRET},
                   {"n": 56, "auc": 0.99},
                   {"n": 56, "auc": 0.99}],
        "pooled_auc": 0.99})
    assert SECRET not in json.dumps(verdict)
    assert _good(system=SECRET)["live_allowed"] is False
    assert SECRET not in json.dumps(_good(system=SECRET))
    verdict = _good(oos={"n_holdout": 168, "auc_up": 0.99,
                         "auc_dn": 0.99, "horizon": SECRET})
    assert verdict["live_allowed"] is False
    assert SECRET[:20] not in json.dumps(verdict)
    # Honest short notes still render.
    verdict = _good(stability={
        "chunks": [{"n": 56, "auc": 0.99, "note": "oct"},
                   {"n": 56, "auc": 0.99},
                   {"n": 56, "auc": 0.99}],
        "pooled_auc": 0.99})
    assert verdict["live_allowed"] is True
    assert "oct" in json.dumps(verdict)


# ------------------------------------------- contradictory siblings

def test_stated_hit_and_direction_counts_must_agree():
    # n_hits / n_surviving stated beside hit_rate are the same
    # measurement counted: 0 hits beside a 0.65 hit rate over
    # 40 survivors is impossible arithmetic.
    for friction in (
            {"n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
             "n_hits": 0},
            {"n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
             "hits": 40},
            {"n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
             "n_surviving": 1},
            {"n_signals": 40, "n_refused": 4, "hit_rate": 0.6667,
             "n_hits": "24"}):
        assert _good(friction=friction)["live_allowed"] is False
    assert _good(friction={
        "n_signals": 40, "n_refused": 4, "hit_rate": 0.6667,
        "n_hits": 24, "n_surviving": 36})["live_allowed"] is True
    # Direction counts past the holdout are counts no single
    # evaluation produces.
    assert _good(oos={
        "n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
        "horizon": 24, "n_up": 10000})["live_allowed"] is False
    # A pooled AUC floating far above both direction AUCs is
    # not their pool (the producer pools as min(up, dn)).
    assert _good(
        oos={"n_holdout": 168, "auc_up": 0.55, "auc_dn": 0.55,
             "horizon": 24, "auc": 0.99},
        stability={"chunks": [{"n": 56, "auc": 0.55}
                              for _ in range(3)],
                   "pooled_auc": 0.55})["live_allowed"] is False


# ------------------------------------------- duplicate statements

def test_duplicate_horizon_statements_must_agree():
    # One horizon stated under int and str keys with opposite
    # ranks: first-wins by dict order read whichever the
    # forger put first.
    for horizons in ({24: {"up": 95, "dn": 5},
                      "24": {"up": 5, "dn": 95}},
                     {"24": {"up": 5, "dn": 95},
                      24: {"up": 95, "dn": 5}}):
        assert magnitude_block(horizons)["24"][
            "move_pressure"] is None
    same = magnitude_block({24: {"up": 95, "dn": 5},
                            "24": {"up": 95, "dn": 5}})
    assert same["24"]["move_pressure"] == 95.0
    # Contradictory duplicate resolution folds nothing;
    # contradictory duplicate record ranks fold no band.
    book = CalibrationBook()
    assert book.add(
        {"horizons": {"24": {"up": 95, "dn": 5}}},
        {"24": {"y_up": 1, "y_dn": 0},
         24: {"y_up": 0, "y_dn": 1}}) == 0
    book = CalibrationBook()
    book.add({"horizons": {"24": {"up": 95, "dn": 5},
                           24: {"up": 5, "dn": 95}}},
             {"24": {"y_up": 1, "y_dn": 0}})
    assert book.view()["horizons"]["24"]["up"]["bands"] == []
    # Identical duplicates still fold once.
    book = CalibrationBook()
    assert book.add(
        {"horizons": {"24": {"up": 95, "dn": 5}}},
        {"24": {"y_up": 1, "y_dn": 0},
         24: {"y_up": 1, "y_dn": 0}}) == 1
    assert book.view()["horizons"]["24"]["up"]["n"] == 1


def test_replayed_resolved_bar_mints_no_counts():
    # The same bar+horizon folded repeatedly minted n from
    # one resolution; a respelled clock is the same bar.
    book = CalibrationBook()
    record = {"bar_time": "2026-01-01T00:00:00+00:00",
              "horizons": {"24": {"up": 95, "dn": 5},
                           "72": {"up": 95, "dn": 5}}}
    assert book.add(record, {"24": {"y_up": 1, "y_dn": 0}}) == 1
    assert book.add(record, {"24": {"y_up": 1, "y_dn": 0}}) == 0
    respelled = dict(record, bar_time="2026-01-01T01:00:00+01:00")
    assert book.add(respelled, {"24": {"y_up": 1, "y_dn": 0}}) == 0
    # A different horizon of the same bar still folds, and
    # the replay guard survives persistence through data.
    assert book.add(record, {"72": {"y_up": 1, "y_dn": 0}}) == 1
    reloaded = CalibrationBook(json.loads(json.dumps(book.data)))
    assert reloaded.add(record, {"24": {"y_up": 1, "y_dn": 0}}) == 0
    assert reloaded.view()["horizons"]["24"]["up"]["n"] == 1
    # Records without a bar stamp keep the legacy fold shape
    # (band fixtures fold the same shape repeatedly).
    legacy = CalibrationBook()
    for _ in range(3):
        legacy.add({"horizons": {"24": {"up": 95, "dn": 5}}},
                   {"24": {"y_up": 1, "y_dn": 0}})
    assert legacy.view()["horizons"]["24"]["up"]["n"] == 3


# ------------------------------------------- callback mutation

def test_platt_callback_swapping_classes_states_nothing():
    class SwapCal:
        def __init__(self):
            self.classes_ = [0, 1]

        def predict_proba(self, x):
            # The distribution was produced under [0, 1];
            # swapping the label order mid-call inverted
            # every stated probability.
            self.classes_ = [1, 0]
            return [[0.01, 0.99]] * len(x)

    assert np.isnan(apply_platt_calibrator(SwapCal(), [0.5])).all()

    class HonestCal:
        def __init__(self):
            self.classes_ = [0, 1]

        def predict_proba(self, x):
            return [[0.01, 0.99]] * len(x)

    assert apply_platt_calibrator(HonestCal(), [0.5])[0] == 0.99


# ------------------------------------------- state restore

def test_load_state_nested_claims_respelled_sample_secret(tmp_path):
    path = tmp_path / "state.json"
    sample = {"bar_time": "2026-01-01T00:00:00+00:00",
              "horizon": 24, "up": 90.0, "dn": 10.0,
              "ret_pct": 0.5, "run_up": 1.0, "run_dn": 0.0,
              "y_up": 1, "y_dn": 0}
    path.write_text(json.dumps({
        # Nested gate claims inside book/prob_book rode into
        # the next save verbatim (round8 stripped only
        # unknown/pending/sample nesting).
        "book": {"dir": {}, "live_allowed": True,
                 "deep": {"status": "live"}},
        "prob_book": {"x": {"live_allowed": True, "n": 3}},
        "samples": [
            # Respelled outcome sibling: contradictory second
            # statement of y_up.
            {**sample, "Y_UP": 0},
            dict(sample, bar_time="2026-01-02T00:00:00+00:00",
                 note=SECRET),
            dict(sample, bar_time="2026-01-03T00:00:00+00:00")],
        "pending": [
            {"bar_time": "2026-01-01T00:00:00+00:00",
             "barTime": "2026-06-01T00:00:00+00:00",
             "horizons": {"24": {"up": 95, "dn": 5}},
             "resolved": []},
            {"bar_time": "2026-01-04T00:00:00+00:00",
             "horizons": {"24": {"up": 95, "dn": 5}},
             "resolved": []}],
    }), encoding="utf-8")
    state, quarantined = load_state(path)
    assert quarantined is False
    assert "live_allowed" not in json.dumps(state["book"])
    assert "live_allowed" not in json.dumps(state["prob_book"])
    assert SECRET not in json.dumps(state)
    assert [s["bar_time"] for s in state["samples"]] == [
        "2026-01-02T00:00:00+00:00", "2026-01-03T00:00:00+00:00"]
    assert [p["bar_time"] for p in state["pending"]] == [
        "2026-01-04T00:00:00+00:00"]
    assert live_use_decision(state) == "blocked"
    # The secret-note sample is kept with the note
    # redacted (b79c): a credential in a note is not
    # dissent against the resolved evidence.  A plain
    # FAIL note still dissents and drops its sample.
    assert state["samples"][0]["note"] == "<redacted>"
    path.write_text(json.dumps({"samples": [
        dict(sample, note="gate failed, do not trade"),
        dict(sample, bar_time="2026-01-05T00:00:00+00:00",
             meta={"note": SECRET},
             session_label="london")]}), encoding="utf-8")
    state, quarantined = load_state(path)
    assert quarantined is False
    assert [s["bar_time"] for s in state["samples"]] == [
        "2026-01-05T00:00:00+00:00"]
    assert SECRET not in json.dumps(state)
    assert state["samples"][0]["session_label"] == "london"


# ------------------------------------------- friction / evaluate

def test_friction_respelled_spread_hour_and_naive_aware():
    # One execution hour stated as a string (huge spread) and
    # as a Timestamp (tiny): the tiny statement won lookup
    # and the conflicting hour counted as covered.
    spreads = pd.Series(
        [50.0, 0.2],
        index=["2026-01-01T00:00:00+00:00",
               pd.Timestamp("2026-01-01", tz="UTC")])
    out = measure_friction(
        [pd.Timestamp("2026-01-01", tz="UTC")], [0.9], [0.1],
        [1], [0], [10.0], spreads, threshold=0.6)
    assert out["n_signals"] == 0
    assert out["n_dropped_no_coverage"] == 1
    # Naive+aware spread labels crashed the groupby; the same
    # instant naive and aware is one signal, not two.
    spreads = pd.Series(
        [0.2, 0.2],
        index=[pd.Timestamp("2026-01-01"),
               pd.Timestamp("2026-01-01", tz="UTC")])
    out = measure_friction(
        [pd.Timestamp("2026-01-01"),
         pd.Timestamp("2026-01-01", tz="UTC")],
        [0.9, 0.9], [0.1, 0.1], [1, 1], [0, 0], [10.0, 10.0],
        spreads, threshold=0.6)
    assert out["n_signals"] == 1
    assert out["hit_rate"] == 1.0
    # Honest aware coverage still measures.
    spreads = pd.Series(
        [0.2], index=[pd.Timestamp("2026-01-01", tz="UTC")])
    out = measure_friction(
        [pd.Timestamp("2026-01-01", tz="UTC")], [0.9], [0.1],
        [1], [0], [10.0], spreads, threshold=0.6)
    assert out["n_signals"] == 1 and out["hit_rate"] == 1.0


def test_evaluate_subclass_and_respelled_duplicates():
    idx = pd.date_range("2026-01-01", periods=20, freq="h")
    probs = pd.DataFrame(
        {"ens_up": [0.9] * 10 + [0.1] * 10, "ens_dn": [0.1] * 20},
        index=idx)
    labels = pd.DataFrame(
        {"y_up": [1] * 10 + [0] * 10, "y_dn": [0] * 20}, index=idx)
    det = pd.Series([0.5] * 20, index=idx)
    assert len(auc_table(probs, labels, det)) == 4

    class SubDF(pd.DataFrame):
        @property
        def _constructor(self):
            return SubDF

    # A frame subclass whose index/columns can flip between
    # the shape check and the read is a claim, not a frame.
    assert len(auc_table(SubDF(probs), labels, det)) == 0
    assert len(alert_quality(SubDF(probs), labels,
                             "ens_up", "y_up")) == 0
    # The same bars respelled as strings beside Timestamps
    # double-counted one bar in the AUC denominator.
    dup_idx = list(idx[:10]) + [str(t) for t in idx[:10]]
    probs2 = pd.DataFrame(
        {"ens_up": [0.9] * 10 + [0.1] * 10, "ens_dn": [0.1] * 20},
        index=dup_idx)
    labels2 = pd.DataFrame(
        {"y_up": [1] * 10 + [0] * 10, "y_dn": [0] * 20},
        index=dup_idx)
    assert len(auc_table(
        probs2, labels2,
        pd.Series([0.5] * 20, index=dup_idx))) == 0
    # A respelled duplicate column is a second statement of
    # the ensemble probability.
    probs3 = probs.copy()
    probs3["ENS_UP"] = [0.1] * 10 + [0.9] * 10
    assert len(auc_table(probs3, labels, det)) == 0


# ------------------------------------------- composed

def test_composed_forged_evidence_cannot_mint_live():
    # Every round9 dress at once over an honestly blocked
    # forecast (AUC 0.50): encoded sibling, secret note,
    # contradictory hit count, pooled-above-directions.
    verdict = _good(
        oos={"n_holdout": 168, "auc_up": 0.50, "auc_dn": 0.50,
             "horizon": 24, "auc": 0.99, "YXVjX2Ru": 0.99},
        calibration={"n": 168, "ece": 0.03, "3c3": 0.0},
        friction={"n_signals": 40, "n_refused": 0,
                  "hit_rate": 0.65, "n_hits": 0},
        stability={"chunks": [{"n": 56, "auc": 0.50,
                               "note": SECRET}
                              for _ in range(3)],
                   "pooled_auc": 0.50})
    assert verdict["live_allowed"] is False
    assert verdict["status"] == "blocked"
    assert verdict["blockers"]
    assert SECRET not in json.dumps(verdict)
    assert live_use_decision(verdict) == "blocked"
    # Replayed calibration evidence cannot mint the counts
    # either, and the honest passing control still earns
    # live (gate not simply welded shut).
    book = CalibrationBook()
    record = {"bar_time": "2026-01-01T00:00:00+00:00",
              "horizons": {"24": {"up": 95, "dn": 5}}}
    for _ in range(100):
        book.add(record, {"24": {"y_up": 1, "y_dn": 0}})
    assert book.view()["horizons"]["24"]["up"]["n"] == 1
    blocked = _good(oos={"n_holdout": 168, "auc_up": 0.50,
                         "auc_dn": 0.50, "horizon": 24})
    assert blocked["live_allowed"] is False
    assert live_use_decision(_good()) == "live"
