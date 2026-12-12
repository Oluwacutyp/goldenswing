"""Chart-pattern sheet organs: detection honesty + earner shape."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.chart_patterns import (
    EARNERS,
    chart_pattern2_trades,
    earner_triggers,
)


def _frame(close, start="2026-01-01"):
    close = np.asarray(close, float)
    n = len(close)
    return pd.DataFrame({
        "time": pd.date_range(start, periods=n, freq="1h", tz="UTC"),
        "open": close, "high": close + 0.5, "low": close - 0.5,
        "close": close, "volume": np.ones(n)})


def test_rectangle_breakdown_detected_causally():
    # flat range then breakdown close
    rng = np.random.default_rng(7)
    base = 4000 + rng.normal(0, 1.5, 120)
    base[80:] = 4000 + rng.normal(0, 1.0, 40)  # tight range
    close = np.concatenate([base, [3996.0, 3992.0, 3988.0]])
    h1 = _frame(close)
    h4 = _frame(4000 + rng.normal(0, 2, 200))
    trades = chart_pattern2_trades(h1, h4)
    assert isinstance(trades, dict)
    for ts in trades.values():
        for i, d, stop, _tag in ts:
            assert 80 <= i < len(h1)
            assert d in (1, -1)
            assert (stop - close[i]) * d < 0  # stop on loss side


def test_no_lookahead_truncation_stable():
    rng = np.random.default_rng(3)
    close = 4000 + np.cumsum(rng.normal(0, 3, 900))
    h1, h4 = _frame(close), _frame(4000 + np.cumsum(
        rng.normal(0, 6, 300)))
    full = chart_pattern2_trades(h1, h4)
    cut = 700
    part = chart_pattern2_trades(h1.iloc[:cut].copy(), h4)
    for name, ts in part.items():
        full_early = [t for t in full.get(name, []) if t[0] < cut - 1]
        assert [t[0] for t in ts] == [t[0] for t in full_early], name


def test_earner_triggers_shape():
    rng = np.random.default_rng(11)
    close = 4000 + np.cumsum(rng.normal(0, 3, 900))
    h1, h4 = _frame(close), _frame(4000 + np.cumsum(
        rng.normal(0, 6, 300)))
    for name in EARNERS:
        for trig, ev in earner_triggers(name, h1, h4):
            assert ev["trigger"] == name
            assert trig.direction in (1, -1)
            risk = abs(trig.entry - trig.stop)
            assert abs(abs(trig.target - trig.entry)
                       - 1.5 * risk) < 1e-6
