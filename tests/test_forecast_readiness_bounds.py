"""Readiness measured bounds: impossible metrics never pass.

ECE -1, AUC 2.0 and friction 99 previously satisfied the
standing thresholds and, with other pieces present, earned
READY_FOR_GATE (still BLOCKED/live false, but a false ready).
Metrics are fractions: each must lie in [0, 1] as well as
meet its threshold; valid edges still pass.
"""
import importlib.util
import pathlib
import unittest

_SPEC = importlib.util.spec_from_file_location(
    "forecast_readiness",
    pathlib.Path(__file__).resolve().parents[1]
    / "scripts" / "forecast_readiness.py")
fr = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fr)

BASE = {"p5_auc": 0.6, "ece": 0.05, "friction": 0.8, "stability": 3}


class MeasuredBounds(unittest.TestCase):
    def ok(self, **over):
        return fr._measured_ok({**BASE, **over})

    def test_valid_and_edges_pass(self):
        self.assertTrue(self.ok())
        self.assertTrue(self.ok(p5_auc=1, ece=0, friction=1))
        self.assertTrue(self.ok(p5_auc=0.55, ece=0.10))

    def test_impossible_metrics_fail(self):
        for over in ({"ece": -1}, {"ece": -1e9}, {"p5_auc": 2.0},
                     {"friction": 99}, {"friction": 1.0001},
                     {"p5_auc": 1.0001}):
            self.assertFalse(self.ok(**over), over)

    def test_thresholds_still_bind(self):
        self.assertFalse(self.ok(friction=0.5))
        self.assertFalse(self.ok(p5_auc=0.54))
        self.assertFalse(self.ok(ece=0.11))


if __name__ == "__main__":
    unittest.main()
