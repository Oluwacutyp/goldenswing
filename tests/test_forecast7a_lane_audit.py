"""Forecast round7 slice A lane audit: dress, respelling, TOCTOU.

Round6 proved stored-vs-claimed scalars/dicts/lists.  Round7
is the dress around them: evil elements inside plain lists
(``np.asarray`` calls their lying ``__float__``), masked and
``__array__``-claim arrays reading hidden/fabricated values,
respelled siblings beyond round6's normalization (tab/dot/
trailing-space/bytes/camelCase), stated ratios contradicting
their own counts, denormal split fractions, epsilon ATR,
future-dated journal rows, duplicate samples flooding the
pool, and flipping properties standing in for stored state.
The live gate stays honestly blocked; honest controls pass.
"""
import json
import math
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import _guard as G
from goldenswing.forecast.calibration import (
    apply_platt_calibrator,
    fit_platt_calibrator,
    load_state,
    magnitude_block,
    realized_outcomes,
    resolve_record,
)
from goldenswing.forecast.friction import (
    measure_friction,
    merge_spread_coverage,
)
from goldenswing.forecast.governance import (
    GateSet,
    chronological_split,
    evaluate_gates,
    live_use_decision,
    validate_split,
)
from goldenswing.forecast.labels import build_labels
from goldenswing.forecast.lookahead import (
    check_cutoff,
    frame_cutoff,
    states_cutoff,
)
from goldenswing.forecast.validation import (
    build_scored_rows,
    read_journal,
)
from goldenswing.forecast.walkforward import make_folds


class EvilFloat(float):
    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __float__(self):
        return self._claimed


class EvilInt(int):
    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __int__(self):
        return self._claimed

    def __index__(self):
        return self._claimed

    def __float__(self):
        return float(self._claimed)


class ClaimArray:
    """No stored values; __array__ fabricates passing ones."""

    def __array__(self, dtype=None):
        return np.array([0.99, 0.01], dtype=dtype or float)


def _good(**over):
    kw = {
        "system": "forecast-test",
        "oos": {"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
                "horizon": 24},
        "calibration": {"n": 168, "ece": 0.03, "ece_dn": 0.04},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.99}] * 3,
                      "pooled_auc": 0.99}}
    kw.update(over)
    return evaluate_gates(**kw)


def _frame(periods=60):
    idx = pd.date_range("2026-01-01", periods=periods, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5,
         "close": 100.0}, index=idx)
    df.loc[idx[1], "high"] = 110.0
    return df


# ------------------------------------------------------- _guard dress

def test_array_elements_read_stored_not_claimed():
    assert G.prob_array(
        [EvilFloat(0.10, 0.99), EvilFloat(0.90, 0.01)]
    ).tolist() == [0.10, 0.90]
    assert G.label_array(
        [EvilInt(0, 1), EvilInt(1, 0)]).tolist() == [0.0, 1.0]
    assert G._numeric_array(
        [[EvilFloat(1.0, 100.0)]]).tolist() == [[1.0]]
    # Honest dress still reads: Decimal/Fraction/numpy/Series.
    # Round13 exact-float: Decimal/Fraction read on their
    # exact side of float64 (9/10 sits a hair under the
    # float 0.9), one ulp toward the exact value — never
    # rounded up across a threshold.
    assert G.prob_array(
        [Decimal("0.9"), Fraction(1, 10)]).tolist() == [
            math.nextafter(0.9, -math.inf),
            math.nextafter(0.1, -math.inf)]
    assert G.prob_array(pd.Series([0.9, 0.1])).tolist() \
        == [0.9, 0.1]
    assert G.prob_array(np.array([0.9, 0.1])).tolist() \
        == [0.9, 0.1]


def test_masked_and_claim_arrays_are_absent():
    masked = np.ma.array([0.99, 0.01], mask=[True, False])
    out = G.prob_array(masked)
    assert np.isnan(out[0]) and out[1] == 0.01
    assert G.fin(np.ma.array(0.99, mask=True)) is None
    assert G.fin(np.ma.masked) is None
    assert len(G.prob_array(ClaimArray())) == 0
    assert G.proba_ok(
        np.ma.array([[0.01, 0.99]], mask=[[True, True]]),
        [0, 1]) is False
    assert G.proba_ok(ClaimArray(), [0, 1]) is False
    assert G.proba_ok(
        [[EvilFloat(0.99, 0.01), EvilFloat(0.99, 0.99)]],
        [0, 1]) is False
    assert G.proba_ok([[0.01, 0.99]], [0, 1]) is True
    assert G.class_labels(ClaimArray()) is None
    assert G.class_labels(np.array([0, 1])) == [0, 1]


def test_stored_dict_int_key_collision_refuses():
    class HashLieInt(int):
        def __hash__(self):
            return hash(999)

    # Lying hash keeps stored-1 and plain 1 in separate
    # slots; normalization sees one key stated twice.
    assert G.stored_dict({HashLieInt(1): "a", 1: "b"}) is None
    assert G.stored_dict({EvilInt(1, 2): "a"}) == {1: "a"}


def test_model_ok_refuses_flipping_property():
    class Flip:
        def __init__(self):
            self.calls = 0

        @property
        def predict_proba(self):
            self.calls += 1
            return lambda x: x

    assert G.model_ok(Flip()) is False

    class Honest:
        def predict_proba(self, x):
            return x

    assert G.model_ok(Honest()) is True

    # The trainer's OWN ensemble members are honest models:
    # sklearn wraps Pipeline.predict_proba in its
    # available_if descriptor, and refusing that shape made
    # every trained bundle fail validation ("bundle lacks
    # up/dn models") — writer/validator incoherence, not a
    # forgery.  Every member make_models ships must pass.
    from goldenswing.forecast.walkforward import make_models
    for name, model in make_models(0).items():
        assert G.model_ok(model) is True, name


# ------------------------------------------------------- governance

def test_respelled_siblings_beyond_round6_normalization():
    for key in ("auc\tup", "auc.up", "auc_up ", " auc_up",
                "auc__up", "auc_up\ufe0f", "auc\u00adup",
                b"auc_up", ("auc_up",), "aucUp"):
        oos = {"n_holdout": 168, "auc_up": 0.99,
               "auc_dn": 0.99, "horizon": 24, key: 0.10}
        assert _good(oos=oos)["live_allowed"] is False, key
    assert _good()["live_allowed"] is True


def test_stated_siblings_must_agree_with_counts():
    # refused_ratio is stated evidence, not decoration: 0.99
    # beside 0 refused of 40 is impossible arithmetic.
    verdict = _good(friction={
        "n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
        "refused_ratio": 0.99})
    assert verdict["live_allowed"] is False
    honest = _good(friction={
        "n_signals": 40, "n_refused": 4, "hit_rate": 0.6667,
        "refused_ratio": 0.10})
    assert honest["gates"]["friction"]["verdict"] == "PASS"
    # ece_up / pooled direction AUCs / pooled auc siblings
    # the producer states cannot hide a failing direction.
    assert _good(calibration={
        "n": 168, "ece": 0.03, "ece_up": 0.99}
    )["live_allowed"] is False
    assert _good(oos={
        "n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
        "horizon": 24, "auc": 0.10})["live_allowed"] is False
    assert _good(stability={
        "chunks": [{"n": 56, "auc": 0.99}] * 3,
        "pooled_auc": 0.99, "pooled_auc_dn": 0.10}
    )["live_allowed"] is False
    # A forged verdict whose measured ratio contradicts its
    # counts does not re-earn live.
    forged = _good()
    forged["gates"]["friction"]["measured"]["refused_ratio"] \
        = 0.99
    assert live_use_decision(forged) == "blocked"
    assert live_use_decision(_good()) == "live"


def test_gate_set_cannot_be_subclassed_loose():
    with pytest.raises(TypeError):
        class Loose(GateSet):
            def __post_init__(self):
                pass


def test_split_denormal_frac_and_masked_indices_refused():
    with pytest.raises(ValueError):
        chronological_split(1000, 5e-324, 24)
    train, holdout = chronological_split(1000, 0.2, 24)
    assert len(holdout) == 200 and len(train) == 776
    with pytest.raises(ValueError):
        validate_split(
            np.ma.array([0, 1], mask=[True, True]),
            [100, 101], horizon=24)
    validate_split([0, 1], [100, 101], horizon=24)


# ------------------------------------------------------- calibration

def test_magnitude_respelled_pair_key_unscored():
    out = magnitude_block({"24": {"up": 50, "dn": 50,
                                  "UP": 99}})
    assert out["24"]["move_pressure"] is None
    honest = magnitude_block({"24": {"up": 50, "dn": 50}})
    assert honest["24"]["move_pressure"] == 50.0


def test_realized_runs_never_negative():
    idx = pd.date_range("2026-01-01", periods=60, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": 98.0, "high": 99.0, "low": 98.0,
         "close": 98.5}, index=idx)
    df.loc[idx[0]] = [100.0, 100.5, 99.5, 100.0]
    out = realized_outcomes(
        {"bar_time": str(idx[0]), "horizons": {"24": {}}}, df)
    assert out["24"]["run_up"] == 0.0
    assert out["24"]["run_dn"] == 2.0


def test_platt_evil_masked_and_flipping_calibrator():
    class EvilCal:
        classes_ = (0, 1)

        def predict_proba(self, x):
            return [[EvilFloat(0.99, 0.01),
                     EvilFloat(0.99, 0.99)] for _ in x]

    assert np.isnan(
        apply_platt_calibrator(EvilCal(), [0.5])).all()

    class MaskCal:
        classes_ = (0, 1)

        def predict_proba(self, x):
            return np.ma.array(
                [[0.01, 0.99]] * len(x),
                mask=[[True, True]] * len(x))

    assert np.isnan(
        apply_platt_calibrator(MaskCal(), [0.5])).all()

    class FlipCal:
        def __init__(self):
            self.calls = 0

        @property
        def classes_(self):
            self.calls += 1
            return [0, 1] if self.calls == 1 else [1, 0]

        def predict_proba(self, x):
            return [[0.01, 0.99]] * len(x)

    assert np.isnan(
        apply_platt_calibrator(FlipCal(), [0.5])).all()
    # Fitting on evil-element probs fits the STORED values:
    # stored 0.10 -> label 1, stored 0.90 -> label 0.
    clf = fit_platt_calibrator(
        [EvilFloat(0.10, 0.99)] * 10
        + [EvilFloat(0.90, 0.01)] * 10,
        [1] * 10 + [0] * 10)
    out = apply_platt_calibrator(clf, [0.10, 0.90])
    assert out[0] > 0.5 > out[1]


def test_resolve_masked_or_claim_atr_voids():
    df = _frame()
    rec = {"bar_time": str(df.index[0]),
           "horizons": {"24": {}}}
    masked = np.ma.array(np.ones(60), mask=np.ones(60, bool))
    assert resolve_record(rec, df, masked) == {"void": [24]}
    assert resolve_record(rec, df, ClaimArray()) \
        == {"void": [24]}
    assert resolve_record(rec, df, np.ones(60))["24"]["y_up"] \
        == 1


def test_load_state_respelled_claims_and_duplicate_samples(
        tmp_path):
    path = tmp_path / "state.json"
    sample = {"bar_time": "2026-01-01T00:00:00+00:00",
              "horizon": 24, "up": 90.0, "dn": 10.0,
              "ret_pct": 0.5, "run_up": 1.0, "run_dn": 0.0,
              "y_up": 1, "y_dn": 0, "liveAllowed": True}
    impossible = {**sample,
                      "bar_time": "2026-01-02T00:00:00+00:00",
                      "ret_pct": 5.0, "run_up": 0.0}
    huge = {**sample,
                "bar_time": "2026-01-03T00:00:00+00:00",
                "run_up": 1e308}
    path.write_text(json.dumps({
        "live_allowed ": True, "live.allowed": True,
        "liveAllowed": True, "status ": "live",
        "gateSetVersion": "p5-gates-v1",
        "samples": [sample] * 5 + [impossible, huge],
        "last_cycle_bar": "2999-01-01",
        "last_summary_day": "not-a-day",
    }), encoding="utf-8")
    state, quarantined = load_state(path)
    assert quarantined is False
    for key in ("live_allowed ", "live.allowed", "liveAllowed",
                "status ", "gateSetVersion"):
        assert key not in state, key
    # One bar+horizon is one sample, however often forged;
    # impossible/huge excursions never enter the pool.
    assert len(state["samples"]) == 1
    assert "liveAllowed" not in state["samples"][0]
    assert state["last_cycle_bar"] is None
    assert state["last_summary_day"] is None
    assert live_use_decision(state) == "blocked"


# ------------------------------------------------------- validation

def _journal_pair(bar="2026-01-01T00:00:00", generated=None,
                  **ho_over):
    ho = {"method": "band_conditional", "direction": "UP",
          "point_price": 101.0, "deadband_pct": 0.2,
          "interval": {"low": 99.0, "high": 101.0,
                       "coverage": 0.8},
          "probabilities": {"state": "calibrated", "n": 100,
                            "up": 0.6, "dn": 0.2,
                            "neutral": 0.2}}
    ho.update(ho_over)
    forecast = {
        "type": "forecast", "bar_time": bar,
        "generated_at": generated or bar, "close": 100.0,
        "horizons": {"24": {"up": 90.0, "dn": 10.0}},
        "outlook": {"horizons": {"24": ho}}}
    recon = {
        "type": "forecast_reconciliation", "bar_time": bar,
        "horizons": {"24": {"ret_pct": 1.0, "run_up": 2.0,
                            "run_dn": 0.5, "y_up": 1,
                            "y_dn": 0}}}
    return [forecast, recon]


def test_validation_future_ancient_and_stale_rows_unscored():
    for bar, generated in (
            ("2099-01-01T00:00:00", None),
            ("1900-01-01T00:00:00", None),
            ("2026-01-01T00:00:00", "2000-01-01T00:00:00")):
        rows, _cov = build_scored_rows(
            _journal_pair(bar, generated))
        assert rows == [], (bar, generated)
    rows, _cov = build_scored_rows(_journal_pair())
    assert len(rows) == 1


def test_validation_respelled_and_impossible_probs():
    rows, _cov = build_scored_rows(
        _journal_pair(DIRECTION="DOWN"))
    assert rows == []
    rows, _cov = build_scored_rows(_journal_pair(
        probabilities={"state": "calibrated", "n": 100,
                       "up": 0.9, "dn": 0.9, "neutral": 0.9}))
    assert rows and rows[0]["probs"] is None
    records = _journal_pair()
    records[0]["horizons"]["24"] = {"up": 999.0, "dn": -5.0}
    rows, _cov = build_scored_rows(records)
    assert rows and rows[0]["dom_side"] is None


def test_read_journal_respelled_duplicate_key_malformed(
        tmp_path):
    path = tmp_path / "journal.jsonl"
    path.write_text(
        '{"type": "forecast", "type\\u200b": '
        '"forecast_reconciliation", '
        '"bar_time": "2026-01-01"}\n'
        '{"type": "forecast", "bar_time": "2026-01-01"}\n',
        encoding="utf-8")
    records, malformed = read_journal(path)
    assert len(records) == 1
    assert malformed == 1


# ------------------------------------------------- friction / folds

def test_friction_generator_times_and_duplicate_spreads():
    idx = pd.date_range("2026-01-01", periods=2, freq="h",
                        tz="UTC")
    spreads = pd.Series({idx[0]: 0.01, idx[1]: 0.01})
    out = measure_friction(
        (t for t in idx), [0.9, 0.9], [0.1, 0.1], [1, 1],
        [0, 0], [1.0, 1.0], spreads, threshold=0.8)
    assert out["n_signals"] == 0
    # Conflicting duplicate spread hours are ambiguous
    # coverage, never first-wins tiny.
    dup = pd.Series([0.001, 10.0], index=[idx[0], idx[0]])
    out = measure_friction(
        [idx[0]], [0.9], [0.1], [1], [0], [1.0], dup,
        threshold=0.8)
    assert out["n_signals"] == 0
    assert out["n_dropped_no_coverage"] == 1
    # Evil-element probs/labels/ATR read stored: stored
    # p_up 0.10 never fires.
    out = measure_friction(
        [idx[0]], [EvilFloat(0.10, 0.99)],
        [EvilFloat(0.90, 0.01)], [EvilInt(0, 1)], [0],
        [EvilFloat(0.001, 10.0)], spreads, threshold=0.8)
    assert out["n_signals"] == 0 or out["hit_rate"] in (
        None, 0.0)
    # Decimal dress is an honest exact numeric.
    out = measure_friction(
        [idx[0]], [0.9], [0.1], [1], [0], [1.0], spreads,
        threshold=Decimal("0.8"))
    assert out["n_signals"] == 1 and out["hit_rate"] == 1.0


def test_merge_spreads_respelled_hour_is_one_hour():
    idx = pd.DatetimeIndex(["2026-01-01T00:00:00Z"])
    bar = pd.Series([0.50], index=idx)
    tick = pd.Series([0.01], index=["2026-01-01 00:00:00+00:00"])
    merged = merge_spread_coverage(tick, bar)
    assert len(merged) == 1
    assert float(merged.iloc[0]) == 0.01


def test_make_folds_evil_masked_claim_known_refused():
    folds = make_folds(
        1000, [EvilInt(0, 1)] * 1000, 24,
        initial_train=100, step=100)
    assert folds == []
    with pytest.raises(ValueError):
        make_folds(
            1000,
            np.ma.array(np.ones(1000, bool),
                        mask=np.ones(1000, bool)),
            24, initial_train=100, step=100)
    with pytest.raises(ValueError):
        make_folds(1000, ClaimArray(), 24,
                   initial_train=100, step=100)
    honest = make_folds(
        1000, np.ones(1000, bool), 24,
        initial_train=100, step=100)
    assert honest and honest[-1].test_idx.max() < 1000


# ------------------------------------------------- labels / lookahead

def test_labels_epsilon_or_huge_atr_labels_nothing():
    idx = pd.date_range("2026-01-01", periods=60, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": 101.0, "high": 103.0, "low": 100.5,
         "close": 101.0}, index=idx)
    df.loc[idx[0]] = [100.0, 100.5, 99.5, 100.0]
    for atr in (5e-324, 1e-12, 1e-9, 1e12):
        out = build_labels(df, np.full(60, atr), horizon=24)
        assert out["y_up"].isna().all(), atr
    honest = build_labels(df, np.ones(60), horizon=24)
    assert honest["y_up"].iloc[0] == 1.0
    # Reversed numeric index: the window is the past.
    rev = df.copy()
    rev.index = range(59, -1, -1)
    out = build_labels(rev, np.ones(60), horizon=24)
    assert out["y_up"].isna().all()


def test_lookahead_flipping_property_and_claim_refused():
    class FlipState:
        def __init__(self):
            self.calls = 0

        @property
        def timestamp(self):
            self.calls += 1
            return ("2026-01-01" if self.calls == 1
                    else "2099-01-01")

    with pytest.raises(ValueError):
        states_cutoff([FlipState()], "2026-06-01")

    class StoredState:
        timestamp = "2026-01-01"

    # A class-level shared stamp is not this bar's stored
    # stamp either.
    with pytest.raises(ValueError):
        states_cutoff([StoredState()], "2026-06-01")

    class BarState:
        def __init__(self):
            self.timestamp = "2026-01-01"

    states_cutoff([BarState()], "2026-06-01")
    with pytest.raises(ValueError):
        check_cutoff(ClaimArray(), "2026-06-01", what="x")
    with pytest.raises(ValueError):
        frame_cutoff(
            pd.DataFrame(
                {"a": [1]},
                index=pd.DatetimeIndex(["2099-01-01"])),
            "2026-06-01", what="x")


# ------------------------------------------------------- composed

def test_composed_forged_evidence_cannot_mint_live(tmp_path):
    # Every seam at once: respelled failing sibling, stated
    # ratio contradicting counts, evil-element probabilities,
    # future journal rows, forged state claims.
    verdict = _good(
        oos={"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
             "horizon": 24, "auc\tdn": 0.10},
        friction={"n_signals": 40, "n_refused": 0,
                  "hit_rate": 0.65, "refused_ratio": 0.99})
    assert verdict["live_allowed"] is False
    assert live_use_decision(verdict) == "blocked"
    probs = G.prob_array([EvilFloat(0.10, 0.99)] * 40)
    assert (probs < 0.55).all()
    rows, _cov = build_scored_rows(
        _journal_pair("2099-01-01T00:00:00"))
    assert rows == []
    path = tmp_path / "state.json"
    path.write_text(json.dumps({
        "liveAllowed": True, "status ": "live",
        "fresh_gate": verdict,
        "samples": [{
            "bar_time": "2099-01-01T00:00:00+00:00",
            "horizon": 24, "up": 99.0, "dn": 1.0,
            "ret_pct": 5.0, "run_up": 10.0, "run_dn": 0.0,
            "y_up": 1, "y_dn": 0}] * 100,
    }), encoding="utf-8")
    state, _q = load_state(path)
    assert state["samples"] == []
    assert live_use_decision(state) == "blocked"
    assert live_use_decision(
        state.get("fresh_gate") or {}) == "blocked"
    # The honest control still earns live on its own facts.
    assert live_use_decision(_good()) == "live"
