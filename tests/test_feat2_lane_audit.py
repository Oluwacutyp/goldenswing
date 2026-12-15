"""Feat2 lane audit: degenerate frames fail closed in featurize."""
import math

import numpy as np
import pandas as pd

from goldenswing.features.engine import read_and_featurize


def _base(n=300, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-11-01", periods=n, freq="15min", tz="UTC")
    c = 3700 + np.cumsum(rng.normal(0, 2, n))
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c, "tick_volume": 100.0}, index=idx)


def test_huge_prices_no_inf_ichimoku():
    # Reader-4 magnitude seam: 1e308 is past the absolute
    # overflow guard (1e12) — every bar is corrupt, so the
    # frame is absent data, never a state carrying inf.
    d = _base()
    d[:] = 1e308
    assert read_and_featurize(d) == []
    # Huge but accepted prices still featurize without inf.
    d = _base()
    d[:] = 1e11
    states = read_and_featurize(d)
    ich = states[-1].features.ichimoku
    for v in (ich.tenkan, ich.kijun, ich.cloud_top, ich.cloud_bottom):
        assert not math.isinf(v)
    assert ich.tenkan == 1e11


def test_reader_short_states_no_crash():
    for mutate in (
            lambda d: d.set_axis([d.index[0]] * len(d)),
            lambda d: d.drop(columns=["high"]),
            lambda d: d.set_axis(pd.RangeIndex(len(d)))):
        states = read_and_featurize(mutate(_base()))
        for s in states:
            assert s.features is not None


def test_junk_peer_absent_not_crash():
    states = read_and_featurize(_base(), peers={"dollar": "junk"})
    assert states[-1].features.relstr.available is False


def test_string_index_absent_not_crash():
    d = _base()
    d.index = [str(x) for x in d.index]
    assert read_and_featurize(d) == []
