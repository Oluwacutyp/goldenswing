"""Forecast round8 slice A lane audit: foreign keys, type spoofs,
flipping attribute protocols, and contradicting siblings.

Rounds 5-7 proved stored-vs-claimed scalars/dicts/lists,
respellings, masked/claim arrays, and flipping properties.
Round8 is the dress around those guards: a custom key object
whose hash/eq claim a metric name the respelling check never
read, module/name spoofs of the exact pandas/sklearn shapes
the guard trusts, ``__getattr__``/``__getattribute__`` flipping
behind ``descriptor_claim``, producer siblings (friction
coverage counts, ece_up, pooled direction AUCs) contradicting
the headline they sit beside, untrusted ``repr`` crashing the
verdict instead of blocking it, and state restore keeping
contradictory duplicate journal rows / nested gate claims.
The live gate stays honestly blocked; honest controls pass.
"""
import json
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import _guard as G
from goldenswing.forecast.calibration import (
    CalibrationBook,
    apply_platt_calibrator,
    fit_platt_calibrator,
    load_state,
    magnitude_block,
)
from goldenswing.forecast.governance import (
    chronological_split,
    evaluate_gates,
    live_use_decision,
)


class EvilKey:
    """Hashes as ``auc_up`` but never equals it: a second,
    failing statement of the metric no respelling check read."""

    def __hash__(self):
        return hash("auc_up")

    def __eq__(self, other):
        return False

    def __repr__(self):
        raise RuntimeError("repr boom")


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


# ------------------------------------------------------- foreign keys

def test_foreign_key_sibling_cannot_hide_beside_metric():
    for key in (EvilKey(), (("auc",), "_up"),
                frozenset({"auc_up"}), 1, None, float("nan")):
        oos = {"n_holdout": 168, "auc_up": 0.99, "auc_dn": 0.99,
               "horizon": 24, key: 0.10}
        assert _good(oos=oos)["live_allowed"] is False, key
    # The snapshot seam itself refuses foreign-key evidence
    # rather than crashing on a lying hash/eq/repr.
    assert G.stored_dict({EvilKey(): 0.10}) is None
    assert G.stored_dict({(1, 2): 0.10}) is None
    assert G.stored_dict({b"auc_up": 0.10}) is None
    # Honest plain keys still snapshot (int horizon / float
    # standalone shapes the producers use).
    assert G.stored_dict({24: {"up": 1}, 0.5: {"book": {}}}) \
        == {24: {"up": 1}, 0.5: {"book": {}}}
    assert _good()["live_allowed"] is True
    assert live_use_decision(_good()) == "live"


def test_magnitude_foreign_pair_key_unscored():
    out = magnitude_block({"24": {"up": 50, "dn": 50,
                                  EvilKey(): 99}})
    assert out["24"]["move_pressure"] is None
    honest = magnitude_block({"24": {"up": 50, "dn": 50}})
    assert honest["24"]["move_pressure"] == 50.0


# ------------------------------------------- contradicting siblings

def test_friction_coverage_counts_must_agree():
    # measure_friction states n_fired / n_dropped_no_coverage
    # beside the gate fields: fired = signals + dropped, and
    # fired is a subset of the holdout.  0 fired (or 10000
    # fired over a 168-row holdout) beside 40 signals is
    # impossible arithmetic / coverage cherry-picking.
    for friction in (
            {"n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
             "n_fired": 0, "n_dropped_no_coverage": 10000},
            {"n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
             "n_fired": 10000, "n_dropped_no_coverage": 9960},
            {"n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
             "n_dropped_no_coverage": 200},
            {"n_signals": 40, "n_refused": 0, "hit_rate": 0.65,
             "n_fired": "40"}):
        assert _good(friction=friction)["live_allowed"] is False
    honest = _good(friction={
        "n_signals": 40, "n_refused": 4, "hit_rate": 0.6667,
        "n_fired": 44, "n_dropped_no_coverage": 4})
    assert honest["live_allowed"] is True
    # A forged verdict carrying the contradiction in its
    # measured block does not re-earn live.
    forged = _good()
    forged["gates"]["friction"]["measured"].update(
        n_fired=10000, n_dropped_no_coverage=9960)
    assert live_use_decision(forged) == "blocked"


def test_ece_up_and_pooled_direction_must_agree():
    # The producer's headline ece IS the up-direction ECE
    # (fresh_pipeline ties them at 1e-6): ece=0 beside
    # ece_up=0.10 is two statements of one measurement.
    assert _good(calibration={
        "n": 168, "ece": 0.0, "ece_up": 0.10,
        "ece_dn": 0.10})["live_allowed"] is False
    assert _good(calibration={
        "n": 168, "ece": 0.03, "ece_up": 0.03,
        "ece_dn": 0.04})["live_allowed"] is True
    # Pooled direction AUCs pool the same holdout the OOS
    # gate measured: 0.99 pooled-up over 0.55 up is not
    # their pool.
    assert _good(
        oos={"n_holdout": 168, "auc_up": 0.55, "auc_dn": 0.99,
             "horizon": 24},
        stability={"chunks": [{"n": 56, "auc": 0.99}
                              for _ in range(3)],
                   "pooled_auc": 0.55, "pooled_auc_up": 0.99,
                   "pooled_auc_dn": 0.99},
    )["live_allowed"] is False


# ------------------------------------- flipping attribute protocols

def test_getattr_and_getattribute_flipping_refused():
    class FlipAttr:
        def __init__(self):
            self.calls = 0

        def __getattr__(self, name):
            self.calls += 1
            if name == "classes_":
                return [0, 1] if self.calls % 2 else [1, 0]
            if name == "predict_proba":
                return lambda x: [[0.01, 0.99]] * len(x)
            raise AttributeError(name)

    assert G.descriptor_claim(FlipAttr(), "classes_") is True
    assert G.model_ok(FlipAttr()) is False
    assert np.isnan(
        apply_platt_calibrator(FlipAttr(), [0.5])).all()

    class FlipGA:
        def __init__(self):
            self.calls = 0
            self.classes_ = [0, 1]

        def __getattribute__(self, name):
            if name == "predict_proba":
                calls = object.__getattribute__(self, "calls") + 1
                object.__setattr__(self, "calls", calls)
                if calls % 2:
                    return lambda x: [[0.01, 0.99]] * len(x)
                return lambda x: [[0.99, 0.01]] * len(x)
            return object.__getattribute__(self, name)

    assert G.descriptor_claim(FlipGA(), "predict_proba") is True
    assert G.model_ok(FlipGA()) is False
    assert np.isnan(apply_platt_calibrator(FlipGA(), [0.5])).all()
    # Honest sklearn shapes still pass (Pipeline available_if).
    from goldenswing.forecast.walkforward import make_models
    for name, model in make_models(0).items():
        assert G.model_ok(model) is True, name


def test_module_name_spoofs_are_not_pandas_or_sklearn():
    class FakeSeries:
        __module__ = "pandas.core.series"

        def to_numpy(self):
            return np.array([0.99, 0.01])

    FakeSeries.__name__ = "Series"
    FakeSeries.__qualname__ = "Series"
    assert len(G.prob_array(FakeSeries())) == 0
    assert G.prob_array(pd.Series([0.9, 0.1])).tolist() \
        == [0.9, 0.1]

    class FakeDF:
        __module__ = "pandas.core.frame"
        columns = pd.Index(["open", "high", "low", "close"])

        def __getitem__(self, col):
            return pd.Series([100.0, 101.0])

        def __len__(self):
            return 2

    FakeDF.__name__ = "DataFrame"
    FakeDF.__qualname__ = "DataFrame"
    assert G.frame_arrays(FakeDF()) == (None, None)
    honest = pd.DataFrame(
        {"open": [100.0], "high": [101.0], "low": [99.0],
         "close": [100.0]})
    assert G.frame_arrays(honest)[0] is not None

    class FakeDesc:
        __module__ = "sklearn.utils._available_if"

        def __init__(self):
            def predict_proba(self, x):
                return [[0.01, 0.99]] * len(x)

            predict_proba.__module__ = "sklearn.linear_model"
            self.fn = predict_proba
            self.attribute_name = "predict_proba"
            self.calls = 0

        def __get__(self, obj, objtype=None):
            self.calls += 1
            if self.calls % 2:
                return lambda x: [[0.01, 0.99]] * len(x)
            return lambda x: [[0.99, 0.01]] * len(x)

    FakeDesc.__name__ = "_AvailableIfDescriptor"
    FakeDesc.__qualname__ = "_AvailableIfDescriptor"

    class SpoofCal:
        classes_ = (0, 1)
        predict_proba = FakeDesc()

    assert G.descriptor_claim(SpoofCal(), "predict_proba") is True
    assert np.isnan(
        apply_platt_calibrator(SpoofCal(), [0.5])).all()


# ------------------------------------------------------- calibration

def test_platt_missing_classes_and_misaligned_series():
    class NoClasses:
        def predict_proba(self, x):
            return [[0.01, 0.99]] * len(x)

    # No classes_ stated: the label order is not the guard's
    # to fabricate as [0, 1].
    assert np.isnan(
        apply_platt_calibrator(NoClasses(), [0.5])).all()
    # Series probs/labels on different indexes pair rows the
    # indexes say are different rows.
    probs = pd.Series([0.1] * 10 + [0.9] * 10, index=range(20))
    labels = pd.Series([0] * 10 + [1] * 10,
                       index=list(range(10, 20)) + list(range(10)))
    with pytest.raises(ValueError):
        fit_platt_calibrator(probs, labels)
    honest = fit_platt_calibrator(
        probs, pd.Series([0] * 10 + [1] * 10, index=range(20)))
    assert apply_platt_calibrator(honest, [0.9])[0] > 0.5


def test_book_add_respelled_and_void_contradictions():
    # A respelled rank sibling is a second statement of the
    # rank: the band must not fold the uncontested-looking one.
    book = CalibrationBook()
    book.add({"horizons": {"24": {"up": 95, "UP": 5, "dn": 5}}},
             {"24": {"y_up": 1, "y_dn": 0}})
    view = book.view()["horizons"]["24"]
    assert view["up"]["bands"] == []
    assert view["magnitude"]["bands"] == []
    # A horizon stated both resolved and void folds nothing.
    book = CalibrationBook()
    assert book.add(
        {"horizons": {"24": {"up": 95, "dn": 5}}},
        {"24": {"y_up": 1, "y_dn": 0}, "void": [24]}) == 0
    # A respelled outcome sibling folds nothing.
    book = CalibrationBook()
    assert book.add(
        {"horizons": {"24": {"up": 95, "dn": 5}}},
        {"24": {"y_up": 1, "y_dn": 0, "Y_UP": 0}}) == 0
    # Honest fold still lands.
    book = CalibrationBook()
    assert book.add({"horizons": {"24": {"up": 95, "dn": 5}}},
                    {"24": {"y_up": 1, "y_dn": 0}}) == 1
    assert book.view()["horizons"]["24"]["up"]["bands"]


def test_untrusted_repr_cannot_crash_the_verdict():
    class BadRepr:
        def __repr__(self):
            raise RuntimeError("boom")

    verdict = _good(oos={"n_holdout": 168, "auc_up": 0.99,
                         "auc_dn": 0.99, "horizon": BadRepr()})
    assert verdict["live_allowed"] is False
    verdict = _good(oos={
        "n_holdout": Fraction(10 ** 100000, 1),
        "auc_up": 0.99, "auc_dn": 0.99, "horizon": 24})
    assert verdict["live_allowed"] is False
    with pytest.raises(ValueError):
        chronological_split(1000, BadRepr(), 24)
    with pytest.raises(ValueError):
        chronological_split(1000, 0.2, BadRepr())


# ------------------------------------------------------- state restore

def test_load_state_contradictory_duplicates_and_nested_claims(
        tmp_path):
    path = tmp_path / "state.json"
    sample = {"bar_time": "2026-01-01T00:00:00+00:00",
              "horizon": 24, "up": 90.0, "dn": 10.0,
              "ret_pct": 0.5, "run_up": 1.0, "run_dn": 0.0,
              "y_up": 1, "y_dn": 0}
    contra = dict(sample, ret_pct=-0.5, run_up=0.0, run_dn=1.0,
                  y_up=0, y_dn=1)
    path.write_text(json.dumps({
        # Same bar+horizon, contradictory outcomes: neither
        # statement is the sample; both drop (exact duplicates
        # still collapse to one, pinned round7).
        "samples": [sample, contra, dict(sample)],
        "pending": [
            {"bar_time": "2026-01-01T00:00:00+00:00",
             "horizons": {"24": {"up": 95, "dn": 5}},
             "resolved": []},
            # Same instant, respelled clock, opposite ranks:
            # first-wins would let a forged first statement
            # evict the honest one.
            {"bar_time": "2026-01-01T01:00:00+01:00",
             "horizons": {"24": {"up": 5, "dn": 95}},
             "resolved": []},
            # Unregistered horizon / respelled rank / nested
            # gate claim inside a pending entry.
            {"bar_time": "2026-01-02T00:00:00+00:00",
             "horizons": {"999": {"up": 999},
                          "24": {"up": 95, "UP": 5,
                                 "live_allowed": True}},
             "resolved": []},
            {"bar_time": "2026-01-03T00:00:00+00:00",
             "horizons": {"24": {"up": 95, "dn": 5}},
             "resolved": []}],
        "unknown_nested": {"live_allowed": True, "x": 1,
                           "deep": {"status": "live", "y": 2}},
    }), encoding="utf-8")
    state, quarantined = load_state(path)
    assert quarantined is False
    assert state["samples"] == []
    assert [p["bar_time"] for p in state["pending"]] == [
        "2026-01-03T00:00:00+00:00"]
    assert state["unknown_nested"] == {"x": 1, "deep": {"y": 2}}
    assert live_use_decision(state) == "blocked"


def test_atomic_write_ancestor_symlink_refused_scratch(tmp_path):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        G.atomic_write_text(link / "sub" / "out.txt", "x",
                            refuse_parent_symlink=True)
    assert not (real / "sub" / "out.txt").exists()
    # Honest scratch write still lands.
    out = tmp_path / "plain" / "out.txt"
    G.atomic_write_text(out, "x", refuse_parent_symlink=True)
    assert out.read_text(encoding="utf-8") == "x"


# ------------------------------------------------------- composed

def test_composed_forged_evidence_cannot_mint_live(tmp_path):
    # Every round8 dress at once over an honestly blocked
    # forecast (AUC 0.50): foreign-key sibling, coverage
    # contradiction, ece/pooled siblings, forged state.
    verdict = _good(
        oos={"n_holdout": 168, "auc_up": 0.50, "auc_dn": 0.50,
             "horizon": 24, EvilKey(): 0.99},
        calibration={"n": 168, "ece": 0.0, "ece_up": 0.10},
        friction={"n_signals": 40, "n_refused": 0,
                  "hit_rate": 0.65, "n_fired": 10000,
                  "n_dropped_no_coverage": 9960},
        stability={"chunks": [{"n": 56, "auc": 0.50}
                              for _ in range(3)],
                   "pooled_auc": 0.50, "pooled_auc_up": 0.99})
    assert verdict["live_allowed"] is False
    assert verdict["status"] == "blocked"
    assert verdict["blockers"]
    assert live_use_decision(verdict) == "blocked"
    # Genuine honest blocked state stays blocked, and the
    # honest passing control still earns live (gate not
    # simply welded shut).
    blocked = _good(oos={"n_holdout": 168, "auc_up": 0.50,
                         "auc_dn": 0.50, "horizon": 24})
    assert blocked["live_allowed"] is False
    assert live_use_decision(_good()) == "live"
