"""Battery43 slice A — float-label ``classes_`` vs class guards.

sklearn keeps the label dtype it was fitted on.  Every
classifier in the forecast pipeline trains on float labels
(``label_array`` / ``to_numpy(dtype=float)``), so ``classes_``
came back ``[0., 1.]`` / ``[0., 1., 2.]`` — and the exact-int
class guards refused the system's OWN models: Platt apply
stated NaN for every row, trained horizons read
"uncalibrated" however honest their isotonic fit, and learned
ensemble members were silently dropped from the mean.

Pins: fit sites train on int labels; read sites accept a
stored integral float label (pre-fix artifacts answer without
a retrain); bool/str/non-integral/lying-stored labels stay
refused.  No gate, threshold, or holdout moved.
"""
from __future__ import annotations

from decimal import Decimal

import numpy as np

from goldenswing.forecast._guard import class_label, class_labels, proba_ok
from goldenswing.forecast.calibration import (
    apply_platt_calibrator,
    fit_platt_calibrator,
)


class _EvilFloat(float):
    """Stores one value, claims another through __float__."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj._claim = claim
        return obj

    def __float__(self):
        return self._claim


def test_platt_fit_int_classes_and_legacy_float_apply():
    rng = np.random.default_rng(1)
    probs = rng.uniform(0.05, 0.95, 200)
    labels = (rng.uniform(size=200) < probs).astype(float)
    clf = fit_platt_calibrator(probs, labels)
    assert list(clf.classes_) == [0, 1]
    assert clf.classes_.dtype.kind in "iu"
    out = apply_platt_calibrator(clf, [0.1, 0.5, 0.9])
    assert np.isfinite(out).all()
    assert out[0] < out[1] < out[2]
    # A calibrator fitted before the int-label fit carries
    # float classes_ and still answers (no retrain owed).
    from sklearn.linear_model import LogisticRegression

    logit = np.log(probs / (1 - probs)).reshape(-1, 1)
    legacy = LogisticRegression(C=1.0, max_iter=1000)
    legacy.fit(logit, labels)
    assert legacy.classes_.dtype.kind == "f"
    out = apply_platt_calibrator(legacy, [0.1, 0.5, 0.9])
    assert np.isfinite(out).all()
    assert out[0] < out[1] < out[2]


def test_class_labels_stored_float_only():
    assert class_labels([0.0, 1.0]) == [0, 1]
    assert class_labels(np.array([0.0, 1.0, 2.0])) == [0, 1, 2]
    assert class_labels([0, 1]) == [0, 1]
    # Stored value is the statement: storing 1.0 reads 1
    # whatever the hook claims; storing 999 claiming 1.0 is
    # refused as the 999 it stores.
    assert class_label(_EvilFloat(1.0, 999.0)) == 1
    assert class_label(_EvilFloat(999.0, 1.0)) == 999
    assert class_labels([0.0, _EvilFloat(999.0, 1.0)]) == [0, 999]
    for junk in (True, False, np.bool_(True), "1", 0.5, 1.5,
                 float("nan"), float("inf"), Decimal(1), None):
        assert class_label(junk) is None, junk
    assert class_labels([False, True]) is None
    assert class_labels(["0", "1"]) is None
    assert class_labels([0.0, 0.5]) is None
    assert class_labels(5) is None


def test_proba_ok_float_classes():
    proba = np.array([[0.2, 0.3, 0.5]])
    assert proba_ok(proba, [0.0, 1.0, 2.0],
                    expected_classes=(0, 1, 2))
    assert proba_ok(np.array([[0.4, 0.6]]), np.array([0.0, 1.0]))
    assert not proba_ok(proba, [False, True, 2],
                        expected_classes=(0, 1, 2))
    assert not proba_ok(proba, [0.0, 1.0, 999.0],
                        expected_classes=(0, 1, 2))


def test_trained_float_class_artifact_states_probabilities():
    from goldenswing.forecast.trained import TrainedOutlook

    class Dir:
        classes_ = np.array([0.0, 1.0, 2.0])

        def predict_proba(self, X):
            return np.tile([0.2, 0.3, 0.5], (len(X), 1))

    class Barrier:
        classes_ = np.array([0.0, 1.0])

        def predict_proba(self, X):
            return np.tile([0.4, 0.6], (len(X), 1))

    class Iso:
        def predict(self, x):
            return np.array([x[0]])

    svc = TrainedOutlook.__new__(TrainedOutlook)
    entry = {
        "dir_model": Dir(),
        "dir_calibrators": {c: Iso() for c in
                            ("dn", "neutral", "up")},
        "up_model": Barrier(), "up_calibrator": Iso(),
        "dn_model": Barrier(), "dn_calibrator": Iso(),
    }
    probs, shadow, large = svc._calibrated_probs(
        entry, np.zeros((1, 1)))
    assert probs is not None and shadow is not None
    assert abs(sum(probs.values()) - 1.0) < 0.01
    assert large == {"up": 0.6, "dn": 0.6}


def test_calibrated_probs_keeps_float_class_member():
    from goldenswing.forecast.mtf import calibrated_probs

    class Member:
        classes_ = np.array([0.0, 1.0])

        def predict_proba(self, X):
            return np.tile([0.25, 0.75], (len(X), 1))

    fitted = {"models": {"up": {"m": Member()}},
              "calibrators": {}}
    out = calibrated_probs(fitted, "up", np.zeros((3, 2)))
    assert np.isfinite(out).all()
    assert np.allclose(out, 0.75)
