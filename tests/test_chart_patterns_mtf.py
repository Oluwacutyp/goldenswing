"""Multi-TF chart patterns: causality + earner shape per TF."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.chart_patterns_mtf import (
    EARNERS_MTF,
    earner_triggers_mtf,
    pattern_trades_mtf,
)


def _frame(close, freq="15min"):
    close = np.asarray(close, float)
    n = len(close)
    return pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n, freq=freq,
                              tz="UTC"),
        "open": close, "high": close + 0.5, "low": close - 0.5,
        "close": close, "volume": np.ones(n)})


def test_no_lookahead_truncation_stable_m15():
    rng = np.random.default_rng(5)
    close = 4000 + np.cumsum(rng.normal(0, 2, 3000))
    m15 = _frame(close)
    h1 = _frame(4000 + np.cumsum(rng.normal(0, 4, 800)), "1h")
    full = pattern_trades_mtf(m15, "M15", h1)
    cut = 2200
    part = pattern_trades_mtf(m15.iloc[:cut].copy(), "M15", h1)
    assert full, "synthetic walk should fire some pattern"
    for name, ts in part.items():
        full_early = [t for t in full.get(name, []) if t[0] < cut - 1]
        assert [t[0] for t in ts] == [t[0] for t in full_early], name
        for i, d, stop, _tag in ts:
            assert 80 <= i < cut
            assert (stop - close[i]) * d < 0


def test_earner_triggers_mtf_shape():
    rng = np.random.default_rng(9)
    frames = {
        "M5": _frame(4000 + np.cumsum(rng.normal(0, 1, 6000)),
                     "5min"),
        "M15": _frame(4000 + np.cumsum(rng.normal(0, 2, 3000))),
        "H1": _frame(4000 + np.cumsum(rng.normal(0, 4, 1500)),
                     "1h"),
        "H4": _frame(4000 + np.cumsum(rng.normal(0, 8, 600)),
                     "4h"),
        "D1": _frame(4000 + np.cumsum(rng.normal(0, 15, 400)),
                     "1D"),
    }
    bias_tf = {"M5": "M15", "M15": "H1", "H1": "H4", "H4": "D1"}
    for (name, tf) in EARNERS_MTF:
        pairs = earner_triggers_mtf(name, tf, frames[tf],
                                    frames[bias_tf[tf]])
        for trig, ev in pairs:
            assert ev["trigger"] == name and ev["tf"] == tf
            assert trig.direction in (1, -1)
            risk = abs(trig.entry - trig.stop)
            assert abs(abs(trig.target - trig.entry)
                       - 1.5 * risk) < 1e-6
