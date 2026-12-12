import numpy as np
import pandas as pd

from goldenswing.playbooks.owner_method import (
    Trigger,
    bos_events,
    confirmation_candle,
    direction_series,
    fvg_zones,
    simulate,
    sma,
)


def frame(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"])


def test_sma_and_direction():
    assert np.isnan(sma(np.arange(10.0), 5)[:4]).all()
    df = frame([(i, i + 1, i - 1, i) for i in range(300)])
    assert direction_series(df)[-1] == 1
    df2 = frame([(300 - i, 301 - i, 299 - i, 300 - i)
                 for i in range(300)])
    assert direction_series(df2)[-1] == -1


def test_confirmation_engulfing_and_pin():
    df = frame([(10, 10.2, 9.0, 9.2), (9.1, 10.6, 9.0, 10.5)])
    assert confirmation_candle(df, 1, 1) == "engulfing"
    df = frame([(10, 10.1, 9.9, 10.0), (10.0, 10.3, 9.0, 10.2)])
    assert confirmation_candle(df, 1, 1) == "pin"
    assert confirmation_candle(df, 1, -1) is None


def test_fvg_and_bos():
    df = frame([(10, 10.5, 9.5, 10), (10, 11, 10, 11),
                (11, 12, 10.8, 11.5)])
    assert fvg_zones(df) == [(2, 1, 10.5, 10.8)]
    rows = [(10, 11, 9, 10), (10, 11.5, 9.5, 11), (11, 13, 10, 12),
            (12, 12.5, 11, 11.5), (11.5, 12, 11, 11.8),
            (11.8, 13.5, 11.5, 13.4)]
    assert (5, 1) in bos_events(frame(rows))


def test_simulate_stop_first_and_spread():
    df = frame([(100, 101, 99, 100), (100, 120, 80, 110)])
    t = Trigger("fvg", 0, 1, 100.0, 90.0, 115.0)
    out = simulate(df, t, spread=0.24)
    assert out["why"] == "stop"
    assert abs(out["r"] - (-1 - 0.024)) < 1e-9
