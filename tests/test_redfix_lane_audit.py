"""Redfix lane audit: ichimoku loop fallback after the
day-boundary change.

The trading-day D1 change made ``known_at`` int64-ns in both
ichimoku paths, but the retained loop still built Timestamp
keys, so every junk-displacement / near-overflow call died
with TypeError in searchsorted instead of the loop's exact
behaviour.  Pins: loop == vector on a normal frame; mutated
junk displacement sanitizes to the causal d=0 read (config6a),
while a forged junk displacement still raises the loop's
IndexError.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.features import ichimoku
from goldenswing.features.config import FeatureConfig
from goldenswing.reader.reader import MarketReader


def _frame(n=400, seed=7):
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 0.4, n))
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": close, "high": close + 0.5, "low": close - 0.5,
         "close": close, "volume": rng.uniform(1, 50, n)},
        index=idx)


def test_ichimoku_loop_d1_matches_vector_after_daybound():
    df = _frame()
    cfg = FeatureConfig()
    loop_pos, loop_bull = ichimoku._d1_cloud_loop(df, cfg)
    vec_pos, vec_bull = ichimoku._d1_cloud(df, cfg)
    assert loop_pos == vec_pos
    assert loop_bull == vec_bull


def test_ichimoku_junk_displacement_loop_index_error():
    # Config6a mutation sanitize supersedes the old pin for
    # the mutated path: displacement=-1 clamps to 0 (no
    # lookahead, no crash), compute == explicit-0 == loop and
    # prefix-stable.  The loop's IndexError itself is kept
    # for a forged config that bypasses sanitize.
    df = _frame(120)
    states = MarketReader().read(df)
    cfg = FeatureConfig()
    cfg.displacement = -1
    assert cfg.displacement == 0
    out = ichimoku.compute(df, states, cfg)
    cfg0 = FeatureConfig()
    cfg0.displacement = 0
    assert repr(out) == repr(ichimoku.compute(df, states, cfg0))
    assert repr(out) == repr(ichimoku._compute_loop(df, states, cfg))
    prefix = ichimoku.compute(df.iloc[:100], states[:100], cfg)
    assert repr(prefix) == repr(out[:100])
    forged = FeatureConfig()
    object.__setattr__(forged, "displacement", -1)
    with pytest.raises(IndexError):
        ichimoku.compute(df, states, forged)
