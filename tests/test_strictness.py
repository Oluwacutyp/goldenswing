"""Strictness lane 2026-12-12: displacement is evidence, not
existence, for OB formation; breaker keeps the gate (measured
worse loose).  BOS close-vs-wick strictness measured ~neutral;
the displacement gate was the starver (scripts/strictness_replay.py).
"""
import numpy as np
import pandas as pd

from goldenswing.playbooks.ob_definitions import find_setups


def _frame(n=300):
    rng = np.random.default_rng(7)
    close = 4000 + np.cumsum(rng.normal(0, 2, n))
    open_ = close + rng.normal(0, 1, n)
    high = np.maximum(open_, close) + np.abs(rng.normal(0, 1, n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 1, n))
    return pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n, freq="15min",
                              tz="UTC"),
        "open": open_, "high": high, "low": low, "close": close,
        "volume": 1.0})


def test_loose_is_superset_of_gated():
    df, htf = _frame(), _frame()
    gated = find_setups(df, htf)
    loose = find_setups(df, htf, displacement_gate=False)
    gated_keys = {(s["formed"], s["direction"]) for s in gated}
    loose_keys = {(s["formed"], s["direction"]) for s in loose}
    assert gated_keys <= loose_keys
    assert len(loose) > len(gated)


def test_default_keeps_gate():
    df, htf = _frame(), _frame()
    assert len(find_setups(df, htf)) == len(
        find_setups(df, htf, displacement_gate=True))
