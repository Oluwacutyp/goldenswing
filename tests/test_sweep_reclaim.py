"""Sweep-reclaim port: detection shape, causality, geometry."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.sweep_reclaim import detect, simulate


def frame(closes, highs=None, lows=None):
    c = np.asarray(closes, dtype=float)
    o = np.roll(c, 1)
    o[0] = c[0]
    h = np.maximum(o, c) + 0.5 if highs is None else np.asarray(highs, float)
    lo = np.minimum(o, c) - 0.5 if lows is None else np.asarray(lows, float)
    return pd.DataFrame({"time": pd.date_range(
        "2026-01-01", periods=len(c), freq="15min", tz="UTC"),
        "open": o, "high": h, "low": lo, "close": c,
        "volume": np.ones(len(c)) * 100})


def sweep_series():
    # Downtrend (bias: shorts), swing high, shallow sweep, reclaim.
    base = list(2000 - np.arange(400) * 0.4)
    df = frame(base)
    i = 390
    df.loc[i, ["high", "low", "close"]] = [df.close[i] + 6, df.close[i] - 1,
                                           df.close[i] + 4]
    # swing high at i confirms at i+3; sweep it shallowly at i+6,
    # reclaim close back below with body+location at i+7.
    lvl = df.high[i]
    df.loc[i + 6, ["open", "high", "low", "close"]] = [
        lvl - 2, lvl + 0.6, lvl - 2.5, lvl - 1.5]
    df.loc[i + 7, ["open", "high", "low", "close"]] = [
        lvl - 1.6, lvl - 1.2, lvl - 5.0, lvl - 4.8]
    return df


def test_detects_scored_short_reclaim():
    sigs = detect(sweep_series(), None, bias=False)
    assert sigs, "expected a reclaim signal"
    s = sigs[-1]
    assert s.direction == -1
    assert 0 <= s.score <= 100 and s.grade in ("A+", "A", "B")
    assert set(s.components) == {"depth", "reclaim_close", "wick",
                                 "freshness", "relvol", "displacement",
                                 "condition", "cleanliness"}
    assert s.stop > s.entry > s.target
    assert abs(s.target - s.entry) == 2 * abs(s.stop - s.entry)


def test_no_signal_without_reclaim_close():
    df = sweep_series()
    df.loc[397, "close"] = df.high[390] + 0.4  # stays beyond: no reclaim
    df.loc[397, "low"] = df.high[390] - 0.2
    assert detect(df, None, bias=False) == []


def test_bias_gate_blocks_counter_trend():
    # Uptrend bias must block the short reclaim.
    df = sweep_series()
    df["close"] = df["close"] + np.arange(len(df)) * 0.9
    df["open"] = df["close"].shift(1).fillna(df["close"][0])
    df["high"] += np.arange(len(df)) * 0.9
    df["low"] += np.arange(len(df)) * 0.9
    assert detect(df, None, bias=True) == []


def test_simulate_charges_spread_and_stop_first():
    df = sweep_series()
    s = detect(df, None, bias=False)[-1]
    df2 = df.copy()
    df2.loc[s.index + 1, ["high", "low"]] = [s.stop + 1, s.target - 1]
    r = simulate(df2, s)
    assert r < -1.0  # stop-first + spread
