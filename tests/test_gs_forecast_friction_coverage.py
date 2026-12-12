"""Forecast friction gate — spread coverage must not eat signals.

The friction gate measured 8 signals (hit 0.500, FAIL n<10) while
the holdout model actually fired 51: the gate script counted only
fired signals whose hour happened to fall inside the tick files on
disk (65 hours of a 440-row holdout), silently dropping 43 fired
signals for file availability, not for friction. Spread itself
never binds (0.24 flat, spread/stop <= 0.023 vs the 0.10 refusal).

The MT5 export's H1 bars carry a real per-bar spread (points) for
every hour, and bar spread / 1000 equals the tick-median spread
exactly on every overlapping hour (65/65 Oct hours, 23/23 Dec
hours). These tests pin the coverage merge: tick medians win where
present, bar spreads fill the rest, duplicates collapse, units are
converted and sanity-checked, and every fired signal is accounted
for (covered, refused, or dropped-for-no-coverage — never silent).
Gate thresholds, holdout, and models are untouched.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.friction import (
    load_bar_spreads,
    measure_friction,
    merge_spread_coverage,
)

H = pd.date_range("2026-10-14 02:00", periods=6, freq="h", tz="UTC")


def _bar_csv(tmp_path, rows):
    path = tmp_path / "bars.csv"
    lines = ["time,open,high,low,close,volume,real_volume,spread"]
    for t, spread in rows:
        lines.append(f"{t},4000,4001,3999,4000.5,10,0,{spread}")
    path.write_text("\n".join(lines) + "\n")
    return path


def test_bar_spreads_convert_points_and_dedupe(tmp_path):
    path = _bar_csv(tmp_path, [
        ("2026-10-14 02:00:00+00:00", 240),
        ("2026-10-14 02:00:00+00:00", 240),  # month-boundary dup
        ("2026-10-14 03:00:00+00:00", 260),
    ])
    spreads = load_bar_spreads(path)
    assert list(spreads.index) == [H[0], H[1]]
    assert spreads.iloc[0] == pytest.approx(0.24)
    assert spreads.iloc[1] == pytest.approx(0.26)


def test_bar_spreads_refuse_implausible_units(tmp_path):
    # Dollars already (0.24) or garbage must not be divided again
    # into a fictional near-zero spread.
    path = _bar_csv(tmp_path, [("2026-10-14 02:00:00+00:00", 0)])
    with pytest.raises(ValueError):
        load_bar_spreads(path)


def test_tick_median_wins_bar_fills_rest():
    ticks = pd.Series([0.24], index=[H[0]])
    bars = pd.Series([0.99, 0.26], index=[H[0], H[1]])
    merged = merge_spread_coverage(ticks, bars)
    assert merged.loc[H[0]] == pytest.approx(0.24)
    assert merged.loc[H[1]] == pytest.approx(0.26)


def test_measure_accounts_for_every_fired_signal():
    times = H
    p_up = np.array([0.70, 0.70, 0.70, 0.40, 0.70, 0.30])
    p_dn = np.array([0.30, 0.30, 0.30, 0.40, 0.30, 0.70])
    y_up = np.array([1.0, 0.0, 1.0, 1.0, 1.0, 0.0])
    y_dn = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 1.0])
    atr = np.full(6, 10.0)
    # Coverage for hours 0,1,4,5; hour 2 fired but uncovered;
    # hour 4 spread/stop = 2.0/10 = 0.20 > 0.10 -> refused.
    spreads = pd.Series([0.24, 0.24, 2.0, 0.24],
                        index=[H[0], H[1], H[4], H[5]])
    m = measure_friction(times, p_up, p_dn, y_up, y_dn, atr,
                         spreads, threshold=0.60)
    assert m["n_fired"] == 5
    assert m["n_signals"] == 4          # fired AND covered
    assert m["n_dropped_no_coverage"] == 1
    assert m["n_refused"] == 1
    # Survivors: h0 hit, h1 miss, h5 dn hit -> 2/3.
    assert m["hit_rate"] == pytest.approx(2 / 3)
    assert (m["n_signals"] + m["n_dropped_no_coverage"]
            == m["n_fired"])


def test_measure_no_survivors_hit_rate_none():
    m = measure_friction(
        H[:1], np.array([0.9]), np.array([0.1]),
        np.array([1.0]), np.array([0.0]), np.array([10.0]),
        pd.Series(dtype=float), threshold=0.60)
    assert m["n_fired"] == 1
    assert m["n_signals"] == 0
    assert m["hit_rate"] is None
