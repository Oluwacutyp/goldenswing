import numpy as np
import pandas as pd

from goldenswing.playbooks.strategy_breadth import (
    _pattern_arrays,
    chart_pattern_trades,
    ichimoku,
    simulate,
)


def _df(rows):
    return pd.DataFrame(rows, columns=["time", "open", "high", "low",
                                       "close"])


def test_ichimoku_cloud_displaced_and_score():
    n = 200
    c = np.linspace(100, 200, n)
    df = _df([(pd.Timestamp("2026-01-01") + pd.Timedelta(hours=i),
               c[i], c[i] + 1, c[i] - 1, c[i]) for i in range(n)])
    ich = ichimoku(df)
    assert np.isnan(ich["cloud_top"][40])  # displacement warmup
    assert ich["score"][-1] == 3  # uptrend: cloud+TK+chikou agree
    assert ich["tenkan"][-1] > ich["kijun"][-1]


def test_candle_families():
    # bullish engulfing completing at k=3
    o = np.array([10., 10, 10, 9]); c = np.array([10., 10, 9, 10.5])
    h = np.array([10.2, 10.2, 10.1, 10.6]); lo = np.array([9.8, 9.8, 8.9, 8.8])
    assert _pattern_arrays(o, h, lo, c, 3, 1) == "engulfing"
    # morning star
    o = np.array([10., 12, 10, 10]); c = np.array([10., 10, 10.1, 11.5])
    h = np.array([10.2, 12.1, 10.3, 11.6]); lo = np.array([9.8, 9.9, 9.8, 9.9])
    assert _pattern_arrays(o, h, lo, c, 3, 1) == "star"
    # pin (long lower wick, close high in range)
    o = np.array([10., 10, 10, 10]); c = np.array([10., 10, 10, 10.4])
    h = np.array([10.2, 10.2, 10.2, 10.5]); lo = np.array([9.8, 9.8, 9.8, 9.0])
    assert _pattern_arrays(o, h, lo, c, 3, 1) == "pin"


def test_simulate_stop_first_and_spread():
    rows = [(pd.Timestamp("2026-01-01") + pd.Timedelta(minutes=15 * i),
             100, 100, 100, 100) for i in range(10)]
    rows[1] = (rows[1][0], 100, 103, 98, 100)  # both hit: stop first
    df = _df(rows)
    r = simulate(df, 0, 1, 99.0)
    assert r < -1.0  # -1R minus spread/risk


def test_chart_double_top_detected():
    # two equal highs, neckline break down
    closes = [100] * 70 + [101, 103, 105, 103, 101, 100, 101, 103, 105,
                           103, 101, 99, 97]
    rows = []
    for i, cl in enumerate(closes):
        rows.append((pd.Timestamp("2026-01-01") + pd.Timedelta(hours=i),
                     cl, cl + 0.5, cl - 0.5, cl))
    h1 = _df(rows)
    h4 = _df(rows[::4])
    out = chart_pattern_trades(h1, h4)
    assert "double_top" in out and len(out["double_top"]) >= 1
