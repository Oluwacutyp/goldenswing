"""Fresh-window gate script helpers (forecast-gate lane).

The measurement organ's contract: ECE/AUC helpers are exact,
and the split constants keep holdout B strictly after the
contaminated gate window A.
"""
import importlib.util
import sys
from pathlib import Path

import numpy as np

_PATH = (Path(__file__).resolve().parent.parent
         / "scripts" / "forecast_fresh_gate.py")
_spec = importlib.util.spec_from_file_location(
    "forecast_fresh_gate", _PATH)
mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = mod
_spec.loader.exec_module(mod)


def test_ece_perfect_and_worst():
    y = np.array([0.0, 1.0])
    assert mod.ece(y, y) == 0.0
    assert mod.ece(1.0 - y, y) == 1.0


def test_auc_single_class_is_none():
    assert mod.auc(np.ones(3), np.array([0.1, 0.2, 0.3])) is None
    assert mod.auc(np.array([0.0, 1.0]),
                   np.array([0.1, 0.9])) == 1.0


def test_fresh_window_after_gate_window():
    assert mod.TRAIN_END < mod.A_END
    assert mod.HORIZON == 24
    assert mod.THRESHOLD == 0.60
